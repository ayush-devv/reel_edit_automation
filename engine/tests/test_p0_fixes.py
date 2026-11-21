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
    for speech_db, stem in ((-24.75, -16.9), (-21.56, -16.5), (-20.58, -15.0)):  # the trial's three stems, within 0.7 dB
        assert mo.speech_stem_lufs([(speech_db, 30.0)]) == pytest.approx(stem, abs=0.7)
    assert mo.speech_stem_lufs([(-20.0, 1.0), (-30.0, 3.0)]) == mo.speech_stem_lufs([(-27.5, 1.0)])  # weighted by time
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
    assert land.gain_db == pytest.approx(mo.speech_stem_lufs([(-25.0, 1.0)]) - mo.CUE_UNDER_SPEECH_DB["land"] + 8.0, abs=0.1)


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


# ------------------------------------------------------------------ keep-out, hero stacks, cutaways


def _ktl(motion):
    from test_motion import _tl

    return _tl(motion)


CLOSE_UP = {"x": 0.42, "y": 0.18, "w": 0.16, "h": 0.28}  # a podcast close-up: the chin reaches the centre band


def _span(tl, face=CLOSE_UP):
    return [{"start_f": 0, "end_f": tl.duration_f, "box": face, "text": []}]


def _px(b, h=1920):
    return round(b.y * h), round((b.y + b.h) * h)


def test_head_box_covers_scalp_and_chin():
    x0, y0, x1, y1 = mo.head_box(CLOSE_UP, 1080, 1920)
    fy0, fy1 = CLOSE_UP["y"] * 1920, (CLOSE_UP["y"] + CLOSE_UP["h"]) * 1920
    assert y0 < fy0 - 0.6 * CLOSE_UP["h"] * 1920 and y1 > fy1 + 0.35 * CLOSE_UP["h"] * 1920  # hair above, beard below
    assert x0 < CLOSE_UP["x"] * 1080 and x1 > (CLOSE_UP["x"] + CLOSE_UP["w"]) * 1080


def test_a_stack_on_the_chin_moves_under_the_caption_line_and_the_tracker_leaves_the_scalp():
    from test_motion import STACK, TILES

    tl = _ktl([STACK, TILES])
    events, notes = mo.keep_out(tl.motion, _span(tl), tl.width, tl.height)
    stack, tiles = events
    heads = [mo.head_box(CLOSE_UP, 1080, 1920)]
    lower = mo.band_rect("lower", 1080, 1920)
    for ev in events:
        for b in ev.boxes[:2]:
            r = (b.x * 1080, b.y * 1920, (b.x + b.w) * 1080, (b.y + b.h) * 1920)
            assert mo.free_strip(r, heads) == r, (ev.id, r)  # nothing on the head
    assert stack.band == "lower" and _px(stack.boxes[0]) == (round(lower[1]), round(lower[3]))
    tile_band, tracker = _px(tiles.boxes[0]), _px(tiles.boxes[1])
    assert tracker == (round(lower[3] - mo.TRACKER_H_PX), round(lower[3])) and tile_band[1] <= tracker[0]
    assert any("tracker" in n for n in notes) and any(n.startswith("m1") for n in notes)


def test_keep_out_leaves_clear_bands_alone_and_never_stacks_two_elements():
    from test_motion import STACK, TILES

    tl = _ktl([STACK, TILES])
    wide = {"x": 0.45, "y": 0.16, "w": 0.08, "h": 0.1}  # a small face high in the frame: no band reaches it but the upper
    events, _notes = mo.keep_out(tl.motion, _span(tl, wide), tl.width, tl.height)
    assert events[0] == tl.motion[0]  # the centre band is clear: untouched
    assert mo.keep_out(tl.motion, [], tl.width, tl.height) == (tl.motion, [])  # no faces: as compiled
    # a stack moved into the lower band never lands on a tile popping there at the same time
    clash = STACK.model_copy(update={"item": "k01", "from_word": 11, "to_word": 12})
    tl = _ktl([clash, TILES.model_copy(update={"band": TILES.band})])
    events, notes = mo.keep_out(tl.motion, _span(tl), tl.width, tl.height)
    st = events[0]
    tile_pop = (events[1].reveal_f[0], events[1].dock_f[0])
    if st.band == "lower":
        assert not (st.boxes[0].start_f < tile_pop[1] and tile_pop[0] < st.boxes[0].end_f)
    else:
        assert st.boxes[0].h > 0 and any("no free band" in n or "free strip" in n for n in notes)
    # orbit_ring style face circles the face on purpose
    from test_motion import ORBIT

    ring = ORBIT.model_copy(update={"style": "face", "text": ""})
    tl = _ktl([ring])
    assert mo.keep_out(tl.motion, _span(tl), tl.width, tl.height)[0] == tl.motion


def test_hook_and_payoff_stacks_are_heroes():
    from test_motion import STACK

    tl = _ktl([STACK, STACK.model_copy(update={"id": "m9", "item": "k02", "from_word": 19, "to_word": 20, "text": "SALARY DAY"})])
    hook, mid = tl.motion
    assert hook.hero and not mid.hero  # k01 opens the reel; k02 is neither first nor last (k03 closes it)
    last = STACK.model_copy(update={"id": "m8", "item": "k03", "from_word": 1, "to_word": 2, "text": "LAST LINE"})
    assert _ktl([last]).motion[0].hero


def test_a_list_point_on_a_reaction_cutaway_is_refused_with_the_next_word_named():
    from reel.validate import validate_motion_shots
    from test_motion import TILES
    from test_plan_compile import WORDS, _finish, _story

    by = WORDS.by_index()
    w = TILES.reveal_words[1]  # tile 2's word, in clip c02
    t = by[w].start_us
    cuts = {by[w].clip: [t - 300_000, t + 700_000]}  # a 1 s shot of someone else around the word
    (issue,) = validate_motion_shots(_finish(motion=[TILES]), _story(), WORDS, cuts)
    assert issue.code == "motion_on_cutaway" and issue.path == "motion[0].reveal_words[1]" and issue.severity == "error"
    nxt = next(i for i in sorted(by) if i > w and by[i].clip == by[w].clip and by[i].start_us >= t + 700_000)
    assert f"word {nxt}" in issue.fix or "own shot" in issue.fix
    assert validate_motion_shots(_finish(motion=[TILES]), _story(), WORDS, {by[w].clip: [t - 300_000, t + 2_700_000]}) == []  # a real shot
    assert validate_motion_shots(_finish(motion=[TILES]), _story(), WORDS, None) == []


def test_the_finish_context_states_the_ranges_every_trial_reel_first_got_wrong():
    """All 3 trial reels lost a fix round to music.duck_db out of range, 2 to an SFX anchor word: the context says them."""
    import inspect

    from reel import decide, validate

    src, rules = inspect.getsource(decide.finish_pack), inspect.getsource(validate)
    assert '"music.duck_db", m.duck_db, 6, 24' in rules and "`duck_db` 6…24" in src
    assert '"music.gain_db", m.gain_db, -30, -6' in rules and "`gain_db` −30…−6" in src
    assert "−1 when the anchor is `cut_after_item`" in src


# ------------------------------------------------------------------ probing without decoding (the trial's slow stages)


def _frames_decoded(path) -> list[float]:
    out = subprocess.run([config.ffprobe_path(), "-v", "error", "-select_streams", "v:0", "-show_entries", "frame=pts_time", "-of", "csv=p=0",
                          str(path)], capture_output=True, text=True, check=True).stdout
    return [float(x.strip().rstrip(",")) for x in out.splitlines() if x.strip().rstrip(",") not in ("", "N/A")]


@pytest.mark.parametrize("codec", [["-c:v", "libx264", "-bf", "3", "-g", "12", "-pix_fmt", "yuv420p"], ["-c:v", "prores_ks", "-profile:v", "2"]],
                         ids=["h264_bframes", "prores"])
def test_packet_times_and_counts_match_the_decoded_frames(tmp_path, codec):
    from reel import tools

    out = tmp_path / ("clip.mp4" if "libx264" in codec else "clip.mov")
    subprocess.run([config.ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=320x240:r=30000/1001:d=3",
                    *codec, str(out)], check=True)
    if "libx264" in codec:  # the fixture really has B-frames, stored out of presentation order
        raw = subprocess.run([config.ffprobe_path(), "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time", "-of", "csv=p=0",
                              str(out)], capture_output=True, text=True, check=True).stdout.split()
        assert [float(x) for x in raw] != sorted(float(x) for x in raw)
    decoded = _frames_decoded(out)
    assert tools.ffprobe_frame_times(out) == pytest.approx(sorted(decoded))
    assert tools.ffprobe_frame_count(out) == len(decoded) == 90


def test_probes_are_cached_per_path_size_and_mtime(tmp_path, monkeypatch):
    import os

    from reel import tools

    out = tmp_path / "c.mov"
    subprocess.run([config.ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=30:d=1",
                    "-c:v", "prores_ks", str(out)], check=True)
    assert tools.ffprobe_frame_count(out) == 30
    calls = []
    real = tools.run
    monkeypatch.setattr(tools, "run", lambda *a, **k: calls.append(a) or real(*a, **k))
    assert tools.ffprobe_frame_count(out) == 30 and calls == []  # unchanged file: no new ffprobe
    st = out.stat()
    os.utime(out, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000_000))  # touched: probed again
    assert tools.ffprobe_frame_count(out) == 30 and len(calls) == 1


def test_clip_infos_never_scans_the_mezzanines_frames(tmp_path, monkeypatch):
    from reel import project, tools
    from reel.workspace import Workspace, atomic_write_json

    ws = Workspace.create(tmp_path / "p")
    mezz = ws.path("mezz", "c01.mov")
    mezz.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([config.ffmpeg_path(), "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=160x120:r=30:d=2",
                    "-c:v", "prores_ks", str(mezz)], check=True)
    atomic_write_json(ws.path("source", "manifest.json"), {"project_fps": "30/1", "clips": [{"id": "c01", "probe": {"duration_s": 2.0}}]})
    monkeypatch.setattr(tools, "ffprobe_frame_times", lambda *a, **k: pytest.fail("clip_infos decoded the mezzanine"))
    assert project.clip_infos(ws)["c01"].duration_us == pytest.approx(2_000_000, abs=40_000)
