"""Kokoro v1.0's vocoder network on the NPU: the generator from its input to conv_post, one static graph a length.

    kokoro_gen.py check PARTS_DIR REF.npz B          the graph in PyTorch (tiiny_craft Session) next to ONNX's output
    kokoro_gen.py build PARTS_DIR OUT_DIR B [B ...]  compile and package

B is a length bucket in decoder frames (40 a second; 1 frame = 600 samples at 24 kHz). Inputs, frame-major:
  x    [1, 2B, 512]      the generator's input (decode.3's output, transposed), zero past 2F
  har  [1, 120B+1, 22]   the harmonic source's spectrum (magnitude, phase), zero past 120F+1
  ab0  [1, 48, 256], ab1 [1, 48, 128]   each AdaIN's scale and shift for this style, rows (A1, B1, A2, B2) x 3 a block
  m0   [1, 20B, 1], m1 [1, 120B+1, 1]   1 where a frame is there, 0 past the phrase
  k0, k1 [1, 1, 1]       bucket length / phrase length at each rate (makes a mean over the bucket a mean over the phrase)
Output: spec [1, 120B+1, 22], conv_post's output (exp and sin and the inverse STFT stay on the processor).

Instance norm over a padded bucket: the padded frames are set to the phrase's own mean before the hardware norm, so
they move neither the mean nor the sum of squares; the variance it then divides by is n/T of the true one, which
the caller folds into A (A = (1 + gamma) * sqrt(n/T)). Every convolution sees zeros past the phrase, as in the
original's zero padding, so the frames that are there come out as if the bucket were the phrase's own length."""
import os, sys, time
from pathlib import Path
import numpy as np

UPS = ((10, 5, 512, 256), (6, 3, 256, 128))    # rate, padding, in, out
KERNELS, DILATIONS, NOISE_K, EPS = (3, 7, 11), (1, 3, 5), (7, 11), 1e-5
BLOCKS = (("noise_res.0", "resblocks.0", "resblocks.1", "resblocks.2"), ("noise_res.1", "resblocks.3", "resblocks.4", "resblocks.5"))
NAMES = ("x", "har", "ab0", "ab1", "m0", "m1", "k0", "k1")

def shapes(B):
    return dict(x=(1, 2 * B, 512), har=(1, 120 * B + 1, HC), ab0=(1, 48, 256), ab1=(1, 48, 128),
                m0=(1, 20 * B, 1), m1=(1, 120 * B + 1, 1), k0=(1, 1, 1), k1=(1, 1, 1))

def inputs(x, har, s, fc, B):
    """The processor's half: x [1,512,2F], har [1,22,120F+1], s [1,128] (ONNX layouts) -> the graph's inputs for B."""
    F = x.shape[2] // 2; assert F <= B, (F, B)
    n0, n1, T0, T1 = 20 * F, 120 * F + 1, 20 * B, 120 * B + 1
    xin = np.zeros((1, 2 * B, 512), np.float16); xin[0, :2 * F] = x[0].T
    h = np.zeros((1, T1, HC), np.float16); h[0, :n1, :22] = har[0].T
    abs_ = []
    for i, names in enumerate(BLOCKS):
        C, fix = UPS[i][3], np.sqrt((n0 / T0, n1 / T1)[i])
        rows = []
        for blk in names:
            for j in range(3):
                for a in (1, 2):
                    w, b = fc[f"{blk}.adain{a}.{j}"]
                    gb = s[0].astype(np.float32) @ w.T + b
                    rows += [(1 + gb[:C]) * fix, gb[C:]]
        abs_.append(np.stack(rows)[None].astype(np.float16))
    m0 = (np.arange(T0) < n0).astype(np.float16).reshape(1, -1, 1)
    m1 = (np.arange(T1) < n1).astype(np.float16).reshape(1, -1, 1)
    k = lambda v: np.full((1, 1, 1), v, np.float16)
    return dict(x=xin, har=h, ab0=abs_[0], ab1=abs_[1], m0=m0, m1=m1, k0=k(T0 / n0), k1=k(T1 / n1)), n1

def load_fc(parts):
    z = np.load(Path(parts) / "adain_fc.npz")
    return {k[:-2]: (z[k], z[k[:-2] + "|b"]) for k in z.files if k.endswith("|w")}

def graph(B):
    import tiiny_ir as tir
    import tiiny_craft as tc
    from tiiny_craft import CheckpointBinding as CB, component, define, nn, program
    from tiiny_craft.ops.normalization import _norm
    T1 = 120 * B + 1

    class Conv(nn.Module):
        """Conv1d on frame-major [1, T, Cin] as an NHWC Conv2d over [1, 1, T, Cin]."""
        def __init__(self, name, cin, cout, k, T, dil=1, stride=1, pad=None):
            self.T, self.cin, self.cout = T, cin, cout
            self.p = (k - 1) * dil // 2 if pad is None else pad
            self.Tout = (T + 2 * self.p - dil * (k - 1) - 1) // stride + 1
            self.conv = nn.Conv2d(cin, cout, (1, k), stride=(1, stride), dilation=(1, dil), layout="NHWC", bias=True, precision=precision(cin))
            self.set_checkpoint_bindings({"conv.weight": CB(f"{name}.weight", absolute=True), "conv.bias": CB(f"{name}.bias", absolute=True)})
        def forward(self, x):
            if self.p: x = tc.pad(x, (0, 0, self.p, self.p))
            return tc.reshape(self.conv(tc.reshape(x, (1, 1, self.T + 2 * self.p, self.cin))), (1, self.Tout, self.cout))

    if CONV == "mm":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from npuconv import make_conv
        Conv = make_conv(tc, nn, CB)

    class Snake(nn.Module):
        """x + sin(a x)^2 / a, Kokoro's activation, as the native SnakeBeta."""
        def __init__(self, blk, s, j, C):
            self.alpha, self.beta = nn.Parameter((1, 1, C)), nn.Parameter((1, 1, C))
            self.op = tc.SnakeBeta(eps=0.0)
            self.set_checkpoint_bindings({"alpha": CB(f"{blk}.alpha{s}.{j}", absolute=True), "beta": CB(f"{blk}.beta{s}.{j}", absolute=True)})
        def forward(self, x): return self.op(x, self.alpha.value(), self.beta.value())

    def leaky(x, slope): return tc.maximum(x, tc.mul(x, slope))      # LeakyReLU, as CosyVoice3's HiFT writes it

    def adain(x, A, Bv, keep, nm, k):
        mu = tc.mul(tc.reduce_mean(x, dim=1, keepdim=True), k)          # the phrase's mean (x is 0 past it)
        xf = tc.where(keep, x, mu) if FILL == "where" else tc.add(x, tc.mul(nm, mu))
        return _norm(xf, A, Bv, (1,), EPS, force_fp32=NORM32, saturate=False)

    class ResBlock(nn.Module):
        def __init__(self, blk, C, k, T):
            self.c1 = nn.ModuleList([Conv(f"{blk}.convs1.{j}", C, C, k, T, dil=d) for j, d in enumerate(DILATIONS)])
            self.c2 = nn.ModuleList([Conv(f"{blk}.convs2.{j}", C, C, k, T) for j in range(3)])
            self.s1 = nn.ModuleList([Snake(blk, 1, j, C) for j in range(3)])
            self.s2 = nn.ModuleList([Snake(blk, 2, j, C) for j in range(3)])
        def forward(self, x, ab, row, m, keep, nm, k):
            for j in range(3):
                A1, B1, A2, B2 = (tc.Slice(1, row + 4 * j + i, row + 4 * j + i + 1)(ab) for i in range(4))
                xt = tc.mul(self.s1[j](adain(x, A1, B1, keep, nm, k)), m)
                xt = tc.mul(self.c1[j](xt), m)
                xt = tc.mul(self.s2[j](adain(xt, A2, B2, keep, nm, k)), m)
                x = tc.add(x, tc.mul(self.c2[j](xt), m))
            return x

    class Stage(nn.Model):
        def __init__(self, i):
            u, p, cin, cout = UPS[i]
            self.i, self.cout, self.Tup = i, cout, (20 * B if i == 0 else 120 * B)
            T = self.Tup + i
            self.up = Conv(f"ups{i}", cin, u * cout, 3, 2 * B if i == 0 else 20 * B)
            hc = 64 if CONV == "mm" else 22          # har arrives zero-padded to 64 channels for the 16-bit matmuls
            self.nc = Conv(f"nc{i}", 22, cout, 12, T1, stride=6, pad=3, **({"cin_fed": hc} if CONV == "mm" else {})) if i == 0 else Conv(f"nc{i}", 22, cout, 1, T1, **({"cin_fed": hc} if CONV == "mm" else {}))
            self.noise = ResBlock(BLOCKS[i][0], cout, NOISE_K[i], T)
            self.blocks = nn.ModuleList([ResBlock(BLOCKS[i][1 + j], cout, KERNELS[j], T) for j in range(3)])
        @component(checkpoint="")
        def forward(self, x: tc.Tensor, har: tc.Tensor, ab: tc.Tensor, m: tc.Tensor, k: tc.Tensor) -> tc.Tensor:
            keep = tc.greater(m, 0.5) if FILL == "where" else None
            nm = None if FILL == "where" else tc.sub(1.0, m)
            src = self.noise(tc.mul(self.nc(har), m), ab, 0, m, keep, nm, k)
            x = tc.reshape(self.up(leaky(x, 0.1)), (1, self.Tup, self.cout))
            if self.i == 1: x = tc.concat((tc.Slice(1, 1, 2)(x), x), dim=1)      # ReflectionPad1d((1, 0))
            x = tc.add(tc.mul(x, m), src)
            acc = None
            for j, blk in enumerate(self.blocks):
                y = blk(x, ab, 12 * (j + 1), m, keep, nm, k)
                acc = y if acc is None else tc.add(acc, y)
            out = tc.mul(acc, 1.0 / 3.0)
            return out

    class Post(nn.Model):
        def __init__(self): self.conv = Conv("post", 128, 22, 7, T1)
        @component(checkpoint="")
        def forward(self, x: tc.Tensor) -> tc.Tensor: return self.conv(leaky(x, 0.01))

    class Generator(nn.Module):
        def __init__(self): self.s0, self.s1, self.post = Stage(0), Stage(1), Post()
        @program
        def forward(self, x, har, ab0, ab1, m0, m1, k0, k1):
            return {"spec": self.post(self.s1(self.s0(x, har, ab0, m0, k0), har, ab1, m1, k1))}

    s = shapes(B)
    return define(Generator(), *(tir.TensorSpec(s[n]) for n in NAMES))

def resolver(parts, registry, cache):
    from tiiny_export.exporters.common.craft import CraftWeightResolver
    return CraftWeightResolver(Path(parts) / ("gen16" if CONV == "mm" else "gen"), registry, cache_dir=cache)

def mm_store(parts):
    """parts/gen16/model.safetensors: the generator's weights plus each conv's [k*Cp, Co] matmul form."""
    from safetensors.numpy import load_file, save_file
    sys.path.insert(0, str(Path(__file__).resolve().parent)); from npuconv import mm_weights
    W = load_file(str(Path(parts) / "gen" / "model.safetensors")); W.update(mm_weights(W))
    (Path(parts) / "gen16").mkdir(exist_ok=True); save_file(W, str(Path(parts) / "gen16" / "model.safetensors"))

def torch_norm():
    """The Session has no PyTorch version of the hardware norm (_norm); this one is its definition, in fp32."""
    import torch
    from tiiny_craft.ops.normalization import _norm
    from tiiny_craft.runtime.dispatch import _torch, register
    if _norm in _torch: return
    @register(_norm)
    def run(context, x, weight, bias, axes, eps, *, force_fp32=False, saturate=False):
        v = x.float(); mu = v.mean(dim=axes, keepdim=True); var = (v - mu).square().mean(dim=axes, keepdim=True)
        return ((v - mu) * torch.rsqrt(var + eps) * weight.float() + bias.float()).to(x.dtype)
    # the reference MatMul takes tensors only; let it take a bound parameter too (npuconv's weights)
    from tiiny_craft.ops.matmul import MatMul
    import tiiny_craft.backends.torch.matmul  # noqa: F401 (registers the reference MatMul)
    plain = _torch[MatMul.__call__]
    def matmul_any(context, self, a, b):
        if not isinstance(b, torch.Tensor):
            with context.acquire(b, context.dtype or torch.float32) as t: return plain(context, self, a, t)
        return plain(context, self, a, b)
    _torch[MatMul.__call__] = matmul_any

def check(parts, ref, B, dtype="float32", save=None):
    import tempfile, torch, tiiny_craft as tc
    torch_norm()
    r = np.load(ref); B = int(B); d = graph(B); dt = getattr(torch, dtype)
    x, n1 = inputs(r["x"], r["har"], r["s"], load_fc(parts), B)
    with tempfile.TemporaryDirectory() as t:
        s = tc.Session(tc.WeightStore(resolver(parts, d.weight_registry, Path(t))), dtype=dt)
        t0 = time.time()
        with torch.no_grad(): out = s.run(d, *(s.to_device(torch.from_numpy(x[n].astype(np.float32)).to(dt)) for n in NAMES))["spec"]
    got, want = out.float().numpy()[0, :n1].T, r["post"][0]
    print(f"B={B} {dtype} frames {n1} of {120*B+1}: rel err {np.linalg.norm(got-want)/np.linalg.norm(want):.5f}, max abs {np.abs(got-want).max():.4f} ({time.time()-t0:.1f}s)")
    if save: np.save(save, got[None])

def build(parts, out, *sizes):
    from tiiny_export.core.diagnostics import run_context
    from tiiny_export.exporters.common.craft import CraftExportPipeline, CraftGraphSpec
    from tiiny_export.exporters.common.craft.pipeline import default_cpp_v2_build_options

    class Pipeline(CraftExportPipeline):
        def build_graphs(self):
            specs = []
            for B in map(int, sizes):
                d = graph(B)
                specs.append(CraftGraphSpec("generator", B, f"generator_{B}", "generator", d.program, d.weight_registry,
                                            default_cpp_v2_build_options(jobs=JOBS, flash_attention=0)))
            return specs
        def create_resolver(self, group, registry, cache): return resolver(parts, registry, cache)
    out = Path(out); t = time.time()
    with run_context(out / "work", {"action": "compile"}, max_concurrent=CONCURRENT):
        Pipeline(model_dir=Path(parts) / ("gen16" if CONV == "mm" else "gen"), model_name="kokoro_generator").export_bundle(output_dir=out / "package", cache_dir=out / "cache", max_concurrent=CONCURRENT)
    print(f"built {sizes} in {time.time()-t:.0f} s")

PREC = os.environ.get("PREC", "fp16")     # fp16: precision=None (the compiler's floating point); hmfp8: 8-bit block-float weights

def precision(cin):
    """HMFP(16, 8) (G32E8 block floating point: 16-bit activations, 8-bit weights) where the input channels allow it."""
    if PREC in ("hmfp8", "hmfp16") and cin % 64 == 0:
        from tiiny_craft import HMFP
        return HMFP(16, 8 if PREC == "hmfp8" else 16)
    return None
FILL, JOBS = os.environ.get("FILL", "add"), int(os.environ.get("JOBS", 4))
CONCURRENT = int(os.environ.get("CONCURRENT", 1))   # graphs compiled at once
CONV = os.environ.get("CONV", "mm")       # mm: im2col + HMFP(16,16) matmul (npuconv.py); conv2d: the first version
HC = 64 if CONV == "mm" else 22
NORM32 = os.environ.get("NORM32", "1") == "1"   # the hardware norm in fp32 (probe: 0.05% instead of 0.25%)
if __name__ == "__main__": {"check": check, "build": build, "mm_store": mm_store}[sys.argv[1]](*sys.argv[2:])
