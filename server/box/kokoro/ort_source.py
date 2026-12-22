"""Kokoro's harmonic source exactly as its ONNX graph computes it, but with the STFT in parallel pieces.

The vocoder reads the phase of STFT bins whose magnitude is ~1e-7 (a 20-sample window over a few harmonics leaves
most bins nearly empty), so those phases are set by float rounding, and any other STFT implementation (numpy's
included) changes the voice audibly (measured: rendering differs at -9 dB). So this runs the model's own ops in
ONNX Runtime: sig.onnx (F0 -> the padded source signal) and stft.onnx (signal -> magnitude, phase). Each STFT
frame reads only its own 20 samples, so cutting the signal into overlapping pieces and transforming them on
several threads gives the same numbers, bit for bit, in a fraction of the time (ORT's STFT is single-threaded)."""
from concurrent.futures import ThreadPoolExecutor
import numpy as np, onnxruntime as ort

F0, SIG = "/encoder/Reshape_output_0", "/decoder/decoder/generator/Reshape_3_output_0"


class Source:
    def __init__(self, parts, threads=8):
        o = ort.SessionOptions(); o.intra_op_num_threads = 1; o.inter_op_num_threads = 1
        o.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self.sig = ort.InferenceSession(str(parts / "sig.onnx"), sess_options=o, providers=["CPUExecutionProvider"])
        o.enable_cpu_mem_arena = False
        # one session a thread: concurrent runs of one session's STFT slowed each other 3x (measured)
        self.stfts = [ort.InferenceSession(str(parts / "stft.onnx"), sess_options=o, providers=["CPUExecutionProvider"]) for _ in range(threads)]
        self.pool, self.n = ThreadPoolExecutor(threads), threads

    def __call__(self, f0):
        x = self.sig.run(None, {F0: np.asarray(f0, np.float32)})[0]         # [1, 600F + 20]
        frames = (x.shape[1] - 20) // 5 + 1
        cuts = (np.linspace(0, frames, self.n + 1) // 16 * 16).astype(int); cuts[-1] = frames   # starts 64-byte aligned, as in the whole signal
        parts = [(a, b) for a, b in zip(cuts[:-1], cuts[1:]) if b > a]
        outs = self.pool.map(lambda i: self.stfts[i].run(None, {SIG: np.ascontiguousarray(x[:, 5 * parts[i][0]: 5 * (parts[i][1] - 1) + 20])})[0], range(len(parts)))
        return np.concatenate(list(outs), axis=2)

    def close(self):
        self.pool.shutdown(wait=True)
