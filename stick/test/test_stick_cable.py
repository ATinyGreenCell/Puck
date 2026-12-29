"""What the stick makes of its Ethernet cable (main/cable.c): a network that gives it an address, a machine alone that it
gives one, or one beside which it has the address it was told. The file is compiled as it is, and what is on the cable is
played here, on a clock of its own: it needs a C compiler, and no ESP-IDF.

What these hold above all: a stick never gives out addresses where somebody else is or may be, however the cable, the
switches and the router behave, and as soon as it learns that it is on a network it stops. And as long as Puck isn't there
to be told that something is wrong, only the machine it knows from before is given one."""

import ctypes
import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "server" / "src"), str(HERE.parents[1] / "server" / "tests")]

from puck_server.machines import sticks, stickware, wire                   # noqa: E402

MORE = """
#include <stdlib.h>
#include "cable.h"
cable_t *made(void) { return calloc(1, sizeof(cable_t)); }
void broken(cable_t *c, const char *why) { c->why = why; }
"""
GUEST, SERVES, FIXED = range(3)
OFF, ON, ADDRESS, NONSENSE = range(4)
STICK, MACHINE, ROUTER, LAPTOP = (bytes([2, 0, 0, 0, 0, n]) for n in (1, 2, 3, 4))
UNKNOWN, ALONE, NETWORK = "", f"machine {MACHINE.hex()}", "network"    # what it led to, as it is kept
ALL, SWITCHES = b"\xff" * 6, bytes.fromhex("0180c2000000")


class Known(ctypes.Structure):
    _fields_ = [("to", ctypes.c_int), ("machine", ctypes.c_uint8 * 6)]


def lib():
    where = tempfile.TemporaryDirectory()
    unittest.addModuleCleanup(where.cleanup)
    more, made = Path(where.name) / "more.c", Path(where.name) / "cable.so"
    more.write_text(MORE)
    subprocess.run(["cc", "-std=gnu17", "-Wall", "-Wextra", "-Werror", "-g", "-fPIC", "-shared", "-fsanitize=undefined",
                    "-fno-sanitize-recover=undefined", f"-I{HERE.parent / 'main'}", str(HERE.parent / "main" / "cable.c"),
                    str(more), "-o", str(made)], check=True)
    c = ctypes.CDLL(str(made))
    p, ms, ip, text = ctypes.c_void_p, ctypes.c_int64, ctypes.c_uint32, ctypes.c_char_p
    for name, back, *takes in (
            ("made", p), ("broken", None, p, text), ("cable_begin", None, p, ctypes.c_bool, ctypes.POINTER(Known), text, ms),
            ("cable_leads", ctypes.c_bool, p, ctypes.POINTER(Known)), ("cable_puck", None, p, ms),
            ("cable_kept", None, ctypes.POINTER(Known), text), ("cable_known", None, text, ctypes.POINTER(Known)),
            ("cable_link", None, p, ctypes.c_bool, ctypes.c_int, ms), ("cable_heard", ctypes.c_bool, p, text, ctypes.c_size_t),
            ("cable_has", None, p, ip, ctypes.c_int, ms), ("cable_leased", None, p, text, ip, text),
            ("cable_next", ctypes.c_int, p, ms), ("cable_is", None, p, ctypes.c_int, ip, ctypes.c_int, ms),
            ("cable_serves_at", ip, ip, ctypes.c_int), ("cable_say", None, p, ms, text),
            ("cable_find", ctypes.c_bool, p, text, ctypes.POINTER(ip), text, ctypes.POINTER(ctypes.c_bool)),
            ("cable_setting", ctypes.c_int, text, ctypes.POINTER(ip), ctypes.POINTER(ctypes.c_int)),
            ("cable_dotted", None, ip, text)):
        f = getattr(c, name)
        f.restype, f.argtypes = back, takes
    return c


C = None


def setUpModule():
    global C
    if not shutil.which("cc"):
        raise unittest.SkipTest("there is no C compiler here")
    C = lib()


def number(ip):
    a, b, c, d = map(int, ip.split("."))
    return a << 24 | b << 16 | c << 8 | d


def kept(known):
    out = ctypes.create_string_buffer(24)
    C.cable_kept(ctypes.byref(known), out)
    return out.value.decode()


def known(text):
    out = Known(7, (9,) * 6)
    C.cable_known(text.encode(), ctypes.byref(out))
    return out


def arp(mac, ip, to=ALL):
    return to + mac + b"\x08\x06\x00\x01\x08\x00\x06\x04\x00\x01" + mac + number(ip).to_bytes(4) + bytes(6) + bytes(4) + bytes(18)


def udp(mac, ip, source, to=ALL, port=0):
    head = bytes([0x45, 0, 0, 60, 0, 0, 0, 0, 64, 17, 0, 0]) + number(ip).to_bytes(4) + b"\xff" * 4
    return to + mac + b"\x08\x00" + head + source.to_bytes(2) + port.to_bytes(2) + bytes(40)


def asks(mac):
    return udp(mac, "0.0.0.0", 68, port=67)


def takes(mac, server, options=b"\x35\x01\x03"):
    """It takes the address that server has offered it, and says so to all of them."""
    dhcp = bytes([1, 1, 6, 0]) + bytes(232) + bytes.fromhex("63825363") + options + b"\x36\x04" + number(server).to_bytes(4)
    return asks(mac)[:42] + dhcp + b"\xff"


class Cable:
    """A stick's Ethernet as main/wire.c runs it: it looks four times a second, and to be something else there it drops the
    link for a moment. `there` says things of its own accord: functions, called at every look. led: what it led to before
    this start. puck: it has been there since."""

    def __init__(self, own="", ms=5000, led=UNKNOWN, puck=True):
        self.c, self.ms, self.there, self.link, self.role = C.made(), ms, [], False, GUEST
        self.was, self.let_in, self.taken = [], [], []             # every role it had; whose frames got in; who was served
        self.now = set()                                           # and who was, since the cable was last put in
        self.router = None                                         # {"after": SECONDS} once there is one that gives it an address
        self.up_at, self.slow = 0, 2                               # ...and the seconds its link needs to come up again
        self.knows, self.puck = bytes(known(led).machine), False
        C.cable_begin(self.c, bool(own), ctypes.byref(known(led)), STICK, ms)
        if puck:
            self.puck_comes()
        if own:
            ip, bits = own.split("/")
            C.cable_is(self.c, FIXED, number(ip), int(bits), ms)
            self.role = FIXED

    def puck_comes(self):
        self.puck = True
        C.cable_puck(self.c, self.ms)

    def plug(self):
        C.cable_link(self.c, True, 100, self.ms)
        self.link, self.up_at = True, self.ms

    def unplug(self):
        C.cable_link(self.c, False, 0, self.ms)
        self.link = False
        self.now.clear()
        if self.role == GUEST:
            C.cable_has(self.c, 0, 0, self.ms)

    def hears(self, frame):
        inside = C.cable_heard(self.c, frame, len(frame))
        if inside:
            self.let_in.append(frame[6:12])
        if inside and self.role == SERVES and frame[34:38] == b"\x00\x44\x00\x43":              # (it asks for an address)
            self.taken.append(frame[6:12])
            self.now.add(frame[6:12])
            assert len(self.now) == 1, "two machines were given an address on one cable"
            assert self.puck or frame[6:12] == self.knows, "one that it doesn't know was given an address with nobody there"
            self.knows = frame[6:12]
            C.cable_leased(self.c, frame[6:12], number("192.168.77.2"), b"cycler")
        return inside

    def run(self, seconds):
        until = self.ms + seconds * 1000
        while self.ms < until:
            self.ms += 250
            if self.link:
                for speaks in self.there:
                    speaks(self)
                if self.role == GUEST and self.router and self.ms - self.up_at >= self.router["after"] * 1000:
                    self.hears(udp(ROUTER, "192.168.8.1", 67, to=STICK))
                    C.cable_has(self.c, number("192.168.8.40"), 24, self.ms)
            role = C.cable_next(self.c, self.ms)
            if role != self.role:
                self.become(role)
        return self

    def become(self, role):
        at = C.cable_serves_at(0, 0) if role == SERVES else 0
        C.cable_is(self.c, role, at, 24 if at else 0, self.ms)
        self.role = role
        self.was.append(role)
        self.now.clear()                                           # (it has been finding out anew who is there)
        if self.link:
            C.cable_link(self.c, False, 0, self.ms)
            for _ in range(self.slow * 4):
                self.ms += 250
                assert C.cable_next(self.c, self.ms) == role, "it changed its mind before its link was up again"
            C.cable_link(self.c, True, 100, self.ms)
            self.up_at = self.ms

    @property
    def said(self):
        out = ctypes.create_string_buffer(640)
        C.cable_say(self.c, self.ms, out)
        return json.loads("{" + out.value.decode() + "}")

    @property
    def leads(self):
        out = Known()
        sure = C.cable_leads(self.c, ctypes.byref(out))
        assert sure == bool(kept(out))
        return kept(out)

    def find(self, to=""):
        ip, why, gone = ctypes.c_uint32(), ctypes.create_string_buffer(128), ctypes.c_bool()
        if C.cable_find(self.c, to.encode(), ctypes.byref(ip), why, ctypes.byref(gone)):
            return dotted(ip.value)
        return ("gone" if gone.value else "refused", why.value.decode())


def dotted(ip):
    out = ctypes.create_string_buffer(16)
    C.cable_dotted(ip, out)
    return out.value.decode()


def now_and_then(seconds, frame):
    return lambda cable: (cable.ms - cable.up_at) % (seconds * 1000) == 0 and cable.hears(frame)


class AFrame(unittest.TestCase):
    """What is read from a single one."""

    def test_only_what_is_there_is_read(self):
        """The chip's memory goes on after it, with what came before."""
        far = "192.168.9.9"
        options = bytearray(udp(ROUTER, far, 67))
        for what, whole, enough in (("the start", bytes(6) + LAPTOP + b"\x08\x06", 14), ("ARP", arp(MACHINE, far), 42),
                                    ("IP", udp(MACHINE, far, 5353), 34), ("UDP", bytes(options), 36),
                                    ("DHCP", takes(MACHINE, far), 291)):
            for n in range(len(whole) + 1):
                c = Cable("192.168.9.1/24")
                self.assertTrue(C.cable_heard(c.c, whole, n))
                if what == "the start":
                    before = Cable()
                    C.cable_heard(before.c, whole, n)
                    C.cable_heard(before.c, bytes(6) + MACHINE + bytes(2), 14)
                    before.plug()                                  # (two of them make a network, which it never serves on)
                    self.assertEqual(before.run(20).role, SERVES if n < enough else GUEST, n)
                elif what in ("UDP", "DHCP"):
                    guest = Cable()
                    C.cable_heard(guest.c, whole, n)
                    guest.plug()
                    self.assertEqual(guest.run(20).role, SERVES if n < enough else GUEST, n)
                else:
                    c.plug()
                    C.cable_heard(c.c, whole, n)
                    self.assertEqual(c.said["peers"], [{"ip": far, "name": ""}] if n >= enough else [], (what, n))

    def test_a_dhcp_server_is_known_however_long_the_head_of_its_packet_is(self):
        whole = bytearray(udp(ROUTER, "192.168.8.1", 67))
        whole[14] = 0x47                                           # (seven words, two of them options)
        whole[34:34] = bytes(8)
        c = Cable()
        c.there.append(lambda cable: cable.hears(bytes(whole)))
        c.plug()
        self.assertEqual(c.run(300).was, [])

    def test_whose_client_it_is(self):
        """By what it says to every server there is, as it takes an address from one."""
        def role(frame, bent=None):
            c = Cable()
            frame = bytearray(frame)
            if bent:
                frame[bent[0]] = bent[1]
            c.there.append(lambda cable: cable.hears(bytes(frame)))
            c.plug()
            return c.run(20).role
        self.assertEqual(role(takes(MACHINE, "192.168.8.1")), GUEST)
        for own in ("192.168.77.1", "10.77.77.1"):                 # the stick's: it may have started again since it offered that
            self.assertEqual(role(takes(MACHINE, own)), SERVES)
        there = takes(MACHINE, "192.168.8.1", b"\0\0\x0c\x06cycler\0\x35\x01\x03")         # (between others, and gaps)
        self.assertEqual(role(there), GUEST)
        at = there.index(b"\x36\x04")
        for bent in ((at + 1, 3), (at, 0xFF), (45, 0), (278, 0), (37, 68), (there.index(b"\x0c\x06") + 1, 250)):
            self.assertEqual(role(there, bent), GUEST if bent == (45, 0) else SERVES, bent)     # (45: what no one reads)

    def test_an_address_is_whose_it_is(self):
        c = Cable("192.168.0.1/24")
        c.plug()
        c.hears(arp(ROUTER, "192.168.0.254"))
        for far in ("8.8.8.8", "192.168.0.77"):                    # through a router comes what others sent
            c.hears(udp(ROUTER, far, 443, to=STICK))
        self.assertEqual(c.said["peers"], [{"ip": "192.168.0.254", "name": ""}])
        for nobody in ("0.0.0.0", "239.1.2.3", "255.255.255.255"):
            c.hears(arp(ROUTER, nobody))
        self.assertEqual(c.said["peers"], [{"ip": "192.168.0.254", "name": ""}])
        c.hears(udp(MACHINE, "192.168.0.20", 137))                 # what is said to all it can only have said itself
        self.assertEqual([p["ip"] for p in c.said["peers"]], ["192.168.0.254", "192.168.0.20"])

    def test_its_own_and_nobody_s_make_no_machine(self):
        c = Cable()
        for mac in (STICK, bytes(6), b"\x01" + MACHINE[1:]):
            self.assertTrue(c.hears(arp(mac, "192.168.0.9")))
        c.hears(arp(MACHINE, "192.168.0.20"))
        c.plug()
        self.assertEqual((c.said["heard"], c.run(20).role), ("192.168.0.20", SERVES))


class AMachineAlone(unittest.TestCase):
    def test_it_is_given_an_address_and_can_be_meant_without_one(self):
        c = Cable()
        c.there.append(now_and_then(3, asks(MACHINE)))
        c.plug()
        c.run(11)
        self.assertEqual((c.role, c.said["role"], c.find()), (GUEST, "", ("gone", "it is still finding out what its Ethernet "
                                                                          "cable leads to")))
        c.run(10)
        self.assertEqual((c.role, c.was, c.taken[0]), (SERVES, [SERVES], MACHINE))
        self.assertEqual(c.said, {"link": True, "mbps": 100, "role": "serves", "ip": "192.168.77.1/24", "heard": "", "why": "",
                                  "peers": [{"ip": "192.168.77.2", "name": "cycler"}]})
        self.assertEqual([c.find(to) for to in ("", "192.168.77.2", "Cycler")], ["192.168.77.2"] * 3)
        c.run(3600)
        self.assertEqual(c.was, [SERVES])

    def test_one_that_says_nothing_at_first(self):
        c = Cable()
        c.plug()
        c.run(120)                                                 # (it takes its time to start, with the link up)
        self.assertEqual((c.role, c.find()), (SERVES, ("gone", "no machine has said a word on its Ethernet cable yet")))
        c.there.append(now_and_then(3, asks(MACHINE)))
        c.run(5)
        self.assertEqual(c.find(), "192.168.77.2")

    def test_one_with_an_address_of_its_own_is_told_of(self):
        c = Cable()
        c.there.append(now_and_then(3, arp(MACHINE, "192.168.0.10")))
        c.plug()
        c.run(5)
        self.assertEqual(c.said["heard"], "192.168.0.10")
        c.run(20)
        self.assertEqual((c.said["role"], c.said["heard"], c.said["peers"]), ("serves", "192.168.0.10", []))
        self.assertEqual(c.find(), ("gone", "the machine on its Ethernet cable goes by 192.168.0.10, which can't be reached "
                                    "from 192.168.77.1/24"))
        # ...and once it takes the address it is given, that is the one that counts
        c.there[:] = [now_and_then(3, asks(MACHINE))]
        c.run(5)
        self.assertEqual((c.said["heard"], c.find()), ("", "192.168.77.2"))

    def test_a_name_leads_nowhere_once_its_machine_goes_by_an_address_of_its_own(self):
        c = Cable()
        c.there.append(now_and_then(3, asks(MACHINE)))
        c.plug()
        c.run(20)
        c.there[:] = [now_and_then(3, arp(MACHINE, "10.1.1.9"))]
        c.run(5)
        self.assertEqual(c.find("cycler"), ("gone", "nothing on its Ethernet cable calls itself cycler"))
        self.assertEqual(c.said["heard"], "10.1.1.9")

    def test_no_cable_has_no_speed(self):
        c = Cable()
        C.cable_link(c.c, False, 10, c.ms)                         # (what the chip says of a link that is down)
        self.assertEqual((c.said["link"], c.said["mbps"]), (False, 0))
        c.plug()
        C.cable_link(c.c, False, 10, c.ms)
        self.assertEqual((c.said["link"], c.said["mbps"]), (False, 0))

    def test_another_in_its_place(self):
        """...is given an address too, once it has found out anew that this one is alone there."""
        c = Cable()
        c.there.append(now_and_then(3, asks(MACHINE)))
        c.plug()
        c.run(30)
        there = MACHINE
        for away in (2, 4.75, 8, 9.75, 60):
            for to in (LAPTOP, MACHINE):
                with self.subTest(away=away, to=to):
                    c.unplug()
                    self.assertEqual((c.said["peers"], c.find()), ([], ("gone", "nothing is plugged into its Ethernet socket")))
                    c.run(away)
                    c.there[:], before = [now_and_then(3, asks(to))], len(c.taken)
                    c.plug()
                    c.run(10)
                    self.assertEqual(len(c.taken), before)
                    c.run(20)
                    self.assertEqual((c.role, c.find(), c.taken[-1]), (SERVES, "192.168.77.2", to))
                    self.assertNotEqual(there, to)
                    there = to

    def test_and_the_same_one_again_is_served_at_once(self):
        """Somebody pulled the wrong cable, or switched the machine off and on: it isn't made to wait for that."""
        c = Cable()
        c.there.append(now_and_then(3, asks(MACHINE)))
        c.plug()
        c.run(30)
        for away in (1, 4, 8):
            c.unplug()
            c.run(away)
            before = len(c.taken)
            c.plug()
            c.run(3)
            self.assertEqual((c.was, c.find(), len(c.taken)), ([SERVES], "192.168.77.2", before + 1))

    def test_where_the_wi_fi_has_those_addresses_it_takes_others(self):
        for wifi, bits, want in (("192.168.8.40", 24, "192.168.77.1"), ("192.168.77.9", 24, "10.77.77.1"), ("0.0.0.0", 0, "192.168.77.1"),
                                 ("192.168.200.9", 16, "10.77.77.1"), ("10.0.0.5", 8, "192.168.77.1"),
                                 ("192.168.77.200", 25, "10.77.77.1")):
            with self.subTest(wifi=wifi):
                self.assertEqual(dotted(C.cable_serves_at(number(wifi), bits)), want)


    def test_one_that_introduces_itself_as_a_switch_would_is_no_switch(self):
        """Windows says what it is to whatever is at the other end of its cable (LLDP), a machine set up for a guarded network
        knocks (802.1X), and any chip may ask for a pause. None of that comes from a network."""
        for name, to, kind in (("LLDP", "0180c200000e", "88cc"), ("802.1X", "0180c2000003", "888e"), ("a pause", "0180c2000001", "8808")):
            with self.subTest(name):
                c = Cable()
                c.there += [now_and_then(2, bytes.fromhex(to) + MACHINE + bytes.fromhex(kind) + bytes(46)), now_and_then(3, asks(MACHINE))]
                c.plug()
                c.run(60)
                self.assertEqual((c.role, c.find()), (SERVES, "192.168.77.2"))


class AfterAPowerCut(unittest.TestCase):
    """What a cable led to is kept for the next start (main/config.c), and what comes of that."""

    def test_the_machine_it_knows_has_its_address_before_puck_is_there(self):
        c = Cable(led=ALONE, puck=False)
        c.there.append(now_and_then(3, asks(MACHINE)))
        c.plug()
        c.run(20)
        self.assertEqual((c.role, c.find(), c.taken[0]), (SERVES, "192.168.77.2", MACHINE))
        c.unplug()                                                 # (nor does it take Puck for that to go on)
        c.run(30)
        c.plug()
        c.run(20)
        self.assertEqual((c.was, c.find()), ([SERVES, GUEST, SERVES], "192.168.77.2"))
        c.unplug()
        c.run(3)
        c.there[:] = [now_and_then(3, asks(LAPTOP))]
        c.plug()
        c.run(3600)
        self.assertEqual((c.role, set(c.taken)), (GUEST, {MACHINE}))

    def test_nor_does_that_one_wait_any_longer_when_puck_comes_just_then(self):
        c = Cable(led=ALONE, puck=False)
        c.there.append(now_and_then(3, asks(MACHINE)))
        c.plug()
        c.run(11)
        c.puck_comes()
        c.run(9)
        self.assertEqual((c.role, c.taken[:1]), (SERVES, [MACHINE]))

    def test_and_nobody_else_has(self):
        """The review of 2026-12-28. The stick had been carried from its machine to a socket of a network, with the power off.
        The network's switch was up at once and its router was not: a PC there was given an address by the stick."""
        for led, frames in ((ALONE, [asks(LAPTOP)]), (UNKNOWN, [asks(MACHINE)]), (UNKNOWN, [asks(LAPTOP)]), (ALONE, []),
                            (ALONE, [arp(LAPTOP, "192.168.1.30")]), ("machine", [asks(MACHINE)])):
            with self.subTest(led=led, frames=len(frames)):
                c = Cable(led=led, puck=False)
                c.there += [now_and_then(3, f) for f in frames]
                c.plug()
                c.run(3600)
                self.assertEqual((c.was, c.taken, c.leads), ([], [], UNKNOWN))
                c.puck_comes()                                     # (it comes with the network's router, which needs a moment more)
                c.router = {"after": 3608}
                c.run(120)
                self.assertEqual((c.was, c.said["role"]), ([], "guest"))
                # ...or there is none, and it is a machine alone after all
                c = Cable(led=led, puck=False)
                c.there += [now_and_then(3, f) for f in frames]
                c.plug()
                c.run(100)
                c.puck_comes()
                c.run(11)
                self.assertEqual(c.was, [])
                c.run(10)
                self.assertEqual((c.role, set(c.taken)), (SERVES, {f[6:12] for f in frames if f[34:38] == b"\0\x44\0\x43"}))

    def test_the_cable_is_put_in_elsewhere(self):
        """The same review. Out for less than ten seconds, it was taken for the same cable: whoever was the first to ask for an
        address on the other one got it from the stick."""
        for away in (1, 3, 4.75, 5, 7, 9.75, 12):
            for first in (asks(LAPTOP), arp(LAPTOP, "192.168.8.77"), udp(ROUTER, "192.168.8.1", 67), SWITCHES + ROUTER + bytes(50)):
                with self.subTest(away=away, first=first[:14].hex()):
                    c = Cable()
                    c.there.append(now_and_then(3, asks(MACHINE)))
                    c.plug()
                    c.run(30)
                    c.unplug()
                    c.run(away)
                    c.there[:] = [lambda cable, first=first: cable.hears(first), now_and_then(1, asks(LAPTOP))]
                    c.router = {"after": 8}
                    c.plug()
                    c.run(600)
                    self.assertEqual((set(c.taken), c.role, c.said["role"]), ({MACHINE}, GUEST, "guest"))

    def test_and_so_it_is_when_the_stick_moves_meanwhile(self):
        """It goes by its other address once the Wi-Fi has taken the first: that is no reason to know nobody any more."""
        c = Cable()
        c.there.append(now_and_then(3, asks(MACHINE)))
        c.plug()
        c.run(30)
        c.unplug()
        c.run(1)
        C.cable_is(c.c, SERVES, number("10.77.77.1"), 24, c.ms)
        c.there[:] = [now_and_then(1, asks(LAPTOP))]
        c.run(1)
        c.plug()
        c.run(10)
        self.assertEqual((set(c.taken), c.role), ({MACHINE}, GUEST))

    def test_what_is_kept_is_read_as_it_was(self):
        for text in (UNKNOWN, ALONE, NETWORK, "machine 0a1b2c3d4e5f", "machine ffeeddccbbaa"):
            self.assertEqual(kept(known(text)), text)
        self.assertEqual(bytes(known("machine 0a1b2c3d4e5f").machine).hex(), "0a1b2c3d4e5f")
        random.seed(4)
        wrong = ["machine", "machine ", "machine 0a1b2c3d4e5", "machine 0a1b2c3d4e5f0", "machine 0A1B2C3D4E5F", "machine 0a1b2c3d4e5g",
                 "network ", "Network", "machine  a1b2c3d4e5f", "machine 0a:1b:2c:3d:4e", "x" * 200]
        wrong += ["machine " + "".join(chr(random.randrange(1, 128)) for _ in range(12)) for _ in range(5000)]
        for text in wrong:
            if not re.fullmatch("machine [0-9a-f]{12}", text):
                got = known(text)
                self.assertEqual((got.to, bytes(got.machine), kept(got)), (0, bytes(6), ""), text)

    def test_a_network_s_router_is_given_its_time(self):
        """It starts again too, and takes minutes. Twelve seconds of nothing were enough for the stick to give out addresses
        itself, to whoever there was the first to ask."""
        for led, waits in ((NETWORK, True), (UNKNOWN, False), (ALONE, False)):
            with self.subTest(led=led):
                c = Cable(led=led)
                c.there.append(now_and_then(3, asks(MACHINE)))
                c.plug()
                c.run(100)
                self.assertEqual((c.role, c.taken == []), (GUEST if waits else SERVES, waits))
                c.run(40)                                          # (and one that is gone for good is not waited for for ever)
                self.assertEqual((c.role, c.find()), (SERVES, "192.168.77.2"))

    def test_what_is_kept_is_what_is_sure(self):
        c = Cable()
        c.plug()
        c.run(30)
        self.assertEqual((c.role, c.leads), (SERVES, UNKNOWN))     # (nobody has said anything yet)
        c.hears(arp(MACHINE, "192.168.0.10"))
        self.assertEqual(c.leads, UNKNOWN)                         # (nor has it taken the address it was given)
        c.hears(asks(MACHINE))
        self.assertEqual(c.leads, ALONE)
        c.hears(arp(LAPTOP, "192.168.8.77"))
        self.assertEqual(c.leads, NETWORK)
        c.unplug()
        c.run(20)
        c.plug()
        c.run(1)
        self.assertEqual((c.role, c.leads), (GUEST, UNKNOWN))      # (another cable, for all it knows)
        c.router = {"after": 2}
        c.run(5)
        self.assertEqual((c.said["role"], c.leads), ("guest", NETWORK))

    def test_a_stick_with_an_address_of_its_own_gives_none_out_and_keeps_nothing(self):
        c = Cable("192.168.0.1/24", led=ALONE)
        c.plug()
        for frame in (arp(MACHINE, "192.168.0.10"), arp(LAPTOP, "192.168.0.11"), udp(ROUTER, "192.168.0.254", 67)):
            c.hears(frame)
            self.assertEqual((c.run(200).role, c.leads), (FIXED, UNKNOWN))


class ANetwork(unittest.TestCase):
    """It is somebody's: the stick takes an address there, or goes without."""

    def test_it_takes_the_address_it_is_given(self):
        c = Cable()
        c.router = {"after": 3}
        c.there.append(now_and_then(7, arp(LAPTOP, "192.168.8.77")))
        c.plug()
        c.run(4)
        self.assertEqual((c.said["role"], c.said["ip"]), ("guest", "192.168.8.40/24"))
        c.run(3600)
        self.assertEqual((c.was, c.said["peers"], c.said["heard"], c.said["why"]), ([], [], "", ""))
        self.assertEqual(c.find(), ("refused", "which one? There is more than one machine on its Ethernet cable"))
        self.assertEqual(c.find("192.168.8.77"), "192.168.8.77")
        self.assertEqual(c.find("192.168.2.77"), ("refused", "192.168.2.77 isn't on its Ethernet cable, where it is "
                                                  "192.168.8.40/24 itself"))
        for self_or_all in ("192.168.8.40", "192.168.8.0", "192.168.8.255"):
            self.assertEqual(c.find(self_or_all)[0], "refused")

    def test_a_machine_that_gives_out_addresses_itself(self):
        c = Cable()
        c.router = {"after": 1}
        c.there.append(now_and_then(5, arp(ROUTER, "192.168.8.1")))
        c.plug()
        c.run(60)
        self.assertEqual((c.said["role"], c.find()), ("guest", "192.168.8.1"))

    def test_nobody_gives_it_one_and_it_gives_none_out(self):
        """Each of these alone shows that it isn't one machine at the other end."""
        for name, *frames in (("switches", SWITCHES + ROUTER + bytes(50)), ("one of Cisco's", bytes.fromhex("01000ccccccd") + ROUTER + bytes(50)),
                              ("two machines", arp(LAPTOP, "192.168.8.77"), arp(MACHINE, "192.168.8.78")),
                              ("somebody else's answer", udp(ROUTER, "192.168.8.1", 67))):
            with self.subTest(name):
                c = Cable()
                c.there += [now_and_then(2, f) for f in frames]
                c.plug()
                c.run(10)
                self.assertEqual(c.said["why"], "")
                c.run(3600)
                self.assertEqual((c.was, c.said["why"]), ([], "the cable leads to a network that gives it no address"))
                self.assertEqual(c.find(), ("gone", "its Ethernet cable leads to a network that gives it no address"))

    def test_found_out_only_as_it_gives_addresses_out(self):
        """A quiet network, with its router off: as soon as a second one speaks, the stick is out of it, and it never gave
        that one anything."""
        for name, frame in (("another asks for an address", asks(LAPTOP)), ("another speaks", arp(LAPTOP, "192.168.8.77")),
                            ("switches", SWITCHES + ROUTER + bytes(50)), ("the router is back", udp(ROUTER, "192.168.8.1", 67)),
                            ("the machine has been offered another", takes(MACHINE, "192.168.8.1")),
                            ("the machine has begun to give out its own", udp(MACHINE, "192.168.0.1", 67))):
            with self.subTest(name):
                c = Cable()
                c.there.append(now_and_then(3, asks(MACHINE)))
                c.plug()
                c.run(30)
                self.assertEqual((c.role, set(c.taken)), (SERVES, {MACHINE}))
                c.let_in.clear()
                c.hears(frame)
                self.assertEqual(c.let_in, [])                     # (nor does it answer the first one any more)
                c.run(0.25)
                self.assertEqual(c.role, GUEST)
                c.there.append(now_and_then(4, frame))
                c.run(3600)
                self.assertEqual((c.was, set(c.taken)), ([SERVES, GUEST], {MACHINE}))

    def test_two_that_never_spoke_at_the_same_time(self):
        """One is heard before it gives out addresses, the other after: that is no machine alone."""
        c = Cable()
        c.there.append(now_and_then(3, arp(LAPTOP, "169.254.3.3")))
        c.plug()
        c.run(11)
        c.there[:] = [lambda cable: cable.role == SERVES and cable.hears(asks(MACHINE))]
        c.run(300)
        self.assertEqual((c.was, c.taken), ([SERVES, GUEST], []))

    def test_one_that_gives_it_an_address_unheard(self):
        c = Cable()
        c.plug()
        C.cable_has(c.c, number("192.168.8.40"), 24, c.ms)
        c.run(5)
        C.cable_has(c.c, 0, 0, c.ms)                               # (and takes it back, and says no more)
        self.assertEqual(c.run(300).was, [])

    def test_a_router_that_starts_again(self):
        """Its cable is dead for a while, then there, and only long after that does it give out addresses again. The stick was
        given one there before, so it waits longer."""
        c = Cable()
        c.router = {"after": 2}
        c.plug()
        c.run(60)
        c.unplug()
        c.run(20)
        c.router = {"after": 90}
        c.plug()
        c.run(80)
        self.assertEqual((c.was, c.said["ip"]), ([], ""))
        c.run(20)
        self.assertEqual((c.was, c.said["ip"]), ([], "192.168.8.40/24"))
        # An address that is taken away again, with the link up: something there gives them out, and that is known
        c.router = None
        C.cable_has(c.c, 0, 0, c.ms)
        c.run(3600)
        self.assertEqual(c.was, [])

    def test_from_the_network_to_a_machine_alone(self):
        c = Cable()
        c.router = {"after": 2}
        c.there.append(now_and_then(7, arp(LAPTOP, "192.168.8.77")))
        c.plug()
        c.run(60)
        c.unplug()
        c.router, c.there[:] = None, [now_and_then(3, asks(MACHINE))]
        c.run(6)
        c.plug()
        c.run(115)
        self.assertEqual(c.was, [])                                # (longer than for one it knows nothing of, and then it does)
        c.run(15)
        self.assertEqual((c.role, c.find()), (SERVES, "192.168.77.2"))
        c.unplug()
        c.run(30)
        c.plug()
        c.run(20)
        self.assertEqual((c.was, c.find()), ([SERVES, GUEST, SERVES], "192.168.77.2"))

    def test_a_cable_that_comes_and_goes_doesn_t_make_it_forget(self):
        c = Cable()
        c.there.append(now_and_then(2, SWITCHES + ROUTER + bytes(50)))
        c.plug()
        c.run(4)
        c.there.clear()
        for _ in range(40):
            c.unplug()
            c.run(3)
            c.plug()
            c.run(20)
        self.assertEqual(c.was, [])

    def test_a_link_that_is_slow_to_come_up_is_no_new_cable(self):
        """The review of 2026-12-23: it takes the link down itself when it moves on. It forgot what it had learned if that
        took five seconds to come up again, and went back to giving out addresses on somebody's network, over and over."""
        for seconds, was in ((5, [SERVES, GUEST]), (9, [SERVES, GUEST]), (14, [SERVES, GUEST])):
            with self.subTest(seconds):
                c = Cable()
                c.slow = seconds
                c.there.append(now_and_then(3, asks(MACHINE)))
                c.plug()
                c.run(60)
                self.assertEqual(c.role, SERVES)
                c.hears(arp(LAPTOP, "192.168.8.77"))
                c.run(3600)
                self.assertEqual(c.was, was)
                c.unplug()                                         # (and with the cable out for that long, it is one)
                c.run(6)
                c.plug()
                c.run(20)
                self.assertEqual(c.role, SERVES)

    def test_whatever_happens(self):
        """Anything in any order, twenty thousand times: only ever one is served before it has found out anew who is there, and
        only the one it knows as long as Puck isn't (hears() looks), and what it says holds together."""
        random.seed(1)
        served = alone = 0                                         # (how many were given one; and when it would have, without Puck)
        for n in range(300):
            c = Cable(ms=random.randrange(5000), led=random.choice((UNKNOWN, ALONE, ALONE, NETWORK)), puck=n % 2)
            for _ in range(70):
                what = random.randrange(9)
                alone += not c.puck and c.role == SERVES
                if not c.puck and random.random() < 0.02:
                    c.puck_comes()
                if what == 0:
                    c.unplug()
                elif what == 1 and not c.link:
                    c.plug()
                elif what == 2:
                    c.router = random.choice((None, None, {"after": random.randrange(40)}))
                elif what < 7 and c.link:
                    mac = random.choice((MACHINE, LAPTOP, ROUTER))
                    c.hears(random.choice((asks(mac), arp(mac, "192.168.8.9"), takes(mac, random.choice(("192.168.77.1", "192.168.8.1"))),
                                           udp(mac, "192.168.8.1", random.choice((67, 5353))))))
                c.run(random.choice((0.25, 1, 5, 14, 130)))
                said = c.said
                sticks_view = sticks._wire({"type": "wire", **said})
                self.assertEqual({k: said[k] for k in sticks_view}, sticks_view)
                self.assertTrue(sticks.wire_said(sticks_view))
                self.assertLessEqual(len(said["peers"]), 1)
                if c.role == SERVES:
                    self.assertEqual(said["ip"], "192.168.77.1/24")
            served += len(c.taken)
        self.assertGreater(served, 60)
        self.assertGreater(alone, 5)


class AtAnAddressOfItsOwn(unittest.TestCase):
    def test_it_stays_that_whatever_is_there(self):
        c = Cable("192.168.0.1/24")
        c.there += [now_and_then(3, arp(MACHINE, "192.168.0.10")), now_and_then(2, SWITCHES + ROUTER + bytes(50))]
        c.plug()
        c.run(60)
        self.assertEqual((c.was, c.said["role"], c.said["ip"]), ([], "fixed", "192.168.0.1/24"))
        self.assertEqual(c.find("192.168.0.10"), "192.168.0.10")
        self.assertEqual(c.find()[0], "refused")                   # (there are switches there: it may not be the only one)

    def test_the_only_one_and_a_few(self):
        c = Cable("192.168.0.1/24")
        c.plug()
        c.hears(arp(MACHINE, "192.168.0.10"))
        self.assertEqual((c.find(), c.said["peers"]), ("192.168.0.10", [{"ip": "192.168.0.10", "name": ""}]))
        c.hears(arp(LAPTOP, "192.168.0.11"))
        self.assertEqual((c.find()[0], len(c.said["peers"])), ("refused", 2))
        for n in range(10, 15):
            c.hears(arp(bytes([2, 0, 0, 0, 0, n]), f"192.168.0.{n + 5}"))
        self.assertEqual((c.said["peers"], c.find("192.168.0.11")), ([], "192.168.0.11"))      # (more than it keeps count of)

    def test_a_machine_that_has_the_same_one(self):
        c = Cable("192.168.0.10/24")
        c.plug()
        c.hears(arp(MACHINE, "192.168.0.10"))
        self.assertEqual((c.said["why"], c.said["heard"]), ("a machine there goes by the stick's own address", ""))


class WhatItSays(unittest.TestCase):
    def test_a_name_can_t_become_anything_else(self):
        c = Cable()
        c.plug()
        c.run(20)
        for name, want in ((b'x","ip":"6.6.6.6', "x???ip???6.6.6.6"), (b"a" * 200, "a" * 32), (b"\x1b[31m\n\\", "??31m??"), (b"", "")):
            with self.subTest(name=name):
                C.cable_leased(c.c, MACHINE, number("192.168.77.2"), name)
                self.assertEqual(c.said["peers"], [{"ip": "192.168.77.2", "name": want}])
        self.assertEqual(c.find('no"such\n'), ("gone", "nothing on its Ethernet cable calls itself no?such?"))
        self.assertLess(len(c.find("x" * 300)[1]), 128)

    def test_something_wrong_with_the_socket_itself(self):
        c = Cable()
        why = b"its Ethernet chip doesn't answer (ESP_ERR_TIMEOUT)"
        C.broken(c.c, why)
        self.assertEqual((c.said["why"], c.find()), (why.decode(), ("gone", why.decode())))

    def test_what_is_no_whole_frame(self):
        c = Cable()
        c.plug()
        for frame in (arp(MACHINE, "192.168.0.10"), udp(ROUTER, "192.168.8.1", 67), asks(LAPTOP)):
            for n in range(len(frame)):
                exact = ctypes.create_string_buffer(frame[:n], n)  # (nothing after it that is ours to read)
                C.cable_heard(c.c, exact, n)
        random.seed(2)
        for _ in range(20_000):
            junk = random.randbytes(random.randrange(70))
            C.cable_heard(c.c, junk, len(junk))
        self.assertEqual(c.said["peers"], [])


class ItsSetting(unittest.TestCase):
    def setting(self, text):
        ip, bits = ctypes.c_uint32(), ctypes.c_int()
        got = C.cable_setting(text.encode(), ctypes.byref(ip), ctypes.byref(bits))
        return got if got != ADDRESS else f"{dotted(ip.value)}/{bits.value}"

    def test_puck_and_the_stick_agree_on_what_it_can_be_told(self):
        """Puck looks at it first (stickware._ethernet), for the person who typed it; the stick again."""
        random.seed(3)
        a = [0, 1, 9, 10, 11, 99, 100, 126, 127, 128, 168, 169, 172, 191, 192, 223, 224, 254, 255, 256, 16, 31, 32]
        texts = ["on", "off", "", "yes", "192.168.0.1", "192.168.0.1/", "/24", "192.168.0.1/024", "192.168.0.1/2 4", "192.168.00.1/24",
                 "192.168.0.1/24/", "192.168.0.1/24x", "1.2.3/24", "10.1.2.3.4/24", "::1/64", "192.168.0.1/-8", "192.168.0.1/255",
                 "192.168.0.1000/24", "0192.168.0.1/24"]
        texts += [f"{random.choice((10, 172, 192, 169, random.choice(a)))}.{random.choice((168, 254, 16, 31, random.choice(a)))}."
                  f"{random.choice(a)}.{random.choice(a)}/{random.randrange(0, 40)}" for _ in range(30_000)]
        good = 0
        for text in texts:
            try:
                puck = stickware._ethernet(text)
            except stickware.NoUpdate:
                puck = NONSENSE
            # (what Puck sends is what it made of it: "/24", for somebody's "/024")
            got = self.setting(puck if isinstance(puck, str) else text)
            self.assertEqual(got, {"on": ON, "off": OFF}.get(puck, puck), text)
            good += isinstance(got, str)
        self.assertGreater(good, 1000)

    def test_and_on_what_a_host_is(self):
        """What wire.address() lets through is either an address in numbers to the stick, or a name, and never read past."""
        c = Cable("192.168.0.1/24")
        c.plug()
        for host in ("192.168.0.9", "cycler", "2nd-cycler", "192.168.0", "192.168.0.9.x", "192.168.0.256", "1.2.3.4.5", "x" * 253):
            with self.subTest(host=host):
                self.assertEqual(wire.address(f"stick:bench/{host}", 80).host, host)
                got = c.find(host)
                self.assertEqual(got if host == "192.168.0.9" else got[0], "192.168.0.9" if host == "192.168.0.9" else "gone")


if __name__ == "__main__":
    unittest.main()
