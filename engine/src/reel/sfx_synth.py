"""Mood palettes of sound effects we synthesise ourselves (owned, no licence): one sound per motion role, so the
sound fits the reel's mood and lands on a visible event (docs/product/claude-motion-and-sound.md §3.5).

Roles: land (a slam, stamp or title landing), scratch (a strike or marker), tick (a tracker step or small reveal),
note (one tile of a built list; consecutive notes rise — a small set of pitches), whoosh (a dock, wipe or
transition), turn (the mood change), rise (into a payoff), sparkle (a final emphasis).

Moods: `reflective` is soft and organic (the hand-made sound design the owner liked: thumps, sine ticks, plucks,
filtered-noise swipes and whooshes, a falling "downer", a noise riser, a shimmer); `energetic` is punchier —
tighter attacks, brighter, more weight (saturation, sub layers, noise cracks).

Pure numpy. Every sound has its own seed from (mood, role, variant) — never a shared generator — so one sound
renders the same alone or with the pack. Files are `<category>_<role>_<variant>.wav` under <out>/<mood>/, so
`library.sfx_category` files each role under the existing category vocabulary; peak −1 dBFS, 10 ms de-click tail,
48 kHz / 24-bit stereo via procedural_sfx.write_wav: the same numpy build re-creates byte-identical files.
`reel assets synth` (or `reel assets fetch`) writes them and their index entries.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from typing import Callable

import numpy as np

from reel.procedural_sfx import SR, TAIL_FADE_S, normalise_peak, write_wav

VERSION = "1"
SOURCE = "reel synth"
MOODS = ("reflective", "energetic")
ROLES = ("land", "scratch", "tick", "note", "whoosh", "turn", "rise", "sparkle")
# role → the library's existing category (library.SFX_CATEGORIES), which leads the file name
ROLE_CATEGORY = {"land": "hit", "scratch": "swipe", "tick": "click", "note": "pop", "whoosh": "whoosh",
                 "turn": "boom", "rise": "riser", "sparkle": "ding"}
ROLE_USE = {"land": "a slam, stamp or title landing", "scratch": "a strike or marker", "tick": "a tracker step or small reveal",
            "note": "one tile of a built list (consecutive notes rise)","whoosh": "a dock, wipe or transition",
            "turn": "the mood change", "rise": "into a payoff (builds to its end)", "sparkle": "a final emphasis"}


# ------------------------------------------------------------------ building blocks (mono float64)


def _t(dur: float) -> np.ndarray:
    return np.arange(int(round(dur * SR))) / SR


def _env(x: np.ndarray, attack: float, decay: float) -> np.ndarray:
    return np.minimum(1.0, x / max(attack, 1e-4)) * np.exp(-x / decay)


def _lowpass(x: np.ndarray, cutoff) -> np.ndarray:
    """One-pole low-pass; `cutoff` may be an array (a sweep)."""
    a = np.exp(-2 * np.pi * np.broadcast_to(np.asarray(cutoff, dtype=np.float64), x.shape) / SR)
    b = 1.0 - a
    y = np.empty_like(x)
    acc = 0.0
    for i in range(x.size):  # a recursion; ~50 ms per second of audio
        acc = b[i] * x[i] + a[i] * acc
        y[i] = acc
    return y


def _band(x: np.ndarray, lo: float, hi: float) -> np.ndarray:
    spec = np.fft.rfft(x)
    f = np.fft.rfftfreq(x.size, 1 / SR)
    spec[(f < lo) | (f > hi)] = 0
    return np.fft.irfft(spec, x.size)


def _norm(x: np.ndarray) -> np.ndarray:
    return x / (np.abs(x).max() + 1e-12)


def _sat(x: np.ndarray, drive: float) -> np.ndarray:
    """Soft saturation: more weight (RMS) at the same peak."""
    return np.tanh(drive * _norm(x)) / np.tanh(drive)


def _glide(x: np.ndarray, f0: float, f1: float, tau: float) -> np.ndarray:
    """Phase of a tone gliding exponentially from f0 to f1."""
    return 2 * np.pi * np.cumsum(f1 + (f0 - f1) * np.exp(-x / tau)) / SR


def _bell(u: np.ndarray, peak: float, rise_pow: float = 2.0, fall_pow: float = 1.5) -> np.ndarray:
    """0..1 swell peaking at fraction `peak` of the sound (fast rise for small `peak`)."""
    up = np.clip(u / peak, 0, 1) ** rise_pow
    down = np.clip((1 - u) / (1 - peak), 0, 1) ** fall_pow
    return np.where(u < peak, up, down)


# ------------------------------------------------------------------ reflective: soft, organic (the hand-made sound design)


def thump(rng, dur: float, f0: float, f1: float) -> np.ndarray:
    x = _t(dur)
    body = np.sin(_glide(x, f0, f1, 0.05)) * _env(x, 0.002, 0.08)
    click = _lowpass(rng.normal(0, 1, x.size), 2500) * _env(x, 0.0005, 0.006)
    return body + 0.3 * click


def tick(rng, dur: float, freq: float) -> np.ndarray:
    x = _t(dur)
    return np.sin(2 * np.pi * freq * x) * _env(x, 0.001, 0.018)


def pluck(rng, dur: float, freq: float) -> np.ndarray:
    x = _t(dur)
    return (np.sin(2 * np.pi * freq * x) + 0.25 * np.sin(4 * np.pi * freq * x)) * _env(x, 0.003, 0.16)


def swipe(rng, dur: float, lo: float, hi: float) -> np.ndarray:
    x = _t(dur)
    return _band(rng.normal(0, 1, x.size), lo, hi) * np.sin(np.pi * np.clip(x / dur, 0, 1)) ** 1.5


def whoosh(rng, dur: float, f_from: float, f_to: float) -> np.ndarray:
    x = _t(dur)
    n = _lowpass(rng.normal(0, 1, x.size), f_from * (f_to / f_from) ** (x / dur))
    return n * np.sin(np.pi * x / dur) ** 2


def downer(rng, dur: float, f0: float, f1: float) -> np.ndarray:
    x = _t(dur)
    tone = np.sin(2 * np.pi * np.cumsum(f0 * (f1 / f0) ** (x / dur)) / SR)
    air = _norm(_lowpass(rng.normal(0, 1, x.size), 600))
    return (tone + 0.4 * air) * np.minimum(1, x / 0.03) * np.exp(-x / (dur / 2))


def riser(rng, dur: float, f_from: float = 200, f_to: float = 6000) -> np.ndarray:
    x = _t(dur)
    return _lowpass(rng.normal(0, 1, x.size), f_from * (f_to / f_from) ** (x / dur)) * (x / dur) ** 2.2


def shimmer(rng, dur: float, partials: tuple[float, ...]) -> np.ndarray:
    x = _t(dur)
    s = sum(np.sin(2 * np.pi * f * x + rng.uniform(0, 2 * np.pi)) * 0.9 ** k for k, f in enumerate(partials))
    return s * _env(x, 0.02, 0.45) * (0.8 + 0.2 * np.sin(2 * np.pi * 7 * x))


# ------------------------------------------------------------------ energetic: tighter attacks, brighter, more weight


def punch(rng, dur: float, f0: float, f1: float, decay: float, crack: float, drive: float, lo: float = 1500, hi: float = 5000) -> np.ndarray:
    x = _t(dur)
    body = np.sin(_glide(x, f0, f1, 0.03)) * _env(x, 0.001, decay)
    sub = np.sin(2 * np.pi * f1 * x) * _env(x, 0.004, decay * 1.6)
    crk = _norm(_band(rng.normal(0, 1, x.size), lo, hi)) * _env(x, 0.0003, 0.015)
    return _sat(body + 0.45 * sub + crack * crk, drive)


def tick_hard(rng, dur: float, freq: float, click: float = 0.6, wood: bool = False) -> np.ndarray:
    x = _t(dur)
    tone = np.sin(2 * np.pi * freq * x) * _env(x, 0.0003, 0.008)
    if wood:
        tone += 0.8 * np.sin(2 * np.pi * freq * 0.37 * x) * _env(x, 0.0005, 0.02)
    nz = _norm(_band(rng.normal(0, 1, x.size), 3000, 10000)) * _env(x, 0.0002, 0.002)
    return tone + click * nz


def pluck_bright(rng, dur: float, freq: float) -> np.ndarray:
    x = _t(dur)
    tone = sum(a * np.sin(2 * np.pi * freq * k * x) for k, a in ((1, 1.0), (2, 0.5), (3, 0.3), (4, 0.15)))
    clk = _norm(_band(rng.normal(0, 1, x.size), 2500, 9000)) * _env(x, 0.0002, 0.003)
    return _sat(tone * _env(x, 0.001, 0.09) + 0.3 * clk, 1.4)


def swipe_hard(rng, dur: float, lo: float, hi: float, peak: float = 0.3) -> np.ndarray:
    x = _t(dur)
    grain = 0.7 + 0.3 * np.sin(2 * np.pi * 90 * x)  # a little scratch texture
    return _sat(_band(rng.normal(0, 1, x.size), lo, hi) * _bell(x / dur, peak) * grain, 1.5)


def whoosh_hard(rng, dur: float, f_from: float, f_to: float, peak: float = 0.65, body: float = 0.5) -> np.ndarray:
    x = _t(dur)
    shape = _bell(x / dur, peak, 1.6, 2.5)
    air = _norm(_lowpass(rng.normal(0, 1, x.size), f_from * (f_to / f_from) ** (np.clip(x / (dur * peak), 0, 1))))
    low = _norm(_lowpass(rng.normal(0, 1, x.size), 150))
    return _sat((air + body * low) * shape, 1.3)


def drop(rng, dur: float, f0: float, f1: float, drive: float = 2.5) -> np.ndarray:
    x = _t(dur)
    ph = _glide(x, f0, f1, dur / 3)
    tone = (np.sin(ph) + 0.35 * np.sin(2 * ph)) * _env(x, 0.003, dur / 2.5)
    burst = _norm(_lowpass(rng.normal(0, 1, x.size), 800)) * _env(x, 0.001, 0.08)
    return _sat(tone + 0.5 * burst, drive)


def tape_stop(rng, dur: float, root: float) -> np.ndarray:
    """A chord whose pitch falls to nothing, like a tape stopping — the energy cut at the turn."""
    x = _t(dur)
    speed = (1 - x / dur) ** 2
    s = sum(sum(np.sin(2 * np.pi * k * np.cumsum(root * r * speed) / SR) / k for k in range(1, 5)) for r in (1.0, 1.5, 2.0))
    return _sat(s, 1.8) * np.minimum(1, x / 0.005) * (1 - x / dur) ** 1.5  # level after the drive, so it lands at the start


def riser_hard(rng, dur: float, f0: float = 110, octaves: float = 2.0) -> np.ndarray:
    x = _t(dur)
    u = x / dur
    noise = _norm(_lowpass(rng.normal(0, 1, x.size), 300 * (12000 / 300) ** u)) * u ** 2.6
    f = f0 * 2 ** (octaves * u)
    ph = 2 * np.pi * np.cumsum(f) / SR
    trem = 0.7 + 0.3 * np.sin(2 * np.pi * np.cumsum(4 + 16 * u) / SR)  # tremolo speeding up into the payoff
    saw = sum(np.sin(k * ph) / k for k in range(1, 7)) * u ** 2.2 * trem
    return _sat(noise + 0.5 * _norm(saw) * u ** 0.2, 1.6)


def sparkle(rng, dur: float, partials: tuple[float, ...], grains: int = 9) -> np.ndarray:
    x = _t(dur)
    s = sum(np.sin(2 * np.pi * f * x + rng.uniform(0, 2 * np.pi)) * 0.85 ** k for k, f in enumerate(partials)) * _env(x, 0.004, 0.3)
    for t0, f in zip(np.sort(rng.uniform(0, 0.4 * dur, grains)), rng.uniform(5000, 9000, grains)):
        g = np.clip(x - t0, 0, None)
        s = s + 0.5 * np.sin(2 * np.pi * f * g) * _env(g, 0.0005, 0.02) * (x >= t0)
    return s


# ------------------------------------------------------------------ the palettes


@dataclass(frozen=True)
class Sound:
    mood: str
    role: str
    variant: str
    make: Callable[..., np.ndarray] = field(compare=False)
    pan: tuple[float, float] = (0.0, 0.0)  # −1 left … +1 right, start → end (constant power)
    pitch: tuple[str, float] | None = None  # notes only: (name, Hz)

    @property
    def category(self) -> str:
        return ROLE_CATEGORY[self.role]

    @property
    def name(self) -> str:
        return f"{self.category}_{self.role}_{self.variant}"

    @property
    def rel(self) -> str:
        """Path under the synth folder."""
        return f"{self.mood}/{self.name}.wav"

    @property
    def seed(self) -> int:
        return zlib.crc32(f"{self.mood}/{self.role}/{self.variant}".encode())

    @property
    def tags(self) -> list[str]:
        return [f"mood:{self.mood}", f"role:{self.role}"] + ([f"pitch:{self.pitch[0]}"] if self.pitch else [])


REFLECTIVE_NOTES = (("E5", 659.26), ("G5", 783.99), ("A5", 880.0), ("B5", 987.77), ("D6", 1174.66))  # E minor pentatonic
ENERGETIC_NOTES = (("C5", 523.25), ("D5", 587.33), ("E5", 659.26), ("G5", 783.99), ("A5", 880.0))  # C major pentatonic


def sounds() -> list[Sound]:
    p = partial
    r, e = "reflective", "energetic"
    out = [
        Sound(r, "land", "soft", p(thump, dur=0.22, f0=95, f1=48)),
        Sound(r, "land", "deep", p(thump, dur=0.30, f0=80, f1=40)),
        Sound(r, "land", "warm", p(thump, dur=0.35, f0=70, f1=45)),
        Sound(r, "scratch", "mark", p(swipe, dur=0.18, lo=1800, hi=7000), pan=(-0.3, 0.1)),
        Sound(r, "scratch", "light", p(swipe, dur=0.16, lo=2500, hi=8000), pan=(0.0, 0.3)),
        Sound(r, "scratch", "broad", p(swipe, dur=0.22, lo=1500, hi=6000), pan=(-0.2, 0.2)),
        Sound(r, "tick", "high", p(tick, dur=0.07, freq=1300)),
        Sound(r, "tick", "low", p(tick, dur=0.07, freq=950)),
        Sound(r, "tick", "mid", p(tick, dur=0.07, freq=1150)),
        *(Sound(r, "note", n.lower(), p(pluck, dur=0.5, freq=f), pitch=(n, f)) for n, f in REFLECTIVE_NOTES),
        Sound(r, "whoosh", "gentle", p(whoosh, dur=0.40, f_from=400, f_to=3000), pan=(-0.5, 0.5)),
        Sound(r, "whoosh", "airy", p(whoosh, dur=0.35, f_from=500, f_to=6000), pan=(0.5, -0.5)),
        Sound(r, "whoosh", "long", p(whoosh, dur=0.45, f_from=300, f_to=4000), pan=(-0.4, 0.4)),
        Sound(r, "turn", "fall", p(downer, dur=0.9, f0=320, f1=70)),
        Sound(r, "turn", "slow", p(downer, dur=1.2, f0=260, f1=55)),
        Sound(r, "turn", "short", p(downer, dur=0.7, f0=400, f1=90)),
        Sound(r, "rise", "short", p(riser, dur=1.1)),
        Sound(r, "rise", "mid", p(riser, dur=1.6)),
        Sound(r, "rise", "long", p(riser, dur=2.2, f_from=150)),
        Sound(r, "sparkle", "e", p(shimmer, dur=1.4, partials=(2637.0, 3136.0, 3951.1, 5274.0))),
        Sound(r, "sparkle", "d", p(shimmer, dur=1.2, partials=(2349.3, 2960.0, 3520.0, 4698.6))),
        Sound(r, "sparkle", "low", p(shimmer, dur=1.8, partials=(1975.5, 2637.0, 3136.0, 3951.1))),
        Sound(e, "land", "punch", p(punch, dur=0.30, f0=160, f1=45, decay=0.12, crack=0.5, drive=2.5)),
        Sound(e, "land", "slam", p(punch, dur=0.45, f0=140, f1=38, decay=0.18, crack=0.6, drive=3.0)),
        Sound(e, "land", "stamp", p(punch, dur=0.20, f0=220, f1=70, decay=0.06, crack=0.8, drive=2.0, lo=2000, hi=8000)),
        Sound(e, "scratch", "cut", p(swipe_hard, dur=0.12, lo=3000, hi=12000), pan=(-0.4, 0.2)),
        Sound(e, "scratch", "flick", p(swipe_hard, dur=0.10, lo=4000, hi=14000, peak=0.25), pan=(0.2, -0.2)),
        Sound(e, "scratch", "streak", p(swipe_hard, dur=0.15, lo=2500, hi=10000, peak=0.35), pan=(-0.3, 0.3)),
        Sound(e, "tick", "sharp", p(tick_hard, dur=0.05, freq=2400)),
        Sound(e, "tick", "bright", p(tick_hard, dur=0.04, freq=3000, click=0.8)),
        Sound(e, "tick", "wood", p(tick_hard, dur=0.06, freq=1800, wood=True)),
        *(Sound(e, "note", n.lower(), p(pluck_bright, dur=0.35, freq=f), pitch=(n, f)) for n, f in ENERGETIC_NOTES),
        Sound(e, "whoosh", "fast", p(whoosh_hard, dur=0.30, f_from=200, f_to=8000), pan=(-0.6, 0.6)),
        Sound(e, "whoosh", "snap", p(whoosh_hard, dur=0.25, f_from=300, f_to=10000, body=0.3), pan=(0.6, -0.6)),
        Sound(e, "whoosh", "heavy", p(whoosh_hard, dur=0.40, f_from=150, f_to=7000, body=0.8), pan=(-0.5, 0.5)),
        Sound(e, "turn", "drop", p(drop, dur=0.8, f0=180, f1=35)),
        Sound(e, "turn", "dive", p(drop, dur=1.0, f0=220, f1=40, drive=3.0)),
        Sound(e, "turn", "tape", p(tape_stop, dur=0.6, root=220.0)),
        Sound(e, "rise", "short", p(riser_hard, dur=1.0)),
        Sound(e, "rise", "mid", p(riser_hard, dur=1.5)),
        Sound(e, "rise", "long", p(riser_hard, dur=2.0, f0=98)),
        Sound(e, "sparkle", "glass", p(sparkle, dur=1.0, partials=(3136.0, 3951.1, 4698.6, 6271.9))),
        Sound(e, "sparkle", "bright", p(sparkle, dur=0.9, partials=(2637.0, 3520.0, 4434.9, 5274.0), grains=12)),
        Sound(e, "sparkle", "wide", p(sparkle, dur=1.2, partials=(2093.0, 2637.0, 3136.0, 4186.0))),
    ]
    return out


# ------------------------------------------------------------------ render


def _stereo(y: np.ndarray, pan: tuple[float, float]) -> np.ndarray:
    p = np.linspace(pan[0], pan[1], y.size)
    ang = (p + 1) * np.pi / 4
    return np.stack([y * np.cos(ang), y * np.sin(ang)], axis=1)


def render(s: Sound) -> np.ndarray:
    """Float32 (n, 2) at 48 kHz, peak −1 dBFS, 10 ms de-click fade at the end."""
    y = s.make(np.random.default_rng(s.seed)).astype(np.float64)
    if not np.isfinite(y).all():
        raise RuntimeError(f"{s.name} rendered non-finite samples")
    y = _stereo(y, s.pan)
    tail = int(TAIL_FADE_S * SR)
    y[-tail:] *= np.linspace(1.0, 0.0, tail)[:, None]
    return normalise_peak(y, s.name)


def render_all(out_dir: Path, only: list[str] | None = None) -> list[Path]:
    """(Re)generate the pack into out_dir/<mood>/<name>.wav (`only`: rel paths); a full run removes stale files."""
    todo = [s for s in sounds() if not only or s.rel in only]
    paths = [write_wav(out_dir / s.rel, render(s)) for s in todo]
    if not only:
        keep = {p.resolve() for p in paths}
        for old in out_dir.rglob("*.wav"):
            if old.resolve() not in keep:
                old.unlink()
    return paths
