"""tools/puck, tools/puck-log, tools/puck-forget, tools/box-install and tools/box-switch-over: what they run, here or on
another machine. Nothing leaves this one: ssh is a stand-in that runs the command it was given right here (with dash,
which a box's /bin/sh may be), and so is sudo. What a second audit (2026-12-20) found: a sudo that didn't ask for the
password left it for sh to run as a command; printf %q quoted for bash alone; commands typed as the README printed
them wrote to data/ beside the code instead of where an installed Puck keeps its tokens and home networks."""

import os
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
PYTHON = r"""#!/bin/sh
# the box's python, standing in: says what it was asked
for a in "$@"; do printf '[%s]\n' "$a"; done
"""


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
