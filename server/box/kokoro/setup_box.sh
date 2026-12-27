#!/usr/bin/env bash
# Puts Puck's NPU voice on the Tiiny box, under /data/puck/kokoro-npu (as tools/box-install does for Cohere under
# /data/puck/cohere). Run it on the machine that has the builds; it touches nothing else on the box.
#
#     server/box/kokoro/setup_box.sh            then, on the box:  /data/puck/kokoro-npu/venv/bin/python \
#                                                   /data/puck/kokoro-npu/kokoro_npu.py   (loads, speaks 3 times)
#
# What it puts there:
#   gen/, dec/        the NPU packages (generator and decoder, one graph a length; one weights.bin each)
#   parts/            the model's own ONNX graphs, cut (front_a.onnx fp32, front_a_int8.onnx, sig, stft, tail,
#                     back_int8) and the AdaIN weights (.npz)
#   src/tiiny_example the NPU runtime's Python layer (tiiny-export's vendor copy)
#   *.py              kokoro_box.py (the voice), kokoro_box_worker.py (its process), kokoro_npu.py (what Puck imports),
#                     kokoro_gen.py, kokoro_dec.py, kokoro_f0.py (a voice's pitch and inflection), ort_source.py
#   venv/             Python 3.12 with torch (CPU), onnxruntime 1.32.0, numpy, tiiny-runtime-base 0.2.0
set -euo pipefail

BOX=${BOX:-tiiny@192.168.1.42}
PORT=${PORT:-3588}
KEY=${KEY:-$HOME/.ssh/id_ed25519}
BUILD=${BUILD:-$HOME/.cache/kokoro-npu}                 # where kokoro_gen.py / kokoro_dec.py / split_onnx.py wrote
GEN=${GEN:-$BUILD/final/gen}                            # a package folder: weights.bin, ports/, generator_*.hmm
DEC=${DEC:-$BUILD/final/dec}
PARTS=${PARTS:-$BUILD/parts}
RUNTIME=${RUNTIME:-$BUILD/tiiny-export/tiiny_export/vendor/tiiny_example/tiiny_example}
ROOT=/data/puck/kokoro-npu
HERE=$(cd "$(dirname "$0")" && pwd)

ssh_box() { ssh -p "$PORT" -i "$KEY" -o BatchMode=yes "$BOX" "$@"; }
copy() { rsync -a --delete -e "ssh -p $PORT -i $KEY -o BatchMode=yes" --exclude __pycache__ "$@"; }

for f in "$GEN/weights.bin.json" "$DEC/weights.bin.json" "$PARTS/front_a.onnx" "$PARTS/back_int8.onnx" "$RUNTIME/common/runtime/resources.py"; do
    [ -e "$f" ] || { echo "missing $f" >&2; exit 1; }
done

echo "== files -> $BOX:$ROOT"
ssh_box "mkdir -p $ROOT/gen $ROOT/dec $ROOT/parts $ROOT/src"
copy "$GEN/" "$BOX:$ROOT/gen/"
copy "$DEC/" "$BOX:$ROOT/dec/"
copy "$PARTS/front_a.onnx" "$PARTS/front_a_int8.onnx" "$PARTS/sig.onnx" "$PARTS/stft.onnx" "$PARTS/tail.onnx" \
     "$PARTS/back_int8.onnx" "$PARTS/adain_fc.npz" "$PARTS/adain_fc_dec.npz" "$PARTS/source.npz" "$BOX:$ROOT/parts/"
copy "$RUNTIME" "$BOX:$ROOT/src/"
copy "$HERE/kokoro_box.py" "$HERE/kokoro_box_worker.py" "$HERE/kokoro_npu.py" "$HERE/kokoro_gen.py" \
     "$HERE/kokoro_dec.py" "$HERE/kokoro_f0.py" "$HERE/ort_source.py" "$BOX:$ROOT/"

echo "== its environment ($ROOT/venv)"
# (Whether its packages import, not whether a venv is there: one cut off halfway is repaired.)
ssh_box "set -e; cd $ROOT; export ORT_DISABLE_TELEMETRY=1
    venv/bin/python -c 'import torch, onnxruntime, numpy, tiiny_runtime' 2>/dev/null && { echo 'already there'; exit 0; }
    export UV_CACHE_DIR=\${UV_CACHE_DIR:-$ROOT/.uv-cache}
    /data/puck/bin/uv venv -q --allow-existing --python /data/puck/python/cpython-3.12-linux-aarch64-gnu/bin/python3.12 venv
    VIRTUAL_ENV=$ROOT/venv /data/puck/bin/uv pip install -q --index-url https://download.pytorch.org/whl/cpu torch
    VIRTUAL_ENV=$ROOT/venv /data/puck/bin/uv pip install -q tiiny-runtime-base==0.2.0 numpy onnxruntime==1.32.0
    venv/bin/python -c 'import torch, onnxruntime, numpy, tiiny_runtime; print(\"installed\")'"

echo "== does it load? (the NPU, briefly)"
ssh_box "ORT_DISABLE_TELEMETRY=1 $ROOT/venv/bin/python $ROOT/kokoro_npu.py $ROOT fp32"
cat <<EOF

To speak with it, Puck's TextToSpeech wraps its processor session (one setting, e.g. PUCK_VOICE_NPU=$ROOT):
    sys.path.insert(0, "$ROOT"); from kokoro_npu import NpuVoice, NpuVoiceUnavailable
    self.kokoro.sess = NpuVoice(self.kokoro.sess, root="$ROOT", front="fp32")   # raises NpuVoiceUnavailable: keep the CPU voice
EOF
