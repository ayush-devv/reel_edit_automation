"""Fixes from the P0 trial (docs/product/motion-track-spec.md §6): motion cues set from measured loudness, the delivery
bitrate cap, the face/scalp keep-out, hero-size hook and payoff stacks, and no list labels on a cutaway."""

import json
import subprocess

import numpy as np
import pytest

from reel import config, loudness, render
from reel import motion as mo

from test_motion import TILES, _cued, _cues, _synth_idx
from test_plan_compile import FPS


# ------------------------------------------------------------------ cue loudness


def test_momentary_max_matches_bs1770_on_a_tone():
    sr = 48_000
    t = np.arange(sr) / sr
    tone = 0.5 * np.sin(2 * np.pi * 1000 * t)  # BS.1770: a full-scale 1 kHz sine reads -3.01 LUFS; half amplitude -9.0
    assert loudness.momentary_max(tone, sr) == pytest.approx(-9.0, abs=0.2)
    stereo = np.stack([tone, tone], axis=1)  # two channels sum their powers: +3 dB
    assert loudness.momentary_max(stereo, sr) == pytest.approx(-6.0, abs=0.2)
    click = np.zeros(int(0.05 * sr))
    click[:240] = 0.5
    assert loudness.momentary_max(click, sr) < loudness.momentary_max(tone, sr) - 15  # 5 ms in a 400 ms window
    assert loudness.momentary_max(np.zeros(100), sr) == loudness.SILENT


def test_cue_gain_puts_each_cue_its_distance_under_the_speech():
    assert mo.speech_stem_lufs([(-24.75, 30.0)]) == pytest.approx(-24.75 + mo.SPEECH_STEM_OFFSET_DB, abs=0.05)
    assert mo.speech_stem_lufs([(-20.0, 1.0), (-30.0, 3.0)]) == pytest.approx(-27.5 + mo.SPEECH_STEM_OFFSET_DB, abs=0.05)
    assert mo.speech_stem_lufs([]) is None and mo.speech_stem_lufs([(-120.0, 5.0)]) is None
    speech = -17.0
    for role, under in mo.CUE_UNDER_SPEECH_DB.items():
        assert 12 <= under <= 20, role  # the design rule
        g = mo.cue_gain_db(role, -6.0, speech)
        assert -6.0 + g - speech == pytest.approx(-under)
    assert mo.cue_gain_db("land", None, speech) == mo.CUE_GAIN_DB["land"]  # no measure: the old guess
    assert mo.cue_gain_db("land", -6.0, None) == mo.CUE_GAIN_DB["land"]
    assert mo.cue_gain_db("tick", -60.0, -10.0) == mo.CUE_GAIN_RANGE[1]  # never boosted
    assert mo.cue_gain_db("tick", 30.0, -40.0) == mo.CUE_GAIN_RANGE[0]


def test_motion_cues_use_the_measured_speech_and_cue_loudness():
    from reel.compile import motion_cues

    base = _cued([TILES])
    ev = base.motion[0]
    pal = {k: {**v, "lufs_m_max": -8.0} for k, v in _synth_idx().sfx.items()}
    out = motion_cues([ev], pal, "reflective", [], FPS, base.duration_f, speech_lufs=-17.0)
    roles = {a: pal[a]["role"] for _c, a, _f, _g in out}
    for _c, a, _f, g in out:
        assert -8.0 + g == pytest.approx(-17.0 - mo.CUE_UNDER_SPEECH_DB[roles[a]])
    # without a speech level (no perception levels), the fixed table
    assert {g for *_x, g in motion_cues([ev], pal, "reflective", [], FPS, base.duration_f)} <= set(mo.CUE_GAIN_DB.values())


def test_compile_measures_speech_from_the_clips_the_reel_uses():
    from reel.boundaries import Levels
    from test_motion import STACK
    from test_plan_compile import CLIPS, WORDS, _finish, _story

    from reel.compile import compile_timeline

    idx = _synth_idx()
    for v in idx.sfx.values():
        if v.get("mood"):
            v["lufs_m_max"] = -8.0
    levels = {c: Levels(clip=c, db=np.full(20_000, -18.0), speech_db=-25.0, floor_db=-60.0) for c in CLIPS}
    tl = compile_timeline(_story(), _finish(motion=[STACK], sfx=[]), WORDS, CLIPS, FPS, idx, levels=levels)
    (land,) = [c for c in _cues(tl) if "land" in c.asset]
    assert land.gain_db == pytest.approx(-25.0 + mo.SPEECH_STEM_OFFSET_DB - mo.CUE_UNDER_SPEECH_DB["land"] + 8.0, abs=0.1)


def test_the_committed_synth_index_carries_each_cues_loudness():
    from reel import assets

    synth = [e for e in json.loads((assets.ASSETS_DIR / "sfx" / "sfx_index.json").read_text())["sfx"] if e.get("source") == "reel synth"]
    assert synth and all(-40 < e["lufs_m_max"] < 0 for e in synth)


# ------------------------------------------------------------------ delivery size


def test_delivery_encode_is_capped_and_the_intermediate_is_not():
    mp4 = render.encode_args(config.REPO_ROOT / "x.mp4")
    assert mp4[mp4.index("-crf") + 1] == "18" and mp4[mp4.index("-maxrate") + 1] == "20M" and mp4[mp4.index("-bufsize") + 1] == "40M"
    mov = render.encode_args(config.REPO_ROOT / "x.mov")
    assert "-maxrate" not in mov and "prores_ks" in mov


def test_capped_encode_of_noise_stays_under_the_cap(tmp_path):
    """Full-frame noise at 1080x1920 is the worst case for CRF alone (it asks for far more than 20 Mbit/s)."""
    out = tmp_path / "noise.mp4"
    subprocess.run([config.ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "nullsrc=s=1080x1920:r=30:d=6,geq=random(1)*255:128:128",
                    "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "6", "-map", "0:v", "-map", "1:a", *render.encode_args(out)], check=True)
    probe = json.loads(subprocess.run([config.ffprobe_path(), "-v", "error", "-show_entries", "format=bit_rate,duration", "-of", "json", str(out)],
                                      capture_output=True, text=True, check=True).stdout)["format"]
    # the VBV model: at most maxrate × duration + one full buffer (+ 256k audio, container); CRF 18 alone asks far more
    assert int(probe["bit_rate"]) < 20e6 + 40e6 / float(probe["duration"]) + 1e6
