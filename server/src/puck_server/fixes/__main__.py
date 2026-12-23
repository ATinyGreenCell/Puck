"""Puck's fixes to its own code, from the command line (tools/puck fixes ...):

    list                     every fix, and what came of it
    show ID                  one fix: what it does, its checks, its patch
    decline ID [--why TEXT]  set a waiting fix aside (it isn't drafted again)
    undo [ID]                take a shipped fix out again (the last one, unless named); then restart Puck
    try "SENTENCE" KIND      draft a fix for one sentence now (it waits for your approval like the night's)
    export                   the shipped fixes not in the repository yet, as JSON (tools/puck-fixes-pull)
    pulled ID [--undo]       mark one as taken into the repository (tools/puck-fixes-pull)
    unpulled                 exit 1, saying which, when a fix here isn't in the repository (tools/box-install)

There is no "approve": a fix is approved on your watch's screen, never from here nor by voice.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from . import all_fixes, decline, export, folder, get, mark_pulled, out_of_git, undo


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tools/puck fixes", description="Puck's fixes to its own code.")
    sub = p.add_subparsers(dest="verb", required=True)
    sub.add_parser("list")
    s = sub.add_parser("show")
    s.add_argument("id")
    d = sub.add_parser("decline")
    d.add_argument("id")
    d.add_argument("--why", default="declined from the command line")
    u = sub.add_parser("undo")
    u.add_argument("id", nargs="?")
    t = sub.add_parser("try")
    t.add_argument("sentence")
    t.add_argument("kind")
    t.add_argument("--no-suite", action="store_true", help="only test_learned and test_commands (quicker)")
    sub.add_parser("export")
    pl = sub.add_parser("pulled")
    pl.add_argument("id")
    pl.add_argument("--undo", action="store_true")
    sub.add_parser("unpulled")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    if args.verb == "list":
        fixes = all_fixes()
        if not fixes:
            print(f"No fixes yet ({folder()}).")
        for f in fixes:
            extra = f"  ({f.why})" if f.why else ""
            git = "" if f.state not in ("shipped", "undone") else ("  in git" if f.pulled else "  NOT in git yet")
            print(f"  {f.id:18} {f.state:9} {f.title}{extra}{git}")
        return 0
    if args.verb == "show":
        f = get(args.id)
        if f is None:
            print(f"No fix {args.id}.", file=sys.stderr)
            return 1
        print(f"{f.title}\n  said {f.day} {f.at}: {f.heard!r}\n  meant: {f.meant}\n  state: {f.state}"
              f"{' (' + f.why + ')' if f.why else ''}\n  checks: {f.checks.get('said', '')}\n  drafted {f.made} by "
              f"{f.model} in {f.seconds:.0f} s\n")
        print((folder() / f.id / "patch.diff").read_text(encoding="utf-8"))
        return 0
    if args.verb == "decline":
        why = decline(args.id, args.why)
        print(why or f"Declined {args.id}.")
        return 1 if why else 0
    if args.verb == "undo":
        why = undo(args.id)
        print(why or "Taken out. Restart Puck to take that in (sudo systemctl restart puck, on the box).")
        return 1 if why else 0
    if args.verb == "try":
        from .. import notebook, review
        from . import _night
        notebook.NOTEBOOK_DIR = review.notebook_dir()   # (the server's notebook, where the routines are)
        case = _night.Case(args.sentence, args.kind, "", "")
        if not _night.still_open(case):
            print(f"Puck understands that as {args.kind} already.")
            return 0
        made = _night.run_one(case, whole_suite=not args.no_suite)
        print(f"Drafted {made.id}: waiting for your approval on the watch." if made else "No fix got through.")
        return 0 if made else 1
    if args.verb == "export":
        print(json.dumps(export(), ensure_ascii=False))
        return 0
    if args.verb == "pulled":
        return 0 if mark_pulled(args.id, undo=args.undo) else 1
    if args.verb == "unpulled":
        left = out_of_git()
        for f in left:
            print(f"  {f.id}  {f.state}  {f.title}")
        return 1 if left else 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
