"""tools/puck, tools/puck-log, tools/puck-forget, tools/box-install and tools/box-switch-over: what they run, here or on
another machine. Nothing leaves this one: ssh is a stand-in that runs the command it was given right here (with dash,
which a box's /bin/sh may be), and so is sudo. What a second audit (2026-12-20) found: a sudo that didn't ask for the
password left it for sh to run as a command; printf %q quoted for bash alone; commands typed as the README printed
them wrote to data/ beside the code instead of where an installed Puck keeps its tokens and home networks."""

import re
import shutil
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "tools"
SERVER = Path(__file__).resolve().parents[1]
SHELL = shutil.which("dash") or "/bin/sh"

SSH = r"""#!/bin/bash
# ssh, standing in: nothing goes anywhere. The last argument is the command, run here as the other side would.
echo "ssh $*" >> "$CALLS"
cmd=${*: -1}
exec "$REMOTE_SH" -c "$cmd"
"""
SUDO = r"""#!/bin/sh
# sudo, standing in. SUDO_MODE=nopass never asks; =pass wants SUDO_WANT on stdin (-S) once, then remembers it.
echo "sudo $*" >> "$CALLS"
from_stdin= check= ask_not=
while [ $# -gt 0 ]; do
    case $1 in -S) from_stdin=1; shift;; -p) shift 2;; -v) check=1; shift;; -n) ask_not=1; shift;; *) break;; esac
done
if [ "$SUDO_MODE" = pass ] && [ ! -f "$SUDO_STAMP" ]; then
    if [ -n "$from_stdin" ] && [ -z "$ask_not" ]; then
        IFS= read -r given
        [ "$given" = "$SUDO_WANT" ] || { echo "Sorry, try again." >&2; exit 1; }
        touch "$SUDO_STAMP"
    else
        echo "sudo: a password is required" >&2; exit 1
    fi
fi
[ -n "$check" ] && exit 0
exec "$@"
"""
SYSTEMCTL = r"""#!/bin/sh
# systemctl, standing in: $UNITS is what is installed ("name state" a line). A unit it doesn't have fails the call.
echo "ran systemctl $*" >> "$CALLS"   # (its own line: the sudo above writes the whole script it is given)
case "$*" in
    *list-unit-files*enabled*) awk '$1 ~ /timer$/ && $2 == "enabled"' "$UNITS";;
    *list-unit-files*) awk '$1 ~ /timer$/' "$UNITS";;
    *is-active*) echo active;;
    *) for u in "$@"; do case $u in *.timer|*.service) grep -q "^$u " "$UNITS" || { echo "no $u" >&2; exit 5; };; esac; done;;
esac
"""
PYTHON = r"""#!/bin/sh
# the box's python, standing in: says what it was asked
for a in "$@"; do printf '[%s]\n' "$a"; done
"""


@unittest.skipUnless(TOOLS.is_dir(), "tools/ isn't here (Puck's box has the server alone)")
class Tools(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="puck tools "))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.conf = self.tmp / "conf"
        self.conf.mkdir()
        self.shims = self.tmp / "shims"
        self.shims.mkdir()
        for name, text in (("ssh", SSH), ("sudo", SUDO), ("journalctl", '#!/bin/sh\necho "journalctl $*" >> "$CALLS"\n')):
            (self.shims / name).write_text(text)
            (self.shims / name).chmod(0o755)
        self.calls = self.tmp / "calls.log"
        self.box = self.tmp / "the box's dir"   # (a space and an apostrophe in the path over there)
        (self.box / "server" / ".venv" / "bin").mkdir(parents=True)
        (self.box / "server" / ".venv" / "bin" / "python").write_text(PYTHON)
        (self.box / "server" / ".venv" / "bin" / "python").chmod(0o755)
        (self.box / "puck.env").write_text("")
        self.marker = self.tmp / "the password ran as a command"

    def env(self, **more):
        return {"HOME": str(self.tmp), "PUCK_CONFIG": str(self.conf), "PATH": f"{self.shims}:/usr/bin:/bin",
                "CALLS": str(self.calls), "REMOTE_SH": SHELL, "LC_ALL": "C", "BOX": "nobody@box.invalid",
                "BOX_DIR": str(self.box), "SUDO_STAMP": str(self.tmp / "sudo-stamp"), **more}

    def run_tool(self, tool, *args, **env):
        return subprocess.run([str(TOOLS / tool), *args], capture_output=True, text=True, timeout=120,
                              env=self.env(**env), stdin=subprocess.DEVNULL)

    ODD = ["Sam's iPhone", "café", 'a "quoted" $(id) `id` \\n word', "--home"]

    def test_arguments_reach_the_other_side_as_given_whatever_its_shell(self):
        for tool, first in (("puck", ["ask", "add"]), ("puck-log", ["--turn"]), ("puck-forget", ["--words"])):
            got = self.run_tool(tool, *first[:1], *first[1:], *self.ODD)
            self.assertEqual(got.returncode, 0, f"{tool}: {got.stderr}")
            said = re.findall(r"^\[(.*)\]$", got.stdout, re.M)
            self.assertEqual(said[-len(self.ODD):], self.ODD, f"{tool} over ssh: {got.stdout} {got.stderr}")
            self.assertIn("ssh", self.calls.read_text(), "(the stand-in, not a real ssh)")

    def sudo_file(self, password: str):
        f = self.conf / "box-sudo"
        f.write_text(password + "\n")
        f.chmod(0o600)

    def test_the_sudo_password_is_never_run_as_a_command(self):
        password = f"touch '{self.marker}'"   # (if anything runs it, this file appears)
        self.sudo_file(password)
        for mode, works in (("nopass", True), ("pass", True)):
            self.calls.unlink(missing_ok=True)
            (self.tmp / "sudo-stamp").unlink(missing_ok=True)
            got = self.run_tool("puck-forget", "--clear-journal", "--yes", SUDO_MODE=mode, SUDO_WANT=password)
            self.assertFalse(self.marker.exists(), f"sudo ({mode}) left the password for sh to run")
            self.assertEqual("journalctl --rotate" in self.calls.read_text(), works, f"{mode}: {got.stderr}")
        self.calls.unlink()
        (self.tmp / "sudo-stamp").unlink()
        got = self.run_tool("puck-forget", "--clear-journal", "--yes", SUDO_MODE="pass", SUDO_WANT="something else")
        self.assertNotIn("journalctl --rotate", self.calls.read_text(), "ran as root without the right password")
        self.assertFalse(self.marker.exists())

    def test_the_box_tools_read_the_password_over_there_first(self):
        for tool in ("box-install", "box-switch-over", "puck-forget"):
            if not (TOOLS / tool).exists():
                continue   # (the box's own installers aren't in every copy of Puck)
            text = (TOOLS / tool).read_text()
            self.assertNotIn("sudo -S -p '' sh", text, tool)
            root_sh = re.search(r"^ROOT_SH='(.*)'$", text, re.M)
            self.assertIsNotNone(root_sh, tool)
            self.assertRegex(text, r'ssh[^\n]*"\$ROOT_SH"', tool)
            password = f"touch '{self.marker}'"
            for mode in ("nopass", "pass"):
                (self.tmp / "sudo-stamp").unlink(missing_ok=True)
                self.calls.unlink(missing_ok=True)
                ran = subprocess.run([SHELL, "-c", root_sh[1]], input=f"{password}\necho as root >> \"$CALLS\"\n",
                                     capture_output=True, text=True, timeout=60,
                                     env=self.env(SUDO_MODE=mode, SUDO_WANT=password))
                self.assertFalse(self.marker.exists(), f"{tool} ({mode}): the password ran as a command")
                self.assertIn("as root", self.calls.read_text(), f"{tool} ({mode}): {ran.stderr}")

    def units(self, server: str) -> dict:
        """A machine with every job Puck ships for the box installed, one of them turned off by hand."""
        (self.shims / "systemctl").write_text(SYSTEMCTL)
        (self.shims / "systemctl").chmod(0o755)
        self.jobs = sorted(p.stem for p in (SERVER / "systemd" / "box").glob("puck-*.timer"))
        self.assertIn("puck-fixes", self.jobs)
        lines = [f"{server} enabled", *(f"{j}.service static" for j in self.jobs),
                 *(f"{j}.timer {'disabled' if j == 'puck-voice' else 'enabled'}" for j in self.jobs)]
        (self.tmp / "units").write_text("\n".join(lines) + "\n")
        return {"UNITS": str(self.tmp / "units")}

    def stopped_then_started(self, server: str):
        """Everything that writes stopped before the reset, and what was on started again after it."""
        calls = [c for c in self.calls.read_text().splitlines() if c.startswith("ran systemctl")]
        stop = next(c for c in calls if " stop " in c).split()
        start = next(c for c in calls if " start " in c).split()
        for job in self.jobs:
            self.assertIn(f"{job}.timer", stop)
            self.assertIn(f"{job}.service", stop)
            (self.assertNotIn if job == "puck-voice" else self.assertIn)(f"{job}.timer", start)
        self.assertIn(server, stop)
        self.assertIn(server, start)

    def test_a_reset_stops_every_nightly_job_there_is(self):
        self.sudo_file("pw")
        got = self.run_tool("puck-forget", "--reset", "brain", "--yes", SUDO_MODE="pass", SUDO_WANT="pw",
                            **self.units("puck.service"))
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertIn("[brain]", got.stdout)
        self.stopped_then_started("puck.service")

    def test_and_so_it_does_here(self):
        here = self.tmp / "puck"   # (a copy of the tool, beside a python that only says what it was asked: no real reset)
        shutil.copytree(self.box / "server", here / "server")
        (here / "tools").mkdir()
        shutil.copy(TOOLS / "puck-forget", here / "tools" / "puck-forget")
        got = subprocess.run([str(here / "tools" / "puck-forget"), "--reset", "brain", "--yes"], capture_output=True,
                             text=True, timeout=60, stdin=subprocess.DEVNULL,
                             env=self.env(BOX="", BOX_DIR="", **self.units("puck-server.service")))
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertIn("[brain]", got.stdout)
        self.stopped_then_started("puck-server.service")

    def test_the_way_back_from_the_box_turns_every_job_off_there(self):
        if not (TOOLS / "box-switch-over").exists():
            self.skipTest("the box's own installers aren't in every copy of Puck")
        text = (TOOLS / "box-switch-over").read_text()
        self.assertNotRegex(text, r"puck-\w+\.timer")   # (asked of systemd, not listed by hand)
        listed = re.search(r"^timers\(\) .*$", text, re.M)[0]
        env = self.env(**self.units("puck.service"))
        got = subprocess.run(["bash", "-c", f'{listed}\n{SHELL} -c "echo $(timers) + $(timers --user)"'],
                             capture_output=True, text=True, timeout=60, env=env)
        there, here = got.stdout.split("+")
        self.assertEqual(sorted(there.split()), [f"{j}.timer" for j in self.jobs], got.stderr)
        self.assertEqual(sorted(here.split()), [f"{j}.timer" for j in self.jobs], got.stderr)

    def test_a_download_cut_off_half_way_replaces_nothing(self):
        """Tailscale's was unpacked as it came, as root, over the copy that runs, and uv's half was then taken for one."""
        if not (TOOLS / "box-install").exists():
            self.skipTest("the box's own installers aren't in every copy of Puck")
        text = (TOOLS / "box-install").read_text()
        self.assertNotRegex(text, r"curl [^\n]*\| *tar")
        steps = {"tailscale": text[text.index('if [ -n "$want" ] && {'):text.index("if [ -d /data/puck/tailscale/state ]")],
                 "uv": text[text.index("    if ! ./uv --version"):text.index("    cd /data/puck/server\n    UV_CACHE_DIR")]}
        whole = self.tmp / "whole"
        (whole / "pkg").mkdir(parents=True)
        for name in ("tailscale", "tailscaled", "uv", "uvx"):
            (whole / "pkg" / name).write_text(f"#!/bin/sh\necho new {name}\n")
            (whole / "pkg" / name).chmod(0o755)
        subprocess.run(["tar", "czf", str(self.tmp / "good.tgz"), "-C", str(whole), "pkg"], check=True)
        good = (self.tmp / "good.tgz").read_bytes()
        (self.tmp / "half.tgz").write_bytes(good[:len(good) // 2])
        (self.shims / "curl").write_text(r"""#!/bin/sh
for a in "$@"; do last=$a; done
case $last in *.sha256) sha256sum "$GOOD";; *) while [ "$1" != -o ]; do shift; done; cp "$SERVED" "$2";; esac
""")
        (self.shims / "curl").chmod(0o755)
        for step, script in steps.items():
            for served, had, now in (("half.tgz", True, "old"), ("half.tgz", False, ""), ("good.tgz", True, "new"), ("good.tgz", False, "new")):
                with self.subTest(step=step, served=served, had=had):
                    here = Path(tempfile.mkdtemp(dir=self.tmp))
                    main = "tailscaled" if step == "tailscale" else "uv"
                    if had:   # (uv's own is fetched only when what is there doesn't run)
                        (here / main).write_text("#!/bin/sh\necho old\n" if step == "tailscale" else "half a program")
                        (here / main).chmod(0o755)
                    subprocess.run([SHELL, "-c", f'set -e; cd "{here}"; T=.; want=tailscale_2_arm64.tgz\n{script}'],
                                   capture_output=True, timeout=60,
                                   env=self.env(GOOD=str(self.tmp / "good.tgz"), SERVED=str(self.tmp / served)))
                    ran = subprocess.run([str(here / main)], capture_output=True, text=True).stdout if (here / main).exists() \
                        and (here / main).read_text().startswith("#!") else ""
                    self.assertEqual(ran.split()[:1], [now] if now and not (step == "uv" and now == "old") else [])
                    if step == "tailscale":
                        self.assertEqual((here / "version").exists(), now == "new")
                        self.assertEqual([p.name for p in here.glob(".new*")], [])

    def test_a_command_of_their_own_stays(self):
        """`build` is a name others have as well: whoever had one in ~/.local/bin would have had Puck's from then on."""
        if not (TOOLS / "box-install").exists():
            self.skipTest("the box's own installers aren't in every copy of Puck")
        text = (TOOLS / "box-install").read_text()
        step = text[text.index("ssh_box 'mkdir -p ~/.local/bin /data/puck/projects"):text.index('echo "== models')]
        root, home = Path(tempfile.mkdtemp(prefix="puck-box-")), self.tmp / "home of theirs"   # (/data/puck there: no space in it)
        self.addCleanup(shutil.rmtree, root, True)
        (home / ".local" / "bin").mkdir(parents=True)
        (home / ".local" / "bin" / "build").write_text("#!/bin/sh\necho mine\n")
        (home / ".local" / "bin" / "tk").symlink_to("/nowhere/tk")
        script = 'set -e\nssh_box() { ' + SHELL + ' -c "$*"; }\n' + step.replace("/data/puck", str(root))
        for time in ("first", "second"):
            with self.subTest(time):
                got = subprocess.run(["bash", "-c", script], capture_output=True, text=True, timeout=60, env=self.env(HOME=str(home)))
                self.assertEqual(got.returncode, 0, got.stderr)
                at = home / ".local" / "bin"
                self.assertEqual((at / "swap").readlink(), root / "bin" / "swap")
                self.assertEqual(((at / "build").read_text(), (at / "tk").readlink()), ("#!/bin/sh\necho mine\n", Path("/nowhere/tk")))
                self.assertEqual(got.stdout.count(" is one of your own and stays"), 2, got.stdout)
                self.assertEqual((home / "projects").readlink(), root / "projects")

    def test_a_login_gets_the_smaller_share_of_the_processor_unless_somebody_set_it(self):
        if not (TOOLS / "box-install").exists():
            self.skipTest("the box's own installers aren't in every copy of Puck")
        text = (TOOLS / "box-install").read_text()
        step = text[text.index('if [ "$(systemctl show user.slice'):text.index("systemctl restart puck-tailscaled.service")]
        (self.shims / "systemctl").write_text('''#!/bin/sh
case "$1" in
show) cat "$SHARE";;
set-property) [ -z "$BROKEN" ] || exit 1; echo "$2 $3" >> "$CALLS"; echo "${3#CPUWeight=}" > "$SHARE";;
*) exit 9;;
esac
''')
        (self.shims / "systemctl").chmod(0o755)
        share = self.tmp / "share"

        def install(**env):
            got = subprocess.run([SHELL, "-c", "set -e\n" + step + "echo went on\n"], capture_output=True, text=True, timeout=30, env=self.env(SHARE=str(share), **env))
            self.assertIn("went on", got.stdout, got.stderr)
            return got.stderr
        for was, then, set_ in (("[not set]", "20", "user.slice CPUWeight=20\n"), ("20", "20", ""), ("100", "100", ""), ("", "", "")):   # (100: taken back by hand)
            with self.subTest(was):
                self.calls.write_text("")
                share.write_text(was + "\n")
                self.assertEqual((install(), share.read_text(), self.calls.read_text()), ("", then + "\n", set_))
        share.write_text("[not set]\n")
        self.assertIn("equal share", install(BROKEN="1"))

    def test_the_box_gets_a_pdf_reader(self):
        """Its system has none: since the move there no paper Puck fetched could be read (2026-12-22)."""
        if not (TOOLS / "box-install").exists():
            self.skipTest("the box's own installers aren't in every copy of Puck")
        text = (TOOLS / "box-install").read_text()
        step = text[text.index('echo "== the PDF reader"'):text.index('echo "== services"')]
        self.assertLess(text.index('echo "== settings'), text.index(step))   # (it adds a line to them)
        (self.shims / "apt-get").write_text("""#!/bin/sh
echo "apt-get $*" >> "$CALLS"
case "$*" in *Dir::State=/*Dir::Cache=/*) ;; *) echo "that needs root" >&2; exit 100;; esac
[ -z "$DOWN" ] || exit 100
case "$*" in *download*) echo a package > poppler-utils_1_arm64.deb;; esac
""")
        (self.shims / "dpkg-deb").write_text("""#!/bin/sh
mkdir -p "$3/usr/bin"; printf '#!/bin/sh\\n%s\\n' "$PROGRAM" > "$3/usr/bin/pdftotext"; chmod +x "$3/usr/bin/pdftotext"
""")
        for shim in ("apt-get", "dpkg-deb"):
            (self.shims / shim).chmod(0o755)
        root = Path(tempfile.mkdtemp(prefix="puck-box-"))   # (/data/puck there: no space in it)
        self.addCleanup(shutil.rmtree, root, True)
        (root / "bin").mkdir()
        env, line = root / "puck.env", f"PUCK_PDFTOTEXT={root}/bin/pdftotext\n"
        env.write_text("PUCK_BRAIN=tiiny\n")

        def install(down="", program="echo pdftotext 1 >&2"):
            self.calls.write_text("")
            script = 'set -euo pipefail\nssh_box() { bash -c "$*"; }\n' + step.replace("/data/puck", str(root)) + "echo went on\n"
            got = subprocess.run([shutil.which("bash") or SHELL, "-c", script], capture_output=True, text=True, timeout=60,
                                 env=self.env(DOWN=down, PROGRAM=program))
            self.assertIn("went on", got.stdout, got.stderr)
            self.assertEqual([p.name for p in (root / "bin").glob(".*")], [])
            return got.stdout + got.stderr
        for bad in ({"down": "1"}, {"program": "exit 127"}):   # (no network; a program that doesn't run there)
            with self.subTest(bad):
                said = install(**bad)
                self.assertIn("couldn't be put there", said)
                self.assertNotIn("No such file", said)
                self.assertEqual(sorted(p.name for p in (root / "bin").iterdir()), [])
                self.assertNotIn("PDFTOTEXT", env.read_text())
        self.assertNotIn("couldn't", install())
        self.assertEqual(subprocess.run([str(root / "bin" / "pdftotext"), "-v"]).returncode, 0)
        self.assertEqual(env.read_text(), "PUCK_BRAIN=tiiny\n" + line)
        install()   # (there already: nothing is fetched, and the setting stands there once)
        self.assertEqual(self.calls.read_text(), "")
        self.assertEqual(env.read_text().count(line), 1)

    def test_the_pairing_tool_asks_the_machine_puck_is_on(self):
        """It went on asking the machine Puck had moved away from: a lost watch couldn't be unpaired (2026-12-22)."""
        (self.shims / "curl").write_text("""#!/bin/sh
echo "curl $*" >> "$CALLS"
printf '{"paired": {}, "pending": {}, "wifi": []}\n200'
""")
        (self.shims / "curl").chmod(0o755)
        (self.conf / "box").write_text("# where Puck is\nBOX='nobody@box.invalid'\nBOX_SSH_PORT=3588\n")
        got = self.run_tool("puck-net", BOX="", PUCK_SERVER="")
        calls = self.calls.read_text()
        self.assertIn("-p 3588 nobody@box.invalid", calls, got.stderr)
        self.assertIn("http://127.0.0.1:8000/puck/debug/net", calls)
        self.calls.write_text("")
        self.run_tool("puck-net", BOX="", PUCK_SERVER="elsewhere.invalid")
        self.assertIn(" elsewhere.invalid ", self.calls.read_text())
        self.calls.write_text("")
        (self.conf / "box").unlink()   # (none named: this machine, whose port here nobody answers)
        got = self.run_tool("puck-net", BOX="", PUCK_SERVER="", PUCK_PORT="9")
        self.assertEqual(self.calls.read_text(), "")
        self.assertIn("isn't answering on port 9", got.stderr)

    def test_the_live_view_reads_pucks_own_log(self):
        """It read the system's journal, which hasn't had the words since 1.13, on the machine Puck had moved away from:
        it showed nothing at all (2026-12-22)."""
        log = "\n".join(("09:15:14 INFO    puck: puck watch:x connected (protocol 3)",
                         "09:15:15 INFO    puck_server.session: heard 1.7s of speech at -36 dBFS: 'What time is it?'",
                         "09:15:15 INFO    puck_server.session: command: Command(kind='time', seconds=0)",
                         "09:15:16 INFO    puck_server.session: say: It's quarter past nine.",
                         "09:15:16 INFO    puck_server.session: turn (watch): stt 0.1s, first audio 0.9s"))
        (self.shims / "ssh").write_text(f"#!/bin/sh\necho \"ssh $*\" >> \"$CALLS\"\ncat <<'END'\n{log}\nEND\n")
        (self.conf / "box").write_text("# where Puck is\nBOX=nobody@box.invalid\nBOX_SSH_PORT=3588\n")
        got = self.run_tool("puck-watch.py", "--since", "9:00", BOX="")
        self.assertIn('"What time is it?" (-36 dB) -> time: "It\'s quarter past nine." | 0.9 s', got.stdout, got.stderr)
        calls = self.calls.read_text()
        self.assertIn("-p 3588", calls)
        self.assertIn("puck_server.privlog", calls)
        self.assertNotIn("journalctl", calls)

    def test_puck_runs_a_command_with_the_installed_settings(self):
        data = self.tmp / "data"
        (self.conf / "puck.env").write_text(f'PUCK_DATA_DIR="{data}"\nPUCK_HOME_NET="always"\n')
        real = SERVER / "data" / "shortcuts.json"
        before = real.read_bytes() if real.exists() else None
        local = {"BOX": "", "BOX_DIR": ""}
        added = self.run_tool("puck", "ask", "add", "Lab iPad", "--home", **local)
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertTrue((data / "shortcuts.json").exists(), "the token went somewhere else")
        self.assertEqual(real.read_bytes() if real.exists() else None, before, "written beside the code")
        said = self.run_tool("puck", "homenet", **local)
        self.assertIn("Every network is home here (PUCK_HOME_NET=always)", said.stdout, said.stderr)
        self.assertEqual(stat.S_IMODE((data / "shortcuts.json").stat().st_mode), 0o600)
        bad = self.run_tool("puck", "ask;id", **local)
        self.assertEqual(bad.returncode, 2)


if __name__ == "__main__":
    unittest.main()
