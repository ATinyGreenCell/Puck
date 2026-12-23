"""Your machines, on the machine Puck runs on (tools/puck runs this there, with Puck's own settings):

    tools/puck machines list [--check]           every machine enrolled, and with --check how each is now
    tools/puck machines add ID --kind KIND --called NAME [--address A] [--alias NAME ...] [--act]
        opentrons   --address IP                    an OT-2 (port 31950 is assumed)
        prusalink   --netrc FILE|-                  a Prusa: PrusaLink's address and password, as prusalink keeps them
        elegoo      --address IP                    an Elegoo resin printer: asked what it is (SDCP discovery)
        reshape     [--group ID]                    the reShape incubator: its API key is asked for (or --token-stdin)
        computer    --address USER@HOST             one of yours with Puck's agent on it (tools/puck-enroll-computer)
        nanodrop    --address stick:NAME|local      a NanoDrop ND-1000, on a Puck stick (sticks.py) or on Puck's own USB
                    [--usb VID:PID]                 (2457:1002 unless said; its two paths are found by itself)
        box                                         the machine Puck runs on
    tools/puck machines scopes ID read|read,act|read,act,start   what Puck may do there (start: a printer's prints)
    tools/puck machines stage FILE --called NAME [--alias NAME ...] [--for ID]   a sliced print, waiting to be started
    tools/puck machines staged                    the prints waiting (prints.py)
    tools/puck machines unstage NAME              take one out of the queue
    tools/puck machines try ID                    how it is now, as Puck would say it
    tools/puck machines remove ID                 forget it, and its secrets
    tools/puck machines pubkey                    Puck's own SSH key for your computers (made the first time)
    tools/puck machines stick-key NAME [--replace]
                                                  a Puck stick's key, from stdin (softstick.py add does this).
                                                  --replace: though there is a stick by that name with another
    tools/puck machines sticks [--json]           the sticks Puck knows, and what each runs and has plugged into it
    tools/puck machines stick-update NAME         a stick's own program, over Wi-Fi: the new one from stdin
                                                  (tools/puck-stick update builds it and sends it here)
    tools/puck machines stick-back NAME           the stick runs the program it had before this one
    tools/puck machines stick-allow NAME VID:PID [VID:PID ...]
                                                  the USB devices the stick serves from now on, for another machine
    tools/puck machines stick-remove NAME         forget a stick's key: it can't connect any more

A secret -- a password, a token -- is never an argument (it would be in your shell's history and the process list):
it is read from a file, from stdin, or typed at a prompt that doesn't show it, and kept in <data>/machine-keys.json,
readable by Puck's user only.
"""

import argparse
import asyncio
import getpass
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import (ID, KINDS, Machine, Unreadable, keys_file, machines_file, read, remove, save, set_secret, ssh_dir,
               status, to_change)

NOT_BEGUN, NO = 2, 3     # how a stick's command ends, besides 0: nothing was asked of the stick, or Puck's own answer is no


def _netrc(text: str) -> dict:
    """{"host", "user", "password"} out of a netrc's first machine line."""
    words = text.split()
    out = {}
    for key, value in zip(words, words[1:]):
        if key == "machine" and "host" not in out:
            out["host"] = value
        elif key == "login" and "user" not in out:
            out["user"] = value
        elif key == "password" and "password" not in out:
            out["password"] = value
    return out


def _add(args) -> int:
    if not ID.fullmatch(args.id):
        print(f"{args.id!r} isn't a machine id: lower-case letters, digits, - and _", file=sys.stderr)
        return 2
    extra, secret, address = {}, {}, args.address or ""
    if args.kind == "prusalink":
        if not args.netrc:
            print("a Prusa needs --netrc FILE (or - for stdin): machine IP login maker password ...", file=sys.stderr)
            return 2
        text = sys.stdin.read() if args.netrc == "-" else open(args.netrc, encoding="utf-8").read()
        found = _netrc(text)
        if not found.get("password"):
            print("no password in that netrc", file=sys.stderr)
            return 2
        address = address or found.get("host", "")
        secret = {"user": found.get("user", "maker"), "password": found["password"]}
    elif args.kind == "reshape":
        token = sys.stdin.readline().strip() if args.token_stdin else \
            getpass.getpass("reShape API key (not shown): ").strip() if sys.stdin.isatty() else ""
        if not token:
            print("no key: give it with --token-stdin, or at the prompt (PUCK_TTY=1 over ssh)", file=sys.stderr)
            return 2
        secret = {"token": token}
        if args.group:
            extra["group"] = args.group
    elif args.kind == "nanodrop":
        if not (address == "local" or address.startswith("stick:")):
            print("a NanoDrop needs --address stick:NAME (a Puck stick) or --address local", file=sys.stderr)
            return 2
        from .usb import device_id
        try:
            device_id(args.usb)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
        extra = {"usb": args.usb.lower()}
    elif args.kind == "elegoo":
        from .instruments import discover_elegoo
        found = discover_elegoo(address)
        if not found.get("MainboardID"):
            print(f"no Elegoo printer answered at {address}", file=sys.stderr)
            return 1
        extra = {"mainboard": found["MainboardID"], "brand_id": found.get("Id", ""),
                 "model": found.get("MachineName", "")}
    if args.kind not in ("box", "reshape") and not address:
        print(f"a {args.kind} needs --address", file=sys.stderr)
        return 2
    m = Machine(id=args.id, called=args.called, kind=args.kind, address=address,
                scopes=("read", "act") if args.act else ("read",), aliases=tuple(args.alias or ()), extra=extra)
    if secret:
        to_change(keys_file())   # (before anything is written: if it can't be read, it isn't enrolled without its key)
    save(m)
    if secret:
        set_secret(m.id, secret)
    print(f"Enrolled {m.called} ({m.kind}{', ' + address if address else ''}), may {' and '.join(m.scopes)}.")
    return _try(m.id)


def _try(mid: str) -> int:
    m = next((k for k in read() if k.id == mid), None)
    if m is None:
        print(f"no machine {mid!r}", file=sys.stderr)
        return 1
    reading = asyncio.run(status(m))
    for line in reading.lines:
        print(f"  {line}")
    return 0 if reading.ok else 1


def _sticks(args) -> int:
    from . import sticks
    from .sticks import set_stick_key, stick_keys
    to_change(sticks.keys_file())
    if args.what == "sticks":
        return _list_sticks(args.json)
    if args.what in ("stick-update", "stick-back", "stick-allow"):
        return _stick_job(args)
    try:
        if args.what == "stick-remove":
            if args.name not in stick_keys():
                print(f"no stick {args.name!r}", file=sys.stderr)
                return 1
            set_stick_key(args.name, None)
            print(f"Forgot the stick {args.name}: it can't connect any more.")
            return 0
        key = sys.stdin.readline().strip().lower()
        if not args.replace and stick_keys().get(args.name, key) != key:
            print(f"There is a stick {args.name} already, with another key. With a new one here it can't connect any more, "
                  "until it is set up again by its cable (--replace, if so).", file=sys.stderr)
            return NO
        set_stick_key(args.name, key)
    except ValueError as e:
        print(e, file=sys.stderr)
        return 2
    print(f"Stick {args.name}: key kept (Puck's user only).")
    return 0


def _ask_server(path: str, data: bytes = b"", token: str = ""):
    """The answer of the Puck running on this machine: only it has the sticks' connections."""
    return urllib.request.urlopen(urllib.request.Request(
        f"http://127.0.0.1:{int(os.environ.get('PUCK_PORT') or 8000)}{path}", data=data,
        headers={"X-Puck-Debug": "1", "Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"}),
        timeout=900)


def _list_sticks(as_json: bool) -> int:
    from .sticks import stick_keys
    names = sorted(stick_keys())
    try:
        with _ask_server("/puck/local/sticks") as resp:
            now = {s["stick"]: s for s in json.loads(resp.read())["sticks"]}
    except (OSError, ValueError, KeyError):   # (not running, or one from before it could say)
        now = None
    if as_json:
        print(json.dumps({"running": now is not None, "sticks": {n: (now or {}).get(n) for n in names}}))
        return 0
    if not names:
        print("No stick is known yet: tools/puck-stick setup NAME, or softstick.py add NAME")
    for n in names:
        s = (now or {}).get(n)
        print(f"  {n:12} " + (_stick_said(s) if s else "not connected" if now is not None else ""))
    if names and now is None:
        print("Puck isn't running here, so nobody knows which are connected.")
    return 0


def _stick_said(s: dict) -> str:
    from .stickware import rev
    a, minutes = s.get("about"), int(time.time() - s["since"]) // 60
    what = f"{a['fw']} ({a['build']}) on an {a['chip']} {rev(a['rev'])}" + (", on trial" if a["trial"] else "") \
        + (f" (it went back to this from {a['not_kept']})" if a["not_kept"] else "") if a else s["fw"] or "?"
    there = ", ".join([f"{d['dev']} {d['product']}".strip() for d in s["devices"]]
                      + [f"{d['dev']} {d['product']}".strip() + ", which it doesn't serve (tools/puck-stick allow "
                         f"{s['stick']} {d['dev']})" for d in s.get("others") or []]) or "nothing plugged in"
    since = f"{minutes} min" if minutes < 120 else f"{minutes // 60} h" if minutes < 2880 else f"{minutes // 1440} days"
    return f"{what}, connected for {since}: {there}"


def _stick_job(args) -> int:
    from ..config import own_token
    from .stickware import MAX_IMAGE, read_image
    data, path, more = b"", args.what.removeprefix("stick-"), {"stick": args.name}
    if args.what == "stick-allow":
        more["devices"] = ",".join(args.devices)
    if args.what == "stick-update":
        data, path = sys.stdin.buffer.read(MAX_IMAGE + 1), "program"
        try:
            read_image(data)
        except ValueError as e:
            print(e, file=sys.stderr)
            return NOT_BEGUN
    begun = False
    try:
        with _ask_server(f"/puck/local/sticks/{path}?{urllib.parse.urlencode(more)}", data, own_token()) as resp:
            begun = True
            for line in resp:
                got = json.loads(line)
                print(f"{args.name}: {got['say']}", flush=True)
                if "ok" in got:
                    return 0 if got["ok"] else NO
    except (OSError, ValueError) as e:
        why = e.read(300).decode("utf-8", "replace").strip() if isinstance(e, urllib.error.HTTPError) else e
        if not begun:
            print(f"Puck, on its own machine, didn't do it: {why}", file=sys.stderr)
            return NOT_BEGUN
    print("Puck stopped in the middle of it. tools/puck machines sticks says how the stick is.", file=sys.stderr)
    return 1


def _pubkey() -> int:
    d = ssh_dir()
    d.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = d / "id_ed25519"
    if not key.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "puck-agent-only", "-f", str(key)],
                       check=True)
    print((d / "id_ed25519.pub").read_text().strip())
    return 0


def _refuses_shell(mid: str) -> int:
    """From here, ask the computer for a shell with Puck's key: it must answer with the agent's refusal, never run it."""
    from .computers import COMPUTER
    m = next((k for k in read() if k.id == mid), None)
    if m is None or m.kind != "computer":
        print(f"no computer {mid!r}", file=sys.stderr)
        return 1
    done = subprocess.run(COMPUTER.ssh_args(m, "sh -c id"), capture_output=True, text=True, timeout=20)
    if "uid=" in done.stdout or '"ok": false' not in done.stdout:
        print(f"!! {m.called} did not refuse a shell: check its ~/.ssh/authorized_keys line ({done.stdout[:80]!r})",
              file=sys.stderr)
        return 1
    print(f"{m.called} refused a shell, as it should: Puck's key runs the agent and nothing else.")
    return 0


def _prints(args) -> int:
    from . import prints
    if args.what == "stage":
        if args.printer and not any(k.id == args.printer for k in read()):
            print(f"no machine {args.printer!r}", file=sys.stderr)
            return 1
        try:
            job = prints.stage(Path(args.file), args.called, tuple(args.alias or ()), args.printer)
        except (OSError, ValueError) as e:
            print(e, file=sys.stderr)
            return 1
        starters = [k.called for k in read() if k.may("start") and (not job.printer or k.id == job.printer)]
        print(f"Waiting: {job.called} ({job.name}), {job.how_much()}, sliced for {job.model or '?'} with a "
              f"{job.nozzle or '?'} mm nozzle. " + (f"Say \"print {job.called} on {starters[0]}\" on your watch."
                                                  if starters else "No printer may start prints yet: tools/puck "
                                                                   "machines scopes ID read,act,start"))
        if job.replaced[0]:
            print(f"It takes the place of {job.replaced[0]} (staged {job.replaced[1]}), which was waiting already and "
                  "is in prints/started/ now, not printed.")
        return 0
    if args.what == "unstage":
        if prints.unstage(args.name):
            print(f"{args.name} is out of the queue.")
            return 0
        print(f"nothing called {args.name!r} is waiting", file=sys.stderr)
        return 1
    jobs = prints.kept()
    if not any(not j.sent for j in jobs):
        print("Nothing is waiting to print.")
    for j in jobs:
        print(f"  {j.name:32} {j.called:20} {j.how_much():36} {j.material or '?':5} for {j.printer or 'any'}"
              f"  (staged {j.staged or '?'}, {j.sha})")
        if j.going_to:
            print(f"      its file has been going up to {j.going_to} since {j.sent}")
        elif j.sent:
            print(f"      sent {j.sent}, and nobody can say whether it started: look at the printer. Ask Puck for it "
                  "by name to send it again, or unstage it.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tools/puck machines", description="The machines Puck may reach.")
    sub = p.add_subparsers(dest="what", required=True)
    sub.add_parser("list").add_argument("--check", action="store_true")
    a = sub.add_parser("add")
    a.add_argument("id")
    a.add_argument("--kind", required=True, choices=KINDS)
    a.add_argument("--called", required=True, help='as it is said: "Jacques", "the Prusa"')
    a.add_argument("--address", default="")
    a.add_argument("--alias", action="append", help="another name it answers to (again for more)")
    a.add_argument("--act", action="store_true", help="may act there too (lights, pausing a print)")
    a.add_argument("--netrc", help="a Prusa's PrusaLink credentials: a netrc file, or - for stdin")
    a.add_argument("--token-stdin", action="store_true", help="reShape: read the API key from stdin")
    a.add_argument("--group", help="reShape: the group your plates are in (the first one, otherwise)")
    a.add_argument("--usb", default="2457:1002", help="nanodrop: its USB vendor:product")
    s = sub.add_parser("scopes")
    s.add_argument("id")
    s.add_argument("scopes", choices=("read", "read,act", "read,act,start"))
    g = sub.add_parser("stage", help="put a sliced print in the queue, for Puck to start when you ask")
    g.add_argument("file")
    g.add_argument("--called", required=True, help='as it is said: "the P4 case"')
    g.add_argument("--alias", action="append", help="another name it answers to (again for more)")
    g.add_argument("--for", dest="printer", default="", help="the printer it is for (any that may start, otherwise)")
    sub.add_parser("staged")
    sub.add_parser("unstage").add_argument("name")
    for verb in ("try", "remove", "refuses-shell"):
        sub.add_parser(verb).add_argument("id")
    sub.add_parser("pubkey")
    k = sub.add_parser("stick-key")
    k.add_argument("name")
    k.add_argument("--replace", action="store_true")
    sub.add_parser("stick-remove").add_argument("name")
    sub.add_parser("sticks").add_argument("--json", action="store_true")
    sub.add_parser("stick-update").add_argument("name")
    sub.add_parser("stick-back").add_argument("name")
    other = sub.add_parser("stick-allow")
    other.add_argument("name")
    other.add_argument("devices", nargs="+")
    try:
        return _run(p.parse_args(argv))
    except Unreadable as e:
        print(e, file=sys.stderr)
        return 1


def _run(args) -> int:
    if args.what.startswith("stick"):
        return _sticks(args)
    to_change(machines_file())   # (one that can't be read is said as that, not as "no machine")
    if args.what == "list":
        machines = read()
        if not machines:
            print("No machine is enrolled yet: tools/puck machines add ...")
        for m in machines:
            print(f"  {m.id:12} {m.called:16} {m.kind:10} {m.address or '-':24} may {' and '.join(m.scopes)}"
                  + (f"  (also: {', '.join(m.aliases)})" if m.aliases else ""))
            if args.check:
                for line in asyncio.run(status(m)).lines[:2]:
                    print(f"      {line}")
        return 0
    if args.what == "add":
        return _add(args)
    if args.what == "scopes":
        m = next((k for k in read() if k.id == args.id), None)
        if m is None:
            print(f"no machine {args.id!r}", file=sys.stderr)
            return 1
        from dataclasses import replace
        save(replace(m, scopes=tuple(args.scopes.split(","))))
        print(f"{m.called} may now {' and '.join(args.scopes.split(','))}.")
        return 0
    if args.what in ("stage", "staged", "unstage"):
        return _prints(args)
    if args.what == "try":
        return _try(args.id)
    if args.what == "refuses-shell":
        return _refuses_shell(args.id)
    if args.what == "remove":
        if remove(args.id):
            print(f"Forgot {args.id}. (A computer still has Puck's line in its ~/.ssh/authorized_keys: delete it there "
                  "too, and Puck can't reach it at all.)")
            return 0
        print(f"no machine {args.id!r}", file=sys.stderr)
        return 1
    return _pubkey()


if __name__ == "__main__":
    sys.exit(main())
