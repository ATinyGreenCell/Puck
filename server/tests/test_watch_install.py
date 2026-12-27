"""tools/watch-install: what it says when the watch isn't there, or is and lets nobody in (with an adb that is made up); and
tools/watch-publish: the app gets to where Puck's server is, whole, or not at all (with an ssh that stays here)."""
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import small_apk

TOOL = Path(__file__).resolve().parents[2] / "tools" / "watch-install"

ADB = """#!/bin/bash
echo "$*" >> "$(dirname "$0")/said"
case "$*" in
    "mdns services") echo "List of discovered mdns services"; cat "$(dirname "$0")/there" ;;
    "connect "*) echo "failed to connect to $2" ;;
    "devices"*) echo "List of devices attached"; cat "$(dirname "$0")/in" ;;
    "-s "*getprop*) [[ $2 == phone* ]] && echo nosdcard || echo watch,nosdcard ;;
    "-s "*" install "*) cat "$(dirname "$0")/refuses" 2>/dev/null && exit 1; exit 0 ;;
    *"dumpsys package"*|"-s "*) [[ "$*" == *"appops get"* ]] && echo "REQUEST_INSTALL_PACKAGES: allow"; [[ "$*" == *versionName* || "$*" == *"dumpsys package"* ]] && echo "    versionName=9.9.9"; exit 0 ;;
esac
"""


@unittest.skipUnless(TOOL.exists(), "the tools aren't here")
class Installing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        apk = self.d / "watch/app/build/outputs/apk/release/app-release.apk"
        apk.parent.mkdir(parents=True)
        apk.write_bytes(b"an app")
        (self.d / "tools").mkdir()
        (self.d / "tools/watch-install").write_text(TOOL.read_text(encoding="utf-8"), encoding="utf-8")
        self.bin = self.d / "bin"
        self.bin.mkdir()
        # (its pauses are over at once, and counted)
        for name, text in (("adb", ADB), ("sleep", '#!/bin/bash\necho "sleep $*" >> "$(dirname "$0")/said"\n')):
            (self.bin / name).write_text(text)
            (self.bin / name).chmod(0o755)
        self.there()

    def there(self, address="", let_in=""):
        (self.bin / "there").write_text(f"adb-XYZ\t_adb-tls-connect._tcp\t{address}\n" if address else "")
        (self.bin / "in").write_text(f"{let_in}\tdevice\n" if let_in else "")

    def run_it(self, *a):
        r = subprocess.run(["bash", str(self.d / "tools/watch-install"), *a], capture_output=True, text=True, timeout=30,
                           env={"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.d)})
        return r.returncode, r.stdout + r.stderr

    def said(self):
        return (self.bin / "said").read_text().splitlines()

    def open_port(self):
        s = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(s.close)
        return f"127.0.0.1:{s.getsockname()[1]}"

    def test_no_watch(self):
        self.assertEqual(self.run_it(), (1, "the watch isn't there: wake it, and check Wireless debugging\n"))

    def test_one_that_sleeps_is_not_there(self):
        with socket.create_server(("127.0.0.1", 0)) as s:
            gone = f"127.0.0.1:{s.getsockname()[1]}"
        self.there(gone)
        self.assertEqual(self.run_it(), (1, "the watch isn't there: wake it, and check Wireless debugging\n"))

    def test_one_that_lets_nobody_in_has_to_be_paired(self):
        self.there(self.open_port())
        how, text = self.run_it()
        self.assertEqual(how, 3)
        self.assertIn("doesn't let this computer in", text)
        self.assertIn("Pair new device", text)

    def test_and_is_not_waited_for_all_day(self):
        self.there(self.open_port())
        how, text = self.run_it("--wait")
        self.assertEqual(how, 3)
        self.assertEqual(text.count("doesn't let this computer in"), 1)
        self.assertEqual(self.said().count("sleep 10"), 2)

    def test_one_that_is_in_gets_the_app(self):
        self.there(self.open_port(), let_in="adb-XYZ._adb-tls-connect._tcp")
        how, text = self.run_it("--wait")
        self.assertEqual((how, text.strip()), (0, "versionName=9.9.9"))
        said = self.said()
        put_in = next(i for i, x in enumerate(said) if " install -r " in x)
        # What only a computer can allow, each time: that it puts its own updates in, and comes back up by itself.
        for op in ("REQUEST_INSTALL_PACKAGES", "SYSTEM_ALERT_WINDOW"):
            self.assertIn(f"-s adb-XYZ._adb-tls-connect._tcp shell appops set net.puck.watch {op} allow", said[put_in:])
        self.assertTrue(any("pm grant net.puck.watch android.permission.ACCESS_LOCAL_NETWORK" in x for x in said[put_in:]), said)

    def test_a_watch_that_won_t_have_it_is_told_of(self):
        self.there(self.open_port(), let_in="adb-XYZ._adb-tls-connect._tcp")
        adb = self.bin / "adb"
        adb.write_text(ADB.replace("esac", "esac").replace('case "$*"', '[[ "$*" == *"appops get"* ]] && { echo "Default mode: default"; exit; }\ncase "$*"', 1))
        how, text = self.run_it()
        self.assertEqual(how, 0)
        self.assertIn("won't come over the air", text)

    def test_a_phone_on_the_same_computer_gets_nothing(self):
        self.there(let_in="phone123")
        self.assertEqual(self.run_it(), (1, "the watch isn't there: wake it, and check Wireless debugging\n"))
        self.there(let_in="phone123\tdevice\n192.0.2.7:5555")
        self.assertEqual(self.run_it()[0], 0)
        self.assertEqual({x.split()[1] for x in self.said() if " install " in x or " appops " in x}, {"192.0.2.7:5555"})

    def test_android_won_t_have_this_app(self):
        """It said that the watch wasn't there, and waited for it all day."""
        self.there(let_in="192.0.2.7:5555")
        for android, says in (("Failure [INSTALL_FAILED_VERSION_DOWNGRADE: Downgrade detected]", "there is a newer one on it"),
                              ("Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: signatures do not match]", "signed with another key"),
                              ("Failure [INSTALL_PARSE_FAILED_NOT_APK]", "INSTALL_PARSE_FAILED_NOT_APK")):
            with self.subTest(android):
                (self.bin / "refuses").write_text(f"adb: failed to install puck-watch.apk: {android}\n")
                how, text = self.run_it("--wait")
                self.assertEqual(how, 4, text)
                self.assertIn("doesn't take this app: ", text)
                self.assertIn(says, text)
        (self.bin / "refuses").write_text("adb: device offline\n")   # (that may well be another one in ten seconds)
        self.assertEqual(self.run_it()[0], 1)
        self.assertFalse(any("appops set" in x for x in self.said()))

    def test_another_app_than_the_one_built_here(self):
        self.there(self.open_port(), let_in="adb-XYZ._adb-tls-connect._tcp")
        other = self.d / "from-a-release.apk"
        self.assertEqual(self.run_it(str(other))[0], 1)
        self.assertIn("isn't there", self.run_it(str(other))[1])
        other.write_bytes(b"another app")
        self.assertEqual(self.run_it(str(other))[0], 0)
        self.assertEqual(self.run_it("--what")[0], 2)

    def test_never_one_that_was_built_for_a_virtual_watch(self):
        """It would look for Puck where the real watch has none, for good: no update could reach it any more."""
        self.there(self.open_port(), let_in="adb-XYZ._adb-tls-connect._tcp")
        built = self.d / "watch/app/build/outputs/apk/release/app-release.apk"
        built.write_bytes(small_apk.make(looks=("10.0.2.2:8110", "https://10.0.2.2:8443")))
        how, text = self.run_it("--wait")
        self.assertEqual((how, "built for a virtual watch" in text), (1, True), text)
        self.assertFalse((self.bin / "said").exists() and any(" install " in x for x in self.said()))
        built.write_bytes(small_apk.make(looks=("192.0.2.7:8000", "https://name.tailnet.ts.net")))
        self.assertEqual(self.run_it("--wait")[0], 0)


PUBLISH = TOOL.with_name("watch-publish")
SRC = TOOL.parents[1] / "server" / "src"


@unittest.skipUnless(PUBLISH.exists(), "the tools aren't here")
class Publishing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.box = self.d / "it's the box"      # (a folder whose name has to be quoted)
        (self.box / "server/.venv/bin").mkdir(parents=True)
        (self.box / "puck.env").write_text(f"PUCK_DATA_DIR={self.d / 'data'}\nPUCK_NOTEBOOK_DIR={self.d / 'notebook'}\n")
        python = self.box / "server/.venv/bin/python"
        python.write_text(f'#!/bin/sh\nPYTHONPATH={SRC} exec {sys.executable} "$@"\n')
        python.chmod(0o755)
        self.bin = self.d / "bin"
        self.bin.mkdir()
        (self.bin / "ssh").write_text('#!/bin/bash\necho "$*" >> "$(dirname "$0")/said"\nexec sh -c "${!#}"\n')   # (what is to run there: here)
        (self.bin / "ssh").chmod(0o755)
        self.apk = self.d / "puck.apk"

    def run_it(self, *a, box=True, **more):
        env = {"PATH": f"{self.bin}:/usr/bin:/bin", "HOME": str(self.d), "ANDROID_HOME": str(self.d), **more}
        if box:
            env |= {"BOX": "puck@box", "BOX_SSH_PORT": "3588", "BOX_DIR": str(self.box)}
        r = subprocess.run(["bash", str(PUBLISH), *a], capture_output=True, text=True, timeout=60, env=env)
        return r.returncode, r.stdout + r.stderr

    def there(self):
        found = list(self.d.rglob("puck-watch.apk"))
        return found[0].read_bytes() if found else None

    def test_published_looked_at_and_taken_back(self):
        data = small_apk.make(version="1.0.1", code=2)
        self.apk.write_bytes(data)
        how, said = self.run_it(str(self.apk))
        self.assertEqual(how, 0, said)
        self.assertIn("The watch app 1.0.1 (2) is published", said)
        self.assertEqual(self.there(), data)
        self.assertIn("-p 3588 -o BatchMode=yes puck@box", (self.bin / "said").read_text())
        self.assertIn("1.0.1 (2) is published, made for Android's API 37", self.run_it("--status")[1])
        self.assertEqual(self.run_it("--withdraw")[0], 0)
        self.assertIsNone(self.there())

    def test_what_isn_t_one_changes_nothing(self):
        self.assertEqual(self.run_it(str(self.apk))[0], 1)       # (no such file)
        data = small_apk.make(version="1.0.1", code=2)
        self.apk.write_bytes(data)
        self.run_it(str(self.apk))
        self.apk.write_bytes(small_apk.make(version="1.0.2", code=3)[:-100])
        how, said = self.run_it(str(self.apk))
        self.assertEqual(how, 1)
        self.assertIn("Not published", said)
        self.assertEqual(self.there(), data)
        self.assertEqual([self.run_it(*odd)[0] for odd in (("--what",), (str(self.apk), "x"), ("--status", "x"), ("",))], [2, 2, 2, 2])

    def test_named_from_where_they_stand(self):
        """...on this machine too, where the server is in another folder than they are."""
        tools = self.box / "tools"
        tools.mkdir()
        (tools / "watch-publish").write_text(PUBLISH.read_text(encoding="utf-8"), encoding="utf-8")
        (self.d / ".config/puck").mkdir(parents=True)
        (self.d / ".config/puck/puck.env").write_text((self.box / "puck.env").read_text())
        self.apk.write_bytes(small_apk.make(version="1.0.1", code=2))
        r = subprocess.run(["bash", str(tools / "watch-publish"), "puck.apk"], cwd=self.d, capture_output=True, text=True, timeout=60,
                           env={"PATH": "/usr/bin:/bin", "HOME": str(self.d), "ANDROID_HOME": str(self.d)})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.there(), self.apk.read_bytes())

    def test_one_whose_signature_android_s_own_tool_refuses(self):
        tool = self.d / "build-tools/37.0.0/apksigner"
        tool.parent.mkdir(parents=True)
        tool.write_text('#!/bin/sh\necho "DOES NOT VERIFY"\nexit 1\n')
        tool.chmod(0o755)
        self.apk.write_bytes(small_apk.make(version="1.0.1", code=2))
        how, said = self.run_it(str(self.apk))
        self.assertEqual(how, 1)
        self.assertIn("DOES NOT VERIFY", said)
        self.assertIsNone(self.there())
        # It is a shell script around a Java program: without Java it said that the signature wasn't right.
        tool.write_text('#!/bin/sh\nexec java -version\n')
        few = f"{self.bin}:{self.few_programs()}"
        how, said = self.run_it(str(self.apk), PATH=few)
        self.assertEqual((how, "Nobody here can say whether its signature is right" in said), (0, True), said)
        java = self.d / ".local/jdk/bin/java"   # (where tools/watch-build looks for it too)
        java.parent.mkdir(parents=True)
        java.write_text('#!/bin/sh\necho "$@" > "$(dirname "$0")/asked"\n')
        java.chmod(0o755)
        how, said = self.run_it(str(self.apk), PATH=few)
        self.assertEqual((how, "signature" in said), (0, False), said)
        self.assertEqual(java.with_name("asked").read_text(), "-version\n")

    def few_programs(self) -> Path:
        """A folder with the few that these tools need, and no Java."""
        few = self.d / "few"
        few.mkdir()
        for name in ("bash", "sh", "dirname", "ls", "sort", "tail", "sed", "cat"):
            (few / name).symlink_to(shutil.which(name))
        return few


if __name__ == "__main__":
    unittest.main()
