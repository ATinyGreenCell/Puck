"""Setting the microphone's gain for the room: a few seconds of its noise, then a spoken sentence.

Gain moves speech and noise together, so it can't make a voice stand out from a flow hood. What it
does is keep speech loud enough to recognize and quiet enough not to clip. How far speech is above
the noise decides the rest, so that is measured too, and said.
"""

import numpy as np

from .audio import IN_RATE

QUIET_S = 5.0
SKIP_S = 0.5  # the end of Puck's own sentence, still in the air
GAINS_X10 = (240, 270, 300, 330, 345, 360, 375)  # the mic chip's steps, in tenths of a dB
SPEECH_PEAK_DB = -10.0  # where the loudest moments of speech should land: some room left to get louder
CLEAR_DB, HARD_DB = 20.0, 10.0  # speech above the noise: from here it's clear; below here it's hard
ASK_QUIET = "Let's set my microphone. Stay quiet for five seconds."
# The last line stays on the screen to read out. Nothing Puck would act on: a timer ringing through
# a mic check still has to be stoppable, so the check can't ask them to say "set a timer".
ASK_VOICE = ["From where you usually stand, say:", "Hey Puck, can you hear me?"]


def _db(x: float) -> float:
    return 20 * float(np.log10(max(x, 1e-6)))


def speech_levels(utt: np.ndarray) -> tuple[float, float]:
    """(level while speaking, loudest moments), in dB below full scale. The pauses don't count."""
    n = int(IN_RATE * 0.03)
    frames = utt[: len(utt) // n * n].reshape(-1, n) if len(utt) >= n else utt.reshape(1, -1)
    rms = np.sort(np.sqrt(np.mean(frames.astype(np.float64) ** 2, axis=1)))
    return _db(float(np.sqrt(np.mean(rms[len(rms) // 2:] ** 2)))), _db(float(np.percentile(np.abs(utt), 99.9)))


def step(gain_x10: int, up: bool) -> int:
    """The next gain the chip has, up or down (the same one at the end of the range)."""
    beyond = [g for g in GAINS_X10 if (g > gain_x10 if up else g < gain_x10)]
    return (beyond[0] if up else beyond[-1]) if beyond else gain_x10


def nearest(gain_x10: float) -> int:
    return min(GAINS_X10, key=lambda g: abs(g - gain_x10))


def spoken(gain_x10: int) -> str:
    return f"{gain_x10 / 10:g} decibels"


class MicCheck:
    def __init__(self, gain_x10: int) -> None:
        self.gain_x10 = gain_x10
        self.noise_db: float | None = None  # known once the quiet part is over
        self.room_audio = None              # ...and the recording it was measured from
        self._heard: list[np.ndarray] = []

    def hear_room(self, pcm: np.ndarray) -> bool:
        """Some of the quiet part. True once there's enough of it."""
        self._heard.append(pcm)
        if sum(len(x) for x in self._heard) < (SKIP_S + QUIET_S) * IN_RATE:
            return False
        room = np.concatenate(self._heard)[int(SKIP_S * IN_RATE):]
        self.noise_db = _db(float(np.sqrt(np.mean(room.astype(np.float64) ** 2))))
        self.room_audio = room   # worth keeping: the room, recorded on the puck (training data)
        self._heard.clear()
        return True

    def best_gain(self, utt: np.ndarray) -> tuple[int, float]:
        """(the gain to set, how many dB this speech is above the noise)."""
        level, peak = speech_levels(utt)
        # At full scale the real peak is unknown: come down far enough to see it.
        change = -9.0 if peak > -1.0 else SPEECH_PEAK_DB - peak
        return nearest(self.gain_x10 + 10 * change), level - (self.noise_db if self.noise_db is not None else -96.0)


def result(before: int, now: int, above_noise: float) -> str:
    """What Puck says at the end."""
    gain = f"Mic gain is now {spoken(now)}." if now != before else f"The mic gain was right already: {spoken(now)}."
    if above_noise >= CLEAR_DB:
        return f"I hear you clearly. {gain}"
    if above_noise >= HARD_DB:
        return f"I hear you over the noise. {gain}"
    return f"The room is almost as loud as you are. {gain} Coming closer will help more than that."


def above_the_room(above_noise: float) -> str:
    """The same three verdicts, for "how loud is my voice?": asked outside a check, where there is no
    gain to report and the room is whatever the microphone has heard of it so far."""
    if above_noise < 1:
        return "That's no louder than the room. Coming closer will help."
    # In whole decibels, rounded down, and the verdict from the same figure as the number: 9.6 is "only
    # 9", never "only 10" beside a "10, and I hear you over it". (A hair is added first, for 20.999999.)
    above_noise += 0.01
    by = min(int(above_noise), 90)
    if above_noise >= CLEAR_DB:
        return f"That's {by} above the room, and I hear you clearly."
    if above_noise >= HARD_DB:
        return f"That's {by} above the room, and I hear you over it."
    return f"That's only {by} above the room, which is almost as loud as you are. Coming closer will help."
