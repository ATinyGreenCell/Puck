"""quick.py, the clock of all the others: no wait is sat out, and none is cut short."""

import asyncio
import http.server
import subprocess
import sys
import threading
import time
import unittest
import urllib.request

import quick


class NobodySitsItOut(unittest.TestCase):
    """What only waits is over at once, whoever waits. (By the real clock; the limit is for a very busy computer.)"""

    def setUp(self):
        began = quick.real_clock()
        self.addCleanup(lambda: self.assertLess(quick.real_clock() - began, 20))

    def test_a_loop(self):
        async def waits():
            began, order = time.monotonic(), []

            async def one(after, name):
                await asyncio.sleep(after)
                order.append((name, round(time.monotonic() - began)))
            await asyncio.gather(one(3000, "c"), one(1000, "a"), one(2000, "b"))
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(asyncio.Event().wait(), 500)
            return order, round(time.monotonic() - began)
        self.assertEqual(quick.run(waits()), ([("a", 1000), ("b", 2000), ("c", 3000)], 3500))

    def test_a_thread_beside_it_and_one_of_a_pool(self):
        async def waits():
            began, woke = time.monotonic(), []

            def sleeps(after):
                time.sleep(after)
                woke.append((after, round(time.monotonic() - began)))
            other = threading.Thread(target=sleeps, args=(700,))
            other.start()
            await asyncio.gather(asyncio.to_thread(sleeps, 900), asyncio.sleep(800))
            other.join()
            return woke
        self.assertEqual(quick.run(waits()), [(700, 700), (900, 900)])

    def test_nor_a_plain_test(self):
        began = time.perf_counter()
        time.sleep(1000)
        self.assertGreaterEqual(time.perf_counter() - began, 1000)

    def test_with_a_connection_open(self):
        async def talks():
            async def answers(reader, writer):
                await reader.readline()
                await asyncio.sleep(30)
                writer.write(b"late\n")
                await writer.drain()
                writer.close()
            server = await asyncio.start_server(answers, "127.0.0.1", 0)
            reader, writer = await asyncio.open_connection(*server.sockets[0].getsockname())
            writer.write(b"hello\n")
            got = await asyncio.wait_for(reader.readline(), 60)
            writer.close()
            server.close()
            return got
        self.assertEqual(quick.run(talks()), b"late\n")


class NothingIsCutShort(unittest.TestCase):
    """What somebody else is at takes the time it takes: a limit that is far enough away isn't reached meanwhile."""

    def within(self, minutes, waits):
        async def limited():
            return await asyncio.wait_for(waits, minutes * 60)
        return quick.run(limited())

    def test_a_thread_at_work(self):
        def works():
            end, n = quick.real_clock() + 0.2, 0
            while quick.real_clock() < end:
                n += 1
            return n > 0

        async def beside():
            done = asyncio.Event()
            loop = asyncio.get_running_loop()
            threading.Thread(target=lambda: (works(), loop.call_soon_threadsafe(done.set))).start()
            return await done.wait()
        self.assertTrue(self.within(1, asyncio.to_thread(works)))
        self.assertTrue(self.within(1, beside()))

    def test_a_program(self):
        async def runs():
            its = await asyncio.create_subprocess_exec(sys.executable, "-c", "import time; time.sleep(0.3); print('done')",
                                                       stdout=subprocess.PIPE)
            return (await its.communicate())[0]
        self.assertEqual(self.within(1, runs()), b"done\n")

    def test_a_server_in_a_thread(self):
        class Slow(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                quick.real_sleep(0.3)
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b"here")

            def log_message(self, *args): pass
        server = http.server.HTTPServer(("127.0.0.1", 0), Slow)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def asks():
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/", timeout=30) as r:
                return r.read()
        self.assertEqual(self.within(1, asyncio.to_thread(asks)), b"here")

        async def asks_itself():
            reader, writer = await asyncio.open_connection("127.0.0.1", server.server_port)
            writer.write(b"GET / HTTP/1.0\r\n\r\n")
            return (await reader.read())[-4:]
        self.assertEqual(self.within(1, asks_itself()), b"here")

    def test_nor_the_date(self):
        real = time.time()
        quick.run(asyncio.sleep(100_000))
        self.assertLess(time.time() - real, 1000)


class AtMost(unittest.TestCase):
    def test_what_keeps_the_processor_busy_and_what_only_waits(self):
        def busy(seconds):
            end = time.thread_time() + seconds
            while time.thread_time() < end:
                pass
        with quick.at_most(0.2):
            busy(0.02)
            quick.real_sleep(0.4)
        with self.assertRaisesRegex(AssertionError, r"^humming: it kept the processor busy for \d"), quick.at_most(0.005, "humming"):
            busy(0.5)
