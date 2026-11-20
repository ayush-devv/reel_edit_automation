"""The voice as its own track (priorities-design §5): each voice segment placed at its output position and summed,
with 15 ms equal-power crossfades at real cuts and nothing at continuous joins.

The gate: with no J/L the voice track equals the old per-clip concat sample for sample, except within ±7.5 ms of a
real cut. The reference is the old concat computed in numpy from the mezzanine's own samples (atrim by sample,
5 ms linear fades except at continuous joins, padded to the slot, back to back); it was checked against the old
renderer before the new one replaced it."""

from fractions import Fraction
from pathlib import Path
import subprocess

import numpy as np
import pytest

from reel import config, render, tools
from reel import timebase as tb
from reel.mezzanine import make_mezzanine
from reel.probe import probe
from reel.schemas.timeline import Asset, AssetKind, AudioClip, Provenance, Timeline, VideoClip

SR = 48000
FPS = Fraction(25)
W, H = 270, 480
FADE = 240  # the old 5 ms edge fade, in samples
XF_HALF = 360  # half of the 15 ms crossfade, in samples

try:
    config.ffmpeg_path()
    import soundfile  # noqa: F401

    READY = True
except Exception:  # noqa: BLE001
    READY = False

pytestmark = [pytest.mark.integration, pytest.mark.skipif(not READY, reason="needs the pinned ffmpeg + soundfile")]


def _mezz(tmp: Path, name: str, audio: np.ndarray) -> Path:
    import soundfile as sf

    wav = tmp / f"{name}.wav"
    sf.write(str(wav), audio.astype(np.float32), SR, subtype="PCM_16")
    src = tmp / f"{name}_src.mov"
    tools.ffmpeg(["-y", "-f", "lavfi", "-i", f"testsrc2=size=360x640:rate=25:duration={audio.size / SR}", "-i", str(wav),
                  "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "pcm_s16le", str(src)])
    mezz = tmp / "mezz" / f"{name}.mov"
    mezz.parent.mkdir(parents=True, exist_ok=True)
    make_mezzanine(probe(src), mezz, FPS)
    return mezz


def _pcm(path: Path) -> np.ndarray:
    """Channel 0 of the audio, float, exactly as ffmpeg decodes it (the renderer reads the same samples)."""
    raw = subprocess.run([str(config.ffmpeg_path()), "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "2", "-ar", str(SR),
                          "-f", "f32le", "-"], check=True, capture_output=True).stdout
    return np.frombuffer(raw, dtype=np.float32).reshape(-1, 2)[:, 0].astype(np.float64)


def _timeline(shots: list[tuple[str, int, int]], *, voice: dict[int, dict] | None = None) -> Timeline:
    """shots = (asset, source in frame, frames), back to back from frame 0; `voice` overrides AudioClip fields per shot."""
    video, audio, at = [], [], 0
    for k, (asset, src_f, n) in enumerate(shots):
        prov = Provenance(item=f"k{k}", words=[0, 0])
        video.append(VideoClip(id=f"v_k{k}", asset=asset, at_f=at, dur_f=n, src_in_us=tb.frame_to_us(src_f, FPS),
                               src_out_us=tb.frame_to_us(src_f + n, FPS), src=prov))
        a = dict(id=f"a_k{k}", asset=asset, at_f=at, dur_f=n, src_in_us=tb.frame_to_us(src_f, FPS), role="voice", src=prov)
        a.update((voice or {}).get(k, {}))
        audio.append(AudioClip(**a))
        at += n
    assets = {a: Asset(id=a, kind=AssetKind.video, uri=f"mezz/{a}.mov", duration_us=6_000_000) for a in {s[0] for s in shots}}
    return Timeline(fps="25/1", width=W, height=H, duration_f=at, assets=assets, video=video, audio=audio)


def old_concat(tl: Timeline, src: dict[str, np.ndarray]) -> tuple[np.ndarray, list[int]]:
    """The old renderer's raw voice (finish_audio=False), in numpy: (samples, output sample of every real cut)."""
    base = sorted((c for c in tl.video if c.id.startswith("v_")), key=lambda c: c.at_f)
    voice = {a.id[2:]: a for a in tl.audio if a.role == "voice"}
    bounds = tb.audio_bounds(tb.layout_segments([c.dur_f for c in base]), FPS)
    joins = render.continuous_joins(base)
    out, cuts = [], []
    for k, (c, (s0, s1)) in enumerate(zip(base, bounds)):
        a = voice[c.id[2:]]
        start = tb.frame_to_sample(tb.us_to_frame(a.src_in_us, FPS), FPS)
        n = s1 - s0
        seg = np.zeros(n)
        piece = src[c.asset][start:start + n]
        seg[:piece.size] = piece
        g = np.ones(n)
        if k not in joins:
            g[:FADE] = np.arange(FADE) / FADE
        if k + 1 not in joins:
            g[n - FADE:] = np.minimum(g[n - FADE:], (FADE - np.arange(FADE)) / FADE)
        out.append(seg * g)
        if k and k not in joins:
            cuts.append(s0)
    return np.concatenate(out), cuts


def _outside(cuts: list[int], n: int, half: int = XF_HALF) -> np.ndarray:
    mask = np.ones(n, dtype=bool)
    for c in cuts:
        mask[max(0, c - half):c + half] = False
    return mask


def _rms_db(x: np.ndarray) -> float:
    return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-12)


@pytest.fixture(scope="module")
def sources(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("voice")
    rng = np.random.default_rng(7)
    out = {}
    for name, amp in (("c01", 0.12), ("c02", 0.05)):
        # broadband noise with a slow level contour: a one-sample shift or a gain change shows everywhere
        t = np.arange(6 * SR) / SR
        y = np.clip(rng.normal(0, amp, t.size) * (0.6 + 0.4 * np.sin(2 * np.pi * 0.7 * t)), -0.9, 0.9)
        out[name] = _pcm(_mezz(tmp, name, y))
    return tmp, out


# reel start; a continuous join; a real cut on the same source; a cut to another source; a jump back; reel end
SHOTS = [("c01", 0, 30), ("c01", 30, 25), ("c01", 80, 30), ("c02", 10, 30), ("c01", 20, 25)]


def test_voice_track_equals_the_old_concat_outside_the_cut_windows(sources):
    root, src = sources
    tl = _timeline(SHOTS)
    out = root / "raw.mov"
    render.render_base(tl, root, out, finish_audio=False)
    got = _pcm(out)
    ref, cuts = old_concat(tl, src)
    assert got.size == ref.size == tb.frame_to_sample(tl.duration_f, FPS)
    assert len(cuts) == 3  # the continuous join is not a cut
    mask = _outside(cuts, ref.size)
    diff = np.abs(got - ref)
    assert diff[mask].max() <= 1.01 / 32768, diff[mask].max()  # identical up to the 16-bit output rounding
    assert abs(_rms_db(got) - _rms_db(ref)) < 0.1  # dialogue level unchanged
    for c in cuts:  # the difference is confined to the crossfade around each real cut
        assert diff[c - XF_HALF - 50:c - XF_HALF].max() <= 1.01 / 32768
