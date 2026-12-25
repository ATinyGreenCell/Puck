"""Adding to a note that is already saved: what counts as the request, and what it must never take instead."""

import unittest

from puck_server import commands


def parse(text):
    return commands.parse(text)


class Asking(unittest.TestCase):

    def test_adding_to_the_note_in_one_breath(self):
        for said, want in (
            ("Add to the note the one by the window as well.", "The one by the window as well"),
            ("Add to my last note that the pH came out at 5.9.", "The pH came out at 5.9"),
            ("Puck, append to that note: the second flask was cloudy.", "The second flask was cloudy"),
            ("Add to the lab entry that I used the wide-bore tips.", "I used the wide-bore tips"),
            ("Add that the pH came out at 5.9 to my last note.", "The pH came out at 5.9"),
        ):
            cmd = parse(said)
            self.assertIsNotNone(cmd, said)
            self.assertEqual((cmd.kind, cmd.text), ("note_add_to", want), said)

    def test_nothing_to_add_reopens_the_entry_instead(self):
        """Bare, it is a request to go on with it, and Puck reads back where they were."""
        for said in ("Add to the note.", "Add more to my note.", "Add some more to the last entry.",
                     "Add to that note please."):
            self.assertEqual(parse(said).kind, "note_go_on", said)

    def test_it_never_takes_a_list(self):
        self.assertEqual(parse("Add order more tips to my to-do list.").kind, "todo_add")
        self.assertEqual(parse("Add a timer that counts up to the wish list.").kind, "wish_add")

    def test_a_plain_note_is_still_a_plain_note(self):
        cmd = parse("Note that the gel ran at 120 volts.")
        self.assertEqual((cmd.kind, cmd.text), ("note", "The gel ran at 120 volts"))

    def test_it_is_not_a_question_about_notes(self):
        for said in ("Can you edit notes?", "How do I add to a note?", "Do you add to the note or make a new one?"):
            cmd = parse(said)
            self.assertNotEqual(getattr(cmd, "kind", None), "note_add_to", said)

    def test_the_politeness_at_the_end_is_not_part_of_it(self):
        cmd = parse("Add to the note that the pH came out at 5.9, please.")
        self.assertEqual((cmd.kind, cmd.text), ("note_add_to", "The pH came out at 5.9"))


if __name__ == "__main__":
    unittest.main()
