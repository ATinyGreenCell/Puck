#!/usr/bin/env python3
"""Follow Puck live, for debug sessions: one line per question, timer or problem.

    puck-watch.py                    until Ctrl-C
    puck-watch.py --minutes 29       ...then stop, with a summary
    puck-watch.py --since 17:15      replay today's logs from then, and stop

It reads Puck's own log (the lines tools/puck-log shows) and, where there is a desk puck, what that one says of
itself: on this machine, or over ssh on the one ~/.config/puck/box names (BOX=user@host, BOX_SSH_PORT, BOX_DIR).
It only reads: nothing is sent to Puck.

    17:44:00 "What time is it?" (-31 dB) -> time: "It's 5:44 PM." | 1.0 s
    17:44:05 "When's the next..." (-30 dB) -> looked up (Exa 0.3 s): "February 6..." | 1.9 s, answer 4.6 s
    17:45:10 timer "5 second" rang 3.2 s, stopped by voice
    !! 17:46:00 no sign of life from the puck for 35 s

The first time is from the end of speech to Puck's first word; "answer" is to the first word after
"Searching online." Lines starting with !! need a look: slow replies, errors, restarts, silence.
"""

import argparse
import codecs
import os
import re
import selectors
import shlex
import signal
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

SERVER_DIR = Path(__file__).resolve().parents[1] / "server"
CONFIG = Path(os.environ.get("PUCK_CONFIG") or Path.home() / ".config" / "puck")
# Worth a look, not just slower than usual: the box alone takes 2-4 s for an ordinary answer.
SLOW_S, SLOW_ANSWER_S, BOX_SLOW_S = 6.0, 12.0, 5.0
QUIET_S = 35  # the puck logs something every 10 s, whatever it's doing
NO_DESK_PUCK_S = 86400  # not a word from one for a day: there is none, and nothing to miss (a watch keeps no such log)
REPEAT_S = 300  # the same problem again within this is not news
LOOKING = ("Searching online.", "Checking your notes.", "Checking our conversations.", "Checking your notes and our conversations.")
NOISE = re.compile(r"phonemizer|Exa couldn't search|Wake word isn't running|wakenet model not found|TinyUSB")

# Both run in Puck's server folder, with its settings (run, below). Its own log is what has the words: since 1.13 the
# system's journal doesn't get them, and this tool, which read the journal, showed nothing (2026-12-22).
LIVE = r"""
if [ "${PUCK_JOURNAL:-user}" = system ]; then sys=; else sys=--user; fi
echo "@start $(systemctl $sys is-active "${PUCK_UNIT:-puck-server}" 2>/dev/null || echo unknown) $(( $(date +%s) - $(stat -c %Y "$data/logs/puck.log" 2>/dev/null || echo 0) ))"
.venv/bin/python -u -m puck_server.privlog --follow --since 1 &
tail -n0 -F "$data/logs/puck.log" 2>/dev/null &
wait
"""
# Lines without a time of their own (a traceback's) keep the one before them, so both logs sort together.
REPLAY = r"""
{ .venv/bin/python -m puck_server.privlog
  if [ "$(date -r "$data/logs/puck.log" +%F 2>/dev/null)" = "$(date +%F)" ]; then
  tac "$data/logs/puck.log" | awk '{t=substr($1,1,8)} t ~ /^[0-9:]+$/ {if (last != "" && t > last) exit; last=t} {print}' | tac; fi
} | awk 'substr($0,1,8) ~ /^[0-9][0-9]:[0-9][0-9]:[0-9][0-9]$/ {t=substr($0,1,8)} {print t "\t" NR "\t" $0}' | sort -s -t "$(printf '\t')" -k1,1 | cut -f3- | awk '$1 >= "__SINCE__"'
"""


def box() -> dict:
    """BOX, BOX_SSH_PORT and BOX_DIR: from the environment, else from ~/.config/puck/box (lines of NAME=value)."""
    found = {k: v for k, v in os.environ.items() if k in ("BOX", "BOX_SSH_PORT", "BOX_DIR") and v}
    try:
        lines = (CONFIG / "box").read_text().splitlines()
    except OSError:
        return found
    for line in lines:
        name, eq, value = line.strip().partition("=")
        if eq and name in ("BOX", "BOX_SSH_PORT", "BOX_DIR"):
            found.setdefault(name, value.strip().strip("'\""))
    return found


def run(script: str) -> subprocess.Popen:
    """The script in Puck's server folder, wherever that is, with Puck's settings and `data`, the folder of its data."""
    there = box()
    where = (there.get("BOX_DIR") or "/data/puck") + "/server" if there.get("BOX") else str(SERVER_DIR)
    settings = "../puck.env" if there.get("BOX") else str(CONFIG / "puck.env")
    script = (f"cd {shlex.quote(where)} || exit 1\nif [ -r {shlex.quote(settings)} ]; then set -a; . {shlex.quote(settings)}; set +a; fi\n"
              'data=${PUCK_DATA_DIR:-data}; case $data in "~"/*) data=$HOME/${data#??};; esac\n' + script)
    cmd = ["sh", "-c", script]
    if there.get("BOX"):
        cmd = ["ssh", "-p", there.get("BOX_SSH_PORT") or "22", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
               "-o", "ServerAliveInterval=10", "-o", "ServerAliveCountMax=2", there["BOX"], script]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE, text=True, errors="replace", bufsize=1)


def short(text: str, n: int = 110) -> str:
    return text if len(text) <= n else text[: n - 1].rstrip() + "…"


def printable(text: str) -> str:
    """Everything here is untrusted: what people said near the puck, and text quoted from web
    pages. An escape sequence printed raw could clear this screen or overwrite what it already
    said, and this is the tool you read when Puck looks wrong."""
    return "".join(c if c.isprintable() or c == "\t" else "\ufffd" for c in text)


class Watch:
    def __init__(self) -> None:
        self.turn: dict | None = None      # the question being answered
        self.session: dict | None = None   # the open conversation
        self.ring: dict | None = None      # the timer that is ringing
        self.last_seen: float | None = None  # the puck's last log line
        self.silent = False
        self.told: dict[str, float] = {}
        self.clock = datetime.now().strftime("%H:%M:%S")  # of the last line that had one
        self.first_words: list[float] = []
        self.answers: list[float] = []
        self.counts = dict.fromkeys(("questions", "lookups", "alarms by voice", "alarms by tap", "problems"), 0)

    # ---- what gets printed

    def say(self, clock: str, line: str, problem: bool = False) -> None:
        if problem:
            self.counts["problems"] += 1
        print(printable(f"{'!! ' if problem else ''}{clock} {line}"), flush=True)

    def problem(self, now: float, clock: str, line: str) -> None:
        key = re.sub(r"\d+", "#", line)[:80]
        if now - self.told.get(key, -REPEAT_S) >= REPEAT_S:
            self.told[key] = now
            self.say(clock, line, problem=True)

    def finish_turn(self, first_word: float | None = None) -> None:
        t, self.turn = self.turn, None
        if t is None:
            return
        self.counts["questions"] += 1
        said = " ".join(s for _, s in t["said"] if s not in LOOKING)
        how = t["search"] or t["command"] or "chat"
        times, slow = [], False
        if first_word is not None:
            self.first_words.append(first_word)
            times.append(f"{first_word:.1f} s")
            slow = first_word > SLOW_S
            if len(t["said"]) > 1 and t["said"][0][1] in LOOKING:
                answer = first_word + t["said"][1][0] - t["said"][0][0]
                self.answers.append(answer)
                self.counts["lookups"] += 1
                times.append(f"answer {answer:.1f} s")
                slow = slow or answer > SLOW_ANSWER_S
        if t["box"] > BOX_SLOW_S:
            times.append(f"the Tiiny box took {t['box']:.1f} s")
        level = f" ({t['level']:.0f} dB)" if t["level"] is not None else ""
        woke = f"[woke, score {t['score']}] " if t["score"] else ""
        what = f'{how}: "{short(said)}"' if said else how
        if first_word is None:
            what = t["end"] or f"{what} | cut off"
        self.say(t["clock"], f'{woke}"{short(t["text"])}"{level} -> {what}' + (f" | {', '.join(times)}" if times else ""),
                 problem=slow)

    def end_session(self, clock: str) -> None:
        self.finish_turn()
        s, self.session = self.session, None
        if s and not s["heard"] and not s["sim"]:
            self.say(clock, f"{s['how']}, then heard nothing" + (f": {s['mic']}" if s["mic"] else ""))

    def summary(self) -> None:
        self.finish_turn()
        parts = [f"{n} {what}" for what, n in self.counts.items() if n]
        if self.first_words:
            parts.append(f"first word {statistics.median(self.first_words):.1f} s median, {max(self.first_words):.1f} s slowest")
        if self.answers:
            parts.append(f"looked-up answers {statistics.median(self.answers):.1f} s median")
        print("summary: " + (", ".join(parts) or "nothing happened"), flush=True)

    # ---- what came in

    def line(self, now: float, raw: str) -> None:
        raw = raw.rstrip("\n")
        if m := re.match(r"\d\d:\d\d:\d\d", raw):
            self.clock = m[0]
        if m := re.match(r"(\d\d:\d\d:\d\d)\.\d+ [\d.]+ (?:([EWI]) \(\d+\) ([\w-]+): )?(.*)", raw):
            if self.silent:
                self.say(m[1], f"the puck is back after {now - self.last_seen:.0f} s")
            self.last_seen, self.silent = now, False
            self.from_puck(now, m[1], m[2] or "I", m[3] or "", m[4])
        elif m := re.match(r"(\d\d:\d\d:\d\d) ([A-Z]+)\s+([\w.]+): (.*)", raw):
            if m[3] != "puck.device":  # the puck's own lines, which come directly as well
                self.from_server(now, m[1], m[2], m[3], m[4])
        elif re.match(r"(Started|Stopped|Failed)|.*(Main process exited|Failed with result)", raw):
            self.say(self.clock, "server: " + short(raw.split(" - ")[0]), problem="ailed" in raw or "exited" in raw)
        elif re.match(r"\w*(?:Error|Exception)\b.*", raw):  # the last line of a traceback
            self.problem(now, self.clock, "server: " + short(raw, 200))

    def from_server(self, now: float, clock: str, level: str, logger: str, msg: str) -> None:
        if level in ("ERROR", "CRITICAL", "WARNING") and not NOISE.search(f"{logger} {msg}"):
            self.problem(now, clock, f"server {level.lower()}: {short(msg, 200)}")
        if m := re.match(r"puck (\S+) connected", msg):
            self.session = {"how": "opened by a tap", "heard": 0, "mic": "", "sim": m[1].startswith("sim"), "score": None}
        elif re.match(r"puck \S+ disconnected", msg):
            self.end_session(clock)
        elif self.session and self.session["sim"]:
            pass  # devsim and other tests
        elif msg.startswith("wake word:") and self.session:
            self.session.update(how="woke" + (f" (score {self.score:.2f})" if self.score else ""), score=self.score)
        elif msg.startswith("a timer is ringing") and self.session:
            self.session.update(how="opened by the alarm", heard=1)  # silence is fine there
        elif m := re.match(r"heard ([\d.]+)s of speech(?: at (?P<level>-?[\d.]+) dBFS)?: (['\"])(?P<said>.*)\3$", msg):
            self.finish_turn()
            if not m["said"]:
                return  # only noise
            s = self.session or {}
            self.turn = {"now": now, "clock": clock, "text": m["said"], "command": None, "search": None, "said": [],
                         "box": 0.0, "level": float(m["level"]) if m["level"] else None, "end": "",
                         "score": None if s.get("heard") or not s.get("score") else f"{s['score']:.2f}"}
            if self.session:
                self.session["heard"] += 1
            if self.ring is not None:
                self.ring["heard"].append(m[3])
        elif self.turn and (m := re.match(r"(they kept talking|dictation: |abort|alarm conversation: not a stop)", msg)):
            self.turn["end"] = {"they": "went on talking", "dict": "dictated", "abor": "cut off by a tap",
                                "alar": "not a stop: ignored"}[m[1][:4]]
            if m[1][:4] != "abor":
                self.finish_turn()
        elif (m := re.match(r"command: Command\(kind='(\w+)'", msg)) and self.turn:
            self.turn["command"] = m[1].replace("_", " ")
        elif (m := re.match(r"searched (\w+) for .* in ([\d.]+)s", msg)) and self.turn:
            self.turn["search"] = f"looked up ({m[1]} {float(m[2]):.1f} s)"
        elif (m := re.match(r"Tiiny first text after ([\d.]+)s", msg)) and self.turn:
            self.turn["box"] = max(self.turn["box"], float(m[1]))
        elif (m := re.match(r"say: (.*)", msg)) and self.turn:
            self.turn["said"].append((now, m[1]))
        elif m := re.match(r"turn \(.*first audio ([\d.]+)s", msg):
            self.finish_turn(float(m[1]))
        elif m := re.match(r"mic this session: (.*)", msg):
            if self.session:
                self.session["mic"] = m[1]
        elif msg.startswith("offering firmware update"):
            self.say(clock, short(msg))

    score: float | None = None

    def from_puck(self, now: float, clock: str, level: str, tag: str, msg: str) -> None:
        if m := re.search(r"wake word detected: .*prob=([\d.]+)", msg):
            self.score = float(m[1])
        elif m := re.match(r"Boot: reset reason: (.*?); firmware", msg):
            self.say(clock, f"the puck restarted: {m[1]}", problem=m[1] != "software restart")
        elif msg.startswith("Boot: the microphone chip"):
            self.say(clock, "puck: " + short(msg[6:], 160), problem="DOESN'T" in msg)
        elif tag == "PuckTimers" and (m := re.match(r"timer \d+ \((.*), \d+ s\) is (?:done|still ringing)", msg)):
            self.ring = {"now": now, "label": m[1], "open": False, "heard": []}
        elif self.ring is not None and msg == "State: connecting -> listening":
            self.ring["open"] = True
        elif self.ring is not None and msg == "State: connecting -> idle":
            self.problem(now, clock, "the alarm couldn't open its conversation: \"stop\" by voice won't work")
        elif self.ring is not None and re.match(r"Tap dismissed|BOOT.* dismissed", msg):
            self.end_ring(now, clock, "tap")
        elif self.ring is not None and tag == "PuckTimers" and msg.startswith("cancelled"):
            self.end_ring(now, clock, "voice")
        elif tag == "PuckTimers" and (m := re.match(r"timer \d+ set: (.*)|(timer \d+ .* missed.*)", msg)):
            if m[2]:
                self.ring = None  # given up on: no alarm is ringing any more
            self.say(clock, f"timer set: {m[1]}" if m[1] else short(m[2]), problem=bool(m[2]))
        elif m := re.match(r"Set input gain to ([\d.]+)", msg):
            self.say(clock, f"mic gain {m[1]} dB")
        elif (m := re.match(r"free sram: (\d+)", msg)) and int(m[1]) < 30_000:
            self.problem(now, clock, f"the puck is low on memory: {int(m[1]) // 1024} KB free")
        elif level == "E" and msg.strip() and not NOISE.search(msg):
            self.problem(now, clock, f"puck error: {tag}: {short(msg, 160)}")

    def end_ring(self, now: float, clock: str, how: str) -> None:
        r, self.ring = self.ring, None
        self.counts[f"alarms by {how}"] += 1
        heard = f" (heard: {', '.join(r['heard'][-4:])})" if r["heard"] and how == "tap" else ""
        self.say(clock, f"timer \"{r['label']}\" rang {now - r['now']:.1f} s, stopped by {how}{heard}")

    def check_alive(self, now: float) -> None:
        if self.last_seen is not None and not self.silent and now - self.last_seen > QUIET_S:
            self.silent = True
            self.say(datetime.now().strftime("%H:%M:%S"), f"no sign of life from the puck for {QUIET_S} s (unplugged, "
                     "crash-looping or off Wi-Fi)", problem=True)


def replay(watch: Watch, since: str) -> None:
    # "9:00" must become "09:00:00": the log is compared as text, so an unpadded hour matched nothing.
    parts = (since.split(":") + ["0", "0"])[:3]
    try:
        from_time = "%02d:%02d:%02d" % tuple(int(p) for p in parts)
    except ValueError:
        sys.exit(f"puck-watch: --since wants a time like 17:15, not {since!r}")
    now = 0.0
    for raw in run(REPLAY.replace("__SINCE__", from_time)).stdout:
        if m := re.match(r"(\d\d):(\d\d):(\d\d)(\.\d+)?", raw):
            now = int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + float(m[4] or 0)
        watch.line(now, raw)


def follow(watch: Watch, until: float | None) -> None:
    lost = False
    while until is None or time.time() < until:
        proc = run(LIVE)
        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ)
        os.set_blocking(proc.stdout.fileno(), False)
        # One decoder across reads: a µ or a ° split over two reads is not two broken characters.
        decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        rest = ""
        try:
            while until is None or time.time() < until:
                ready = sel.select(timeout=2)
                now = time.time()
                if ready:
                    data = proc.stdout.buffer.read()
                    if data == b"":
                        break  # ssh is gone
                    *lines, rest = (rest + decoder.decode(data or b"")).split("\n")
                    for raw in lines:
                        if raw.startswith("@start"):
                            # Whatever the remote managed to report: never crash the watch on it.
                            said = raw.split()
                            state = said[1] if len(said) > 1 else "unknown"
                            age = said[2] if len(said) > 2 and said[2].isdigit() else "0"
                            desk = int(age) < NO_DESK_PUCK_S
                            watch.last_seen = now - int(age) if desk else None
                            watch.say(datetime.now().strftime("%H:%M:%S"), f"{'watching again' if lost else 'watching Puck'}: "
                                      f"server {state}" + (f", desk puck last heard from {age} s ago" if desk else ""),
                                      problem=state != "active")
                            lost = False
                        else:
                            watch.line(now, raw)
                watch.check_alive(now)
        finally:
            proc.terminate()
        if until is None or time.time() < until:
            if not lost:
                watch.say(datetime.now().strftime("%H:%M:%S"), "lost the connection to Puck's server, retrying", problem=True)
            lost = True
            time.sleep(5)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--minutes", type=float, help="stop after this long, with a summary")
    p.add_argument("--since", metavar="HH:MM", help="replay today's logs from this time instead")
    args = p.parse_args()
    watch = Watch()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        if args.since:
            replay(watch, args.since)
        else:
            follow(watch, time.time() + args.minutes * 60 if args.minutes else None)
    except KeyboardInterrupt:
        pass
    finally:
        watch.summary()


if __name__ == "__main__":
    main()
