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
        simpliamp   --address HOST|stick:NAME       an Applied Biosystems SimpliAmp, with the program it came with
        puckos      --address HOST|stick:NAME       any instrument that runs PuckOS (puckos/): the key on its page about Puck
                                                    is asked for. Puck learns from it what it is and what it can do
        box                                         the machine Puck runs on
        One that speaks TCP (see PUCKIFY.md) takes --address HOST[:PORT] on the home network, or
        stick:NAME[/HOST][:PORT] when its Ethernet cable goes into a stick. One that wants a key or a code to let Puck
        in is asked for it as the reShape is.
    tools/puck machines scopes ID read|read,act|read,act,start   what Puck may do there (start: a printer's prints,
                                                  or by voice a protocol that is kept on a PuckOS instrument)
    tools/puck machines stage FILE --called NAME [--alias NAME ...] [--for ID]   a sliced print, waiting to be started
    tools/puck machines staged                    the prints waiting (prints.py)
    tools/puck machines unstage NAME              take one out of the queue
    tools/puck machines try ID                    how it is now, as Puck would say it
    tools/puck machines knock ADDRESS PORT [PORT ...]
                                                  which of these TCP ports of a machine answer, and what each says before
                                                  it is asked anything: nothing is sent to it (ADDRESS as above)
    tools/puck machines knock ADDRESS PORT --ask LINE [--ask LINE ...]
                                                  one port, and what it answers to each of these lines: for the question
                                                  that says what it is, before anybody has a driver for it
                                                  (--tls, with either: for a port that speaks only encrypted)
    tools/puck machines tunnel ADDRESS PORT       a connection to a machine for a program of your own: what comes on stdin
                                                  goes to it, byte for byte, and what it says to stdout. How to have a port
                                                  here lead there: socat TCP-LISTEN:7000,bind=localhost,fork EXEC:"tools/puck
                                                  machines tunnel stick:bench 7000"
    tools/puck machines remove ID                 forget it, and its secrets
    tools/puck machines pubkey                    Puck's own SSH key for your computers (made the first time)
    tools/puck machines stick-key NAME [--replace]
                                                  a Puck stick's key, from stdin (softstick.py add does this).
                                                  --replace: though there is a stick by that name with another
    tools/puck machines sticks [--json]           the Puck net: the sticks Puck knows, what each runs, and what is on it
    tools/puck machines stick-update NAME         a stick's own program, over Wi-Fi: the new one from stdin
                                                  (tools/puck-stick update builds it and sends it here)
    tools/puck machines sticks-update             the same for all of them (tools/puck-stick update --all): one program for
                                                  each type of board and chip, from stdin, behind a line that says how long
                                                  each is: {"programs": [BYTES, ...]}. Each stick is given its own by
                                                  itself, now or when it is there again
    tools/puck machines stick-back NAME           the stick runs the program it had before this one
    tools/puck machines stick-allow NAME VID:PID [VID:PID ...]
                                                  the USB devices the stick serves from now on, for another machine
    tools/puck machines stick-ethernet NAME on|off|ADDRESS/BITS
                                                  use the stick's Ethernet socket, or don't. on: it finds out what the
                                                  cable leads to. ADDRESS/BITS, 192.168.0.1/24: the stick's own address
                                                  beside a machine that has a fixed one
    tools/puck machines stick-remove NAME         forget a stick's key: it can't connect any more

A secret -- a password, a token -- is never an argument (it would be in your shell's history and the process list):
it is read from a file, from stdin, or typed at a prompt that doesn't show it, and kept in <data>/machine-keys.json,
readable by Puck's user only.
"""

import argparse
import asyncio
import contextlib
import getpass
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import (ID, Machine, Reading, Unreadable, keys_file, machines_file, read, remove, save, set_secret, ssh_dir,
               status, to_change)
from .kinds import Kind, known_kinds

NOT_BEGUN, NO = 2, 3     # how a stick's command ends, besides 0: nothing was asked of the stick, or Puck's own answer is no
ANSWERS_S = 2.0          # a tunnel, once there is no more to send: until the machine has been quiet for so long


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


def _reached(kind: Kind, address: str, usb: str) -> dict:
    """What is kept of a machine on USB or Ethernet besides its address, which has to be one its driver can use.
    ValueError, in words."""
    if kind.usb and (address == "local" or re.fullmatch(r"stick:[a-z0-9_-]+", address)):
        from .usb import device_id
        device_id(usb or kind.usb)
        return {"usb": (usb or kind.usb).lower()}
    if not kind.port or not address:
        raise ValueError(f"a {kind.id} needs --address: {kind.address}")
    from .wire import address as reads
    reads(address, kind.port)
    return {}


def _add(args) -> int:
    if not ID.fullmatch(args.id):
        print(f"{args.id!r} isn't a machine id: lower-case letters, digits, - and _", file=sys.stderr)
        return 2
    extra, secret, address, kind = {}, {}, args.address or "", known_kinds()[args.kind]
    if args.token_stdin and not kind.secret:   # (it was dropped without a word, and they thought Puck had it)
        print(f"a {kind.id} is reached without a key: Puck has no use for that one", file=sys.stderr)
        return 2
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
        if args.group:
            extra["group"] = args.group
    elif kind.usb or kind.port:
        try:
            extra = _reached(kind, address, args.usb)
        except ValueError as e:
            print(e, file=sys.stderr)
            return 2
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
    if kind.secret:
        token = sys.stdin.readline().strip() if args.token_stdin else \
            getpass.getpass(f"{args.called}, {kind.secret} (not shown): ").strip() if sys.stdin.isatty() else ""
        if not token:
            print(f"{kind.secret}? Give it with --token-stdin, or at the prompt (PUCK_TTY=1 over ssh)", file=sys.stderr)
            return 2
        secret = {"token": token}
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
    reading = _how(m)
    for line in reading.lines:
        print(f"  {line}")
    return 0 if reading.ok else 1


def _how(m: Machine) -> Reading:
    """How it is now. The Puck that is running asks it: only that one has the sticks, and knows whether it is in the middle
    of something there (a second connection to a block that was being heated: the review of 2026-12-23)."""
    from ..config import own_token
    try:
        with _ask_server(f"/puck/local/try?{urllib.parse.urlencode({'id': m.id})}", token=own_token()) as resp:
            got = json.loads(resp.read())
        return Reading([str(line) for line in got["lines"]], ok=got["ok"] is True)
    except (OSError, ValueError, KeyError, TypeError):   # (not running, or it doesn't know this kind yet: asked from here)
        return asyncio.run(status(m))


def _knock(args) -> int:
    from ..config import own_token
    lines = args.ask or []
    asks = urllib.parse.urlencode([("address", args.address), *(("port", p) for p in args.ports),
                                   *(("ask", line) for line in lines), *([("tls", "1")] if args.tls else [])])
    try:
        with _ask_server(f"/puck/local/knock?{asks}", token=own_token()) as resp:
            found = json.loads(resp.read())["ports"]
    except (OSError, ValueError, KeyError) as e:
        why = e.read(300).decode("utf-8", "replace").strip() if isinstance(e, urllib.error.HTTPError) else e
        print(f"Puck, on its own machine, couldn't try: {why}", file=sys.stderr)
        return NOT_BEGUN
    for k in found:
        how = f" ({k['how']})" if k.get("how") else ""
        print(f"  {k['port']:5}  {f'answers{how}: ' if k['answers'] else ''}{k['words']}")
        for line, said in zip(lines, k.get("said") or []):
            print(f"         {line!r}: {said}")
    return 0 if any(k["answers"] for k in found) else 1


def _tunnel(args) -> int:
    from aiohttp import ClientError
    try:
        return asyncio.run(_passed_on(f"/puck/local/wire?{urllib.parse.urlencode({'address': args.address, 'port': args.port})}"))
    except (OSError, ClientError) as e:
        print(f"Puck, on its own machine, didn't open it: {e}", file=sys.stderr)
        return NOT_BEGUN


async def _passed_on(path: str) -> int:
    """stdin to the machine, and what it says to stdout, until either ends. (When it is stdin, the machine may still be
    answering: for as long as something comes.)"""
    import aiohttp
    from ..config import own_token
    loop, last, through = asyncio.get_running_loop(), time.monotonic(), False

    async def heard_out() -> None:
        while time.monotonic() - last < ANSWERS_S:
            await asyncio.sleep(0.1)
        await ws.close()

    def read() -> None:
        with contextlib.suppress(RuntimeError, ConnectionError, OSError, ValueError):      # (it is over, at the other end)
            while data := sys.stdin.buffer.read1(16_384):
                asyncio.run_coroutine_threadsafe(ws.send_bytes(data), loop).result()
            asyncio.run_coroutine_threadsafe(heard_out(), loop)
    async with aiohttp.ClientSession(headers={"X-Puck-Debug": "1", "Authorization": f"Bearer {own_token()}"}) as http, \
            http.ws_connect(f"http://127.0.0.1:{_port()}{path}", max_msg_size=0) as ws:
        async for msg in ws:
            last = time.monotonic()
            if msg.type is aiohttp.WSMsgType.BINARY:
                sys.stdout.buffer.write(msg.data)
                sys.stdout.buffer.flush()
            elif msg.type is aiohttp.WSMsgType.TEXT:
                print(msg.data, file=sys.stderr, flush=True)
                if not through and msg.data.startswith("through to "):
                    through = True
                    threading.Thread(target=read, daemon=True).start()
    return 0 if through else 1


def _sticks(args) -> int:
    from . import sticks
    from .sticks import set_stick_key, stick_keys
    to_change(sticks.keys_file())
    if args.what == "sticks":
        return _list_sticks(args.json)
    if args.what == "sticks-update":
        return _net_update()
    if args.what in ("stick-update", "stick-back", "stick-allow", "stick-ethernet"):
        return _stick_job(args)
    try:
        if args.what == "stick-remove":
            if args.name not in stick_keys():
                print(f"no stick {args.name!r}", file=sys.stderr)
                return 1
            set_stick_key(args.name, None)
            with contextlib.suppress(OSError, ValueError):       # (the Puck that runs forgets what it knew of it, too)
                _ask_server("/puck/local/sticks").close()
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


def _port() -> int:
    return int(os.environ.get("PUCK_PORT") or 8000)


def _ask_server(path: str, data: bytes = b"", token: str = ""):
    """The answer of the Puck running on this machine: only it has the sticks' connections."""
    return urllib.request.urlopen(urllib.request.Request(
        f"http://127.0.0.1:{_port()}{path}", data=data,
        headers={"X-Puck-Debug": "1", "Authorization": f"Bearer {token}", "Content-Type": "application/octet-stream"}),
        timeout=900)


def _list_sticks(as_json: bool) -> int:
    from . import sticknet
    from .sticks import FIRST_BOARD, stick_keys
    names = sorted(stick_keys())
    try:
        net = sticknet.read()
    except OSError as e:
        print(f"What the Puck net is to run can't be read just now: {e}", file=sys.stderr)
        return NOT_BEGUN
    try:
        with _ask_server("/puck/local/sticks") as resp:
            now = {s["stick"]: s for s in json.loads(resp.read())["sticks"]}
    except (OSError, ValueError, KeyError):   # (not running, or one from before it could say)
        now = None
    if as_json:
        print(json.dumps({"running": now is not None, "sticks": {n: (now or {}).get(n) for n in names},
                          "seen": {n: net["seen"][n] for n in names if n in net["seen"]}}))
        return 0
    if not names:
        print("No stick is on the Puck net yet: tools/puck-stick setup NAME, or softstick.py add NAME")
    for n in names:
        s, was = (now or {}).get(n), net["seen"].get(n)
        how = _stick_said(s) if s else "not connected" if now is not None else "?"
        if was and not s:
            how += f"; it was last there {_long(int(time.time() - was['at']) // 60)} ago, running {_stick_runs(was)}"
        coming = sticknet.said(net, n, s and s.get("about") and {"board": FIRST_BOARD, **s["about"]}, now or ())
        print(f"  {n:12} {how}" + (f"; {coming}" if coming else ""))
    if names and now is None:
        print("Puck isn't running here, so nobody knows which are connected.")
    return 0


def _long(minutes: int) -> str:
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h" if minutes < 2880 else f"{minutes // 1440} days"


def _stick_runs(a: dict) -> str:
    from .stickware import FIRST_BOARD, rev
    return f"{a['fw']} ({a['build']}) on a {a.get('board', FIRST_BOARD)}, {a['chip']} {rev(a['rev'])}"


def _stick_said(s: dict) -> str:
    from .sticks import wire_said
    a = s.get("about")
    what = _stick_runs(a) + (", on trial" if a["trial"] else "") \
        + (f" (it went back to this from {a['not_kept']})" if a["not_kept"] else "") if a else s["fw"] or "?"
    there = ", ".join([f"{d['dev']} {d['product']}".strip() for d in s["devices"]]
                      + [f"{d['dev']} {d['product']}".strip() + ", which it doesn't serve (tools/puck-stick allow "
                         f"{s['stick']} {d['dev']})" for d in s.get("others") or []]) or "nothing plugged in"
    return f"{what}, connected for {_long(int(time.time() - s['since']) // 60)}: {there}" \
        + (f"; {wire_said(s['wire'])}" if s.get("wire") else "")


def _stick_job(args) -> int:
    from .stickware import MAX_IMAGE, read_image
    data, path, more = b"", args.what.removeprefix("stick-"), {"stick": args.name}
    if args.what == "stick-allow":
        more["devices"] = ",".join(args.devices)
    if args.what == "stick-ethernet":
        more["to"] = args.to
    if args.what == "stick-update":
        data, path = sys.stdin.buffer.read(MAX_IMAGE + 1), "program"
        try:
            read_image(data)
        except ValueError as e:
            print(e, file=sys.stderr)
            return NOT_BEGUN
    return _told_as_it_goes(path, more, data, f"{args.name}: ")


def _net_update() -> int:
    """All of a set are here and looked at before Puck is sent the first, and Puck goes by none of them before it has all."""
    from .sticknet import ALL
    from .stickware import MAX_IMAGE, read_image
    images = []
    try:
        for size in json.loads(sys.stdin.buffer.readline(10_000))["programs"]:
            if type(size) is not int or not 0 < size <= MAX_IMAGE:
                raise ValueError(f"a stick's program can't be {size!r} bytes long")
            images.append(read_image(sys.stdin.buffer.read(size)))
    except (ValueError, KeyError, TypeError, RecursionError) as e:
        print(f"those aren't programs for the net: {e}", file=sys.stderr)
        return NOT_BEGUN
    for image in images:
        if done := _told_as_it_goes("program", {"stick": ALL}, image.data):
            return NOT_BEGUN if done == NO else done
    return _told_as_it_goes("program", {"stick": ALL}, json.dumps({"builds": [i.build for i in images]}).encode())


def _told_as_it_goes(path: str, more: dict, data: bytes, who: str = "") -> int:
    from ..config import own_token
    begun = False
    try:
        with _ask_server(f"/puck/local/sticks/{path}?{urllib.parse.urlencode(more)}", data, own_token()) as resp:
            begun = True
            for line in resp:
                got = json.loads(line)
                print(f"{who}{got['say']}", flush=True)
                if "ok" in got:
                    return 0 if got["ok"] else NO if got.get("begun", True) else NOT_BEGUN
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
    a.add_argument("--kind", required=True, choices=tuple(known_kinds()))
    a.add_argument("--called", required=True, help='as it is said: "Jacques", "the Prusa"')
    a.add_argument("--address", default="")
    a.add_argument("--alias", action="append", help="another name it answers to (again for more)")
    a.add_argument("--act", action="store_true", help="may act there too (lights, pausing a print)")
    a.add_argument("--netrc", help="a Prusa's PrusaLink credentials: a netrc file, or - for stdin")
    a.add_argument("--token-stdin", action="store_true", help="read its key from stdin, for one that wants one (reShape)")
    a.add_argument("--group", help="reShape: the group your plates are in (the first one, otherwise)")
    a.add_argument("--usb", default="", help="one on USB: its vendor:product, where it isn't the usual one")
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
    n = sub.add_parser("knock", help="which TCP ports of a machine answer, and what each says first")
    n.add_argument("address")
    n.add_argument("ports", nargs="+", type=int)
    n.add_argument("--ask", action="append", metavar="LINE", help="one port: what it answers to this line (again for more)")
    n.add_argument("--tls", action="store_true", help="encrypted")
    t = sub.add_parser("tunnel", help="a connection to a machine, byte for byte, for a program of your own")
    t.add_argument("address")
    t.add_argument("port", type=int)
    sub.add_parser("pubkey")
    k = sub.add_parser("stick-key")
    k.add_argument("name")
    k.add_argument("--replace", action="store_true")
    sub.add_parser("stick-remove").add_argument("name")
    sub.add_parser("sticks").add_argument("--json", action="store_true")
    sub.add_parser("stick-update").add_argument("name")
    sub.add_parser("sticks-update")
    sub.add_parser("stick-back").add_argument("name")
    other = sub.add_parser("stick-allow")
    other.add_argument("name")
    other.add_argument("devices", nargs="+")
    cable = sub.add_parser("stick-ethernet")
    cable.add_argument("name")
    cable.add_argument("to", help="on, off, or the stick's own address there: 192.168.0.1/24")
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
                for line in _how(m).lines[:2]:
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
    if args.what == "knock":
        return _knock(args)
    if args.what == "tunnel":
        return _tunnel(args)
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
