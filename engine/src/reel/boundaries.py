"""Where a cut may go: one definition, by sound level (design: docs/product/priorities-design.md §1).

Compile (where cuts go), the `cut_clean` gate and the Reviewer's evidence all ask the same question — is the
sound quiet at this instant of the source? — and answer it from one level envelope per clip:

- Envelope: 10 ms RMS in dBFS of `perception/audio/<clip>.wav` (16 kHz mono), cached beside the audio as
  `perception/levels/<clip>.npy`, with `perception/levels.json` holding `hop_ms`, per clip `speech_db` (median level of
  the voice-activity frames), `floor_db` (10th percentile) and the fingerprints of the audio and of the clip's voice
  activity. It is built lazily the first time it is needed and rebuilt when a fingerprint changes; the perception
  stage does not compute it (adding it there would re-run ASR, faces and OCR on every project).
- quiet(level) = level ≤ max(floor_db + FLOOR_MARGIN_DB, speech_db − QUIET_DB).
- clean_cut(t): every 10 ms frame within ±20 ms of t is quiet.
- snap(t, lo, hi): the best clean point within ±150 ms of t (and inside [lo, hi]) that does not cross speech: a
  deeper point is worth DIST_DB_PER_MS dB per ms of movement; points with 40 ms of quiet on both sides (a lead-in
  before the next word's attack) win over points with only the ±20 ms. A gap shorter than 40 ms (the closure before
  a "t" or "k" inside a word) can never be clean. No quiet point: t comes back with clean=False.

ASR word times are not used here: they stretch over pauses ("ends" timed 1.96 s) and over breaths.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import wave
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Iterable

import numpy as np

# ---- every threshold in one place (calibrated with `reel cutcheck summary`; see eval/cutcheck/summary.json)
QUIET_DB = 25.0  # quiet = this far below the clip's speech level …
FLOOR_MARGIN_DB = 6.0  # … or within this much of its noise floor (whichever is louder)
LOUD_DB = 10.0  # speech level: within this much of speech_db; snap never moves a cut across such a frame
HOP_MS = 10
CLEAN_HALF_MS = 20  # clean_cut looks this far either side of the cut
LEAD_MS = 40  # preferred quiet either side of a snapped cut (the attack of the next word)
SNAP_MS = 150  # snap looks this far either side
DIST_DB_PER_MS = 0.05  # a snap target must be this much deeper per ms it moves the cut
FLOOR_PCT = 10
SILENT_DB = -100.0
VERSION = 1  # bump when the envelope's definition changes (rebuilds every cache)

HOP_US = HOP_MS * 1000


@dataclass(frozen=True, eq=False)
class Levels:
    clip: str
    db: np.ndarray  # frame k covers [k·hop, (k+1)·hop) of the source clip
    speech_db: float
    floor_db: float
    hop_us: int = HOP_US

    @property
    def quiet_max_db(self) -> float:
        return max(self.floor_db + FLOOR_MARGIN_DB, self.speech_db - QUIET_DB)

    @property
    def loud_min_db(self) -> float:
        return self.speech_db - LOUD_DB

    def frames(self, t0_us: int, t1_us: int) -> np.ndarray:
        """Levels of the frames whose centre lies in [t0, t1] (empty outside the clip)."""
        k0 = max(0, math.ceil(t0_us / self.hop_us - 0.5))
        k1 = min(len(self.db) - 1, math.floor(t1_us / self.hop_us - 0.5))
        return self.db[k0:k1 + 1] if k1 >= k0 else self.db[:0]

    def window_max(self, t_us: int, half_us: int = CLEAN_HALF_MS * 1000) -> float:
        f = self.frames(t_us - half_us, t_us + half_us)
        return float(f.max()) if len(f) else SILENT_DB


# ------------------------------------------------------------------ the envelope


def envelope(x: np.ndarray, rate: int, hop_ms: int = HOP_MS) -> np.ndarray:
    """10 ms RMS in dBFS (float32; digital silence = −100)."""
    hop = int(rate * hop_ms / 1000)
    n = len(x) // hop
    if n == 0:
        return np.zeros(0, dtype=np.float32)
    frames = np.asarray(x[:n * hop], dtype=np.float64).reshape(n, hop)
    rms = np.sqrt((frames ** 2).mean(axis=1))
    return np.maximum(20 * np.log10(np.maximum(rms, 1e-12)), SILENT_DB).astype(np.float32)


def stats(db: np.ndarray, speech: list[list[int]] | None, hop_us: int = HOP_US) -> tuple[float, float]:
    """(speech_db, floor_db): median level of the voice-activity frames (no voice activity: of the louder half),
    and the 10th percentile of all frames."""
    if not len(db):
        return SILENT_DB, SILENT_DB
    mask = np.zeros(len(db), dtype=bool)
    for a, b in speech or []:
        mask[max(0, int(a) // hop_us):max(0, int(b) // hop_us)] = True
    sp = db[mask] if mask.any() else db[db >= np.median(db)]
    return round(float(np.median(sp)), 2), round(float(np.percentile(db, FLOOR_PCT)), 2)


def from_samples(clip: str, x: np.ndarray, rate: int, speech: list[list[int]] | None = None) -> Levels:
    db = envelope(x, rate)
    sp, fl = stats(db, speech)
    return Levels(clip=clip, db=db, speech_db=sp, floor_db=fl)


def read_wav(path: Path) -> tuple[np.ndarray, int]:
    """Mono float32 samples and the rate (16-bit PCM WAV via the stdlib; anything else via ffmpeg at 16 kHz)."""
    try:
        with wave.open(str(path)) as w:
            if w.getsampwidth() == 2:
                x = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16).astype(np.float32) / 32768.0
                ch = w.getnchannels()
                return (x.reshape(-1, ch).mean(axis=1) if ch > 1 else x), w.getframerate()
    except (wave.Error, EOFError):
        pass
    from reel.perception.audio import ANALYSIS_RATE, read_pcm

    return read_pcm(path), ANALYSIS_RATE


# ------------------------------------------------------------------ the cache beside the audio


def _paths(ws_root: Path) -> tuple[Path, Path, Path]:
    p = Path(ws_root) / "perception"
    return p / "audio", p / "levels", p / "levels.json"


def _vad(ws_root: Path) -> dict[str, list[list[int]]]:
    f = Path(ws_root) / "perception" / "vad.json"
    try:
        raw = json.loads(f.read_text()) if f.exists() else {}
    except (OSError, ValueError):
        return {}
    return {k: v.get("speech", []) for k, v in raw.items() if isinstance(v, dict)}


def _fingerprints(wav: Path, speech: list) -> dict:
    from reel.workspace import file_fingerprint

    return {"audio_fp": file_fingerprint(wav), "vad_fp": hashlib.sha256(json.dumps(speech).encode()).hexdigest()[:16],
            "version": VERSION}


def _read_index(index: Path) -> dict:
    try:
        d = json.loads(index.read_text()) if index.exists() else {}
    except (OSError, ValueError):
        d = {}
    return d if isinstance(d, dict) and d.get("hop_ms") == HOP_MS else {"hop_ms": HOP_MS, "clips": {}}


def load_levels(ws_root: Path, clip: str, *, cache: bool = True) -> Levels:
    """The clip's envelope: from the cache when its fingerprints match the audio and voice activity, else computed
    (and written to the cache unless `cache=False`, e.g. when reading someone else's workspace)."""
    audio_dir, lv_dir, index = _paths(ws_root)
    wav = audio_dir / f"{clip}.wav"
    if not wav.exists():
        raise FileNotFoundError(f"{wav} not found — the perception stage writes it")
    speech = _vad(ws_root).get(clip, [])
    fp = _fingerprints(wav, speech)
    idx = _read_index(index)
    entry, npy = idx.get("clips", {}).get(clip), lv_dir / f"{clip}.npy"
    if entry and all(entry.get(k) == v for k, v in fp.items()) and npy.exists():
        try:
            db = np.load(npy)
            if len(db) == entry.get("frames"):
                return Levels(clip=clip, db=db, speech_db=float(entry["speech_db"]), floor_db=float(entry["floor_db"]))
        except (OSError, ValueError):
            pass
    x, rate = read_wav(wav)
    lv = from_samples(clip, x, rate, speech)
    if cache:
        lv_dir.mkdir(parents=True, exist_ok=True)
        tmp = lv_dir / f".{clip}.tmp.npy"
        np.save(tmp, lv.db)
        os.replace(tmp, npy)
        from reel.workspace import atomic_write_json

        idx = _read_index(index)  # re-read: another clip may have been written meanwhile
        idx.setdefault("clips", {})[clip] = {"speech_db": lv.speech_db, "floor_db": lv.floor_db, "frames": int(len(lv.db)), **fp}
        atomic_write_json(index, idx)
    return lv


def load_all(ws_root: Path, clips: Iterable[str], *, cache: bool = True) -> dict[str, Levels]:
    """Envelopes of these clips; a clip without perception audio is left out (its cuts are not measured)."""
    out = {}
    for c in clips:
        try:
            out[c] = load_levels(ws_root, c, cache=cache)
        except FileNotFoundError:
            continue
    return out


def ensure_cache(ws_root: Path) -> dict | None:
    """Build the cache for every clip with perception audio; returns levels.json's content (None: no audio yet).
    The compile stage hashes this, so a changed envelope recompiles."""
    audio_dir, _lv, index = _paths(ws_root)
    clips = sorted(p.stem for p in audio_dir.glob("*.wav")) if audio_dir.exists() else []
    if not clips:
        return None
    load_all(ws_root, clips)
    return json.loads(index.read_text()) if index.exists() else None


# ------------------------------------------------------------------ the rule


def clean_cut(levels: Levels, t_us: int) -> bool:
    """Every frame within ±20 ms of t is quiet."""
    return levels.window_max(t_us) <= levels.quiet_max_db


def nearest_quiet_ms(levels: Levels, t_us: int, span_ms: int = SNAP_MS) -> int | None:
    """Signed distance (ms) to the nearest clean point within ±span (0 when t is clean; earlier wins a tie)."""
    for d in range(0, span_ms + 1, HOP_MS):
        for s in ((0,) if d == 0 else (-d, d)):
            if clean_cut(levels, t_us + s * 1000):
                return s
    return None


def cut_report(levels: Levels, t_us: int) -> dict:
    """{t_us, level_db (loudest frame within ±20 ms), rel_db (vs the clip's speech level), clean, nearest_quiet_ms}."""
    lvl = levels.window_max(t_us)
    return {"t_us": int(t_us), "level_db": round(lvl, 1), "rel_db": round(lvl - levels.speech_db, 1),
            "clean": bool(lvl <= levels.quiet_max_db), "nearest_quiet_ms": nearest_quiet_ms(levels, t_us)}


def _speech_free(levels: Levels, t_us: int, lo_us: int, hi_us: int, keep: str | None = None) -> tuple[int, int]:
    """[lo, hi] shrunk so it holds no speech-level frame other than those of the loud run t sits in: snap may step
    out of the sound it is in, never across another word. `keep` = the side of t the shot keeps ("after" for a shot's
    start, "before" for its end): a cut inside sound may then only move outward, never trim the kept word."""
    db, hop, loud = levels.db, levels.hop_us, levels.loud_min_db
    n = len(db)
    k = min(max(0, t_us // hop), n - 1) if n else 0
    if not n:
        return lo_us, hi_us
    left, right = k, k
    if db[k] >= loud:  # inside sound: the run containing t may be left
        if keep == "after":
            hi_us = min(hi_us, t_us)
        elif keep == "before":
            lo_us = max(lo_us, t_us)
        while left > 0 and db[left - 1] >= loud:
            left -= 1
        while right < n - 1 and db[right + 1] >= loud:
            right += 1
    a = left - 1
    while a >= 0 and a * hop >= lo_us and db[a] < loud:
        a -= 1
    b = right + 1
    while b < n and (b + 1) * hop <= hi_us and db[b] < loud:
        b += 1
    lo = max(lo_us, (a + 1) * hop) if a >= 0 and db[a] >= loud else lo_us
    hi = min(hi_us, b * hop) if b < n and db[b] >= loud else hi_us
    return lo, hi


def snap(levels: Levels, t_us: int, lo_us: int, hi_us: int, *, fps: Fraction | None = None,
         keep: str | None = None) -> tuple[int, bool]:
    """The best clean point near t inside [lo, hi] → (t', True); none → (t, False). With `fps`, only frame starts
    are candidates (cuts land on frames, so the point the gate measures is the point chosen here). `keep`: "after"
    when t starts a shot, "before" when it ends one (a cut inside sound then moves outward only)."""
    lo, hi = max(lo_us, t_us - SNAP_MS * 1000), min(hi_us, t_us + SNAP_MS * 1000)
    lo, hi = _speech_free(levels, t_us, min(lo, t_us), max(hi, t_us), keep)
    lead = LEAD_MS * 1000

    def lead_ok(x: int) -> bool:
        return levels.window_max(x, lead) <= levels.quiet_max_db

    if clean_cut(levels, t_us) and lead_ok(t_us):
        return t_us, True
    if fps:
        from reel import timebase as tb

        f0, f1 = tb.us_to_frame(lo, fps, mode="ceil"), tb.us_to_frame(hi, fps, mode="floor")
        cands = [tb.frame_to_us(f, fps) for f in range(f0, f1 + 1)]
    else:
        cands = list(range(t_us - ((t_us - lo) // HOP_US) * HOP_US, hi + 1, HOP_US))
    cands = [c for c in cands if lo <= c <= hi and clean_cut(levels, c)]
    if not cands:
        return t_us, False
    led = [c for c in cands if lead_ok(c)]
    pool = led or cands
    best = min(pool, key=lambda c: (levels.window_max(c) + DIST_DB_PER_MS * abs(c - t_us) / 1000, abs(c - t_us), c))
    return int(best), True


def thresholds() -> dict:
    return {"quiet_db": QUIET_DB, "floor_margin_db": FLOOR_MARGIN_DB, "loud_db": LOUD_DB, "clean_half_ms": CLEAN_HALF_MS,
            "lead_ms": LEAD_MS, "snap_ms": SNAP_MS, "hop_ms": HOP_MS}
