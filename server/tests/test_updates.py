"""Wireless updates: only a complete, consistent release is offered; a try is a full download, not
an offer; a build that doesn't stick (or never downloads) stops being offered; the app goes first and
its assets after it; the debug endpoints stay local."""

import hashlib
import json
import os
import struct
import tempfile
import time
import types
import unittest
from pathlib import Path

from puck_server import app as app_mod
from puck_server import watchapp

import quick

OLD_BYTE, NEW_BYTE, NEWER_BYTE = 0xAA, 0xBB, 0xCC
OLD, NEW, NEWER = "aa" * 32, "bb" * 32, "cc" * 32
PUCK = "02:00:00:00:00:0b"
PUCK_IP = "192.168.1.20"


def signed(data: bytes) -> bytes:
    """data as tools/flash-puck.sh publishes it: padded to 4 KB, then a (stand-in) Secure Boot V2
    signature sector. The puck checks the signature; the server only looks for one."""
    return data + b"\xff" * (-len(data) % 4096) + b"\xe7\x02" + b"\0" * 4094


def fake_app(elf_byte: int, board: bytes = b"puck-os", version: bytes = b"2.6.0") -> bytes:
    """A minimal signed ESP app image: magic, app descriptor (version, elf sha256), the board name."""
    img = bytearray(0x400)
    img[0] = 0xE9
    desc = bytearray(256)
    desc[0:4] = (0xABCD5432).to_bytes(4, "little")
    desc[16:16 + len(version)] = version
    desc[144:176] = bytes([elf_byte]) * 32
    img[0x20:0x20 + 256] = desc
    img[0x300:0x300 + len(board)] = board
    return signed(bytes(img))


def fake_assets(payload: bytes = b"phage faces and wake word models") -> bytes:
    """A signed assets image with the header the puck checks: files, 16-bit byte sum, length."""
    return signed(struct.pack("<III", 3, sum(payload) & 0xFFFF, len(payload)) + payload)


def manifest_for(app: bytes, assets: bytes, **overrides) -> dict:
    manifest = {
        "format": 1, "board": "puck-os", "build_id": "20261209-120000-" + app[0x20 + 144:0x20 + 150].hex(),
        "version": "2.6.0",
        "app": {"file": "xiaozhi.bin", "size": len(app), "sha256": hashlib.sha256(app).hexdigest(),
                "elf_sha256": app[0x20 + 144:0x20 + 176].hex()},
        "assets": {"file": "generated_assets.bin", "size": len(assets),
                   "sha256": hashlib.sha256(assets).hexdigest()},
    }
    manifest.update(overrides)
    return manifest


class ReleaseDir:
    """Points the server's data paths (release, devices.json) at a temporary directory."""

    NAMES = ("DATA_DIR", "RELEASE_DIR", "FIRMWARE_BIN", "ASSETS_BIN", "MANIFEST", "DEVICES_FILE")

    def __init__(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self._saved = {name: getattr(app_mod, name) for name in self.NAMES}
        app_mod.DATA_DIR = root
        app_mod.RELEASE_DIR = root / "release"
        app_mod.RELEASE_DIR.mkdir()
        app_mod.FIRMWARE_BIN = app_mod.RELEASE_DIR / "xiaozhi.bin"
        app_mod.ASSETS_BIN = app_mod.RELEASE_DIR / "generated_assets.bin"
        app_mod.MANIFEST = app_mod.RELEASE_DIR / "manifest.json"
        app_mod.DEVICES_FILE = root / "devices.json"
        app_mod._inspected.clear()
        app_mod._release_problem = None
        self.root = root

    def publish(self, elf_byte=NEW_BYTE, assets=None, manifest=True, **overrides):
        app = fake_app(elf_byte)
        assets = fake_assets() if assets is None else assets
        app_mod.FIRMWARE_BIN.write_bytes(app)
        app_mod.ASSETS_BIN.write_bytes(assets)
        if manifest:
            app_mod.MANIFEST.write_text(json.dumps(manifest_for(app, assets, **overrides)))
        return app, assets

    def close(self):
        for name, value in self._saved.items():
            setattr(app_mod, name, value)
        app_mod._inspected.clear()
        self._tmp.cleanup()


def make_ctx(devices=None):
    ctx = types.SimpleNamespace(
        settings=types.SimpleNamespace(public_host="127.0.0.1", port=8000, token="t",
                                       websocket_url="ws://127.0.0.1:8000/xiaozhi/v1/"),
        devices={} if devices is None else devices, watch_apps={}, reboot_to_update=False, snapshot_keys=set(),
        pending_tools=[], reboot_after_tools=False, watches=watchapp.Watches())
    for name in ("save_devices", "describe_firmware", "pucks_at", "note_app_sent", "note_assets_push", "pending_update",
                 "new_snapshot_key", "note_download_begun", "note_update_reboot", "_ignores_updates"):
        setattr(ctx, name, getattr(app_mod.Context, name).__get__(ctx))
    ctx._assets_wanted = app_mod.Context._assets_wanted
    return ctx


class FakeTransport:
    def __init__(self, sockname):
        self.sockname = sockname

    def get_extra_info(self, name):
        return self.sockname if name == "sockname" else None


class FakeRequest:
    def __init__(self, ctx, elf, board="puck-os", device=PUCK, sockname=None):
        self.app = {"ctx": ctx}
        self.transport = FakeTransport(sockname) if sockname else None
        self.headers = {"Device-Id": device}
        self.remote = PUCK_IP
        self._body = {"application": {"version": "2.6.0", "elf_sha256": elf}}
        if board:
            self._body["board"] = {"type": board, "name": board}

    async def json(self):
        return self._body


def local_request(ctx, query=None, **headers):
    headers = {"X-Puck-Debug": "1", "Host": "127.0.0.1:8000", **headers}
    return types.SimpleNamespace(app={"ctx": ctx}, remote="127.0.0.1", headers=headers, query=query or {})


class UpdateOffers(quick.Case):
    def setUp(self):
        self.release = ReleaseDir()
        self.addCleanup(self.release.close)
        self.release.publish(NEW_BYTE)
        self.ctx = make_ctx()

    async def check_in(self, elf, **kw):
        return (await self.config(elf, **kw))["firmware"]

    async def config(self, elf, **kw):
        resp = await app_mod.ota(FakeRequest(self.ctx, elf, **kw))
        return json.loads(resp.text)

    def pending(self, device=PUCK):
        return self.ctx.pending_update(device)

    def downloaded(self, elf=NEW):  # /puck/firmware.bin went out in full to the puck
        self.ctx.note_app_sent(PUCK_IP, elf)

    async def test_offer_then_installed(self):
        fw = await self.check_in(OLD)
        self.assertTrue(fw["url"].endswith("/puck/firmware.bin"))
        self.assertEqual(fw["force"], 1)
        self.downloaded()
        fw = await self.check_in(NEW)  # rebooted into the new build
        self.assertEqual(fw["url"], "")
        self.assertNotIn("offer", self.ctx.devices[PUCK])
        self.assertFalse(self.pending()["app"])

    async def test_an_offer_put_off_is_not_a_try(self):
        # A timer was running, so the puck didn't install: nothing was downloaded. Plugged in it asks every
        # two minutes, so counting these lost it the update after eight minutes of any timer.
        for _ in range(30):
            self.assertTrue((await self.check_in(OLD))["url"])
        self.assertEqual(self.ctx.devices[PUCK]["offer"]["tries"], 0)
        self.downloaded()  # then it did download it (one try), and the offer count starts over
        self.assertEqual(self.ctx.devices[PUCK]["offer"], {"elf": NEW, "tries": 1, "offers": 0})
        self.assertTrue((await self.check_in(OLD))["url"], "one failed install is not enough to give up")

    async def test_build_that_does_not_stick_is_not_offered_forever(self):
        for _ in range(app_mod.MAX_UPDATE_TRIES):
            self.assertTrue((await self.check_in(OLD))["url"])
            self.assertTrue(self.pending()["app"])
            self.downloaded()  # installed it, crashed, rolled back to OLD
        self.assertEqual((await self.check_in(OLD))["url"], "")  # came back again: give up
        self.assertFalse(self.pending()["app"], "would reboot the puck after every answer for nothing")
        self.release.publish(NEWER_BYTE)  # a fixed build gets its own tries
        self.assertTrue(self.pending()["app"])
        self.assertTrue((await self.check_in(OLD))["url"])

    async def test_a_build_that_never_downloads_stops_being_offered(self):
        for _ in range(app_mod.MAX_UNFINISHED_OFFERS):
            self.assertTrue((await self.check_in(OLD))["url"])
            self.ctx.note_download_begun(PUCK_IP, NEW)   # ...and the Wi-Fi gave out
        self.assertEqual((await self.check_in(OLD))["url"], "")
        self.assertFalse(self.pending()["app"], "a puck that can't download it would reboot forever")

    async def test_nor_is_a_puck_rebooted_for_ever_for_one_it_never_asks_for(self):
        await self.check_in(OLD)
        for _ in range(app_mod.MAX_UNFINISHED_OFFERS):
            self.assertTrue(self.pending()["app"])
            self.ctx.note_update_reboot(PUCK)
            self.assertTrue((await self.check_in(OLD))["url"])
        self.assertFalse(self.pending()["app"])
        self.assertEqual(app_mod._clean_record(self.ctx.devices[PUCK])["offer"]["reboots"], app_mod.MAX_UNFINISHED_OFFERS)

    async def test_an_unpaired_puck_that_could_not_believe_it_is_not_offered_one(self):
        """Only a signed answer or Funnel can hand it firmware: its offers ran out before it was paired."""
        await self.check_in(OLD)
        self.ctx.devices[PUCK].update(elf_sha256=OLD, net={"via": "lan", "sync": "", "ssids": ["Home"]})
        paired = {}
        self.ctx.away = types.SimpleNamespace(key_for=paired.get)
        self.assertFalse(self.pending()["app"], "it would be rebooted for nothing")
        paired[PUCK] = "k"
        self.assertTrue(self.pending()["app"])

    async def test_reset_offer_lets_it_try_again(self):
        for _ in range(app_mod.MAX_UPDATE_TRIES):
            await self.check_in(OLD)
            self.downloaded()
        self.assertEqual((await self.check_in(OLD))["url"], "")
        resp = await app_mod.reset_offer(local_request(self.ctx, {"device": PUCK.upper()}))
        self.assertIn(PUCK, resp.text)
        self.assertTrue((await self.check_in(OLD))["url"])
        with self.assertRaises(app_mod.web.HTTPNotFound):
            await app_mod.reset_offer(local_request(self.ctx, {"device": "00:00:00:00:00:00"}))

    async def test_request_update_says_which_pucks_gave_up(self):
        for _ in range(app_mod.MAX_UPDATE_TRIES):
            await self.check_in(OLD)
            self.downloaded()
        await self.check_in(OLD)
        text = (await app_mod.request_update(local_request(self.ctx))).text
        self.assertNotIn("runs it already", text)
        self.assertIn("reset-offer", text)
        self.assertFalse(self.ctx.reboot_to_update, "rebooting it would only be offered nothing")
        await self.check_in(NEW)
        text = (await app_mod.request_update(local_request(self.ctx))).text
        self.assertIn("every known puck runs it already", text)

    async def test_simulator_is_not_recorded_or_updated(self):
        fw = await self.check_in("", board=None, device="sim:00:00:00:00:01")
        self.assertEqual(fw["url"], "")
        self.assertEqual(self.ctx.devices, {})

    async def test_other_board_is_not_offered_this_build(self):
        fw = await self.check_in(OLD, board="waveshare-s3-touch-amoled-1.75")
        self.assertEqual(fw["url"], "")
        self.assertFalse(self.pending()["app"])

    async def test_the_app_goes_first_then_its_assets(self):
        await self.check_in(OLD)
        self.ctx.devices[PUCK]["assets_sha256"] = "0" * 64
        self.assertEqual(self.pending(), {"app": True, "assets": None},
                         "never new assets under the old app: it may not be able to load them")
        self.downloaded()
        await self.check_in(NEW)
        pending = self.pending()
        self.assertFalse(pending["app"])
        self.assertTrue(pending["assets"].endswith("/puck/assets.bin"))

    async def test_unknown_assets_are_pushed_once(self):
        await self.check_in(NEW)  # first time seen: which assets it has is unknown
        self.assertNotIn("assets_sha256", self.ctx.devices[PUCK])
        self.assertTrue(self.pending()["assets"])
        self.ctx.note_assets_push(PUCK)
        self.assertIsNone(self.pending()["assets"])

    async def test_stale_assets_stop_being_pushed(self):
        await self.check_in(NEW)
        self.ctx.devices[PUCK]["assets_sha256"] = "0" * 64
        for _ in range(app_mod.MAX_UPDATE_TRIES):
            self.assertTrue(self.pending()["assets"])
            self.ctx.note_assets_push(PUCK)
        self.assertIsNone(self.pending()["assets"], "the puck would be rebooted after every answer")

    async def test_usb_flash_marks_that_puck_only(self):
        other = "aa:bb:cc:dd:ee:ff"
        await self.check_in(OLD)
        await self.check_in(OLD, device=other)
        sha = "1" * 64
        resp = await app_mod.mark_flashed(local_request(self.ctx, {"device": PUCK.upper(), "assets": sha}))
        self.assertIn(PUCK, resp.text)
        self.assertEqual(self.ctx.devices[PUCK]["assets_sha256"], sha)
        self.assertNotIn("assets_sha256", self.ctx.devices[other])
        # a puck the server hasn't heard from yet gets a record
        new_puck = "11:22:33:44:55:66"
        await app_mod.mark_flashed(local_request(self.ctx, {"device": new_puck, "assets": sha}))
        self.assertEqual(self.ctx.devices[new_puck], {"board": "puck-os", "assets_sha256": sha})
        for query in ({"device": PUCK}, {"assets": sha}, {"device": "puck", "assets": sha},
                      {"device": PUCK, "assets": "xyz"}):
            with self.assertRaises(app_mod.web.HTTPBadRequest):
                await app_mod.mark_flashed(local_request(self.ctx, query))
        for remote, headers in (("192.168.1.30", {}),            # not this machine
                                ("127.0.0.1", {"X-Puck-Debug": ""}),  # e.g. a web page in the browser
                                ("127.0.0.1", {"Host": "rebind.example:8000"})):  # DNS rebinding
            req = local_request(self.ctx, {"device": PUCK, "assets": sha}, **headers)
            req.remote = remote
            with self.assertRaises(app_mod.web.HTTPForbidden):
                await app_mod.mark_flashed(req)

    async def test_urls_use_the_address_the_puck_reached(self):
        # The service started before Wi-Fi was up, so its startup guess is 127.0.0.1: the puck
        # must still be sent to the address it actually reached, never to itself.
        cfg = await self.config(OLD, sockname=("192.168.1.10", 8000))
        self.assertEqual(cfg["websocket"]["url"], "ws://192.168.1.10:8000/xiaozhi/v1/")
        self.assertEqual(cfg["firmware"]["url"], "http://192.168.1.10:8000/puck/firmware.bin")
        cfg = await self.config(NEW, sockname=("::ffff:10.0.0.7", 8000, 0, 0))
        self.assertEqual(cfg["websocket"]["url"], "ws://10.0.0.7:8000/xiaozhi/v1/")
        cfg = await self.config(NEW, sockname=("127.0.0.1", 8000))  # devsim on this laptop
        self.assertEqual(cfg["websocket"]["url"], "ws://127.0.0.1:8000/xiaozhi/v1/")
        cfg = await self.config(NEW, sockname=("fd00::5", 8000, 0, 0))
        self.assertEqual(cfg["websocket"]["url"], "ws://[fd00::5]:8000/xiaozhi/v1/")


class ReleaseChecks(unittest.TestCase):
    """A release is offered only when it is complete and consistent."""

    def setUp(self):
        self.release = ReleaseDir()
        self.addCleanup(self.release.close)

    def test_a_consistent_release_is_offered(self):
        app, assets = self.release.publish(NEW_BYTE)
        release = app_mod.current_release()
        self.assertEqual(release["app"]["elf_sha256"], NEW)
        self.assertEqual(release["app"]["sha256"], hashlib.sha256(app).hexdigest())
        self.assertEqual(release["assets"]["sha256"], hashlib.sha256(assets).hexdigest())
        self.assertEqual(release["version"], "2.6.0")

    def test_nothing_published_or_no_manifest(self):
        self.assertIsNone(app_mod.current_release())
        self.release.publish(NEW_BYTE, manifest=False)  # files from an older flash-puck.sh
        self.assertIsNone(app_mod.current_release())

    def test_files_that_do_not_match_the_manifest_are_not_offered(self):
        self.release.publish(NEW_BYTE)
        app_mod.ASSETS_BIN.write_bytes(fake_assets(b"assets from another build"))  # mid-publish
        self.assertIsNone(app_mod.current_release())
        self.release.publish(NEW_BYTE)
        app_mod.FIRMWARE_BIN.write_bytes(fake_app(NEWER_BYTE))
        self.assertIsNone(app_mod.current_release())
        self.release.publish(NEW_BYTE)
        manifest = json.loads(app_mod.MANIFEST.read_text())
        manifest["app"]["elf_sha256"] = NEWER
        app_mod.MANIFEST.write_text(json.dumps(manifest))
        self.assertIsNone(app_mod.current_release())

    def test_damaged_or_wrong_files_are_not_offered_even_with_a_matching_manifest(self):
        good = fake_assets()
        truncated = good[:-5]
        bad_sum = good[:4] + struct.pack("<I", 0) + good[8:]
        unsigned = good[:-4096].rstrip(b"\xff")  # a puck would replace its assets with nothing
        longer = struct.pack("<III", 3, 0, 9000) + good[12:]  # more than the signature covers
        for assets in (truncated, bad_sum, b"short", unsigned, longer):
            self.release.publish(NEW_BYTE, assets=assets)
            self.assertIsNone(app_mod.current_release(), assets[:16])
        payload = b"\x01" * (app_mod.FLASH_MAP_LIMIT - app_mod.ASSETS_OFFSET)  # ends past 16 MB
        self.release.publish(NEW_BYTE, assets=fake_assets(payload))
        self.assertIsNone(app_mod.current_release())
        unsigned_app = fake_app(NEW_BYTE)[:0x400]  # a puck would refuse it, attempt after attempt
        self.release.publish(NEW_BYTE)
        app_mod.FIRMWARE_BIN.write_bytes(unsigned_app)
        app_mod.MANIFEST.write_text(json.dumps(manifest_for(unsigned_app, fake_assets())))
        self.assertIsNone(app_mod.current_release(), "an unsigned app")
        app = fake_app(NEW_BYTE, board=b"waveshare")
        self.release.publish(NEW_BYTE)
        app_mod.FIRMWARE_BIN.write_bytes(app)
        app_mod.MANIFEST.write_text(json.dumps(manifest_for(app, fake_assets())))
        self.assertIsNone(app_mod.current_release(), "a build for another board")
        for broken in ("{", "[]", json.dumps({"board": "puck-os", "app": {}, "assets": {}})):
            app_mod.MANIFEST.write_text(broken)
            self.assertIsNone(app_mod.current_release(), broken)

    def test_files_are_read_once_until_they_change(self):
        reads = []
        saved = app_mod._assets_facts

        def counting(data):
            reads.append(len(data))
            return saved(data)

        app_mod._assets_facts = counting
        self.addCleanup(setattr, app_mod, "_assets_facts", saved)
        self.release.publish(NEW_BYTE)
        for file in self.release.root.glob("release/*"):   # (a while ago: one of just now is read again, record.looks)
            os.utime(file, (time.time() - 60,) * 2)
        for _ in range(3):
            self.assertIsNotNone(app_mod.current_release())
        self.assertEqual(len(reads), 1)
        self.release.publish(NEW_BYTE, assets=fake_assets(b"new phage images"))
        self.assertIsNotNone(app_mod.current_release())
        self.assertEqual(len(reads), 2)


class Downloads(quick.Case):
    """The HTTP side, through a real aiohttp server on a random local port."""

    async def asyncSetUp(self):
        from aiohttp.test_utils import TestClient, TestServer
        self.release = ReleaseDir()
        self.app_bytes, self.assets_bytes = self.release.publish(NEW_BYTE, assets=fake_assets(b"A" * 300_000))
        self.sha = hashlib.sha256(self.assets_bytes).hexdigest()
        self.ctx = make_ctx({
            PUCK: {"board": "puck-os", "elf_sha256": NEW, "assets_sha256": "0" * 64, "ip": "127.0.0.1"},
            "other": {"board": "puck-os", "elf_sha256": NEW, "assets_sha256": "0" * 64, "ip": "10.9.9.9"}})
        self.client = TestClient(TestServer(app_mod.build_app(self.ctx, warm_up=False)))
        await self.client.start_server()

    async def asyncTearDown(self):
        await self.client.close()
        self.release.close()

    async def test_assets_count_as_installed_only_after_a_full_get_by_that_puck(self):
        resp = await self.client.head("/puck/assets.bin")
        self.assertEqual(resp.status, 200)
        self.assertEqual(self.ctx.devices[PUCK]["assets_sha256"], "0" * 64, "a HEAD isn't a download")
        resp = await self.client.get("/puck/assets.bin")
        self.assertEqual(await resp.read(), self.assets_bytes)
        self.assertEqual(self.ctx.devices[PUCK]["assets_sha256"], self.sha)
        self.assertEqual(self.ctx.devices["other"]["assets_sha256"], "0" * 64, "only the puck that fetched")

    async def test_a_firmware_try_is_counted_when_it_is_fully_sent(self):
        self.ctx.devices[PUCK]["elf_sha256"] = OLD
        resp = await self.client.head("/puck/firmware.bin")
        self.assertEqual(resp.status, 200)
        self.assertNotIn("offer", self.ctx.devices[PUCK], "a HEAD isn't an install attempt")
        resp = await self.client.get("/puck/firmware.bin")
        self.assertEqual(await resp.read(), self.app_bytes)
        self.assertEqual(self.ctx.devices[PUCK]["offer"], {"elf": NEW, "tries": 1, "offers": 0})
        self.assertNotIn("offer", self.ctx.devices["other"])

    async def test_a_file_replaced_after_the_check_is_not_served(self):
        saved = app_mod.current_release
        release = saved()
        release["assets"]["sha256"] = "f" * 64  # what was checked is no longer what's on disk
        app_mod.current_release = lambda: release
        try:
            resp = await self.client.get("/puck/assets.bin")
        finally:
            app_mod.current_release = saved
        self.assertEqual(resp.status, 503)
        self.assertEqual(self.ctx.devices[PUCK]["assets_sha256"], "0" * 64)

    async def test_nothing_is_served_without_a_complete_release(self):
        app_mod.MANIFEST.unlink()
        for path in ("/puck/firmware.bin", "/puck/assets.bin"):
            self.assertEqual((await self.client.get(path)).status, 404)

    async def test_screenshot_upload_needs_the_one_time_key(self):
        import aiohttp

        def form():
            f = aiohttp.FormData()
            f.add_field("file", b"\xff\xd8jpeg", filename="s.jpg", content_type="image/jpeg")
            return f
        resp = await self.client.post("/puck/snapshot", data=form())
        self.assertEqual(resp.status, 403)
        key = self.ctx.new_snapshot_key()
        resp = await self.client.post(f"/puck/snapshot?key={key}", data=form())
        self.assertEqual(resp.status, 200)
        resp = await self.client.post(f"/puck/snapshot?key={key}", data=form())
        self.assertEqual(resp.status, 403, "a key works once")

    async def test_debug_endpoints_need_post_the_header_and_a_local_host(self):
        self.ctx.snapshots_wanted = 0
        resp = await self.client.get("/puck/debug/snapshot?count=1")
        self.assertEqual(resp.status, 405)
        resp = await self.client.post("/puck/debug/snapshot?count=1")
        self.assertEqual(resp.status, 403)
        h = {"X-Puck-Debug": "1"}
        resp = await self.client.post("/puck/debug/snapshot?count=1", headers=h)
        self.assertEqual(resp.status, 200)
        for host, status in (("localhost:8000", 200), ("[::1]:8000", 200), ("127.0.0.1", 200),
                             ("rebind.example:8000", 403), ("192.168.1.10:8000", 403)):
            resp = await self.client.post("/puck/debug/snapshot?count=1", headers={**h, "Host": host})
            self.assertEqual(resp.status, status, host)

    async def test_device_records_are_capped(self):
        for i in range(40):
            body = {"application": {"version": "2.6.0", "elf_sha256": OLD}, "board": {"type": "puck-os"}}
            await self.client.post("/xiaozhi/ota/", json=body, headers={"Device-Id": f"fake:{i}"})
        self.assertLessEqual(len(self.ctx.devices), app_mod.MAX_DEVICES)
        resp = await self.client.post("/xiaozhi/ota/", data="[1, 2]")
        self.assertEqual(resp.status, 200, "a non-object body must not be a server error")

    async def test_a_failed_save_keeps_the_file_and_still_answers_the_check_in(self):
        self.assertTrue(self.ctx.save_devices())
        before = app_mod.DEVICES_FILE.read_text()
        saved_replace = app_mod.os.replace
        app_mod.os.replace = lambda *a: (_ for _ in ()).throw(OSError(28, "No space left on device"))
        try:
            self.ctx.devices[PUCK]["elf_sha256"] = OLD
            self.assertFalse(self.ctx.save_devices())
            body = {"application": {"version": "2.6.0", "elf_sha256": OLD}, "board": {"type": "puck-os"}}
            resp = await self.client.post("/xiaozhi/ota/", json=body, headers={"Device-Id": PUCK})
            self.assertEqual(resp.status, 200, "a fresh build that can't check in rolls itself back")
            self.assertTrue((await resp.json())["firmware"]["url"].endswith("/puck/firmware.bin"))
        finally:
            app_mod.os.replace = saved_replace
        self.assertEqual(app_mod.DEVICES_FILE.read_text(), before)
        self.assertEqual(list(app_mod.DEVICES_FILE.parent.glob("*.tmp")), [])


class QueuedTools(quick.Case):
    async def test_debug_tool_queue_takes_only_allowlisted_well_typed_calls(self):
        from aiohttp.test_utils import TestClient, TestServer
        from puck_server.app import build_app
        ctx = types.SimpleNamespace(pending_tools=[], reboot_after_tools=False)
        client = TestClient(TestServer(build_app(ctx, warm_up=False)))
        await client.start_server()
        try:
            r = await client.post("/puck/debug/tool", json={"name": "self.audio.set_processing"})
            self.assertEqual(r.status, 403)  # no header
            h = {"X-Puck-Debug": "1"}
            for body in ({"name": "rm -rf"}, {"name": "self.reboot"},
                         {"name": "self.upgrade_firmware", "arguments": {"url": "http://evil/x.bin"}},
                         {"name": "self.assets.set_download_url", "arguments": {"url": "http://evil/a.bin"}},
                         {"name": "self.audio.set_processing", "arguments": {"noise_suppression": "yes"}},
                         {"name": "self.audio.set_mic_gain", "arguments": {"gain_x10": 500}},
                         {"name": "self.audio.set_mic_gain", "arguments": {"gain_x10": True}},
                         {"name": "self.wakeword.tune", "arguments": {"threshold": 20}},
                         {"name": "self.timer.list", "arguments": [1]},
                         {"name": "self.firmware.rollback", "arguments": {"to": "ota_1"}},
                         {"name": "self.power.status", "reboot": "yes"},
                         {"name": "self.wakeword.gate", "arguments": {"mode": "sometimes"}},
                         {"name": "self.wakeword.gate", "arguments": {"mode": 1}},
                         [1, 2]):
                r = await client.post("/puck/debug/tool", json=body, headers=h)
                self.assertEqual(r.status, 400, body)
            # the way back from a build that boots but doesn't work, with no cable
            r = await client.post("/puck/debug/tool", headers=h,
                                  json={"name": "self.firmware.rollback", "arguments": {}})
            self.assertEqual(r.status, 200)
            self.assertEqual(ctx.pending_tools, [("self.firmware.rollback", {})])
            ctx.pending_tools.clear()
            # gating the wake word on USB too, to compare it with non-stop
            r = await client.post("/puck/debug/tool", headers=h,
                                  json={"name": "self.wakeword.gate", "arguments": {"mode": "always"}})
            self.assertEqual(r.status, 200)
            self.assertEqual(ctx.pending_tools, [("self.wakeword.gate", {"mode": "always"})])
            ctx.pending_tools.clear()
            r = await client.post("/puck/debug/tool", data="{not json", headers=h)
            self.assertEqual(r.status, 400)
            self.assertEqual(ctx.pending_tools, [])
            r = await client.post("/puck/debug/tool", headers=h, json={
                "name": "self.audio.set_processing", "arguments": {"noise_suppression": True}, "reboot": True})
            self.assertEqual(r.status, 200)
            r = await client.post("/puck/debug/tool", headers=h, json={
                "name": "self.wakeword.tune", "arguments": {"threshold_pct": 25, "duration_ms": 2500}})
            self.assertEqual(r.status, 200)
            self.assertEqual(ctx.pending_tools, [("self.audio.set_processing", {"noise_suppression": True}),
                                                 ("self.wakeword.tune", {"threshold_pct": 25, "duration_ms": 2500})])
            self.assertTrue(ctx.reboot_after_tools)
        finally:
            await client.close()


class DeviceLogFile(unittest.TestCase):
    def test_lines_are_stamped_uncoloured_and_rotated(self):
        from puck_server.devicelog import DeviceLog
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "logs" / "puck.log"
            dl = DeviceLog(path, max_bytes=200)
            dl.datagram_received(b"\x1b[0;32mI (1234) CustomWakeWord: Custom wake word detected\x1b[0m\n",
                                 ("192.168.1.20", 1234))
            text = path.read_text()
            self.assertIn("192.168.1.20 I (1234) CustomWakeWord: Custom wake word detected", text)
            self.assertNotIn("\x1b", text)
            for _ in range(10):
                dl.datagram_received(b"I (1) x: " + b"y" * 50, ("192.168.1.20", 1))
            self.assertTrue((path.parent / "puck.log.1").exists(), "rotated at the size limit")
            self.assertLess(path.stat().st_size, 200)
            dl.close()


if __name__ == "__main__":
    unittest.main()
