"""The pretend heating block that machines/skeleton.py drives, as a TCP server in a thread of its own: it warms and cools,
says no to what is out of its range, and can be made to be somebody else, to say nothing, or to go away."""

import socket
import threading
import time


class FakeBlock:
    def __init__(self, room: float = 21.0, rate: float = 400.0) -> None:
        self.t, self.set, self.at, self.room, self.rate = room, None, time.monotonic(), room, rate
        self.says, self.greets, self.mute = "PRETEND BLOCK 2.1", b"", False
        self.asked, self.now, self.most_at_once, self.connections = [], 0, 0, []
        self.lock, self.server = threading.RLock(), socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.server.settimeout(0.05)
        self.open = True
        self.thread = threading.Thread(target=self._accept, daemon=True)
        self.thread.start()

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
            threading.Thread(target=self._talk, args=(conn,), daemon=True).start()

    def _talk(self, conn: socket.socket) -> None:
        with self.lock:
            self.now += 1
            self.most_at_once = max(self.most_at_once, self.now)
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
                self.now -= 1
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
