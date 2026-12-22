"""Kokoro v1.0's decoder blocks on the NPU (encode + decode.0-3: five AdaIN residual blocks, 1024 wide), one graph a length.

    kokoro_dec.py weights MODEL.onnx PARTS_DIR       write PARTS_DIR/dec/model.safetensors, adain_fc_dec.npz, dec_ref.onnx
    kokoro_dec.py check PARTS_DIR REF.npz B           the graph in PyTorch next to ONNX's output (REF from reference_dec)
    kokoro_dec.py build PARTS_DIR OUT_DIR B [B ...]   compile and package

Inputs, frame-major, B frames at 40 a second (F of them the phrase's, the rest zero):
  asr [1, B, 512]; fn [1, B, 2] (F0_conv and N_conv's outputs, made on the processor); ab [1, 20, 1090] (each
  AdaIN's scale and shift, rows A1 B1 A2 B2 a block, zero-padded to 1090 wide); m1 [1, B, 1], m2 [1, 2B, 1]; k1, k2.
Output: x [1, 2B, 512], the generator's input. Masks and norms as in kokoro_gen.py."""
import os, sys, time
from pathlib import Path
import numpy as np

BLOCKS = (("encode", 514, 1024, False), ("decode.0", 1090, 1024, False), ("decode.1", 1090, 1024, False),
          ("decode.2", 1090, 1024, False), ("decode.3", 1090, 512, True))
NAMES, EPS = ("asr", "fn", "ab", "m1", "m2", "k1", "k2"), 1e-5
ASR, F0, N, S, X = ("/encoder/MatMul_1_output_0", "/encoder/Reshape_output_0", "/encoder/Reshape_1_output_0",
                    "/decoder/Slice_output_0", "/decoder/decoder/decode.3/Div_4_output_0")

def shapes(B):
    return dict(asr=(1, B, 512), fn=(1, B, 2), ab=(1, 20, 1090), m1=(1, B, 1), m2=(1, 2 * B, 1), k1=(1, 1, 1), k2=(1, 1, 1))

def conv_f(curve, w, b):
    """Conv1d(1, 1, 3, stride 2, padding 1) on a [1, 2F] curve -> [F]."""
    c = np.concatenate([[0.0], np.asarray(curve, np.float32)[0], [0.0]]).astype(np.float32)
    F = (len(c) - 3) // 2 + 1
    return (w[0] * c[0:2 * F:2] + w[1] * c[1:2 * F + 1:2] + w[2] * c[2:2 * F + 2:2] + b[0]).astype(np.float32)

def inputs(asr, f0, n, s, fc, src, B):
    """asr [1,512,F], F0 and N [1,2F], s [1,128] -> the graph's inputs for bucket B."""
    F = asr.shape[2]; assert F <= B, (F, B)
    a = np.zeros((1, B, 512), np.float16); a[0, :F] = asr[0].T
    fn = np.zeros((1, B, 2), np.float16); fn[0, :F, 0] = conv_f(f0, src["f0w"], src["f0b"]); fn[0, :F, 1] = conv_f(n, src["nw"], src["nb"])
    ab = np.zeros((1, 20, 1090), np.float32)
    for i, (blk, cin, cout, up) in enumerate(BLOCKS):
        for a_, C, (n_, T) in ((1, cin, (F, B)), (2, cout, (2 * F, 2 * B) if up else (F, B))):
            w, b = fc[f"{blk}.norm{a_}"]
            gb = s[0].astype(np.float32) @ w.T + b
            ab[0, 4 * i + 2 * (a_ - 1), :C] = (1 + gb[:C]) * np.sqrt(n_ / T); ab[0, 4 * i + 2 * (a_ - 1) + 1, :C] = gb[C:]
    m1 = (np.arange(B) < F).astype(np.float16).reshape(1, -1, 1); m2 = (np.arange(2 * B) < 2 * F).astype(np.float16).reshape(1, -1, 1)
    k = lambda v: np.full((1, 1, 1), v, np.float16)
    return dict(asr=a, fn=fn, ab=ab.astype(np.float16), m1=m1, m2=m2, k1=k(B / F), k2=k(B / F)), 2 * F

def load_fc(parts):
    z = np.load(Path(parts) / "adain_fc_dec.npz")
    return {k[:-2]: (z[k], z[k[:-2] + "|b"]) for k in z.files if k.endswith("|w")}

def weights(model, parts):
    import onnx
    from onnx import numpy_helper, utils
    from safetensors.numpy import save_file
    parts = Path(parts); m = onnx.load(str(model))
    init = {i.name: numpy_helper.to_array(i) for i in m.graph.initializer}
    W, fc = {}, {}
    for n in m.graph.node:
        if n.op_type in ("Conv", "ConvTranspose") and n.name.startswith("/decoder/decoder/") and "generator" not in n.name and "_conv/" not in n.name:
            path = n.name[len("/decoder/decoder/"):].rsplit("/", 1)[0].replace("/asr_res.0", "")
            w = init[n.input[1]].astype(np.float32)
            if n.op_type == "ConvTranspose":            # depthwise pool: three taps a channel, as [1, 1, C] each
                for t in range(3): W[f"{path}.w{t}"] = np.ascontiguousarray(w[:, 0, t].reshape(1, 1, -1))
                W[f"{path}.bias"] = init[n.input[2]].astype(np.float32).reshape(1, 1, -1)
                continue
            W[f"{path}.weight"] = np.ascontiguousarray(w[:, :, None, :])
            if len(n.input) > 2: W[f"{path}.bias"] = init[n.input[2]].astype(np.float32)
    p = "decoder.decoder."
    for k in init:
        if k.startswith(p) and k.endswith(".fc.weight") and "generator" not in k:
            fc[k[len(p):-len(".fc.weight")]] = (init[k].astype(np.float32), init[k[:-6] + "bias"].astype(np.float32))
    (parts / "dec").mkdir(exist_ok=True)
    save_file(W, str(parts / "dec" / "model.safetensors"))
    np.savez(parts / "adain_fc_dec.npz", **{f"{k}|w": v[0] for k, v in fc.items()}, **{f"{k}|b": v[1] for k, v in fc.items()})
    utils.extract_model(str(model), str(parts / "dec_ref.onnx"), [ASR, F0, N, S], [X], check_model=False)
    sys.path.insert(0, str(Path(__file__).resolve().parent)); from split_onnx import fix_input
    for name, dims in ((ASR, [1, 512, "f"]), (F0, [1, "f2"]), (N, [1, "f2"]), (S, [1, 128])): fix_input(parts / "dec_ref.onnx", name, dims)
    print(sorted(W), sorted(fc))

def graph(B):
    import tiiny_ir as tir
    import tiiny_craft as tc
    from tiiny_craft import CheckpointBinding as CB, component, define, nn, program
    from tiiny_craft.ops.normalization import _norm

    class Conv(nn.Module):
        def __init__(self, name, cin, cout, k, T, bias=True):
            self.T, self.cin, self.cout, self.p = T, cin, cout, (k - 1) // 2
            self.conv = nn.Conv2d(cin, cout, (1, k), layout="NHWC", bias=bias, precision=None)
            b = {"conv.weight": CB(f"{name}.weight", absolute=True)}
            if bias: b["conv.bias"] = CB(f"{name}.bias", absolute=True)
            self.set_checkpoint_bindings(b)
        def forward(self, x):
            if self.p: x = tc.pad(x, (0, 0, self.p, self.p))
            return tc.reshape(self.conv(tc.reshape(x, (1, 1, self.T + 2 * self.p, self.cin))), (1, self.T, self.cout))

    if CONV == "mm":                 # im2col-free 16-bit block-float matmuls (npuconv.py): the default conv is off by ~1.3%
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from npuconv import make_conv
        MMConv = make_conv(tc, nn, CB)
        Conv = lambda name, cin, cout, k, T, bias=True: MMConv(name, cin, cout, k, T)

    def leaky(x): return tc.maximum(x, tc.mul(x, 0.2))

    def adain(x, A, Bv, nm, k):
        mu = tc.mul(tc.reduce_mean(x, dim=1, keepdim=True), k)
        return _norm(tc.add(x, tc.mul(nm, mu)), A, Bv, (1,), EPS, force_fp32=NORM32, saturate=False)

    class Pool(nn.Module):
        """Depthwise ConvTranspose1d(k 3, stride 2, padding 1, output_padding 1): even = w1 x + b, odd = w2 x + w0 x[+1] + b."""
        def __init__(self, name, C):
            self.C = C; self.w0, self.w1, self.w2, self.b = (nn.Parameter((1, 1, C)) for _ in range(4))
            self.set_checkpoint_bindings({"w0": CB(f"{name}.w0", absolute=True), "w1": CB(f"{name}.w1", absolute=True),
                                          "w2": CB(f"{name}.w2", absolute=True), "b": CB(f"{name}.bias", absolute=True)})
        def forward(self, x):
            nxt = tc.pad(tc.Slice(1, 1, B)(x), (0, 0, 0, 1))
            even = tc.add(tc.mul(x, self.w1.value()), self.b.value())
            odd = tc.add(tc.add(tc.mul(x, self.w2.value()), tc.mul(nxt, self.w0.value())), self.b.value())
            two = tc.concat((tc.reshape(even, (1, B, 1, self.C)), tc.reshape(odd, (1, B, 1, self.C))), dim=2)
            return tc.reshape(two, (1, 2 * B, self.C))

    class Block(nn.Module):
        def __init__(self, name, cin, cout, up):
            self.cin, self.cout, self.up = cin, cout, up
            T2 = 2 * B if up else B
            self.conv1, self.conv2 = Conv(f"{name}/conv1", cin, cout, 3, T2), Conv(f"{name}/conv2", cout, cout, 3, T2)
            self.sc = Conv(f"{name}/conv1x1", cin, cout, 1, T2, bias=False)
            self.pool = Pool(f"{name}/pool", cin) if up else None
        def forward(self, x, ab, row, m1, m2, nm1, nm2, k1, k2):
            r = lambda i, C: tc.Slice(2, 0, C)(tc.Slice(1, row + i, row + i + 1)(ab))
            h = tc.mul(leaky(adain(x, r(0, self.cin), r(1, self.cin), nm1, k1)), m1)
            m, nm, k = (m2, nm2, k2) if self.up else (m1, nm1, k1)
            if self.up: h = tc.mul(self.pool(h), m2)
            h = tc.mul(self.conv1(h), m)
            h = tc.mul(leaky(adain(h, r(2, self.cout), r(3, self.cout), nm, k)), m)
            h = tc.mul(self.conv2(h), m)
            s = x
            if self.up:
                s = tc.reshape(x, (1, B, 1, self.cin)); s = tc.reshape(tc.concat((s, s), dim=2), (1, 2 * B, self.cin))
            return tc.mul(tc.add(h, self.sc(s)), 2 ** -0.5)

    class Decoder(nn.Model):
        def __init__(self):
            self.asr_res = Conv("asr_res", 512, 64, 1, B)
            self.blocks = nn.ModuleList([Block(n, ci, co, up) for n, ci, co, up in BLOCKS])
        @component(checkpoint="")
        def forward(self, asr: tc.Tensor, fn: tc.Tensor, ab: tc.Tensor, m1: tc.Tensor, m2: tc.Tensor, k1: tc.Tensor, k2: tc.Tensor) -> tc.Tensor:
            nm1, nm2 = tc.sub(1.0, m1), tc.sub(1.0, m2)
            res = tc.mul(self.asr_res(asr), m1)
            x = tc.concat((asr, fn), dim=2)
            for i, blk in enumerate(self.blocks):
                if i: x = tc.concat((x, res, fn), dim=2)
                x = blk(x, ab, 4 * i, m1, m2, nm1, nm2, k1, k2)
            return x

    class Program(nn.Module):
        def __init__(self): self.dec = Decoder()
        @program
        def forward(self, asr, fn, ab, m1, m2, k1, k2): return {"x": self.dec(asr, fn, ab, m1, m2, k1, k2)}

    s = shapes(B)
    return define(Program(), *(tir.TensorSpec(s[n]) for n in NAMES))

def resolver(parts, registry, cache):
    from tiiny_export.exporters.common.craft import CraftWeightResolver
    return CraftWeightResolver(Path(parts) / ("dec16" if CONV == "mm" else "dec"), registry, cache_dir=cache)

def mm_store(parts):
    from safetensors.numpy import load_file, save_file
    sys.path.insert(0, str(Path(__file__).resolve().parent)); from npuconv import mm_weights
    W = load_file(str(Path(parts) / "dec" / "model.safetensors")); W.update(mm_weights(W))
    (Path(parts) / "dec16").mkdir(exist_ok=True); save_file(W, str(Path(parts) / "dec16" / "model.safetensors"))

def check(parts, ref, B):
    import tempfile, torch, tiiny_craft as tc
    sys.path.insert(0, str(Path(__file__).resolve().parent)); from kokoro_gen import torch_norm; torch_norm()
    r = np.load(ref); B = int(B); d = graph(B)
    x, n2 = inputs(r["asr"], r["f0"], r["n"], r["s"], load_fc(parts), dict(np.load(Path(parts) / "source.npz")), B)
    with tempfile.TemporaryDirectory() as t:
        s = tc.Session(tc.WeightStore(resolver(parts, d.weight_registry, Path(t))), dtype=torch.float32)
        with torch.no_grad(): out = s.run(d, *(s.to_device(torch.from_numpy(x[n].astype(np.float32))) for n in NAMES))["x"]
    got, want = out.float().numpy()[0, :n2].T, r["x"][0]
    print(f"B={B}, {n2} of {2*B} frames: rel err {np.linalg.norm(got-want)/np.linalg.norm(want):.5f}, max abs {np.abs(got-want).max():.4f}")

def build(parts, out, *sizes):
    from tiiny_export.core.diagnostics import run_context
    from tiiny_export.exporters.common.craft import CraftExportPipeline, CraftGraphSpec
    from tiiny_export.exporters.common.craft.pipeline import default_cpp_v2_build_options

    class Pipeline(CraftExportPipeline):
        def build_graphs(self):
            return [CraftGraphSpec("decoder", B, f"decoder_{B}", "decoder", (d := graph(B)).program, d.weight_registry,
                                   default_cpp_v2_build_options(jobs=JOBS)) for B in map(int, sizes)]
        def create_resolver(self, group, registry, cache): return resolver(parts, registry, cache)
    out = Path(out); t = time.time()
    with run_context(out / "work", {"action": "compile"}, max_concurrent=CONCURRENT):
        Pipeline(model_dir=Path(parts) / ("dec16" if CONV == "mm" else "dec"), model_name="kokoro_decoder").export_bundle(output_dir=out / "package", cache_dir=out / "cache", max_concurrent=CONCURRENT)
    print(f"built {sizes} in {time.time()-t:.0f} s")

JOBS = int(os.environ.get("JOBS", 4))
CONCURRENT = int(os.environ.get("CONCURRENT", 1))   # graphs compiled at once
CONV = os.environ.get("CONV", "mm")
NORM32 = os.environ.get("NORM32", "1") == "1"   # the hardware norm in fp32 (probe: 0.05% instead of 0.25%)
if __name__ == "__main__": {"weights": weights, "check": check, "build": build, "mm_store": mm_store}[sys.argv[1]](*sys.argv[2:])
