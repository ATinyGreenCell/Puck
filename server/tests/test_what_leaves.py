"""What leaves the machine Puck runs on is what server/README.md says leaves it ("Your data"): nothing that a library in it
sends of its own accord."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src"


class OfItsOwnAccord(unittest.TestCase):
    def test_the_library_that_runs_the_models_reports_to_nobody(self):
        """onnxruntime does, from its 1.32 on, unless it is told not to before it is loaded. (Found 2026-12-23 by a file it
        left in the temp folder.) It gives the computer a number first, in the home folder, and that is how it shows."""
        for what, does in (("in Puck itself", "import puck_server.audio"),
                           ("in what Puck starts", "import puck_server, subprocess, sys\n"
                                                   "subprocess.run([sys.executable, '-c', 'import onnxruntime'], check=True)")):
            with self.subTest(what), tempfile.TemporaryDirectory() as home:
                env = {k: v for k, v in os.environ.items() if k not in ("ORT_DISABLE_TELEMETRY", "XDG_CACHE_HOME")}
                subprocess.run([sys.executable, "-c", does], check=True, timeout=60, capture_output=True,
                               env={**env, "HOME": home, "TMPDIR": home, "PYTHONPATH": str(SRC), "PYTHONDONTWRITEBYTECODE": "1"})
                self.assertEqual(sorted(str(p.relative_to(home)) for p in Path(home).rglob("*")), [])


if __name__ == "__main__":
    unittest.main()
