"""tools/puck-stick: what it runs, which board it writes to, and where the Wi-Fi password and the stick's key go. A copy
of the tool in a folder of its own, with stand-ins for esptool, nmcli, ESP-IDF and tools/puck: nothing is flashed, no
stick is sent anything, and this computer's Wi-Fi isn't asked."""

import csv
import json
import os
import pty
import shutil
import signal
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parents[2] / "tools" / "puck-stick"
KEY, PASSWORD = "5a" * 32, 'pass "w,ord\\n #1'
BOARD, NEW, THIRD = (f"60:55:f9:00:00:0{n}" for n in (1, 2, 3))

STANDINS = {
    "esptool": r"""#!/bin/bash
echo "esptool $*" >> "$CALLS"
case "$*" in
    *chip-id*) echo "Connected to ESP32-P4 on $4:"; echo "Chip type:          ESP32-P4 (revision ${CHIP:-v3.1})"
               [ -z "$THEN" ] || [ "$(grep -c chip-id "$CALLS")" = 1 ] || MAC=$THEN
               echo "MAC:                ${MAC:-60:55:f9:00:00:01}";;
    *write-flash*) [ -z "$SLOW" ] || { touch "$SEEN/writing"; exec sleep 30; }
                   [ -z "$REFUSES" ] || { echo "A fatal error occurred: no serial data received." >&2; exit 2; };;
esac
""",
    "python": r"""#!/bin/bash
echo "python $*" >> "$CALLS"
cp "$4" "$SEEN/settings.csv"; stat -c %a "$(dirname "$4")" > "$SEEN/mode"; dirname "$4" > "$SEEN/folder"
echo image > "$5"
""",
    "nmcli": r"""#!/bin/bash
echo "nmcli $*" >> "$CALLS"
case "$*" in
    *--active*) printf 'aaaa:bridge\nbbbb:802-11-wireless\n';;
    *802-11-wireless.ssid*) printf '%s\n' "$SSID";;
    *802-11-wireless-security.psk*) printf '%s\n' "$PSK";;
esac
""",
    "idf.py": r"""#!/bin/bash
echo "idf.py $*" >> "$CALLS"
[ "$BREAKS" != "$(basename "$(dirname "$2")")" ] || { echo "main.c:1: error: no"; exit 2; }
mkdir -p "$2"; echo "the program in $2" > "$2/puck_stick.bin"
""",
}


PUCK = r"""#!/bin/bash
echo "puck $*" >> "$CALLS"
case "$2" in
    sticks) cat "$SEEN/sticks.json";;
    stick-update) echo "$3 gets: $(cat)" >> "$CALLS"; [ "$FAILS" != "$3" ] || exit "$HOW";;
esac
"""


def stick(rev=302, **kw):
    return {"about": {"rev": rev, **kw}, "devices": []}


@unittest.skipUnless(TOOL.exists(), "tools/ isn't here (Puck's box has the server alone)")
class PuckStick(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.at = Path(folder.name)
        for d in ("puck/tools", "puck/stick", "puck/server/.venv/bin", "bin", "seen", "run", "config/sticks", "cache"):
            (self.at / d).mkdir(parents=True)
        shutil.copy(TOOL, self.at / "puck" / "tools")
        piece = self.at / "puck/tools/in-one-piece"
        piece.write_text('#!/bin/bash\n[ "$1 $2" = "-m 4000" ] || exit 2\n[ -z "$WAITS" ] || echo "in-one-piece: waits for memory" >&2\n'
                         '[ -z "$NOROOM" ] || exit 75\nshift 2; exec "$@"\n')
        piece.chmod(0o755)
        (self.at / "puck" / "tools" / "idf-env.sh").write_text(f'PATH="{self.at}/bin:$PATH"; export PATH\n')
        for name in ("sdkconfig.defaults", "sdkconfig.rev1"):
            (self.at / "puck" / "stick" / name).write_text("")
        for name, text in STANDINS.items():
            self._program(self.at / "bin" / name, text)
        self._program(self.at / "puck/server/.venv/bin/python",
                      f'#!/bin/bash\necho "server-python $*" >> "$CALLS"\numask 077\n'
                      '[ -z "$TAKEN" ] || [ "$5" = --replace ] || exit 3\n[ -z "$AWAY" ] || exit 255\n'
                      f'k="$PUCK_CONFIG/sticks/$4.key"; [ -e "$k" ] || echo {"6b" * 32} > "$k"\n')
        self._program(self.at / "puck/tools/puck", PUCK)
        (self.at / "config" / "box").write_text("BOX=someone@192.0.2.7\nBOX_SSH_PORT=22\n")
        self.key("bench", KEY)
        self.boards = self.at / "config/sticks/boards.json"
        self.boards.write_text(json.dumps({BOARD: "bench"}))
        self.calls = self.at / "calls"
        self.calls.write_text("")

    @staticmethod
    def _program(path, text):
        path.write_text(text)
        path.chmod(0o755)

    def key(self, name, text, mode=0o600):
        path = self.at / "config" / "sticks" / f"{name}.key"
        path.write_text(text + "\n")
        path.chmod(mode)

    def run_it(self, *args, **env):
        return subprocess.run([*self.command, *args], env=self.env(**env), text=True, capture_output=True,
                              stdin=subprocess.DEVNULL, timeout=60)

    @property
    def command(self):
        return ["python3", str(self.at / "puck" / "tools" / "puck-stick")]

    def env(self, **env):
        return {"HOME": str(self.at), "PATH": f"{self.at}/bin:/usr/bin:/bin", "CALLS": str(self.calls),
                "SEEN": str(self.at / "seen"), "PUCK_CONFIG": str(self.at / "config"), "STICK_PORT": "/dev/ttyNONE",
                "XDG_RUNTIME_DIR": str(self.at / "run"), "XDG_CACHE_HOME": str(self.at / "cache"),
                "SSID": "Home, sweet \"home\"", "PSK": PASSWORD, "PYTHONDONTWRITEBYTECODE": "1", **env}

    def settings(self):
        with open(self.at / "seen" / "settings.csv", newline="", encoding="utf-8") as f:
            return {row["key"]: (row["encoding"], row["value"]) for row in csv.DictReader(f)}

    def test_the_stick_is_told_what_it_needs(self):
        done = self.run_it("setup", "bench", "--wifi-here")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.settings(), {
            "stick": ("", ""), "name": ("string", "bench"), "key": ("hex2bin", KEY), "host": ("string", "192.0.2.7"),
            "port": ("u16", "8000"), "ssid": ("string", 'Home, sweet "home"'), "allow": ("string", "2457:1002"),
            "psk": ("string", PASSWORD)})
        self.assertIn("write-flash 0x9000", self.calls.read_text())

    def test_a_build_that_waits_says_so_and_what_it_says_itself_is_in_a_file(self):
        """It said nothing for half an hour, and then that it didn't build."""
        done = self.run_it("flash", WAITS="1")
        self.assertEqual((done.returncode, "waits for memory" in done.stderr), (0, True), done.stderr)
        self.assertIn("write-flash", self.calls.read_text())
        self.calls.write_text("")
        done = self.run_it("flash", BREAKS="rev3")
        self.assertEqual(done.returncode, 1)
        self.assertRegex(done.stderr, r"main\.c:1: error: no\n(?s:.*)it didn't build")
        done = self.run_it("flash", NOROOM="1")
        self.assertEqual((done.returncode, "when this computer has more room" in done.stderr, "didn't build" in done.stderr), (1, True, False), done.stderr)
        self.assertNotIn("write-flash", self.calls.read_text())

    def test_the_password_and_the_key_are_on_no_command_line_and_nothing_is_left_of_them(self):
        for refuses in ("", "1"):
            with self.subTest(refuses=refuses):
                done = self.run_it("setup", "bench", "--wifi-here", REFUSES=refuses)
                self.assertEqual(done.returncode, 1 if refuses else 0)
                for said in (self.calls.read_text(), done.stdout, done.stderr):
                    self.assertNotIn(PASSWORD, said)
                    self.assertNotIn(KEY, said)
                self.assertEqual((self.at / "seen" / "mode").read_text().strip(), "700")
                folder = Path((self.at / "seen" / "folder").read_text().strip())
                self.assertEqual(folder.parent, self.at / "run")     # (memory, on a real computer)
                self.assertEqual(list((self.at / "run").iterdir()), [])

    def test_a_new_stick_gets_a_key_and_an_old_one_keeps_its_own(self):
        add = "server-python -m puck_server.machines.softstick add"
        self.assertEqual(self.run_it("setup", "bench", "--wifi-here").returncode, 0)
        self.assertEqual(self.settings()["key"], ("hex2bin", KEY))
        self.assertIn(f"{add} bench\n", self.calls.read_text())             # (Puck may have forgotten it)
        self.assertEqual(self.run_it("setup", "shelf", "--wifi-here", "--yes", MAC=NEW).returncode, 0)
        self.assertIn(f"{add} shelf\n", self.calls.read_text())
        self.assertEqual(self.settings()["key"], ("hex2bin", "6b" * 32))

    def test_a_name_that_puck_knows_with_another_key_is_a_question(self):
        """A review, 2026-12-23: a name used again on another computer shut out the stick that had it."""
        for name, mac in (("shelf", NEW), ("bench", BOARD)):                # (no key here; and another one here)
            with self.subTest(name):
                self.calls.write_text("")
                self.boards.write_text(json.dumps({BOARD: "bench", NEW: ""}))
                done = self.run_it("setup", name, "--wifi-here", MAC=mac, TAKEN="1")
                self.assertEqual((done.returncode, f"Puck knows a {name} stick already" in done.stderr), (1, True), done.stderr)
                self.assertNotIn("--replace", self.calls.read_text())
                self.assertNotIn("write-flash", self.calls.read_text())
                done = self.run_it("setup", name, "--wifi-here", "--yes", MAC=mac, TAKEN="1")
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn(f"softstick add {name} --replace\n", self.calls.read_text())
                self.assertIn("write-flash", self.calls.read_text())

    def test_puck_out_of_reach_only_matters_to_a_stick_without_a_key(self):
        done = self.run_it("setup", "bench", "--wifi-here", AWAY="1")
        self.assertEqual((done.returncode, "Puck wasn't reached" in done.stderr), (0, True), done.stderr)
        self.calls.write_text("")
        done = self.run_it("setup", "shelf", "--wifi-here", "--yes", MAC=NEW, AWAY="1")
        self.assertEqual((done.returncode, "wasn't given its key" in done.stderr), (1, True), done.stderr)
        self.assertNotIn("write-flash", self.calls.read_text())

    def test_the_board_that_was_asked_about_is_the_one_written_to(self):
        """A build takes minutes, and another board can be on the cable by the end of it."""
        for args in (("flash",), ("setup", "bench", "--wifi-here")):
            with self.subTest(args):
                self.calls.write_text("")
                done = self.run_it(*args, THEN=THIRD)
                self.assertEqual((done.returncode, "another board now" in done.stderr), (1, True), done.stderr)
                self.assertNotIn("write-flash", self.calls.read_text())
        self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench"})

    def test_what_cannot_be_is_refused_before_anything_is_touched(self):
        self.key("open", KEY, 0o644)
        for args, env in ((("Bench",), {}), (("bench", "--allow", "2457"), {}), (("bench", "--box", "host:port"), {}),
                          (("bench", "--box", "host:70000"), {}), (("bench",), {"PSK": "short"}),
                          (("bench",), {"PSK": ""}), (("bench",), {"SSID": "x" * 33}), (("open",), {}),
                          (("bench",), {"XDG_RUNTIME_DIR": "/nowhere"})):
            with self.subTest(args=args, env=env):
                done = self.run_it("setup", *args, "--wifi-here", **env)
                self.assertEqual(done.returncode, 1)
                self.assertTrue(done.stderr.startswith("puck-stick: "), done.stderr)
        self.assertNotIn("esptool", self.calls.read_text())
        self.assertNotIn("server-python", self.calls.read_text())

    def test_a_board_it_does_not_know_is_not_written_to_unasked(self):
        """A review, 2026-12-23: any ESP32-P4 board on the cable looks the same, and whatever ran on it was gone."""
        def written():
            return [c for c in self.calls.read_text().splitlines() if "write-flash" in c or "server-python" in c]
        for args, mac, why in ((("flash",), NEW, "hasn't flashed that board"),
                               (("setup", "bench", "--wifi-here"), NEW, "hasn't set up or flashed that board"),
                               (("setup", "shelf", "--wifi-here"), BOARD, "That board is the bench stick")):
            with self.subTest(args=args):
                done = self.run_it(*args, MAC=mac)
                self.assertEqual((done.returncode, why in done.stderr), (1, True), done.stderr)
        self.assertEqual((written(), json.loads(self.boards.read_text())), ([], {BOARD: "bench"}))
        self.assertEqual(self.run_it("flash", "--yes", MAC=NEW).returncode, 0)
        self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench", NEW: ""})
        done = self.run_it("setup", "bench", "--wifi-here", MAC=NEW)           # (known now, and that name is taken)
        self.assertEqual((done.returncode, "another board" in done.stderr), (1, True), done.stderr)
        self.assertEqual(self.run_it("setup", "shelf", "--wifi-here", MAC=NEW).returncode, 0)
        self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench", NEW: "shelf"})
        for args, mac in ((("flash",), NEW), (("flash",), BOARD), (("setup", "shelf", "--wifi-here"), NEW)):
            self.assertEqual(self.run_it(*args, MAC=mac).returncode, 0)
        self.assertEqual(self.run_it("setup", "shelf", "--wifi-here", "--yes", MAC=THIRD).returncode, 0)
        self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench", THIRD: "shelf"})

    def test_in_a_terminal_it_is_a_question(self):
        for answer, goes in ((b"n\n", False), (b"\n", False), (b"y\n", True)):
            with self.subTest(answer):
                self.calls.write_text("")
                here, there = pty.openpty()
                try:
                    os.write(here, answer)
                    done = subprocess.run([*self.command, "flash"], env=self.env(MAC=NEW), stdin=there,
                                          capture_output=True, text=True, timeout=60)
                finally:
                    os.close(here)
                    os.close(there)
                self.assertIn("go on? [y/N]", done.stdout)
                self.assertEqual((done.returncode == 0, "write-flash" in self.calls.read_text()), (goes, goes))

    def test_a_terminal_closed_in_the_middle_leaves_nothing_of_the_password(self):
        for sig in (signal.SIGHUP, signal.SIGTERM):
            with self.subTest(sig.name):
                (self.at / "seen" / "writing").unlink(missing_ok=True)
                p = subprocess.Popen([*self.command, "setup", "bench", "--wifi-here"], env=self.env(SLOW="1"),
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                end = time.monotonic() + 30
                while not (self.at / "seen" / "writing").exists() and time.monotonic() < end:
                    time.sleep(0.02)
                self.assertEqual(len(list((self.at / "run").iterdir())), 1)
                p.send_signal(sig)
                self.assertEqual(p.wait(20), 1)
                self.assertEqual(list((self.at / "run").iterdir()), [])

    # Over Wi-Fi

    def there(self, **sticks):
        (self.at / "seen" / "sticks.json").write_text(json.dumps({"running": True, "sticks": sticks}))

    def sent(self):
        return [c.split(" gets: the program in ") for c in self.calls.read_text().splitlines() if " gets: " in c]

    def test_each_stick_gets_the_program_for_its_chip_one_after_another(self):
        self.there(bench=stick(302), shelf=stick(103), attic=stick(301), old={"about": None}, off=None)
        done = self.run_it("update", "--all")
        self.assertEqual(done.returncode, 0, done.stderr)
        rev3, rev1 = (str(self.at / "cache/puck-stick" / r / "build") for r in ("rev3", "rev1"))
        self.assertEqual(self.sent(), [["bench", rev3], ["shelf", rev1], ["attic", rev3]])
        self.assertIn("off: not connected, so left as it is", done.stdout)
        self.assertIn("old: not one that is updated over Wi-Fi, so left as it is", done.stdout)
        calls = self.calls.read_text()
        self.assertEqual(calls.count("idf.py"), 2)
        self.assertLess(calls.rindex("idf.py"), calls.index("stick-update"))       # (both, before anything is sent)
        self.assertNotIn("esptool", calls)
        self.calls.write_text("")
        self.assertEqual(self.run_it("update", "attic").returncode, 0)
        self.assertEqual(self.sent(), [["attic", rev3]])

    def test_it_goes_no_further_when_one_does_not_take_it(self):
        self.there(a=stick(), b=stick(), c=stick(), d=stick())
        for how, said in (("3", "b doesn't run it"), ("2", "b wasn't sent it"),
                          *((n, "I lost sight of b in the middle of it, and Puck goes on with it (puck-stick net says what it "
                                "runs now)") for n in ("1", "255", "143"))):       # (Puck stopped; the ssh to it did)
            with self.subTest(how):
                self.calls.write_text("")
                done = self.run_it("update", "--all", FAILS="b", HOW=how)
                self.assertEqual([n for n, _ in self.sent()], ["a", "b"])
                self.assertEqual((done.returncode, done.stderr), (1, f"puck-stick: {said}, so it wasn't sent to c, d\n"))

    def test_nothing_is_sent_when_something_is_wrong_from_the_start(self):
        self.there(bench=stick(302), shelf=stick(103), old={"about": None}, off=None)
        for args, env, why in ((("bench", "nobody"), {}, "no stick called nobody"), (("bench", "off"), {}, "isn't connected"),
                               (("bench", "old"), {}, "needs the cable once"), ((), {}, "which sticks?"),
                               (("bench", "--all"), {}, "which sticks?"), (("--all",), {"BREAKS": "rev1"}, "didn't build"),
                               (("bench", "--image", "/nowhere"), {}, "there is no /nowhere")):
            with self.subTest(args=args, env=env):
                done = self.run_it("update", *args, **env)
                self.assertEqual((done.returncode, why in done.stderr), (1, True), done.stderr)
        for said, why in (('{"running": false, "sticks": {"bench": null}}', "Puck isn't running"),
                          ("ssh: no route to host", "no route to host"), ('{"running": true}', "doesn't say"),
                          ("[]", "doesn't say")):
            (self.at / "seen" / "sticks.json").write_text(said)
            done = self.run_it("update", "--all")
            self.assertEqual((done.returncode, why in done.stderr), (1, True), done.stderr)
        self.assertEqual(self.sent(), [])

    def test_a_program_of_ones_own_for_one_stick(self):
        self.there(bench=stick(302), shelf=stick(103))
        mine = self.at / "mine.bin"
        mine.write_text("the program in my hand\n")
        self.assertEqual(self.run_it("update", "shelf", "--image", str(mine)).returncode, 0)
        self.assertEqual(self.sent(), [["shelf", "my hand"]])
        self.assertNotIn("idf.py", self.calls.read_text())

    def test_the_rest_is_pucks_to_do(self):
        for args, asked in ((("net",), "sticks"), (("sticks",), "sticks"), (("back", "bench"), "stick-back bench"),
                            (("ethernet", "bench", "on"), "stick-ethernet bench on"),
                            (("ethernet", "bench", "192.168.0.1/24"), "stick-ethernet bench 192.168.0.1/24"),
                            (("allow", "bench", "2457:1002", "067B:2303"), "stick-allow bench 2457:1002 067B:2303")):
            self.calls.write_text("")
            self.there()
            self.assertEqual(self.run_it(*args).returncode, 0)
            self.assertEqual(self.calls.read_text(), f"puck machines {asked}\n")
        self.assertEqual(self.run_it("allow", "bench", "2457").returncode, 1)
        self.assertEqual(self.run_it("ethernet", "bench", "192.168.0.1").returncode, 1)

    def test_it_asks_for_a_password_in_a_terminal_only(self):
        done = self.run_it("setup", "bench", "--ssid", "Home")
        self.assertEqual(done.returncode, 1)
        self.assertIn("in a terminal", done.stderr)
        self.assertEqual(self.calls.read_text(), "")

    def test_the_firmware_is_the_one_for_the_chip_that_is_there(self):
        for chip, defaults, where in (("v3.1", "sdkconfig.defaults", "rev3"),
                                      ("v1.3", "sdkconfig.defaults;sdkconfig.rev1", "rev1")):
            with self.subTest(chip=chip):
                self.calls.write_text("")
                (self.at / "cache" / "puck-stick" / where / "build").mkdir(parents=True)
                done = self.run_it("flash", CHIP=chip)
                self.assertEqual(done.returncode, 0, done.stderr)
                asked, built, again, flashed = self.calls.read_text().splitlines()
                self.assertIn("chip-id", asked)
                self.assertEqual(asked, again)
                self.assertIn(f"-DSDKCONFIG_DEFAULTS={defaults} build", built)
                self.assertIn("write-flash @flash_args", flashed)

    def test_settings_that_changed_are_built_in(self):
        """ESP-IDF makes sdkconfig from the defaults once: a change to them after that did nothing, and said nothing."""
        config = self.at / "cache" / "puck-stick" / "rev3" / "sdkconfig"
        config.parent.mkdir(parents=True)
        for newer, kept in ((False, True), (True, False)):
            config.write_text("old")
            os.utime(self.at / "puck/stick/sdkconfig.defaults", (config.stat().st_mtime + (60 if newer else -60),) * 2)
            self.assertEqual(self.run_it("build").returncode, 0)
            self.assertEqual(config.exists(), kept)


if __name__ == "__main__":
    unittest.main()
