"""The builds there are: what they ran with `build` in front (build.py), and how it went.

Each is a file of its own in Puck's data folder, data/builds/20261231-151203-4711.json: the project, the command, when it
began and ended and how, and the end of what it wrote. `build` writes it and Puck only reads it (projects.py), so that one
is known of with Puck switched off meanwhile, too. The last KEPT of them stay. What was said of one to Puck, "tell me when
it's done", is in a file beside it.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path

from .config import DATA_DIR, SERVER_ROOT
from .record import write_private

log = logging.getLogger(__name__)

FOLDER = DATA_DIR / "builds"
KEPT = 50                # builds; those that still run; and as many of those that took a while, whatever small ones came after them
A_WHILE_S = 10.0
ASKED_S = 25 * 3600.0    # what was said about one to Puck is of no use this long after it has ended
WRONG = 12               # so many lines of one are kept that say what went wrong: the first, which may have been long before the end
LONG_S = 120.0           # long enough to have gone away meanwhile

RUNS, DONE, FAILED, STOPPED, CUT = "running", "done", "failed", "stopped", "cut off"

_NAME = re.compile(r"\d{8}-\d{6}-\d{1,8}\.json")


@dataclass(frozen=True)
class Build:
    id: str
    project: str = ""             # the name of its folder: "scale-driver"
    folder: str = ""              # ...where that is,
    at: str = ""                  # ...and where in it the command was run
    command: str = ""             # as it was typed
    began: float = 0.0
    ended: float = 0.0            # (0: not that anybody knows)
    code: int | None = None       # what it ended with; of one that a signal ended, minus that
    stopped: bool = False         # by whoever ran it
    gone: bool = False            # it ended with the connection, or with its terminal
    lines: tuple[str, ...] = ()   # the end of what it wrote
    wrong: tuple[str, ...] = ()   # ...and the first lines of it that say what went wrong
    tell: str = ""                # is Puck to tell them when it has ended? "yes": they want that. "no": they don't, or a
    #                               coding tool ran it. "long": it took minutes, and they may not have been there. "": it
    #                               isn't known yet, or neither. "told": they know
    task: str = ""                # ...and what they want to do then ("remind me to pour the next gel")
    pid: int = 0                  # of `build` itself,
    born: str = ""                # ...and which process of that number it was
    seen: float = 0.0             # when its file was last written

    @property
    def how(self) -> str:
        if not self.ended:
            return RUNS if self.born and _born(self.pid) == self.born else CUT
        return STOPPED if self.stopped else DONE if self.code == 0 else CUT if self.gone else FAILED

    @property
    def over(self) -> float:
        """When it ended, as far as anybody knows: one that was cut off, when it was last seen at it."""
        return self.ended or self.seen or self.began

    @property
    def took(self) -> float:
        return max(0.0, (time.time() if self.how == RUNS else self.over) - self.began)


def _stat(pid: int | str) -> list[str]:
    """What the kernel says of a process, from its state on: that, its parent, ... (proc(5)). [] for none."""
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8", errors="replace") as f:
            return f.read().rsplit(")", 1)[1].split()
    except (OSError, IndexError):
        return []


def _born(pid: int) -> str:
    """Which process has this number: when it began, by the kernel's count, in this run of the machine. "" for none."""
    its = _stat(pid)
    try:
        with open("/proc/sys/kernel/random/boot_id", encoding="utf-8") as f:
            return f"{f.read().strip()[:8]}/{its[19]}"
    except (OSError, IndexError):
        return ""


def _alive(pid: int, born: str) -> bool:
    return bool(its := _stat(pid)) and its[0] != "Z" and _born(pid) == born


def _family(pid: int) -> list[int]:
    """That process and all that it has started, and they in turn."""
    came_from: dict[int, int] = {}
    for name in os.listdir("/proc"):
        if name.isdigit() and (its := _stat(name)):
            came_from[int(name)] = int(its[1])
    got = [pid]
    for p in got:
        got += [child for child, parent in came_from.items() if parent == p]
    return got


_read: dict[str, tuple[tuple, Build]] = {}


def read() -> list[Build]:
    """The builds there are, the latest first. (A look at the files' dates, mostly.)"""
    try:
        there = os.listdir(FOLDER)
        names = sorted((n for n in there if _NAME.fullmatch(n)), reverse=True)
    except FileNotFoundError:
        return []
    except OSError as e:
        log.warning("couldn't look for builds: %s", e.strerror or e)
        return []
    out, asked = [], {n for n in there if n.endswith(".tell")}
    for name in names:
        path = FOLDER / name
        try:
            st = path.stat()
            mark = (str(path), st.st_ino, st.st_mtime_ns, st.st_size)
            if (had := _read.get(name)) is None or had[0] != mark:
                had = _read[name] = (mark, _of_record(json.loads(path.read_text(encoding="utf-8")), name[:-5], st.st_mtime))
        except FileNotFoundError:   # (the oldest goes when a new one is done)
            continue
        except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError) as e:   # (whatever is in there)
            log.warning("couldn't read the build %s: %s", name, type(e).__name__)
            continue
        b = had[1]
        if f"{b.id}.tell" in asked and time.time() - b.over < ASKED_S:
            tell, _, task = _asked(b.id).partition("\n")
            b = replace(b, tell=tell.strip() or b.tell, task=task.strip())
        out.append(b)
    for gone in _read.keys() - set(names):
        del _read[gone]
    return out


def _of_record(d: dict, bid: str, seen: float) -> Build:
    """One as it was written down. What isn't as it should be is a TypeError, ValueError or KeyError here, once, and not in
    whatever is asked next: a record with a number for its project had every question answered with "Sorry, something went
    wrong on my end." (a review, 2026-12-31)."""
    texts = {k: d.get(k, "") for k in ("project", "folder", "at", "command", "tell", "born")}
    began, ended, code = float(d["began"]), float(d.get("ended") or 0.0), d.get("code")
    if not all(isinstance(v, str) for v in texts.values()) or not (0 < began < 1e11 and 0 <= ended < 1e11):   # (no NaN either)
        raise ValueError("no record of a build")
    for k in ("project", "command"):   # (a name in no known writing can't be said, nor sent)
        texts[k] = _sound(texts[k])
    return Build(**texts, id=bid, began=began, ended=ended, code=None if code is None else int(code), stopped=d.get("stopped") is True, gone=d.get("gone") is True,
                 lines=tuple(_sound(str(line)) for line in d.get("lines") or ()), wrong=tuple(_sound(str(w)) for w in d.get("wrong") or ()),
                 pid=int(d.get("pid") or 0), seen=seen)


def _sound(text: str) -> str:
    return text.encode("utf-8", "replace").decode("utf-8")


def _asked(bid: str) -> str:
    """What was said about it to Puck since it began ("tell me when it's done"), or that they were told: beside its file,
    which `build` writes."""
    try:
        return (FOLDER / f"{bid}.tell").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def ask_for(b: Build, tell: str, task: str = "") -> None:
    """Puck is to tell them when this one has ended ("yes"), or not to ("no"), or has ("told"). task: what they want to do then."""
    if b.tell != tell or b.task != task:
        write_private(FOLDER / f"{b.id}.tell", f"{tell}\n{' '.join(task.split())}".strip())


def prune(new: str = "") -> None:
    """The last KEPT stay, and those that still run: a night's work was forgotten after fifty short ones (2026-12-31). So was all
    that came before an `xargs -n1 build ...`. new: ...and this one, though its date be older than theirs, by a clock that was wrong."""
    names = sorted((n for n in os.listdir(FOLDER) if _NAME.fullmatch(n)), reverse=True)
    if len(names) > KEPT:
        older = {b.id: b for b in read()[KEPT:]}
        long = [bid for bid, b in older.items() if b.took >= A_WHILE_S][:KEPT]
        for bid in [n[:-5] for n in names[KEPT:]]:
            if bid != new and bid not in long and not (bid in older and older[bid].how == RUNS):
                for old in (FOLDER / f"{bid}.json", FOLDER / f"{bid}.tell"):
                    old.unlink(missing_ok=True)


# ---- where they are ----

def projects_folder() -> Path:
    """Where their projects are: PUCK_PROJECTS, or beside the server (/data/puck/projects on a Tiiny box)."""
    return Path(os.environ.get("PUCK_PROJECTS") or SERVER_ROOT.parent / "projects").expanduser()


def project_of(folder: Path) -> tuple[str, Path]:
    """The project that a folder is part of, by its name, and where that is: one in the projects folder; else the nearest
    folder that is a repository; else this one. ("", folder) where that would be no name: their home, or all of them."""
    root = projects_folder()
    with contextlib.suppress(OSError):
        root = root.resolve()
    if folder == root or folder == Path.home() or folder == Path(folder.anchor):
        return "", folder
    if root in folder.parents:
        name = folder.relative_to(root).parts[0]
        return name, root / name
    for up in (folder, *folder.parents):
        if os.path.exists(up / ".git") and up != Path.home():
            return up.name, up
    return folder.name, folder
