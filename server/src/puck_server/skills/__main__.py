"""Puck's skills, on the machine Puck runs on (tools/puck runs this there, with Puck's own settings):

    tools/puck skills list              every skill: Puck's own, your routines, yours that run, and yours that wait
                                        (drafts from your wishes among them), with why
    tools/puck skills show NAME         one of yours, whole, with its hash and whether it is approved
    tools/puck skills approve NAME      approve that exact file: it is shown to you first, then you type yes
    tools/puck skills revoke NAME       stop loading it (the running server lets go of it within seconds)
    tools/puck skills decline NAME      say no to a draft: its file is deleted, and its wish says you declined it
    tools/puck skills draft [--wish N] [--try] [--now]
                                        draft skills from the wish list now, as the night does (skills/_draft.py)
    tools/puck skills try "SENTENCE"    what would answer that sentence: one of Puck's commands, a skill, or the model
    tools/puck skills needs             what a skill may say it needs

Over ssh, approving needs a terminal to type yes into: PUCK_TTY=1 tools/puck skills approve NAME.
"""

import argparse
import logging
import sys

from .. import commands, notebook, routines, wishes
from ..situation import NEEDS, PREFIXED
from . import (NAME, TRIED_AGAIN, Registry, Skill, approvals_locked, approve, approved_file, file_hash, read_approved,
               read_file, readable, registry, revoke, was_read, write_approved, yours_dir)


log = logging.getLogger(__name__)
SHUT_IN = "turned on by voice, unread: no files, network or other programs until you approve it here"

def _registry() -> Registry:
    from .. import review
    notebook.NOTEBOOK_DIR = review.notebook_dir()   # (the server's notebook, where the routines are)
    reg = Registry(yours=yours_dir(), approved=approved_file(), routines=True)
    reg.refresh(force=True)
    return reg


def _is_draft(name: str) -> bool:
    """Did Puck draft this file of yours (its first line says so)? Read as words only."""
    from ._draft import is_draft
    try:
        return is_draft(read_file(yours_dir() / f"{name}.py")[:200].decode("utf-8", "replace"))
    except (OSError, ValueError):
        return False


def _drafted_from(name: str) -> "wishes.Wish | None":
    """The wish a draft of that name came from, as your wish list says (None if it doesn't)."""
    return wishes.draft_of(name)


def _list() -> int:
    reg = _registry()
    print("Puck's own:")
    for s in reg.all():
        if s.origin == "puck":
            print(f"  {s.name:22} {s.said}")
    taught = [s for s in reg.all() if s.origin == "routine"]
    if taught or reg.routine_trouble:
        print(f"\nYour routines, in {routines.path()}:")
        for s in taught:
            print(f"  {s.examples[0]:22} runs     {s.said}")
        for trigger, why in sorted(reg.routine_trouble.items()):
            print(f"  {trigger:22} can't    {why}")
    print(f"\nYours, in {reg.yours}:")
    mine = [s for s in reg.all() if s.origin == "yours"]
    if not mine and not reg.waiting:
        print("  none yet: put NAME.py there, then tools/puck skills approve NAME")
    for s in mine:
        print(f"  {s.name:22} runs     {s.said}" + (f"   ({SHUT_IN})" if s.run.worker.confined else ""))
    for name, why in sorted(reg.waiting.items()):
        draft = why == "not approved yet" and _is_draft(name)
        wish = _drafted_from(name) if draft else None
        print(f"  {name:22} waits    " + (f"a draft from your wish \"{_printable(wish.text)}\": read it, then approve or "
                                         "decline it" if wish else "a draft from your wish list: read it, then approve or "
                                         "decline it" if draft else why))
    reg.stop()
    return 0


def _show(name: str) -> tuple[int, bytes | None]:
    """Print the file as it will run. One that could show something other than what runs -- not UTF-8, another
    encoding declared, a character that hides text -- is printed with every such character spelled out, and can't
    be approved."""
    path = yours_dir() / f"{name}.py"
    try:
        source = read_file(path)
    except (OSError, ValueError) as e:
        print(f"{path}: {getattr(e, 'strerror', None) or e}", file=sys.stderr)
        return 1, None
    text, why = readable(source)
    if text is not None and _is_draft(name) and (wish := _drafted_from(name)) is not None:
        print(f"── drafted from your wish (wished {wish.wished or 'some time'}): {_printable(wish.text)}")
    print(f"── {path}")
    shown = text if text is not None else source.decode("utf-8", "backslashreplace")
    for i, line in enumerate(shown.splitlines(), 1):
        print(f"{i:4}  " + "".join(ch if ch.isprintable() or ch == "\t" else f"\\u{ord(ch):04x}" for ch in line))
    if text is None:
        print(f"── it can't be approved: {why}", file=sys.stderr)
        return 1, None
    digest = file_hash(source)
    entry = read_approved().get(name)
    state = "not approved" if entry is None else "changed since you approved it" if entry["sha256"] != digest else \
        f"approved {entry.get('at', '')[:19]}" + ("" if was_read(entry, text) else f"; {SHUT_IN}")
    print(f"── sha256 {digest}  ({state})")
    return 0, source


def _approve(name: str, yes: bool) -> int:
    status, source = _show(name)
    if source is None:
        return status
    if not yes:
        if not sys.stdin.isatty():
            print("\nNothing approved: there's no terminal to type yes into. Read it above, then run this again with "
                  "PUCK_TTY=1 (over ssh), or with --yes.", file=sys.stderr)
            return 1
        if input("\nApprove this exact file? It will run on this machine, as Puck, in a process of its own. "
                 "Type yes: ").strip().lower() != "yes":
            print("Not approved.")
            return 1
    from .. import review
    notebook.NOTEBOOK_DIR = review.notebook_dir()
    skill, why = turn_on(name, source)   # what was shown is what is approved: a file changed since then won't load
    if skill is None:
        print(f"Not approved, as it won't load: {why}", file=sys.stderr)
        return 1
    print(f"Approved. Puck loads it within seconds: \"{skill.said}\". Try: {skill.examples[0]!r}")
    return 0


def turn_on(name: str, source: bytes, how: str = "read") -> "tuple[Skill | None, str]":
    """Approve your skill NAME, these bytes of it, and see whether it loads: (it, ''), and its wish ticked off -- or
    (None, why not), and the approval taken back. One way for a yes typed and one said aloud: that one had said "It's
    on" of a skill that couldn't load, and left the wish of one that could waiting for you to approve it
    (2026-12-22)."""
    server = registry()   # (with your skills in it only where the server runs: there it answers at once)
    reg = server if server.yours is not None else Registry(yours=yours_dir(), approved=approved_file(), routines=True)
    before = read_approved().get(name)
    digest = approve(name, source, how=how)
    try:
        reg.refresh(force=True)
        skill = next((s for s in reg.all() if s.name == name and s.origin == "yours"), None)
        why = reg.waiting.get(name, "its file has gone").removesuffix(TRIED_AGAIN)
    finally:
        if reg is not server:
            reg.stop()
    if skill is None:
        with approvals_locked():
            approved = read_approved()
            if approved.get(name, {}).get("sha256") == digest:
                del approved[name]
                write_approved(approved | ({name: before} if before is not None else {}))
        return None, why
    if _is_draft(name) and (wish := _drafted_from(name)) is not None:   # (granted: ticked off the wish list)
        wishes.note(wish.key, "Granted", name, draft=name)
    return skill, ""


def decline_draft(name: str) -> str:
    """No to a draft: its file goes (and its approval, if it had one), and its wish says so. What came of it, in words
    (said by Puck when it is declined by voice: session._fixes)."""
    from ._draft import forget_drafted
    if not NAME.fullmatch(name) or not _is_draft(name):
        return f"{name} isn't a draft from your wish list, so I left it alone."
    wish = _drafted_from(name)
    revoke(name)
    try:
        (yours_dir() / f"{name}.py").unlink()
    except OSError as e:
        log.error("couldn't delete the draft %s: %s", name, e)
        return f"I couldn't delete the draft {name}."
    forget_drafted(name)
    if wish is not None and wishes.note(wish.key, "Declined", f"you said no to {name}", draft=name):
        return (f"Declined: {name.replace('_', ' ')} is deleted, and your wish list says so. Make the wish again, in "
                "other words, for another try.")
    return f"Declined: {name.replace('_', ' ')} is deleted."


def _decline(name: str) -> int:
    from .. import review
    notebook.NOTEBOOK_DIR = review.notebook_dir()
    said = decline_draft(name)
    print(said, file=sys.stdout if said.startswith("Declined") else sys.stderr)
    return 0 if said.startswith("Declined") else 1


def _printable(text: str) -> str:
    return "".join(ch if ch.isprintable() else "?" for ch in text)


def _try(sentence: str) -> int:
    cmd = commands.parse(sentence)
    if cmd is not None:
        print(f"Puck's own command answers it: {cmd.kind}")
        return 0
    reg = _registry()
    skill = reg.match(sentence)
    reg.stop()
    print(f"the {skill.called} ({skill.origin}) answers it" if skill else "no command or skill: the model answers it")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tools/puck skills", description="Puck's skills: drop-in abilities.")
    sub = p.add_subparsers(dest="what", required=True)
    sub.add_parser("list")
    for verb in ("show", "revoke", "decline"):
        sub.add_parser(verb).add_argument("name")
    a = sub.add_parser("approve")
    a.add_argument("name")
    a.add_argument("--yes", action="store_true", help="approve without asking (read it first)")
    sub.add_parser("try").add_argument("sentence")
    sub.add_parser("needs")
    if argv is None:
        argv = sys.argv[1:]
    if argv[:1] == ["draft"]:   # (its own options: skills/_draft.py)
        from ._draft import main as draft
        return draft(argv[1:])
    sub.add_parser("draft", help="draft skills from the wish list now (see draft --help)")
    args = p.parse_args(argv)
    if getattr(args, "name", None) is not None and not NAME.fullmatch(args.name):
        print(f"{args.name!r} isn't a skill name: lower-case letters, digits and _", file=sys.stderr)
        return 2
    from .. import review
    notebook.NOTEBOOK_DIR = review.notebook_dir()   # (the server's notebook, for every verb: show had looked elsewhere)
    if args.what == "list":
        return _list()
    if args.what == "show":
        return _show(args.name)[0]
    if args.what == "approve":
        return _approve(args.name, args.yes)
    if args.what == "decline":
        return _decline(args.name)
    if args.what == "revoke":
        if revoke(args.name):
            print(f"{args.name} is no longer approved: Puck lets go of it within seconds.")
            return 0
        print(f"{args.name} wasn't approved.")
        return 1
    if args.what == "try":
        return _try(args.sentence)
    for need, said in NEEDS.items():
        print(f"  {need:14} {said}")
    for prefix, said in PREFIXED.items():
        print(f"  {prefix + ':NAME':14} {said}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
