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
goes on working. A VPN that takes the default route is looked past, to the router of the network it runs over. When no
router can be told, Puck goes by the last one it could tell, for as long as this is the same connection; on another one
it is not at home, once a home is recorded, and the log says so once. (It was taken for home: a VPN, or a Wi-Fi that
names no router, made a cafe home, 2026-12-22.) With none recorded yet (no `ip`/`arp`, say), it does as it did before
there were home networks: as at home.

On two networks at once (a cable at home, and somebody else's Wi-Fi) the one it goes out by decides, and what comes in
by another with a router of its own is as at home only when that one is home too (Strange).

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
from dataclasses import dataclass, field, replace
from pathlib import Path

from .config import DATA_DIR, SERVER_ROOT

log = logging.getLogger(__name__)

FILE = DATA_DIR / "home_net.json"
_NOT_A_ROUTER = {"00:00:00:00:00:00", "ff:ff:ff:ff:ff:ff"}
UNASKED_S = 300   # the last answer holds this long when the system can't be asked (`ip` didn't run, or not in time)


@dataclass(frozen=True)
class Network:
    gateway: str = ""     # the default route's next hop
    mac: str = ""         # its hardware address: what a network is known by ("" when it can't be told)
    interface: str = ""   # the interface the default route goes out of
    address: str = ""     # this machine's address on it
    # Not which network this is, but what Home goes by when the router can't be told:
    link: str = field(default="", compare=False)       # how often the interface's link went up or down, so far
    others: tuple["Network", ...] = field(default=(), compare=False)   # by the other default routes, in their order
    asked: bool = field(default=True, compare=False)   # False: the system couldn't be asked
    subnets: tuple[str, ...] = field(default=(), compare=False)   # whom the interface reaches without the router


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


def _within(address: str, subnet: str) -> bool:
    try:
        return ipaddress.ip_address(address) in ipaddress.ip_network(subnet, strict=False)
    except ValueError:
        return False


def _routes(said: str) -> list[dict]:
    try:
        routes = json.loads(said or "[]")
    except ValueError:
        return []
    return [r for r in routes if isinstance(r, dict)] if isinstance(routes, list) else []


def _first_told(nets: list[Network]) -> Network:
    """The network this machine is on: the first of its default routes whose router can be told. A VPN's can't, and the
    network it runs over comes after it in the list. The rest are its `others`, one an interface."""
    by: dict[str, Network] = {}
    for n in nets:
        if n.interface not in by or n.mac and not by[n.interface].mac:
            by[n.interface] = n
    here = next((n for n in by.values() if n.mac), next(iter(by.values())))
    return replace(here, address=here.address or lan_ip(), others=tuple(n for n in by.values() if n is not here))


def _linux() -> Network:
    said = _run(["ip", "-j", "route", "show", "default"])
    routes = [r for r in _routes(said) if r.get("gateway")]
    if not routes:
        return Network(address=lan_ip(), asked=bool(said))
    links = [r for r in _routes(_run(["ip", "-j", "route", "show", "scope", "link"])) if r.get("dst") != "default"]
    return _first_told([_linux_network(r, links) for r in routes])


def _linux_network(route: dict, links: list[dict]) -> Network:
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
    links = [r for r in links if r.get("dev") == dev]
    address = str(route.get("prefsrc") or "")
    if not address:   # (this interface's own: lan_ip() is the first route's, a VPN's perhaps)
        address = next((str(r["prefsrc"]) for r in links
                        if r.get("prefsrc") and _within(gateway, str(r.get("dst")))), "")
    try:
        link = (Path("/sys/class/net") / dev / "carrier_changes").read_text().strip()
    except OSError:
        link = ""
    return Network(gateway, mac, dev, address, link, subnets=tuple(str(r.get("dst")) for r in links))


def _macos() -> Network:
    out = _run(["route", "-n", "get", "default"])
    gw, dev = re.search(r"gateway:\s*(\S+)", out), re.search(r"interface:\s*(\S+)", out)
    routes = [(gw[1] if gw else "", dev[1] if dev else "")] if gw or dev else []
    # That is the one route it goes out by, a VPN's perhaps: the Wi-Fi's own is in the table of them all, a line each of
    # "default", the gateway, flags, (older: two counts,) the interface.
    for line in _run(["netstat", "-rn", "-f", "inet"]).splitlines():
        f = line.split()
        there = next((x for x in f[3:] if re.fullmatch(r"[a-z]+[0-9]+", x)), "") if f[:1] == ["default"] else ""
        if there and there not in [d for _, d in routes]:
            routes.append((f[1], there))
    nets = [_macos_network(*r) for r in routes]
    return _first_told(nets) if nets else Network(address=lan_ip())


def _macos_network(gateway: str, dev: str) -> Network:
    own = re.search(r"\binet ([0-9.]+) (?:--> \S+ )?netmask 0x([0-9a-f]{8})", _run(["ifconfig", dev]) if dev else "")
    address = own[1] if own else ""
    subnets = (f"{address}/{int(own[2], 16).bit_count()}",) if own else ()
    try:
        ipaddress.ip_address(gateway)
    except ValueError:
        return Network(interface=dev, address=address, subnets=subnets)   # (a link, not a router: "link#12")
    arp = re.search(r" at ([0-9A-Fa-f:]+) on " + (re.escape(dev) + r"\b" if dev else ""), _run(["arp", "-n", gateway]))
    return Network(gateway, normal_mac(arp[1]) if arp else "", dev, address, subnets=subnets)


def current() -> Network:
    """The network this machine is on now, as far as it can be told."""
    return _macos() if sys.platform == "darwin" else _linux()


def on_the_box() -> bool:
    """Puck on the Tiiny box (tools/box-install puts it under /data/puck): always at home."""
    return SERVER_ROOT == Path("/data/puck/server")   # (not a copy of it that a night's fix is tried in)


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


@dataclass(frozen=True)
class Strange:
    """The networks this machine is on that aren't home, while it is at home by another. The server listens on them all,
    and whether it was at home was asked of the machine: a laptop on its cable at home handed its token to anybody on
    the Wi-Fi (an audit, 2026-12-22)."""
    nets: tuple[Network, ...]
    homes: tuple[Network, ...]

    def brought(self, here: str, peer: str) -> bool:
        """Whether a connection to `here`, an address of this machine, from `peer` came by one of them: at this
        machine's address there; or from its range, at any address (Linux takes each of them on every interface).
        Where a home has the same range the answers go out there, so that is where such a peer is."""
        return any(here == n.address for n in self.nets) or (
            any(_within(peer, s) for n in self.nets for s in n.subnets)
            and not any(_within(peer, s) for n in self.homes for s in n.subnets))


class Home:
    """Whether the network Puck is on now is home, for the server: asked again every minute (announce.Keeper)."""

    def __init__(self) -> None:
        self.told = True         # whether the last answer went by a network that could be told (at_home)
        self._said_unknown = False
        self._told: dict[str, tuple[tuple, str]] = {}    # interface -> which connection, and the router told on it last
        self._answer: tuple[bool, float] | None = None   # the last one, and when

    def _router(self, net: Network) -> str:
        """Its router's address; or, when that can't be told just now (the router restarts, the system has forgotten
        it), what it was on this same connection. "" when it isn't known."""
        connection = (net.gateway, net.address, net.link)
        if mac := normal_mac(net.mac):
            self._told[net.interface] = connection, mac
            return mac
        before, mac = self._told.get(net.interface, (None, ""))
        return mac if net.gateway and connection == before else ""

    def at_home(self, net: Network) -> bool:
        if always():
            return True
        if not net.asked and self._answer is not None and time.monotonic() - self._answer[1] < UNASKED_S:
            return self._answer[0]
        told = next((replace(n, mac=mac) for n in (net, *net.others) if (mac := self._router(n))), None)
        self.told = told is not None
        if told is not None:
            self._said_unknown = False
            home = self._recorded(told)
        else:
            home = not FILE.exists()
            if not self._said_unknown:
                self._said_unknown = True
                log.warning("can't tell which network this is (no router's address on a default route): %s "
                            "(tools/puck homenet)", "taken as home, as before there were home networks" if home else
                            "not taken as home until it can be told")
        self._answer = home, time.monotonic()
        return home

    def strange(self, net: Network) -> Strange | None:
        """What isn't home of the networks this machine is on, if anything (after at_home, which records the first)."""
        if always() or not FILE.exists():
            return None
        nets, macs = (net, *net.others), {n["mac"] for n in known()}
        homes = [n for n in nets if self._router(n) in macs]
        # (One whose router can't be told -- nothing goes out by it, so the system may never have asked -- is the home
        # one again where it has the same address: a laptop on its home's cable and its Wi-Fi.)
        same = {n.gateway for n in homes}
        homes += [n for n in nets if not self._router(n) and n.gateway in same]
        strange = tuple(n for n in nets if n not in homes)
        return Strange(strange, tuple(homes)) if strange else None

    def _recorded(self, net: Network) -> bool:
        nets = known()
        if not nets and not FILE.exists():
            remember(net, "the first network Puck ran on")
            log.info("home network recorded in %s: the one with router %s (the first network Puck ran on; "
                     "tools/puck homenet --here adds another)", FILE, normal_mac(net.mac))
            return True
        return is_home(net, nets)


def _say_others(net: Network) -> None:
    """What this machine is on besides, that isn't home: a watch there is refused while "this network" is home."""
    strange = Home().strange(net) if net.others else None
    for n in strange.nets if strange is not None else ():
        if n is not net:
            # (--here records a router's address: a VPN has none)
            hint = " (--here, while on that one alone, makes it home)" if n.mac else ""
            print(f"Also connected: router {normal_mac(n.mac) or 'not known'} on {n.interface or '?'}, NOT home: only "
                  f"paired devices get a token there{hint}.")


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
            print("Can't tell which network this is (no router's address on the default route): nothing recorded. "
                  "(On a computer that never moves, PUCK_HOME_NET=always in Puck's settings makes every network home.)",
                  file=sys.stderr)
            return 1
        if was is not None:
            print(f"This network (router {mac}) was recorded as home already, since {was.get('since', '?')}: "
                  f"{FILE} is as it was.")
        else:
            print(f"Recorded in {FILE}: this network (router {mac}) is home. The server takes it within a minute.")
        if always():
            print("(Every network is home here anyway: " + ("the Tiiny box.)" if on_the_box() else "PUCK_HOME_NET=always.)"))
        _say_others(net)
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
              + ("NOT home, unless the server could tell it earlier on this same connection." if FILE.exists() else
                 "taken as home while none is recorded."))
    elif not FILE.exists():
        print(f"This network: router {normal_mac(net.mac)} on {net.interface or '?'}: the server records it as home "
              "when it runs here.")
    else:
        here = is_home(net, nets)
        print(f"This network: router {normal_mac(net.mac)} on {net.interface or '?'}, {'home' if here else 'NOT home'}"
              f"{'' if here else ' (--here makes it home)'}.")
    _say_others(net)
    return 0


if __name__ == "__main__":
    sys.exit(main())
