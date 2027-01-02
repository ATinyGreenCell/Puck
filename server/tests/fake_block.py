"""The pretend heating block that machines/skeleton.py drives, as a TCP server in a thread of its own: it warms and cools,
says no to what is out of its range, and can be made to be somebody else, to say nothing, or to go away. With `tls` it
speaks only encrypted, as old as that asks for."""

import datetime
import functools
import socket
import ssl
import tempfile
import threading
import time
import warnings


@functools.cache
def _own_certificate() -> bytes:
    """A key and a certificate that nobody vouches for and that has run out, as weak as they were when such machines were made."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    key = rsa.generate_private_key(65537, 1024)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "a pretend machine")])
    day = datetime.datetime(2014, 1, 1)
    made = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(7) \
        .not_valid_before(day).not_valid_after(day + datetime.timedelta(365)).sign(key, hashes.SHA256())
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()) \
        + made.public_bytes(serialization.Encoding.PEM)


@functools.cache
def speaks(newest: str = "TLSv1", ciphers: str = "ALL:@SECLEVEL=0") -> ssl.SSLContext:
    """For FakeBlock(tls=): a machine that can do no better than that."""
    how = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        how.minimum_version, how.maximum_version = ssl.TLSVersion.MINIMUM_SUPPORTED, ssl.TLSVersion[newest]
    how.set_ciphers(ciphers)
    with tempfile.NamedTemporaryFile() as f:
        f.write(_own_certificate())
        f.flush()
        how.load_cert_chain(f.name)
    return how


def _hung_up(conn: socket.socket) -> bool:
    """Whether Puck has closed it. Who talks there may see that only later, and beside many other tests two counted as
    connected at once where one had gone before the other came (2027-01-01)."""
    try:
        return conn.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT) == b""
    except BlockingIOError:
        return False
    except ValueError:      # (an encrypted one can't be looked into like that)
        return False
    except OSError:
        return True


class FakeBlock:
    def __init__(self, room: float = 21.0, rate: float = 400.0, tls: ssl.SSLContext | None = None) -> None:
        self.tls = tls
        self.t, self.set, self.at, self.room, self.rate = room, None, time.monotonic(), room, rate
        self.says, self.greets, self.mute = "PRETEND BLOCK 2.1", b"", False
        self.asked, self.talking, self.most_at_once, self.connections = [], [], 0, []
        self.lock, self.server = threading.RLock(), socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.server.settimeout(0.05)
        self.open = True
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

    @property
    def now(self) -> int:
        """How many are connected to it."""
        return len(self.talking)

    @property
    def address(self) -> str:
        return f"127.0.0.1:{self.port}"

    def temperature(self) -> float:
        with self.lock:
            now = time.monotonic()
            to, most = self.room if self.set is None else self.set, self.rate * (now - self.at)
            self.t += max(-most, min(most, to - self.t))
            self.at = now
            return self.t

    def _accept(self) -> None:
        while self.open:
            try:
                conn, _ = self.server.accept()
            except TimeoutError:
                continue
            except OSError:
                return
            self.connections.append(conn)
            threading.Thread(target=self._begin, args=(conn,), daemon=True).start()

    def _begin(self, conn: socket.socket) -> None:
        if self.tls:
            try:
                conn = self.tls.wrap_socket(conn, server_side=True)
            except OSError:                # (it doesn't speak that. ssl's errors are OSErrors)
                return
            self.connections.append(conn)
        self._talk(conn)

    def _talk(self, conn: socket.socket) -> None:
        with self.lock:
            self.talking = [c for c in self.talking if not _hung_up(c)] + [conn]
            self.most_at_once = max(self.most_at_once, len(self.talking))
        have = b""
        try:
            conn.sendall(self.greets)
            while data := conn.recv(4096):
                have += data
                while b"\r\n" in have:
                    line, _, have = have.partition(b"\r\n")
                    if not self.mute:
                        conn.sendall(self.answer(line.decode()).encode() + b"\r\n")
        except OSError:
            pass
        finally:
            with self.lock:
                self.talking = [c for c in self.talking if c is not conn]
            conn.close()

    def answer(self, line: str) -> str:
        with self.lock:
            self.asked.append(line)
            word, _, value = line.partition(" ")
            if line == "ID?":
                return self.says
            if line == "TEMP?":
                return f"{self.temperature():.1f}"
            if line == "SET?":
                return "OFF" if self.set is None else f"{self.set:.1f}"
            if word == "SET":
                self.temperature()
                if not 4 <= float(value) <= 99:
                    return "ERR out of range"
                self.set = float(value)
                return "OK"
            if line == "OFF":
                self.temperature()
                self.set = None
                return "OK"
            return "ERR what?"

    def hang_up(self) -> None:
        """Every connection ends, as when its cable is pulled; it still answers a new one."""
        for conn in self.connections:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def close(self) -> None:
        self.open = False
        self.hang_up()
        self.thread.join(2)
        self.server.close()
