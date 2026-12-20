"""What Puck says about its Wi-Fi and about what is working: from facts, never from the model.

Both answers used to come from the model, which had not looked: it said "I don't have a Wi-Fi
signal meter" (it does) and "everything's running fine on my end" (it had not checked).
"""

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
