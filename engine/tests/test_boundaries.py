"""One clean-cut rule by sound level (reel.boundaries): envelope cache, clean_cut / cut_report / snap, compile snapping,
and the gold-reel cases it was built from."""

import json
import wave
from fractions import Fraction

import numpy as np
import pytest

from reel import assets, boundaries, cuts
from reel import timebase as tb
from reel.boundaries import Levels
from reel.compile import ClipInfo, compile_timeline
from reel.schemas.perception import Word, WordTable
from reel.schemas.plan import CaptionPlan, FinishPlan, GradePlan, HookOption, HookTitle, KeepItem, MusicPlan, StoryPlan
from reel.schemas.timeline import Provenance, VideoClip

RATE = 16_000
MS = 1000  # µs


def _env(segments, base_db=-60.0, total_s=None):
    """A level envelope (10 ms frames) from [(t0_s, t1_s, db)] over a quiet room at base_db."""
    n = int(round((total_s or max(b for _a, b, _d in segments) + 0.5) * 100))
    db = np.full(n, base_db, dtype=np.float32)
    for a, b, d in segments:
        db[int(round(a * 100)):int(round(b * 100))] = d
    return db


def _levels(segments, speech_db=-20.0, floor_db=-60.0, **kw):
    return Levels(clip="c01", db=_env(segments, **kw), speech_db=speech_db, floor_db=floor_db)


def _audio(segments, total_s, base_db=-60.0, seed=0):
    """16 kHz samples: a 200 Hz tone whose 10 ms RMS is each segment's level (+ a quiet room)."""
    t = np.arange(int(total_s * RATE)) / RATE
    amp = np.full(len(t), np.sqrt(2) * 10 ** (base_db / 20))
    for a, b, d in segments:
        amp[int(a * RATE):int(b * RATE)] = np.sqrt(2) * 10 ** (d / 20)
    return (amp * np.sin(2 * np.pi * 200 * t)).astype(np.float32)


# speech · breath (−40) · shallow quiet (−46) · breath · deep dip (−70) · speech onset at 2.30 s
BREATH = [(1.0, 2.0, -20.0), (2.0, 2.10, -40.0), (2.10, 2.16, -46.0), (2.16, 2.20, -40.0), (2.20, 2.30, -70.0), (2.30, 3.2, -20.0),
          (3.2, 3.22, -80.0), (3.22, 5.0, -20.0)]  # … and a 20 ms gap inside a word at 3.20 s


# ------------------------------------------------------------------ the rule


def test_quiet_threshold_and_clean_cut():
    lv = _levels(BREATH)
    assert lv.quiet_max_db == -45.0  # max(floor + 6, speech − 25)
    assert not boundaries.clean_cut(lv, 2_050 * MS)  # a breath 20 dB under speech is not quiet
    assert boundaries.clean_cut(lv, 2_250 * MS) and boundaries.clean_cut(lv, 500 * MS)
    r = boundaries.cut_report(lv, 2_050 * MS)
    assert r == {"t_us": 2_050_000, "level_db": -40.0, "rel_db": -20.0, "clean": False, "nearest_quiet_ms": 70}  # the −46 pocket
    assert boundaries.cut_report(lv, 1_500 * MS)["nearest_quiet_ms"] is None


def test_snap_picks_the_deep_dip_not_the_shallow_one():
    lv = _levels(BREATH)
    t, ok = boundaries.snap(lv, 2_120 * MS, 0, 10_000_000)
    assert ok and 2_200 * MS <= t <= 2_260 * MS  # the −70 dip, not the −46 pocket 10 ms away
    assert boundaries.clean_cut(lv, t)


def test_snap_keeps_a_40ms_lead_in_before_the_onset():
    lv = _levels(BREATH)
    assert boundaries.clean_cut(lv, 2_280 * MS)  # clean, but only 20 ms before the next word's attack
    t, ok = boundaries.snap(lv, 2_280 * MS, 0, 10_000_000)
    assert ok and 2_300 * MS - t >= boundaries.LEAD_MS * MS and t >= 2_200 * MS


def test_snap_refuses_a_20ms_gap_inside_a_word():
    lv = _levels(BREATH)
    assert boundaries.snap(lv, 3_210 * MS, 3_000 * MS, 3_500 * MS) == (3_210 * MS, False)


def test_snap_returns_t_unclean_when_nothing_is_quiet():
    lv = _levels(BREATH)
    assert boundaries.snap(lv, 4_500 * MS, 0, 10_000_000) == (4_500 * MS, False)
    assert boundaries.snap(lv, 1_500 * MS, 0, 10_000_000) == (1_500 * MS, False)


def test_snap_never_crosses_another_word():
    # a short word at 1.25–1.30 s, a 40 ms pause, the next word; long quiet before 1.25 s (with a lead-in to spare)
    lv = _levels([(1.25, 1.30, -20.0), (1.34, 2.0, -20.0)])
    # the 40 ms pause is clean only at its centre; 1.19 s would be "better" (40 ms quiet on both sides) but lies
    # across the short word: taking it would add that word to the shot
    assert boundaries.snap(lv, 1_320 * MS, 1_000 * MS, 2_000 * MS) == (1_320 * MS, True)
    # a cut inside the word moves outward only, so it never trims the word the shot keeps
    assert boundaries.snap(lv, 1_290 * MS, 1_000 * MS, 2_000 * MS, keep="before") == (1_320 * MS, True)  # a shot's end: after the word
    t, ok = boundaries.snap(lv, 1_270 * MS, 1_000 * MS, 2_000 * MS, keep="after")  # a shot's start: before the word
    assert ok and t <= 1_250 * MS - 20 * MS


def test_snap_on_the_frame_grid():
    lv = _levels(BREATH)
    fps = Fraction(30)
    t, ok = boundaries.snap(lv, tb.frame_to_us(64, fps), 0, 10_000_000, fps=fps)  # 2.133 s, in the breath
    assert ok and boundaries.clean_cut(lv, t) and t == tb.frame_to_us(tb.us_to_frame(t, fps), fps)


# ------------------------------------------------------------------ the cache beside the audio


def _write_wav(path, x):
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((np.clip(x, -1, 1) * 32767).astype(np.int16).tobytes())


def test_level_cache_is_built_once_and_rebuilt_when_the_audio_changes(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    wav = root / "perception" / "audio" / "c01.wav"
    _write_wav(wav, _audio(BREATH, 5.0))
    (root / "perception" / "vad.json").write_text(json.dumps({"c01": {"speech": [[1_000_000, 2_000_000], [2_300_000, 5_000_000]]}}))
    built = []
    real = boundaries.from_samples
    monkeypatch.setattr(boundaries, "from_samples", lambda *a, **k: built.append(1) or real(*a, **k))

    lv = boundaries.load_levels(root, "c01")
    assert len(built) == 1 and abs(lv.speech_db - -20.0) < 0.5 and lv.floor_db < -55
    assert (root / "perception" / "levels" / "c01.npy").exists()
    meta = json.loads((root / "perception" / "levels.json").read_text())
    assert meta["hop_ms"] == 10 and set(meta["clips"]["c01"]) >= {"speech_db", "floor_db", "audio_fp", "vad_fp", "frames"}
    again = boundaries.load_levels(root, "c01")
    assert len(built) == 1 and np.array_equal(again.db, lv.db)  # from the cache
    assert boundaries.ensure_cache(root) == meta and len(built) == 1

    _write_wav(wav, _audio(BREATH, 5.0, base_db=-50.0))  # the audio changed (e.g. perception re-ran)
    lv2 = boundaries.load_levels(root, "c01")
    assert len(built) == 2 and lv2.floor_db > lv.floor_db + 5
    assert json.loads((root / "perception" / "levels.json").read_text())["clips"]["c01"]["audio_fp"] != meta["clips"]["c01"]["audio_fp"]

    other = tmp_path / "readonly"
    _write_wav(other / "perception" / "audio" / "c01.wav", _audio(BREATH, 5.0))
    boundaries.load_levels(other, "c01", cache=False)  # someone else's workspace: nothing written
    assert not (other / "perception" / "levels.json").exists()
    assert boundaries.load_all(other, ["c01", "c09"], cache=False).keys() == {"c01"}  # no audio for c09: left out
    assert boundaries.ensure_cache(tmp_path / "empty") is None


def test_compile_stage_hash_covers_the_envelope(tmp_path):
    from reel.runner import StageContext
    from reel.stages import edit
    from reel.workspace import Workspace

    ws = Workspace.create(tmp_path / "ws")
    ctx = StageContext(ws=ws, options={})
    before = edit._compile_hash(ctx)  # no perception audio yet: no levels key
    wav = ws.path("perception", "audio", "c01.wav")
    _write_wav(wav, _audio(BREATH, 5.0))
    h1 = edit._compile_hash(ctx)  # builds the cache first, so the first and every later hash agree
    assert h1 != before and ws.path("perception", "levels.json").exists() and edit._compile_hash(ctx) == h1
    _write_wav(wav, _audio(BREATH, 5.0, base_db=-50.0))
    assert edit._compile_hash(ctx) != h1  # a changed envelope recompiles


# ------------------------------------------------------------------ compile


FPS = Fraction(30)


def _words():
    """c01: one word every 600 ms (300 ms long) from 0.5 s."""
    return WordTable(words=[Word(i=i, clip="c01", text=f"w{i}", start_us=500_000 + 600_000 * i, end_us=800_000 + 600_000 * i)
                            for i in range(12)])


def _plan(items):
    by = _words().by_index()
    its = [KeepItem(id=k, clip="c01", word_start=a, word_end=b, first_word=by[a].text, last_word=by[b].text, beat="point", reason="r")
           for k, a, b in items]
    return StoryPlan(genre="genre.talking_head", summary="s", hook_options=[HookOption(id="h1", item=its[0].id, rank=1, reason="r")],
                     hook="h1", items=its, knowledge_used=[])


def _finish():
    return FinishPlan(hook_title=HookTitle(text="", style="card", reason="r"), grade=GradePlan(look="none", strength=0.0, reason="r"),
                      punch_ins=[], speeds=[], transitions=[],
                      captions=CaptionPlan(family="bold_pop", tokens=[], emphasis_words=[], script="latin", reason="r"),
                      sfx=[], music=MusicPlan(track="none", gain_db=-18, duck_db=12, reason="r"), broll=[], knowledge_used=[])


def _speech_levels(extra=()):
    w = _words().words
    return Levels(clip="c01", db=_env([(x.start_us / 1e6, x.end_us / 1e6, -20.0) for x in w] + list(extra), total_s=8.0),
                  speech_db=-20.0, floor_db=-60.0)


CLIPS = {"c01": ClipInfo("c01", "mezz/c01.mov", 8_000_000)}


def test_compile_moves_a_loud_edge_to_the_quiet_point():
    words = _words()
    s2 = words.by_index()[2].start_us  # 1.7 s; the default in-edge is 80 ms before it
    lv = _speech_levels([((s2 - 150_000) / 1e6, (s2 - 40_000) / 1e6, -35.0)])  # a breath right where the cut would go
    story = _plan([("k01", 2, 3), ("k02", 6, 8)])
    old = compile_timeline(story, _finish(), words, CLIPS, FPS, assets.load())
    new = compile_timeline(story, _finish(), words, CLIPS, FPS, assets.load(), levels={"c01": lv})
    o, n = old.video[0], new.video[0]
    assert not boundaries.clean_cut(lv, o.src_in_us)  # the old edge cuts into the breath
    assert boundaries.clean_cut(lv, n.src_in_us) and n.src_in_us != o.src_in_us
    assert words.by_index()[1].end_us <= n.src_in_us < s2  # never into the word cut away before it, never into its own word
    assert n.src_in_us == tb.frame_to_us(tb.us_to_frame(n.src_in_us, FPS), FPS)  # on the frame grid
    assert all(boundaries.clean_cut(lv, t) for c in new.video for t in (c.src_in_us, c.src_out_us))


def test_compile_unchanged_without_levels_or_when_edges_are_clean():
    words, story = _words(), _plan([("k01", 2, 3), ("k02", 6, 8)])
    plain = compile_timeline(story, _finish(), words, CLIPS, FPS, assets.load())
    assert plain == compile_timeline(story, _finish(), words, CLIPS, FPS, assets.load(), levels=None)
    clean = compile_timeline(story, _finish(), words, CLIPS, FPS, assets.load(), levels={"c01": _speech_levels()})
    assert [(c.src_in_us, c.src_out_us) for c in clean.video] == [(c.src_in_us, c.src_out_us) for c in plain.video]


def test_compile_leaves_continuous_joins_alone():
    words = _words()
    story = _plan([("k01", 2, 3), ("k02", 4, 6)])  # back to back in the source: one take
    lv = _speech_levels([(1.5, 2.6, -35.0)])  # loud everywhere around the join
    tl = compile_timeline(story, _finish(), words, CLIPS, FPS, assets.load(), levels={"c01": lv})
    a, b = tl.video
    assert a.src_out_us == b.src_in_us


# ------------------------------------------------------------------ the gold-reel case (Huberman happiness, v_k6)

# The real envelope around the k5→k6 cut (perception/audio/c01.wav, 10 ms frames from 27.79 s): a breath at −36…−42 dB,
# a dip to −65 at 28.21–28.26, the attack of "And" at 28.27 and speech from 28.30 s. Clip speech −24.8 dB, floor −47.5.
K6 = [-50, -47, -47, -48, -46, -45, -43, -44, -42, -43, -43, -41, -39, -40, -40, -41, -38, -37, -38, -37, -36, -37, -37, -39, -38, -37,
      -36, -36, -40, -38, -38, -42, -42, -42, -44, -45, -48, -47, -48, -50, -51, -55, -62, -65, -65, -64, -69, -61, -43, -29, -27, -19,
      -26, -19, -19, -18, -19, -19, -20, -20]


def _k6():
    db = np.full(3000, -50.0, dtype=np.float32)
    db[2779:2779 + len(K6)] = K6
    db[2779 + len(K6):2900] = -19.0
    return Levels(clip="c01", db=db, speech_db=-24.77, floor_db=-47.55)


def test_k6_breath_before_and():
    lv, fps = _k6(), Fraction(30)
    t = 28_094_733  # where the old compile put the start of v_k6
    r = boundaries.cut_report(lv, t)
    assert not r["clean"] and -15 < r["rel_db"] < -11 and 30 <= r["nearest_quiet_ms"] <= 150  # through the breath
    t2, ok = boundaries.snap(lv, t, 27_520_000, 31_000_000, fps=fps)
    assert ok and boundaries.clean_cut(lv, t2) and 28_190_000 <= t2 <= 28_240_000  # into the dip …
    assert 28_280_000 - t2 >= boundaries.LEAD_MS * MS  # … keeping the lead-in before "And"
    # the old gate (ASR "And" 27.90–28.38 ∩ heard 27.50–28.38) still calls the snapped cut "inside And"
    words = {"c01": [Word(i=78, clip="c01", text="And", start_us=27_900_000, end_us=28_380_000)]}
    clip = VideoClip(id="v_k6", asset="c01", at_f=0, dur_f=90, src_in_us=t2, src_out_us=31_564_867, src=Provenance(item="k6", words=[78, 89]))
    old = cuts.words_cut(clip, "in", words, {78: (27_500_000, 28_380_000)}, fps)
    assert [w["text"] for w in old] == ["And"]


def test_run_together_words_have_no_quiet_point():
    """DOAC 0:16.83: both sides of the cut are speech (−23 / −16 dB) with no pause near: unclean, and snap can't fix it."""
    db = np.full(2000, -86.0, dtype=np.float32)
    db[1500:1700] = -23.0
    db[1683:1700] = -16.0
    lv = Levels(clip="c01", db=db, speech_db=-19.9, floor_db=-86.7)
    r = boundaries.cut_report(lv, 16_830_000)
    assert not r["clean"] and r["nearest_quiet_ms"] is None
    assert boundaries.snap(lv, 16_830_000, 16_000_000, 17_500_000) == (16_830_000, False)


@pytest.mark.parametrize("q", [15.0, 35.0])
def test_quiet_db_is_the_one_knob(monkeypatch, q):
    monkeypatch.setattr(boundaries, "QUIET_DB", q)
    lv = _levels(BREATH)
    assert boundaries.clean_cut(lv, 2_050 * MS) == (q <= 20.0)
