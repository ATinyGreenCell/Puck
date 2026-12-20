"""The last module of a full run (discover takes them in name order): no test may have written into the real data
folder or the real notebook. Two did, on every run, unnoticed for days (a lab entry, from 2026-12-18; a wrist-flick
sample, from 2026-12-19), until a full run was checked afterwards (2026-12-20). Run alone, it checks only itself.

The paths are worked out here as the modules work them out, not read from them: test_session points the modules'
own at a temporary folder, which is the point."""
import os
import time
import unittest
from pathlib import Path

from puck_server import config

# What importing the server may make on a fresh checkout, which isn't anyone's words.
MADE_AT_START = {"device_token", "away_secret"}


def _process_started() -> float | None:
    """When this process began (Linux), or None elsewhere."""
    try:
        ticks = int(Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19])
        boot = next(int(line.split()[1]) for line in Path("/proc/stat").read_text().splitlines()
                    if line.startswith("btime "))
    except (OSError, ValueError, IndexError, StopIteration):
        return None
    return boot + ticks / os.sysconf("SC_CLK_TCK")


def _real_folders() -> list[Path]:
    notebook = Path(os.environ.get("PUCK_NOTEBOOK_DIR") or Path.home() / "puck" / "notebook").expanduser()
    return [config.DATA_DIR, notebook]


def written_since(since: float, roots: list[Path] | None = None) -> list[str]:
    wrote = []
    for root in roots if roots is not None else _real_folders():
        if not root.is_dir():
            continue
        for p in root.rglob("*"):
            try:
                if p.is_file() and not p.is_symlink() and p.stat().st_mtime > since:
                    if not (p.parent == config.DATA_DIR and p.name in MADE_AT_START):
                        wrote.append(str(p))
            except OSError:
                continue
    return sorted(wrote)


class NothingReal(unittest.TestCase):
    def test_no_test_wrote_into_the_real_data_or_notebook(self):
        since = _process_started()
        if since is None:
            self.skipTest("no way to tell when this process began here")
        self.assertEqual(written_since(since - 1), [],
                         "a test wrote into the real data folder or notebook: point it at a temporary one "
                         "(test_session does that for the notebook, the lab-entry files and the training data)")

    def test_it_would_see_one(self):
        # A file written now, in a real folder's place, is found: the check above can fail.
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            saved = config.DATA_DIR
            config.DATA_DIR = Path(tmp)
            try:
                (Path(tmp) / "training").mkdir()
                (Path(tmp) / "training" / "x.json").write_text("{}")
                (Path(tmp) / "device_token").write_text("t")
                self.assertEqual(written_since(time.time() - 60, [Path(tmp)]), [str(Path(tmp) / "training" / "x.json")])
            finally:
                config.DATA_DIR = saved


if __name__ == "__main__":
    unittest.main()
