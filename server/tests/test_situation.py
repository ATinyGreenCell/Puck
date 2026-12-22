"""Where Puck says it is, and whether a skill's needs hold there (situation.py).

What Puck says about itself and what it lets a skill do come from one record: these pin both halves, and that the
record is read from the running server's own state -- never a sentence about a machine it has left ("I reach
the old server", said for two days after Puck moved to the Tiiny box, 2026-12-20).
"""

import re
import types
import unittest
from pathlib import Path
from unittest import mock

from puck_server import situation
from puck_server.situation import Situation

SESSION_PY = Path(situation.__file__).with_name("session.py")


def watch_away(**kw) -> Situation:
    base = dict(machine="your Tiiny box", on_box=True, model="Qwen 4", model_where="on its NPU",
                npu=("my brain", "my voice"), body="watch", away=True, paired=True,
                sensors=("heart_rate", "steps", "light"))
    base.update(kw)
    return Situation(**base)


class Needs(unittest.TestCase):
    def test_every_need_that_holds_says_nothing(self):
        sit = watch_away(machines=("the laptop",), machine_ids=("laptop",))   # (said, and as a need names it)
        self.assertEqual(sit.lacks(()), "")
        self.assertEqual(sit.lacks(("brain", "web", "watch", "sensor:light", "machine:laptop")), "")

    def test_each_failing_need_says_why(self):
        self.assertIn("web lookups are switched off", watch_away(web=False).lacks(("web",)))
        self.assertIn("bench puck", watch_away().lacks(("puck",)))
        self.assertIn("your watch", watch_away(body="puck").lacks(("watch",)))
        self.assertIn("from away", watch_away().lacks(("home",)))
        self.assertIn("isn't one", watch_away(away=False, home=False).lacks(("home",)))
        self.assertIn("pressure sensor", watch_away().lacks(("sensor:pressure",)))
        self.assertIn("isn't enrolled", watch_away().lacks(("machine:laptop",)))
        self.assertIn("the Tiiny box is locked", watch_away(brain_trouble="the Tiiny box is locked").lacks(("brain",)))

    def test_a_need_it_cant_check_is_refused_not_passed(self):
        self.assertTrue(watch_away().lacks(("telepathy",)))
        self.assertTrue(watch_away().lacks(("sensor:",)))
        self.assertTrue(watch_away().lacks(("machine:Laptop; rm",)))
        self.assertFalse(situation.need_ok("nonsense"))
        self.assertTrue(situation.need_ok("machine:lab-pc"))


class Said(unittest.TestCase):
    def test_where_names_the_machine_the_brain_and_how_the_body_reaches_it(self):
        said = " ".join(watch_away().where())
        self.assertIn("I'm running on your Tiiny box", said)
        self.assertIn("thinking with Qwen 4 on its NPU", said)
        self.assertIn("through your watch, over the internet, through Tailscale Funnel", said)
        said = " ".join(watch_away(body="puck", away=False).where())
        self.assertIn("through the bench puck, over your home network", said)

    def test_where_says_when_the_brain_is_in_trouble_and_when_this_isnt_home(self):
        said = " ".join(watch_away(brain_trouble="the Tiiny box is busy", home=False).where())
        self.assertIn("isn't answering right now: the Tiiny box is busy", said)
        self.assertIn("don't know as home", said)

    def test_off_home_nothing_is_said_to_be_the_home_network(self):
        sit = watch_away(away=False, home=False)
        said = " ".join(sit.where())
        self.assertIn("don't know as home", said)
        self.assertNotIn("your home network", said)
        self.assertIn("over this network", said)
        self.assertNotIn("your home network", sit.connection())
        self.assertNotIn("your home network", watch_away(body="puck", away=False, home=False).connection("CafeNet"))

    def test_connection_names_where_puck_really_runs(self):
        self.assertIn("I reach your Tiiny box over the internet", watch_away().connection())
        self.assertIn("talking to your Tiiny box directly", watch_away(away=False).connection())
        self.assertIn("on the Wi-Fi network LabNet", watch_away(body="puck", away=False).connection("LabNet"))
        self.assertIn("labpc", watch_away(machine="labpc").connection())

    def test_no_spoken_sentence_in_the_session_names_a_machine_by_hand(self):
        """The bug itself: a machine's name written into what Puck says, left behind when Puck moved."""
        source = SESSION_PY.read_text()
        spoken = re.findall(r'"[^"\n]*old server[^"\n]*"', source)
        self.assertEqual(spoken, [], "a sentence names the old server: say situation.of(self).machine instead")

    def test_reach_lists_what_holds_and_says_no_machine_is_enrolled(self):
        said = watch_away().reach()
        self.assertEqual(said[0], "From here I can search the web and read and write your lab notebook.")
        self.assertIn("your heart rate, your steps and the light level", said[1])
        self.assertEqual(said[-1], "I can't reach any other machine: none is enrolled yet.")
        said = watch_away(web=False, body="puck", machines=("laptop",)).reach()
        self.assertNotIn("search the web", said[0])
        self.assertIn("I can also reach laptop.", said)
        self.assertIn("My web lookups are switched off.", said)

    def test_listed_says_a_list_as_it_is_said(self):
        self.assertEqual(situation.listed([]), "")
        self.assertEqual(situation.listed(["a"]), "a")
        self.assertEqual(situation.listed(["a", "b", "c"]), "a, b and c")


class FromTheServer(unittest.TestCase):
    """situation.of() reads the running server: these fakes stand where the real objects stand."""

    def ctx(self, **kw):
        settings = types.SimpleNamespace(brain="tiiny", tiiny_model="tiiny/Qwen/Qwen4-35B-A3B", on_tiiny=True,
                                         lookups=True, model="claude-x")
        settings.__dict__.update(kw.pop("settings", {}))
        ctx = types.SimpleNamespace(settings=settings, brain=types.SimpleNamespace(web=object(), brain_fault=""),
                                    at_home=True, away=None, stt=None, tts=None)
        ctx.__dict__.update(kw)
        return ctx

    def session(self, ctx, kind="watch", links=None, device="c0ffee123456"):
        body = types.SimpleNamespace(kind=kind, model="Pixel Watch 4", sensors=("heart_rate", "light"))
        return types.SimpleNamespace(ctx=ctx, body=body, links=links, via="", device_id=device)

    def test_on_the_box(self):
        CohereSTT = type("CohereSTT", (), {})
        stt = CohereSTT()
        stt.worker, stt.command = object(), ["/data/puck/cohere/venv/bin/python", "/data/puck/cohere/cohere_box_worker.py"]
        NpuVoice = type("NpuVoice", (), {})
        voice = NpuVoice()
        voice.worker = object()
        tts = types.SimpleNamespace(kokoro=types.SimpleNamespace(sess=voice))
        keys = types.SimpleNamespace(key_for=lambda device: "key" if device == "c0ffee123456" else None)
        ctx = self.ctx(stt=stt, tts=tts, away=keys)
        with mock.patch.object(situation.homenet, "on_the_box", return_value=True):
            sit = situation.of(self.session(ctx, links=object()))
        self.assertEqual(sit.machine, "your Tiiny box")
        self.assertTrue(sit.on_box)
        self.assertEqual((sit.model, sit.model_where), ("Qwen 4", "on its NPU"))
        self.assertEqual(sit.npu, ("my brain", "my ear's encoder", "my voice"))
        self.assertTrue(sit.away and sit.paired and sit.web)
        self.assertEqual(sit.body, "watch")
        self.assertEqual(sit.sensors, ("heart_rate", "light"))

    def test_off_the_box_nothing_is_claimed_for_the_npu_but_the_brain(self):
        ctx = self.ctx()
        with mock.patch.object(situation.homenet, "on_the_box", return_value=False), \
                mock.patch.object(situation, "_host", return_value="labpc"):
            sit = situation.of(self.session(ctx))
        self.assertEqual(sit.machine, "labpc")
        self.assertEqual(sit.model_where, "on your Tiiny box")
        self.assertEqual(sit.npu, ("my brain",))
        self.assertFalse(sit.paired)

    def test_an_npu_voice_whose_worker_is_gone_is_the_processor_speaking(self):
        NpuVoice = type("NpuVoice", (), {})
        voice = NpuVoice()
        voice.worker = None
        ctx = self.ctx(tts=types.SimpleNamespace(kokoro=types.SimpleNamespace(sess=voice)))
        with mock.patch.object(situation.homenet, "on_the_box", return_value=True):
            self.assertNotIn("my voice", situation.of(self.session(ctx)).npu)

    def test_a_brain_that_cant_be_asked_for_a_skill(self):
        ctx = self.ctx()
        self.assertFalse(situation.of(self.session(ctx)).brain_asks)   # (the fake brain has no one_off)
        ctx.brain.one_off = lambda *a, **k: None
        self.assertTrue(situation.of(self.session(ctx)).brain_asks)
        self.assertIn("can't be", watch_away(brain_asks=False).lacks(("brain",)))

    def test_a_shortcut_is_never_said_to_be_home_or_away(self):
        ctx = self.ctx()
        sit = situation.of(self.session(ctx, kind="phone", links=object()))
        self.assertFalse(sit.away)
        self.assertEqual(sit.how_you_reach_me(), "You're asking through a Siri Shortcut.")
        self.assertIn("can't tell where you are", sit.lacks(("home",)))
        self.assertNotIn("network", sit.connection())

    def test_a_cohere_worker_on_the_processor_or_down_is_not_said_to_be_on_the_npu(self):
        CohereSTT = type("CohereSTT", (), {})
        down = CohereSTT()
        down.worker, down.command = None, ["python", "cohere_box_worker.py"]
        cpu = CohereSTT()
        cpu.worker, cpu.command = object(), ["python", "cohere_worker.py"]
        for stt in (down, cpu):
            with mock.patch.object(situation.homenet, "on_the_box", return_value=True):
                sit = situation.of(self.session(self.ctx(stt=stt)))
            self.assertNotIn("my ear's encoder", sit.npu)

    def test_lookups_off_and_a_brain_in_trouble(self):
        ctx = self.ctx(settings={"lookups": False})
        ctx.brain.brain_fault = "the Tiiny box is locked"
        sit = situation.of(self.session(ctx))
        self.assertFalse(sit.web)
        self.assertEqual(sit.brain_trouble, "the Tiiny box is locked")

    def test_another_model_server(self):
        ctx = self.ctx(settings={"on_tiiny": False})
        with mock.patch.object(situation.homenet, "on_the_box", return_value=False):
            sit = situation.of(self.session(ctx, kind="puck"))
        self.assertEqual(sit.model_where, "on your own computer")
        self.assertEqual(sit.npu, ())

    def test_nothing_readable_says_less_never_more(self):
        sit = situation.of(types.SimpleNamespace())
        self.assertEqual(sit.npu, ())
        self.assertFalse(sit.paired)
        self.assertEqual(sit.body, "puck")
        self.assertFalse(sit.web)


if __name__ == "__main__":
    unittest.main()
