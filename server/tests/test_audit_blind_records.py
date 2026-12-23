"""What a full audit found on 2026-12-22, done without a look at any audit before it, in what Puck keeps and what it
deletes. Each fault's test failed on the code of that morning; the ones named "but not..." hold the fixes back.

What a turn leaves in each log is written here as Puck wrote it that day, from real sessions with a stand-in ear."""

import asyncio
import json
import os
import re
import time
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np
from aiohttp.test_utils import TestClient, TestServer

from puck_server import (app, ask, audio_archive, bigread, commands, config, devicelog, dictation, fixes, forget, lab,
                         memory, notebook, papers, privlog, protocols, record, routines, session, tiiny_brain, todo,
                         trace, voiceprint, wishes)
from puck_server.skills import _draft
from puck_server.text import speakable
from test_dash import fake_ctx
from test_forget import DAY, World, log_line
from test_session import FakeCtx, FakeWS

NOT_OVER = "Note that"
WHOLE = "Note that Marguerite Delacroix borrowed our second centrifuge."


class Kept(World):
    """test_forget's world, and whatever a test says to Puck in it."""

    def setUp(self):
        super().setUp()
        self.tone = 100
        self.today = datetime(2026, 12, 20, 14, 0, 0)

    def after(self, seconds: float) -> datetime:
        return self.today + timedelta(seconds=seconds)

    def wav(self, path: Path) -> None:
        self.tone += 7   # (no two recordings are ever the same)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "wb") as f:
            audio_archive.write_wav(f, (0.1 * np.sin(np.arange(1600) * self.tone / 16000 * 6.28)).astype(np.float32))

    def recording(self, at: datetime, heard: str) -> str:
        folder = self.data / "audio" / f"{at:%Y-%m-%d}"
        name = f"{at:%H%M%S}-001.5s.wav"
        self.wav(folder / name)
        if not (folder / "index.tsv").exists():
            (folder / "index.tsv").write_text("time\tfile\tseconds\tlevel_dbfs\tpeak\theard\tdevice\n")
        with open(folder / "index.tsv", "a") as f:
            f.write(f"{at:%H:%M:%S}\t{name}\t1.50\t-15.8\t0.307\t{heard}\twatch\n")
        return name

    def say(self, at: datetime, *heard: str, said: str = "All right.", device: str = "dev-a", rich: bool = True,
            asked: str | None = None, step: float = 2.0) -> str:
        """One turn: a sentence, or one said with pauses in it (each time it was heard, as far as it had got)."""
        turn = f"{at:%Y%m%d-%H%M%S}-{len(self.rich_ids()):06x}"
        events, lines, t = [], [log_line(at, "listening (mode auto)", turn)], 0.0
        for i, words in enumerate(heard):
            t = 1.0 + step * i
            when = at + timedelta(seconds=t)
            name = self.recording(when, words)
            events += [{"t": t, "kind": "heard", "text": words},
                       {"t": t + 0.1, "kind": "understood", "asked": asked or words},
                       {"t": t + 0.2, "kind": "audio", "file": name}]
            lines.append(log_line(when, f"heard 1.5s of speech at -16 dBFS: {words!r}", turn))
            if i < len(heard) - 1:
                lines.append(log_line(when, "they kept talking after a pause: dropping the half-made reply and "
                                            "listening on", turn))
        events.append({"t": t + 0.6, "kind": "say", "text": said})
        lines += [log_line(at + timedelta(seconds=t + 0.6), f"say: {said}", turn),
                  log_line(at + timedelta(seconds=t + 1.5), "turn (1.5s speech): stt 0.00s | 1 chunks", turn)]
        self.write(at, turn, lines, events if rich else None, device)
        self.remember(at + timedelta(seconds=t + 0.6), asked or heard[-1], said)
        return turn

    def dictate(self, at: datetime, *pieces: str, before: str = "", kept: str | None = None, saved: bool = True) -> str:
        """One listening to a lab entry, piece by piece, the last of them "End entry." (or with it at its end).
        `before`: what the entry had already; `kept`: how the conversation keeps it, when not just what was said."""
        turn = f"{at:%Y%m%d-%H%M%S}-{len(self.rich_ids()):06x}"
        lines = [log_line(at, "listening (mode auto), the lab entry goes on", turn)]
        for i, words in enumerate(pieces):
            when = at + timedelta(seconds=1 + 2 * i)
            self.recording(when, words)
            lines += [log_line(when, f"heard 1.8s of speech at -15 dBFS: {words!r}", turn),
                      log_line(when, f"dictation: {i + 1} part(s) so far", turn)]
        end = at + timedelta(seconds=1 + 2 * len(pieces))
        lines.append(log_line(end, "say: Saved to your notebook.", turn))
        t = 2 * len(pieces)
        self.write(at, turn, lines, [{"t": t - 1, "kind": "dictated", "text": pieces[-1], "command": "note_end"},
                                     {"t": t, "kind": "say", "text": "Saved to your notebook."}], "dev-a")
        if saved:
            said = " ".join((before, *pieces)).strip()
            said = re.sub(r"[ ,]*end entry\.$", "", said, flags=re.I).strip()
            self.remember(end, f"My lab entry: {said if kept is None else kept}", "It's in your notebook.",
                          dictated=True)
        return turn

    def rich_ids(self) -> list[str]:
        return [json.loads(line)["id"] for p in sorted((self.data / "rich").glob("*.jsonl"))
                for line in p.read_text().splitlines()]

    def write(self, at: datetime, turn: str, lines: list[str], events: list | None, device: str) -> None:
        for line in lines:
            d = json.loads(line) | {"device": device}
            self.add_log(json.dumps(d), day=datetime.fromtimestamp(int(d["__REALTIME_TIMESTAMP"]) / 1e6).date())
        self.add_rich({"id": turn, "at": at.isoformat(), "device": device, "events": events or []}, day=at.date())

    def remember(self, at: datetime, asked: str, said: str, **more) -> None:
        path = self.data / "conversations.json"
        d = json.loads(path.read_text())
        d["puck"]["messages"] += [{"role": "user", "content": asked, "at": at.timestamp(), **more},
                                  {"role": "assistant", "content": said, "at": at.timestamp()}]
        path.write_text(json.dumps(d))

    def messages(self) -> list[str]:
        return [m["content"] for m in json.loads((self.data / "conversations.json").read_text())["puck"]["messages"]]

    def of(self, turn: str) -> list[str]:
        """Every line and every recording there is of one exchange."""
        out = [line for name in ("log", "rich", "record") for p in sorted((self.data / name).glob("*.jsonl"))
               for line in p.read_text().splitlines() if turn in line]
        names = [json.loads(line) for line in out if '"events"' in line]
        names = [e["file"] for d in names for e in d["events"] if e["kind"] == "audio"]
        rows = [line for p in (self.data / "audio").rglob("index.tsv") for line in p.read_text().splitlines()]
        return [*out, *(n for n in names if any((self.data / "audio").rglob(n))),
                *(r for r in rows if any(n in r for n in names))]

    def exchange(self, turn: str) -> forget.Exchange:
        found = [e for d in forget.days_kept() for e in forget.exchanges(d) if e.turn == turn]
        self.assertEqual(len(found), 1)
        return found[0]

    def deleted(self, *turns: str) -> dict:
        r = forget.forget([self.exchange(t) for t in turns])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        return r

    def recordings(self, day: date = DAY) -> list[str]:
        return sorted(p.name for p in (self.data / "audio" / f"{day:%Y-%m-%d}").glob("*.wav"))


class ASentenceWithAPauseInIt(Kept):
    """It is heard twice, as far as the pause and then whole, under one id. Only the first was taken for the exchange:
    the whole sentence and its recording stayed, and Puck said that nothing of it was left."""

    def test_all_of_it_goes_every_time_it_was_heard(self):
        before = self.recordings()
        turn = self.say(self.after(0), "Note that Marguerite", NOT_OVER + " Marguerite Delacroix", WHOLE, said="Noted.")
        self.assertEqual(self.exchange(turn).heard, WHOLE)
        self.assertEqual(len(self.recordings()), len(before) + 3)
        self.deleted(turn)
        self.assertNotIn(b"Marguerite", self.everything())
        self.assertEqual(self.recordings(), before)

    def test_and_with_only_pucks_own_log_to_go_by(self):
        before = self.recordings()
        turn = self.say(self.after(0), NOT_OVER, WHOLE, said="Noted.", rich=False)
        self.deleted(turn)
        self.assertNotIn(b"Marguerite", self.everything())
        self.assertEqual(self.recordings(), before)

    def test_and_on_a_day_only_the_record_is_left_of(self):
        # (its logs pruned: nothing says that the first half was heard, but its recording's line)
        before = self.recordings()
        turn = self.say(self.after(0), "So I was wondering whether",
                        "So I was wondering whether Marguerite Delacroix has left.")
        name = [n for n in self.recordings() if n not in before][-1]
        with open(record.path(DAY), "a") as f:
            f.write(json.dumps({"at": self.after(3).isoformat(), "turn": turn, "audio": name, "said": ["All right."],
                                "heard": "So I was wondering whether Marguerite Delacroix has left."}) + "\n")
        for name in ("log", "rich"):
            (self.data / name / "2026-12-20.jsonl").unlink()
        self.deleted(turn)
        self.assertNotIn(b"Marguerite", self.everything())
        self.assertNotIn(b"So I was wondering", self.everything())
        self.assertEqual(self.recordings(), before)

    def test_and_when_it_was_the_same_word_again(self):
        # ("Yes.", and after the pause only a noise: heard twice alike)
        for rich in (True, False):
            before = self.recordings(), self.messages()
            turn = self.say(self.after(0 if rich else 60), "Yes.", "Yes.", said="Yes to what?", rich=rich)
            self.deleted(turn)
            self.assertEqual((self.recordings(), self.messages()), before)

    def test_it_is_found_by_the_words_after_the_pause(self):
        turn = self.say(self.after(0), NOT_OVER, WHOLE)
        self.assertEqual([e.turn for e in forget.with_words("Marguerite Delacroix borrowed", [DAY])], [turn])

    def test_one_that_went_on_past_midnight(self):
        turn = self.say(datetime(2026, 12, 20, 23, 59, 57), NOT_OVER, WHOLE)
        tomorrow = DAY + timedelta(days=1)
        self.assertEqual((len(self.recordings()), len(self.recordings(tomorrow))), (3, 1))
        self.deleted(turn)
        self.assertNotIn(b"Marguerite", self.everything())
        self.assertEqual((len(self.recordings()), len(self.recordings(tomorrow))), (2, 0))

    def test_but_not_the_same_first_words_said_by_themselves(self):
        alone = self.say(self.after(0), NOT_OVER, said="What should I note?")
        kept = self.of(alone)
        turn = self.say(self.after(20), NOT_OVER, WHOLE)
        self.deleted(turn)
        self.assertEqual(self.of(alone), kept)
        self.assertEqual(self.messages()[-2:], [NOT_OVER, "What should I note?"])
        self.assertFalse(forget.forgotten(DAY, NOT_OVER, self.after(1), alone))

    def test_but_not_a_sentence_that_begins_as_it_does(self):
        other = self.say(self.after(0), "So I was wondering", "So I was wondering how the autoclave is doing.")
        kept = self.of(other)
        turn = self.say(self.after(30), "So I was wondering",
                        "So I was wondering whether Marguerite Delacroix has left.")
        self.deleted(turn)
        self.assertEqual(self.of(other), kept)


class ADictatedEntry(Kept):
    """Its pieces are heard in one turn, which the day's exchanges knew only by its last words, "End entry.": "nothing
    of it is left", with every recording and all its words kept; and by its words nothing was found to delete."""
    PIECES = ("Marguerite Delacroix borrowed our second centrifuge.", "The gel ran at 120 volts for forty minutes.",
              "End entry.")

    def setUp(self):
        super().setUp()
        self.begun = self.say(self.after(0), "Start a lab entry.", said="Go ahead, I'm writing.")
        self.untouched = (self.recordings(), self.messages(), self.of(self.begun))

    def test_every_piece_of_it_goes(self):
        turn = self.dictate(self.after(5), *self.PIECES)
        self.assertEqual(forget.last(1, "dev-a", DAY)[0].turn, turn)
        self.deleted(turn)
        for words in (b"Marguerite", b"120 volts", b"End entry"):
            self.assertNotIn(words, self.everything())
        self.assertEqual((self.recordings(), self.messages(), self.of(self.begun)), self.untouched)

    def test_it_is_found_by_the_words_of_any_piece(self):
        turn = self.dictate(self.after(5), *self.PIECES)
        for words in ("Marguerite Delacroix", "gel ran at 120 volts", "second centrifuge the gel ran"):
            self.assertEqual([e.turn for e in forget.with_words(words, [DAY])], [turn], words)

    def test_said_and_ended_in_one_breath(self):
        turn = self.dictate(self.after(5), "Marguerite Delacroix borrowed our second centrifuge, end entry.")
        self.deleted(turn)
        self.assertNotIn(b"Marguerite", self.everything())
        self.assertEqual(self.messages(), self.untouched[1])

    def test_with_a_piece_that_could_not_be_written_down_and_cut_for_the_conversation(self):
        pieces = [f"Tube {n} of the Delacroix samples was spun at thirteen thousand for a minute and set on ice."
                  for n in range(9)]
        gap = "[3 s here could not be written down: recording 140009-003.2s.wav]"
        said = " ".join([*pieces[:2], gap, *pieces[2:]])
        turn = self.dictate(self.after(5), *pieces, "End entry.",
                            kept=said[:session.REMEMBERED_ENTRY_CHARS] + "... (the rest is in the notebook)")
        self.deleted(turn)
        self.assertNotIn(b"Delacroix", self.everything())
        self.assertEqual(self.messages(), self.untouched[1])

    def test_begun_in_one_turn_and_gone_on_with_in_the_next_each_goes_by_itself(self):
        def world():
            first = self.say(self.after(60), "Start a lab entry, Marguerite Delacroix came by at noon.", said="Go on.")
            return first, self.dictate(self.after(65), "The gel ran at 120 volts.", "End entry.",
                                       before="Marguerite Delacroix came by at noon.")
        first, second = world()
        self.deleted(first)
        self.assertNotIn(b"Marguerite", self.everything())
        self.assertEqual(self.messages()[-2:], ["My lab entry: [deleted]. The gel ran at 120 volts.",
                                                "It's in your notebook."])
        self.deleted(second)
        self.assertEqual((self.recordings(), self.messages()), self.untouched[:2])
        first, second = world()
        self.deleted(second)
        self.assertNotIn(b"120 volts", self.everything())
        self.assertEqual(self.messages()[-2:], ["My lab entry: Marguerite Delacroix came by at noon. [deleted].",
                                                "It's in your notebook."])

    def test_but_not_the_entry_before_it_nor_the_same_word_said_to_puck(self):
        other = self.dictate(self.after(60), "Yes.", "The begonia plates look fine.", "End entry.")
        yes = self.say(self.after(80), "Yes.", said="Yes to what?")
        kept = self.of(other), self.of(yes), self.messages(), self.recordings()
        turn = self.dictate(self.after(120), "Yes.", "Marguerite Delacroix came by at noon.", "End entry.")
        self.deleted(turn)
        self.assertNotIn(b"Marguerite", self.everything())
        self.assertEqual((self.of(other), self.of(yes), self.messages(), self.recordings()), kept)

    def test_the_conversation_keeps_it_as_the_deletion_looks_for_it(self):
        from puck_server import dictation
        self.assertEqual(forget.ENTRY, session.ENTRY_REMEMBERED)
        entry = dictation.Dictation(mock.Mock())
        entry.gap(3.2, "140009-003.2s.wav")
        self.assertEqual(forget._NOT_SAID.sub("", entry.text).strip(), "")


class TheSameWordsTwice(Kept):
    """What has no id in it -- a recording's line, a message of the conversation, a night's report -- was told by its
    words and a minute or two around them: deleting one "yes" took the one before it and the one after."""

    def beside(self, *sentences: str, apart: float = 9.0) -> None:
        for gone in range(len(sentences)):
            with self.subTest(sentences, gone=gone):
                begin = 600 * (self.tone + gone)
                turns = [self.say(self.after(begin + apart * i), s, said=f"Answer {i} of {begin}.")
                         for i, s in enumerate(sentences)]
                kept = {t: self.of(t) for t in turns}
                messages = self.messages()
                self.deleted(turns[gone])
                self.assertEqual(self.of(turns[gone]), [])
                for i, t in enumerate(turns):
                    if i != gone:
                        self.assertEqual(self.of(t), kept[t], "another exchange lost something")
                        self.assertFalse(forget.forgotten(DAY, sentences[i], self.after(begin + apart * i + 1), t))
                at = len(messages) - 2 * (len(sentences) - gone)
                self.assertEqual(self.messages(), messages[:at] + messages[at + 2:])

    def test_only_the_one_that_was_meant_goes(self):
        self.beside("Yes.", "Yes.")
        self.beside("Next.", "Next.", "Next.", apart=4.0)
        self.beside("What is the pKa of Tris?", "What is the pKa of Tris?")

    def test_one_with_pucks_own_greeting_leaked_in_front_of_it(self):
        # (the session takes that off: the conversation has only what they said)
        self.say(self.after(0), "Hi, how can I help? Yes.", asked="Yes.", said="Yes to what?")
        kept = self.messages()
        turn = self.say(self.after(9), "Hi, how can I help? No.", asked="No.", said="No to what?")
        self.deleted(turn)
        self.assertEqual(self.messages(), kept)

    def test_one_with_the_other_in_it(self):
        self.beside("The gel ran.", "The gel ran at ninety volts for an hour.")

    def test_a_days_report_and_a_record_without_ids(self):
        day = date(2026, 12, 18)
        rows = [(datetime(2026, 12, 18, 9, 0, 0), "Yes."), (datetime(2026, 12, 18, 9, 0, 9), "Yes.")]
        record.path(day).write_text("".join(json.dumps({"at": at.isoformat(), "heard": h, "said": [f"Answer {i}."]})
                                            + "\n" for i, (at, h) in enumerate(rows)))
        report = self.notes / "puck-review" / "2026-12-18.md"
        report.write_text("# A day\n\n" + "".join(f'- **{at:%H:%M:%S}** "{h}"  \n  slow {i}\n'
                                                  for i, (at, h) in enumerate(rows)))
        found = forget.exchanges(day)
        self.assertEqual([e.at for e in found], [at for at, _ in rows])
        forget.forget([found[1]])
        self.assertEqual([e.said for e in forget.exchanges(day)], [["Answer 0."]])
        self.assertEqual(report.read_text(), '# A day\n\n- **09:00:00** "Yes."  \n  slow 0\n')


class SaidWhileTraining(Kept):
    """What is said while Puck records lab words, and the call that woke it, are kept with the training recordings too:
    their words and the sound of them stayed there, whatever was deleted."""

    def sample(self, at: datetime, category: str, label: str, heard: str) -> str:
        folder = self.data / "training"
        file = f"{category}/{at:%Y%m%d-%H%M%S}.wav"
        self.wav(folder / file)
        new = not (folder / "manifest.tsv").exists()
        with open(folder / "manifest.tsv", "a") as f:
            f.write(("time\tcategory\tfile\tseconds\tlevel_dbfs\tlabel\theard\tdevice\n" if new else "")
                    + f"{at:%Y-%m-%d %H:%M:%S}\t{category}\t{file}\t1.50\t-20.0\t{label}\t{heard}\twatch\n")
        return file

    def kept(self) -> tuple:
        folder = self.data / "training"
        return (folder / "manifest.tsv").read_bytes(), sorted(str(p.relative_to(folder)) for p in folder.rglob("*.wav"))

    def test_what_was_said_goes_and_the_call_before_it(self):
        self.sample(self.after(-40), "wake_word", "said to wake Puck", "Hey Puck")
        with open(self.data / "training" / "manifest.tsv", "ab") as f:
            f.write(b"2026-12-20 13:5\xc2\n")   # (a line cut short in the middle of a letter stays as it is)
        self.say(self.after(-42), "What is the pKa of Tris?")
        before = self.kept()
        turn = self.say(self.after(0), "Marguerite Delacroix borrowed our second centrifuge.", said="Say: Arabidopsis.")
        self.sample(self.after(1), "speech", "BamHI", "Marguerite Delacroix borrowed our second centrifuge.")
        self.sample(self.after(1), "wake_word", "said to wake Puck", "Hey Puck")
        self.assertEqual(self.deleted(turn)["removed"]["recordings kept for training"], 2)
        self.assertNotIn(b"Marguerite", self.everything())
        self.assertEqual(self.kept(), before)

    def test_but_not_the_same_word_read_out_again(self):
        first = self.say(self.after(0), "BamHI.", said="Say: Arabidopsis.")
        self.sample(self.after(1), "speech", "BamHI", "BamHI.")
        before = self.kept()
        second = self.say(self.after(6), "BamHI.", said="Say: Agrobacterium.")
        self.sample(self.after(7), "speech", "BamHI", "BamHI.")
        self.deleted(second)
        self.assertEqual(self.kept(), before)
        self.deleted(first)
        self.assertEqual(self.kept()[1], [])


class OnlyTheRecordingIsLeft(Kept):
    """A recording with its words in the day's index, and no log that knows of it (heard before Puck kept a log of its
    own, or its log pruned since): nothing found it by its words, and nothing but a reset could delete it."""

    def test_it_is_found_by_its_words_and_goes_and_the_one_beside_it_stays(self):
        kept = self.recording(self.after(0), "The begonia plates look fine today.")
        name = self.recording(self.after(9), "Marguerite Delacroix borrowed our second centrifuge.")
        index = (self.data / "audio" / "2026-12-20" / "index.tsv").read_text().splitlines()
        found = forget.with_words("Marguerite Delacroix", [DAY])
        self.assertEqual([(e.at, e.recordings) for e in found], [(self.after(9), [name])])
        self.assertIn("only the recording and its words are left", found[0].label())
        r = forget.forget(found)
        self.assertEqual((r["verdict"], r["removed"]), ("gone", {"recordings": 1, "the recordings' index (lines)": 1}))
        self.assertNotIn(b"Marguerite", self.everything())
        self.assertNotIn(name, self.recordings())
        self.assertIn(kept, self.recordings())
        self.assertEqual((self.data / "audio" / "2026-12-20" / "index.tsv").read_text().splitlines(), index[:-1])

    def test_and_by_the_running_server_which_is_told_which_one(self):
        name = self.recording(self.after(9), "Marguerite Delacroix borrowed our second centrifuge.")
        found = forget.with_words("Marguerite Delacroix", [DAY])
        body = {"turns": [{"day": "2026-12-20", "at": e.at.isoformat(), "heard": e.heard, "turn": e.turn}
                          for e in found], "journal": False}
        request = mock.Mock(app={"ctx": mock.Mock(_conversations={}, settings=mock.Mock(token="tok"))},
                            headers={"Authorization": "Bearer its own"})
        with mock.patch.object(app, "_require_local_debug"), mock.patch.object(app, "own_token", lambda: "its own"), \
                mock.patch.object(app, "_body", mock.AsyncMock(return_value=body)):
            r = json.loads(asyncio.run(app.forget_local(request)).body)
        self.assertEqual((r["verdict"], r["deleted"]["count"], r.get("not_found")), ("gone", 1, None))
        self.assertNotIn(name, self.recordings())

    def test_a_sentence_with_a_pause_in_it_is_one_here_too(self):
        folder = self.data / "audio" / "2026-12-20"
        before = self.recordings()
        for at, seconds, words in ((0, 1.5, "So I was"), (3, 4.2, "So I was wondering whether"),
                                   (6, 7.4, "So I was wondering whether Marguerite has left."),
                                   (30, 2.0, "So I was"), (58, 2.5, "So I was thinking.")):
            name = self.recording(self.after(at), words)
            text = (folder / "index.tsv").read_text()
            (folder / "index.tsv").write_text(text.replace(f"{name}\t1.50", f"{name}\t{seconds}"))
        found = forget.with_words("wondering", [DAY])
        self.assertEqual([len(e.recordings) for e in found], [3])
        forget.forget(found)
        self.assertEqual(len(self.recordings()), len(before) + 2, "said by itself, half a minute before: another one")

    def test_but_what_a_log_has_is_not_offered_twice(self):
        turns = [self.say(self.after(0), NOT_OVER, WHOLE),
                 self.dictate(self.after(20), "Yes.", "The gel ran.", "End entry."),
                 self.say(self.after(40), "Yes."), self.say(datetime(2026, 12, 20, 23, 59, 57), NOT_OVER, WHOLE)]
        self.assertEqual([e.turn for e in forget.exchanges(DAY)][2:], turns)
        self.assertEqual(forget.exchanges(DAY + timedelta(days=1)), [])

    def test_but_never_the_simulators_nor_one_with_no_words(self):
        known = len(forget.exchanges(DAY))
        for heard, device in (("Marguerite Delacroix borrowed our second centrifuge.", "sim"), ("", "watch")):
            name = self.recording(self.after(known), heard)
            index = self.data / "audio" / "2026-12-20" / "index.tsv"
            index.write_text(index.read_text().replace(f"{heard}\twatch\n", f"{heard}\t{device}\n"))
            self.assertIn(name, index.read_text())
        self.assertEqual(len(forget.exchanges(DAY)), known)

    def test_forget_what_i_just_said_means_what_the_logs_have(self):
        turn = self.say(self.after(0), "The gel ran at ninety volts.")
        self.recording(self.after(60), "Marguerite Delacroix borrowed our second centrifuge.")
        self.assertEqual([e.turn for e in forget.last(1, "dev-a", DAY)], [turn])
        self.assertEqual([e.heard for e in forget.last(2, today=DAY)],   # (from a computer, where it is shown first)
                         ["Marguerite Delacroix borrowed our second centrifuge.", "The gel ran at ninety volts."])

    def test_one_a_log_has_without_saying_on_which_device(self):
        # (Puck's log before 1.15: perhaps the simulator's -- and here the recording says whose it was)
        turn = "20261220-140000-abcdef"
        self.add_log(log_line(self.after(1), "heard 1.5s of speech at -16 dBFS: 'Hi, how can I help?'", turn),
                     log_line(self.after(1), "that was our own greeting leaking into the mic; ignoring it", turn))
        self.assertEqual(len(forget.exchanges(DAY)), 2)
        name = self.recording(self.after(1), "Hi, how can I help?")
        self.assertEqual([(e.turn, e.recordings) for e in forget.exchanges(DAY)][2:], [(turn, [name])])


class Talked(Kept):
    """The same world, and a session in it that a test talks to."""
    ASK = "Forget what I just said."

    def setUp(self):
        super().setUp()
        self.today = (datetime.now() - timedelta(minutes=10)).replace(microsecond=0)
        self.addCleanup(privlog.TURN.set, None)   # (what trace.begin sets, for the tests after this one)
        self.addCleanup(trace.CURRENT.set, None)
        on = mock.patch.dict(os.environ, {"PUCK_RICH_LOG": "on"})   # (into this world's own folder)
        on.start()
        self.addCleanup(on.stop)
        self.session = session.Session(FakeWS(), FakeCtx(), "dev-a")

    def at(self, seconds: float) -> str:
        return f"{self.after(seconds + 1):%I:%M %p}".lstrip("0")

    def asks(self, words: str) -> list[str]:
        """What Puck answers, on the device: a turn of its own, as every one is."""
        async def turn():
            me = trace.begin("dev-a", "s1")
            me.add("heard", text=words)
            self.session._utterance = words   # (as reply_to_audio does)
            cmd = self.session.command_for(words)
            self.assertIsNotNone(cmd, words)
            me.add("understood", asked=words, command=session._fields(cmd), route="command")
            said = [line async for line in self.session.run_command(cmd)]
            me.finish()
            return said
        return asyncio.run(turn())


class WhatIJustSaid(Talked):
    """"Forget what I just said", said twice to take back two things: the second time Puck deleted its own first
    request, and said that nothing of it was left. Which one it was it never said."""

    def test_the_second_time_it_asks_about_the_thing_before(self):
        self.say(self.after(0), "My rack number of the primers is 44W17 this month.")
        self.say(self.after(120), "And the shelf number of the stock is 99K21 these days.")
        said = self.asks(self.ASK)
        self.assertIn(f"Deleting what you said at {self.at(120)} everywhere", said[0].replace("yesterday ", ""))
        self.assertIn("nothing of it is left", said[-1])
        self.assertNotIn(b"99K21", self.everything())
        said = self.asks(self.ASK)
        self.assertEqual([s.replace("yesterday ", "") for s in said],
                         [f"Do you mean what you said at {self.at(0)}? Say yes, and I'll delete that."])
        self.assertIn(b"44W17", self.everything(), "nothing goes before they say yes")
        said = self.asks("Yes.")
        self.assertIn(f"Deleting what you said at {self.at(0)} everywhere", said[0].replace("yesterday ", ""))
        self.assertNotIn(b"44W17", self.everything())
        self.assertIn(self.ASK.encode(), self.everything(), "the requests are not what was asked about")

    def test_after_thanks_too(self):
        for words in ("Thanks.", "Okay, thank you.", "Hey Puck.", "Stop."):
            with self.subTest(words):
                self.say(self.after(0), "The shelf number of the stock is 99K21 these days.")
                self.say(self.after(60), words)
                self.assertTrue(self.asks(self.ASK)[0].startswith("Do you mean what you said "))
                self.assertIn(b"99K21", self.everything())
                self.today += timedelta(seconds=61)

    def test_but_not_after_something_said_in_few_words(self):
        self.say(self.after(0), "The shelf number of the stock is 99K21 these days.")
        turn = self.say(self.after(60), "It's 44W17.")
        self.assertIn("Deleted", self.asks(self.ASK)[-1])
        self.assertEqual(self.of(turn), [])
        self.assertIn(b"99K21", self.everything())

    def test_but_not_when_nothing_was_said_before_it_that_day(self):
        self.say(self.after(-90000), "The shelf number of the stock is 99K21 these days.")
        turn = self.say(self.after(0), "Thanks.")
        self.assertIn("Deleted", self.asks(self.ASK)[-1])
        self.assertEqual(self.of(turn), [])
        self.assertIn(b"99K21", self.everything())

    def test_a_greeting_of_pucks_heard_back_is_nothing_they_said(self):
        turn = self.say(self.after(0), "The shelf number of the stock is 99K21 these days.")
        echo = self.say(self.after(60), "Hi, how can I help?")
        self.add_log(json.dumps(json.loads(log_line(self.after(61), "that was our own greeting leaking into the mic; "
                                                    "ignoring it", echo)) | {"device": "dev-a"}), day=self.today.date())
        self.assertEqual([e.turn for e in forget.last(1, "dev-a")], [turn])


class WhatWasTyped(Talked):
    """Typed to Puck through a Shortcut, "Forget what I just said." was answered "Ask me there", at the watch: which
    then deleted the last thing said to the watch, and said that nothing of it was left."""

    def typed(self, words: str, name: str = "phone") -> str:
        got = asyncio.run(ask.answer(self.session.ctx, words, name))
        return got["say"].replace("yesterday ", "")

    def test_the_second_time_it_asks_about_the_thing_before(self):
        self.say(self.after(0), "Our begonia explants went onto TDZ plates this morning.")
        self.typed("The rack number of the primers is 44W17 this month.")
        time.sleep(1.1)   # (a turn's time is kept in whole seconds)
        self.typed("The shelf number of the stock is 99K21 these days.")
        time.sleep(1.1)
        said = self.typed(self.ASK)
        self.assertIn("Deleting what you typed at ", said)
        self.assertIn("nothing of it is left", said)
        self.assertNotIn(b"99K21", self.everything())
        self.assertNotIn(self.ASK, [m["content"] for m in self.session.ctx.convo.messages], "as when it is said")
        time.sleep(1.1)
        said = self.typed(self.ASK)
        self.assertRegex(said, r"^I still have what you typed at [\d:]+ [AP]M, before that\. From a computer, "
                               r"tools/puck-forget deletes it\.$")
        self.assertIn(b"44W17", self.everything())
        self.assertIn(b"begonia explants", self.everything())

    def test_but_never_what_another_shortcut_or_a_watch_heard(self):
        self.say(self.after(0), "Our begonia explants went onto TDZ plates this morning.")
        self.say(self.after(20), "The shelf number of the stock is 99K21 these days.", device="")   # (whose, isn't known)
        self.typed("The rack number of the primers is 44W17 this month.", "tablet")
        time.sleep(1.1)
        kept = self.everything()
        self.assertEqual(self.typed(self.ASK), "There's nothing typed before this for me to delete.")
        for words in (b"begonia explants", b"99K21", b"44W17"):
            self.assertEqual(self.everything().count(words), kept.count(words), words)


    def test_words_that_may_mean_something_else_only_say_how(self):
        self.typed("What do I do after the ethanol step?")
        time.sleep(1.1)   # (a turn's time is kept in whole seconds)
        kept = self.everything()
        self.assertRegex(self.typed("Remove it completely."),
                         r"^To delete what you typed at [\d:]+ [AP]M for good, type: forget what I just said\.$")
        self.assertEqual(self.everything().count(b"ethanol step"), kept.count(b"ethanol step"))


class WhatElseIsKept(Talked):
    """Four places the README never listed, and a deletion didn't know: Puck said that some of it was left, of a note of
    theirs that is only waiting for the notebook; and that nothing was, with a picture of the words still there."""
    ENTRY = "Plated the Rivera isolate on kanamycin and left it overnight at thirty seven."

    def cut_off(self, text: str) -> Path:
        """The entry as it is kept to go on with, and in the notebook."""
        page = self.notes / f"{self.today:%Y}" / f"{self.today:%Y-%m-%d}.md"
        page.parent.mkdir(exist_ok=True)
        page.write_text(f"# A day\n\n## {self.today:%H:%M}\n\n{text}\n")
        left = self.data / "lab-entry.json"
        with mock.patch.object(dictation, "STATE_FILE", left):
            dictation.Left(text, self.after(5).timestamp(), str(page), f"{self.today:%H:%M}").keep()
        return left

    def test_an_entry_kept_to_go_on_with_goes_and_the_notebook_keeps_its_own(self):
        self.dictate(self.after(0), self.ENTRY)
        left = self.cut_off(self.ENTRY)
        said = self.asks(self.ASK)[-1]
        self.assertRegex(said, r"^Deleted from \d places, and I checked every file I keep\. It's still in your "
                               r"notebook, as the lab entry you dictated\.")
        self.assertFalse(left.exists())

    def test_but_not_one_dictated_another_time(self):
        self.dictate(self.after(0), self.ENTRY)
        left = self.cut_off(self.ENTRY)
        self.say(self.after(60), "The shelf number of the stock is 99K21 these days.")
        self.assertIn("nothing of it is left", self.asks(self.ASK)[-1])
        self.assertIn("Rivera", left.read_text())

    def test_a_note_waiting_for_the_notebook_is_theirs_and_the_answer_names_it(self):
        self.say(self.after(0), "Note that the Marguerite sample went into the second freezer on the left.")
        waiting = self.data / "unsaved-notes.md"
        waiting.write_text("\n## 2026-12-22 16:00\n\nThe Marguerite sample went into the second freezer on the left.\n")
        said = self.asks(self.ASK)[-1]
        self.assertRegex(said, r"^Deleted from \d places, and I checked every file I keep\. It's still waiting to go "
                               r"into your notebook, as the note you made\. Once it's there, the dashboard's Notebook")
        self.assertIn("Marguerite", waiting.read_text())

    def test_the_voiceprint_lets_go_of_the_names_of_its_recordings(self):
        gone = self.say(self.after(0), "The shelf number of the stock is 99K21 these days.")
        kept, *named = [f"{self.today:%Y-%m-%d}/{name}" for name in
                        ("090000-004.0s.wav", *self.exchange(gone).recordings)]
        self.assertEqual(len(named), 1)
        mine = self.data / "voiceprint.json"
        saved = {"print": [0.25, -0.125], "clips_kept": [[0.5, 0.5]], "clips": 2, "at": 1.5, "only_them": True,
                 "improved": 3, "bar": 0.31, "from": [kept, *named], "tested": [*named, kept]}
        mine.write_text(json.dumps(saved))
        server = voiceprint.VoicePrint(folder=self.data / "audio", path=mine)   # (as it was read when Puck started)
        others = self.data / "voices" / "others" / voiceprint.NOT_THEM_NAME
        others.parent.mkdir(parents=True)
        others.write_text(f"# by hand\ndata/audio/{named[0]}  # a friend spoke over it\n{kept}\n")
        self.deleted(gone)
        self.assertEqual(json.loads(mine.read_text()), saved | {"from": [kept], "tested": [kept]})
        self.assertEqual(others.read_text(), f"# by hand\n{kept}\n")
        with mock.patch.object(server, "available", return_value=True):
            server.switch(False)   # ("Answer anyone.": the server writes it again, as it has it)
        self.assertNotIn(named[0], mine.read_text())

    def test_a_damaged_voiceprint_stops_no_deletion(self):
        for i, damaged in enumerate(("{", "[1]", "null", '{"from": 3}', '{"from": [["x"]], "tested": null}')):
            (self.data / "voiceprint.json").write_text(damaged)
            self.deleted(self.say(self.after(60 * i), "The shelf number of the stock is 99K21 these days."))
            self.assertEqual((self.data / "voiceprint.json").read_text(), damaged)

    def pictures(self, *seconds: int) -> list[Path]:
        (self.data / "snapshots").mkdir()
        out = [self.data / "snapshots" / f"snap-{self.after(s):%Y%m%d-%H%M%S}.jpg" for s in seconds]
        for p in out:
            p.write_bytes(f"a screen, {p.name}".encode())
        return out

    def test_a_picture_of_the_screen_goes_with_what_was_on_it(self):
        self.say(self.after(0), "Our begonia explants went onto TDZ plates this morning.")
        turn = self.say(self.after(60), "The shelf number of the stock is 99K21 these days.")
        self.say(self.after(120), "What is the melting point of agarose gel?")
        pictures = self.pictures(8, 90, 128)   # (of the one before it, of it, and of the one after)
        self.deleted(turn)
        self.assertEqual([p.exists() for p in pictures], [True, False, True])

    def test_also_when_something_was_said_to_another_device_meanwhile(self):
        self.say(self.after(60), "The shelf number of the stock is 99K21 these days.")
        self.say(self.after(62), "What is the melting point of agarose gel?", device="dev-b")
        picture, = self.pictures(68)
        self.assertIn("nothing of it is left", self.asks(self.ASK)[-1])
        self.assertFalse(picture.exists(), "it may be the one with the code on it")

    def test_the_bench_pucks_own_log_has_no_words(self):
        sent = (b"I (8812) Application: >> The shelf number of the stock is 99K21 these days.\n"
                b"\x1b[0;32mI (9120) Application: << All right, 99K21.\x1b[0m\n"
                b"I (9300) Application: STATE: listening\n"
                b"I (9400) CustomWakeWord: Wake word threshold 0.15, window 3000 ms\n")
        self.assertEqual(devicelog.clean_lines(sent), [
            "I (8812) Application: >> ...", "I (9120) Application: << ...", "I (9300) Application: STATE: listening",
            "I (9400) CustomWakeWord: Wake word threshold 0.15, window 3000 ms"])


class HowTheyAsk(Talked):
    """"Forget what I just said." deleted it; "Okay, forget what I just said." and "Could you forget what I just said?"
    went to the model, which can delete nothing and wasn't told what can. And "Remove it completely.", said of a
    supernatant, deleted the last question and its answer for good."""
    PLAINLY = ("Okay, forget what I just said.", "Actually, forget what I just said.", "Um, delete what I just said.",
               "Could you forget what I just said?", "Can you please delete what I just said?",
               "Hey Puck. Please erase what I just said, thanks.", "Go ahead and delete what I just said.",
               "I'd like you to delete what I just said.", "Forget what I've just said.",
               "Forget what I\u2019ve just said.", "Forget the last thing I said to you.",
               "Forget that last thing I said.", "Delete what we said just now.", "All right, delete what I just said.",
               "Delete what I just said from the logs, please.", "Wait, delete that for good.",
               "Okay, delete that for good, thank you.")
    MAYBE = ("Remove it completely.", "Wipe it completely.", "Delete it completely.", "Wipe that for good.",
             "Remove this permanently.", "Permanently delete that.", "You can forget what I just said.",
             "Never mind, forget what I just said.", "Let's forget what I just said.",
             "Will you forget what I just said?",
             "Yes, delete it for good.", "And then delete it for good.", "Now delete it for good.",
             "Forget about what I just said.",
             "Get rid of what I just said.", "Delete my last question.", "Delete that recording.",
             "Forget everything I just said.", "Forget what you just told me.", "Don't save what I just said.",
             "Do not record that.", "Keep that off the record.", "That's off the record.")
    NOT = ("Remove it completely?", "Do I remove it completely?", "Remove it.", "Remove the supernatant completely.",
           "Dry it completely.", "Wipe it down with ethanol.", "Remove that from the ice.", "Get rid of it.",
           "Don't forget what I just said.", "Did you forget what I just said?", "You forget what I just said.",
           "How do I delete what I just said?", "What did I just say?", "The last thing I said was wrong.",
           "Forget the last thing I said about the gel.", "Forget it.", "Forget about it.", "Delete that.",
           "Delete the last timer.", "Delete my last note.", "Remind me to delete that recording in ten minutes.",
           "Remove the last sentence of the abstract.", "Keep that out of the light.", "Don't store that on ice.",
           "Is that off the record?", "Note that I should delete that recording.", "No, don't keep that.")

    @staticmethod
    def taken_for(words: str) -> str:
        cmd = commands.parse(commands.without_the_call(words))
        return "" if cmd is None or cmd.kind != "forget_last" else cmd.label or "plain"

    def test_each_way_of_asking_is_taken_for_what_it_is(self):
        for what, ways in (("plain", self.PLAINLY), ("unsure", self.MAYBE), ("", self.NOT)):
            for words in ways:
                with self.subTest(words):
                    self.assertEqual(self.taken_for(words), what)

    def test_asked_plainly_it_goes_at_once_and_what_was_said_before_it_stays(self):
        self.say(self.after(0), "Our begonia explants went onto TDZ plates this morning.")
        self.say(self.after(60), "The shelf number of the stock is 99K21 these days.")
        self.assertIn("nothing of it is left", self.asks("Could you please forget what I just said, thanks?")[-1])
        self.assertNotIn(b"99K21", self.everything())
        self.assertIn(b"begonia explants", self.everything())

    def test_in_words_that_may_mean_something_else_it_asks_and_a_yes_deletes_that_one(self):
        self.say(self.after(0), "The shelf number of the stock is 99K21 these days.")
        self.say(self.after(120), "What do I do after the ethanol step?", said="Take off the supernatant.")
        kept = self.everything()
        said = self.asks("Remove it completely.")
        self.assertEqual([s.replace("yesterday ", "") for s in said],
                         [f"Do you mean what you said at {self.at(120)}? Say yes, and I'll delete that."])
        for words in (b"ethanol step", b"Take off the supernatant", b"99K21"):
            self.assertEqual(self.everything().count(words), kept.count(words), "nothing goes before they say yes")
        said = self.asks("Yes.")
        self.assertIn(f"Deleting what you said at {self.at(120)} everywhere", said[0].replace("yesterday ", ""))
        self.assertNotIn(b"ethanol step", self.everything())
        self.assertIn(b"99K21", self.everything())

    def test_asked_that_way_twice_it_means_the_same_one(self):
        self.say(self.after(0), "The shelf number of the stock is 99K21 these days.")
        first = self.asks("Delete that recording.")
        self.assertTrue(first[0].startswith("Do you mean what you said "))
        self.assertEqual(self.asks("Delete that recording."), first, "not the first request")
        self.assertIn(b"99K21", self.everything())
        self.asks("Yes, delete it for good.")   # (a yes to its own question, since 9363c719)
        self.assertNotIn(b"99K21", self.everything())

    def test_the_model_knows_how_it_is_asked(self):
        told = tiiny_brain.TiinyBrain(config.Settings.load()).system
        self.assertIn('is deleted for good, its recording too, by saying "forget what I just said"', told)

    def test_a_night_can_add_no_wording_that_deletes(self):
        from puck_server.fixes import _night
        source = Path(commands.__file__).read_text(encoding="utf-8")
        self.assertEqual(_night.context(source, "forget_last"), ([], []))

    def test_no_text_keeps_it_busy(self):
        for hard in ("forget " * 60, "what i just said " * 40, "delete that for good " * 40, "you can just " * 40 + "x",
                     "from your memory " * 50, "delete what i just said" + " for good" * 80 + " x", "1" * 60,
                     "don't remember that last thing i said" + " to you just now" * 40 + " x", "half an " * 50):
            began = time.perf_counter()
            commands.parse_forget_last(hard, maybe=True)
            self.assertLess(time.perf_counter() - began, 0.5, hard[:30])


class DeleteThisConversation(Talked):
    """"Delete this conversation." was answered "Okay, fresh start.": every recording and log of it was still there."""

    def test_it_says_what_stays_and_how_to_delete_that(self):
        self.say(self.after(0), "The shelf number of the stock is 99K21 these days.")
        for words in ("Delete this conversation.", "Erase our conversation.", "Forget everything we talked about.",
                      "Clear the conversation history."):
            with self.subTest(words):
                self.assertEqual(self.asks(words), [
                    "Okay, fresh start. That's only what I have in mind: the recordings and logs of what was said "
                    "stay.",
                    "Say forget what I just said, and the last of it goes for good. "
                    "From a computer, tools/puck-forget deletes all of it."])
        self.assertIn(b"99K21", self.everything())
        said = self.asks(self.ASK)   # ...and saying that means what was said, not the request to delete it
        self.assertEqual([s.replace("yesterday ", "") for s in said],
                         [f"Do you mean what you said at {self.at(0)}? Say yes, and I'll delete that."])
        self.assertIn("nothing of it is left", self.asks("Yes.")[-1])
        self.assertNotIn(b"99K21", self.everything())

    def test_what_puck_learned_stays_too_and_it_says_so(self):
        memory.add("Their tobacco is in tray 4.")
        self.assertTrue(self.asks("Delete this conversation.")[0].endswith(
            "the recordings and logs of what was said stay, and so does what I know about your work."))

    def test_a_fresh_start_is_only_that(self):
        for words in ("Fresh start.", "New conversation.", "Clear your memory."):
            self.assertEqual(self.asks(words), ["Okay, fresh start."])

    def test_typed_it_names_only_what_works_there(self):
        got = asyncio.run(ask.answer(self.session.ctx, "Delete this conversation.", "phone"))
        self.assertTrue(got["say"].startswith("Okay, fresh start. That's only what I have in mind: "), got["say"])
        self.assertTrue(got["say"].endswith(" stay. From a computer, tools/puck-forget deletes all of it."), got["say"])


class WhatStaysInTheNotebook(Talked):
    """The notebook is theirs, and a deletion leaves it alone. But Puck said "I checked every file I keep: nothing of it
    is left" with the note, the to-do or the wish still in it, and the receipt alone knew better."""
    NONE = "nothing of it is left"
    THERE = ((WHOLE, "still in your notebook, as the note you made"),
             ("Add milk to my to-do list.", "still on your to-do list"),
             ("I wish you could text Marguerite for me.", "still on your wish list"),
             ("When I say gel time, set a 45 minute gel timer.", "The routine you taught me is still there"))

    def test_it_is_said_and_so_is_a_way_to_take_it_out_that_works(self):
        its = {"Add milk to my to-do list.": ("milk", "todo_remove"),
               "I wish you could text Marguerite for me.": ("text Marguerite", "wish_forget"),
               "When I say gel time, set a 45 minute gel timer.": ("gel time", "routine_forget")}
        for words, there in self.THERE:
            with self.subTest(words):
                self.asks(words)
                said = self.asks(self.ASK)[-1]
                self.assertIn(there, said)
                self.assertNotIn(self.NONE, said)
                self.assertNotRegex(said.lower(), "marguerite|milk|gel time", "the log would keep its words again")
                if words in its:
                    before, after = re.findall(r'"([^"]+)"', said)
                    self.assertEqual(commands.parse(f"{before} {its[words][0]} {after}").kind, its[words][1])
                else:
                    self.assertIn("The dashboard's Notebook page can take it out.", said)

    def test_so_is_a_lab_entry(self):
        at = datetime.now() - timedelta(seconds=30)
        self.dictate(at, "We moved the explants of the begonia line.", "Marguerite Delacroix counted forty one.",
                     "End entry.")
        notebook.add_entry("We moved the explants of the begonia line. Marguerite Delacroix counted forty one.", at)
        said = self.asks(self.ASK)[-1]
        self.assertIn("still in your notebook, as the lab entry you dictated", said)
        self.assertNotIn(self.NONE, said)

    def test_and_one_taken_out_of_its_day_that_is_still_among_the_earlier_versions(self):
        self.asks(self.THERE[0][0])
        page = notebook.day_of(date.today())
        notebook.change_entry(page, 0, notebook.read_day(page)[1][0].sha, None)
        said = self.asks(self.ASK)[-1]
        self.assertIn("still in your notebook, among that day's earlier versions", said)
        self.assertNotIn(self.NONE, said)

    def test_but_not_what_was_taken_out_before(self):
        for words, _ in self.THERE:
            with self.subTest(words):
                self.asks(words)
                for p in self.notes.rglob("*.md"):
                    p.unlink()
                self.assertTrue(self.asks(self.ASK)[-1].endswith(f"{self.NONE}."))

    def test_but_not_what_was_in_it_before_they_said_the_same(self):
        self.asks("Add milk to my to-do list.")
        notebook.add_entry("The gel ran at ninety volts for an hour.", datetime.now() - timedelta(minutes=9))
        self.say(self.after(60), "Did I write that the gel ran at ninety volts for an hour?", said="You did.")
        r = forget.forget(forget.with_words("ninety volts", [self.today.date()]))
        self.assertEqual((r["verdict"], r["still_yours"]), ("gone", []))
        self.assertTrue([x for x in r["kept_elsewhere"] if x["where"].startswith("notebook/")], "the receipt has it")
        self.asks("Cross off milk.")
        self.assertTrue(self.asks(self.ASK)[-1].endswith(f"{self.NONE}."), "it's crossed off, as they said")


class AnOldFactReadOut(Kept):
    """Puck answers with something it has remembered for weeks, and the answer is deleted: "my check still found some of
    it" -- the old fact itself, in memory.md, its map, its links and the memory's log."""
    FACT = "My pipette tips are in drawer two of the bench"

    def learned(self, on: str, fact: str = FACT, at: str | None = None, words: str = "") -> None:
        memory.STATE_DIR.mkdir(parents=True, exist_ok=True)
        memory._write([memory.Fact(fact, on)])
        memory._save_links({fact: {"from": [words or f"Remember that {fact.lower()}."], "kind": "has"}}, memory.read())
        with open(memory.STATE_DIR / "log.jsonl", "a") as f:
            f.write(json.dumps({"at": at or f"{on}T09:00:00", "added": f"- ({on}) {fact}",
                                "from": [words or f"Remember that {fact.lower()}."]}) + "\n")

    def read_out(self) -> dict:
        turn = self.say(self.after(0), "Where are my pipette tips?", said=f"You told me: {self.FACT.lower()}.")
        return forget.forget([self.exchange(turn)])

    def left(self, r: dict) -> set[str]:
        return {x["where"].rpartition("/")[2] for x in r["left_behind"]}

    def test_the_fact_was_there_before_it_and_is_not_left_of_it(self):
        self.learned("2026-11-02")
        r = self.read_out()
        self.assertEqual((r["verdict"], r["left_behind"]), ("gone", []))
        self.assertEqual({x["kept"] for x in r["kept_elsewhere"]},
                         {"in a fact learned before it, on 2026-11-02", "said before it, at 2026-11-02 09:00:00"})
        self.assertEqual([f.text for f in memory.read()], [self.FACT])
        self.assertEqual(forget.verify(Path(r["file"]), journal=False)["verdict"], "still gone")

    def test_also_when_it_was_taken_out_or_replaced_since(self):
        self.learned("2026-11-02")
        turn = self.say(self.after(0), "Where are my pipette tips?", said=f"You told me: {self.FACT.lower()}.")
        memory.add("My pipette tips moved to the cold room", told=True, instead_of=memory.read()[0])
        memory.forget("my pipette tips moved to the cold room")
        self.assertEqual(self.left(forget.forget([self.exchange(turn)])), set())

    def test_but_one_dated_that_day_or_the_day_before_may_be_a_copy_of_it(self):
        # (the big read is still reading at five in the morning, and dates what it learns the day before)
        for on in ("2026-12-20", "2026-12-19"):
            with self.subTest(on):
                self.learned(on, at="2026-12-20T23:00:00")
                self.assertEqual(self.left(self.read_out()), {"memory.md", "memory-map.md", "links.json", "log.jsonl"})
                (memory.STATE_DIR / "log.jsonl").unlink()

    def test_nor_does_an_old_day_in_front_of_new_words_in_the_log_hide_them(self):
        self.learned("2026-11-02", at="2026-12-20T23:00:00")
        self.assertEqual(self.left(self.read_out()), {"log.jsonl"}, "written after it: its sources may be of any day")

    def test_a_line_they_wrote_themselves_is_theirs_in_the_map_too(self):
        memory.STATE_DIR.mkdir(parents=True, exist_ok=True)
        memory._write([memory.Fact(self.FACT)])
        memory._save_links({}, memory.read())
        r = self.read_out()
        self.assertEqual((r["verdict"], {x["kept"] for x in r["kept_elsewhere"]}),
                         ("gone", {"written by you in memory.md"}))


class WhatTheModelWasTold(Kept):
    """The instructions the model gets are kept, a new file each day, as the day is in them. They say how a to-do is
    added, so every to-do taken back was "still found" in them."""
    TOLD = 'Today is {}. To-do items are added by saying "add", the task, "to my to-do list". Say "calibrate your mic".'

    def setUp(self):
        super().setUp()
        self.today = (datetime.now() + timedelta(seconds=3)).replace(microsecond=0)
        ours = mock.patch.object(forget, "_fs_type", return_value="ext4")   # (whatever disk the tests run on)
        ours.start()
        self.addCleanup(ours.stop)

    def told(self, text: str, later: bool = False) -> str:
        """A prompt the model was given before what a test says, or after it."""
        p = self.data / "rich" / "prompts" / f"{len(text):016x}.txt"
        p.parent.mkdir(exist_ok=True)
        p.write_text(text)
        if later:
            os.utime(p, (self.after(9).timestamp(),) * 2)
        return f"data/rich/prompts/{p.name}"

    def taken_back(self, words: str = "Add order kanamycin to my to-do list.", said: str = "Added.") -> dict:
        turn = self.say(self.after(0), words, said=said)
        return forget.forget([self.exchange(turn)])

    def test_pucks_own_instructions_are_not_left_of_what_they_said(self):
        self.told(self.TOLD.format("Monday"))
        new = self.told(self.TOLD.format("Tuesday"), later=True)
        for words in ("Add order kanamycin to my to-do list.", "Calibrate your mic."):
            with self.subTest(words):
                r = self.taken_back(words)
                self.assertEqual((r["verdict"], r["left_behind"]), ("gone", []))
                self.assertEqual({x["kept"] for x in r["kept_elsewhere"] if x["where"] == new},
                                 {"in Puck's own instructions, as they were before it"})
                self.assertEqual(forget.verify(Path(r["file"]), journal=False)["verdict"], "still gone")

    def test_but_anything_else_in_them_is(self):
        self.told(self.TOLD.format("Monday"))
        for more in ("They said: add order kanamycin to my list", "Seen in {turn}"):
            with self.subTest(more):
                turn = self.say(self.after(0), "Add order kanamycin to my to-do list.")
                new = self.told(self.TOLD.format("Tuesday") + "\n" + more.format(turn=turn), later=True)
                r = forget.forget([self.exchange(turn)])
                again = forget.verify(Path(r["file"]), journal=False)
                self.assertEqual((r["verdict"], {x["where"] for x in r["left_behind"]}), ("NOT all gone", {new}))
                self.assertEqual({x["where"] for x in again["left_behind"]}, {new})
                (self.data.parent / new).unlink()

    def test_and_when_no_prompt_from_before_has_them_it_says_so(self):
        # (the first day of new instructions: they can't be told from a copy, and a false "it's gone" is worse)
        new = self.told(self.TOLD.format("Tuesday"), later=True)
        self.assertEqual([x["where"] for x in self.taken_back()["left_behind"]], [new])

    def test_what_a_skill_tells_the_model_goes_with_its_exchange(self):
        brain = tiiny_brain.TiinyBrain(types.SimpleNamespace(tiiny_url="http://127.0.0.1:9", tiiny_model="m"))
        answer = mock.MagicMock()
        answer.__aenter__.return_value = mock.Mock(status=200, read=mock.AsyncMock(
            return_value=json.dumps({"message": {"content": "Poor her."}, "done": True}).encode()))
        with mock.patch.dict(os.environ, {"PUCK_RICH_LOG": "on"}), \
                mock.patch.object(brain, "_session", return_value=mock.Mock(post=mock.Mock(return_value=answer))):
            me = trace.begin("dev-a", "s1")
            self.addCleanup(privlog.TURN.set, None)
            self.addCleanup(trace.CURRENT.set, None)
            me.add("heard", text=WHOLE)
            asyncio.run(brain.one_off(f"You comfort people. They said: {WHOLE}", "What do you say?"))
            me.finish()
        self.assertIn(b"You comfort people. They said: Note that", self.everything(), "the rich log has all of it")
        self.assertFalse((self.data / "rich" / "prompts").exists())
        self.deleted(me.id)
        self.assertNotIn(b"Marguerite", self.everything())


class ADamagedFile(Kept):
    """The memory's log cut in the middle of a "µ" (a full disk, the power gone): from then on nothing could be deleted
    any more, whatever it was: "Sorry, something went wrong on my end." """
    CUT = '{"at": "2026-12-19T09:00:00", "added": "- (2026-12-19) My kinetin stock is at 5 µM"}'.encode()[:-4]

    def setUp(self):
        super().setUp()
        self.assertEqual(self.CUT[-1:], b"\xc2", "half of the letter")
        self.log = self.data / "memory" / "log.jsonl"
        self.log.parent.mkdir(exist_ok=True)

    def test_a_cut_line_stops_no_deletion_and_stays_as_it_is(self):
        other = b'{"at": "2026-12-19T10:00:00", "forgotten": "- (2026-12-01) A gel"}\n'
        self.log.write_bytes(other + self.CUT)
        turn = self.say(self.after(0), "Remember that Marguerite Delacroix has the begonia line.")
        with open(self.log, "ab") as f:   # (glued onto it, as the memory writes)
            f.write(json.dumps({"at": self.after(1).isoformat(), "added": "- (2026-12-20) Marguerite has the begonia line",
                                "from": ["Marguerite Delacroix has the begonia line"]}).encode() + b"\n" + other)
        self.deleted(turn)
        self.assertEqual(self.log.read_bytes(), other + other, "with the words in it, the damaged line goes")
        self.log.write_bytes(other + self.CUT + b"\n" + other)
        self.deleted(self.say(self.after(30), WHOLE))
        self.assertEqual(self.log.read_bytes(), other + self.CUT + b"\n" + other)

    def test_a_report_saved_in_another_encoding(self):
        report = self.notes / "puck-review" / "2026-12-20.md"
        lines = "- **13:00:00** \"5 µM TDZ at 20 °C\": the model\n", '- **14:00:01** "{}": the model\n'.format(WHOLE)
        report.write_bytes("".join(lines).encode("latin-1"))
        self.deleted(self.say(self.after(0), WHOLE))
        self.assertEqual(report.read_bytes(), lines[0].encode("latin-1"))

    def test_the_marks_of_what_was_deleted_are_read_past_a_damaged_one(self):
        self.deleted(self.say(self.after(0), WHOLE))
        marks = self.data / "forgotten.jsonl"
        marks.write_bytes(b"\xff\xfe{\n" + marks.read_bytes())
        self.assertTrue(forget.forgotten(DAY, WHOLE, self.after(1)), "the night must not write it down again")

    def test_nothing_is_glued_onto_a_line_cut_short(self):
        self.log.write_bytes(self.CUT)
        self.assertTrue(memory.add("The begonia line is in the cold room", told=True))
        self.assertEqual([json.loads(x).get("added", "")[-16:] for x in self.log.read_bytes().splitlines()[1:]],
                         ["in the cold room"])
        marks = self.data / "forgotten.jsonl"
        marks.write_bytes(b'{"day": "2026-12-1')
        self.deleted(self.say(self.after(0), WHOLE))
        self.assertTrue(forget.forgotten(DAY, WHOLE, self.after(1)))


class APaperOfTheirs(Kept):
    """A question answered with a sentence of a paper, and deleted: "[deleted]" stood in the paper itself then, kept for
    weeks, and the notes search never found that sentence again."""
    SENTENCE = "The leaf disks were infected for two days at 28 degrees on MS medium."
    TITLE = "A binary plant vector strategy based on separation of the vir and T regions"

    def setUp(self):
        super().setUp()
        self.folder = self.notes / "papers"
        self.folder.mkdir()
        self.paper = self.folder / "hoekema-1983.md"
        self.paper.write_text(f"# {self.TITLE}\n\nHoekema et al., 1983\nRead out of hoekema-1983.pdf on 2026-12-20.\n\n"
                              f"{self.SENTENCE} Shoots appeared after three weeks.\n")
        (self.folder / "hoekema-1983.pdf").write_bytes(b"%PDF-1.4 (" + self.TITLE.encode() + b") \xff\xfe")

    def listed(self, asked: str, on: date = DAY) -> None:
        with mock.patch.object(papers, "date", mock.Mock(today=lambda: on)):
            papers.Papers(self.folder).note(papers.Paper(title=self.TITLE, authors=["A. Hoekema"], year=1983),
                                            asked_for=asked)

    def entries(self) -> list[tuple[str, str]]:
        text = (self.folder / "reading-list.md").read_text()
        return list(zip(re.findall(r'Asked for: "(.*)"', text), re.findall(r"Found: (\S+)", text)))

    def test_its_own_words_stay_and_are_not_called_a_copy(self):
        before = self.paper.read_bytes()
        turn = self.say(self.after(0), "What does the Hoekema paper say?", said=f"{self.TITLE}: {self.SENTENCE}")
        r = self.deleted(turn)
        self.assertEqual(self.paper.read_bytes(), before)
        self.assertEqual({(x["where"], x["kept"]) for x in r["kept_elsewhere"] if "/papers/" in x["where"]},
                         {(f"notebook/papers/hoekema-1983.{x}", "in a paper's own text") for x in ("md", "pdf")})
        self.assertEqual(forget.verify(Path(r["file"]), journal=False)["verdict"], "still gone")

    def test_but_a_copy_in_that_folder_is_one(self):
        turn = self.say(self.after(0), "What does the Hoekema paper say?", said=self.SENTENCE)
        (self.folder / "what-was-said.md").write_text(f"Puck said: {self.SENTENCE}\n")
        r = forget.forget([self.exchange(turn)])
        self.assertEqual([x["where"] for x in r["left_behind"]], ["notebook/papers/what-was-said.md"])

    def test_the_entry_it_was_asked_for_with_goes_and_no_other(self):
        asked = "separation of the vir and T regions in plant vectors"
        for on in (DAY - timedelta(days=30), DAY, DAY):
            self.listed(asked, on)
        self.listed("the binary vector strategy")   # (the same paper, asked for in other words)
        turns = [self.say(self.after(60 * i), f"Send me the paper on {asked}.", said=f"Looking for {asked}.")
                 for i in range(2)]
        forget.forget([self.exchange(turns[0])])
        self.assertEqual(self.entries(), [(asked, "2026-11-20"), (asked, "2026-12-20"),
                                          ("the binary vector strategy", "2026-12-20")], "one entry an exchange")
        r = self.deleted(turns[1])
        self.assertEqual(self.entries(), [(asked, "2026-11-20"), ("the binary vector strategy", "2026-12-20")])
        self.assertEqual({x["kept"] for x in r["kept_elsewhere"]},
                         {"said before it, at 2026-11-20 23:59:59", "in a paper's own title", "in a paper's own text"})

    def test_also_when_it_was_that_paper_they_asked_for(self):
        self.listed(self.TITLE)
        turn = self.say(self.after(0), "Send me that paper.", said=f"Looking for {self.TITLE}.")
        self.deleted(turn)
        self.assertEqual(self.entries(), [])


class Nights(Kept):
    """What the nights make of it, with a stand-in for the model that reads."""

    def kept_by_the_night(self, *words: str, fact: str = "Went over from TDZ to BAP for the begonia explants") -> None:
        memory.STATE_DIR.mkdir(parents=True, exist_ok=True)
        self.assertTrue(memory.add(fact, DAY, list(words)))

    def remembered(self) -> str:
        """All that the memory has written down anywhere."""
        return "".join(p.read_text() for p in (*memory.STATE_DIR.glob("*.json*"), *self.notes.glob("memory*.md")))

    def facts(self) -> list[str]:
        return [f.text for f in memory.read()]

    def in_the_record(self, *turns: str) -> None:
        """Each day's record, as the night writes it."""
        days: dict[date, list[str]] = {}
        for e in map(self.exchange, turns):
            days.setdefault(e.day, []).append(json.dumps(
                {"at": f"{e.at.isoformat(timespec='seconds')}", "turn": e.turn, "heard": e.heard, "did": "model",
                 "said": e.said}) + "\n")
        for day, lines in days.items():
            record.path(day).write_text("".join(lines))

    def night(self, read, *facts: tuple[str, ...], replaces: int = 0) -> list[str]:
        """memory.learn or the big read: the model makes these facts, each of the lines that begin with the rest."""
        def box(_settings, _system, user, *_, **__) -> dict:
            lines = [(int(n), words) for n, words in re.findall(r"^(\d+)\. (?:THEY[^:]*|NOTE): (.*)$", user, re.M)]
            return {"facts": [{"fact": fact, "lines": [n for n, words in lines if words.startswith(begins)],
                               "updates": replaces, "replaces": [replaces] if replaces else []}
                              for fact, *begins in ((f, tuple(b)) for f, *b in facts) for begins in begins]}
        memory.STATE_DIR.mkdir(parents=True, exist_ok=True)
        with mock.patch.object(memory, "box", box):
            return read()

    def learned(self, day: date, *facts: tuple[str, ...], replaces: int = 0) -> None:
        """In the night after `day`."""
        self.assertEqual(self.night(lambda: memory.learn(day, types.SimpleNamespace()), *facts, replaces=replaces),
                         [f for f, *_ in facts])

    def looked_back(self, today: date, *facts: tuple[str, ...]) -> None:
        """In the big read of the night to `today`."""
        self.assertEqual(self.night(lambda: bigread.read(types.SimpleNamespace(), today), *facts),
                         [f for f, *_ in facts])

    def nothing_learned(self) -> None:
        for p in memory.STATE_DIR.glob("*.json*"):
            p.unlink()
        memory._write([])

    def before_the_times_were_kept(self) -> None:
        """The memory as it was until 2026-12-22, and learned in the night after the day each fact is of."""
        links = memory.links()
        (memory.STATE_DIR / "links.json").write_text(json.dumps(
            {t: {k: v for k, v in link.items() if k != "when"} for t, link in links.items()}))
        log = memory.STATE_DIR / "log.jsonl"
        lines = [json.loads(line) for line in log.read_text().splitlines()]
        log.write_text("".join(json.dumps({k: v for k, v in d.items() if k != "when"} | {
            "at": f"{date.fromisoformat(d['added'][3:13]) + timedelta(days=1)}T05:00:00"}) + "\n" for d in lines))


class WhatTheBigReadKeeps(Nights):
    """The night looks back over weeks at once, and keeps with each fact the words it came from."""
    LONG = ("Marguerite and I transformed the begonia explants with the binary vector on Monday, and she noticed that the "
            "callus on the TDZ plates turned brown at the edges while the callus on the BAP plates stayed green, ") * 4

    def test_what_it_cut_short_is_still_found_by_what_was_said(self):
        # (400 characters of something said, 600 of a line in the notebook)
        pieces = [f"{i}. {self.LONG[:150].strip()}" for i in range(1, 6)]
        dictated = self.dictate(self.after(40), *pieces, "End entry.")
        for turn, words in ((self.say(self.after(0), self.LONG), self.LONG[:400]),
                            (self.say(self.after(20), f"Note that {self.LONG}"), self.LONG[:600]),
                            (dictated, " ".join(pieces)[:600])):
            with self.subTest(words[:40]):
                self.kept_by_the_night(words, "the plates are in the cold room")
                self.kept_by_the_night(words[:-9], fact="Another fact, from words much like those")
                self.assertEqual(len(memory.read()), 2)
                forget.forget([self.exchange(turn)])
                self.assertEqual([f.text for f in memory.read()], ["Another fact, from words much like those"])
                self.assertFalse(words in self.remembered(), "what it was learned from goes too")
                self.nothing_learned()

    def the_big_read(self, meanwhile, *facts: dict) -> list[str]:
        """It reads what the record has, and `meanwhile` happens while the model does."""
        def box(*_, **__) -> dict:
            meanwhile()
            return {"facts": list(facts)}
        with mock.patch.object(memory, "box", box), \
                self.assertLogs("puck_server.bigread", "INFO") as logged:
            new = bigread.read(types.SimpleNamespace(), DAY + timedelta(days=1))
        self.logged = "\n".join(logged.output)
        return new

    def test_what_is_deleted_while_the_model_reads_is_not_written_back(self):
        said = "Marguerite moved the begonia explants from TDZ to BAP because the callus turned brown."
        page = self.notes / "2026" / "2026-12-19.md"
        page.write_text("# Lab notebook\n\n## 10:00\n\nBegonia explants on TDZ.\n")
        gone = self.say(self.after(0), said)
        kept = self.say(self.after(60), "The begonia explants on BAP plates are green again.")
        self.in_the_record(gone, kept)
        memory.STATE_DIR.mkdir(parents=True, exist_ok=True)
        memory.add("Keeps the begonia explants on TDZ plates", DAY, [said])
        lines = {e["heard"]: i for i, e in enumerate(bigread.everything(DAY + timedelta(days=1)), 1)}
        note, green = lines["Begonia explants on TDZ."], lines["The begonia explants on BAP plates are green again."]
        new = self.the_big_read(
            lambda: self.deleted(gone),
            {"fact": "Went over from TDZ to BAP for the begonia explants", "lines": [note, lines[said]], "replaces": []},
            {"fact": "Begonia explants are on BAP plates, no longer on TDZ", "lines": [note, green], "replaces": [1]},
            {"fact": "Begonia explants on BAP plates are green", "lines": [note, green], "replaces": []})
        self.assertEqual(new, ["Begonia explants on BAP plates are green"], "what stands on nothing deleted is kept")
        self.assertNotRegex(self.remembered(), "Marguerite|Keeps the begonia|Went over|no longer on TDZ")
        self.assertNotRegex(self.logged, "Marguerite|Keeps the begonia|Went over|no longer on TDZ")

    def test_two_new_facts_may_still_take_the_place_of_one(self):
        (self.notes / "2026" / "2026-12-19.md").write_text("# Lab notebook\n\nBegonia explants on TDZ.\n")
        self.in_the_record(self.say(self.after(0), "The begonia explants on BAP plates are green again."))
        memory.STATE_DIR.mkdir(parents=True, exist_ok=True)
        memory.add("Keeps the begonia explants on TDZ plates", DAY - timedelta(days=1))
        new = [{"fact": "Begonia explants are on BAP plates, no longer on TDZ", "lines": [1, 2], "replaces": [1]},
               {"fact": "Begonia explants turned green again after the TDZ plates", "lines": [1, 2], "replaces": [1]}]
        self.assertEqual(self.the_big_read(lambda: None, *new), [x["fact"] for x in new])

    def test_nor_named_in_the_log_when_it_goes_while_the_model_sorts_the_facts(self):
        self.kept_by_the_night("Marguerite moved the begonia explants.", fact="Marguerite moved the begonia explants to BAP")
        self.kept_by_the_night("The gel ran at ninety volts.", fact="Runs gels at ninety volts")

        def box(*_, **__) -> dict:
            memory.forget_exactly("Marguerite moved the begonia explants to BAP")
            return {"facts": [{"number": i, "things": ["begonia", "gel"], "kind": "has"} for i in (1, 2)]}
        with mock.patch.object(memory, "box", box), self.assertLogs("puck_server.memory", "INFO") as logged:
            self.assertEqual(memory.link(types.SimpleNamespace()), {"Runs gels at ninety volts": ["gel"]})
        self.assertNotIn("Marguerite", "\n".join(logged.output))


class WhatAFactIsFrom(Nights):
    """The same words said another time are another exchange's: with each fact, the memory keeps when what it is from
    was said, and deleting an exchange takes what was learned from it, and nothing else."""
    SAID = "The begonia explants on the BAP plates are all still green."
    FACT = "Has begonia explants on the BAP plates, all still green"

    def days_ago(self, n: int, words: str = SAID) -> str:
        return self.say(self.after(-86400 * n - 61 * n), words, said="Good to know.")

    def test_the_same_said_again_takes_nothing_learned_the_first_time(self):
        first = self.days_ago(1)
        self.in_the_record(first)
        self.learned(DAY - timedelta(days=1), (self.FACT, self.SAID))
        again = self.days_ago(0)
        r = self.deleted(again)
        self.assertEqual(self.facts(), [self.FACT])
        self.assertIn("in a fact learned from what was said on 2026-12-19", {x["kept"] for x in r["kept_elsewhere"]})
        self.assertEqual(forget.verify(Path(r["file"]), journal=False)["verdict"], "still gone")
        self.deleted(first)
        self.assertEqual(self.facts(), [])
        self.assertNotIn("BAP", self.remembered())

    def test_nor_on_the_same_day(self):
        first, again = (self.say(self.after(s), self.SAID, said="Good to know.") for s in (0, 7200))
        self.in_the_record(first)
        self.learned(DAY, (self.FACT, self.SAID))
        self.in_the_record(first, again)
        self.deleted(again)
        self.assertEqual(self.facts(), [self.FACT])
        self.deleted(first)
        self.assertEqual(self.facts(), [])

    def test_a_fact_from_before_the_times_were_kept_goes_with_any_of_them_up_to_then(self):
        earlier, first = self.days_ago(9), self.days_ago(1)
        self.in_the_record(earlier, first)
        for gone in (earlier, first):
            self.learned(DAY - timedelta(days=1), (self.FACT, self.SAID))
            self.before_the_times_were_kept()
            self.deleted(gone)
            self.assertEqual(self.facts(), [])
            self.assertNotIn("BAP", self.remembered())

    def test_but_what_was_said_after_it_was_learned_takes_none(self):
        self.in_the_record(self.days_ago(4))
        self.learned(DAY - timedelta(days=4), (self.FACT, self.SAID))
        self.before_the_times_were_kept()
        self.deleted(self.days_ago(0))
        self.assertEqual(self.facts(), [self.FACT])

    def test_a_fact_with_its_words_from_no_known_place_is_still_called_left(self):
        """The model names the line a fact is from, and can name the wrong one: the check goes by the words too."""
        one = self.say(self.after(0), "The explants on BAP went to the window today.")
        other = self.say(self.after(60), "Marguerite Delacroix moved all of the explants onto fresh agar plates.")
        self.in_the_record(one, other)
        with mock.patch.object(memory, "why_not", return_value=""):
            self.learned(DAY, ("Marguerite Delacroix moved all of the explants onto fresh agar", "The explants on BAP"))
        r = forget.forget([self.exchange(other)])
        self.assertEqual({x["where"] for x in r["left_behind"]},
                         {"notebook/memory.md", "notebook/memory-map.md", "data/memory/links.json",
                          "data/memory/log.jsonl"})

    def test_a_line_of_the_notebook_goes_with_the_entry_it_was_dictated_in(self):
        (self.notes / "2026" / "2026-12-19.md").write_text("# Lab notebook\n\n## 10:00\n\nBegonia explants on TDZ.\n")
        entry = "The begonia explants on the BAP plates are all green again. Moved them to the window."
        turn = self.dictate(self.after(0), entry, "End entry.")
        for i, page in enumerate((entry, f"(More on 13:58.) {entry}", entry.split(". ")[0])):
            with self.subTest(page):
                (self.notes / "2026" / "2026-12-20.md").write_text(f"# Lab notebook\n\n## 14:00\n\n{page}\n")
                self.looked_back(DAY + timedelta(days=1),
                                 ("Begonia explants went from TDZ to BAP plates", "Begonia explants on TDZ", page))
                if i == 2:
                    self.deleted(turn)
                else:
                    self.assertEqual(forget.facts_from([self.exchange(turn)]), self.facts())
                    self.nothing_learned()
        self.assertEqual(self.facts(), [])

    def test_a_fact_that_took_the_place_of_another_is_from_that_one_s_words_too(self):
        said = "The begonia explants are on the TDZ plates.", "The begonia explants are on the BAP plates now."
        old, new = self.days_ago(3, said[0]), self.days_ago(1, said[1])
        self.in_the_record(old, new)
        self.learned(DAY - timedelta(days=3), ("Keeps the begonia explants on TDZ plates", said[0]))
        self.learned(DAY - timedelta(days=1), ("Keeps the begonia explants on BAP plates now", said[1]), replaces=1)
        about = {"facts": [{"number": 1, "things": ["begonia"], "kind": "has"}]}
        with mock.patch.object(memory, "box", return_value=about):
            memory.link(types.SimpleNamespace())   # (what the fact is about, named after: nothing else changes)
        self.assertEqual(self.facts(), ["Keeps the begonia explants on BAP plates now"])
        self.deleted(self.days_ago(0, said[0]))
        self.assertEqual(len(self.facts()), 1, "said again, deleted: not what it was learned from")
        self.deleted(old)
        self.assertEqual(self.facts(), [])


class DeletedOnTheDashboard(Nights):
    """"Delete for good" on the Memory page: all that the fact was learned from is shown, whatever day it was said on,
    and what else goes with it; then exactly that goes."""
    Begonia = "Went over from TDZ to BAP for the begonia explants"
    SAID = ("My begonia explants went brown on the TDZ plates again.", "I moved the begonia explants from TDZ over to BAP.",
            "The tobacco explants are rooting, and the begonia explants on BAP are green.")

    def setUp(self):
        super().setUp()
        self.turns = [self.say(self.after(-86400 * n - 61 * n), words) for n, words in zip((20, 12, 1), self.SAID)]
        self.in_the_record(*self.turns)
        self.enterContext(mock.patch.object(config, "DATA_DIR", self.data))

    def asked(self, *calls) -> list[tuple[int, dict]]:
        """Each of `calls` asked of the dashboard: (path, body), or a function of the answers so far."""
        async def ask_all():
            out = []
            app_ = app.build_app(fake_ctx(), warm_up=False)
            async with TestClient(TestServer(app_)) as client:
                headers = {"Authorization": f"Bearer {app_['dash_keys'].token()}", "X-Puck": "1"}
                for call in calls:
                    path, body = call(out) if callable(call) else call
                    r = await client.post(f"/api/v1/memory/{path}", json=body, headers=headers)
                    out.append((r.status, await r.json()))
            return out
        return asyncio.run(ask_all())

    def fact(self, text: str) -> dict:
        return {"text": text, "on": next(f.on for f in memory.read() if f.text == text)}

    def deleted_for_good(self, text: str) -> tuple[dict, dict]:
        """What is shown before, and the answer."""
        fact = self.fact(text)
        (a, shown), (b, answer) = self.asked(("delete/preview", fact),
                                             lambda out: ("delete", fact | {"confirm": out[0][1]["confirm"]}))
        self.assertEqual((a, b, answer["verdict"]), (200, 200, "gone"), answer)
        return shown, answer

    def test_what_a_fact_was_learned_from_weeks_ago_is_found(self):
        for before in (False, True):
            with self.subTest(before_the_times_were_kept=before):
                self.looked_back(DAY + timedelta(days=1), (self.Begonia, *self.SAID))
                if before:
                    self.before_the_times_were_kept()
                (_, shown), = self.asked(("delete/preview", self.fact(self.Begonia)))
                self.assertEqual([(x["day"], x["heard"]) for x in shown["exchanges"]],
                                 list(zip(("2026-11-30", "2026-12-08", "2026-12-19"), self.SAID)))
                self.assertEqual(shown["facts"], [])
                if before:
                    self.deleted_for_good(self.Begonia)
                self.nothing_learned()
        self.assertEqual([d for d in forget.days_kept() if forget.with_words("begonia explants", [d])], [])

    def test_only_what_was_said_then(self):
        self.looked_back(DAY + timedelta(days=1), (self.Begonia, *self.SAID[:2]))
        again = self.say(self.after(0), self.SAID[0])
        shown, _ = self.deleted_for_good(self.Begonia)
        self.assertEqual([x["day"] for x in shown["exchanges"]], ["2026-11-30", "2026-12-08"])
        self.assertEqual(self.exchange(again).heard, self.SAID[0], "said again since: not what it was learned from")

    def test_all_of_it_when_it_was_more_than_the_memory_shows(self):
        many = [self.say(self.after(-86400 * 3 + 30 * i), f"Begonia plate number {i} on BAP is green.") for i in range(15)]
        self.in_the_record(*many)
        self.looked_back(DAY + timedelta(days=1), (self.Begonia, *self.SAID, "Begonia plate number"))
        self.assertEqual(len(memory.links()[self.Begonia]["from"]), 12)
        shown, _ = self.deleted_for_good(self.Begonia)
        self.assertEqual(len(shown["exchanges"]), 18)

    def test_the_other_facts_that_go_are_named_before_and_after(self):
        tobacco = "Has tobacco explants that are rooting"
        self.looked_back(DAY + timedelta(days=1), (self.Begonia, *self.SAID))
        self.learned(DAY - timedelta(days=1), (tobacco, self.SAID[2]))
        self.kept_by_the_night("The gel ran at ninety volts.", fact="Runs gels at ninety volts")
        shown, answer = self.deleted_for_good(tobacco)
        self.assertEqual([x["heard"] for x in shown["exchanges"]], [self.SAID[2]])
        self.assertEqual((shown["facts"], answer["facts"]), ([self.Begonia], [self.Begonia]))
        self.assertIn(f'What else was learned from it went too: "{self.Begonia}".', answer["said"])
        self.assertEqual(self.facts(), ["Runs gels at ninety volts"])

    def test_and_a_yes_to_what_was_shown_is_no_yes_to_another_fact(self):
        tobacco = "Has tobacco explants that are rooting"
        self.learned(DAY - timedelta(days=1), (tobacco, self.SAID[2]))
        fact = self.fact(tobacco)
        (_, shown), = self.asked(("delete/preview", fact))
        self.looked_back(DAY + timedelta(days=1), (self.Begonia, *self.SAID))
        (status, answer), = self.asked(("delete", fact | {"confirm": shown["confirm"]}))
        self.assertEqual((status, answer.get("facts")), (409, [self.Begonia]), answer)
        self.assertEqual(self.facts(), [tobacco, self.Begonia])


class EverythingItHeardAndLearned(Kept):
    """tools/puck-forget --reset brain: a fix the night had drafted from a sentence stayed, the sentence in five files,
    and was still shown on the watch; the receipt said "gone"."""
    SAID = "Make my wrist glow like a tiny purple squid"

    def a_fix(self, n: int, state: str = "drafted", **more) -> fixes.Fix:
        """As the night leaves it: each drafted on the code as the one before left it."""
        fix = fixes.Fix(id=f"20261221-0450-{n}", made="2026-12-21T04:50:00", heard=f"{self.SAID}, {n}",
                        meant="flashlight", does="turns the flashlight on", day="2026-12-20", at="21:14",
                        pattern="_LIGHTS", alternative=f"glow like a tiny purple squid {n}", state=state,
                        decided="2026-12-21T09:00:00", **more)
        code = [f"X = {n - 1}\n".encode(), f"X = {n}\n".encode()]
        test = "CASES = [\n" + fixes.case_line(fix.heard, "flashlight", fix.id) + "]\n"
        fixes.keep_files(fix, {"src/puck_server/commands.py": code[0]},
                         {"src/puck_server/commands.py": code[1], "tests/test_learned.py": test.encode()})
        fixes.save(fix)
        fixes.note(fix, f"The model's answer:\n\nPATTERN: _LIGHTS\nADD: {fix.alternative}")
        return fix

    def with_it(self) -> list[str]:
        """The files that still have the sentence."""
        return sorted(str(p.relative_to(self.data)) for p in self.data.rglob("*")
                      if p.is_file() and b"purple squid" in p.read_bytes())

    def test_nothing_waits_for_a_yes_any_more_and_its_words_are_gone(self):
        self.say(self.after(0), self.SAID)
        for n, state in enumerate(("drafted", "declined", "stale", "failed"), 1):
            self.a_fix(n, state)
        self.a_fix(5, "undone", pulled=True, undo_pulled=True)
        work = self.data / "fixes" / ".work-ab12" / "copy-cd34" / "tests"   # (a night that was stopped at it)
        work.mkdir(parents=True)
        (work / "test_learned.py").write_text(f"CASES = [({self.SAID!r}, 'flashlight')]\n")
        r = forget.reset("brain", journal=False)
        self.assertEqual((r["verdict"], r["left_behind"], self.with_it()), ("gone", [], []))
        self.assertEqual((fixes.waiting(), fixes.all_fixes()), ([], []))
        self.assertNotIn("limits", r, "nothing of it stays")
        self.assertEqual(forget.verify(Path(r["file"]), journal=False)["verdict"], "still gone")

    def test_a_fix_you_approved_can_still_be_undone_and_the_receipt_names_it(self):
        approved = self.a_fix(1, "shipped")
        folder = self.data / "fixes" / approved.id
        before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
        self.a_fix(2)   # (waiting, and made on the code as the first one left it: the same file in both)
        r = forget.reset("brain", journal=False)
        self.assertEqual((r["verdict"], r["left_behind"]), ("gone", []))
        after = {p: p.read_bytes() for p in (self.data / "fixes").rglob("*") if p.is_file()}
        self.assertEqual({p: raw for p, raw in after.items() if raw}, before)
        self.assertEqual(len(r["limits"]), 1)
        self.assertRegex(r["limits"][0], f"^fix {approved.id}, which you approved .* stays")
        self.assertNotIn("squid", json.dumps(r))
        self.assertEqual(forget.verify(Path(r["file"]), journal=False)["verdict"], "still gone")

    def test_the_repository_still_hears_that_a_fix_was_undone(self):
        """Taken into the repository, then undone: without that, the next deploy from there would put it back in."""
        fix = self.a_fix(1, "undone", pulled=True, undone="2026-12-21T10:00:00")
        r = forget.reset("brain", journal=False)
        self.assertEqual((r["verdict"], self.with_it()), ("gone", []))
        (told,) = fixes.export()
        self.assertEqual((told["id"], told["undo"], told["pattern"], told["heard"]),
                         (fix.id, True, "_LIGHTS", "[deleted]"))

    def test_a_skill_that_waits_for_a_yes_goes_and_its_wish_says_so(self):
        skills = self.data / "skills"
        skills.mkdir()
        wishes.add("make my wrist glow like a tiny purple squid")
        wishes.note(wishes.read()[0].key, "Drafted", "the skill squid_glow, waiting for you")
        for name in ("squid_glow", "coin_flip"):
            (skills / f"{name}.py").write_text(_draft.heading(name, DAY) + f"# {self.SAID}\n")
        (skills / ".squid_glow-x1.draft").write_text(self.SAID)
        (skills / "mine.py").write_text("# written by hand, not approved yet\n")
        (self.data / "skills-approved.json").write_text(json.dumps({"coin_flip": "0" * 64}))
        (self.data / "fixes").mkdir()
        (self.data / "fixes" / "told-skills.json").write_text('["squid_glow"]')
        r = forget.reset("brain", journal=False)
        self.assertEqual((r["verdict"], r["left_behind"]), ("gone", []))
        self.assertEqual(sorted(p.name for p in skills.iterdir()), ["coin_flip.py", "mine.py"])
        self.assertFalse((self.data / "fixes" / "told-skills.json").exists())
        self.assertRegex(wishes.path().read_text(), r"Declined \S+: everything Puck had heard and learned was deleted")

    def test_a_file_that_can_t_be_read_or_written_doesn_t_stop_it(self):
        skills = self.data / "skills"
        skills.mkdir()
        self.say(self.after(0), self.SAID)
        wishes.add("make my wrist glow like a tiny purple squid")
        wishes.note(wishes.read()[0].key, "Drafted", "the skill squid_glow, waiting for you")
        for name in ("squid_glow", "torn"):
            (skills / f"{name}.py").write_text(_draft.heading(name, DAY) + f"# {self.SAID}\n")
        text, raw = Path.read_text, Path.read_bytes

        def torn(p, how, *a, **k):
            if p.name == "torn.py":
                raise OSError(5, "Input/output error", str(p))
            return how(p, *a, **k)
        with mock.patch.object(Path, "read_text", lambda p, *a, **k: torn(p, text, *a, **k)), \
                mock.patch.object(Path, "read_bytes", lambda p: torn(p, raw)), \
                mock.patch.object(wishes, "_write", side_effect=OSError(28, "No space left on device")):
            r = forget.reset("brain", journal=False)
        self.assertEqual(self.with_it(), ["skills/torn.py"])
        self.assertEqual([Path(p).name for p in r["checked"]["unreadable"]], ["torn.py"])
        self.assertNotEqual(r["verdict"], "gone", "it can't know that, of a file it couldn't read")
        self.assertTrue(Path(r["file"]).exists())

    def test_but_a_fix_that_can_t_be_read_is_never_deleted_unread(self):
        """It may be one you approved: its copies are the only way to undo it."""
        fix = self.a_fix(1, "shipped")
        real = Path.read_text

        def read_text(p, *a, **k):
            if p.name == "fix.json":
                raise PermissionError(13, "Permission denied", str(p))
            return real(p, *a, **k)
        with mock.patch.object(Path, "read_text", read_text):
            forget.reset("brain", journal=False)
        self.assertEqual(fixes.get(fix.id).state, "shipped")
        self.assertTrue((self.data / "fixes" / fix.id / "before").is_dir())


class AListOfTheirsInTheMemory(Nights):
    """450 lines of their own in memory.md, and one "Remember that ...": the oldest 51 were gone from the file, and Puck
    said only that it would remember."""
    PLASMIDS = [f"pSG{n:03d} is in box {n // 81 + 1}, position {n % 81 + 1}" for n in range(450)]

    def setUp(self):
        super().setUp()
        memory.STATE_DIR.mkdir(parents=True, exist_ok=True)
        memory.file().write_text("# Mine\n\n" + "".join(f"- {p}\n" for p in self.PLASMIDS))

    def test_every_line_of_theirs_stays_and_so_does_what_puck_learned(self):
        new = ["Runs gels at ninety volts", "My pipette tips are in drawer two", "Keeps the begonias on BAP"]
        for fact in new:
            memory.add(fact, DAY, told="tips" in fact)
        self.assertEqual(self.facts(), [*self.PLASMIDS, *new])

    def test_but_what_puck_learns_itself_still_has_an_end(self):
        with mock.patch.object(memory, "MAX_FACTS", 20):
            learned = [f"Moved plate {n} to shelf {n + 1}" for n in range(14)]
            for fact in learned:
                memory.add(fact, DAY)
        self.assertEqual(self.facts(), [*self.PLASMIDS, *learned[-11:]], "ten, and the newest")
        self.assertIn(learned[0], (memory.STATE_DIR / "log.jsonl").read_text(), "the oldest stays in the log")


class SavedByAnOldEditor(Kept):
    """Some editors on Windows still save in its old alphabet, not in UTF-8. Puck adds a line to such a file by writing
    it whole: "10 \ufffdL tips" stood in the to-do list then, the letter gone for good."""
    # (the file, what is in it, and what has Puck write into it)
    THEIRS = (("todo.md", "# To-do\n\n- [ ] Order 10 µL tips (added 2026-12-01)\n", lambda: todo.add("pour plates")),
              ("wishes.md", "# Wishes\n\n- [ ] tell me the µPlate's °C (wished 2026-12-01)\n",
               lambda: wishes.add("water my plants")),
              ("routines.md", "# Routines\n\n- gel time: set a 45 minute timer called 10 µL gel (taught 2026-12-01)\n",
               lambda: routines.teach("lunch time", ["set a 30 minute timer called lunch"])),
              ("memory.md", "# Mine\n\n- The TDZ stock is 5 µM and lives at -20 °C – “the red box”\n",
               lambda: memory.add("My tips are in drawer two", told=True)))

    def test_its_letters_stay_when_puck_adds_a_line(self):
        for name, text, write in self.THEIRS:
            for encoding in ("cp1252", "utf-8"):   # (and a file that is as it should be stays so)
                with self.subTest(name, saved_as=encoding):
                    path = self.notes / name
                    path.write_bytes(text.encode(encoding))
                    write()
                    now = path.read_text(encoding="utf-8")
                    self.assertTrue(now.startswith(text.rstrip("\n")), now)
                    self.assertGreater(len(now), len(text) + 5, "and the line is there")

    def test_a_file_that_is_half_and_half_keeps_both(self):
        """What Puck had added to it before is in UTF-8."""
        (self.notes / "todo.md").write_bytes("# To-do\n\n- [ ] Order 10 µL tips\n".encode("cp1252")
                                             + "- [ ] Pour 25 µM plates at 30 °C\n".encode())
        todo.add("feed the yeast")
        self.assertEqual((self.notes / "todo.md").read_text(encoding="utf-8").splitlines()[2:4],
                         ["- [ ] Order 10 µL tips", "- [ ] Pour 25 µM plates at 30 °C"])

    def test_an_amount_in_a_protocol_or_the_bench_file_is_read_with_its_unit(self):
        path = self.notes / "golden-gate.md"
        path.write_bytes("# Golden Gate\n\n## Steps\n\n### Add 5 µL of BsaI\nHeat to 37 °C.\n".encode("cp1252"))
        step = protocols.load(path).steps[0]
        self.assertEqual((speakable(step.cue), step.text), ("Add 5 microliters of BsaI", "Heat to 37 °C."))
        lab.path().write_bytes("- BsaI comes at 10 U/µL\n".encode("cp1252"))
        self.assertIn("10 U/µL", lab.read())


class TwoThingsThatAreNearlyTheSame(Nights):
    """"Remember that plasmid B is resistant to kanamycin", after plasmid A: "I know that already.", and it was kept
    nowhere."""
    PAIRS = (("Plasmid A is resistant to kanamycin", "Plasmid B is resistant to kanamycin"),
             ("Sample B went into tube 3", "Sample C went into tube 3"),
             ("My TDZ stock is at 5 mM", "My TDZ stock is at 5 µM"),
             ("My TDZ stock is at 5 millimolar", "My TDZ stock is at 5 micromolar"),
             ("My BAP stock is at 2 mg/mL", "My BAP stock is at 2 µg/mL"),
             ("My tobacco plates are LB", "My tobacco plates are MS"),
             ("My favourite plasmid is pHREAC123", "My favourite plasmid is pHREAC124"),
             ("My enzymes are kept at 20 °C", "My enzymes are kept at -20 °C"),
             ("The digest runs for 45 min", "The digest runs for 45 h"))

    def test_each_is_remembered(self):
        for pair in self.PAIRS:
            for told in (True, False):   # (as they said it, or as a night made it of what they said)
                with self.subTest(pair, told=told):
                    self.nothing_learned()
                    self.assertEqual([memory.add(fact, DAY, told=told) for fact in pair], [True, True])
                    self.assertEqual(self.facts(), [*pair])

    def test_and_one_of_them_to_be_forgotten_is_not_the_other(self):
        self.nothing_learned()
        memory.add("Plasmid A is resistant to kanamycin", told=True)
        memory.forget("plasmid A is resistant to kanamycin")
        self.assertTrue(memory.add("Plasmid B is resistant to kanamycin", told=True))
        self.assertEqual(self.facts(), ["Plasmid B is resistant to kanamycin"])

    def test_but_what_says_the_same_is_still_known(self):
        for a, b in (("My TDZ stock is at 5 mM", "my TDZ stock is at 5 millimolar."),
                     ("My enzymes are kept at -20 °C", "My enzymes are kept at minus 20 degrees Celsius"),
                     ("I'm growing plasmid A in tray 4", "I am growing plasmid A in tray 4"),
                     ("The strain is E. coli with plasmid A", "The strain's E coli, with plasmid a."),
                     ("The digest takes 45 min in a warm bath", "The digest takes 45 minutes in the warm bath"),
                     ("Spins the lysate at 13,000 x g", "Spins the lysate at 13,000 times g"),
                     ("The begonias are on a shelf by the window", "The begonias are on the shelf, by the window")):
            for one, other in ((a, b), (b, a)):
                with self.subTest(one, again=other):
                    self.nothing_learned()
                    self.assertEqual([memory.add(one, DAY), memory.add(other, DAY)], [True, False])


if __name__ == "__main__":
    unittest.main()
