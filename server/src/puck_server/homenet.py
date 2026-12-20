"""Which networks are home: Puck announces itself (announce.py), and hands its shared token to devices that aren't
paired, only there.

A laptop running Puck goes to a cafe, a conference, the lab. Out of the box it told every network it joined where it
was (mDNS) and gave the token that opens a conversation with Puck -- its notebook, its memory -- to anything that
asked for it there. Home is now a network it knows: by its router's hardware address (the default route's gateway),
which is the same wherever the router's own address goes, and which the cafe's router doesn't share.

    tools/puck homenet           what is home, and whether this network is one
    tools/puck homenet --here    this network is home too
    tools/puck homenet --clear   no network is home: the next one the server finds itself on is recorded
(tools/puck runs it with the settings Puck's service has, ~/.config/puck/puck.env: its data folder and PUCK_HOME_NET.)

The first network the server runs on is recorded as home (data/home_net.json, and the log says so). Off home: no
announcement, and a device that isn't paired is refused a token, while a paired one (its own token, from its own key)
goes on working. When the router can't be told (no default route, a VPN with no router, no `ip`/`arp`), Puck does as it
did before there were home networks: as at home, and the log says so once.

PUCK_HOME_NET=always: every network is home (a machine that never moves). The Tiiny box is always at home.
"""

import argparse
import ipaddress
import json
import logging
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

from .config import DATA_DIR, SERVER_ROOT

log = logging.getLogger(__name__)

FILE = DATA_DIR / "home_net.json"
_NOT_A_ROUTER = {"00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"}


@dataclass(frozen=True)
class Network:
    gateway: str = ""     # the default route's next hop
    mac: str = ""         # its hardware address: what a network is known by ("" when it can't be told)
    interface: str = ""   # the interface the default route goes out of
    address: str = ""     # this machine's address on it


def _run(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    return out.stdout if out.returncode == 0 else ""


def normal_mac(mac: str) -> str:
    """"02:1A:2B:3C:4D:01", and macOS's "02:1a:2b:3c:4d:9" style, as "02:1a:2b:3c:4d:09"; "" if it isn't one."""
    parts = str(mac or "").strip().lower().replace("-", ":").split(":")
    if len(parts) != 6 or not all(re.fullmatch(r"[0-9a-f]{1,2}", p) for p in parts):
        return ""
    mac = ":".join(p.zfill(2) for p in parts)
    return mac if mac not in _NOT_A_ROUTER else ""


def lan_ip() -> str:
    """This machine's address on the default route (connect() on UDP sends nothing); 127.0.0.1 without one."""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


def _linux() -> Network:
    try:
        routes = json.loads(_run(["ip", "-j", "route", "show", "default"]) or "[]")
    except ValueError:
        routes = []
    route = next((r for r in routes if isinstance(r, dict) and r.get("gateway")), None) if isinstance(routes, list) else None
    if route is None:
        return Network(address=lan_ip())
    gateway, dev = str(route["gateway"]), str(route.get("dev") or "")
    mac = ""
    try:
        neigh = json.loads(_run(["ip", "-j", "neigh", "show", gateway, *(["dev", dev] if dev else [])]) or "[]")
    except ValueError:
        neigh = []
    for n in neigh if isinstance(neigh, list) else []:
        if isinstance(n, dict) and n.get("dst") == gateway and (mac := normal_mac(n.get("lladdr", ""))):
            break
    if not mac:   # (no iproute2 JSON: the kernel's own table)
        try:
            for line in Path("/proc/net/arp").read_text().splitlines()[1:]:
                f = line.split()
                if len(f) >= 6 and f[0] == gateway and (not dev or f[5] == dev):
                    mac = normal_mac(f[3])
                    break
        except OSError:
            pass
    return Network(gateway, mac, dev, str(route.get("prefsrc") or "") or lan_ip())


def _macos() -> Network:
    out = _run(["route", "-n", "get", "default"])
    gw, dev = re.search(r"gateway:\s*(\S+)", out), re.search(r"interface:\s*(\S+)", out)
    if not gw:
        return Network(address=lan_ip())
    try:
        ipaddress.ip_address(gw[1])
    except ValueError:
        return Network(interface=dev[1] if dev else "", address=lan_ip())   # (a link, not a router: "link#12")
    arp = re.search(r" at ([0-9A-Fa-f:]+) on ", _run(["arp", "-n", gw[1]]))
    return Network(gw[1], normal_mac(arp[1]) if arp else "", dev[1] if dev else "", lan_ip())


def current() -> Network:
    """The network this machine is on now, as far as it can be told."""
    return _macos() if sys.platform == "darwin" else _linux()


def on_the_box() -> bool:
    """Puck on the Tiiny box (tools/box-install puts it under /data/puck): always at home."""
    return SERVER_ROOT.parts[:3] == ("/", "data", "puck")


def always() -> bool:
    return os.environ.get("PUCK_HOME_NET", "").strip().lower() == "always" or on_the_box()


def known() -> list[dict]:
    """The home networks recorded, each with its router's address as normal_mac has it ("02:AA:..." edited in by hand
    is the same router as "02:aa:...")."""
    try:
        d = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    nets = d.get("networks") if isinstance(d, dict) else None
    out = []
    for n in nets if isinstance(nets, list) else []:
        if isinstance(n, dict) and (mac := normal_mac(str(n.get("mac", "")))):
            out.append({**n, "mac": mac})
    return out


def is_home(net: Network, nets: list[dict] | None = None) -> bool:
    return bool(net.mac) and normal_mac(net.mac) in {n["mac"] for n in (known() if nets is None else nets)}


def _write(nets: list[dict]) -> None:
    FILE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = FILE.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"networks": nets}, f, indent=1)
    os.chmod(tmp, 0o600)
    os.replace(tmp, FILE)


def remember(net: Network, why: str) -> bool:
    """This network is home too (kept as it is when it already is). False when its router can't be told."""
    if not (mac := normal_mac(net.mac)):
        return False
    nets = known()
    if mac not in {n["mac"] for n in nets}:
        nets.append({"mac": mac, "gateway": net.gateway, "since": time.strftime("%Y-%m-%d"), "how": why})
        _write(nets)
    return True


def forget_all() -> None:
    try:
        FILE.unlink()
    except FileNotFoundError:
        pass


class Home:
    """Whether the network Puck is on now is home, for the server: asked again every minute (announce.Keeper)."""

    def __init__(self) -> None:
        self._said_unknown = False

    def at_home(self, net: Network) -> bool:
        if always():
            return True
        if not net.mac:
            if not self._said_unknown:
                self._said_unknown = True
                log.warning("can't tell which network this is (no router's address on the default route): taken as "
                            "home, as before there were home networks (tools/puck homenet)")
            return True
        self._said_unknown = False
        nets = known()
        if not nets and not FILE.exists():
            remember(net, "the first network Puck ran on")
            log.info("home network recorded in %s: the one with router %s (the first network Puck ran on; "
                     "tools/puck homenet --here adds another)", FILE, normal_mac(net.mac))
            return True
        return is_home(net, nets)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="tools/puck homenet", description="Which networks are Puck's home.")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--here", action="store_true", help="this network is home too")
    g.add_argument("--clear", action="store_true", help="no network is home; the server records the next one it is on")
    args = p.parse_args(argv)
    net = current()
    if args.clear:
        had = len(known())
        forget_all()
        print(f"Deleted {FILE} ({had} home network{'' if had == 1 else 's'} in it). No network is home now: the server "
              "records the next network it finds itself on as home (within a minute, if it is running).")
        return 0
    if args.here:
        mac = normal_mac(net.mac)
        was = next((n for n in known() if n["mac"] == mac), None)
        if not remember(net, "added by hand"):
            print("Can't tell which network this is (no router's address on the default route): nothing recorded.",
                  file=sys.stderr)
            return 1
        if was is not None:
            print(f"This network (router {mac}) was recorded as home already, since {was.get('since', '?')}: "
                  f"{FILE} is as it was.")
        else:
            print(f"Recorded in {FILE}: this network (router {mac}) is home. The server takes it within a minute.")
        if always():
            print("(Every network is home here anyway: " + ("the Tiiny box.)" if on_the_box() else "PUCK_HOME_NET=always.)"))
        return 0
    nets = known()
    for n in nets:
        print(f"home: router {n['mac']} ({n.get('gateway') or '?'}), since {n.get('since', '?')}: {n.get('how', '')}")
    if not FILE.exists():
        print(f"No home network is recorded ({FILE} isn't there): the server records the first one it runs on.")
    elif not nets:
        print(f"{FILE} records no home network: off home everywhere until tools/puck homenet --here.")
    if always():
        print("Every network is home here" + (" (the Tiiny box)." if on_the_box() else " (PUCK_HOME_NET=always)."))
    elif not net.mac:
        print(f"This network: can't be told (default route {net.gateway or 'none'} on {net.interface or '?'}); "
              "taken as home.")
    elif not FILE.exists():
        print(f"This network: router {normal_mac(net.mac)} on {net.interface or '?'}: the server records it as home "
              "when it runs here.")
    else:
        here = is_home(net, nets)
        print(f"This network: router {normal_mac(net.mac)} on {net.interface or '?'}, {'home' if here else 'NOT home'}"
              f"{'' if here else ' (--here makes it home)'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
