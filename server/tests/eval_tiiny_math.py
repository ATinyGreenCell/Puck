"""Live check against the Tiiny box: do lab-math questions go through the calculators?

    uv run python tests/eval_tiiny_math.py
"""
import asyncio
import logging
import re

from puck_server.brain import Conversation
from puck_server.config import Settings
from puck_server.tiiny_brain import TiinyBrain

CASES = [
    ("How many microliters of a 10-micromolar primer stock do I need for 50 microliters at 200 nanomolar?", ["1 microliter", "49"]),
    ("How many microliters of a 10-micromolar primer stock do I need for 50 microliters at 200 nanomolar?", ["1 microliter", "49"]),
    ("How many microliters of a 10-micromolar primer stock do I need for 50 microliters at 200 nanomolar?", ["1 microliter", "49"]),
    ("How much NaCl do I weigh for 500 milliliters of 1 molar? The molecular weight is 58.44.", ["29.2"]),
    ("I have 50 nanograms of a 3000 base pair vector and a 1000 base pair insert. How much insert for a 3 to 1 ligation?", ["50 nanogram"]),
    ("How do I make 2 liters of 1X TAE from 10X?", ["0.2", "1.8"]),
    ("How should I store competent cells?", []),
]


class ToolSpy(logging.Handler):
    def __init__(self):
        super().__init__()
        self.tools = []

    def emit(self, record):
        msg = record.getMessage()
        if msg.startswith(("tool ", "calc ")):
            self.tools.append(msg.split("(")[0][5:])


async def main():
    brain = TiinyBrain(Settings.load())
    spy = ToolSpy()
    logging.getLogger("puck_server.tiiny_brain").addHandler(spy)
    logging.getLogger("puck_server.tiiny_brain").setLevel(logging.INFO)
    passed = 0
    for question, expected in CASES:
        spy.tools.clear()
        answer = " ".join([s async for s in brain.reply(Conversation(), question)])
        ok = all(e.lower() in answer.lower() for e in expected)
        passed += ok
        print(f"{'PASS' if ok else 'FAIL'} tools={spy.tools or '-'} :: {question[:60]}\n     -> {answer}")
    print(f"\n{passed}/{len(CASES)} passed")
    await brain._session().close()

asyncio.run(main())
