"""J and L cuts (priorities-design §5): the finish-plan field, compile's audio offsets, the validator's rules."""

import json
from fractions import Fraction

import numpy as np
import pytest

from reel import assets, decide, story_edit
from reel import timebase as tb
from reel.boundaries import Levels
from reel.compile import ClipInfo, compile_timeline, jl_plan
from reel.schemas.perception import Word, WordTable
from reel.schemas.plan import (
    CaptionPlan, FinishPlan, GradePlan, HookOption, HookTitle, JLCut, JLKind, KeepItem, MusicPlan, StoryPlan,
)
from reel.validate import errors, validate_finish, validate_jl

FPS = Fraction(30)
IDX = assets.load()
CLIPS = {c: ClipInfo(c, f"mezz/{c}.mov", 10_000_000) for c in ("c01", "c02")}


def _words() -> WordTable:
    """c01 (host): words 0–4 from 1.0 s, words 5–9 from 5.0 s; c02 (guest): words 10–14 from 1.0 s, 15–19 from 5.0 s.
    Each word 300 ms, 100 ms apart; 2 s of quiet room between the groups."""
    ws, i = [], 0
    for clip in ("c01", "c02"):
        for t0 in (1_000_000, 5_000_000):
            for k in range(5):
                ws.append(Word(i=i, clip=clip, text=f"w{i}", start_us=t0 + k * 400_000, end_us=t0 + k * 400_000 + 300_000))
                i += 1
    return WordTable(words=ws)


WORDS = _words()


def _levels(clip: str, extra: list[tuple[float, float, float]] = ()) -> Levels:
    """−20 dB on every word, −60 dB room elsewhere (10 ms frames), plus `extra` (t0_s, t1_s, dB) stretches."""
    db = np.full(1000, -60.0, dtype=np.float32)
    for w in WORDS.words:
        if w.clip == clip:
            db[w.start_us // 10_000:w.end_us // 10_000] = -20.0
    for a, b, d in extra:
        db[int(round(a * 100)):int(round(b * 100))] = d
    return Levels(clip=clip, db=db, speech_db=-20.0, floor_db=-60.0)


LEVELS = {"c01": _levels("c01"), "c02": _levels("c02")}


def _item(id_, clip, a, b):
    by = WORDS.by_index()
    return KeepItem(id=id_, clip=clip, word_start=a, word_end=b, first_word=by[a].text, last_word=by[b].text, beat="point", reason="r")


def _story(items=None) -> StoryPlan:
    # host asks (c01), guest answers (c02), host again later in the take (c01)
    items = items or [_item("k01", "c01", 0, 4), _item("k02", "c02", 10, 14), _item("k03", "c01", 5, 9)]
    return StoryPlan(genre="genre.podcast", summary="s", hook_options=[HookOption(id="h1", item=items[0].id, rank=1, reason="r")],
                     hook="h1", items=items, knowledge_used=[])


def _finish(jl=()) -> FinishPlan:
    return FinishPlan(hook_title=HookTitle(text="", style="card", reason="r"), grade=GradePlan(look="none", strength=0.0, reason="r"),
                      punch_ins=[], speeds=[], transitions=[],
                      captions=CaptionPlan(family="bold_pop", tokens=[], emphasis_words=[], script="latin", reason="r"),
                      sfx=[], music=MusicPlan(track="none", gain_db=-18, duck_db=12, reason="r"), broll=[], knowledge_used=[],
                      jl_cuts=[JLCut(item=i, kind=JLKind(k), frames=f, reason="r") for i, k, f in jl])


def _compile(fin, levels=LEVELS, story=None):
    return compile_timeline(story or _story(), fin, WORDS, CLIPS, FPS, IDX, levels=levels)


def _voice(tl, sid):
    return next(a for a in tl.audio if a.id == f"a_{sid}")


def _video(tl, sid):
    return next(c for c in tl.video if c.id == f"v_{sid}")


# ------------------------------------------------------------------ the field


def test_finish_plan_round_trips_with_and_without_jl_cuts():
    d = _finish().model_dump(mode="json")
    d.pop("jl_cuts")  # a plan written before the field existed
    assert FinishPlan.model_validate(d).jl_cuts == []
    fin = _finish([("k02", "J", 6)])
    back = FinishPlan.model_validate_json(fin.model_dump_json())
    assert back == fin and back.jl_cuts[0].kind is JLKind.J and back.jl_cuts[0].frames == 6
    with pytest.raises(ValueError):
        FinishPlan.model_validate({**d, "jl_cuts": [{"item": "k02", "kind": "X", "frames": 6, "reason": "r"}]})
    # the Editor's JSON schema exposes it, required like every other field (a revision can't silently drop it)
    sch = decide.schema(FinishPlan)
    assert "jl_cuts" in sch["properties"] and "jl_cuts" in sch["required"]
    cut = sch["$defs"]["JLCut"]
    assert set(cut["required"]) == {"item", "kind", "frames", "reason"}
    assert set(sch["$defs"]["JLKind"]["enum"]) == {"J", "L"}


def test_finish_pack_describes_jl_cuts():
    import inspect

    line = next(ln for ln in inspect.getsource(decide.finish_pack).splitlines() if "`jl_cuts`" in ln)
    assert "default none" in line and "J" in line and "L" in line


def test_no_jl_cuts_compiles_exactly_as_before():
    plain = _compile(_finish())
    assert all(a.at_f == v.at_f and a.dur_f == v.dur_f and a.src_in_us == v.src_in_us
               for a, v in zip(sorted((a for a in plain.audio if a.role == "voice"), key=lambda a: a.at_f), sorted(plain.video, key=lambda c: c.at_f)))
    assert plain.plan_ref["finish"] == compile_timeline(_story(), _finish(), WORDS, CLIPS, FPS, IDX, levels=LEVELS).plan_ref["finish"]


# ------------------------------------------------------------------ compile


def test_j_starts_the_next_line_sound_early_and_l_runs_the_previous_on():
    plain = _compile(_finish())
    tl = _compile(_finish([("k02", "J", 6), ("k03", "L", 8)]))
    # the picture, captions, ducking and everything but the two voice clips are untouched
    assert tl.video == plain.video and tl.captions == plain.captions and tl.duration_f == plain.duration_f
    j, j0, vk2 = _voice(tl, "k02"), _voice(plain, "k02"), _video(tl, "k02")
    assert (j.at_f, j.dur_f) == (vk2.at_f - 6, vk2.dur_f + 6 + 8)  # 6 frames early (J), 8 frames on under k03 (L)
    assert tb.us_to_frame(j.src_in_us, FPS) == tb.us_to_frame(j0.src_in_us, FPS) - 6  # still in sync with its own picture
    # L before k03: the previous line (k02) sounds 8 frames longer, under k03's picture
    assert _voice(tl, "k02").at_f + _voice(tl, "k02").dur_f == _video(tl, "k03").at_f + 8
    assert _voice(tl, "k03") == _voice(plain, "k03") and _voice(tl, "k01") == _voice(plain, "k01")


def test_compile_skips_a_jl_it_cannot_make_cleanly():
    loud = {"c01": LEVELS["c01"], "c02": _levels("c02", [(0.5, 0.9, -22.0)])}  # the guest's mic hears the host before k02
    tl = _compile(_finish([("k02", "J", 8)]), levels=loud)
    assert _voice(tl, "k02").at_f == _video(tl, "k02").at_f  # left a straight cut
    assert _compile(_finish([("k02", "J", 8)]), levels=None).audio == _compile(_finish(), levels=None).audio  # no levels: none


# ------------------------------------------------------------------ the validator


def _issues(fin, levels=LEVELS, story=None, speakers=None):
    story = story or _story()
    out = validate_finish(fin, story, WORDS, IDX)
    if not errors(out):
        out += validate_jl(fin, story, WORDS, CLIPS, FPS, IDX, levels=levels, speakers=speakers)
    return out


def test_a_clean_host_guest_jl_passes():
    assert not errors(_issues(_finish([("k02", "J", 6), ("k03", "L", 8)])))


def test_validator_rejects_jl_inside_a_line():
    long_pause = [_item("k01", "c01", 0, 4), _item("k02", "c02", 10, 14)]
    shot = _issues(_finish([("k02.2", "J", 6)]), story=_story(long_pause))
    assert [i.code for i in errors(shot)] == ["jl_inside_line"] and "k02" in shot[0].message
    first = _issues(_finish([("k01", "L", 6)]))
    assert [i.code for i in errors(first)] == ["jl_first_item"]
    # two lines that play as one continuous take (back to back in the source): no cut to split
    take = _story([_item("k01", "c01", 0, 2), _item("k02", "c01", 3, 4), _item("k03", "c02", 10, 14)])
    assert "jl_inside_line" in {i.code for i in errors(_issues(_finish([("k02", "J", 6)]), story=take))}
    assert {i.code for i in errors(_issues(_finish([("k02", "J", 3)])))} == {"out_of_range"}


def test_validator_rejects_jl_onto_a_loud_edge_with_a_fix():
    # the guest's track has the host's voice bleeding in 0.55–0.80 s, just before k02's in point
    loud = {"c01": LEVELS["c01"], "c02": _levels("c02", [(0.55, 0.80, -22.0)])}
    issues = errors(_issues(_finish([("k02", "J", 10)]), levels=loud))
    assert [i.code for i in issues] == ["jl_speech"]
    assert "frames=" in issues[0].fix or "kind=L" in issues[0].fix  # a concrete alternative
    # a breath (quiet, but not quiet enough) right at the new edge
    breath = {"c01": LEVELS["c01"], "c02": _levels("c02", [(0.55, 0.62, -38.0)])}
    issues = errors(_issues(_finish([("k02", "J", 10)]), levels=breath))
    assert [i.code for i in issues] == ["jl_loud_edge"] and "dBFS" in issues[0].message
    # no envelope: can't be checked, so it isn't allowed
    assert [i.code for i in errors(_issues(_finish([("k02", "J", 6)]), levels={"c01": LEVELS["c01"]}))] == ["jl_unverified"]


def test_validator_rejects_jl_into_a_cut_word_or_a_replayed_line():
    # k02 starts at word 11: word 10 (cut by the story) sits right before it in the guest's source
    story = _story([_item("k01", "c01", 0, 4), _item("k02", "c02", 11, 14), _item("k03", "c01", 5, 9)])
    assert "jl_cut_word" in {i.code for i in errors(_issues(_finish([("k02", "J", 10)]), story=story))}


def test_same_framing_is_not_a_jl_unless_the_speaker_changes():
    story = _story([_item("k01", "c01", 0, 4), _item("k02", "c01", 5, 9)])
    assert [i.code for i in errors(_issues(_finish([("k02", "J", 6)]), story=story))] == ["jl_same_picture"]
    # a wide two-shot cropping to whoever talks: host before the cut, guest after
    speakers = {"c01": {"segments": [{"start_us": 0, "end_us": 3_000_000, "track": 1}, {"start_us": 4_000_000, "end_us": 9_000_000, "track": 2}]}}
    assert not errors(_issues(_finish([("k02", "J", 6)]), story=story, speakers=speakers))


def test_jl_plan_and_compile_agree():
    """One rule: what the validator accepts (sound-wise) is exactly what compile makes."""
    loud = {"c01": LEVELS["c01"], "c02": _levels("c02", [(0.55, 0.80, -22.0)])}
    fin = _finish([("k02", "J", 10), ("k03", "L", 8)])
    base = compile_timeline(_story(), _finish(), WORDS, CLIPS, FPS, IDX, levels=loud)
    ok, problems = jl_plan(base.video, _story(), fin.jl_cuts, WORDS, CLIPS, FPS, loud)
    assert set(ok) == {1} and [p.n for p in problems] == [0]
    tl = _compile(fin, levels=loud)
    assert _voice(tl, "k02").at_f == _video(tl, "k02").at_f and _voice(tl, "k02").dur_f == _video(tl, "k02").dur_f + 8


def test_reorder_drops_a_jl_whose_cut_is_gone():
    fin = _finish([("k02", "J", 6), ("k03", "L", 6)])
    _story2, fin2, meta = story_edit.reorder(_story(), fin, ["k01", "k03", "k02"])
    assert fin2.jl_cuts == [] and meta["removed"]["jl_cuts"] == 2
    _story3, fin3, _meta = story_edit.reorder(_story(), fin, ["k01", "k02"])
    assert [c.item for c in fin3.jl_cuts] == ["k02"]
    json.dumps(fin3.model_dump(mode="json"))
