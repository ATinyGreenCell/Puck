"""A voice's pitch and inflection, on the pitch curve the front hands the decoder here (kokoro_box.py).

Where Kokoro runs as one graph, Puck puts these same sums into the graph itself (puck_server/pitchgraph.py). Here
the model is cut in two and the curve passes between the halves as an array, so they are done on the array: voiced
frames become  f0 * exp((ln f0 - mean) * (inflection - 1)) * pitch,  mean being the phrase's own average of ln f0
over its voiced frames. tests/test_pitchgraph.py holds the two to the same numbers. Needs numpy only."""
import numpy as np

VOICED_HZ = 10.0        # the model's own line between voiced and not


def shape(f0, pitch: float = 1.0, inflection: float = 1.0, voiced_hz: float = VOICED_HZ):
    """The curve as the voice wants it; the very same array at pitch 1 and inflection 1."""
    if pitch == 1.0 and inflection == 1.0:
        return f0
    f0 = np.asarray(f0, np.float32)
    voiced = f0 > np.float32(voiced_hz)
    ln = np.log(np.maximum(f0, np.float32(1.0)))
    mean = (ln * voiced).sum(dtype=np.float32) / np.float32(max(float(voiced.sum()), 1.0))
    bent = f0 * np.exp((ln - mean) * np.float32(inflection - 1.0)) * np.float32(pitch)
    return np.where(voiced, bent, f0).astype(np.float32)
