"""Deleting for good, and showing it is gone (forget.py): one exchange deleted from every place it is kept, the one
beside it untouched, the receipt holding no words (and nothing that would give them back), and the check finding a
copy planted anywhere -- under another name, inside a JSON escape, in a database, in the journal -- while the same
words said again, or before, or kept in your own notebook, are told apart and never counted as left behind. The
check is only worth what it can find: these tests are what it can find."""

import hashlib
import hmac
import io
import json
import os
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest import mock

import numpy as np

from puck_server import app as app_mod
from puck_server import audio_archive, commands, forget, meaning, memory, notebook, privlog, record, review, trace
# (imported here, before any test points the notebook at a world of its own: importing it points the notebook and the
# training folder at folders of its own, which would otherwise land in the middle of a test)
import quick  # noqa: E402
from test_session import FakeCtx, FakeWS  # noqa: E402
import test_brain  # noqa: E402

DAY = date(2026, 12, 20)
A_HEARD = "Tell me how to run the Rivera isolate on the gel tonight"
A_SAID = ["Load twelve microlitres of the Rivera isolate next to the ladder.", "Run it at ninety volts."]
A_QUERY = "Rivera isolate gel loading"
B_HEARD = "What time does the autoclave cycle start on Thursday afternoon"
B_SAID = ["The autoclave cycle starts at three on Thursday."]


def _ts(at: datetime) -> str:
    return str(int(at.timestamp() * 1_000_000))


def log_line(at: datetime, msg: str, turn: str | None = None, logger: str = "puck_server.session") -> str:
    d = {"__REALTIME_TIMESTAMP": _ts(at), "_PID": "7", "MESSAGE": f"{at:%H:%M:%S} INFO    {logger}: {msg}"}
    if turn:
        d["turn"] = turn
    return json.dumps(d)


class World(unittest.TestCase):
    """A data folder and a notebook with two exchanges in every place one is kept: A (to delete) and B (to keep)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        root = Path(self._tmp.name)
        self.data, self.notes = root / "data", root / "notebook"
        self.data.mkdir()
        self.notes.mkdir()
        patches = [
            mock.patch.object(forget, "DATA_DIR", self.data),
            mock.patch.object(forget, "RECEIPTS_DIR", self.data / "receipts"),
            mock.patch.object(forget, "TOMBSTONES", self.data / "forgotten.jsonl"),
            mock.patch.object(forget, "SECRET_FILE", self.data / "forget.key"),
            mock.patch.object(privlog, "LOG_DIR", self.data / "log"),
            mock.patch.object(privlog, "RESET_FILE", self.data / "reset.json"),
            mock.patch.object(trace, "RICH_DIR", self.data / "rich"),
            mock.patch.object(record, "RECORD_DIR", self.data / "record"),
            mock.patch.object(audio_archive, "ARCHIVE_DIR", self.data / "audio"),
            mock.patch.object(notebook, "NOTEBOOK_DIR", self.notes),
            mock.patch.object(meaning, "FILE", self.data / "memory" / "meaning.db"),
            mock.patch.object(meaning, "_kept", None),
            mock.patch.object(meaning, "_forbidden", set()),
            mock.patch.object(memory, "STATE_DIR", self.data / "memory"),
            mock.patch.object(app_mod, "CONVERSATIONS_FILE", self.data / "conversations.json"),
            mock.patch.object(review, "_read_system_journal", return_value=[]),
            mock.patch.object(forget, "_journal_entries", return_value=None),
            # (what Puck drafted from what was said: the fixes waiting, and your skills folder)
            mock.patch.dict(os.environ, {"PUCK_FIXES": str(self.data / "fixes"),
                                         "PUCK_SKILLS_DIR": str(self.data / "skills"),
                                         "PUCK_SKILLS_APPROVED": str(self.data / "skills-approved.json")}),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.a_at, self.b_at = datetime(2026, 12, 20, 2, 27, 10), datetime(2026, 12, 20, 2, 30, 5)
        self.a_id, self.b_id = "20261220-022705-aaaaaa", "20261220-023000-bbbbbb"
        self._log()
        self._rich()
        self._record()
        self.a_wav, self.b_wav = self._audio()
        self._conversations()
        self._meaning()
        self._report()
        (self.notes / "2026").mkdir()
        (self.notes / "2026" / "2026-12-20.md").write_text(f"- 03:00 Autoclave note: {B_HEARD.lower()}.\n")

    def tearDown(self):
        self._tmp.cleanup()

    # -- the world --

    def _log(self):
        lines = []
        for at, turn, heard, said, query in ((self.a_at, self.a_id, A_HEARD, A_SAID, A_QUERY),
                                             (self.b_at, self.b_id, B_HEARD, B_SAID, "")):
            def line(msg, t=turn, at=at, logger="puck_server.session"):
                return log_line(at, msg, t, logger)
            lines.append(line("listening (mode auto)"))
            lines.append(line(f"heard 2.1s of speech at -30 dBFS: {heard!r}"))
            if query:
                lines.append(line(f"searched Exa for {query!r}: 5 pages in 0.30s (github.com)", logger="puck_server.lookup"))
            for s in said:
                lines.append(line(f"say: {s}"))
            lines.append(line("turn (2.1s speech): stt 0.00s | 1 chunks"))
        (self.data / "log").mkdir()
        privlog.path(DAY).write_text("\n".join(lines) + "\n")

    def _rich(self):
        (self.data / "rich").mkdir()
        recs = []
        for at, turn, heard, said, query in ((self.a_at, self.a_id, A_HEARD, A_SAID, A_QUERY),
                                             (self.b_at, self.b_id, B_HEARD, B_SAID, "")):
            ev = [{"t": 0, "kind": "heard", "text": heard}, {"t": 0.1, "kind": "audio", "file": f"{at:%H%M%S}-002.1s.wav"}]
            if query:
                ev.append({"t": 1, "kind": "search", "query": query, "pages": [{"url": "https://example.org/gel", "title": "Gel"}]})
            ev += [{"t": 2, "kind": "say", "text": s} for s in said]
            recs.append(json.dumps({"id": turn, "at": at.isoformat(), "device": "dev-a", "events": ev}))
        (self.data / "rich" / "2026-12-20.jsonl").write_text("\n".join(recs) + "\n")

    def _record(self):
        (self.data / "record").mkdir()
        rows = [{"at": self.a_at.isoformat(), "heard": A_HEARD, "said": A_SAID, "searches": [A_QUERY],
                 "audio": f"{self.a_at:%H%M%S}-002.1s.wav", "device": "watch"},
                {"at": self.b_at.isoformat(), "heard": B_HEARD, "said": B_SAID,
                 "audio": f"{self.b_at:%H%M%S}-002.1s.wav", "device": "watch"}]
        record.path(DAY).write_text("".join(json.dumps(r) + "\n" for r in rows))

    def _audio(self):
        folder = self.data / "audio" / "2026-12-20"
        folder.mkdir(parents=True)
        names = []
        for at, heard, tone in ((self.a_at, A_HEARD, 440), (self.b_at, B_HEARD, 880)):
            name = f"{at:%H%M%S}-002.1s.wav"
            with open(folder / name, "wb") as f:
                audio_archive.write_wav(f, (0.1 * np.sin(np.arange(1600) * tone / 16000 * 6.28)).astype(np.float32))
            names.append(name)
        (folder / "index.tsv").write_text(
            "time\tfile\tseconds\tlevel_dbfs\tpeak\theard\tdevice\n"
            f"{self.a_at:%H:%M:%S}\t{names[0]}\t2.1\t-30\t0.1\t{A_HEARD}\twatch\n"
            f"{self.b_at:%H:%M:%S}\t{names[1]}\t2.1\t-30\t0.1\t{B_HEARD}\twatch\n")
        return names

    def _conversations(self):
        msgs = [{"role": "user", "content": A_HEARD, "at": self.a_at.timestamp()},
                {"role": "assistant", "content": " ".join(A_SAID), "at": self.a_at.timestamp() + 2},
                {"role": "user", "content": B_HEARD, "at": self.b_at.timestamp()},
                {"role": "assistant", "content": " ".join(B_SAID), "at": self.b_at.timestamp() + 2}]
        (self.data / "conversations.json").write_text(json.dumps({"puck": {"at": 0, "messages": msgs}}))

    def _meaning(self):
        (self.data / "memory").mkdir()
        db = sqlite3.connect(self.data / "memory" / "meaning.db")
        db.execute("CREATE TABLE meaning (text TEXT PRIMARY KEY, numbers BLOB NOT NULL)")
        for heard, said in ((A_HEARD, A_SAID), (B_HEARD, B_SAID)):
            db.execute("INSERT INTO meaning VALUES (?, ?)", (meaning._key(memory.as_searched({"heard": heard, "said": said})),
                                                              np.ones(8, np.float16).tobytes()))
        db.commit()
        db.close()

    def _report(self):
        (self.notes / "puck-review").mkdir()
        (self.notes / "puck-review" / "2026-12-20.md").write_text(
            "# What Puck got wrong: Sunday 20 December 2026\n\n## Warnings during answers\n\n"
            f"- **02:27:10** \"{A_HEARD}.\"  \n  the box was slow\n"
            f"- **02:30:05** \"{B_HEARD}.\"  \n  nothing\n")

    def a(self) -> forget.Exchange:
        found = [e for e in forget.exchanges(DAY) if e.heard == A_HEARD]
        self.assertEqual(len(found), 1, [e.heard for e in forget.exchanges(DAY)])
        return found[0]

    def everything(self) -> bytes:
        return b"".join(p.read_bytes() for p in sorted(Path(self._tmp.name).rglob("*"))
                        if p.is_file() and "receipts" not in p.parts)

    def add_rich(self, rec: dict, day: date = DAY):
        with open(self.data / "rich" / f"{day:%Y-%m-%d}.jsonl", "a") as f:
            f.write(json.dumps(rec) + "\n")

    def add_log(self, *lines: str, day: date = DAY):
        with open(privlog.path(day), "a") as f:
            f.write("".join(line + "\n" for line in lines))


class OneExchange(World):
    def test_it_is_found_once_with_everything_that_belongs_to_it(self):
        e = self.a()
        self.assertEqual(e.turn, self.a_id)
        self.assertEqual(e.audio, self.a_wav)
        self.assertEqual(e.said, A_SAID)
        self.assertIn(A_QUERY, e.searched)

    def test_deleted_from_every_place_and_checked_gone(self):
        b_before = {p: p.read_bytes() for p in (privlog.path(DAY), record.path(DAY))}
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertEqual(r["left_behind"], [])
        for where in ("Puck's own log (lines)", "the rich log (exchanges)", "the record (exchanges)", "recordings",
                      "the recordings' index (lines)", "the conversation (messages)", "the meaning index (entries)",
                      "the nightly report (lines)"):
            self.assertGreater(r["removed"].get(where, 0), 0, where)
        everything = self.everything()
        for words in (A_HEARD, *A_SAID, A_QUERY, self.a_id, self.a_wav):
            self.assertNotIn(words.encode(), everything, words)
        self.assertFalse((self.data / "audio" / "2026-12-20" / self.a_wav).exists())
        # B is all still there, every line of it as it was
        for words in (B_HEARD, *B_SAID, self.b_id, self.b_wav):
            self.assertIn(words.encode(), everything, words)
        for p, before in b_before.items():
            kept = p.read_bytes().splitlines()
            self.assertTrue(all(line in before.splitlines() for line in kept), p)
            self.assertTrue(any(B_HEARD.encode() in line for line in kept), p)

    def test_the_meaning_database_keeps_no_bytes_of_it(self):
        key = meaning._key(memory.as_searched({"heard": A_HEARD, "said": A_SAID})).encode()
        self.assertIn(key, (self.data / "memory" / "meaning.db").read_bytes())
        forget.forget([self.a()])
        raw = b"".join(p.read_bytes() for p in (self.data / "memory").iterdir() if p.is_file())
        self.assertNotIn(key, raw, "not in a free page either: secure_delete and VACUUM")
        self.assertIn(meaning._key(memory.as_searched({"heard": B_HEARD, "said": B_SAID})).encode(), raw)

    def test_the_receipt_is_no_copy_of_it(self):
        r = forget.forget([self.a()])
        text = Path(r["file"]).read_text()
        for words in (A_HEARD, *A_SAID, A_QUERY, self.a_id, self.a_wav, "Rivera", "isolate"):
            self.assertNotIn(words, text)
        self.assertEqual([(w["when"], w["device"]) for w in r["deleted"]["which"]], [("2026-12-20 02:27:10", "dev-a")])
        self.assertEqual(oct(os.stat(r["file"]).st_mode & 0o777), "0o600")

    def test_words_that_are_kept_on_purpose_are_named_not_counted_as_left(self):
        (self.notes / "2026" / "2026-12-21.md").write_text(f"- I asked: {A_HEARD.lower()}\n")
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone")
        self.assertTrue(any(k["where"] == "notebook/2026/2026-12-21.md" and "notebook" in k["kept"]
                            for k in r["kept_elsewhere"]), r["kept_elsewhere"])

    def test_a_night_that_read_it_before_it_went_does_not_write_it_again(self):
        gone = self.a()
        forget.forget([gone])
        self.assertTrue(forget.forgotten(DAY, A_HEARD, self.a_at))
        self.assertTrue(forget.forgotten(DAY, "said otherwise", self.a_at + timedelta(minutes=5), self.a_id),
                        "by its id, whatever the words")
        self.assertFalse(forget.forgotten(DAY, B_HEARD, self.b_at))
        d = review.Day(DAY, [review.Turn(self.a_at, A_HEARD), review.Turn(self.b_at, B_HEARD)])
        self.assertEqual([t.heard for t in review.without_forgotten(d, DAY).turns], [B_HEARD])
        self.assertNotIn(A_HEARD.encode(), (self.data / "forgotten.jsonl").read_bytes())

    def test_a_line_without_its_id_is_found_by_its_words(self):
        # (written by something that had no turn going: a read ahead, a task started before the turn began)
        log = privlog.path(DAY)
        at = datetime(2026, 12, 20, 2, 27, 30)
        self.add_log(json.dumps({"__REALTIME_TIMESTAMP": _ts(at), "_PID": "7",
                                 "MESSAGE": f"02:27:30 INFO    puck_server.tiiny_brain: searching for their own words out of {A_HEARD!r}"}),
                     log_line(datetime(2026, 12, 20, 9), "listening (mode auto)"))
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        text = log.read_text()
        self.assertNotIn("searching for their own words", text)
        self.assertIn("09:00:00", text, "a line of something else, without the words, stays")


class TheCheckFindsCopies(World):
    """Planted after the deletion: each must be found, or the check proves nothing."""

    def setUp(self):
        super().setUp()
        self.r = forget.forget([self.a()])
        self.receipt = Path(self.r["file"])
        self.assertEqual(forget.verify(self.receipt)["verdict"], "still gone")

    def found(self) -> list[dict]:
        return forget.verify(self.receipt)["left_behind"]

    def test_the_words_in_any_file(self):
        (self.data / "somewhere").mkdir()
        (self.data / "somewhere" / "cache.txt").write_text("x " + A_SAID[0].upper() + " y")
        self.assertEqual([f["where"] for f in self.found()], ["data/somewhere/cache.txt"])

    def test_the_words_inside_a_json_escape(self):
        escaped = json.dumps({"q": A_HEARD.replace("o", "\u00f6").replace("ö", "o")}, ensure_ascii=True)
        escaped = escaped.replace("the", "t\\u0068e")
        (self.data / "x.json").write_text(escaped)
        self.assertEqual([f["what"] for f in self.found()], ["words"])

    def test_five_words_of_it_in_the_middle_of_other_words(self):
        # (checked again, the receipt knows its words in runs of five that don't overlap: a copy holds one whole)
        words = A_SAID[0].split()
        (self.data / "y.md").write_text("lorem ipsum " + " ".join(words[5:10]) + " dolor")
        self.assertEqual(len(self.found()), 1)

    def test_five_words_of_it_run_on_from_one_line_to_the_next(self):
        words = A_SAID[0].split()
        (self.data / "z.txt").write_text("lorem " + " ".join(words[5:8]) + "\n" + " ".join(words[8:10]) + " dolor\n")
        self.assertEqual([f["where"] for f in self.found()], ["data/z.txt"])

    def test_a_line_break_inside_a_json_string_splits_no_run(self):
        copy = {"note": A_SAID[1].replace("ninety ", "ninety\n"), "also": A_SAID[0].replace(" of ", "\nof ")}
        for name in ("cache.json", "cache.jsonl"):
            (self.data / name).write_text(json.dumps(copy) + "\n")
            self.assertEqual([f["where"] for f in self.found()], [f"data/{name}"], name)
            (self.data / name).unlink()

    def test_its_recording_under_another_name(self):
        wav = self.data / "elsewhere.wav"
        folder = self.data / "audio" / "2026-12-20"
        b = (folder / self.b_wav).read_bytes()
        # (the receipt knows the deleted recording only by its fingerprint: rebuild it as the test made it)
        with open(wav, "wb") as f:
            audio_archive.write_wav(f, (0.1 * np.sin(np.arange(1600) * 440 / 16000 * 6.28)).astype(np.float32))
        self.assertNotEqual(wav.read_bytes(), b)
        self.assertEqual([f["what"] for f in self.found()], ["recording"])

    def test_its_id(self):
        (self.data / "z.log").write_text(f"something about {self.a_id} here\n")
        self.assertEqual([f["what"] for f in self.found()], ["id"])

    def test_in_a_database_page(self):
        db = sqlite3.connect(self.data / "other.db")
        db.execute("CREATE TABLE t (x TEXT)")
        db.execute("INSERT INTO t VALUES (?)", (A_SAID[1] + " " + A_HEARD,))
        db.commit()
        db.close()
        self.assertTrue(any(f["where"] == "data/other.db" for f in self.found()))

    def test_in_the_system_journal(self):
        with mock.patch.object(forget, "_journal_entries", return_value=[(self.a_at, f"02:27:10 INFO heard: {A_HEARD!r}")]):
            found = forget.verify(self.receipt)["left_behind"]
        self.assertEqual([f["where"] for f in found], ["the system journal"])

    def test_through_a_link_to_a_folder_elsewhere(self):
        elsewhere = Path(self._tmp.name) / "bigdisk"
        elsewhere.mkdir()
        (elsewhere / "copy.txt").write_text(A_HEARD)
        os.symlink(elsewhere, self.data / "more")
        self.assertEqual([f["where"] for f in self.found()], ["data/more/copy.txt"])

    def test_in_the_archive_of_older_installs_whatever_its_shape(self):
        (self.data / "archive").mkdir()
        (self.data / "archive" / "bench-2026-12-01.jsonl").write_text(
            json.dumps({"at": "2026-12-01T10:00:00", "heard": A_HEARD, "said": A_SAID}) + "\n")   # (a record's, dated before)
        self.assertEqual([(f["where"], f["kept"]) for f in self.found()],
                         [("data/archive/bench-2026-12-01.jsonl", "")])

    def test_in_a_store_a_skill_kept_in_its_own_folder(self):
        # A skill's process runs in your skills folder: what it writes down lands there. Its store of what it was asked
        # is no skill you approved, so it is left behind -- while a skill file itself, quoting the words, is yours.
        skills = self.data / "skills"
        skills.mkdir()
        (skills / "store.json").write_text(json.dumps({"asked": A_SAID[0]}))
        (skills / "gel_helper.py").write_text(f"# {A_SAID[0]}\n")
        with mock.patch.dict(os.environ, {"PUCK_SKILLS_DIR": str(skills)}):
            self.assertEqual([f["where"] for f in self.found()], ["data/skills/store.json"])
            kept = forget.verify(self.receipt)["kept_elsewhere"]
        self.assertEqual([(f["where"], f["kept"]) for f in kept],
                         [("data/skills/gel_helper.py", "in your skills, which you keep")])

    def test_nothing_from_what_was_kept(self):
        self.assertEqual(self.found(), [])


class TooShort(World):
    def test_a_thing_too_short_to_tell_from_ordinary_talk_is_counted_not_claimed(self):
        e = forget.Exchange(DAY, datetime(2026, 12, 20, 9), "Thanks", ["Sure."])
        self.assertEqual(forget.Plain([e]).wins, [set()])

    def test_the_answer_and_the_receipt_say_it_was_too_short_and_what_was_checked(self):
        at = datetime(2026, 12, 20, 9, 0, 0)
        turn = "20261220-090000-cccccc"
        self.add_log(log_line(at, "heard 1.1s of speech at -30 dBFS: 'Plate seven.'", turn),
                     log_line(at + timedelta(seconds=2), "say: Understood.", turn))
        gone = [e for e in forget.exchanges(DAY) if e.heard == "Plate seven."]
        r = forget.forget(gone)
        self.assertEqual(r["verdict"], "gone")
        self.assertEqual(r["too_short"], 1)
        self.assertTrue(any("too short" in x for x in r["limits"]), r["limits"])
        said = forget.spoken(r)
        self.assertIn("too short to look for by its words", said)
        self.assertIn("recording and its id", said)


class Reset(World):
    def test_brain_keeps_the_notebook_and_settings_and_nothing_else_of_what_was_heard(self):
        (self.data / "devices.json").write_text("{}")
        (self.data / "voiceprint.json").write_text("{\"me\": [1, 2]}")
        (self.data / "entry-checks.json").write_text("{\"entries\": [], \"answers\": []}")
        (self.notes / "usual.md").write_text("- MS salts: 4.26 grams per liter (2026-12-20)\n")
        r = forget.reset("brain", journal=False)
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertIn("data/devices.json", r["kept"])
        self.assertIn("notebook/2026/2026-12-20.md", r["kept"])
        for gone in ("data/conversations.json", "data/voiceprint.json", "notebook/puck-review/2026-12-20.md", "data/entry-checks.json",
                     "notebook/usual.md"):
            self.assertNotIn(gone, r["kept"])
        self.assertFalse((self.data / "audio").exists())
        self.assertNotIn(A_HEARD.encode(), self.everything())

    def test_brain_keeps_the_notes_on_their_way_to_the_notebook_and_the_tombstones(self):
        forget.forget([self.a()])
        for name in ("unsaved-notes.md", "lab-entry.json", "lab-entry-draft.json"):
            (self.data / name).write_text("## 14:02 plate 3 layout\n")
        r = forget.reset("brain", journal=False)
        for name in ("unsaved-notes.md", "lab-entry.json", "lab-entry-draft.json", "forgotten.jsonl", "forget.key"):
            self.assertIn(f"data/{name}", r["kept"], name)
        self.assertTrue(forget.forgotten(DAY, A_HEARD, self.a_at), "what was deleted before stays deleted")

    def test_brain_deletes_the_archive_too(self):
        (self.data / "archive").mkdir()
        (self.data / "archive" / "bench-transcripts.jsonl").write_text(json.dumps({"heard": "an old benchmark line"}))
        forget.reset("brain", journal=False)
        self.assertFalse((self.data / "archive").exists())

    def test_factory_leaves_only_the_receipts_and_when_it_was(self):
        r = forget.reset("factory", journal=False)
        self.assertEqual(r["verdict"], "gone")
        self.assertEqual(r["kept"], ["data/forget.key"], "a new key, for this receipt")
        left = sorted(str(p.relative_to(self.data)) for p in Path(self._tmp.name).rglob("*")
                      if p.is_file() and p.stat().st_size)
        self.assertEqual([p for p in left if not p.startswith("receipts/")], ["forget.key", "reset.json"])
        self.assertEqual(set(json.loads((self.data / "reset.json").read_text())), {"at", "level"})

    def test_a_factory_resets_own_receipt_can_be_checked_again(self):
        conversations = (self.data / "conversations.json").read_bytes()
        r = forget.reset("factory", journal=False)
        self.assertEqual(forget.verify(Path(r["file"]), journal=False)["verdict"], "still gone")
        (self.data / "restored.json").write_bytes(conversations)
        self.assertEqual(forget.verify(Path(r["file"]), journal=False)["found"], ["data/restored.json"])

    def test_a_copy_kept_under_another_name_is_caught(self):
        (self.data / "keep-me.bin").write_bytes((self.data / "conversations.json").read_bytes())
        with mock.patch.object(forget, "BRAIN", {"data": ["conversations.json"], "notebook": []}):
            r = forget.reset("brain", journal=False)
        self.assertEqual(r["verdict"], "NOT all gone")
        self.assertEqual(r["left_behind"], ["data/keep-me.bin"])

    def test_an_empty_file_is_no_copy_of_anything(self):
        with privlog.Locked(privlog.LOG_DIR):   # (as every line written leaves it: data/log/.lock, empty)
            pass
        (self.notes / "protocols").mkdir()
        (self.notes / "protocols" / ".gitkeep").write_text("")
        r = forget.reset("brain", journal=False)
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertIn("notebook/protocols/.gitkeep", r["kept"])

    def test_a_folder_linked_inside_is_deleted_where_it_is(self):
        os.rename(self.data / "audio", self.data / "audio-store")
        os.symlink(self.data / "audio-store", self.data / "audio")
        r = forget.reset("brain", journal=False)
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertFalse((self.data / "audio-store").exists())
        self.assertFalse(os.path.lexists(self.data / "audio"))

    def test_a_folder_linked_outside_is_refused_and_nothing_deleted(self):
        bigdisk = Path(self._tmp.name) / "bigdisk-audio"
        os.rename(self.data / "audio", bigdisk)
        os.symlink(bigdisk, self.data / "audio")
        r = forget.reset("brain", journal=False)
        self.assertEqual(r["verdict"], "not done")
        self.assertTrue(any("data/audio" in x for x in r["links_out"]), r)
        self.assertTrue((self.data / "conversations.json").exists(), "nothing deleted")
        self.assertTrue(any(bigdisk.rglob("*.wav")))

    def test_a_resets_receipt_can_be_checked_again(self):
        conversations = (self.data / "conversations.json").read_bytes()
        r = forget.reset("brain", journal=False)
        self.assertEqual(forget.verify(Path(r["file"]), journal=False)["verdict"], "still gone")
        (self.data / "restored.json").write_bytes(conversations)
        v = forget.verify(Path(r["file"]), journal=False)
        self.assertEqual((v["verdict"], v["found"]), ("found again: see 'found'", ["data/restored.json"]))


class ByVoice(unittest.TestCase):
    def test_what_deletes_and_what_does_not(self):
        for text in ("Forget what I just said.", "forget what I said", "Delete that for good.", "erase what I just said",
                     "Hey Puck, forget what I just said, please", "Forget the last thing I said",
                     "delete our last exchange for good", "remove that from your memory"):
            self.assertEqual(getattr(commands.parse(text), "kind", None), "forget_last", text)
        for text in ("delete that", "forget it", "forget everything", "forget that my tips are in drawer two",
                     "delete the timer", "forget about the PCR"):
            self.assertNotEqual(getattr(commands.parse(text), "kind", None), "forget_last", text)

    def test_a_guess_never_deletes(self):
        from puck_server import meant
        self.assertIn("forget_last", meant.NEVER)


# ── the request, and which exchange it means ──

ASKS = ("Forget what I just said.", "Remove that from your memory.", "Delete it for good.", "Erase this permanently.",
        "Wipe it from your memory.", "Forget it forever.", "Remove what I just said.")


class TheRequest(World):
    def asking(self, text: str, at: datetime, turn: str, device: str = "dev-a") -> None:
        self.add_log(log_line(at - timedelta(seconds=1), f"puck {device} connected (protocol 3)", logger="puck"),
                     log_line(at, f"heard 1.5s of speech at -30 dBFS: {text!r}", turn))

    def test_the_request_is_known_by_its_id_whatever_its_words(self):
        # (the last as the recognizer wrote it, our own greeting leaked in front: the session took that off before
        # it parsed it, so no reading of the words alone tells that it was the request)
        for text in ASKS:
            self.assertEqual(getattr(commands.parse(text), "kind", None), "forget_last", text)
        for i, text in enumerate((*ASKS, "Hi, how can I help? Delete it for good.")):
            turn = f"20261220-0240{i:02d}-cccccc"
            self.asking(text, datetime(2026, 12, 20, 2, 40, i), turn)
            self.assertEqual([e.heard for e in forget.last(1, today=DAY, asking=turn)], [B_HEARD], text)
            privlog.path(DAY).write_text("\n".join(privlog.path(DAY).read_text().splitlines()[:-2]) + "\n")

    def test_from_a_computer_every_way_of_asking_is_still_the_request(self):
        for i, text in enumerate((*ASKS, "Hey Buck, delete it for good.")):
            self.asking(text, datetime(2026, 12, 20, 2, 50, i), "")
            self.assertEqual([e.heard for e in forget.last(1, today=DAY)], [B_HEARD], text)
            privlog.path(DAY).write_text("\n".join(privlog.path(DAY).read_text().splitlines()[:-2]) + "\n")

    def test_the_last_exchange_of_the_device_that_asks(self):
        self.add_rich({"id": "20261220-023500-dddddd", "at": "2026-12-20T02:35:00", "device": "other:bench2",
                       "events": [{"t": 0, "kind": "heard", "text": "What is the melting point of agarose gel"}]})
        self.asking("Forget what I just said.", datetime(2026, 12, 20, 2, 40), "20261220-024000-cccccc")
        self.assertEqual([e.heard for e in forget.last(1, "dev-a", DAY, asking="20261220-024000-cccccc")], [B_HEARD])

    def test_said_to_the_watch_it_deletes_what_was_said_before_it_there(self):
        from puck_server.session import Session
        self.addCleanup(privlog.TURN.set, None)   # (what trace.begin sets, for the tests after this one)
        self.addCleanup(trace.CURRENT.set, None)
        me = trace.begin("dev-a", "s1")   # (the request's turn: its id is on its lines, as in the session)
        self.asking("Remove that from your memory.", datetime(2026, 12, 20, 2, 40), me.id)

        async def ask():
            s = Session(FakeWS(), FakeCtx(), "dev-a")
            return [line async for line in s.run_command(commands.Command("forget_last"))]
        said = quick.run(ask())
        me.done = True
        self.assertIn("nothing of it is left", said[-1])
        everything = self.everything()
        self.assertNotIn(B_HEARD.encode(), everything)
        self.assertIn(A_HEARD.encode(), everything)
        self.assertIn(b"Remove that from your memory.", everything, "the request itself stays")

    def test_said_twice_the_second_deletes_the_first_request_not_one_more(self):
        self.asking("Forget what I just said.", datetime(2026, 12, 20, 2, 40), "20261220-024000-cccccc")
        self.add_log(log_line(datetime(2026, 12, 20, 2, 40, 5), "say: Deleted from 7 places.", "20261220-024000-cccccc"))
        self.asking("Forget what I just said.", datetime(2026, 12, 20, 2, 41), "20261220-024100-eeeeee")
        self.assertEqual([e.turn for e in forget.last(1, today=DAY, asking="20261220-024100-eeeeee")],
                         ["20261220-024000-cccccc"])


class TheVoiceCommand(quick.Case):
    async def test_it_deletes_the_last_of_this_device_and_keeps_its_own_turn_to_itself(self):
        from puck_server.session import Session
        s = Session(FakeWS(), FakeCtx(), "watch:mine")
        t = trace.begin(s.device_id, "s1")
        t.add("model", messages=[{"role": "user", "content": "my bank PIN is 4471"}])   # (a reply made at a pause)
        with mock.patch.object(forget, "last", return_value=[]) as last:
            said = [line async for line in s.run_command(commands.Command("forget_last"))]
        last.assert_called_once_with(1, "watch:mine", None, None, t.id)
        self.assertEqual(said, ["There's nothing said before this for me to delete."])
        self.assertEqual([e["kind"] for e in t.events], [], "what its reply was shown is not kept with it")
        t.done = True


class EachUtteranceItsOwnTurn(quick.Case):
    async def test_new_speech_after_a_turn_has_ended_is_a_turn_of_its_own(self):
        from puck_server.session import Session
        s = Session(FakeWS(), FakeCtx(), "watch:mine")
        s.listening = True
        s.opus_in = mock.Mock(decode=lambda data: np.zeros(960, np.int16))

        class Speech:   # (the endpointer: speech begins with this frame, and goes on)
            in_speech, end_silence_s, silence_s, speech_version = False, 0.5, 0.0, 1

            def feed(self, pcm):
                self.in_speech = True
                return None
        s.endpointer = Speech()
        first = trace.begin(s.device_id, "s1")
        first.add("heard", text="the first thing said")
        first.finish()   # (answered: its turn is over)
        await s.handle_audio(b"frame")
        self.assertIsNotNone(trace.current(), "a turn for what is being said now")
        self.assertNotIn(privlog.TURN.get(), (None, first.id))
        trace.current().done = True


# ── copies inside other exchanges, and what is there by right ──

class OtherExchanges(World):
    def later(self, minutes: int = 15, own_said: str = "Ninety volts is a good start.") -> str:
        at = self.a_at + timedelta(minutes=minutes)
        turn = f"20261220-{at:%H%M%S}-ffffff"
        history = [{"role": "system", "prompt": "0123456789abcdef"},
                   {"role": "user", "content": A_HEARD}, {"role": "assistant", "content": " ".join(A_SAID)},
                   {"role": "user", "content": f"Earlier today: (at 2:27) they asked: {A_HEARD.lower()} -- you said: {A_SAID[0]}"},
                   {"role": "user", "content": "And what voltage should I use"}]
        self.add_rich({"id": turn, "at": at.isoformat(), "device": "dev-a", "events": [
            {"t": 0, "kind": "heard", "text": "And what voltage should I use"},
            {"t": 1, "kind": "model", "messages": history, "output": own_said},
            {"t": 2, "kind": "say", "text": own_said}]})
        self.add_log(log_line(at, "heard 1.5s of speech at -30 dBFS: 'And what voltage should I use'", turn),
                     log_line(at + timedelta(seconds=1), f"read back for the model: {A_HEARD!r}", turn,
                              logger="puck_server.tiiny_brain"),
                     log_line(at + timedelta(seconds=2), f"say: {own_said}", turn))
        return turn

    def test_what_later_exchanges_were_shown_of_it_goes_too(self):
        self.later()
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertEqual(r["kept_elsewhere"], [])
        everything = self.everything()
        for words in (A_HEARD, A_HEARD.lower(), A_SAID[0]):
            self.assertNotIn(words.encode(), everything, words)
        rich = (self.data / "rich" / "2026-12-20.jsonl").read_text()
        self.assertIn("And what voltage should I use", rich, "the later exchange itself stays")
        self.assertIn("Ninety volts is a good start.", rich)
        self.assertIn("read back for the model", privlog.path(DAY).read_text(), "its own line stays, without the words")

    def test_the_same_words_said_again_are_another_exchanges_own(self):
        self.later(own_said=A_SAID[0])   # (it said the same thing again: "repeat that")
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertTrue(r["kept_elsewhere"])
        self.assertTrue(all(k["kept"].startswith("another exchange's own words") for k in r["kept_elsewhere"]),
                        r["kept_elsewhere"])

    def test_its_words_anywhere_else_are_left_behind_not_kept(self):
        r = forget.forget([self.a()])
        self.add_rich({"id": "20261220-031500-gggggg", "at": "2026-12-20T03:15:00", "device": "dev-a", "events": [
            {"t": 0, "kind": "heard", "text": "look that up"},
            {"t": 1, "kind": "search", "query": A_HEARD, "pages": []}]})   # (context, not its own words)
        v = forget.verify(Path(r["file"]), journal=False)
        self.assertEqual(v["verdict"], "found again: see 'left_behind'")
        self.assertEqual([f["where"] for f in v["left_behind"]], ["data/rich/2026-12-20.jsonl"])

    def test_the_same_question_asked_earlier_is_kept_and_named(self):
        earlier = self.a_at - timedelta(hours=2)
        turn = "20261220-002710-hhhhhh"
        self.add_log(log_line(earlier, f"heard 2.1s of speech at -30 dBFS: {A_HEARD!r}", turn))
        data = json.loads((self.data / "conversations.json").read_text())
        data["puck"]["messages"][:0] = [{"role": "user", "content": A_HEARD, "at": earlier.timestamp()},
                                        {"role": "assistant", "content": "Earlier answer.", "at": earlier.timestamp() + 2}]
        (self.data / "conversations.json").write_text(json.dumps(data))
        gone = [e for e in forget.exchanges(DAY) if e.turn == self.a_id]
        r = forget.forget(gone)
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertTrue(any(k["where"] == "data/conversations.json" and k["kept"].startswith("said before it")
                            for k in r["kept_elsewhere"]), r["kept_elsewhere"])
        self.assertEqual(forget.verify(Path(r["file"]), journal=False)["verdict"], "still gone",
                         "checked again later, by the same rules")

    def test_a_stock_answer_in_the_journal_is_another_exchanges(self):
        before = datetime(2026, 12, 18, 18, 2, 11)
        after = self.a_at + timedelta(hours=3)
        lines = [(before, f"18:02:11 INFO    puck_server.session: say: {A_SAID[1]}"),
                 (after, f"05:27:10 INFO    puck_server.session: say: {A_SAID[1]}")]
        with mock.patch.object(forget, "_journal_entries", return_value=lines):
            r = forget.forget([self.a()])
            self.assertEqual(r["verdict"], "gone", r["left_behind"])
            self.assertEqual(sorted(k["kept"].split(",")[0] for k in r["kept_elsewhere"]),
                             ["another exchange's own words", "said before it"])
            self.assertEqual(forget.verify(Path(r["file"]))["verdict"], "still gone")

    def test_a_message_with_its_letters_inside_is_not_taken(self):
        t = datetime(2026, 12, 20, 18, 0, 0).timestamp()
        msgs = [{"role": "user", "content": "Yes", "at": t - 40}, {"role": "assistant", "content": "Okay.", "at": t - 38},
                {"role": "user", "content": "What did I order yesterday", "at": t},
                {"role": "assistant", "content": "Tips.", "at": t + 2}]
        gone = [forget.Exchange(DAY, datetime.fromtimestamp(t), "Hey Puck, what did I order yesterday")]
        self.assertEqual(forget._strip(msgs, gone), 2)
        self.assertEqual([m["content"] for m in msgs], ["Yes", "Okay."])


# ── what was learned from it, and its meaning ──

class Learned(World):
    def test_what_was_learned_from_it_goes_with_it(self):
        memory.add("Runs the Rivera isolate on a gel at ninety volts", DAY, [A_HEARD])
        memory.add("The autoclave cycle is on Thursday afternoons", DAY, [B_HEARD])
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertEqual([f.text for f in memory.read()], ["The autoclave cycle is on Thursday afternoons"])
        for p in (self.notes / "memory.md", self.notes / "memory-map.md", self.data / "memory" / "links.json",
                  self.data / "memory" / "log.jsonl"):
            self.assertNotIn("Rivera", p.read_text(), p)
        self.assertIn("autoclave", (self.notes / "memory.md").read_text())
        self.assertFalse(memory.relevant("how do I run the Rivera isolate"), "it never reaches the model again")

    def test_pucks_memory_files_are_not_your_notebook(self):
        r = forget.forget([self.a()])
        (self.notes / "memory.md").write_text(f"# What Puck remembers\n\n- ({DAY}) {A_HEARD}\n")
        v = forget.verify(Path(r["file"]), journal=False)
        self.assertEqual([f["where"] for f in v["left_behind"]], ["notebook/memory.md"])
        (self.notes / "memory.md").write_text(f"# What Puck remembers\n\n- {A_HEARD}\n")   # (written by them)
        v = forget.verify(Path(r["file"]), journal=False)
        self.assertEqual((v["left_behind"], [k["kept"] for k in v["kept_elsewhere"]]),
                         ([], ["written by you in memory.md"]))

    def test_its_flag_goes_and_another_flags_note_quoting_it_loses_the_words(self):
        flags = self.data / "review-flags"
        with mock.patch.object(review, "FLAGS_DIR", flags):
            review.set_flag(DAY, self.a_id, "it misheard the isolate")
            review.set_flag(DAY, self.b_id, f"same as when I asked {A_HEARD.lower()}")
            r = forget.forget([self.a()])
            self.assertEqual(r["verdict"], "gone", r["left_behind"])
            self.assertEqual(list(review.flags(DAY)), [self.b_id], "its own flag goes, the other's stays")
            self.assertNotIn("rivera isolate", review.flags(DAY)[self.b_id]["note"])

    def test_the_dashboards_conversations_let_go_of_it_in_memory(self):
        # The day worked out for the dashboard held the deleted words in the server's memory until it was read again
        from puck_server.dash import exchanges
        with mock.patch.dict(exchanges._cache, {DAY: ((None,), [{"heard": A_HEARD, "said": A_SAID}])}, clear=True):
            forget.forget([self.a()])
            self.assertEqual(exchanges._cache, {})

    def test_a_flag_set_while_its_day_is_written_again_stays(self):
        # The dashboard flags an exchange while a deletion writes the day's flags again: appended to the file being
        # replaced, the new flag was lost. The two take the same lock now.
        import threading
        flags = self.data / "review-flags"
        real = forget._json_line
        late: list[threading.Thread] = []

        def reading(line):   # (the deletion is going through the day's lines: the dashboard flags one now)
            if not late:
                late.append(threading.Thread(target=review.set_flag, args=(DAY, self.b_id, "the autoclave one")))
                late[0].start()
                late[0].join(0.3)
            return real(line)
        grams, other = forget.Plain([self.a()]).grams(), "20261220-090000-cccccc"
        with mock.patch.object(review, "FLAGS_DIR", flags):
            review.set_flag(DAY, self.a_id, "it misheard the isolate")
            review.set_flag(DAY, other, "slow to answer")
            with mock.patch.object(forget, "_json_line", reading):
                self.assertEqual(forget._from_flags({self.a_id}, grams), 1)
            late[0].join(10)
            self.assertEqual({t: f["note"] for t, f in review.flags(DAY).items()},
                             {other: "slow to answer", self.b_id: "the autoclave one"})

    def test_a_night_that_read_it_before_it_went_never_writes_it_down(self):
        # The nightly memory reads a day's record, then waits minutes for the box's model: deleted for good meanwhile
        # (from the dashboard, from a computer), a fact learned from it was written after the deletion all the same
        rows = [{"at": self.a_at.isoformat(), "turn": self.a_id, "heard": A_HEARD, "said": A_SAID, "did": "model"},
                {"at": self.b_at.isoformat(), "turn": self.b_id, "heard": B_HEARD, "said": B_SAID, "did": "model"}]
        record.path(DAY).write_text("".join(json.dumps(r) + "\n" for r in rows))
        a, asked = self.a(), []
        facts = {A_HEARD: "Runs the Rivera isolate on the gel tonight",
                 B_HEARD: "The autoclave cycle starts on Thursday afternoons"}

        def the_box(settings, part, known):   # (deleted while the model reads the part it is in, the first time)
            if not asked:
                forget.forget([a])
            asked.append([e["heard"] for e in part])
            return [{"fact": facts[e["heard"]], "lines": [i]} for i, e in enumerate(part, 1)]
        with mock.patch.object(memory, "_ask_the_box", the_box):
            memory.learn(DAY, settings=None)
        self.assertNotIn("Rivera", (self.notes / "memory.md").read_text())
        self.assertNotIn("Rivera", (self.data / "memory" / "links.json").read_text())
        self.assertEqual(asked[1:], [[B_HEARD]], "asked again without it")
        self.assertIn("autoclave", (self.notes / "memory.md").read_text(), "what else it learned is kept")

    def test_the_meaning_index_loses_it_in_every_form_it_was_kept(self):
        heard = "Hey Puck, what's the pKa of Tris buffer at room temperature"
        at, turn = datetime(2026, 12, 20, 4, 0, 0), "20261220-040000-iiiiii"
        self.add_log(log_line(at, f"heard 2.1s of speech at -30 dBFS: {heard!r}", turn),
                     log_line(at + timedelta(seconds=2), "say: About eight point one.", turn))
        asked = commands.without_the_call(heard)
        db = sqlite3.connect(self.data / "memory" / "meaning.db")
        forms = [memory.as_searched({"heard": asked, "said": ["About eight point one."]}),
                 memory.as_searched({"heard": heard, "said": ["About eight point one."]})]
        for text in forms:
            db.execute("INSERT INTO meaning VALUES (?, ?)", (meaning._key(text), np.ones(8, np.float16).tobytes()))
        db.commit()
        db.close()
        forget.forget([e for e in forget.exchanges(DAY) if e.turn == turn])
        left = {k for (k,) in sqlite3.connect(self.data / "memory" / "meaning.db").execute("SELECT text FROM meaning")}
        self.assertFalse({meaning._key(t) for t in forms} & left)
        self.assertTrue({meaning._key(t) for t in forms} <= meaning._forbidden, "never worked out again by this process")


class DraftedFromIt(World):
    """What Puck drafted from the words being deleted: a fix waiting for the watch, a skill waiting in your folder --
    declined, and their copies of the words gone. A fix you approved is Puck's own code: it stays, and is named."""

    def a_fix(self, state="drafted", fix_id="20261221-0450-1", **more):
        from puck_server import fixes
        fix = fixes.Fix(id=fix_id, made="2026-12-21T04:50:00", heard=A_HEARD, meant="about", does="say so",
                        day="2026-12-20", at="02:27", pattern="_ABOUT", state=state,
                        alternative="tell me how to run the rivera isolate on the gel tonight", **more)
        fixes.keep_files(fix, {"src/puck_server/commands.py": b"X = 1\n", "tests/test_learned.py": b"CASES = [\n]\n"},
                         {"src/puck_server/commands.py": b"X = 2\n",
                          "tests/test_learned.py": ("CASES = [\n" + fixes.case_line(A_HEARD, "about", fix.id) + "]\n").encode()})
        fixes.save(fix)
        fixes.note(fix, f"PATTERN: _ABOUT\nADD: {fix.alternative}")
        return fix

    def test_a_fix_waiting_for_the_watch_is_declined_and_its_copies_of_the_words_go(self):
        from puck_server import fixes
        fix = self.a_fix()
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        after = fixes.get(fix.id)
        self.assertEqual((after.state, after.why, after.heard), ("declined", forget.DRAFTED_FROM_DELETED, "[deleted]"))
        self.assertEqual([p.name for p in (fixes.folder() / fix.id).iterdir()], ["fix.json"])
        self.assertEqual(fixes.waiting(), [])

    def test_a_fix_you_approved_stays_and_the_receipt_names_it(self):
        from puck_server import fixes
        fix = self.a_fix(state="shipped")
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertEqual((fixes.get(fix.id).state, fixes.get(fix.id).heard), ("shipped", A_HEARD))
        self.assertTrue(any(fix.id in x and "approved" in x for x in r["limits"]), r["limits"])
        self.assertTrue(r["kept_elsewhere"] and all(fix.id in k["kept"] for k in r["kept_elsewhere"]))
        self.assertNotIn("Rivera", json.dumps(r))

    def test_a_yes_on_the_watch_meanwhile_never_writes_the_words_back(self):
        """A yes on the watch read a fix just before a deletion declined it, and wrote it back after: going in, the
        words and all, and its copies for undoing it gone (the second review, 2026-12-21). One change to a fix at a
        time: the deletion waits, and finds it going in."""
        import threading
        from puck_server import fixes, machines
        root = Path(self._tmp.name) / "server"
        (root / "src" / "puck_server").mkdir(parents=True)
        (root / "tests").mkdir()
        (root / "src" / "puck_server" / "commands.py").write_bytes(b"X = 1\n")
        (root / "tests" / "test_learned.py").write_bytes(b"CASES = [\n]\n")
        fix = self.a_fix(code=fixes.code_hash(root))
        got, real_now = {}, fixes._now
        deletion = threading.Thread(target=lambda: got.update(receipt=forget.forget([self.a()])))

        def now():   # (the yes has read the fix, and is about to write it down as going in: the deletion comes now)
            if deletion.ident is None:
                deletion.start()
                deletion.join(0.5)
            return real_now()
        with mock.patch.object(fixes, "_now", now), mock.patch.object(machines, "standing_down", return_value=False):
            self.assertEqual(fixes.ship(fix.id, root), "")
        deletion.join(10)
        self.assertEqual((fixes.get(fix.id).state, fixes.get(fix.id).heard), ("shipping", A_HEARD))
        self.assertTrue([x for x in got["receipt"]["limits"] if fix.id in x and "in its own code" in x],
                        "the deletion found it going in")
        self.assertTrue((fixes.folder() / fix.id / "before").is_dir(), "its copies, for undoing it, kept")

    def test_a_fix_that_failed_or_was_undone_is_in_pucks_code_no_more(self):
        """Approved, then put back (failed) or taken out again (undone): its copies of the words were kept as "in its
        own code", which they no longer were (2026-12-21). They go as a declined fix's do; it keeps its state and why,
        and the receipt says a pulled one's words are still in the repository's history."""
        from puck_server import fixes
        failed = self.a_fix(state="failed", why="Puck didn't start with it, so its old files were put back")
        undone = self.a_fix(state="undone", fix_id="20261221-0451-2", pulled=True, undo_pulled=True)
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        for fix, state in ((failed, "failed"), (undone, "undone")):
            after = fixes.get(fix.id)
            self.assertEqual((after.state, after.heard, after.alternative), (state, "[deleted]", ""))
            self.assertIn(forget.DRAFTED_FROM_DELETED, after.why)
            self.assertEqual([p.name for p in (fixes.folder() / fix.id).iterdir()], ["fix.json"])
        self.assertTrue(fixes.get(failed.id).why.startswith("Puck didn't start with it"), "why it failed stays")
        self.assertEqual(r["removed"]["fixes that failed or were undone (their copies)"], 2)
        self.assertFalse([x for x in r["limits"] if "in its own code" in x], r["limits"])
        self.assertEqual(len([x for x in r["limits"] if undone.id in x and "repository's history" in x]), 1)
        self.assertNotIn("Rivera", json.dumps(r))

    def test_another_fix_waiting_keeps_its_copy_of_pucks_code_and_isnt_declined(self):
        # An earlier fix you approved taught Puck the sentence: every later fix's copies of Puck's code hold it, as the
        # code does. That fix wasn't drafted from it, and stays waiting.
        from puck_server import fixes
        self.a_fix(state="shipped")
        taught = "CASES = [\n" + fixes.case_line(A_HEARD, "about", "20261221-0450-1") + "]\n"
        other = fixes.Fix(id="20261221-0451-1", made="2026-12-21T04:51:00", heard="What sensors can you reach here",
                          meant="sensors", does="say so", day="2026-12-20", at="09:00", pattern="_SENSORS",
                          alternative="what sensors can you reach here")
        fixes.keep_files(other, {"tests/test_learned.py": taught.encode()},
                         {"tests/test_learned.py": taught.replace("]\n", fixes.case_line(other.heard, "sensors",
                                                                                         other.id) + "]\n").encode()})
        fixes.save(other)
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertEqual(fixes.get(other.id).state, "drafted")
        self.assertIn(f"a copy of Puck's own code, kept with fix {other.id}", {k["kept"] for k in r["kept_elsewhere"]})

    def test_a_skill_drafted_from_it_and_waiting_is_declined(self):
        from puck_server import wishes
        from puck_server.skills import _draft
        skills = self.data / "skills"
        skills.mkdir()
        wishes.add("run the Rivera isolate on the gel")
        wishes.note(wishes.read()[0].key, "Drafted", "the skill rivera_gel, waiting for you")
        (skills / "rivera_gel.py").write_text(_draft.heading("rivera_gel", DAY) + f"# {A_HEARD}\n")
        (skills / "coin_flip.py").write_text(_draft.heading("coin_flip", DAY) + "# heads or tails\n")
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertEqual([p.name for p in skills.iterdir()], ["coin_flip.py"])
        self.assertIn(forget.DRAFTED_FROM_DELETED, wishes.path().read_text())

    def test_what_came_from_the_same_words_said_another_time_stays(self):
        """A misheard sentence is misheard again: a fix waiting from the first time, and a draft written two nights
        before, held the same words as the exchange deleted -- and were declined with it, the draft's wish said
        "Declined" in your list (the second review, 2026-12-21). They came from that other time, whose words stay."""
        from puck_server import fixes, wishes
        from puck_server.skills import _draft
        fix = fixes.Fix(id="20261220-0345-1", made="2026-12-20T03:45:00", heard=A_HEARD, meant="about",
                        does="say so", day="2026-12-19", at="10:00", pattern="_ABOUT",
                        alternative="tell me how to run the rivera isolate on the gel tonight")
        fixes.keep_files(fix, {"tests/test_learned.py": b"CASES = [\n]\n"},
                         {"tests/test_learned.py": ("CASES = [\n" + fixes.case_line(A_HEARD, "about", fix.id) +
                                                    "]\n").encode()})
        fixes.save(fix)
        skills = self.data / "skills"
        skills.mkdir()
        wishes.add("tell you how to run an isolate on a gel")
        wishes.note(wishes.read()[0].key, "Drafted", "the skill gel_runs, waiting for you")
        draft = skills / "gel_runs.py"
        draft.write_text(_draft.heading("gel_runs", DAY) + "# how to run the rivera isolate on the gel\n")
        before = (self.a_at - timedelta(days=2)).timestamp()
        os.utime(draft, (before, before))
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertEqual((fixes.get(fix.id).state, fixes.get(fix.id).heard), ("drafted", A_HEARD))
        self.assertTrue(draft.exists())
        self.assertNotIn(forget.DRAFTED_FROM_DELETED, wishes.path().read_text())
        kept = {k["where"]: k["kept"] for k in r["kept_elsewhere"]}
        self.assertEqual(kept[f"data/fixes/{fix.id}/fix.json"],
                         f"kept with fix {fix.id}, drafted from the same words said at 2026-12-19 10:00")


# ── one exchange however it was written down ──

class OneByItsId(World):
    def test_a_long_question_is_one_exchange(self):
        at, turn = datetime(2026, 12, 20, 15, 0, 0), "20261220-150000-jjjjjj"
        heard = "So the western blot for the knockout line came back with a band at the wrong size, what should I check"
        self.add_rich({"id": turn, "at": at.isoformat(), "device": "dev-a",
                       "events": [{"t": 26, "kind": "heard", "text": heard}, {"t": 28, "kind": "say", "text": "The paralog."}]})
        self.add_log(log_line(at, "listening (mode auto)", turn),
                     log_line(at + timedelta(seconds=26), f"heard 24.1s of speech at -30 dBFS: {heard!r}", turn))
        found = [e for e in forget.exchanges(DAY) if e.heard == heard]
        self.assertEqual([e.turn for e in found], [turn])
        r = forget.forget(found)
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertNotIn(turn.encode(), self.everything())

    def test_an_exchange_across_midnight(self):
        began, heard_at, turn = datetime(2026, 12, 20, 23, 59, 55), datetime(2026, 12, 21, 0, 0, 3), "20261220-235955-kkkkkk"
        heard = "Note that the minus eighty freezer alarm went off again tonight"
        self.add_rich({"id": turn, "at": began.isoformat(), "device": "dev-a",
                       "events": [{"t": 8, "kind": "heard", "text": heard}]}, day=began.date())
        self.add_log(log_line(began, "listening (mode auto)", turn), day=began.date())
        self.add_log(log_line(heard_at, f"heard 3.1s of speech at -30 dBFS: {heard!r}", turn), day=heard_at.date())
        gone = forget.last(1, today=heard_at.date(), asking="")
        self.assertEqual([e.turn for e in gone], [turn])
        r = forget.forget(gone)
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertNotIn(turn.encode(), self.everything())


# ── the receipt ──

class Receipts(World):
    def test_two_of_one_second_by_the_same_name(self):
        """Everything was deleted, and "forget that" ended in an error: four characters out of a hat had come up twice."""
        with mock.patch.object(forget.secrets, "token_hex", side_effect=["aaaa", "aaaa", "aaaa", "bbbb"]):
            one, two = forget.write_receipt({"n": 1}), forget.write_receipt({"n": 2})
        self.assertNotEqual(one, two)
        self.assertEqual([json.loads(p.read_text())["n"] for p in (one, two)], [1, 2])

    def test_its_hashes_are_keyed_with_a_key_it_does_not_hold(self):
        r = forget.forget([self.a()])
        fp = json.loads(Path(r["file"]).read_text())["fingerprints"]
        self.assertNotIn("salt", fp)
        key = (self.data / "forget.key").read_bytes()
        self.assertNotIn(key.hex(), Path(r["file"]).read_text())
        run = " ".join(forget._norm(A_HEARD).split()[:5])
        windows = fp["exchanges"][0]["windows"]
        self.assertIn(hmac.new(key, run.encode(), hashlib.sha256).hexdigest()[:24], windows, "keyed with forget.key")
        for guess in (b"", r["made"].encode(), Path(r["file"]).name.encode()):
            self.assertNotIn(hmac.new(guess, run.encode(), hashlib.sha256).hexdigest()[:24], windows)

    def test_an_old_receipt_with_its_salt_loses_its_hashes(self):
        old = self.data / "receipts" / "2026-12-20T040000-abcd.json"
        old.parent.mkdir(parents=True)
        salt = os.urandom(16)
        old.write_text(json.dumps({"receipt": "puck-forget/1", "made": "2026-12-20T04:00:00",
                                   "deleted": {"kind": "exchanges", "count": 1, "which": [{"when": "2026-12-20 02:27:10"}]},
                                   "fingerprints": {"salt": salt.hex(), "windows": ["ab" * 12], "ids": [], "recordings": [],
                                                    "too_short": 0}, "verdict": "gone"}))
        self.assertEqual(forget.upgrade_receipts(), 1)
        r = json.loads(old.read_text())
        self.assertNotIn(salt.hex(), old.read_text())
        self.assertEqual(r["fingerprints"]["windows"], 1)
        self.assertEqual(r["deleted"]["which"], [{"when": "2026-12-20 02:27:10"}])
        self.assertEqual(forget.verify(old)["verdict"], "can't be checked again")
        self.assertEqual(forget.upgrade_receipts(), 0)

    def test_after_a_factory_reset_no_receipt_can_be_checked_again(self):
        r = forget.forget([self.a()])
        forget.reset("factory", journal=False)
        self.assertEqual(forget.verify(Path(r["file"]))["verdict"], "can't be checked again")


# ── the check: fast, and sound about what it doesn't read ──

class Speed(World):
    def test_while_deleting_nothing_is_hashed_but_the_receipt(self):
        (self.data / "big.jsonl").write_text("".join(json.dumps({"x": f"line {i} of nothing much at all here"}) + "\n"
                                                     for i in range(3000)))
        calls = []
        real = forget._h
        with mock.patch.object(forget, "_h", side_effect=lambda k, t: calls.append(t) or real(k, t)):
            r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone")
        self.assertLess(len(calls), 200, "hashes for the receipt and the tombstone only, not for every run read")

    def test_a_file_changed_after_it_happened_is_read_even_with_an_old_date_on_it(self):
        r = forget.forget([self.a()])
        copy = self.data / "restored.txt"
        copy.write_text(A_HEARD)
        old = (self.a_at - timedelta(days=30)).timestamp()
        os.utime(copy, (old, old))   # (cp -p, tar: the date of the original; the change time is still now)
        self.assertEqual([f["where"] for f in forget.verify(Path(r["file"]), journal=False)["left_behind"]],
                         ["data/restored.txt"])


# ── the order of things, and odd input ──

class Hardening(World):
    def test_the_tombstone_is_written_before_anything_is_deleted(self):
        with mock.patch.object(forget, "_from_record", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                forget.forget([self.a()])
        self.assertTrue(forget.forgotten(DAY, A_HEARD, self.a_at))

    def test_a_glued_line_with_its_id_goes(self):
        log = privlog.path(DAY)
        partial = log_line(self.a_at - timedelta(seconds=5), "the box read 812 tokens")[:40]
        log.write_text(partial + log_line(self.a_at, f"heard 2.1s of speech at -30 dBFS: {A_HEARD!r}", self.a_id)
                       + "\n" + log.read_text())
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertNotIn(self.a_id, log.read_text())

    def test_a_link_that_leads_back_to_itself_stops_nothing(self):
        # (Python 3.12 raises RuntimeError resolving it: the check ended there, after the deleting, with no receipt)
        os.symlink("loop", self.data / "loop")
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertEqual(forget.verify(Path(r["file"]))["verdict"], "still gone")

    def test_numbers_worked_out_as_it_is_deleted_are_never_kept_after(self):
        # The meaning index's own thread works an exchange out right after it is said -- when "forget what I just said"
        # comes. Its numbers were checked against what was deleted before it took the lock, and written after: here
        # the deleting runs in that gap, as it could on another thread.
        key = meaning._key(memory.as_searched({"heard": A_HEARD, "said": A_SAID}))
        real, a = meaning._lock, self.a()

        class TheGap:
            ran = False

            def __enter__(gap):
                if not gap.ran:
                    gap.ran = True
                    with mock.patch.object(meaning, "_lock", real):
                        forget.forget([a])
                return real.__enter__()

            def __exit__(gap, *exc):
                return real.__exit__(*exc)
        gap = TheGap()
        with mock.patch.object(meaning, "_lock", gap):
            meaning._keep({key: np.ones(8, np.float32)})
        self.assertTrue(gap.ran, "the deleting ran in the gap")
        db = sqlite3.connect(self.data / "memory" / "meaning.db")
        self.addCleanup(db.close)
        self.assertEqual(db.execute("SELECT COUNT(*) FROM meaning WHERE text = ?", (key,)).fetchone()[0], 0)
        self.assertNotIn(key, meaning._load())

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_a_file_or_a_folder_that_cant_be_read_is_said_never_passed_over(self):
        # Copies in a file Puck can't read, and in a folder it can't list: the check had passed over both in silence,
        # and said "I checked every file I keep: nothing of it is left"
        (self.data / "stray.txt").write_text("x " + A_SAID[0] + " y")
        (self.data / "locked").mkdir()
        (self.data / "locked" / "copy.txt").write_text(A_SAID[0])
        os.chmod(self.data / "stray.txt", 0)
        os.chmod(self.data / "locked", 0)
        try:
            r = forget.forget([self.a()])
            self.assertNotEqual((r["verdict"], forget.spoken(r)[:40]), ("gone", "Deleted from 8 places, and I checked eve"))
            self.assertEqual(r["verdict"], forget.UNREAD)
            self.assertEqual(sorted(r["checked"]["unreadable"]), ["data/locked", "data/stray.txt"])
            self.assertIn("2 of my files couldn't be read", forget.spoken(r))
            self.assertEqual(forget.verify(Path(r["file"]))["verdict"], f"still {forget.UNREAD}")
        finally:
            os.chmod(self.data / "stray.txt", 0o600)
            os.chmod(self.data / "locked", 0o700)
        self.assertEqual(forget.verify(Path(r["file"]))["verdict"], "found again: see 'left_behind'")

    @unittest.skipIf(os.geteuid() == 0, "root reads every file")
    def test_a_file_that_cant_be_read_is_never_gone_from_pucks_files(self):
        # Left in the journal alone, with a file that couldn't be read: the verdict was still "gone from Puck's files",
        # said as "Deleted from every file I keep"; and the command line said success with files unread (2026-12-21)
        (self.data / "stray.txt").write_text("x " + A_SAID[0] + " y")
        os.chmod(self.data / "stray.txt", 0)
        try:
            with mock.patch.object(forget, "_journal_entries",
                                   return_value=[(self.a_at, f"02:27:10 INFO heard: {A_HEARD!r}")]):
                r = forget.forget([self.a()])
            self.assertEqual(r["verdict"], f"{forget.UNREAD}; {forget.JOURNAL_LEFT}")
            self.assertNotIn("every file I keep", forget.spoken(r))
            self.assertIn("one of my files couldn't be read", forget.spoken(r))
            self.assertIn("the system's own log still has it", forget.spoken(r))
            out = io.StringIO()   # (the command line: never the running server's, nor any journal)
            with mock.patch.object(forget, "_server_running", return_value=False), redirect_stdout(out):
                said = forget.main(["--words", B_HEARD, "--yes", "--no-journal"])
            self.assertEqual(json.loads(out.getvalue()[out.getvalue().index("{"):])["verdict"], forget.UNREAD)
            self.assertEqual(said, 1, "some of Puck's files unread is no success")
        finally:
            os.chmod(self.data / "stray.txt", 0o600)

    def test_a_bad_day_is_refused_with_a_word_not_a_traceback(self):
        for bad in ("../x", "2026-13-45"):
            err = io.StringIO()
            with redirect_stderr(err), self.assertRaises(SystemExit) as stop:
                forget.main(["--day", bad, "--yes", "--no-journal"])
            self.assertEqual(stop.exception.code, 2)
            self.assertIn("isn't a day", err.getvalue())
            self.assertNotIn("Traceback", err.getvalue())

    def test_the_local_endpoint_takes_every_one_it_is_sent(self):
        from aiohttp.test_utils import make_mocked_request
        start = datetime(2026, 12, 20, 5, 0, 0)
        lines = []
        for i in range(520):
            at, turn = start + timedelta(seconds=20 * i), f"20261220-{i:06d}-llllll"
            lines.append(log_line(at, f"heard 1.1s of speech at -30 dBFS: 'sample number {i} from rack {i}'", turn))
        self.add_log(*lines)
        wanted = [e for e in forget.exchanges(DAY) if e.heard.startswith("sample number")]
        self.assertEqual(len(wanted), 520)
        body = {"turns": [{"day": "2026-12-20", "at": e.at.isoformat(), "heard": e.heard, "turn": e.turn}
                          for e in wanted], "journal": False}
        transport = mock.Mock()
        transport.get_extra_info.side_effect = lambda k, d=None: ("127.0.0.1", 5555) if k == "peername" else d
        ctx = mock.Mock(_conversations={}, settings=mock.Mock(token="tok"))
        req = make_mocked_request("POST", "/puck/local/forget", headers={
            "Host": "127.0.0.1:8000", "X-Puck-Debug": "1", "Authorization": "Bearer tok"}, transport=transport,
            app={"ctx": ctx})
        with mock.patch.object(app_mod, "_body", mock.AsyncMock(return_value=body)), \
                mock.patch.object(app_mod, "own_token", return_value="tok"):
            r = json.loads(quick.run(app_mod.forget_local(req)).body)
        with self.assertRaises(app_mod.web.HTTPForbidden):          # (the token every body is told isn't that)
            quick.run(app_mod.forget_local(req))
        self.assertEqual((r["deleted"]["count"], r.get("not_found")), (520, None))
        self.assertNotIn("sample number", privlog.path(DAY).read_text())


# ── the second review's cases ──

class TheDeviceItWasSaidTo(World):
    """Two watches: "forget what I just said" on one deletes only what is known to have been said to it."""

    def setUp(self):
        super().setUp()
        privlog.path(DAY).write_text("")
        (self.data / "rich" / "2026-12-20.jsonl").write_text("")
        self.lines = [log_line(datetime(2026, 12, 20, 8, 0), "puck watch:B connected (protocol 3)", logger="puck"),
                      log_line(datetime(2026, 12, 20, 8, 1), "puck watch:A connected (protocol 3)", logger="puck")]

    def heard(self, at, text, turn, device=None):
        d = json.loads(log_line(at, f"heard 2.0s of speech at -30 dBFS: {text!r}", turn))
        if device:
            d["device"] = device   # (Puck's own log since 1.15: the device the turn was on)
        self.lines.append(json.dumps(d))

    def test_the_other_watchs_exchange_is_never_taken_for_the_askers(self):
        self.heard(datetime(2026, 12, 20, 9, 0), "the door code for the cold room is 4471", "20261220-090000-aaaaa1", "watch:A")
        self.heard(datetime(2026, 12, 20, 9, 1), "what is the melting point of agarose", "20261220-090100-bbbbb1", "watch:B")
        self.heard(datetime(2026, 12, 20, 9, 2), "Forget what I just said.", "20261220-090200-aaaaa2", "watch:A")
        self.add_log(*self.lines)
        got = forget.last(1, "watch:A", DAY, asking="20261220-090200-aaaaa2")
        self.assertEqual([(e.heard, e.device) for e in got], [("the door code for the cold room is 4471", "watch:A")])

    def test_when_it_cant_be_told_whose_it_was_nothing_is_taken(self):
        self.heard(datetime(2026, 12, 20, 9, 0), "the door code for the cold room is 4471", "20261220-090000-aaaaa1", "watch:A")
        self.heard(datetime(2026, 12, 20, 9, 1), "what is the melting point of agarose", "20261220-090100-bbbbb1")   # (before 1.15)
        self.heard(datetime(2026, 12, 20, 9, 2), "Forget what I just said.", "20261220-090200-aaaaa2", "watch:A")
        self.add_log(*self.lines)
        with self.assertRaises(forget.Unsure):
            forget.last(1, "watch:A", DAY, asking="20261220-090200-aaaaa2")

    def test_puck_says_so_and_deletes_nothing(self):
        self.addCleanup(privlog.TURN.set, None)
        self.addCleanup(privlog.DEVICE.set, None)
        self.addCleanup(trace.CURRENT.set, None)
        me = trace.begin("watch:A", "s1")
        self.heard(datetime(2026, 12, 20, 9, 1), "what is the melting point of agarose", "20261220-090100-bbbbb1")
        self.heard(datetime(2026, 12, 20, 9, 2), "Forget what I just said.", me.id, "watch:A")
        self.add_log(*self.lines)
        before = self.everything()

        async def ask():
            from puck_server.session import Session
            s = Session(FakeWS(), FakeCtx(), "watch:A")
            return [line async for line in s.run_command(commands.Command("forget_last"))]
        said = quick.run(ask())
        me.done = True
        self.assertIn("can't tell", said[-1])
        self.assertEqual(self.everything(), before)

    def test_puck_s_own_log_says_which_device_a_turn_was_on(self):
        import logging
        h = privlog.PrivateLog(self.data / "log2")
        h.setFormatter(logging.Formatter("%(message)s"))
        self.addCleanup(h.close)
        self.addCleanup(privlog.TURN.set, None)
        self.addCleanup(privlog.DEVICE.set, None)
        self.addCleanup(trace.CURRENT.set, None)
        t = trace.begin("watch:A", "s1")
        h.emit(logging.LogRecord("puck_server.session", logging.INFO, __file__, 1, "heard %r", ("x",), None))
        t.done = True
        line = privlog.read_lines(date.today(), self.data / "log2")[-1]
        self.assertEqual((line["turn"], line["device"]), (t.id, "watch:A"))
        turns = review.assemble([review.parse_entry({**line, "MESSAGE": "12:00:00 INFO    puck_server.session: heard 1.0s "
                                                     "of speech at -30 dBFS: 'hello there'"})], date.today()).turns
        self.assertEqual([(x.device, x.device_known) for x in turns], [("watch:A", True)])


class TheLookUpKeepsWhatItAddedApart(test_brain.Brain):
    for _name in [n for n in dir(test_brain.Brain) if n.startswith("test_")]:  # those run over there
        locals()[_name] = None
    del _name

    async def test_what_was_said_just_before_is_kept_apart_in_the_rich_log(self):
        t = trace.begin("dev-a", "s1")
        self.convo.messages += [{"role": "user", "content": A_HEARD}, {"role": "assistant", "content": A_SAID[0]},
                                {"role": "user", "content": "Look that up."}]
        self.bridge.lines = [test_brain.chunk("SEARCH: Rivera isolate gel"), test_brain.chunk("", True, "stop")]
        await self.brain._search_words(self.convo)
        shown = self.bridge.requests[-1]["messages"][-1]["content"]   # (what the model was shown: all of it)
        self.assertIn(A_HEARD, shown)
        kept = trace.messages([{"role": "user", "content": shown}])[-1]   # (what the rich log keeps of it)
        t.done = True
        self.assertEqual(kept["content"], "Look that up.")
        self.assertIn(A_HEARD, kept["added"])


class WhatWasAddedToAQuestion(World):
    def later_look_that_up(self, added_apart: bool) -> str:
        from puck_server import tiiny_brain
        at = self.a_at + timedelta(minutes=1)
        turn = f"20261220-{at:%H%M%S}-cccccc"
        added = "\n\n(" + tiiny_brain.ASK_WORDS + tiiny_brain.JUST_BEFORE.format(said=A_HEARD[:300]) + ")"
        last = {"role": "user", "content": "look that up", "added": added} if added_apart else \
            {"role": "user", "content": "look that up" + added}   # (as kept before 1.15)
        self.add_rich({"id": turn, "at": at.isoformat(), "device": "dev-a", "events": [
            {"t": 0, "kind": "heard", "text": "look that up"},
            {"t": 1, "kind": "model", "messages": [{"role": "user", "content": A_HEARD},
                                                   {"role": "assistant", "content": " ".join(A_SAID)}, last],
             "output": "SEARCH: Rivera isolate gel"},
            {"t": 2, "kind": "say", "text": "Here is what I found."}]})
        self.add_log(log_line(at, "heard 1.5s of speech at -30 dBFS: 'look that up'", turn))
        return turn

    def test_what_was_said_just_before_is_taken_out_of_the_next_question(self):
        for added_apart in (True, False):
            with self.subTest(added_apart=added_apart):
                self.setUp()
                self.later_look_that_up(added_apart)
                r = forget.forget([self.a()])
                self.assertEqual(r["verdict"], "gone", r["left_behind"])
                rich = (self.data / "rich" / "2026-12-20.jsonl").read_text()
                self.assertNotIn(A_HEARD, rich)
                self.assertIn("look that up", rich, "its own question stays")

    def test_the_trace_keeps_what_was_added_apart(self):
        self.addCleanup(privlog.TURN.set, None)
        self.addCleanup(trace.CURRENT.set, None)
        t = trace.begin("dev-a", "s1")
        shown = "look that up\n\n(They want this looked up.)"
        trace.asked(shown, "look that up")
        kept = trace.messages([{"role": "user", "content": A_HEARD}, {"role": "user", "content": shown}])
        t.done = True
        self.assertEqual(kept[-1], {"role": "user", "content": "look that up", "added": "\n\n(They want this looked up.)"})


class EscapesAndQuotes(World):
    def test_a_question_with_an_apostrophe_asked_twice(self):
        q = "What's the pKa of Tris buffer at room temperature"
        t1, t2 = datetime(2026, 12, 20, 9, 0, 0), datetime(2026, 12, 20, 9, 1, 0)
        self.add_log(log_line(t1, f"heard 2.1s of speech at -30 dBFS: {q!r}", "20261220-090000-111111"),
                     log_line(t2, f"heard 2.1s of speech at -30 dBFS: {q!r}", "20261220-090100-222222"))
        r = forget.forget([e for e in forget.exchanges(DAY) if e.turn == "20261220-090100-222222"])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertTrue(r["kept_elsewhere"][0]["kept"].startswith("said before it"))

    def test_a_conversation_with_quotes_in_it(self):
        earlier = self.a_at - timedelta(hours=2)
        data = json.loads((self.data / "conversations.json").read_text())
        data["puck"]["messages"][:0] = [{"role": "user", "content": A_HEARD, "at": earlier.timestamp()},
                                        {"role": "assistant", "content": 'It said "done".\nThen nothing.',
                                         "at": earlier.timestamp() + 2}]
        (self.data / "conversations.json").write_text(json.dumps(data))
        self.add_log(log_line(earlier, f"heard 2.1s of speech at -30 dBFS: {A_HEARD!r}", "20261220-002710-hhhhhh"))
        r = forget.forget([e for e in forget.exchanges(DAY) if e.turn == self.a_id])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])


class LearnedOnlyFromItsOwnWords(World):
    def test_a_short_exchange_takes_no_other_exchanges_fact(self):
        at, turn = datetime(2026, 12, 20, 11, 0, 0), "20261220-110000-shortx"
        self.add_log(log_line(at, "heard 1.0s of speech at -30 dBFS: 'Okay, thank you.'", turn))
        memory.add("The new tips arrived on 19 December", DAY, ["Okay thank you, and the new tips arrived yesterday"])
        forget.forget([e for e in forget.exchanges(DAY) if e.turn == turn])
        self.assertEqual([f.text for f in memory.read()], ["The new tips arrived on 19 December"])

    def test_what_they_said_to_remember_goes_with_that_exchange_only(self):
        heard = "Remember that the Rivera isolate is in the minus eighty freezer, rack 3"
        cmd = commands.parse(heard)
        self.assertEqual(cmd.kind, "remember")
        memory.add(cmd.text, DAY, [cmd.text], told=True)   # (as session.py keeps it)
        other, mine = "20261220-120000-oooooo", "20261220-110000-rrrrrr"
        self.add_log(log_line(datetime(2026, 12, 20, 12, 0), "heard 2.0s of speech at -30 dBFS: "
                              "'is the Rivera isolate in the minus eighty freezer, rack 3, or did I move it'", other),
                     log_line(datetime(2026, 12, 20, 11, 0), f"heard 2.0s of speech at -30 dBFS: {heard!r}", mine))
        forget.forget([e for e in forget.exchanges(DAY) if e.turn == other])
        self.assertEqual(len(memory.read()), 1, "another exchange that shares its words takes nothing")
        forget.forget([e for e in forget.exchanges(DAY) if e.turn == mine])
        self.assertEqual(memory.read(), [], "its own exchange takes it")

    def test_what_they_said_to_forget_stays_forgotten(self):
        heard = "the spare tips are at shelf 14 now and the scale is in my drawer"
        at, turn = datetime(2026, 12, 19, 10, 0), "20261219-100000-tipsbk"
        memory.add("The spare tips are at shelf 14 and the scale is in my drawer", date(2026, 12, 19), [heard])
        self.add_log(log_line(at, f"heard 2.0s of speech at -30 dBFS: {heard!r}", turn), day=at.date())
        memory.forget("spare tips shelf 14 scale drawer")   # "forget that the spare tips are at shelf 14"
        forget.forget([e for e in forget.exchanges(at.date()) if e.turn == turn])
        state = memory._state()
        self.assertEqual(len(state["forgotten"]), 1, "their decision stays")
        self.assertNotIn("rack 14", json.dumps(state), "as a keyed hash: no words")
        self.assertTrue(memory.said_to_forget("The spare tips are at shelf 14 and the scale is in my drawer"))
        self.assertFalse(memory.said_to_forget("The autoclave cycle is on Thursday afternoons"))

    def test_a_learned_fact_goes_from_puck_s_nightly_log_too(self):
        import logging
        fact = "Runs the Rivera isolate at ninety volts on Sundays"
        memory.add(fact, DAY, [A_HEARD])
        h = privlog.PrivateLog(stream="nightly")
        h.setFormatter(privlog._Whole("%(asctime)s %(levelname)-7s %(name)s: %(message)s", "%H:%M:%S"))
        self.addCleanup(h.close)
        rec = logging.LogRecord("puck_server.memory", logging.INFO, __file__, 1, "%s: %s", (DAY, fact), None)
        rec.created = datetime(2026, 12, 21, 3, 0, 5).timestamp()
        h.emit(rec)
        r = forget.forget([self.a()])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        self.assertNotIn(fact.encode(), self.everything())


class PucksOwnNotes(World):
    def test_a_paper_asked_for_in_its_words_leaves_the_reading_list(self):
        from puck_server import papers
        asked = "CRISPR knockout of the Rivera isolate in zebrafish embryos"
        at, turn = datetime(2026, 12, 20, 14, 0), "20261220-140000-paperp"
        self.add_log(log_line(at, f"heard 3.0s of speech at -30 dBFS: {'Send me the paper on ' + asked!r}", turn))
        finder = papers.Papers(self.notes / "papers")
        with mock.patch.object(papers, "date", mock.Mock(today=lambda: DAY)):   # (found the day it was asked for)
            finder.note(papers.Paper(title="Gene editing in zebrafish", authors=["A. Author"], year=2024, doi="10.1/x"),
                        asked_for=asked)
            finder.note(papers.Paper(title="Autoclave validation", authors=["B. Author"], year=2023, doi="10.1/y"),
                        asked_for="the autoclave validation from Thursday")
        r = forget.forget([e for e in forget.exchanges(DAY) if e.turn == turn])
        self.assertEqual(r["verdict"], "gone", r["left_behind"])
        listing = (self.notes / "papers" / "reading-list.md").read_text()
        self.assertNotIn("Gene editing in zebrafish", listing)
        self.assertIn("Autoclave validation", listing)

    def test_none_of_puck_s_notes_passes_as_yours(self):
        r = forget.forget([self.a()])
        for name in ("papers/reading-list.md", "puck-room/2026-12-20.md", "puck-hearing/check.md", "memory-map.md"):
            p = self.notes / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(f"- {A_HEARD}\n")
            self.assertEqual([f["where"] for f in forget.verify(Path(r["file"]), journal=False)["left_behind"]],
                             [f"notebook/{name}"], name)
            p.unlink()


class TheReceiptGivesNothingBack(World):
    def test_no_single_word_and_no_run_that_leads_to_the_next(self):
        r = forget.forget([self.a()])
        fp = json.loads(Path(r["file"]).read_text())["fingerprints"]
        key = (self.data / "forget.key").read_bytes()
        hashes = {h for e in fp["exchanges"] for k in ("windows", "ids") for h in e.get(k, [])}
        words = {w for t in (A_HEARD, *A_SAID) for w in forget._norm(t).split()}
        self.assertFalse({forget._h(key, w) for w in words} & hashes, "no word alone")
        # With the key, and the first run of five guessed: no word that follows on from it is in the receipt.
        heard = forget._norm(A_HEARD).split()
        self.assertIn(forget._h(key, " ".join(heard[:5])), hashes)
        self.assertFalse({forget._h(key, " ".join(heard[1:5] + [w])) for w in words} & hashes)
        self.assertNotIn("anchors", json.dumps(fp))

    def test_a_receipt_made_before_the_release_loses_the_hashes_of_its_words(self):
        r = forget.forget([self.a()])
        p = Path(r["file"])
        made = json.loads(p.read_text())
        made["fingerprints"]["exchanges"][0]["anchors"] = ["ab" * 12]   # (as 1.15 made them before its release)
        p.write_text(json.dumps(made))
        self.assertEqual(forget.upgrade_receipts(), 1)
        e = json.loads(p.read_text())["fingerprints"]["exchanges"][0]
        self.assertNotIn("anchors", e)
        self.assertNotIn("windows", e)
        self.assertIn("only", forget.verify(p, journal=False))


class TheKey(World):
    def test_a_damaged_key_is_replaced_once_and_kept(self):
        (self.data / "forget.key").write_bytes(b"")
        with self.assertLogs("puck_server.forget", "WARNING"):
            k1 = forget._secret()
        self.assertEqual((forget._secret(), len(k1)), (k1, 32))
        self.assertEqual((self.data / "forget.key").read_bytes(), k1)
        forget.forget([self.a()])
        self.assertTrue(forget.forgotten(DAY, A_HEARD, self.a_at))


class ResetsAndClocks(World):
    def test_a_reset_waits_for_no_nightly_job_and_starts_under_none(self):
        import fcntl
        fd = os.open(self.data / ".nightly-running", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_SH)   # (a nightly job, running)
        with mock.patch.object(privlog, "NIGHTLY_LOCK", self.data / ".nightly-running"):
            r = forget.reset("brain", journal=False)
            self.assertEqual(r["verdict"], "not done")
            self.assertTrue((self.data / "conversations.json").exists(), "nothing deleted")
            os.close(fd)
            self.assertEqual(forget.reset("brain", journal=False)["verdict"], "gone")

    def test_times_are_trusted_only_where_a_copy_can_t_set_them(self):
        st = mock.Mock(st_mtime=0.0, st_ctime=0.0, st_dev=4242)
        for kind, skipped in (("ext4", True), ("vfat", False), ("exfat", False), ("fuseblk", False), ("", False)):
            forget._times_by_device.pop(4242, None)
            with mock.patch.object(forget, "_fs_type", return_value=kind):
                self.assertEqual(forget._unchanged(self.data, st, cutoff=1000.0), skipped, kind)
        forget._times_by_device.pop(4242, None)


if __name__ == "__main__":
    unittest.main()
