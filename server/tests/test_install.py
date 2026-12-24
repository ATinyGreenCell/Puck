"""tools/install, run in a folder of its own, every outside program stubbed (curl, uv, systemctl, loginctl, launchctl):
nothing is fetched, installed or started, and the real home folder is never touched. What an audit (2026-12-20) found:
a path with a space broke the service, a broken archive was kept and the install said "done", nothing fetched was
checked, the meaning model's weights were never fetched, a model was "pulled" when another of its family was."""

import hashlib
import os
import plistlib
import re
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

INSTALL = Path(__file__).resolve().parents[2] / "tools" / "install"
PARAKEET = "sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"

CURL = r"""#!/bin/bash
echo "curl $*" >> "$CALLS"
out="" url=""
while [ $# -gt 0 ]; do case "$1" in -o) out="$2"; shift 2;; http*) url="$1"; shift;; *) shift;; esac; done
case "$url" in
    *11434/api/tags) [ -n "${OLLAMA_TAGS:-}" ] && { printf '%s' "$OLLAMA_TAGS"; exit 0; }; exit 7;;
    *:8080/v1/models) [ -n "${LLAMA_MODELS:-}" ] && { printf '%s' "$LLAMA_MODELS"; exit 0; }; exit 7;;
    */v1/models) exit 7;;
esac
[ -f "$SERVED/$(basename "$url")" ] || exit 22
cp "$SERVED/$(basename "$url")" "$out"
"""
RECORD = '#!/bin/bash\necho "$(basename "$0") $*" >> "$CALLS"\n'


@unittest.skipUnless(INSTALL.exists(), "tools/ isn't here (Puck's box has the server alone)")
@unittest.skipUnless(shutil.which("bash") and shutil.which("tar") and shutil.which("bzip2"), "needs bash, tar, bzip2")
class Installing(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="puck install "))   # (a space in every path from here)
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = self.tmp / "Sam's Lab & Co" / "puck"
        (self.root / "tools").mkdir(parents=True)
        (self.root / "server" / ".venv" / "bin").mkdir(parents=True)
        for program in ("puck-server", "python"):
            (self.root / "server" / ".venv" / "bin" / program).write_text("#!/bin/sh\n")
            (self.root / "server" / ".venv" / "bin" / program).chmod(0o755)
        self.home = self.tmp / "home dir"
        self.home.mkdir()
        self.shims = self.tmp / "shims"
        self.shims.mkdir()
        for name, text in (("curl", CURL), ("uv", RECORD), ("systemctl", RECORD), ("loginctl", RECORD),
                           ("launchctl", RECORD)):
            (self.shims / name).write_text(text)
            (self.shims / name).chmod(0o755)
        self.calls = self.tmp / "calls.log"
        self.served = self.tmp / "served"
        self.served.mkdir()
        self.files = {}   # path under models/ -> what the stub hands out for it
        script = INSTALL.read_text()
        for path in re.findall(r"^[0-9a-f]{64}  (\S+)$", script, re.M):
            path = path.replace("$parakeet", PARAKEET)
            self.files[path] = self.archive() if path.endswith(".tar.bz2") else f"model {path}\n".encode()
            self.serve(path, self.files[path])
        self.write_installer(script)

    def archive(self) -> bytes:
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / PARAKEET).mkdir()
            (Path(d) / PARAKEET / "tokens.txt").write_text("<blk> 0\n")
            out = Path(d) / "a.tar.bz2"
            with tarfile.open(out, "w:bz2") as t:
                t.add(Path(d) / PARAKEET, arcname=PARAKEET)
            return out.read_bytes()

    def serve(self, path: str, data: bytes) -> None:
        name = Path(path).name.replace("+", "%2B")   # (as the URL names it)
        (self.served / name).write_bytes(data)

    def write_installer(self, script: str, sums: dict | None = None) -> None:
        """The real installer, expecting the stub's files: their hashes in place of the publishers'."""
        sums = sums or {p: hashlib.sha256(d).hexdigest() for p, d in self.files.items()}

        def swap(m):
            path = m[2].replace("$parakeet", PARAKEET)
            return f"{sums.get(path, m[1])}  {m[2]}"
        (self.root / "tools" / "install").write_text(re.sub(r"^([0-9a-f]{64})  (\S+)$", swap, script, flags=re.M))

    def run_it(self, *args, darwin=False, yes=True, answer=None, **env):
        if darwin:
            (self.shims / "uname").write_text("#!/bin/bash\necho Darwin\n")
            (self.shims / "uname").chmod(0o755)
        return subprocess.run(["bash", str(self.root / "tools" / "install"), *(["--yes"] if yes else []), *args],
                              capture_output=True, input=answer, stdin=None if answer is not None else subprocess.DEVNULL,
                              text=True, timeout=120, preexec_fn=lambda: os.umask(0o022),
                              env={"HOME": str(self.home), "USER": "someone", "PATH": f"{self.shims}:/usr/bin:/bin",
                                   "CALLS": str(self.calls), "SERVED": str(self.served), **env})

    def calls_made(self) -> str:
        return self.calls.read_text() if self.calls.exists() else ""

    def models(self) -> Path:
        return self.root / "server" / "models"

    def test_paths_with_spaces_an_apostrophe_and_an_ampersand_on_linux(self):
        done = self.run_it()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        unit = (self.home / ".config" / "systemd" / "user" / "puck-server.service").read_text()
        server = self.root / "server"
        # (an apostrophe in a program's own path is refused by systemd: it is started through sh, the path an argument)
        self.assertIn(f'ExecStart=/bin/sh -c \'exec "$$0" "$$@"\' "{server}/.venv/bin/puck-server"\n', unit)
        self.assertIn(f"WorkingDirectory={server}\n", unit)
        self.assertIn("MemorySwapMax=0", unit)
        nightly = (self.home / ".config" / "systemd" / "user" / "puck-memory.service").read_text()
        self.assertIn(f'"{server}/.venv/bin/python" -m puck_server.memory\n', nightly)
        self.check_units("puck-server.service", "puck-memory.service")
        # the settings, as a shell reads them (the --no-service way) and as systemd does
        env = self.home / ".config" / "puck" / "puck.env"
        self.assertEqual(oct(env.stat().st_mode & 0o777), "0o600")
        read = subprocess.run(["bash", "-c", 'set -a; . "$1"; printf "%s" "$PUCK_DATA_DIR"', "_", str(env)],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(read.stdout, str(self.home / ".local" / "share" / "puck"), read.stderr)
        # every model, the meaning model's weights included, and the archive unpacked and gone
        for path, data in self.files.items():
            if not path.endswith(".tar.bz2"):
                self.assertEqual((self.models() / path).read_bytes(), data, path)
        self.assertTrue((self.models() / "embeddinggemma-300m" / "onnx" / "model_quantized.onnx_data").exists())
        self.assertTrue((self.models() / "asr" / PARAKEET / "tokens.txt").exists())
        self.assertFalse((self.models() / "asr" / f"{PARAKEET}.tar.bz2").exists())
        self.assertEqual(oct((self.home / ".local" / "share" / "puck" / "notebook").stat().st_mode & 0o777), "0o700")
        self.assertIn("systemctl --user restart puck-server.service", self.calls_made())

    def check_units(self, *names):
        """systemd's own check of what was written, where there is a systemd to ask (it reads files, starts nothing)."""
        if not shutil.which("systemd-analyze"):
            return
        for name in names:
            checked = subprocess.run(["systemd-analyze", "verify", "--man=no",
                                      str(self.home / ".config" / "systemd" / "user" / name)],
                                     capture_output=True, text=True, timeout=60)
            for trouble in ("not executable", "special characters", "bad unit file", "fatal error", "No such file"):
                self.assertNotIn(trouble, checked.stdout + checked.stderr, name)

    def test_a_plain_path_is_started_as_it_is(self):
        plain = self.tmp / "Lab Projects" / "puck"
        shutil.copytree(self.root, plain)
        done = subprocess.run(["bash", str(plain / "tools" / "install"), "--yes"], capture_output=True, text=True,
                              timeout=120, env={"HOME": str(self.home), "USER": "someone",
                                                "PATH": f"{self.shims}:/usr/bin:/bin", "CALLS": str(self.calls),
                                                "SERVED": str(self.served)})
        self.assertEqual(done.returncode, 0, done.stderr)
        unit = (self.home / ".config" / "systemd" / "user" / "puck-server.service").read_text()
        self.assertIn(f'ExecStart="{plain}/server/.venv/bin/puck-server"\n', unit)
        self.check_units("puck-server.service", "puck-review.service")

    def test_run_again_it_fetches_nothing_and_starts_puck_again(self):
        ollama = '{"models":[{"name":"qwen3:30b-a3b","model":"qwen3:30b-a3b"}]}'   # (its model server still answering)
        self.assertEqual(self.run_it(OLLAMA_TAGS=ollama).returncode, 0)
        self.calls.unlink()
        again = self.run_it(OLLAMA_TAGS=ollama)
        self.assertEqual(again.returncode, 0, again.stderr)
        self.assertNotIn(" -o ", self.calls_made(), "fetched again")
        self.assertIn("kept as it is", again.stdout)
        self.assertIn("systemctl --user restart puck-server.service", self.calls_made())

    def settings(self) -> dict:
        read = subprocess.run(["bash", "-c", 'set -a; . "$1"; printf "%s|%s|%s" "$PUCK_MODEL_API" "$PUCK_MODEL_URL" '
                               '"$PUCK_LOCAL_MODEL"', "_", str(self.home / ".config" / "puck" / "puck.env")],
                              capture_output=True, text=True, timeout=30)
        return dict(zip(("api", "url", "model"), read.stdout.split("|")))

    def test_run_again_when_the_model_server_it_had_is_gone(self):
        """(a second audit: run again after llama-server stopped and Ollama took over, Puck was started again on the
        dead one without a word)"""
        llama = '{"data":[{"id":"qwen3-30b-a3b-q4"}]}'
        ollama = '{"models":[{"name":"qwen3:30b-a3b","model":"qwen3:30b-a3b"}]}'
        self.assertEqual(self.run_it("--no-service", LLAMA_MODELS=llama).returncode, 0)
        self.assertEqual(self.settings(), {"api": "openai", "url": "http://127.0.0.1:8080", "model": "qwen3-30b-a3b-q4"})
        kept = self.run_it("--no-service", yes=False, answer="n\n", OLLAMA_TAGS=ollama)
        self.assertIn("doesn't answer", kept.stdout)
        self.assertIn("can't think until", kept.stderr)
        self.assertEqual(self.settings()["url"], "http://127.0.0.1:8080", "changed without a yes")
        switched = self.run_it(OLLAMA_TAGS=ollama)
        self.assertEqual(switched.returncode, 0, switched.stderr)
        self.assertIn("your settings use http://127.0.0.1:11434 now", switched.stdout)
        self.assertEqual(self.settings(), {"api": "ollama", "url": "http://127.0.0.1:11434", "model": "qwen3:30b-a3b"})
        self.assertIn("systemctl --user restart puck-server.service", self.calls_made())
        gone = self.run_it("--no-service")   # (and now nothing answers at all)
        self.assertIn("WARNING: the model server in your settings", gone.stderr)
        still = self.run_it("--no-service", OLLAMA_TAGS=ollama)
        self.assertIn("kept as it is", still.stdout)

    def test_a_file_that_is_not_the_publishers_is_never_kept(self):
        self.serve("kokoro-v1.0.int8.onnx", b"something else\n")
        done = self.run_it()
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("isn't the file Puck was made with", done.stderr)
        self.assertFalse((self.models() / "kokoro-v1.0.int8.onnx").exists())
        self.assertFalse((self.models() / "kokoro-v1.0.int8.onnx.part").exists())
        self.assertNotIn("systemctl", self.calls_made(), "started anyway")

    def test_a_broken_archive_stops_the_install_and_goes(self):
        broken = b"BZh91AY&SY not an archive at all"
        self.files[f"asr/{PARAKEET}.tar.bz2"] = broken
        self.serve(f"asr/{PARAKEET}.tar.bz2", broken)
        self.write_installer(INSTALL.read_text())   # (its hash is the broken one's: only unpacking can tell)
        done = self.run_it()
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn("wouldn't unpack", done.stderr)
        self.assertFalse((self.models() / "asr" / f"{PARAKEET}.tar.bz2").exists())
        self.assertFalse((self.models() / "asr" / PARAKEET).exists())

    def test_only_that_exact_model_counts_as_pulled(self):
        other = '{"models":[{"name":"qwen3:8b","model":"qwen3:8b"},{"name":"qwen3-coder:30b"}]}'
        self.assertIn("isn't pulled yet", self.run_it("--no-service", OLLAMA_TAGS=other).stdout)
        it = '{"models":[{"name":"qwen3:30b-a3b","model":"qwen3:30b-a3b"}]}'
        self.assertNotIn("isn't pulled yet", self.run_it("--no-service", OLLAMA_TAGS=it).stdout)

    def test_on_macos_the_plist_holds_any_path(self):
        done = self.run_it(darwin=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        with open(self.home / "Library" / "LaunchAgents" / "net.puck.server.plist", "rb") as f:
            plist = plistlib.load(f)
        self.assertEqual(plist["ProgramArguments"], [str(self.root / "server" / ".venv" / "bin" / "puck-server")])
        self.assertEqual(plist["EnvironmentVariables"]["PUCK_DATA_DIR"], str(self.home / ".local" / "share" / "puck"))
        self.assertEqual(plist["Umask"], 0o077)
        self.assertIn("launchctl load", self.calls_made())

    def test_a_path_the_service_files_cannot_hold_is_refused_before_anything_is_done(self):
        odd = self.tmp / "price$HOME" / "puck"
        shutil.copytree(self.root, odd)
        done = subprocess.run(["bash", str(odd / "tools" / "install"), "--yes"], capture_output=True, text=True,
                              timeout=60, env={"HOME": str(self.home), "PATH": f"{self.shims}:/usr/bin:/bin",
                                               "CALLS": str(self.calls), "SERVED": str(self.served)})
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("can't be set up", done.stderr)
        self.assertEqual(self.calls_made(), "", "it went on")


if __name__ == "__main__":
    unittest.main()
