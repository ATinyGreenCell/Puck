"""The to-do list: todo.md beside the notebook, and what Puck does when asked."""

import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from puck_server import notebook, todo
from puck_server.commands import parse

import test_realtime
from test_commands import PuckWS
from test_realtime import Recorder

setUpModule = test_realtime.setUpModule
tearDownModule = test_realtime.tearDownModule


class TempNotebook(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name))
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()


class Store(TempNotebook):
    def test_add_find_complete_remove(self):
        self.assertEqual(todo.add("order more ampicillin."), 1)
        self.assertEqual(todo.add("pour LB plates"), 2)
        self.assertEqual(todo.open_items(), ["Order more ampicillin", "Pour LB plates"])
        self.assertEqual(todo.find("number two"), ("one", ["Pour LB plates"]))
        self.assertEqual(todo.find("the first one"), ("one", ["Order more ampicillin"]))
        self.assertEqual(todo.find("the ampicillin one"), ("one", ["Order more ampicillin"]))
        self.assertEqual(todo.find("autoclave"), ("none", []))
        self.assertTrue(todo.complete("Pour LB plates"))
        self.assertEqual(todo.open_items(), ["Order more ampicillin"])
        self.assertTrue(todo.remove("Order more ampicillin"))
        self.assertEqual(todo.open_items(), [])
        self.assertIn("- [x] Pour LB plates (added", todo.path().read_text())

    def test_hand_edits_are_kept(self):
        todo.path().write_text("# To-do\n\nSome notes of mine.\n\n- [ ] Buy tips\n* [X] Old thing\n")
        todo.add("call facilities")
        text = todo.path().read_text()
        self.assertIn("Some notes of mine.", text)
        self.assertEqual(todo.open_items(), ["Buy tips", "Call facilities"])

    def test_two_similar_items_are_asked_about(self):
        todo.add("pour LB plates")
        todo.add("pour kanamycin plates")
        status, items = todo.find("pour plates")
        self.assertEqual(status, "several")


class Parsing(unittest.TestCase):
    CASES = [
        ("Can you add to my to-do list?", "todo_ask", ""),
        ("Add to my to-do list.", "todo_ask", ""),
        ("Add order more ampicillin to my to-do list.", "todo_add", "order more ampicillin"),
        ("Add to my to-do list: email Dave about the spin columns", "todo_add", "email Dave about the spin columns"),
        ("Put pour LB plates on my to-do list", "todo_add", "pour LB plates"),
        ("New to-do: autoclave the waste", "todo_add", "autoclave the waste"),
        ("What's on my to-do list?", "todo_read", ""),
        ("What do I need to do today?", "todo_read", ""),
        ("Cross off number two", "todo_done", "number two"),
        ("Mark pour plates as done", "todo_done", "pour plates"),
        ("Remove buy tips from my to-do list", "todo_remove", "buy tips"),
    ]

    def test_phrases(self):
        for said, kind, text in self.CASES:
            with self.subTest(said):
                cmd = parse(said)
                self.assertEqual((cmd.kind, cmd.text), (kind, text))

    def test_not_to_dos(self):
        for said in ("Add 5 microliters to the tube", "cross the street", "what do I do next with the gel"):
            with self.subTest(said):
                cmd = parse(said)
                self.assertFalse(cmd is not None and cmd.kind.startswith("todo_"), said)


class ThroughTheSession(unittest.IsolatedAsyncioTestCase):
    session = test_realtime.Realtime.session
    feed = test_realtime.Realtime.feed
    settle = test_realtime.Realtime.settle

    async def asyncSetUp(self):
        self.mic = test_realtime.Mic()
        self.tmp = tempfile.TemporaryDirectory()
        self.patch = mock.patch.object(notebook, "NOTEBOOK_DIR", Path(self.tmp.name))
        self.patch.start()

    async def asyncTearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    async def say(self, s, ctx, text):
        ctx.stt.transcribe = lambda audio: text
        await self.feed(s, 600, True)
        await self.feed(s, 900, False)
        await self.settle(s)

    def said(self):
        return [o["text"] for _, k, o in self.ws.sent
                if k == "json" and o.get("type") == "tts" and o.get("state") == "sentence_start"]

    async def test_add_read_and_cross_off(self):
        self.ws = PuckWS()
        ctx = Recorder()
        s = self.session(ctx)
        self.ws.session = s
        await self.say(s, ctx, "Can you add to my to-do list?")
        await self.say(s, ctx, "Order more ampicillin.")
        await self.say(s, ctx, "Add pour LB plates to my to-do list.")
        await self.say(s, ctx, "What's on my to-do list?")
        await self.say(s, ctx, "Cross off number one.")
        said = " ".join(self.said())
        self.assertIn("What should I add?", said)
        self.assertIn("Added: Order more ampicillin.", said)
        self.assertIn("Added: Pour LB plates. That's 2 things on your list.", said)
        self.assertIn("You have 2 things to do. 1, Order more ampicillin. 2, Pour LB plates.", said)
        self.assertIn("Crossed off: Order more ampicillin.", said)
        self.assertEqual(todo.open_items(), ["Pour LB plates"])
        self.assertEqual(ctx.asked, [], "the to-do list never goes through the model")


if __name__ == "__main__":
    unittest.main()
