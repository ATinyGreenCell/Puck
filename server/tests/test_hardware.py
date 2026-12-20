"""Can this machine run Puck (hardware.py): what it says yes and no to."""

import unittest

from puck_server.hardware import Machine, judge


def machine(memory, gpus=(), unified=False, system="Linux"):
    return Machine(system, "cpu", 8, memory, memory * 0.7, list(gpus), unified, 200.0)


class Verdicts(unittest.TestCase):
    def test_several_graphics_cards_add_up_and_it_says_so(self):
        v = judge(machine(16, [("RTX 3060", 12.0), ("RTX 3060", 12.0)]))
        self.assertTrue(v.ok, "24 GB over two cards holds the model: Ollama and llama.cpp split it across them")
        self.assertIn("2 of them, 24 GB together", v.how)

    def test_one_card(self):
        self.assertEqual(judge(machine(64, [("RTX 4090", 23.99)])).how,
                         "the model on the graphics card (24 GB), hearing and speaking on the processor")

    def test_what_is_too_small(self):
        self.assertFalse(judge(machine(16, [("RTX 3060", 8.0)])).ok)
        self.assertFalse(judge(machine(24, unified=True, system="Darwin")).ok)
        self.assertTrue(judge(machine(32, unified=True, system="Darwin")).ok)


if __name__ == "__main__":
    unittest.main()
