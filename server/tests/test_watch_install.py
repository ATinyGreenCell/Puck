"""tools/watch-install: what it says when the watch isn't there, or is and lets nobody in (with an adb that is made up)."""
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[2] / "tools" / "watch-install"

ADB = """#!/bin/bash
echo "$*" >> "$(dirname "$0")/said"
case "$1 ${2:-}" in
    "mdns services") echo "List of discovered mdns services"; cat "$(dirname "$0")/there" ;;
    "connect "*) echo "failed to connect to $2" ;;
    "devices "*) echo "List of devices attached"; cat "$(dirname "$0")/in" ;;
    *"dumpsys package"*|"-s "*) [[ "$*" == *versionName* || "$*" == *"dumpsys package"* ]] && echo "    versionName=9.9.9"; exit 0 ;;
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
        self.assertTrue(any(" install -r " in x for x in self.said()), self.said())


if __name__ == "__main__":
    unittest.main()
