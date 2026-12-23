"""What makes a command on Puck's machine its own user's (config.own_token): a file only that user can read, which the
server makes, and which nobody is told. Until 2026-12-23 it was the device token, which any body that asks for its
settings is told. (The routes that ask for it: test_stickware, test_forget.)"""

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import make_mocked_request

from puck_server import app as puck_app
from puck_server import config


class OwnToken(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.at = Path(folder.name) / "data"
        p = mock.patch.object(config, "DATA_DIR", self.at)
        p.start()
        self.addCleanup(p.stop)

    def test_the_server_makes_it_and_whoever_reads_it_does_not(self):
        self.assertEqual(config.own_token(), "")
        self.assertFalse(self.at.exists())
        made = config.own_token(make=True)
        self.assertRegex(made, r"[0-9a-f]{32}")
        self.assertEqual((config.own_token(), config.own_token(make=True)), (made, made))
        self.assertNotEqual(config._device_token(), made)
        (self.at / "own_token").write_text("")                       # (a full disk left it so)
        self.assertEqual(config.own_token(), "")
        self.assertRegex(config.own_token(make=True), r"[0-9a-f]{32}")

    def test_only_its_own_user_can_read_either_at_any_moment(self):
        real, seen = os.replace, []

        def replace(a, b):
            seen.append(stat.S_IMODE(os.stat(a).st_mode))
            real(a, b)
        was = os.umask(0)
        try:
            self.at.mkdir()
            (self.at / "own_token.tmp").write_text("left behind")    # (by one that was stopped in the middle, once)
            with mock.patch.object(config.os, "replace", replace):
                config.own_token(make=True)
                config._device_token()
        finally:
            os.umask(was)
        self.assertEqual(seen, [0o600, 0o600])
        for name in ("own_token", "device_token"):
            self.assertEqual(stat.S_IMODE((self.at / name).stat().st_mode), 0o600)

    def test_nothing_is_the_right_answer_while_there_is_none(self):
        def ask(authorization):
            transport = mock.Mock()
            transport.get_extra_info.side_effect = lambda k, d=None: ("127.0.0.1", 5555) if k == "peername" else d
            puck_app._require_own_user(make_mocked_request("POST", "/", transport=transport, headers={
                "Host": "127.0.0.1:8000", "X-Puck-Debug": "1", "Authorization": authorization}))
        for given in ("Bearer ", "Bearer", ""):
            with self.subTest(given), self.assertRaises(web.HTTPForbidden):
                ask(given)
        ask(f"Bearer {config.own_token(make=True)}")
        with self.assertRaises(web.HTTPForbidden):
            ask(f"Bearer {config._device_token()}")


if __name__ == "__main__":
    unittest.main()
