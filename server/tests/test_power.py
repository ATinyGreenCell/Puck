"""The battery's drain rate from the puck's per-minute battery lines, and how Puck says it."""

import unittest

from puck_server import commands, power


def line(level, mv=3760, usb="no", state="discharging", screen="dim", gate="gated", duty=4):
    return (f"I (62133) PuckBoard: Battery: {level}%, {state}, USB power {usb}, {mv} mV; "
            f"screen {screen}; wake word {gate}, recognizer ran {duty}% (2 openings)")


def feed(history, levels, start=1000.0, every=60.0, **kw):
    """One reading a minute (or `every` seconds), as the puck logs them; returns the last time."""
    t = start
    for level in levels:
        history.saw(line(level, **kw), now=t)
        t += every
    return t - every


class Parsing(unittest.TestCase):
    def test_reads_the_new_line_whole(self):
        h = power.BatteryHistory()
        self.assertTrue(h.saw("15:12:26.390 192.168.1.20 " + line(61, mv=3762, screen="on", duty=32), now=5))
        r = h.latest()
        self.assertEqual((r.level, r.on_battery, r.millivolts, r.screen, r.gated, r.duty),
                         (61, True, 3762, "on", True, 32))

    def test_reads_the_old_line_too(self):
        h = power.BatteryHistory()
        self.assertTrue(h.saw("I (182057) PuckBoard: Battery: 74%, discharging, USB power no", now=5))
        r = h.latest()
        self.assertEqual((r.level, r.on_battery, r.millivolts, r.screen, r.gated), (74, True, None, None, None))

    def test_usb_and_charging_are_not_on_battery(self):
        h = power.BatteryHistory()
        h.saw(line(80, usb="yes", state="charging"), now=1)
        self.assertFalse(h.latest().on_battery)
        h.saw(line(80, usb="yes", state="discharging"), now=2)  # a weak supply: still not battery
        self.assertFalse(h.latest().on_battery)

    def test_ignores_other_lines_and_nonsense(self):
        h = power.BatteryHistory()
        for text in ("PuckBoard: CPU last minute: screen 2.1%", "PuckBoard: Battery: 999%, discharging, USB power no",
                     "PuckBoard: Battery: " + "9" * 400 + "%, discharging, USB power no", ""):
            self.assertFalse(h.saw(text, now=1), text[:60])
        self.assertIsNone(h.latest())

    def test_a_misread_voltage_is_none(self):
        h = power.BatteryHistory()
        h.saw(line(50, mv=-1), now=1)
        self.assertIsNone(h.latest().millivolts)


class Rate(unittest.TestCase):
    def test_rate_between_the_steps_down(self):
        # 3.5 min per percent, like the first afternoon: 72 -> 62 % over 35 minutes = 17.1 %/h.
        h = power.BatteryHistory()
        levels = []
        for level in range(73, 61, -1):
            levels += [level] * 3 + ([level] if level % 2 else [])  # 3 or 4 minutes at each level
        end = feed(h, levels)
        d = h.drain(now=end + 5)
        self.assertIsNotNone(d)
        self.assertAlmostEqual(d.percent_per_hour, 60 / 3.5, delta=1.5)
        self.assertEqual(d.level, 62)

    def test_not_enough_yet(self):
        h = power.BatteryHistory()
        end = feed(h, [61, 61, 61, 60, 60, 60, 59])  # 6 minutes, two steps: too short to trust
        self.assertIsNone(h.drain(now=end + 5))
        self.assertIsNone(power.BatteryHistory().drain(now=0))

    def test_plugging_in_starts_a_new_stretch(self):
        h = power.BatteryHistory()
        t = feed(h, [80, 79, 79, 78, 78, 77, 77, 76, 76, 75])
        h.saw(line(75, usb="yes", state="charging"), now=t + 60)
        self.assertIsNone(h.drain(now=t + 65))   # on USB now: nothing to say about a drain
        t2 = feed(h, [75, 75, 74], start=t + 120)
        self.assertIsNone(h.drain(now=t2 + 5))   # only the readings since unplugging count

    def test_a_gap_means_it_was_off(self):
        h = power.BatteryHistory()
        t = feed(h, [70, 69, 69, 68, 68, 67, 67, 66, 66, 65])
        t2 = feed(h, [60, 60, 59], start=t + 3600)   # an hour later: a different stretch
        self.assertIsNone(h.drain(now=t2 + 5))

    def test_old_readings_are_not_now(self):
        h = power.BatteryHistory()
        t = feed(h, [70, 69, 69, 68, 68, 67, 67, 66, 66, 65])
        self.assertIsNotNone(h.drain(now=t + 5))
        self.assertIsNone(h.drain(now=t + 3600))     # nothing heard for an hour

    def test_only_the_last_hour(self):
        # Two hours: fast at first (2 min/%), then slow (6 min/%). The rate is the recent one.
        h = power.BatteryHistory()
        levels = []
        for level in range(90, 60, -1):
            levels += [level] * 2
        for level in range(60, 49, -1):
            levels += [level] * 6
        end = feed(h, levels)
        d = h.drain(now=end + 5)
        self.assertAlmostEqual(d.percent_per_hour, 10, delta=1)


class AfterARestart(unittest.TestCase):
    def test_reads_the_last_hour_back_from_the_log(self):
        import tempfile
        from datetime import datetime, timedelta
        from pathlib import Path
        now = datetime(2026, 12, 14, 15, 30, 0)
        rows = ["14:00:00.000 192.168.1.20 " + line(90)]   # too old: skipped
        t = now - timedelta(minutes=40)
        level = 70
        for i in range(40):
            if i and i % 3 == 0:
                level -= 1
            rows.append(f"{t:%H:%M:%S}.123 192.168.1.20 " + line(level))
            rows.append(f"{t:%H:%M:%S}.124 192.168.1.20 I (1) PuckBoard: CPU last minute: screen 0.0%")
            t += timedelta(minutes=1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "puck.log"
            path.write_text("\n".join(rows) + "\n")
            h = power.BatteryHistory()
            self.assertEqual(h.load_tail(path, now_wall=now, now=10_000.0), 40)
            d = h.drain(now=10_000.0)
            self.assertIsNotNone(d)
            self.assertAlmostEqual(d.percent_per_hour, 20, delta=1)   # a percent every 3 minutes
            self.assertEqual(h.load_tail(Path(tmp) / "missing.log"), 0)

    def test_a_time_after_now_is_yesterday(self):
        import tempfile
        from datetime import datetime
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "puck.log"
            path.write_text("23:59:00.000 192.168.1.20 " + line(50) + "\n")
            h = power.BatteryHistory()
            # Just after midnight: 23:59 was a minute ago, not 23 hours from now.
            self.assertEqual(h.load_tail(path, now_wall=datetime(2026, 12, 15, 0, 0, 30), now=500.0), 1)
            self.assertAlmostEqual(h.latest().at, 500.0 - 90, delta=1)


class Saying(unittest.TestCase):
    def status(self, **kw):
        value = {"battery_present": True, "usb_power": False, "level": 61, "charging": False}
        value.update(kw)
        return value

    def test_with_a_rate(self):
        d = power.Drain(percent_per_hour=14.2, level=61, minutes=40)
        self.assertEqual(commands.say_power(self.status(), drain=d),
                         "Battery at 61 percent, using about 14 percent an hour: about 4 and a half hours left "
                         "at this rate.")

    def test_without_a_rate_it_says_why(self):
        self.assertEqual(commands.say_power(self.status()),
                         "Battery at 61 percent. I need about twenty minutes on battery to say how fast it's going.")

    def test_low(self):
        d = power.Drain(percent_per_hour=20, level=12, minutes=30)
        said = commands.say_power(self.status(level=12), drain=d)
        self.assertIn("about 35 minutes left", said)
        self.assertTrue(said.endswith("Plug me in soon."))

    def test_on_usb_no_rate(self):
        d = power.Drain(percent_per_hour=20, level=61, minutes=30)
        self.assertEqual(commands.say_power(self.status(usb_power=True), drain=d), "Battery at 61 percent, on USB power.")
        self.assertEqual(commands.say_power(self.status(charging=True, usb_power=True), drain=d),
                         "Battery at 61 percent, charging.")

    def test_hours(self):
        for hours, said in ((0.1, "about 5 minutes"), (0.58, "about 35 minutes"), (1.0, "about an hour"),
                            (1.4, "about an hour and a half"), (2.0, "about 2 hours"), (4.3, "about 4 and a half hours"),
                            (4.2, "about 4 hours")):
            self.assertEqual(power.say_hours(hours), said, hours)


class Asking(unittest.TestCase):
    def test_its_own_power(self):
        for text in ("What's your power draw?", "what is your power consumption", "How much power are you using?",
                     "how much power do you draw", "How long will your battery last?", "how long will you last",
                     "how long until you run out", "How long before you need charging?",
                     "how long can you last on battery", "How long will the battery last?",
                     # 2026-12-14, on the puck: "currently" sent it to the model ("I don't have a power meter").
                     "How much power are you currently drawing?", "how much power are you actually using",
                     "how's your battery", "are you charging"):
            c = commands.parse(text)
            self.assertEqual(c.kind if c else None, "battery", text)

    def test_never_a_machine_on_the_bench(self):
        for text in ("what power should I run the gel at", "how much power does the centrifuge draw",
                     "the power supply is at 100 volts", "how long will the gel run",
                     "how long do you think the antibiotic will last", "how much power do you use for a transfer",
                     "how much power do you need for the gel", "I replaced the battery last week",
                     "how long until you need to add the buffer", "set the power to 50 percent",
                     "how long will the pipette battery last"):
            c = commands.parse(text)
            self.assertNotEqual(c.kind if c else None, "battery", text)


if __name__ == "__main__":
    unittest.main()
