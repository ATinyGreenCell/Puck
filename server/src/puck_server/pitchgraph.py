"""Give Kokoro's ONNX file two more inputs, "pitch" and "inflection": what lets a voice be higher, lower, livelier
or more level without being another voice.

The model first predicts a pitch curve (F0, in Hz, 0 where there is no voice) and then renders it. This puts a few
nodes between the two. Voiced frames become

    f0 * exp((ln f0 - mean) * (inflection - 1)) * pitch

where mean is the phrase's own average of ln f0 over its voiced frames. So pitch moves the whole curve (the formants
stay where they are, because the model renders the new curve itself: measured 2026-12-20, -6 to +6 semitones asked
for gave -5.96 to +5.94 and the spectral envelope didn't move), and inflection squeezes or stretches the melody
around the phrase's middle (0: monotone, 1: as the voice is, 2: twice the movement). At pitch 1 and inflection 1 the
curve, and so the sound, is the same to the last bit. The curve as rendered also becomes the model's last output.

An ONNX file is a protobuf message: ModelProto{graph = 7}, GraphProto{node = 1, initializer = 5, input = 11,
output = 12}. Only the node that makes the curve is rewritten (its output renamed); everything else is copied as it
is, so this needs no onnx package, and the 325 MB model takes a third of a second.

The voice tuner does the same edit in the browser (voice-tuner/engines/onnx-patch.js). The two must stay the same:
tests/test_voice_tuner.py checks that they give the same bytes. Nothing here imports puck_server or numpy."""
import struct

F0 = "/encoder/Reshape_output_0"       # Kokoro v1.0's pitch curve, 80 values a second, in every export of it seen
VOICED_HZ = 10.0                        # the model's own line between voiced and not (its sine source uses it)
INPUTS = ("pitch", "inflection")


class NotPatchable(ValueError):
    """Not a graph this can be done to (or one it was done to already)."""


def _varint(buf, i):
    n = shift = 0
    while True:
        if i >= len(buf):
            raise NotPatchable("not an ONNX file")
        b = buf[i]
        i += 1
        n |= (b & 0x7F) << shift
        if b < 0x80:
            return n, i
        shift += 7


def _fields(buf, start, end):
    """Every field of the message between start and end: (number, wire type, where it starts, where its payload
    starts, where it ends)."""
    i = start
    while i < end:
        at = i
        key, i = _varint(buf, i)
        wire = key & 7
        if wire == 0:
            body = i
            _, j = _varint(buf, i)
        elif wire == 1:
            body, j = i, i + 8
        elif wire == 2:
            n, body = _varint(buf, i)
            j = body + n
        elif wire == 5:
            body, j = i, i + 4
        else:
            raise NotPatchable("not an ONNX file")
        if j > end:
            raise NotPatchable("not an ONNX file")
        yield key >> 3, wire, at, body, j
        i = j


def _enc_varint(n):
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _len(field, payload):
    return _enc_varint(field << 3 | 2) + _enc_varint(len(payload)) + payload


def _str(field, text):
    return _len(field, text.encode())


def _node(op, inputs, outputs, name, to=None):
    body = b"".join(_str(1, i) for i in inputs) + b"".join(_str(2, o) for o in outputs) + _str(3, name) + _str(4, op)
    if to is not None:    # AttributeProto{name = 1, i = 3, type = 20 (INT = 2)}
        body += _len(5, _str(1, "to") + _enc_varint(3 << 3) + _enc_varint(to) + _enc_varint(20 << 3) + _enc_varint(2))
    return _len(1, body)


def _const(name, value):   # TensorProto{dims = 1, data_type = 2 (FLOAT = 1), float_data = 4 (packed), name = 8}
    return _len(5, _enc_varint(1 << 3) + _enc_varint(1) + _enc_varint(2 << 3) + _enc_varint(1)
                + _len(4, struct.pack("<f", value)) + _str(8, name))


def _input(name):          # ValueInfoProto{name = 1, type = 2 {tensor_type = 1 {elem_type = 1, shape = 2 {dim = 1 {dim_value = 1}}}}}
    shape = _len(1, _enc_varint(1 << 3) + _enc_varint(1))
    return _len(11, _str(1, name) + _len(2, _len(1, _enc_varint(1 << 3) + _enc_varint(1) + _len(2, shape))))


def _output(name):         # the same for an output (GraphProto.output = 12), of whatever shape the graph gives it
    return _len(12, _str(1, name) + _len(2, _len(1, _enc_varint(1 << 3) + _enc_varint(1))))


def patch(model: bytes, f0: str = F0, voiced_hz: float = VOICED_HZ) -> bytes:
    """The model with the two inputs, and the curve as one more output. NotPatchable if it has no such curve, or has
    the inputs already."""
    buf = memoryview(model)
    graph = next(((at, body, end) for field, wire, at, body, end in _fields(buf, 0, len(buf))
                  if field == 7 and wire == 2), None)
    if graph is None:
        raise NotPatchable("not an ONNX file")
    g_at, g_body, g_end = graph
    want, target = f0.encode(), None
    for field, wire, at, body, end in _fields(buf, g_body, g_end):
        if field == 1 and wire == 2:
            for f, w, _a, b, e in _fields(buf, body, end):
                if f == 2 and w == 2 and bytes(buf[b:e]) == want:
                    if target is not None:
                        raise NotPatchable("two nodes make the pitch curve")
                    target = (at, body, end)
        elif field == 11 and wire == 2:
            for f, w, _a, b, e in _fields(buf, body, end):
                if f == 1 and w == 2 and bytes(buf[b:e]) in (n.encode() for n in INPUTS):
                    raise NotPatchable("it has these inputs already")
    if target is None:
        raise NotPatchable(f"no pitch curve called {f0}")
    t_at, t_body, t_end = target
    raw, p = f0 + "/raw", "/pitchgraph/"
    renamed = b"".join(_str(2, raw) if f == 2 and w == 2 and bytes(buf[b:e]) == want else bytes(buf[a:e])
                       for f, w, a, b, e in _fields(buf, t_body, t_end))
    nodes = [
        _node("Greater", [raw, p + "hz"], [p + "voiced"], p + "Greater"),
        _node("Cast", [p + "voiced"], [p + "mask"], p + "Cast", to=1),
        _node("Max", [raw, p + "one"], [p + "safe"], p + "Max"),
        _node("Log", [p + "safe"], [p + "ln"], p + "Log"),
        _node("Mul", [p + "ln", p + "mask"], [p + "ln_voiced"], p + "Mul"),
        _node("ReduceSum", [p + "ln_voiced"], [p + "sum"], p + "ReduceSum"),
        _node("ReduceSum", [p + "mask"], [p + "count"], p + "ReduceSum_1"),
        _node("Max", [p + "count", p + "one"], [p + "frames"], p + "Max_1"),
        _node("Div", [p + "sum", p + "frames"], [p + "mean"], p + "Div"),
        _node("Sub", [p + "ln", p + "mean"], [p + "away"], p + "Sub"),
        _node("Sub", ["inflection", p + "one"], [p + "more"], p + "Sub_1"),
        _node("Mul", [p + "away", p + "more"], [p + "bend"], p + "Mul_1"),
        _node("Exp", [p + "bend"], [p + "ratio"], p + "Exp"),
        _node("Mul", [raw, p + "ratio"], [p + "bent"], p + "Mul_2"),
        _node("Mul", [p + "bent", "pitch"], [p + "pitched"], p + "Mul_3"),
        _node("Where", [p + "voiced", p + "pitched", raw], [f0], p + "Where"),
    ]
    new_graph = b"".join([bytes(buf[g_body:t_at]), _len(1, renamed), *nodes, bytes(buf[t_end:g_end]),
                          _const(p + "hz", voiced_hz), _const(p + "one", 1.0), *(_input(n) for n in INPUTS), _output(f0)])
    return b"".join([bytes(buf[:g_at]), _enc_varint(7 << 3 | 2), _enc_varint(len(new_graph)), new_graph, bytes(buf[g_end:])])
