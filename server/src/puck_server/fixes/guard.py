"""Run by systemd before every start of Puck (ExecStartPre): a fix Puck can't start with is put back as it was.

Standard library only, and never importing Puck: a fix that breaks Puck's code must not break this. Run as a file:

    python -I /data/puck/server/src/puck_server/fixes/guard.py

While a fix is being shipped (fixes.ship wrote active.json), each start is counted here, and what a run of Puck that
stopped in the middle of it (the power, a kill) hadn't put in yet is put in first. Puck confirms the fix once it has
been up for half a minute with all of it in (fixes.confirm_started) and active.json goes. Until then, a start beyond
the second means Puck didn't come up with the fix: its old files go back, the fix is marked failed, and Puck starts as
it was. An undo is finished, or put back, the same way. Whatever happens here, Puck is let start (exit 0).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

MOST_STARTS = 2   # (fixes.MOST_STARTS: kept in step by a test)
SERVER_ROOT = Path(__file__).resolve().parents[3]
PATHS = ("src/puck_server/commands.py", "tests/test_learned.py")   # (fixes.MAY_EDIT and LEARNED_TEST)
ID = re.compile(r"\d{8}-\d{4}-[a-z0-9]{1,8}")


def folder() -> Path:
    data = Path(os.environ.get("PUCK_DATA_DIR") or SERVER_ROOT / "data").expanduser()
    return Path(os.environ.get("PUCK_FIXES") or data / "fixes").expanduser()


def _write(path: Path, data: bytes, mode: int = 0o600) -> None:
    fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())   # (on the disk before it counts: a power cut leaves the old file or the new)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _copy(f: dict, which: str, fix_id: str) -> bytes | None:
    """One file as `which` ("before", "after") has it: from active.json's own copy, else the one kept beside the fix,
    whichever matches its hash. None for "no such file"; ValueError when neither does."""
    want = f[which]
    if not want:
        return None
    tried = []
    inline = f.get(f"{which}_b64")
    if isinstance(inline, str):
        try:
            tried.append(base64.b64decode(inline.encode(), validate=True))
        except ValueError:   # (damaged: the copy beside the fix will do, and wasn't looked at -- 2026-12-22)
            pass
    try:
        tried.append((folder() / fix_id / which / f["path"]).read_bytes())
    except OSError:
        pass
    for data in tried:
        if hashlib.sha256(data).hexdigest() == want:
            return data
    raise ValueError(f"no copy of {f['path']} as it was {which} matches its hash")


def _put_back(act: dict, which: str) -> int:
    """Every file the fix touched, as `which` has it, each checked against its hash: all read before any is written.
    Only over a file that is what the fix left there (or already as `which` has it): one that is anything else is not
    this fix's to put back, and is left alone -- a guard run against the wrong folder must never write over code.
    Returns how many were written (one already as `which` has it isn't written again)."""
    other = "after" if which == "before" else "before"
    planned = []
    for f in act["files"]:
        if f.get("path") not in PATHS:
            raise ValueError(f"a path no fix may touch: {f.get('path')!r}")
        target = SERVER_ROOT / f["path"]
        try:
            live = hashlib.sha256(target.read_bytes()).hexdigest()
        except FileNotFoundError:
            live = ""
        if live == f[which]:
            continue
        if live != f[other]:
            raise ValueError(f"{f['path']} isn't what the fix left there: left alone")
        planned.append((target, _copy(f, which, act["id"])))
    for target, data in planned:
        if data is None:
            target.unlink(missing_ok=True)
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            _write(target, data, target.stat().st_mode & 0o777 if target.exists() else 0o644)
    return len(planned)


def _finish(act: dict) -> str:
    """What a run of Puck stopped in the middle of -- putting a fix's files in, or taking them out -- finished before
    Puck starts, so that the run that confirms it has all of it: '' when there was nothing left to do. A ship stopped
    before its first file went in was confirmed by the next run, which said "The fix is in" with the old code running;
    an undo stopped half way was confirmed as undone with the fix's test still in (2026-12-21)."""
    if not isinstance(act.get("files"), list) or not act["files"]:
        return ""
    try:
        n = _put_back(act, "after" if act["action"] == "ship" else "before")
    except (OSError, ValueError) as e:   # (counted all the same: past MOST_STARTS, the old files go back, or stay)
        return f"; it couldn't be finished ({e})"
    return f"; {n} of its files {'put in' if act['action'] == 'ship' else 'taken out'} first" if n else ""


def _note(act: dict, state: str, why: str) -> None:
    """The fix's own record, when it can be read: best effort, as the files are what matter."""
    path = folder() / act["id"] / "fix.json"
    try:
        fix = json.loads(path.read_text(encoding="utf-8"))
        fix["state"], fix["why"] = state, why
        _write(path, json.dumps(fix, indent=1, ensure_ascii=False).encode())
    except (OSError, ValueError, TypeError) as e:
        print(f"puck fixes guard: couldn't note it in fix.json: {e}", file=sys.stderr)


def run() -> str:
    act_path = folder() / "active.json"
    try:
        act = json.loads(act_path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""
    except ValueError:
        act_path.unlink(missing_ok=True)
        return "active.json couldn't be read: taken away"
    if not isinstance(act, dict) or act.get("action") not in ("ship", "undo") or not ID.fullmatch(str(act.get("id"))):
        act_path.unlink(missing_ok=True)
        return "active.json didn't say what it should: taken away"
    act["starts"] = int(act.get("starts", 0)) + 1
    _write(act_path, json.dumps(act).encode())
    if act["starts"] <= MOST_STARTS:
        return f"fix {act['id']}: start {act['starts']} with it{_finish(act)}"
    if not isinstance(act.get("files"), list) or not act["files"]:
        act_path.unlink(missing_ok=True)
        return f"fix {act['id']}: active.json names no files: taken away"
    if act["action"] == "ship":
        _put_back(act, "before")
        state, why = "failed", "Puck didn't start with it, so its old files were put back"
    else:
        _put_back(act, "after")
        state, why = "shipped", "Puck didn't start without it, so it was put back in"
    _note(act, state, why)
    act_path.unlink(missing_ok=True)
    return f"fix {act['id']}: {why}"


def main() -> int:
    try:
        said = run()
    except Exception as e:  # noqa: BLE001 -- Puck starts whatever happens here
        said = f"couldn't look after the fix being shipped: {type(e).__name__}: {e}"
    if said:
        print(f"puck fixes guard: {said}", file=sys.stderr, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
