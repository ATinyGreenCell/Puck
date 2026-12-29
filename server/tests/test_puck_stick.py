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
BOARD, NEW, THIRD, FOURTH, FIFTH = (f"60:55:f9:00:00:0{n}" for n in range(1, 6))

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
mkdir -p "$2"; asked="$*" board=p4-nano
case "$asked" in *boards/*) board=${asked#*boards/}; board=${board%%[; ]*};; esac
{ printf '%-287s\n' "the program in $2"; printf 'PkBd%-28s' "${LIES:-$board}" | tr ' ' '\0'; } > "$2/puck_stick.bin"
""",
}


PUCK = r"""#!/bin/bash
echo "puck $*" >> "$CALLS"
case "$2" in
    sticks) [ ! -e "$SEEN/later.json" ] || ! grep -q write-flash "$CALLS" || mv "$SEEN/later.json" "$SEEN/sticks.json"
            cat "$SEEN/sticks.json";;
    stick-update) echo "$3 gets: $(head -1 | sed 's/ *$//')" >> "$CALLS"; [ "$FAILS" != "$3" ] || exit "$HOW";;
    sticks-update) python3 -c 'import json, sys
s = sys.stdin.buffer
print(*("all gets: " + s.read(n).decode().splitlines()[0].strip() for n in json.loads(s.readline())["programs"]), sep="\n")
assert not s.read()' >> "$CALLS" || exit 9
                   exit "${HOW:-0}";;
esac
"""


# (pyserial, as far as the tool uses it: a board that says what is wrong once it is started again)
SERIAL = """import time


class Serial:
    def __init__(self, port, baudrate, timeout, exclusive):
        self.rts, self.said = True, False

    def __enter__(self):
        return self

    def __exit__(self, *how):
        pass

    def read(self, most):
        if self.rts or self.said:
            time.sleep(0.05)
            return b""
        self.said = True
        return b"\\x1b[0;33mW (4711) wifi: not on the network (201)\\x1b[0m\\n"
"""


def stick(rev=302, **kw):
    return {"about": {"rev": rev, **kw}, "devices": []}


@unittest.skipUnless(TOOL.exists(), "tools/ isn't here (Puck's box has the server alone)")
class PuckStick(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.at = Path(folder.name)
        for d in ("puck/tools", "puck/stick", "puck/server/.venv/bin", "bin", "lib", "seen", "run", "config/sticks", "cache"):
            (self.at / d).mkdir(parents=True)
        (self.at / "lib" / "serial.py").write_text(SERIAL)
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
                      '[ -z "$TAKEN" ] || [[ "$*" = *--replace* ]] || exit 3\n[ -z "$AWAY" ] || exit 255\n'
                      'k="$PUCK_CONFIG/sticks/$4.key"; [[ "$*" != *--anew* ]] || rm -f "$k"\n'
                      f'[ -e "$k" ] || echo {"6b" * 32} > "$k"\n')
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
                "SSID": "Home, sweet \"home\"", "PSK": PASSWORD, "PYTHONDONTWRITEBYTECODE": "1", "STICK_COMES_S": "1",
                "PYTHONPATH": str(self.at / "lib"), **env}

    def settings(self):
        with open(self.at / "seen" / "settings.csv", newline="", encoding="utf-8") as f:
            return {row["key"]: (row["encoding"], row["value"]) for row in csv.DictReader(f)}

    def test_the_stick_is_told_what_it_needs(self):
        done = self.run_it("setup", "bench", "--wifi-here")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.settings(), {
            "stick": ("", ""), "name": ("string", "bench"), "key": ("hex2bin", KEY), "host": ("string", "192.0.2.7"),
            "port": ("u16", "8000"), "ssid": ("string", 'Home, sweet "home"'), "allow": ("string", "2457:1002"),
            "ethernet": ("string", "off"), "psk": ("string", PASSWORD)})
        self.assertIn("write-flash 0x9000", self.calls.read_text())
        self.assertEqual(self.run_it("setup", "bench", "--wifi-here", "--ethernet", "192.168.0.1/24").returncode, 0)
        self.assertEqual(self.settings()["ethernet"], ("string", "192.168.0.1/24"))

    def test_a_new_board_becomes_a_stick_in_one_go(self):
        """Its program and its settings were put on one after the other, and it started in between with only the one."""
        self.there()
        self.there("later", shelf=stick(boot="0badcafe"))
        done = self.run_it("new", "shelf", "--wifi-here", "--ethernet", "on", "--yes", MAC=NEW, CHIP="v1.3")
        self.assertEqual(done.returncode, 0, done.stderr)
        calls = [c.split()[0] + " " + next(w for w in c.split() if w in ("chip-id", "build", "add", "generate", "sticks", "write-flash"))
                 for c in self.calls.read_text().splitlines() if not c.startswith("nmcli")]
        self.assertEqual(calls, ["esptool chip-id", "puck sticks", "idf.py build", "server-python add", "puck sticks",
                                 "python generate", "esptool chip-id", "esptool write-flash", "puck sticks"])
        self.assertRegex(self.calls.read_text(), r"write-flash --erase-all @flash_args 0x9000 \S+/nvs\.bin\n")
        self.assertIn("sdkconfig.rev1", self.calls.read_text())
        self.assertEqual((self.settings()["name"], self.settings()["ethernet"], self.settings()["key"]),
                         (("string", "shelf"), ("string", "on"), ("hex2bin", "6b" * 32)))
        self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench", NEW: "shelf"})
        self.assertIn("Puck has the shelf stick on the line", done.stdout)
        self.assertEqual([p.name for p in self.boards.parent.iterdir() if p.suffix not in (".key", ".json")], [])

    def test_a_new_one_asks_first_and_one_that_doesn_t_build_leaves_the_board_as_it_was(self):
        done = self.run_it("new", "shelf", "--wifi-here", "--yes", MAC=NEW)
        self.assertEqual((done.returncode, "doesn't say which sticks it has" in done.stderr), (1, True), done.stderr)
        self.there()
        done = self.run_it("new", "shelf", "--wifi-here", MAC=NEW)
        self.assertEqual((done.returncode, "Whatever is on that board goes" in done.stderr), (1, True), done.stderr)
        done = self.run_it("new", "shelf", "--wifi-here")              # (the bench stick's own board)
        self.assertEqual((done.returncode, "That board is the bench stick" in done.stderr), (1, True), done.stderr)
        done = self.run_it("new", "shelf", "--wifi-here", "--yes", MAC=NEW, BREAKS="rev3")
        self.assertEqual((done.returncode, "didn't build" in done.stderr), (1, True), done.stderr)
        for never in ("write-flash", "server-python"):
            self.assertNotIn(never, self.calls.read_text())
        self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench"})

    def test_the_same_again_is_the_same_stick(self):
        """Puck knows the name from the first try, whose cable came out: the second would have taken it for another's."""
        self.there()
        done = self.run_it("new", "shelf", "--wifi-here", "--yes", MAC=NEW, REFUSES="1")
        self.assertEqual((done.returncode, "the same again" in done.stderr), (1, True), done.stderr)
        self.there(shelf=None)
        self.there("later", shelf=stick(boot="0badcafe"))
        self.calls.write_text("")
        done = self.run_it("new", "shelf", "--wifi-here", MAC=NEW)     # (and it was said yes to already)
        self.assertEqual((done.returncode, self.settings()["name"]), (0, ("string", "shelf")), done.stderr)
        self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench", NEW: "shelf"})

    def test_several_of_a_kind_each_have_a_name_of_their_own(self):
        """A second one by the name of the first put that one out."""
        self.boards.write_text(json.dumps({BOARD: "pcr"}))
        for mac, asked, others, name in ((NEW, "pcr", {}, "pcr-2"), (NEW, "pcr", {"pcr-2": None}, "pcr-2"),      # (the same board again)
                                         (THIRD, "pcr", {}, "pcr-3"), (THIRD, "pcr-2", {}, "pcr-3"),
                                         (FOURTH, "pcr", {"pcr-4": None}, "pcr-5"),       # (one set up on another computer)
                                         (THIRD, "pcr", {}, "pcr-3"),                    # (its own, though pcr-2 is free by now)
                                         (BOARD, "pcr", {"pcr": None}, "pcr"), (FIFTH, "shelf", {}, "shelf")):
            with self.subTest(mac=mac, asked=asked):
                self.there(**others)
                self.there("later", **{name: stick(boot="0badcafe")})
                self.calls.write_text("")
                before = self.boards.read_text()
                done = self.run_it("new", asked, "--wifi-here", "--yes", MAC=mac)
                self.assertEqual((done.returncode, self.settings()["name"]), (0, ("string", name)), done.stderr)
                self.assertEqual(f"so this one is {name}" in done.stdout, name != asked, done.stdout)
                # (a key of its own the first time, whatever is left here of one that had the name before)
                first = json.loads(before).get(mac) != name
                self.assertIn(f"softstick add {name}{' --anew' * first}\n", self.calls.read_text())
        self.assertEqual(json.loads(self.boards.read_text()),
                         {BOARD: "pcr", NEW: "pcr-2", THIRD: "pcr-3", FOURTH: "pcr-5", FIFTH: "shelf"})
        for name, others, given in (("ot-2", ("ot-2",), "ot-2-2"), ("od-600", ("od-600", "od-600-2"), "od-600-3"),
                                    ("nd-2", ("nd", "nd-2"), "nd-3")):         # (only the last is the second of something)
            self.boards.write_text(json.dumps({BOARD: "bench"}))
            self.there(**dict.fromkeys(others))
            self.there("later", **{given: stick(boot="0badcafe")})
            self.calls.write_text("")
            done = self.run_it("new", name, "--wifi-here", "--yes", MAC=NEW)
            self.assertEqual((done.returncode, self.settings()["name"]), (0, ("string", given)), done.stderr)
        self.boards.write_text(json.dumps({BOARD: "p" * 30}))
        self.calls.write_text("")
        done = self.run_it("new", "p" * 30, "--wifi-here", "--yes", MAC=NEW)
        self.assertEqual((done.returncode, "too long for a stick's name" in done.stderr), (1, True), done.stderr)
        self.assertNotIn("server-python", self.calls.read_text())

    def test_a_board_that_takes_the_place_of_another(self):
        self.there(bench=None)
        done = self.run_it("new", "bench", "--instead", "--wifi-here", MAC=NEW)
        self.assertEqual((done.returncode, "Whatever is on that board goes" in done.stderr), (1, True), done.stderr)
        self.there("later", bench=stick(boot="0badcafe"))
        done = self.run_it("new", "bench", "--instead", "--wifi-here", "--yes", MAC=NEW)
        self.assertEqual((done.returncode, self.settings()["name"]), (0, ("string", "bench")), done.stderr)
        self.assertEqual(json.loads(self.boards.read_text()), {NEW: "bench"})
        # (with a key of its own: by the one it had, the first could come back under that name)
        self.assertIn("softstick add bench --anew --replace\n", self.calls.read_text())
        self.assertEqual(self.settings()["key"], ("hex2bin", "6b" * 32))

    def test_a_board_whose_name_went_to_another_is_still_of_its_type(self):
        self.a_type("p4-other")
        self.boards.write_text(json.dumps({THIRD: "cellar p4-other"}))
        self.there(cellar=None)
        self.there("later", cellar=stick(boot="0badcafe"))
        self.assertEqual(self.run_it("new", "cellar", "--instead", "--wifi-here", "--yes", MAC=NEW).returncode, 0)
        self.assertEqual(json.loads(self.boards.read_text()), {THIRD: " p4-other", NEW: "cellar"})
        self.there()
        self.there("later", spare=stick(boot="0badcafe"))
        self.calls.write_text("")
        done = self.run_it("new", "spare", "--wifi-here", "--yes", MAC=THIRD)
        self.assertEqual((done.returncode, "taken for a p4-other" in done.stdout), (0, True), done.stderr)
        self.assertEqual(json.loads(self.boards.read_text()), {THIRD: "spare p4-other", NEW: "cellar"})

    def test_nobody_else_s_name_is_taken_without_being_told_to(self):
        """The review of 2026-12-28: Puck's machine answered and Puck was just starting again, and with --yes a new board took
        the name and the key of one that was set up on another computer."""
        self.there(pcr=None)
        seen = self.at / "seen" / "sticks.json"
        seen.write_text(json.dumps({**json.loads(seen.read_text()), "running": False}))
        done = self.run_it("new", "pcr", "--wifi-here", "--yes", MAC=NEW)
        self.assertEqual((done.returncode, self.settings()["name"]), (0, ("string", "pcr-2")), done.stderr)
        # ...or it got that name in the minutes that the build took
        self.boards.write_text(json.dumps({BOARD: "bench"}))
        self.there()
        self.calls.write_text("")
        done = self.run_it("new", "pcr", "--wifi-here", "--yes", MAC=NEW, TAKEN="1")
        self.assertEqual((done.returncode, "the same again, and this one gets a name of its own" in done.stderr), (1, True), done.stderr)
        self.assertNotIn("--replace", self.calls.read_text())
        self.assertNotIn("write-flash", self.calls.read_text())
        self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench"})
        # ...or this board had it before, and it is another's by now. And the same again isn't the same refusal again
        self.boards.write_text(json.dumps({BOARD: "bench", NEW: "pcr p4-other"}))
        self.a_type("p4-other")
        done = self.run_it("new", "pcr", "--wifi-here", "--yes", MAC=NEW, TAKEN="1")
        self.assertEqual((done.returncode, "the same again" in done.stderr), (1, True), done.stderr)
        self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench", NEW: " p4-other"})
        self.there(pcr=None)
        self.there("later", **{"pcr-2": stick(boot="0badcafe")})
        self.calls.write_text("")
        done = self.run_it("new", "pcr", "--wifi-here", "--yes", MAC=NEW)
        self.assertEqual((done.returncode, self.settings()["name"]), (0, ("string", "pcr-2")), done.stderr)

    def test_the_name_that_was_asked_for_is_given_once_it_is_free(self):
        self.boards.write_text(json.dumps({NEW: "pcr-2"}))
        self.there(**{"pcr-2": None})
        self.there("later", pcr=stick(boot="0badcafe"))
        done = self.run_it("new", "pcr", "--wifi-here", MAC=NEW)
        self.assertEqual((done.returncode, "That board is the pcr-2 stick: make it pcr instead?" in done.stderr), (1, True), done.stderr)
        done = self.run_it("new", "pcr", "--wifi-here", "--yes", MAC=NEW)
        self.assertEqual((done.returncode, self.settings()["name"]), (0, ("string", "pcr")), done.stderr)
        self.assertEqual(json.loads(self.boards.read_text()), {NEW: "pcr"})

    def test_a_line_to_puck_that_goes_as_the_key_gets_there_leaves_no_stick_behind(self):
        """The same again called it shelf-2, and a shelf that nobody was stayed on the net."""
        self.there()
        done = self.run_it("new", "shelf", "--wifi-here", "--yes", MAC=NEW, AWAY="1")
        self.assertEqual((done.returncode, "wasn't given its key" in done.stderr), (1, True), done.stderr)
        self.there(shelf=None)                                        # (Puck has it, though)
        self.there("later", shelf=stick(boot="0badcafe"))
        done = self.run_it("new", "shelf", "--wifi-here", MAC=NEW, TAKEN="")
        self.assertEqual((done.returncode, self.settings()["name"]), (0, ("string", "shelf")), done.stderr)

    def test_two_at_once_are_two_sticks(self):
        """Two new boards, and a terminal for each."""
        self._program(self.at / "bin/idf.py", STANDINS["idf.py"].replace('mkdir -p "$2"', 'sleep 1; mkdir -p "$2"'))
        self.there()
        both = []
        for mac in (NEW, THIRD):
            both.append(subprocess.Popen([*self.command, "new", "pcr", "--wifi-here", "--yes"], env=self.env(MAC=mac), text=True,
                                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT))
        said = [p.communicate(timeout=60)[0] for p in both]
        self.assertEqual(sorted(json.loads(self.boards.read_text()).values()), ["bench", "pcr", "pcr-2"], said)
        self.assertEqual(sum("another board is being set up: waiting for that" in s for s in said), 1, said)

    def test_another_type_of_board_has_its_own_program(self):
        self.a_type("p4-other")
        done = self.run_it("new", "cellar", "--board", "p4-third", "--wifi-here", "--yes", MAC=NEW)
        self.assertEqual((done.returncode, "p4-nano, p4-other" in done.stderr), (1, True), done.stderr)
        self.assertEqual(self.calls.read_text(), "")
        self.there("later", cellar=stick(boot="0badcafe"))
        self.there()
        done = self.run_it("new", "cellar", "--board", "p4-other", "--wifi-here", "--yes", MAC=NEW, CHIP="v1.3")
        self.assertEqual((done.returncode, "taken for a p4-other" in done.stdout), (0, True), done.stderr)
        other = self.at / "cache/puck-stick/p4-other-rev1/build"
        self.assertIn(f"idf.py -B {other} ", self.calls.read_text())
        self.assertIn("-DSDKCONFIG_DEFAULTS=sdkconfig.defaults;boards/p4-other;sdkconfig.rev1 build", self.calls.read_text())
        self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench", NEW: "cellar p4-other"})
        for args in (("flash",), ("setup", "cellar", "--wifi-here"), ("flash",)):       # (and nobody has to say so again)
            self.calls.write_text("")
            self.there("later", cellar=stick(boot="0badcafe"))
            self.there()
            done = self.run_it(*args, MAC=NEW, CHIP="v1.3")
            self.assertEqual(done.returncode, 0, done.stderr)
            if args == ("flash",):
                self.assertIn(f"idf.py -B {other} ", self.calls.read_text())
            self.assertEqual(json.loads(self.boards.read_text()), {BOARD: "bench", NEW: "cellar p4-other"})
        self.calls.write_text("")
        done = self.run_it("flash", MAC=NEW, LIES="p4-nano")           # (its file doesn't say so: the first type's sticks would get it)
        self.assertEqual((done.returncode, 'CONFIG_STICK_BOARD="p4-other" belongs in' in done.stderr), (1, True), done.stderr)
        self.assertNotIn("write-flash", self.calls.read_text())
        done = self.run_it("build", "--board", "p4-other")
        self.assertEqual((done.returncode, done.stdout.splitlines()[-1]),
                         (0, str(self.at / "cache/puck-stick/p4-other-rev3/build")), done.stderr)

    def test_one_that_doesn_t_reach_puck_says_why_on_its_cable(self):
        """The password was wrong, say, and nobody knew until they looked."""
        for args, there in ((("new", "shelf", "--wifi-here", "--yes"), {}), (("setup", "shelf", "--wifi-here", "--yes"), {"shelf": None}),
                            (("setup", "shelf", "--wifi-here", "--yes"), {"shelf": stick(boot="1234abcd")})):
            with self.subTest(args=args, there=there):                 # (the last: only as it was before this start)
                self.there(**there)
                done = self.run_it(*args, MAC=NEW)
                self.assertEqual((done.returncode, "didn't reach Puck in 1 s" in done.stderr), (1, True), done.stderr)
                self.assertIn("\nW (4711) wifi: not on the network (201)\n", done.stdout)
                self.assertEqual(json.loads(self.boards.read_text())[NEW], "shelf")     # (it is that one all the same)
        self.calls.write_text("")
        self.there(bench=stick(boot="1234abcd"))
        self.there("later", bench=stick(boot="5678abcd"))              # (and the one that is flashed is waited for as well)
        done = self.run_it("flash")
        self.assertEqual((done.returncode, "Puck has the bench stick on the line" in done.stdout), (0, True), done.stderr)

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
                          (("bench", "--ethernet", "yes"), {}),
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

    def there(self, when="sticks", /, seen=None, **sticks):
        """What Puck says of its sticks; "later": once something has been written to a board. seen: what one was."""
        (self.at / "seen" / f"{when}.json").write_text(json.dumps({"running": True, "sticks": sticks, "seen": seen or {}}))

    def a_type(self, name):
        (self.at / "puck/stick/boards").mkdir(exist_ok=True)
        (self.at / "puck/stick/boards" / name).write_text("")

    def sent(self):
        return [c.split(" gets: the program in ") for c in self.calls.read_text().splitlines() if " gets: " in c]

    def test_the_whole_net_gets_one_for_each_type_of_board_and_chip(self):
        """In one go, those that are switched off included: nobody is to look for a board (2026-12-28)."""
        self.a_type("p4-other")
        self.there(bench=stick(302), shelf=stick(103), attic=stick(301), cellar=stick(302, board="p4-other"),
                   old={"about": None}, off=None, never=None, seen={"off": {"rev": 103, "board": "p4-other"},
                                                                   "bench": {"rev": 103, "board": "p4-third"}})
        done = self.run_it("update", "--all")
        self.assertEqual(done.returncode, 0, done.stderr)
        rev3, rev1, other3, other1 = (str(self.at / "cache/puck-stick" / r / "build")
                                      for r in ("rev3", "rev1", "p4-other-rev3", "p4-other-rev1"))
        self.assertEqual(self.sent(), [["all", rev3], ["all", rev1], ["all", other3], ["all", other1]])
        self.assertIn("never: never seen yet\nold: not one that is updated over Wi-Fi\n", done.stdout)
        calls = self.calls.read_text()
        self.assertEqual((calls.count("idf.py"), calls.count("machines sticks-update"), calls.count("stick-update ")), (4, 1, 0))
        self.assertLess(calls.rindex("idf.py"), calls.index("sticks-update"))      # (all of them, before any is sent)
        self.assertNotIn("esptool", calls)
        for how, said in (("2", "every stick runs what it ran"), ("3", "not every stick keeps it"), ("1", "lost sight of Puck")):
            done = self.run_it("update", "--all", HOW=how)
            self.assertEqual((done.returncode, said in done.stderr), (1, True), done.stderr)

    def test_each_named_stick_gets_the_program_for_its_board_and_chip_one_after_another(self):
        self.a_type("p4-other")
        self.there(bench=stick(302), shelf=stick(103), attic=stick(301), cellar=stick(302, board="p4-other"))
        done = self.run_it("update", "bench", "shelf", "attic", "cellar")
        self.assertEqual(done.returncode, 0, done.stderr)
        rev3, rev1, other = (str(self.at / "cache/puck-stick" / r / "build") for r in ("rev3", "rev1", "p4-other-rev3"))
        self.assertEqual(self.sent(), [["bench", rev3], ["shelf", rev1], ["attic", rev3], ["cellar", other]])
        calls = self.calls.read_text()
        self.assertEqual(calls.count("idf.py"), 3)
        self.assertLess(calls.rindex("idf.py"), calls.index("stick-update"))       # (all, before anything is sent)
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
                done = self.run_it("update", "a", "b", "c", "d", FAILS="b", HOW=how)
                self.assertEqual([n for n, _ in self.sent()], ["a", "b"])
                self.assertEqual((done.returncode, done.stderr), (1, f"puck-stick: {said}, so it wasn't sent to c, d\n"))

    def test_nothing_is_sent_when_something_is_wrong_from_the_start(self):
        self.there(bench=stick(302), shelf=stick(103), old={"about": None}, off=None)
        for args, env, why in ((("bench", "nobody"), {}, "no stick called nobody"), (("bench", "off"), {}, "isn't connected"),
                               (("--all", "--image", str(self.boards)), {}, "goes to sticks by their names"),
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
        for there, why in (({"never": None}, "has ever been there"),
                           ({"bench": stick(302), "odd": stick(302, board="p4-third")}, "'p4-third' isn't a type of board")):
            self.there(**there)                            # (a type this folder has no file of: none of them gets one)
            done = self.run_it("update", "--all")
            self.assertEqual((done.returncode, why in done.stderr), (1, True), done.stderr)
        self.assertEqual(self.sent(), [])
        self.assertNotIn("idf.py -B " + str(self.at / "cache/puck-stick/p4-third"), self.calls.read_text())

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
                asked, built, again, flashed = [c for c in self.calls.read_text().splitlines() if not c.startswith("puck ")]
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
