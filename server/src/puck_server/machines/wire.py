"""A machine that speaks TCP, as a plain stream of bytes, wherever its Ethernet cable goes:

- into the home router (or it is on the Wi-Fi): Puck's box connects to it by itself. Its address is HOST, "192.0.2.50"
  or "cycler.local";
- into the Ethernet socket of a Puck stick: the stick connects, and passes the bytes on (sticks.StickWire). Its address
  is stick:NAME for the only machine there, or stick:NAME/HOST. Nobody else on the home network can reach it there, which
  is as well: most machines that can be driven ask nobody who they are.

Either may end in :PORT. A driver is written once against `Wire`, as one for a machine on USB is against usb.Transport,
and runs on either; and on one that is encrypted (TLS), if that is all the machine speaks. What goes wrong is one of the same three: Gone (it isn't there, or it hung up), Timeout (nothing came
in time), and WireError, which both of those are too. Everything here blocks: a driver runs in a worker thread
(asyncio.to_thread), never on the event loop. One thread may send while another receives, for a machine that talks unasked.
"""

from __future__ import annotations

import re
import select
import socket
import ssl
import threading
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from .sticks import STICK_ID, StickWire
from .usb import Gone, Timeout
from .usb import UsbError as WireError

__all__ = ["Address", "Gone", "Knock", "Lines", "LocalWire", "Timeout", "Tls", "Wire", "WireError", "address", "connect", "knock"]

HOST = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
HELLO_MOST = 512       # of what a machine says before it is asked anything (knock)
TALK_S = 5.0           # and for so long it is listened to once it has begun: one that goes on and on has said enough
ANSWER_MOST = 1 << 16  # and of what it says to a line: a list of all that it understands, for one


class Wire(Protocol):
    peer: str                                                       # who it goes to, as it was reached
    def send(self, data: bytes, timeout_s: float = 5.0) -> None: ...    # all of it
    def recv(self, size: int = 4096, timeout_s: float = 1.0) -> bytes: ...   # what there is, as soon as there is
    #                                                                          any; nothing: it hung up
    def close(self) -> None: ...


# ---- where one is ----

@dataclass(frozen=True)
class Address:
    stick: str             # the stick its cable goes into, or "" where Puck's box reaches it by itself
    host: str              # "" for the only machine on a stick's cable
    port: int

    def __str__(self) -> str:
        at = f"stick:{self.stick}{'/' if self.host else ''}" if self.stick else ""
        return f"{at}{self.host}:{self.port}"


def address(text: str, port: int = 0) -> Address:
    """port: for one that names none itself (Kind.port). ValueError, in words, for what isn't an address."""
    rest, stick = text.strip(), ""
    if rest.startswith("stick:"):
        stick, slash, rest = rest.removeprefix("stick:").partition("/")
        if not slash:
            stick, colon, rest = stick.partition(":")
            rest = colon + rest
        elif not rest:
            raise ValueError(f"{text!r} ends too soon: stick:NAME, or stick:NAME/HOST")
        if not STICK_ID.fullmatch(stick):
            raise ValueError(f"{stick!r} isn't a stick's name")
    host, colon, digits = rest.partition(":")
    if colon:
        if not re.fullmatch(r"[0-9]{1,5}", digits):
            raise ValueError(f"{text!r} isn't an address: HOST:PORT, or stick:NAME for one on a stick's Ethernet")
        port = int(digits)
    if not (host == "" and stick) and not HOST.fullmatch(host):
        raise ValueError(f"{host!r} isn't a machine's address: HOST, or stick:NAME for one on a stick's Ethernet")
    if not 0 < port < 65536:
        raise ValueError(f"{port} isn't a port: 1 to 65535" if port else f"at which port? {text.strip()}:PORT")
    return Address(stick, host, port)


def connect(text: str, port: int = 0, timeout_s: float = 5.0, last: bytes = b"", tls: bool = False) -> Wire:
    """A connection to the machine at this address. last: sent to it by the stick, if the stick loses Puck while this is
    open: what makes it safe to be left. (On the home network nobody is left to send it, when it is Puck's own box that
    goes: a machine that mustn't be left running by itself goes on a stick.) tls: encrypted, which a stick can't do by
    itself, so that there is no last with it. ValueError, or a WireError."""
    at = address(text, port)
    if tls and last:
        raise ValueError("a stick can't encrypt what it is to send when Puck is gone")
    wire = StickWire(at.stick, at.host, at.port, timeout_s, last) if at.stick else LocalWire(at.host, at.port, timeout_s)
    if not tls:
        return wire
    try:
        return Tls(wire, timeout_s)
    except BaseException:
        wire.close()
        raise


# ---- from this computer ----

class LocalWire:
    """Over whatever network this computer is on."""

    def __init__(self, host: str, port: int, timeout_s: float = 5.0) -> None:
        self.peer = host
        try:
            self.sock = socket.create_connection((host, port), timeout_s)
        except TimeoutError as e:
            raise Timeout(f"{host} doesn't answer") from e
        except ConnectionRefusedError as e:
            raise Gone(f"{host} is there, but nothing in it answers at port {port}") from e
        except socket.gaierror as e:
            raise Gone(f"nothing on the network is called {host}") from e
        except (OSError, UnicodeError) as e:   # (UnicodeError: a name no network could have)
            raise Gone(f"{host} can't be reached ({getattr(e, 'strerror', None) or e})") from e
        self.sock.setblocking(False)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        # (a machine switched off at the wall says nothing: without this the connection stands for two hours)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in (("TCP_KEEPIDLE", 10), ("TCP_KEEPINTVL", 5), ("TCP_KEEPCNT", 3)):
            if hasattr(socket, name):
                self.sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)

    def _when(self, ready: int, until: float, do):
        """do(), once the socket can be read or written. (Not by the socket's own timeout: there is one for all of it, and a
        thread that sends would set it for the one that receives.)"""
        try:
            poll = select.poll()
            poll.register(self.sock, ready)
            while True:
                if not poll.poll(max(0.0, until - time.monotonic()) * 1000):
                    raise Timeout("no answer in time")
                try:
                    return do()
                except BlockingIOError:
                    continue
        except (OSError, ValueError) as e:   # (ValueError: it has been closed)
            raise Gone("the connection ended") from e

    def send(self, data: bytes, timeout_s: float = 5.0) -> None:
        left, until = memoryview(bytes(data)), time.monotonic() + timeout_s
        while left:
            left = left[self._when(select.POLLOUT, until, lambda: self.sock.send(left)):]

    def recv(self, size: int = 4096, timeout_s: float = 1.0) -> bytes:
        return self._when(select.POLLIN, time.monotonic() + timeout_s, lambda: self.sock.recv(size))

    def close(self) -> None:
        self.sock.close()


# ---- encrypted ----

def _any_tls() -> ssl.SSLContext:
    """Whatever the machine can do. One on a bench stays as its maker left it, with TLS 1.0 and a certificate that nobody
    vouches for. So this keeps out who listens, and doesn't prove who is there: what it says of itself, and a cable of its
    own, have to do that."""
    how = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    how.check_hostname, how.verify_mode = False, ssl.CERT_NONE
    how.minimum_version = ssl.TLSVersion.MINIMUM_SUPPORTED
    how.set_ciphers("ALL:!aNULL:!eNULL:@SECLEVEL=0")
    # (its side may be from before 2010; and to begin anew in the middle, nobody needs that)
    how.options |= ssl.OP_LEGACY_SERVER_CONNECT | ssl.OP_NO_RENEGOTIATION
    return how


class Tls:
    """A wire.Wire in another: what goes through that one is encrypted. One thread may send while another receives."""

    def __init__(self, inner: Wire, timeout_s: float = 5.0) -> None:
        self.inner, self.peer, self._over = inner, inner.peer, False
        self._came, self._goes = ssl.MemoryBIO(), ssl.MemoryBIO()
        self._tls = _any_tls().wrap_bio(self._came, self._goes)
        self._lock, self._sending = threading.Lock(), threading.Lock()     # (for OpenSSL; and for the order of what goes out)
        try:
            self._do(self._tls.do_handshake, time.monotonic() + timeout_s)
        except ssl.SSLEOFError:
            raise Gone("it hung up instead of speaking encrypted") from None
        except ssl.SSLError as e:
            raise WireError(f"it doesn't speak encrypted there, or not as Puck does ({(e.reason or str(e)).lower().replace('_', ' ')})") \
                from None
        self.how = f"{self._tls.version()}, {(self._tls.cipher() or ('?',))[0]}"

    def _do(self, what, until: float):
        """what(), again each time that more has come from the machine, for as long as it needs more. Whatever it wants
        the machine to have goes out."""
        while True:
            with self._lock:
                try:
                    done, more = what(), False
                except ssl.SSLWantReadError:
                    done, more = None, True
                except ssl.SSLError:
                    self._over = True
                    raise
            self._send_on(until)
            if not more:
                return done
            some = self.inner.recv(16_384, max(0.0, until - time.monotonic()))
            with self._lock:
                self._came.write(some) if some else self._came.write_eof()

    def _send_on(self, until: float) -> None:
        with self._sending:
            with self._lock:
                data = self._goes.read()
            if not data:
                return
            try:
                self.inner.send(data, max(0.05, until - time.monotonic()))
            except BaseException:          # (half of it is there, maybe: nothing after that would make sense to the machine)
                self._over = True
                raise

    def send(self, data: bytes, timeout_s: float = 5.0) -> None:
        left, until = memoryview(bytes(data)), time.monotonic() + timeout_s
        while left:
            if self._over:
                raise Gone("that connection has ended")
            try:
                left = left[self._do(lambda: self._tls.write(left), until):]
            except ssl.SSLError as e:
                raise Gone("the connection ended") from e

    def recv(self, size: int = 4096, timeout_s: float = 1.0) -> bytes:
        try:
            return self._do(lambda: self._tls.read(size), time.monotonic() + timeout_s)
        except (ssl.SSLZeroReturnError, ssl.SSLEOFError):  # (with a goodbye, and without)
            return b""
        except ssl.SSLError as e:
            raise Gone("what came from it makes no sense any more, and the connection was given up") from e

    def close(self) -> None:
        try:
            if not self._over:
                with self._lock:
                    try:
                        self._tls.unwrap()                 # (goodbye. Nobody waits for its own)
                    except (ssl.SSLError, ValueError):
                        pass
                self._send_on(time.monotonic() + 1.0)
        except WireError:
            pass
        finally:
            self._over = True
            self.inner.close()


# ---- one that speaks in lines ----

class Lines:
    """Whole lines of text to a machine and from it: what has come after the end of one is kept for the next."""

    def __init__(self, wire: Wire, end: bytes = b"\r\n", most: int = 1 << 20) -> None:
        self.wire, self.end, self.most, self._have = wire, end, most, b""

    def say(self, line: str) -> None:
        data = line.encode()
        # (a sample's name with a line's end in it would be a command of its own)
        if any(c in data for c in b"\r\n") or self.end in data:
            raise ValueError("that is more than one line")
        self.wire.send(data + self.end)

    def hear(self, timeout_s: float = 2.0) -> str:
        """The next line, without its end."""
        until = time.monotonic() + timeout_s
        while self.end not in self._have:
            if len(self._have) > self.most:
                raise WireError("it began a line, and never ended it")
            if (left := until - time.monotonic()) <= 0:
                raise Timeout("no answer in time")
            some = self.wire.recv(4096, left)
            if not some:
                raise Gone("it hung up")
            self._have += some
        line, _, self._have = self._have.partition(self.end)
        return line.decode("utf-8", "replace")

    def ask(self, line: str, timeout_s: float = 2.0) -> str:
        self.say(line)
        return self.hear(timeout_s)


# ---- who is there ----

@dataclass(frozen=True)
class Knock:
    port: int
    answers: bool
    words: str             # what it said without being asked, or why it doesn't answer
    said: tuple[str, ...] = ()   # to each line it was asked
    how: str = ""          # encrypted: with what


def _heard(wire: Wire, listen_s: float, silence: str, most: int) -> str:
    """What it says within this time, and what comes right behind that."""
    said, why, until = b"", "it hung up at once", float("inf")
    try:
        while (len(said) < most and time.monotonic() < until
               and (more := wire.recv(min(4096, most - len(said)), 0.2 if said else listen_s))):
            until = until if said else time.monotonic() + TALK_S
            said += more
    except Timeout:
        why = silence
    except WireError as e:
        why = str(e)
    return repr(said.decode("latin-1"))[1:-1] if said else why


def _asked(wire: Wire, line: str, listen_s: float) -> str:
    try:
        Lines(wire).say(line)
    except WireError as e:
        return str(e)
    return _heard(wire, listen_s, "no answer", ANSWER_MOST)


def knock(text: str, ports: Iterable[int], listen_s: float = 2.0, timeout_s: float = 3.0,
          ask: Sequence[str] = (), tls: bool = False) -> list[Knock]:
    """Which of these ports of a machine answer, and what each says first. It is for getting to know one that nobody has a
    driver for yet, and nothing is sent to any of them -- but for `ask`, the lines it is then asked, one after the other,
    and with `tls`, what it takes to speak encrypted. (A port in the address itself doesn't count.)"""
    at, out = address(text, 1), []
    for port in ports:
        try:
            wire = connect(str(replace(at, port=port)), timeout_s=timeout_s)
        except (Gone, Timeout) as e:
            out.append(Knock(port, False, str(e)))
            continue
        try:
            if tls:
                try:
                    wire = Tls(wire, max(timeout_s, 5.0))  # (a small machine takes its time over that)
                except WireError as e:
                    out.append(Knock(port, True, str(e)))
                    continue
            words = _heard(wire, listen_s, "it waits to be spoken to", HELLO_MOST)
            out.append(Knock(port, True, words, tuple(_asked(wire, line, listen_s) for line in ask), getattr(wire, "how", "")))
        finally:
            wire.close()
    return out
