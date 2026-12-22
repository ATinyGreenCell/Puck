"""Cohere Transcribe 2 on the Tiiny box alone: 16 kHz audio -> text.

    features  the box's processor (numpy; torch only for the model's own dither noise)
    encoder   the box's NPU: the package encoder.py built (tiiny-export bec71e5), three lengths: 5.1, 10.2, 20.5 s
    decoder   the box's processor: onnxruntime, cross.onnx once an utterance, step.onnx once a token (greedy)

    from cohere_box import CohereBox
    with CohereBox("/data/puck/npu/cohere") as c:
        text, timings = c.transcribe(audio_float32_16k)

The same text as Puck's cohere_worker.transcribe (language "en", verbatim), from the same model. Speech over 30 s is
cut where it is quietest into pieces of at most 35 s, as the model's own processor does, and each piece is heard
on its own; the encoder needs a graph of 448 frames (35.8 s) for that, and returns None for longer pieces without one."""
import json, os, time
from pathlib import Path
import numpy as np

RATE, HOP, NFFT, WIN, MELS = 16000, 160, 512, 400, 128
PROMPT = [13764, 7, 4, 5, 221, 62]              # ▁ <|startofcontext|> <|startoftranscript|> <|pnc|> <|verbatim|> <|en|>
EOS = 3
L, KV, D, C = 8, 4, 128, 1280
FAST_CORES = {0, 5, 6, 7, 8, 9, 10, 11}         # the box's 2.2-2.6 GHz cores; 1-4 are slow


# ---- features: CohereAsrFeatureExtractor, in numpy ---------------------------------------------

def _window():
    w = np.zeros(NFFT); w[(NFFT - WIN) // 2:(NFFT - WIN) // 2 + WIN] = np.hanning(WIN)   # torch.hann_window(400, periodic=False), centred
    return w


_WINDOW = _window()


def _dither(n):
    """The model's own dither: 1e-5 of torch's normal noise, seeded with the length (so the same audio gives the same
    features every time). Without torch, numpy noise of the same size: a difference far below the room's noise."""
    try:
        import torch
        g = torch.Generator(); g.manual_seed(n)
        return torch.randn(n, dtype=torch.float32, generator=g).numpy()
    except ImportError:
        return np.random.default_rng(n).standard_normal(n).astype(np.float32)


def features(audio, filters):
    """float32 [N] at 16 kHz -> (mel [1 + N//160, 128] float32, n = N//160 frames of speech)."""
    a = np.asarray(audio, np.float32)
    a = a + np.float32(1e-5) * _dither(len(a))
    a = np.concatenate([a[:1], a[1:] - np.float32(0.97) * a[:-1]]).astype(np.float64)
    frames = 1 + len(a) // HOP
    x = np.pad(a, (NFFT // 2, NFFT // 2))
    idx = np.arange(NFFT)[None, :] + HOP * np.arange(frames)[:, None]
    spec = np.fft.rfft(x[idx] * _WINDOW, axis=-1)
    power = spec.real ** 2 + spec.imag ** 2
    mel = np.log(power @ filters.T + 2.0 ** -24)                         # [frames, 128]
    n = len(audio) // HOP
    mean = mel[:n].mean(0)
    std = np.sqrt(((mel[:n] - mean) ** 2).sum(0) / max(n - 1, 1))
    mel = (mel - mean) / (std + 1e-5)
    mel[n:] = 0
    return mel.astype(np.float32), n


def pieces(audio, chunk_s=35.0, window_s=5.0, win=1600, alone_s=30.0):
    """CohereAsrFeatureExtractor._split_audio_chunks_energy: up to 30 s whole; longer, pieces of at most 35 s, each cut
    at the quietest 0.1 s of its last 5 s."""
    n = len(audio)
    if n <= alone_s * RATE: return [audio]
    chunk, ctx = int(round(chunk_s * RATE)), int(round(window_s * RATE))
    if n <= chunk: return [audio]
    cuts, i = [], 0
    while i < n:
        if i + chunk >= n: cuts.append((i, n)); break
        s0, s1 = max(i, i + chunk - ctx), min(i + chunk, n)
        if s1 <= s0: cut = i + chunk
        else:
            seg = audio[s0:s1]
            if len(seg) <= win: cut = (s0 + s1) // 2
            else:
                best, cut = float("inf"), s0
                for j in range(0, len(seg) - win, win):
                    e = float(np.sqrt(np.mean(np.square(seg[j:j + win], dtype=np.float32))))
                    if e < best: best, cut = e, s0 + j
        cut = max(i + 1, min(cut, n)); cuts.append((i, cut)); i = cut
    return [audio[a:b] for a, b in cuts if b > a]


# ---- encoder: the NPU ---------------------------------------------------------------------------

def lengths(n):                       # frames left after each of the three convolutions of stride 2
    out = [n]
    for _ in range(3): out.append((out[-1] - 1) // 2 + 1)
    return out


def inputs(mel, n, T):
    """mel [frames, 128], of which n are speech -> every input of the graph of T frames (as encoder.py built it)."""
    Dh = 1280 // 8
    Lk = lengths(n); assert Lk[3] <= T and n <= 8 * T, (n, T)
    x = np.zeros((1, 1, 8 * T, MELS), np.float16); x[0, 0, :n] = mel[:n]
    on = lambda size, k: (np.arange(size) < k).astype(np.float16)
    t = np.arange(T, dtype=np.float32)[:, None] / 10000 ** (np.arange(0, Dh, 2, dtype=np.float32) / Dh)
    t = np.concatenate([t, t], -1)[None, None]
    v = on(T, Lk[3])
    return dict(mel=x, m0=on(4 * T, Lk[1]).reshape(1, 1, -1, 1), m1=on(2 * T, Lk[2]).reshape(1, 1, -1, 1),
                m2=v.reshape(1, 1, -1, 1), valid=v.reshape(1, -1, 1),
                bias=((1 - v) * -1e4).astype(np.float16).reshape(1, 1, 1, -1),
                cos=np.cos(t).astype(np.float16), sin=np.sin(t).astype(np.float16)), Lk[3]


class NpuEncoder:
    def __init__(self, package):
        import torch
        from tiiny_example.common.runtime.resources import SessionOwner
        from tiiny_example.common.runtime.weights import install_weight_packages
        self.torch = torch
        package = Path(package)
        self.owner = SessionOwner()
        with self.owner.loading_sessions(None):
            install_weight_packages({"weight_manifests": {"encoder": "weights.bin.json"}}, package, self.owner.weight_manager)
            self.graphs = {int(p.stem.split("_")[1]): self.owner.open_session(package / f"{p.stem}_graph.strip.hmm", ports_path=p)
                           for p in package.glob("ports/encoder_*.json")}

    def longest(self):
        return 8 * max(self.graphs)                                      # mel frames

    def __call__(self, mel, n):
        k = lengths(n)[3]; T = min((t for t in self.graphs if t >= k), default=None)
        if T is None or n > 8 * T: return None
        x, k = inputs(mel, n, T)
        out = self.graphs[T].run_named({a: self.torch.from_numpy(b) for a, b in x.items()})["frames"].numpy()[0, :k]
        return out.astype(np.float32)

    def close(self):
        self.owner.close()


# ---- decoder: the processor ----------------------------------------------------------------------

class Decoder:
    """cross.onnx once an utterance, then step.onnx once a token. Either layout decoder_export.py writes (one stacked
    cache tensor) or decoder_fast.py writes (a cache tensor a layer, fused projections: faster, the default)."""

    def __init__(self, folder, threads=4, cross="fast_cross_q8.onnx", step="fast_step_q8.onnx"):
        import onnxruntime as ort
        o = ort.SessionOptions()
        o.intra_op_num_threads = threads; o.inter_op_num_threads = 1
        o.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        o.add_session_config_entry("session.intra_op.allow_spinning", "1")
        self.cross = ort.InferenceSession(str(Path(folder) / cross), o, providers=["CPUExecutionProvider"])
        self.step = ort.InferenceSession(str(Path(folder) / step), o, providers=["CPUExecutionProvider"])
        self.fast = "pk0" in {i.name for i in self.step.get_inputs()}

    def __call__(self, frames, limit):
        """Greedy decoding: the token ids after the prompt, EOS included if it came."""
        if not self.fast:
            ck, cv = self.cross.run(None, {"frames": frames})
            pk = pv = np.zeros((L, KV, 0, D), np.float32)
            nxt, pk, pv = self.step.run(None, {"ids": np.array(PROMPT, np.int64), "pk": pk, "pv": pv, "ck": ck, "cv": cv})
            out = [int(nxt[-1])]
            while out[-1] != EOS and len(out) < limit:
                nxt, pk, pv = self.step.run(None, {"ids": np.array(out[-1:], np.int64), "pk": pk, "pv": pv, "ck": ck, "cv": cv})
                out.append(int(nxt[-1]))
            return out
        c = self.cross.run(None, {"frames": frames})
        feed = {f"ck{i}": c[i] for i in range(L)} | {f"cv{i}": c[L + i] for i in range(L)}
        feed |= {f"p{x}{i}": np.zeros((KV, 0, D), np.float32) for x in "kv" for i in range(L)}
        ids, out = PROMPT, []
        while not out or (out[-1] != EOS and len(out) < limit):
            feed["ids"] = np.array(ids, np.int64)
            r = self.step.run(None, feed)
            out.append(int(r[0][-1])); ids = out[-1:]
            for i in range(L):
                feed[f"pk{i}"], feed[f"pv{i}"] = r[1 + i], r[1 + L + i]
        return out


class CohereBox:
    def __init__(self, root, threads=4, step="fast_step_q8.onnx", cross="fast_cross_q8.onnx", cores=FAST_CORES, encoder="encoder"):
        root = Path(root)
        if cores:
            os.sched_setaffinity(0, cores)
        from tokenizers import Tokenizer
        t = time.perf_counter()
        self.filters = np.load(root / "decoder" / "mel_filters.npy").astype(np.float64)
        self.tokenizer = Tokenizer.from_file(str(root / "decoder" / "tokenizer.json"))
        self.decoder = Decoder(root / "decoder", threads, cross=cross, step=step)
        self.encoder = NpuEncoder(root / encoder)
        self.load_s = time.perf_counter() - t

    def __enter__(self): return self
    def __exit__(self, *exc): self.close()
    def close(self): self.encoder.close()

    def transcribe(self, audio):
        """float32 mono 16 kHz -> (text, timings in seconds); (None, ...) when a piece is too long for the encoder."""
        t0 = time.perf_counter(); timings = {"features": 0.0, "encoder": 0.0, "decoder": 0.0, "tokens": 0, "ids": []}
        limit, texts = min(440, 32 + 10 * len(audio) // RATE), []
        for piece in pieces(np.asarray(audio, np.float32)):
            t1 = time.perf_counter()
            mel, n = features(piece, self.filters)
            t2 = time.perf_counter()
            frames = self.encoder(mel, n)
            t3 = time.perf_counter()
            timings["features"] += t2 - t1; timings["encoder"] += t3 - t2
            if frames is None:
                return None, timings
            ids = self.decoder(frames, limit)
            timings["decoder"] += time.perf_counter() - t3; timings["tokens"] += len(ids); timings["ids"] += ids
            texts.append(self.tokenizer.decode(ids, skip_special_tokens=True).strip())
        texts = [t for t in texts if t]
        text = " ".join([texts[0].rstrip()] + [t.strip() for t in texts[1:]]) if texts else ""
        timings["total"] = time.perf_counter() - t0
        return text, timings
