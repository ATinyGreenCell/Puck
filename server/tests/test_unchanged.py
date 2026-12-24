"""What is kept of a file until it changes: read again when it has, however soon after the last time.

The clock that files are dated by goes in steps, of 4 milliseconds on the Tiiny box. A file changed twice within one of them
has the same date before and after, and the same length more often than one would think ("25 mg/L" for "50 mg/L")."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from puck_server import app, homenet, lab, machines, memory, notebook, record
from puck_server.machines import prints


def gcode(minutes: int) -> str:
    return f"; estimated printing time (normal mode) = {minutes}m 0s\n"


def enrolled(called: str) -> str:
    return json.dumps({"ot2": {"called": called, "kind": "opentrons", "address": "192.0.2.5"}})


class ReadAgain(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="puck-unchanged-")
        self.addCleanup(tmp.cleanup)
        self.at = Path(tmp.name)
        self.enterContext(mock.patch.object(notebook, "NOTEBOOK_DIR", self.at))
        self.enterContext(mock.patch.dict(os.environ, {"PUCK_MACHINES": str(self.at / "machines.json")}))
        # (the file; how it is read; one text of it and another of the same length, with what is made of each)
        self.kept = {
            "a fact": (memory.file(), lambda: [f.text for f in memory.read()],
                       ("- (2026-12-10) Selects on 50 mg/L kanamycin.\n", ["Selects on 50 mg/L kanamycin."]),
                       ("- (2026-12-10) Selects on 25 mg/L kanamycin.\n", ["Selects on 25 mg/L kanamycin."])),
            "the bench": (lab.path(), lab.read, ("Tray 4: tobacco", "Tray 4: tobacco"), ("Tray 5: tobacco", "Tray 5: tobacco")),
            "a machine": (self.at / "machines.json", lambda: [m.called for m in machines.read()],
                          (enrolled("Jacques"), ["Jacques"]), (enrolled("Jacklyn"), ["Jacklyn"])),
            "a print": (self.at / "lid.gcode", lambda: prints.read_meta(self.at / "lid.gcode")["minutes"],
                        (gcode(41), 41), (gcode(50), 50)),
            "a release": (self.at / "xiaozhi.bin", lambda: app._inspect(self.at / "xiaozhi.bin", lambda data: {"is": data})["is"],
                          ("one", b"one"), ("two", b"two")),
            "what is sent of it": (self.at / "assets.bin", lambda: app._release_bytes(self.at / "assets.bin")[2],
                                   ("one", b"one"), ("two", b"two")),
        }

    def write(self, file: Path, text: str, ago_s: float) -> None:
        file.write_text(text, encoding="utf-8")
        os.utime(file, ns=(self.now - int(ago_s * 1e9),) * 2)

    def test_changed_twice_within_a_step_of_its_clock(self):
        for what, (file, read, *versions) in self.kept.items():
            with self.subTest(what):
                self.now = time.time_ns()
                for text, made_of_it in (*versions, versions[0]):
                    self.write(file, text, 0)
                    self.assertEqual(read(), made_of_it)

    def test_left_alone_it_is_read_once(self):
        """(Changed behind its back, with its date put back: nobody does that, and here it shows what is kept.)"""
        for what, (file, read, (one, made_of_one), (two, _)) in self.kept.items():
            with self.subTest(what):
                self.now = time.time_ns()
                self.write(file, one, 60)
                self.assertEqual(read(), made_of_one)
                if what != "a release":   # (that one goes by the date nobody can put back as well)
                    self.write(file, two, 60)
                    self.assertEqual(read(), made_of_one)

    def test_gone_it_is_gone(self):
        with self.assertRaises(FileNotFoundError):
            record.looks(self.at / "nothing")


class OnTheBox(unittest.TestCase):
    def test_is_where_it_is_installed_and_not_a_copy_there(self):
        """A night's fix is tried in a copy under /data/puck. Every network was home to that one, and the tests about being
        away failed there, whatever the fix."""
        for at, says in (("/data/puck/server", True), ("/home/someone/puck/server", False),
                         ("/data/puck/server/data/fixes/.work-x/copy-y", False)):
            with mock.patch.object(homenet, "SERVER_ROOT", Path(at)):
                self.assertEqual(homenet.on_the_box(), says, at)
