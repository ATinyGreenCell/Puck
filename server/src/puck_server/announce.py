"""Puck says where it is on the home network, as printers do (mDNS, "_puck._tcp"): a watch on the same Wi-Fi finds it
without anyone typing an address, and finds it again when its address changes.

What it says, to anyone on that network: that a Puck is here, at this address and port, and a short id (a hash of the
server's token, which can't be turned back into it) so a watch can tell its own Puck from another. Nothing else: no
name of yours, nothing you said. PUCK_ANNOUNCE=off says nothing; watches then need the address typed in.

Only at home (homenet.py): a laptop at a cafe says nothing about itself there. Only on the interface of the default
route -- not docker's bridges, not Tailscale's. And kept up (Keeper): asked every minute which network this is and
what its address is, it announces again when the address changes, and stops when it leaves home. The id tells a
watch which Puck is its own; it proves nothing (anyone can repeat it), which is why a paired watch believes only
answers signed with its own key.
"""

import asyncio
import hashlib
import ipaddress
import logging
import os
import socket

from . import homenet

log = logging.getLogger(__name__)

SERVICE = "_puck._tcp.local."
EVERY_S = 60.0   # how often the network is looked at again


def enabled() -> bool:
    return os.environ.get("PUCK_ANNOUNCE", "on").strip().lower() not in ("0", "off", "no", "false")


def server_id(token: str) -> str:
    return hashlib.sha256(("puck-announce:" + token).encode()).hexdigest()[:12]


def info(ip: str, port: int, token: str, version: str = "1"):
    """What is announced, as zeroconf has it."""
    from zeroconf.asyncio import AsyncServiceInfo
    sid = server_id(token)
    return AsyncServiceInfo(
        SERVICE, f"Puck {sid[:4]}.{SERVICE}",
        addresses=[ipaddress.ip_address(ip).packed], port=port,
        properties={"v": version, "id": sid, "path": "/xiaozhi/ota/"},
        server=f"puck-{sid[:8]}.local.")


class Announcer:
    def __init__(self) -> None:
        self._zc = None
        self._info = None
        self.quiet = False   # (a failure the log has already said: not again)

    async def start(self, ip: str, port: int, token: str) -> bool:
        """Announce this address, on the interface that has it and no other."""
        if not enabled():
            log.info("not announcing Puck on the network (PUCK_ANNOUNCE=off): watches need its address typed in")
            return False
        try:
            ipaddress.ip_address(ip)
        except ValueError:
            if not self.quiet:
                log.warning("not announcing Puck: %r isn't an address on the network", ip)
            return False
        if ipaddress.ip_address(ip).is_loopback:
            if not self.quiet:
                log.warning("not announcing Puck: it has no address on a network yet (%s)", ip)
            return False
        try:
            from zeroconf import IPVersion
            from zeroconf.asyncio import AsyncZeroconf
            self._zc = AsyncZeroconf(interfaces=[ip], ip_version=IPVersion.V4Only)
            self._info = info(ip, port, token)
            await self._zc.async_register_service(self._info, allow_name_change=True)
        except Exception as e:  # noqa: BLE001 -- another responder holding the port, no network: say so, go on
            if not self.quiet:
                log.warning("couldn't announce Puck on the network (%s: %s): watches need its address typed in",
                            type(e).__name__, e)
            await self.stop()
            return False
        log.info("announced on the home network as %s at %s:%d (watches find it there)", self._info.name, ip, port)
        return True

    async def stop(self) -> None:
        if self._zc is not None:
            try:
                if self._info is not None:
                    await self._zc.async_unregister_service(self._info)
                await self._zc.async_close()
            except Exception:  # noqa: BLE001 -- shutting down: nothing left to tell
                pass
        self._zc, self._info = None, None


class Keeper:
    """Where Puck is, kept up for the server: every EVERY_S, whether the network is home (ctx.at_home, which the config
    check and the voice channel read before handing out or taking the shared token) and the announcement to match --
    made again at a new address, and gone off home."""

    def __init__(self, ctx, port: int, token: str, fixed: str = "") -> None:
        self.ctx, self.port, self.token = ctx, port, token
        self.fixed = fixed           # PUCK_PUBLIC_HOST, when set: the address to announce, whatever the route says
        self.home = homenet.Home()
        self.announcer = Announcer()
        self.said: tuple[bool, str] | None = None   # (announced, at which address) as things stand
        self._failed_at: str | None = None           # the address an announcement last failed at
        self.at_home: bool | None = None
        self._task: asyncio.Task | None = None

    async def start(self) -> None:
        self._task = asyncio.create_task(self._every_minute())   # (first: a first look that fails is tried again)
        await self.check()

    async def _every_minute(self) -> None:
        while True:
            await asyncio.sleep(EVERY_S)
            try:
                await self.check()
            except Exception:  # noqa: BLE001 -- the next minute tries again
                log.exception("couldn't look at the network")

    async def check(self) -> None:
        net = await asyncio.to_thread(homenet.current)
        home = self.home.at_home(net)
        if home != self.at_home:
            if home:
                log.info("on a home network%s: announcing Puck, and any device here may ask it for a token",
                         f" (router {net.mac})" if net.mac else "")
            else:
                log.warning("not on a home network (router %s): not announcing Puck, and only paired devices get a "
                            "token here (tools/puck homenet --here makes this network home)", net.mac)
        self.at_home = self.ctx.at_home = home
        address = self.fixed or net.address or homenet.lan_ip()
        want = (home and enabled(), address)
        if want == self.said:
            return
        await self.announcer.stop()
        if want[0]:
            if self.said is not None and self.said[0] and self.said[1] != address:
                log.info("Puck's address changed (%s -> %s): announcing the new one", self.said[1], address)
            self.announcer.quiet = address == self._failed_at   # (why it failed is said once, not every minute)
            if not await self.announcer.start(address, self.port, self.token):
                self._failed_at, self.said = address, None   # (tried again next minute: no network yet, a busy port)
                return
        self._failed_at = None
        self.said = want

    async def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        await self.announcer.stop()


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()
