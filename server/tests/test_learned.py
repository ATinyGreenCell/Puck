"""What Puck's own fixes taught it to understand (fixes/_night.py writes each line; you approve each on the watch).

Each line is a sentence that once went unrecognized, and the command the nightly review guessed it meant: the fix that
added it was checked against this whole suite before it shipped, and the line keeps it so.
"""

import unittest

from puck_server import commands

LEARNED = [
    # (said, kind) -- one line a fix: written by Puck, approved by you
    ('Set the speed to normal', 'voice_speed', 'normal speed'),   # fix 20270101-0940-1
    ('how noisy is it in this room', 'noise', 'how loud is it in here'),   # fix 20261231-1929-1
    ('what voices are installed', 'voice_list', 'what voices do you have'),   # fix 20261231-1925-1
    ("what's my wish list again", 'wish_list', "what's on my wish list"),   # fix 20261229-1921-1
    ('what do I have waiting for me', 'fix_list', "what's waiting for me"),   # fix 20261229-1917-1
    ('set blackout mode', 'screen_mode', 'blackout mode'),   # fix 20261228-2046-1
    ('any news', 'whats_new', "what's new"),   # fix 20261228-2041-1
    ('current time', 'time', 'what time is it'),   # fix 20261227-0459-1
    ('how fast is my heart beating', 'body', "what's my heart rate"),   # fix 20261226-0830-1
    ('light up the flashlight', 'flashlight', 'flashlight on'),   # fix 20261226-0443-1
    ('faster please', 'voice_speed', 'talk faster'),   # fix 20261225-0446-1
    ('what can you help me with', 'abilities', 'what can you do'),   # fix 20261225-0443-1
    ('So he did. Um, white flashlight.', 'flashlight'),   # fix 20261222-0442-1
    ('Which language model powers you?', 'about'),   # fix 20261221-0401-1
]


class Learned(unittest.TestCase):
    def test_each_sentence_a_fix_taught_is_understood(self):
        for said, kind, *like in LEARNED:
            with self.subTest(said=said):
                if like and kind.startswith("machine_") and commands.parse(like[0]) is None:
                    self.assertEqual(commands.same_as(said), like[0])   # (understood only where that machine is)
                    continue
                self.assertEqual(getattr(commands.parse(said), "kind", None), kind)
                if like:   # (a sentence it means the same as: that very command, the light off, not on)
                    self.assertEqual(commands.parse(said), commands.parse(like[0]))


if __name__ == "__main__":
    unittest.main()
