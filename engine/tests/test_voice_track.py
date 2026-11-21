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

from reel import config, mix, render, tools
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


def test_finished_dialogue_keeps_its_loudness(sources):
    """Through the voice chain (denoise, de-ess, compressor) the dialogue is as loud as the old concat through it."""
    import soundfile as sf

    root, src = sources
    tl = _timeline(SHOTS)
    out = root / "finished.mov"
    render.render_base(tl, root, out)
    ref, _cuts = old_concat(tl, src)
    wav = root / "ref.wav"
    sf.write(str(wav), np.stack([ref, ref], axis=1).astype(np.float32), SR, subtype="FLOAT")
    ref_out = root / "ref_finished.wav"
    tools.ffmpeg(["-y", "-i", str(wav), "-af", mix.voice_chain(None), "-c:a", "pcm_s16le", str(ref_out)])
    got, want = _pcm(out), _pcm(ref_out)
    assert got.size == want.size
    assert abs(_rms_db(got) - _rms_db(want)) < 0.1, (_rms_db(got), _rms_db(want))


def _burst(n: int, f0: int, f1: int, freq: float = 1000.0, amp: float = 0.3) -> np.ndarray:
    """Room-quiet source with a tone only on source frames [f0, f1)."""
    y = np.zeros(n)
    a, b = tb.frame_to_sample(f0, FPS), tb.frame_to_sample(f1, FPS)
    y[a:b] = amp * np.sin(2 * np.pi * freq * np.arange(b - a) / SR)
    return y


@pytest.fixture(scope="module")
def levels_src(tmp_path_factory):
    """c03 / c04: steady DC at +0.25 and −0.25 (a step at the cut); c05 / c06: steady noise at the same level;
    c07: a tone on source frames 14–20 only (just before a line starting at 20); c08: a tone on frames 35–41 only (just
    after a line ending at 35); c09 / c10: steady tones (1 kHz / 1.5 kHz) at 0.3."""
    tmp = tmp_path_factory.mktemp("xfade")
    rng = np.random.default_rng(3)
    n = 4 * SR
    t = np.arange(n) / SR
    for name, y in (("c03", np.full(n, 0.25)), ("c04", np.full(n, -0.25)),
                    ("c05", rng.normal(0, 0.1, n)), ("c06", rng.normal(0, 0.1, n)),
                    ("c07", _burst(n, 14, 20)), ("c08", _burst(n, 35, 41)),
                    ("c09", 0.3 * np.sin(2 * np.pi * 1000 * t)), ("c10", 0.3 * np.sin(2 * np.pi * 1500 * t))):
        _mezz(tmp, name, y)
    return tmp


def _on(y: np.ndarray, thr: float) -> tuple[int, int]:
    """First and last sample where the 1 ms envelope is above thr."""
    hop = 48
    env = np.sqrt((y[: y.size // hop * hop].reshape(-1, hop) ** 2).mean(axis=1)) * np.sqrt(2)
    idx = np.nonzero(env > thr)[0]
    return int(idx[0]) * hop, int(idx[-1] + 1) * hop


def test_j_and_l_offsets_land_on_the_right_frames(levels_src):
    """J of 6 frames: the next line's sound (a tone just before its in point) is heard from 6 frames before its
    picture; L of 6: the previous line's sound (a tone just after its out point) runs 6 frames into the next picture."""
    frame = tb.frame_to_sample(1, FPS)
    # J: k1 = c07 from source frame 20 at output 25 → its voice starts at output 19 with source frame 14
    tl = _timeline([("c05", 10, 25), ("c07", 20, 25)], voice={1: dict(at_f=19, dur_f=31, src_in_us=tb.frame_to_us(14, FPS))})
    tl = tl.model_copy(update={"assets": {k: v.model_copy(update={"duration_us": 4_000_000}) for k, v in tl.assets.items()}})
    plain = _timeline([("c05", 10, 25), ("c07", 20, 25)])
    for t, name in ((tl, "j.mov"), (plain, "plain_j.mov")):
        render.render_base(t, levels_src, levels_src / name, finish_audio=False)
    y = _pcm(levels_src / "j.mov") - _pcm(levels_src / "plain_j.mov")  # the J's own contribution (the c05 noise cancels)
    a, b = _on(y, 0.1)
    assert abs(a - 19 * frame) <= 0.002 * SR and abs(b - 25 * frame) <= 0.002 * SR, (a / frame, b / frame)
    # L: k0 = c08 source 10–35 at output 0–25 → its voice runs to output 31 (source frame 41)
    tl = _timeline([("c08", 10, 25), ("c05", 10, 25)], voice={0: dict(dur_f=31)})
    plain = _timeline([("c08", 10, 25), ("c05", 10, 25)])
    for t, name in ((tl, "l.mov"), (plain, "plain_l.mov")):
        render.render_base(t, levels_src, levels_src / name, finish_audio=False)
    y = _pcm(levels_src / "l.mov") - _pcm(levels_src / "plain_l.mov")
    a, b = _on(y, 0.1)
    assert abs(a - 25 * frame) <= 0.002 * SR and abs(b - 31 * frame) <= 0.002 * SR, (a / frame, b / frame)


def test_overlapping_voice_segments_sum_without_clipping(levels_src):
    """An L of 8 frames: both lines sound together for 8 frames. The sum is not normalised (each keeps its level)
    and nothing clips."""
    tl = _timeline([("c09", 10, 25), ("c10", 10, 25)], voice={0: dict(dur_f=33)})
    out = levels_src / "overlap.mov"
    render.render_base(tl, levels_src, out, finish_audio=False)
    y = _pcm(out)
    frame = tb.frame_to_sample(1, FPS)
    single = np.abs(y[5 * frame:20 * frame]).max()
    both = np.abs(y[26 * frame:32 * frame]).max()
    assert both == pytest.approx(2 * single, rel=0.05)  # unnormalised: an amix with normalize=1 would halve each
    assert np.abs(y).max() < 0.99  # no clipping
    assert np.abs(y[36 * frame:48 * frame]).max() == pytest.approx(single, rel=0.05)  # after the overlap: one voice again


def test_audio_only_rerender_with_jl_equals_a_full_render(levels_src, tmp_path):
    """Turning a J/L on changes only voice clips, so the stage takes the audio-only path (roadmap G1.5): its result —
    sound and stems — equals a full render of the J/L timeline, and the picture is the old one byte for byte."""
    import shutil

    for name in ("c05", "c07", "c08"):
        (tmp_path / "mezz").mkdir(exist_ok=True)
        shutil.copy(levels_src / "mezz" / f"{name}.mov", tmp_path / "mezz" / f"{name}.mov")
    shots = [("c08", 10, 25), ("c05", 10, 25), ("c07", 20, 25)]
    plain = _timeline(shots)
    jl = _timeline(shots, voice={0: dict(dur_f=31), 2: dict(at_f=44, dur_f=31, src_in_us=tb.frame_to_us(14, FPS))})
    assert jl.video == plain.video  # the J/L touched no picture
    old, full = tmp_path / "old.mov", tmp_path / "full.mov"
    render.render_base(plain, tmp_path, old, stems_dir=tmp_path / "stems_old")
    render.render_base(jl, tmp_path, full, stems_dir=tmp_path / "stems_full")
    md5 = lambda p: tools.run([str(config.ffmpeg_path()), "-v", "error", "-i", str(p), "-map", "0:v", "-c", "copy", "-f", "md5", "-"]).stdout  # noqa: E731
    before = md5(old)
    meta = render.render_base_audio(jl, tmp_path, old, stems_dir=tmp_path / "stems_part")
    assert meta["audio_only"] is True and md5(old) == before
    a_part, a_full = _pcm(old), _pcm(full)
    assert a_part.size == a_full.size and np.max(np.abs(a_part - a_full)) < 1e-4
    assert np.max(np.abs(a_part - _pcm(tmp_path / "stems_old" / "dialogue.wav"))) > 0.01  # the J/L really changed the sound
    for bus in ("dialogue", "music", "sfx"):
        p, f = (tmp_path / d / f"{bus}.wav" for d in ("stems_part", "stems_full"))
        assert p.read_bytes() == f.read_bytes(), bus


def _short_tl(a: str, b: str, **voice) -> Timeline:
    tl = _timeline([(a, 10, 25), (b, 10, 25)], voice=voice.get("voice"))
    return tl.model_copy(update={"assets": {k: v.model_copy(update={"duration_us": 4_000_000}) for k, v in tl.assets.items()}})


def test_crossfade_removes_the_step_at_a_cut(levels_src):
    out = levels_src / "step.mov"
    render.render_base(_short_tl("c03", "c04"), levels_src, out, finish_audio=False)
    y = _pcm(out)
    cut = tb.frame_to_sample(25, FPS)
    win = y[cut - 2000:cut + 2000]
    # +0.25 → −0.25 within 15 ms, smoothly: no sample-to-sample jump anywhere near the cut (a butt join jumps 0.5)
    assert np.abs(np.diff(win)).max() < 0.003
    level = y[cut - 3000]  # the steady level as the mezzanine carries it
    assert level > 0.1 and y[cut - XF_HALF - 10] == pytest.approx(level, abs=2e-4) and y[cut + XF_HALF + 10] == pytest.approx(-level, abs=2e-4)
    # equal power: two uncorrelated sounds at one level keep that level through the cut (the old 5 ms fades dipped to 0)
    out = levels_src / "noise.mov"
    render.render_base(_short_tl("c05", "c06"), levels_src, out, finish_audio=False)
    y = _pcm(out)
    hop = 96  # 2 ms RMS
    env = 20 * np.log10(np.sqrt((y[cut - 4800:cut + 4800].reshape(-1, hop) ** 2).mean(axis=1)))
    steady = _rms_db(y[cut - 9600:cut - 4800])
    assert env.min() > steady - 4.0, (env.min(), steady)  # 2 ms windows of noise wobble ±2–3 dB; the old dip was −∞
