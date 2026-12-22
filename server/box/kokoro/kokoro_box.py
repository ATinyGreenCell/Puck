"""Kokoro v1.0 on the Tiiny box: its decoder and vocoder on the NPU, the rest on the processor.

    voice = BoxVoice("/data/puck/kokoro-npu", front="fp32")      # raises Unavailable if it can't run here
    audio = voice.run(None, {"tokens": ..., "style": ..., "speed": ...})[0]   # as onnxruntime's session.run
    voice.close()

ROOT holds parts/ (the model's own ONNX graphs, cut: front_a.onnx or front_a_int8.onnx, sig.onnx, stft.onnx,
tail.onnx, back_int8.onnx; the AdaIN weights *.npz) and the NPU packages gen/ and dec/ (one graph a length).

For one phrase:
  processor  front: tokens -> ALBERT, durations, alignment, F0 and energy (asr, F0, N, style)
  NPU        the decoder's 5 AdaIN residual blocks (kokoro_dec.py)          } at the same time
  processor  the harmonic source and its STFT, the model's own ops         }
  NPU        the generator (kokoro_gen.py)
  processor  exp/sin and the inverse STFT (tail.onnx)
A voice's pitch and inflection (feed["pitch"], feed["inflection"], both 1 when they aren't given) are applied to
the pitch curve between the front and everything after it (kokoro_f0.py), whichever way the phrase goes.
A phrase that is surely past the longest graph (from its tokens and speed: never fewer than 2 frames a token at
speed 1) is the int8 model's, whole (front_a_int8 + back_int8, exactly Puck's int8 voice); one found past it only
after the front is finished by the processor from that same front (back_int8: the int8 model's own decoder and
vocoder). Nothing is computed twice. Needs numpy, onnxruntime, torch and the NPU runtime
(tiiny_runtime, tiiny_example); never imports puck_server."""
import sys, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import onnxruntime as ort

sys.path.insert(0, str(Path(__file__).resolve().parent))
import kokoro_dec
import kokoro_f0
import kokoro_gen

ASR, F0, N, S = ("/encoder/MatMul_1_output_0", "/encoder/Reshape_output_0", "/encoder/Reshape_1_output_0", "/decoder/Slice_output_0")
POST = "/decoder/decoder/generator/conv_post/Conv_output_0"
FRONTS = {"fp32": "front_a.onnx", "int8": "front_a_int8.onnx"}
PARTS = ("tail.onnx", "sig.onnx", "stft.onnx", "back_int8.onnx", "adain_fc.npz", "adain_fc_dec.npz", "source.npz")
FRAMES_PER_SECOND = 40           # decoder frames; the generator makes 600 samples of 24 kHz a frame
LEAST_FRAMES_PER_TOKEN = 2.0     # at speed 1; measured 2.3-2.7 (x speed) on phrases of 35-260 tokens, more on short ones


class Unavailable(RuntimeError):
    """The NPU voice can't run here (no NPU, a file missing, a graph that won't load): use the processor's voice."""


def cpu_session(path, threads=8):
    o = ort.SessionOptions(); o.intra_op_num_threads = threads; o.inter_op_num_threads = 1
    o.add_session_config_entry("session.intra_op.allow_spinning", "0")
    o.log_severity_level = 3
    return ort.InferenceSession(str(path), sess_options=o, providers=["CPUExecutionProvider"])


def open_graphs(owner, package, component):
    from tiiny_example.common.runtime.weights import install_weight_packages
    install_weight_packages({"weight_manifests": {component: "weights.bin.json"}}, package, owner.weight_manager)
    return {int(p.stem.split("_")[-1]): owner.open_session(package / f"{p.stem}_graph.strip.hmm", ports_path=p)
            for p in package.glob(f"ports/{component}_*.json")}


class BoxVoice:
    knobs = True        # run() takes "pitch" and "inflection" beside Kokoro's own three inputs

    def __init__(self, root, front="fp32", threads=8, warm=True):
        t0 = time.perf_counter()
        root = Path(root); parts = root / "parts"
        if front not in FRONTS:
            raise ValueError(f"front: fp32 or int8, not {front!r}")
        need = [parts / FRONTS[front], parts / FRONTS["int8"], *(parts / p for p in PARTS), root / "gen" / "weights.bin.json", root / "dec" / "weights.bin.json"]
        missing = [p for p in need if not p.exists()]
        if missing:
            raise Unavailable(f"missing {missing[0]}")
        try:
            import tiiny_runtime
            from tiiny_example.common.runtime.resources import SessionOwner
        except ImportError as e:
            raise Unavailable(f"no NPU runtime: {e}") from None
        if not tiiny_runtime.is_device_present():
            raise Unavailable("no NPU device")
        self.front_name = front
        self.front = cpu_session(parts / FRONTS[front], threads)
        self.front_int8 = self.front if front == "int8" else cpu_session(parts / FRONTS["int8"], threads)
        self.tail = cpu_session(parts / "tail.onnx", 1)
        self.back = cpu_session(parts / "back_int8.onnx", threads)
        self.fc, self.fc_dec = kokoro_gen.load_fc(parts), kokoro_dec.load_fc(parts)
        self.consts = dict(np.load(parts / "source.npz"))
        from ort_source import Source
        self.source = Source(parts, threads)
        self.owner = SessionOwner()
        try:
            with self.owner.loading_sessions(None):
                self.gen = open_graphs(self.owner, root / "gen", "generator")
                self.dec = open_graphs(self.owner, root / "dec", "decoder")
        except Exception as e:
            self.owner.close()
            raise Unavailable(f"the NPU graphs didn't load: {type(e).__name__}: {e}") from None
        self.buckets = sorted(set(self.gen) & set(self.dec))
        if not self.buckets:
            self.owner.close()
            raise Unavailable("no graph lengths in both packages")
        self.side = ThreadPoolExecutor(1, thread_name_prefix="npu-decoder")
        self.last: dict = {}
        # What each length's graphs cost. The compiler's schedules are uneven (measured: 192 frames took 0.73 s where
        # 256 took 0.30), so a phrase goes to the cheapest graph that holds it, not to the shortest.
        self.cost = {B: float(B) for B in self.buckets}
        if warm:            # the first run of each graph allocates: not on a phrase someone is waiting for
            for B in self.buckets:
                self._warm(B)
                self.cost[B] = min(self._warm(B), self._warm(B))   # (the brain shares the NPU: the lower of two)
        self.load_s = time.perf_counter() - t0

    def _warm(self, B):
        """Run both graphs of length B on silence; their NPU time in seconds."""
        import torch
        spent = 0.0
        for graphs, shapes, names in ((self.dec, kokoro_dec.shapes(B), kokoro_dec.NAMES), (self.gen, kokoro_gen.shapes(B), kokoro_gen.NAMES)):
            x = {n: torch.zeros(shapes[n], dtype=torch.float16) for n in names}
            for n in names:
                if n[0] in "mk": x[n] += 1          # masks and length ratios: a full bucket
            graphs[B].run_named(x)
            spent += graphs[B].kernel_seconds
        return spent

    def bucket(self, F):
        """The graph length for a phrase of F frames: the cheapest that holds it, or None past the longest."""
        fits = [B for B in self.buckets if B >= F]
        return min(fits, key=lambda B: (self.cost[B], B)) if fits else None

    def describe(self) -> str:
        top = self.buckets[-1] / FRAMES_PER_SECOND
        used = [B for B in self.buckets if any(self.bucket(F) == B for F in range(1, B + 1))]
        return (f"Tiiny NPU: decoder and vocoder, phrases up to {top:.1f} s (graphs of {', '.join(map(str, used))} frames, "
                f"{', '.join(f'{1e3 * self.cost[B]:.0f}' for B in used)} ms), {self.front_name} front on the processor, "
                f"loaded in {self.load_s:.1f} s")

    # kokoro-onnx asks a session for these when it is built from one; Puck swaps k.sess afterwards
    def get_inputs(self): return self.front.get_inputs()
    def get_outputs(self): return self.tail.get_outputs()

    def _decoder(self, asr, f0, n, s, B):
        import torch
        t = time.perf_counter()
        ins, n2 = kokoro_dec.inputs(asr, f0, n, s, self.fc_dec, self.consts, B)
        g = self.dec[B]
        y = g.run_named({k: torch.from_numpy(ins[k]) for k in kokoro_dec.NAMES})["x"].numpy()
        return np.ascontiguousarray(y[0, :n2].T[None].astype(np.float32)), time.perf_counter() - t

    def run(self, output_names, feed):
        """As onnxruntime's InferenceSession.run for Kokoro: {"tokens", "style", "speed"} -> [audio float32]; and
        with "pitch" (a factor on the voice's own) and "inflection" (how far its melody moves), when given."""
        import torch
        t0 = time.perf_counter()
        feed = dict(feed)
        pitch, inflection = (float(np.asarray(feed.pop(name, 1.0)).ravel()[0]) for name in ("pitch", "inflection"))
        tokens, speed = np.asarray(feed["tokens"]).shape[-1], float(np.asarray(feed["speed"]).ravel()[0])
        if LEAST_FRAMES_PER_TOKEN * tokens / max(speed, 0.1) > self.buckets[-1]:    # surely too long: int8, whole
            asr, f0, n, s = self.front_int8.run(None, feed)
            f0 = kokoro_f0.shape(f0, pitch, inflection)
            audio = self.back.run(None, {ASR: asr, F0: f0, N: n, S: s})[0]
            self.last = dict(F=asr.shape[2], B=None, whole_int8=True, total=time.perf_counter() - t0)
            return [audio]
        asr, f0, n, s = self.front.run(None, feed)
        f0 = kokoro_f0.shape(f0, pitch, inflection)
        t1 = time.perf_counter()
        F = asr.shape[2]
        B = self.bucket(F)
        if B is None:       # longer than the longest graph: the processor finishes it (int8), from this same front
            audio = self.back.run(None, {ASR: asr, F0: f0, N: n, S: s})[0]
            self.last = dict(F=F, B=None, front=t1 - t0, total=time.perf_counter() - t0)
            return [audio]
        job = self.side.submit(self._decoder, asr, f0, n, s, B)          # the NPU, while the processor makes the source
        har = self.source(f0)
        t2 = time.perf_counter()
        x, dec_s = job.result()
        t3 = time.perf_counter()
        ins, n1 = kokoro_gen.inputs(x, har, s, self.fc, B)
        g = self.gen[B]
        spec = g.run_named({k: torch.from_numpy(ins[k]) for k in kokoro_gen.NAMES})["spec"].numpy()
        t4 = time.perf_counter()
        audio = self.tail.run(None, {POST: np.ascontiguousarray(spec[0, :n1].T[None].astype(np.float32))})[0]
        t5 = time.perf_counter()
        self.last = dict(F=F, B=B, front=t1 - t0, source=t2 - t1, dec=dec_s, wait=t3 - t2, gen=t4 - t3, gen_kernel=g.kernel_seconds,
                         tail=t5 - t4, total=t5 - t0)
        return [audio]

    def close(self):
        self.side.shutdown(wait=True)
        self.source.close()
        self.owner.close()
