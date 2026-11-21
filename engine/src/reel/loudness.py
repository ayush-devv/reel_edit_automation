"""ITU-R BS.1770 K-weighted loudness, the small part the engine needs: momentary (400 ms) loudness of a short sound, so a
motion cue can be set a fixed number of dB under the speech (reel.motion.cue_gain_db). The same measure, run on the
render's stems, checks the result (cue vs speech, P0 trial)."""

from __future__ import annotations

from math import pi, tan

import numpy as np

MOMENTARY_S = 0.4
SILENT = -120.0


def _biquads(sr: int) -> list[tuple[list[float], list[float]]]:
    """The K filter (pre-filter high shelf + RLB high-pass) for any rate, by the bilinear designs of BS.1770's constants."""
    f0, g, q = 1681.974450955533, 3.999843853973347, 0.7071752369554196
    k = tan(pi * f0 / sr)
    vh = 10 ** (g / 20)
    vb = vh ** 0.4996667741545416
    a0 = 1 + k / q + k * k
    shelf = ([(vh + vb * k / q + k * k) / a0, 2 * (k * k - vh) / a0, (vh - vb * k / q + k * k) / a0],
             [1.0, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0])
    f0, q = 38.13547087602444, 0.5003270373238773
    k = tan(pi * f0 / sr)
    d = 1 + k / q + k * k
    hp = ([1.0, -2.0, 1.0], [1.0, 2 * (k * k - 1) / d, (1 - k / q + k * k) / d])
    return [shelf, hp]


def k_weight(x: np.ndarray, sr: int) -> np.ndarray:
    from scipy.signal import lfilter

    y = np.asarray(x, dtype=np.float64)
    for b, a in _biquads(sr):
        y = lfilter(b, a, y, axis=0)
    return y


def _lufs(power: float) -> float:
    return -0.691 + 10 * np.log10(power) if power > 0 else SILENT


def momentary_max(x: np.ndarray, sr: int) -> float:
    """The loudest 400 ms window (100 ms hop) of x (samples, or samples × channels), LUFS. Shorter than 400 ms: the
    sound padded with silence to 400 ms (a click is measured as the 400 ms window a listener hears it in)."""
    y = k_weight(x, sr)
    y = y.reshape(len(y), -1)
    win, hop = int(MOMENTARY_S * sr), max(1, int(0.1 * sr))
    if len(y) < win:
        y = np.vstack([y, np.zeros((win - len(y), y.shape[1]))])
    p = (y ** 2).sum(axis=1)
    c = np.concatenate([[0.0], np.cumsum(p)])
    sums = [(c[i + win] - c[i]) / win for i in range(0, len(p) - win + 1, hop)]
    return round(_lufs(max(sums)), 1)
