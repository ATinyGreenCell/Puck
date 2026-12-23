"""The stick's reading of a NanoDrop's traffic (main/nanodrop.c), against Puck's own (machines/nanodrop.py), on the same
bytes: the driver measures on the tests' stand-in for the instrument, and the C sees every packet of it go by, as it does
on the stick. And which commands it lets through.

    cd server && .venv/bin/python -m unittest discover -s ../stick/test -t ../stick/test
"""

import ctypes
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[1] / "server" / "src"), str(HERE.parents[1] / "server" / "tests")]

from fake_nanodrop import COEFFS, FakeND, pack                             # noqa: E402
from puck_server.machines import nanodrop as puck                          # noqa: E402
from puck_server.machines import usb                                       # noqa: E402
from puck_server.machines.nanodrop import EP_DATA, EP_TEXT, ND1000         # noqa: E402

C = HERE.parent / "main" / "nanodrop.c"


class Nd(ctypes.Structure):
    _fields_ = [("lamp", ctypes.c_bool), ("magnet", ctypes.c_bool), ("flashed", ctypes.c_bool),
                ("integration_ms", ctypes.c_int), ("c", ctypes.c_double * 4), ("have", ctypes.c_uint8),
                ("raw", ctypes.c_uint8 * 4097), ("got", ctypes.c_size_t), ("spectra", ctypes.c_uint32),
                ("broken", ctypes.c_uint32), ("dark", ctypes.c_uint16), ("peak", ctypes.c_uint16),
                ("peak_px", ctypes.c_int), ("full", ctypes.c_int), ("lit", ctypes.c_bool)]


def setUpModule():
    global lib, folder
    folder = tempfile.TemporaryDirectory()
    so = Path(folder.name) / "nanodrop.so"
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-g", "-shared", "-fPIC", "-fsanitize=undefined",
                    "-fno-sanitize-recover", "-static-libubsan", str(C), "-o", str(so)], check=True)
    lib = ctypes.CDLL(str(so))
    lib.nd_in.restype = ctypes.c_bool
    lib.nd_nm.restype = ctypes.c_double
    lib.nd_pixel.restype = ctypes.c_uint16
    lib.nd_lights.restype = lib.nd_darkens.restype = ctypes.c_bool
    lib.nd_refused.restype = ctypes.c_char_p


def tearDownModule():
    folder.cleanup()


class Stick:
    """What the stick keeps, and the two calls it makes."""

    def __init__(self):
        self.nd, self.said, self.spectra = Nd(), [], []
        lib.nd_init(ctypes.byref(self.nd))

    def out(self, data: bytes) -> None:
        say = ctypes.create_string_buffer(120)
        lib.nd_out(ctypes.byref(self.nd), bytes(data), ctypes.c_size_t(len(data)), say, ctypes.c_size_t(120))
        self.said += [say.value.decode()] if say.value else []

    def packet(self, ep: int, data: bytes) -> bool:
        say = ctypes.create_string_buffer(120)
        whole = lib.nd_in(ctypes.byref(self.nd), ep, bytes(data), ctypes.c_size_t(len(data)), say,
                          ctypes.c_size_t(120))
        self.said += [say.value.decode()] if say.value else []
        if whole:
            self.spectra.append(np.array([lib.nd_pixel(ctypes.byref(self.nd), p) for p in range(2048)], float))
        return whole


class Tapped:
    """The driver's link, with the stick listening: a read comes in packets of 64, as usb_dev_read makes them."""

    def __init__(self, fake: FakeND, stick: Stick):
        self.fake, self.stick = fake, stick

    def write(self, ep, data, timeout_ms=1000):
        self.stick.out(bytes(data))
        return self.fake.write(ep, data, timeout_ms)

    def read(self, ep, size, timeout_ms=1000):
        out = b""
        while len(out) < size:
            packet = self.fake.read(ep, 64, timeout_ms)
            self.stick.packet(ep, packet)
            out += packet
            if len(packet) < 64:
                break
        return out

    def run(self, steps):
        return usb.run_steps(self, steps, clock=self.fake.monotonic, sleep=self.fake.sleep)

    def open(self):
        self.fake.open()

    def clear_halt(self, ep):
        self.fake.clear_halt(ep)

    def reset(self):
        self.fake.reset()
        lib.nd_init(ctypes.byref(self.stick.nd))

    def close(self):
        pass


class SameAsPuck(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(puck.time, "sleep")   # (the instrument's settling: there is none here)
        p.start()
        self.addCleanup(p.stop)
        self.fake, self.stick = FakeND(ng_ul=400.0), Stick()
        self.nd = ND1000(Tapped(self.fake, self.stick))
        p = mock.patch.object(puck.time, "time", self.fake.monotonic)
        p.start()
        self.addCleanup(p.stop)

    def test_every_spectrum_of_a_blank_and_a_sample_reads_the_same(self):
        seen = []
        counts = ND1000._counts
        with mock.patch.object(ND1000, "_counts", staticmethod(lambda raw: seen.append(counts(raw)) or seen[-1])):
            self.nd.setup()
            blanks = [self.nd.blank(magnet=False), self.nd.blank(magnet=True)]
            self.fake.on_sample = True
            for blank in blanks:
                self.nd.sample(blank)
        self.assertGreater(len(seen), 30)
        # Every spectrum Puck unpacked, the stick read the same, in the same order. It sees one or two more: a spectrum
        # that 0x01 queued, or one left from a scan that went wrong, crosses the wire and Puck drains it unread.
        left = list(seen)
        for mine in self.stick.spectra:
            if left and np.array_equal(mine, left[0]):
                left.pop(0)
        self.assertEqual(left, [])
        self.assertLessEqual(len(self.stick.spectra) - len(seen), 2)
        self.assertEqual(self.stick.nd.broken, 0)

    def test_the_calibration_and_the_time_read_the_same(self):
        self.nd.setup()
        self.nd._integration(300)
        self.assertEqual(self.nd.integration_ms, 300)
        np.testing.assert_allclose(list(self.stick.nd.c), COEFFS)
        for px in (0, 700, 2047):
            self.assertAlmostEqual(lib.nd_nm(ctypes.byref(self.stick.nd), px), self.nd.wavelengths()[px], places=6)
        self.assertEqual(self.stick.nd.integration_ms, 300)
        nm = self.nd.wavelengths()
        self.assertIn(f"calibration: {nm[0]:.1f} to {nm[-1]:.1f} nm", self.stick.said)

    def test_it_knows_which_spectrum_the_lamp_was_lit_for(self):
        """Every exposure is a dark scan, a lit one, and a dark one after it: the stick sees which was which, so its own
        log says what the light was."""
        self.nd.setup()
        self.stick.said.clear()
        self.nd.expose(flashes=2, scans=1)
        lamps = [s.split("lamp ")[1].split(":")[0] for s in self.stick.said if s.startswith("spectrum ")]
        self.assertEqual(lamps[-3:], ["off", "on", "off"])
        self.assertEqual((self.stick.nd.lamp, self.stick.nd.flashed), (False, False))
        self.assertEqual(self.stick.nd.integration_ms, self.nd.integration_ms)

    def test_a_blank_is_told_as_it_was(self):
        self.nd.setup()
        self.stick.said.clear()
        self.nd.press()
        self.nd.blank(magnet=True)
        self.nd.close()
        said = [s.split(":")[0] for s in self.stick.said]
        self.assertEqual(said[:4], ["arm's magnet on (short path)", "arm's magnet off (1 mm)",
                                    "arm's magnet on (short path)", f"integration time {puck.EXPOSE_MS} ms"])
        self.assertEqual(said[-1], "arm's magnet off (1 mm)")
        pairs = [i for i, s in enumerate(said) if s == "lamp on"]
        self.assertEqual(len(pairs), puck.SCANS)
        for at in pairs:        # dark, then the lamp on and off around the lit one, then a dark after it
            self.assertEqual([said[at - 1].split(",")[1].strip(), said[at + 1], said[at + 2].split(",")[1].strip(),
                              said[at + 3].split(",")[1].strip()],
                             ["lamp off", "lamp off", "lamp on", "lamp off"])


class BadTraffic(unittest.TestCase):
    def feed(self, data: bytes) -> Stick:
        s = Stick()
        for at in range(0, len(data), 64):
            s.packet(EP_DATA, data[at:at + 64])
        return s

    def test_a_short_one_a_long_one_and_nonsense_are_not_spectra(self):
        good = pack(np.full(2048, 500.0))
        for bad in (good[:640] + b"\x69", good + b"\x68", good + bytes(64) + b"\x69", b"\xff" * 4096 + b"\x69"):
            s = self.feed(bad)
            self.assertEqual((len(s.spectra), s.nd.broken >= 1), (0, True), bad[-1:])
        self.assertEqual(len(self.feed(good + b"\x69").spectra), 1)

    def test_a_leftover_sync_byte_is_nothing_and_a_new_scan_starts_clean(self):
        s = self.feed(b"\x69")
        self.assertEqual((s.nd.broken, s.said), (0, []))
        s.packet(EP_DATA, bytes(64))                     # half of something, then a scan is asked for
        s.out(b"\x09")
        for at in range(0, 4097, 64):
            s.packet(EP_DATA, (pack(np.full(2048, 70.0)) + b"\x69")[at:at + 64])
        self.assertEqual((len(s.spectra), s.nd.dark, s.nd.peak), (1, 70, 70))

    def test_too_bright_is_said(self):
        s = self.feed(pack(np.full(2048, 4095.0)) + b"\x69")
        self.assertIn("TOO BRIGHT", s.said[-1])

    def test_random_bytes_never_break_it(self):
        rng = np.random.default_rng(3)
        s = Stick()
        for _ in range(4000):
            data = rng.integers(0, 256, int(rng.integers(0, 65)), dtype=np.uint8).tobytes()
            s.out(data) if rng.random() < 0.3 else s.packet(EP_DATA if rng.random() < 0.8 else EP_TEXT, data)
        self.assertLessEqual(s.nd.got, 4097)


if __name__ == "__main__":
    unittest.main()
