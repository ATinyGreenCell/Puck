"""What Puck says about its Wi-Fi and about what is working: from facts, never from the model.

Both answers used to come from the model, which had not looked: it said "I don't have a Wi-Fi
signal meter" (it does) and "everything's running fine on my end" (it had not checked).
"""

import time
import types
import unittest

from puck_server import commands, health


def device(**over):
    """A health reading from the puck, with nothing wrong unless a test says so."""
    reading = {
        "uptime_s": 7200,
        "firmware": "2.6.0",
        "reset_reason": "software restart",
        "firmware_unconfirmed": False,
        "network": {"connected": True, "ssid": "Home Net", "ip": "192.168.1.20", "rssi": -55},
        "microphone": {"ok": True, "address": 0x40, "expected_address": 0x40, "gain_db": 36},
        "wake_word": {"running": True, "gated": True, "threshold_pct": 15, "check_running": False},
        "screen": {"state": "dim", "brightness": 75},
        "power": {"battery_present": True, "usb_power": False, "level": 72, "charging": False},
        "timers": 0,
        "memory": {"sram_free_kb": 128, "sram_low_kb": 40, "psram_free_kb": 4000},
    }
    for key, value in over.items():
        if isinstance(value, dict) and isinstance(reading.get(key), dict):
            reading[key] = {**reading[key], **value}
        else:
            reading[key] = value
    return reading


ALL_WELL = {"brain": True, "stt": True, "tts": True}


class WiFi(unittest.TestCase):
    def test_says_the_number_and_what_it_means(self):
        said = health.say_wifi(device())
        self.assertIn("minus 55 dBm", said)
        self.assertIn("excellent", said)
        self.assertIn("Home Net", said)

    def test_a_weak_signal_says_so_and_why_it_matters(self):
        said = health.say_wifi(device(network={"rssi": -82}))
        self.assertIn("very weak", said)
        self.assertIn("drop out", said)

    def test_not_connected(self):
        self.assertIn("not on Wi-Fi", health.say_wifi(device(network={"connected": False})))

    def test_no_reading_is_not_a_made_up_one(self):
        said = health.say_wifi(device(network={"rssi": None}))
        self.assertIn("can't read the signal strength", said)
        self.assertNotIn("dBm", said)

    def test_away_is_mentioned(self):
        self.assertIn("away from home", health.say_wifi(device(), away=True))

    def test_the_words_match_the_numbers(self):
        for rssi, word in ((-30, "excellent"), (-55, "excellent"), (-60, "good"), (-67, "good"),
                           (-70, "weak"), (-75, "weak"), (-80, "very weak")):
            self.assertEqual(health.signal_word(rssi), word, rssi)


class WhatIsBroken(unittest.TestCase):
    def test_nothing_wrong_says_what_it_checked(self):
        said = health.say_health(device(), ALL_WELL)
        self.assertIn("Everything I can check is working", said)
        self.assertIn("microphone", said)
        self.assertIn("2 hours", said)

    def test_a_dead_microphone_is_the_headline(self):
        said = health.say_health(device(microphone={"ok": False}), ALL_WELL)
        self.assertIn("microphone chip isn't answering", said)

    def test_the_moved_microphone_chip_is_reported(self):
        # The real fault on this puck: a resistor came off, so it answers at 0x42, not 0x40.
        said = health.say_health(device(microphone={"address": 0x42}), ALL_WELL)
        self.assertIn("0x42", said)
        self.assertIn("0x40", said)

    def test_the_wake_word_not_running(self):
        said = health.say_health(device(wake_word={"running": False}), ALL_WELL)
        self.assertIn("wake word isn't running", said)

    def test_a_hearing_check_is_not_a_fault(self):
        # While a check runs the recognizer is deliberately not waking: that isn't broken.
        reading = device(wake_word={"running": False, "check_running": True})
        self.assertEqual(health.faults(reading, ALL_WELL), [])

    def test_the_server_side_counts_too(self):
        said = health.say_health(device(), {"brain": False, "stt": True, "tts": True})
        self.assertIn("brain on the Tiiny box isn't working", said)

    def test_a_crash_is_reported(self):
        self.assertIn("crashing 3 times", health.say_health(device(crashes_at_boot=3), ALL_WELL))
        said = health.say_health(device(reset_reason="panic or exception"), ALL_WELL)
        self.assertIn("last restart was a crash", said)

    def test_a_flat_battery_is_a_fault_but_a_full_one_is_not(self):
        self.assertIn("down to 9 percent", health.say_health(device(power={"level": 9}), ALL_WELL))
        self.assertNotIn("battery", health.say_health(device(power={"level": 72}), ALL_WELL))
        # On USB a low reading means it is charging, not that anything is wrong.
        reading = device(power={"level": 9, "usb_power": True, "charging": True})
        self.assertNotIn("battery", health.say_health(reading, ALL_WELL))

    def test_what_it_could_not_read_is_not_called_fine(self):
        reading = device()
        del reading["microphone"]
        said = health.say_health(reading, ALL_WELL)
        self.assertIn("couldn't check", said)
        self.assertNotIn("Everything I can check is working", said)

    def test_no_reading_at_all_is_admitted(self):
        for value in (None, {}, "nope"):
            self.assertIn("couldn't read my own status", health.say_health(value, ALL_WELL))

    def test_several_faults_are_listed_and_counted(self):
        reading = device(microphone={"ok": False}, wake_word={"running": False},
                         network={"rssi": -88}, power={"level": 5}, crashes_at_boot=3)
        said = health.say_health(reading, ALL_WELL)
        self.assertTrue(said.startswith("5 things."), said)
        self.assertIn("And 2 more", said)


    def test_what_it_could_not_read_is_said_beside_what_is_wrong(self):
        """With one thing wrong, what couldn't be checked passed for fine."""
        reading = device(network={"rssi": -88})
        del reading["microphone"]
        said = health.say_health(reading, {**ALL_WELL, "tts": None})
        self.assertIn("Wi-Fi is weak", said)
        self.assertIn("I couldn't check my microphone, my voice", said)
        self.assertIn("isn't working; I couldn't check my voice.",
                      health.say_server_health({**ALL_WELL, "stt": False, "tts": None}))

    def test_only_what_the_puck_told_of_is_called_working(self):
        reading = device()
        for part in ("power", "memory"):
            del reading[part]
        self.assertIn("working: microphone, wake word and Wi-Fi.", health.say_health(reading, ALL_WELL))
        self.assertIn("working: microphone, wake word, Wi-Fi, power and memory.", health.say_health(device(), ALL_WELL))


class WhatTheBrainLastDid(unittest.TestCase):
    """"Is anything not working?" is asked when something seems wrong: often the brain."""

    def said(self, worked: float | None, failed: float | None, waiting: float | None = None, why="") -> str:
        """...with its brain having answered, failed, and waited for an answer, this many seconds ago."""
        now = time.monotonic()
        brain = types.SimpleNamespace(where="the Tiiny box", brain_fault=why, **{
            name: None if ago is None else now - ago for name, ago in
            (("last_worked_at", worked), ("last_failure_at", failed), ("waiting_since", waiting))})
        ctx = types.SimpleNamespace(brain=brain, voice_ready=True, stt=None)
        return health.say_server_health(health.server_checks(ctx))

    def test_a_voice_that_is_still_being_loaded_is_not_broken(self):
        """(Puck can be asked things from its first second on now: its voice comes a quarter of a minute later.)"""
        ctx = types.SimpleNamespace(brain=None, voice_ready=False, voice_error=None, stt=None)
        self.assertIsNone(health.server_checks(ctx)["tts"])
        ctx.voice_error = "RuntimeError: no speech model"
        self.assertIs(health.server_checks(ctx)["tts"], False)

    def test_good_answers_since_a_failure_mean_that_it_works(self):
        """One failure as the watch connected, and it "wasn't working" for two minutes, whatever it answered since."""
        self.assertIn("all working", self.said(worked=5, failed=20))
        self.assertIn("my brain on the Tiiny box isn't working: I can't reach the Tiiny box",
                      self.said(worked=20, failed=5, why="I can't reach the Tiiny box"))
        self.assertIn("isn't working", self.said(worked=None, failed=5))

    def test_one_that_has_said_nothing_isn_t_called_working(self):
        """A model server that takes the call and never answers: "My brain, my hearing and my voice are all working"."""
        for worked, failed, waiting in ((None, None, None), (None, None, 1), (60, None, 8), (60, 300, 8),
                                        (None, 300, None), (400, 300, None)):
            with self.subTest(worked=worked, failed=failed, waiting=waiting):
                self.assertEqual(self.said(worked, failed, waiting),
                                 "One thing: I couldn't check my brain on the Tiiny box.")

    def test_one_that_is_only_reading_ahead_works(self):
        self.assertIn("all working", self.said(worked=60, failed=None, waiting=1.5))


class Asking(unittest.TestCase):
    def test_the_wifi_question(self):
        for text in ("what's the wifi signal right now", "how is the wifi", "what is your wifi strength",
                     "how strong is the signal", "whats the wifi signal", "how's your connection",
                     "what's the wifi signal like"):
            self.assertEqual((commands.parse(text) or commands.Command("none")).kind, "wifi", text)

    def test_the_what_is_broken_question(self):
        for text in ("is anything not working", "are there any subsystems that are not working",
                     "is everything ok", "run a self check", "what's wrong with you",
                     "how are your systems", "status report", "diagnostics",
                     "give me a status report", "are all systems working"):
            self.assertEqual((commands.parse(text) or commands.Command("none")).kind, "health", text)

    def test_the_bench_is_not_puck(self):
        for text in ("is the gel running ok", "what's wrong with this gel", "how is the centrifuge doing",
                     "the wifi password is secret", "what's the signal peptide sequence",
                     "is anything in the freezer", "how much agarose do I need"):
            kind = (commands.parse(text) or commands.Command("none")).kind
            self.assertNotIn(kind, ("wifi", "health"), text)


if __name__ == "__main__":
    unittest.main()
