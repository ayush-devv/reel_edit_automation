"""Motion track, part A (docs/product/motion-track-spec.md): FinishPlan.motion → Timeline.motion, caption-hide windows and
keyword swaps, rediff / props / preview / story edits, the validator's rules, the QA masks (real renders: test_motion_render.py)."""

import hashlib
import json

import pytest

from reel import config, decide, overlay, preview, qa, story_edit, styles
from reel import motion as mo
from reel import timebase as tb
from reel.compile import compile_timeline, proof_list, recolor_accent
from reel.rediff import changed_elements, changed_ranges
from reel.schemas.plan import FinishPlan, HookTitle, Motion, MotionBand, MotionKind
from reel.schemas.timeline import REMOTION_FIELDS, MotionBox, MotionEvent, Timeline, field_owners, part
from reel.validate import errors, validate_finish, validate_motion, validate_style

from test_overlay import GRAPHICS, _g
from test_plan_compile import CLIPS, FPS, IDX, WORDS, _finish, _story

# k01 = words 7–13 (c01) "the one trick to save money every", k02 = 18–27 (c02) "put ten percent … salary day", k03 = 0–4 (c01)


def _m(id_, kind, item, frm, to, **kw) -> Motion:
    base = dict(id=id_, kind=MotionKind(kind), item=item, to_item="", from_word=frm, to_word=to, band=MotionBand.lower, style="", reason="r")
    base.update(kw)
    return Motion(**base)


STACK = _m("m1", "kinetic_stack", "k01", 8, 9, text="ONE TRICK", band=MotionBand.center, hide_caption=True)
# part B kinds, each fine alone (one designed accent per 10 s: ORBIT, TRAIL and BURST don't go together)
ICON = _m("i1", "icon_pop", "k02", 18, 19, icon="lucide:clock", text="ten percent", band=MotionBand.upper)
MARK = _m("k1", "mark", "k02", 22, 22, text="separate", mark="underline", band=MotionBand.lower)
ON_STACK = _m("k2", "mark", "k01", 9, 9, text="trick", mark="circle", band=MotionBand.center, color_role="problem")
ORBIT = _m("o1", "orbit_ring", "k02", 24, 26, text="salary day", items=["lucide:wallet", "ph:calendar", "noto:money-bag"], band=MotionBand.center)
TRAIL = _m("t1", "path_trail", "k01", 11, 13, text="save money every", band=MotionBand.lower)
BURST = _m("b1", "burst", "k02", 19, 20, count=8, icon="🎉", text="ten", band=MotionBand.center)
TILES = _m("m2", "number_tiles", "k01", 10, 26, to_item="k02", items=["Save", "Separate", "Salary day"], reveal_words=[11, 23, 26])
SWAP = _m("m3", "keyword_swap", "k02", 20, 20, face="script", color_role="answer")
MOTION = [STACK, TILES, SWAP]


def _tl(motion=(), **kw):
    return compile_timeline(_story(), _finish(motion=list(motion), **kw), WORDS, CLIPS, FPS, IDX)


def _word_f(tl, i: int) -> int:
    return next(w.start_f for p in tl.captions.pages for w in p.words if w.i == i)


def _props(tl):  # build_props without source media (no base clips to measure)
    return overlay.build_props(tl.model_copy(update={"video": [], "audio": []}), None, None)


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:16]


# ------------------------------------------------------------------ the plan field


def test_finish_plan_round_trips_with_and_without_motion():
    d = _finish().model_dump(mode="json")
    d.pop("motion")  # a plan written before the field existed
    assert FinishPlan.model_validate(d).motion == []
    fin = _finish(motion=MOTION)
    back = FinishPlan.model_validate_json(fin.model_dump_json())
    assert back == fin and back.motion[1].kind is MotionKind.number_tiles and back.motion[1].reveal_words == [11, 23, 26]
    with pytest.raises(ValueError):
        FinishPlan.model_validate({**d, "motion": [{**STACK.model_dump(mode="json"), "kind": "spinner"}]})
    assert {k.value for k in MotionKind} == set(mo.KINDS) and len(mo.KINDS) == 8
    # what Claude fills: every field required (a revision can't silently drop one), kind-specific ones included
    sch = decide.schema(FinishPlan)
    assert "motion" in sch["required"]
    assert set(sch["$defs"]["Motion"]["required"]) == set(Motion.model_fields)
    assert set(sch["$defs"]["MotionBand"]["enum"]) == {"upper", "center", "lower", "behind_head"}


def test_no_motion_is_byte_identical():
    """Pinned on the code before the motion track (fdfa744): an empty motion list changes no timeline, plan digest,
    renderer slice or overlay prop. Update only for an intended change to compile or build_props."""
    for fin, tl_h, finish_d, part_h, props_h in (
            (_finish(), "ffe1dfbc964aff4c", "a4daa4c8b14b05aa", "ba041d2a892e0954", "911473953672c1de"),
            (_finish(graphics=GRAPHICS, hook_title=HookTitle(text="One money trick", style="card", reason="r")),
             "8e53120996619c39", "25c1d824efd59fbd", "c1116459dde96921", "f550359ed74374cf")):
        tl = compile_timeline(_story(), fin, WORDS, CLIPS, FPS, IDX)
        dumped = tl.model_dump_json()
        assert '"motion":' not in dumped and '"hidden":' not in dumped and '"face":' not in dumped and '"color":' not in dumped
        assert _h(dumped) == tl_h and tl.plan_ref["finish"] == finish_d
        assert _h(json.dumps(part(tl, REMOTION_FIELDS), sort_keys=True)) == part_h
        props = _props(tl)
        assert "motion" not in props and _h(json.dumps(props, sort_keys=True)) == props_h
        assert Timeline.model_validate_json(dumped) == tl  # an old timeline loads unchanged


# ------------------------------------------------------------------ compile


def test_kinetic_stack_frames_hide_the_captions_and_build_word_by_word():
    tl = _tl([STACK])
    (m,) = tl.motion
    assert (m.kind, m.band, m.text) == ("kinetic_stack", "center", "ONE TRICK")
    assert m.start_f == _word_f(tl, 8)
    assert m.end_f - m.start_f >= tb.us_to_frame(mo.MIN_US["kinetic_stack"], FPS)  # two short words still read
    step = tb.us_to_frame(mo.STACK_STAGGER_US, FPS)
    assert m.reveal_f == [m.start_f, m.start_f + step]  # no reveal words: an even build from from_word
    # the captions hide while the stack's own words are said ('one trick'); the 1.2 s minimum runs on into 'to save', which
    # the stack doesn't show, so the captions are back from 'to' (engine/polish: every word said stays readable)
    assert tl.captions.hidden == [[m.start_f, _word_f(tl, 10)]] and _word_f(tl, 10) < m.end_f
    (box,) = m.boxes
    x0, y0, x1, y1 = mo.band_rect("center", 1080, 1920)
    assert (box.start_f, box.end_f) == (m.start_f, m.end_f) and box.y == pytest.approx(y0 / 1920, abs=1e-3)
    assert part(tl, ("fps",)) == part(_tl(), ("fps",)) and tl.video == _tl().video  # the base never changes
    # reveal words land each stack word on its own spoken word
    tl2 = _tl([STACK.model_copy(update={"reveal_words": [8, 9]})])
    assert tl2.motion[0].reveal_f == [_word_f(tl2, 8), _word_f(tl2, 9)]
    # without hide_caption the captions run under it
    assert _tl([STACK.model_copy(update={"hide_caption": False})]).captions.hidden == []


def test_number_tiles_group_maps_words_through_their_own_items_and_docks_before_the_next_tile():
    tl = _tl([TILES])
    (m,) = tl.motion
    k02 = [c for c in tl.video if c.src.item == "k02"][0]
    assert m.start_f == _word_f(tl, 10)
    assert m.reveal_f == [_word_f(tl, 11), _word_f(tl, 23), _word_f(tl, 26)]
    assert m.reveal_f[1] >= k02.at_f  # word 23 is in k02: mapped through k02's shot, not k01's
    fly = tb.us_to_frame(mo.DOCK_US, FPS, mode="ceil")
    for n, (r, d) in enumerate(zip(m.reveal_f, m.dock_f)):
        assert r < d
        if n + 1 < len(m.reveal_f):
            assert d + fly <= m.reveal_f[n + 1]  # a tile has docked before the next one pops
    assert m.end_f >= m.dock_f[-1] + fly
    bands = {(round(b.y, 3)) for b in m.boxes}
    assert round(mo.band_rect("upper", 1080, 1920)[1] / 1920, 3) in bands and round(mo.band_rect("lower", 1080, 1920)[1] / 1920, 3) in bands
    assert tl.captions.hidden == []


def test_keyword_swap_sets_one_caption_word_face_and_colour():
    tl = _tl([SWAP])
    assert tl.motion == []  # drawn by the caption renderer, not the kit
    words = {w.i: w for p in tl.captions.pages for w in p.words}
    assert (words[20].face, words[20].color) == ("script", "#00FF00")  # answer = the caption emphasis colour
    assert all(not w.face and not w.color for i, w in words.items() if i != 20)
    problem = _tl([SWAP.model_copy(update={"color_role": "problem"})])
    assert next(w.color for p in problem.captions.pages for w in p.words if w.i == 20) == mo.PROBLEM
    assert compile_timeline(_story(), _finish(motion=[SWAP]), WORDS, CLIPS, FPS, IDX, brand_accent="#FF0066").captions.pages  # brand accent ok
    props = _props(tl)
    assert any(w.get("face") == "script" for p in props["captions"]["pages"] for w in p["words"])


def test_timeline_motion_fields_are_owned_by_remotion():
    owners = field_owners()
    assert owners["motion[].start_f"] == owners["motion[].boxes[].x"] == owners["captions[].hidden"] == "remotion"
    assert owners["captions[].pages[].words[].face"] == "remotion"


def test_answer_coloured_motion_follows_the_adapted_accent():
    tl = _tl([STACK, TILES, SWAP, STACK.model_copy(update={"id": "m4", "from_word": 12, "to_word": 13, "color_role": "problem"})])
    out = recolor_accent(tl, "#00FF00", "#FF7700")
    assert [m.accent for m in out.motion] == ["#FF7700"] * 3
    assert [m.color for m in out.motion] == ["#FF7700", "#FF7700", mo.PROBLEM]  # the problem colour stays
    assert next(w.color for p in out.captions.pages for w in p.words if w.i == 20) == "#FF7700"
    assert out.captions.hidden == tl.captions.hidden and recolor_accent(_tl(), "#00FF00", "#FF7700") == _tl()


def test_the_kit_flies_a_tile_as_long_as_compile_sizes_its_flight_box():
    from pathlib import Path

    src = (Path(config.REPO_ROOT) / "renderer" / "src" / "kit" / "common.tsx").read_text()
    assert f"Math.ceil({mo.DOCK_US / 1e6} * fps)" in src


def test_part_b_kinds_compile_to_their_band_and_frames():
    tl = _tl([ICON, MARK, ORBIT])
    icon, mark, orbit = tl.motion
    assert [m.kind for m in tl.motion] == ["icon_pop", "mark", "orbit_ring"]
    for m, band in ((icon, "upper"), (mark, "lower"), (orbit, "center")):
        (box,) = m.boxes
        x0, y0, x1, y1 = mo.band_rect(band, 1080, 1920)
        assert (box.start_f, box.end_f) == (m.start_f, m.end_f) and box.y == pytest.approx(y0 / 1920, abs=1e-3)
        assert box.h == pytest.approx((y1 - y0) / 1920, abs=1e-3) and box.w > 0.5  # the whole band
    assert icon.start_f == _word_f(tl, 18) and (icon.icon, icon.text) == ("lucide:clock", "ten percent")
    assert mark.start_f == _word_f(tl, 22) and mark.end_f - mark.start_f >= tb.us_to_frame(mo.MIN_US["mark"], FPS)
    assert (mark.mark, mark.color) == ("underline", "#00FF00")  # no colour role: the accent
    assert orbit.items == ORBIT.items and tl.captions.hidden == []  # none of them hides the captions
    # path_trail builds word by word like a stack (an even build, or one reveal word per word) and runs on past its last word
    (trail,) = _tl([TRAIL]).motion
    step = tb.us_to_frame(mo.TRAIL_STAGGER_US, FPS)
    assert trail.reveal_f == [trail.start_f + n * step for n in range(3)]
    assert trail.end_f >= trail.reveal_f[-1] + tb.us_to_frame(mo.TIMING_MS["trail_tail"] * 1000, FPS)
    t2 = _tl([TRAIL.model_copy(update={"reveal_words": [11, 12, 13]})])
    assert t2.motion[0].reveal_f == [_word_f(t2, w) for w in (11, 12, 13)]
    # a ring around the face paints in the face zone: the upper and center bands and the head between them
    (face,) = _tl([ORBIT.model_copy(update={"style": "face", "text": ""})]).motion
    zx0, zy0, zx1, zy1 = mo.face_zone(1080, 1920)
    assert (face.boxes[0].y, face.boxes[0].y + face.boxes[0].h) == pytest.approx((zy0 / 1920, zy1 / 1920), abs=1e-3)
    (burst,) = _tl([BURST]).motion
    assert (burst.count, burst.icon, burst.text) == (8, "🎉", "ten")


def test_a_mark_on_a_stack_word_is_drawn_by_the_stack():
    tl = _tl([STACK, ON_STACK])
    (stack,) = tl.motion  # no event of its own: the stack draws it
    (mk,) = stack.marks
    assert (mk.id, mk.word, mk.mark, mk.color) == ("k2", 1, "circle", mo.PROBLEM)  # "trick" is the stack's second word
    assert mk.at_f == _word_f(tl, 9) and stack.start_f <= mk.at_f < stack.end_f
    assert not errors(validate_motion(_finish(motion=[STACK, ON_STACK]), _story(), WORDS))  # it shares the stack's band by design
    # a word that is not on the stack, or another band: the mark shows its own text in its band
    own = ON_STACK.model_copy(update={"band": MotionBand.lower})
    assert [m.kind for m in _tl([STACK, own]).motion] == ["kinetic_stack", "mark"] and _tl([STACK, own]).motion[0].marks == []
    assert _tl([ON_STACK]).motion[0].kind == "mark"  # no stack: its own text
    # the mark's scratch cue sounds from its own word
    cues = {c.id: c for c in _cues(_cued([STACK, ON_STACK]))}
    assert any(c.at_f == mk.at_f and "scratch" in c.asset for c in cues.values())
    # stack marks are left out of the JSON when there are none: part A timelines with motion are unchanged
    assert '"marks"' not in _tl([STACK]).model_dump_json() and '"marks"' in tl.model_dump_json()


def test_icons_reach_the_props_as_data_uris():
    props = _props(_tl([ICON, ORBIT]))
    icon, orbit = props["motion"]
    assert icon["uri"].startswith("data:image/svg+xml;base64,") and len(orbit["uris"]) == 3
    import base64

    assert b"#FFFFFF" in base64.b64decode(icon["uri"].split(",", 1)[1])  # a line icon in white
    (burst,) = _props(_tl([BURST.model_copy(update={"icon": "lucide:star"})]))["motion"]
    assert b"#00FF00" in base64.b64decode(burst["uri"].split(",", 1)[1])  # a burst's icons in the accent
    assert mo.icon_uri("🎉") and mo.icon_uri("noto:fire") and mo.icon_uri("ph:rocket-launch") and mo.icon_uri("lucide:nope") is None
    assert "uri" not in _props(_tl([STACK]))["motion"][0]  # other kinds carry none


# ------------------------------------------------------------------ sound from motion


def _synth_idx(moods=("reflective", "energetic"), refused=()):
    """IDX with a fake synthesised palette (so the tests don't depend on `reel assets synth` having run here): two
    variants per role and mood, five notes listed high to low (the palette sorts them by pitch), peaks at 0 ms."""
    from dataclasses import replace

    from reel.sfx_synth import ROLES

    sfx = {k: v for k, v in IDX.sfx.items() if not v.get("mood")}
    for mood in moods:
        for role in ROLES:
            pitches = [1174.66, 987.77, 880.0, 783.99, 659.26] if role == "note" else [0, 0]
            for n, hz in enumerate(pitches):
                i = f"syn_{mood}_{role}_{n}"
                sfx[i] = {"id": i, "file": f"/x/{i}.wav", "duration_ms": 300, "peak_ms": 0, "mood": mood, "role": role, "license": "owned",
                          **({"pitch_hz": hz} if hz else {})}
    return replace(IDX, sfx=sfx, refused={r: [("refused", "test")] for r in refused})


def _cued(motion, idx=None, **kw):
    fin = dict(sfx=[]) | {k: v for k, v in kw.items() if k != "sound_mood"}
    return compile_timeline(_story(), _finish(motion=list(motion), **fin), WORDS, CLIPS, FPS, idx or _synth_idx(), sound_mood=kw.get("sound_mood"))


def _cues(tl):
    return [a for a in tl.audio if a.id.startswith("cue_")]


def test_the_kit_and_the_engine_share_one_cue_table():
    import re
    from pathlib import Path

    from reel.sfx_synth import ROLES

    src = (Path(config.REPO_ROOT) / "renderer" / "src" / "kit" / "cues.ts").read_text()
    lit = re.search(r"export const KIT = (\{.*?\}) as const;", src, re.S).group(1)
    assert json.loads(lit) == mo.cues_json()
    from reel import scene_kit

    # every drawn kind makes a sound, and so does every designed scene kind (coverage-first)
    assert set(mo.CUES) == (set(mo.KINDS) - mo.CAPTION_KINDS) | set(scene_kit.KINDS)
    assert {r for v in mo.CUES.values() for r, _a, _ms in v} <= set(ROLES) and set(mo.CUE_GAIN_DB) == set(ROLES)
    assert {a for v in mo.CUES.values() for _r, a, _ms in v} <= {"start", "reveal", "last_reveal", "dock"}


def test_motion_cues_land_on_the_kit_frames_and_notes_rise_through_a_list():
    tl = _cued([STACK, TILES])
    stack, tiles = tl.motion
    cues = _cues(tl)
    assert all(c.role == "sfx" and tl.assets[c.asset].kind.value == "sfx" and tl.assets[c.asset].license == "owned" for c in cues)
    at = {c.id: (c.at_f, c.asset) for c in cues}
    ms = lambda v: tb.us_to_frame(v * 1000, FPS)  # noqa: E731
    assert at["cue_m1_0"] == (stack.reveal_f[-1], "syn_reflective_land_0")  # the key word slams in
    notes = [at[c][1] for c in sorted(at) if at[c][1].startswith("syn_reflective_note")]
    assert notes == ["syn_reflective_note_4", "syn_reflective_note_3", "syn_reflective_note_2"]  # 659 → 784 → 880 Hz: rising
    assert sorted(f for f, a in at.values() if "note" in a) == tiles.reveal_f
    assert sorted(f for f, a in at.values() if "whoosh" in a) == [d + ms(200) for d in tiles.dock_f]
    whooshes = [a for f, a in sorted(at.values()) if "whoosh" in a]
    assert whooshes == ["syn_reflective_whoosh_0", "syn_reflective_whoosh_1", "syn_reflective_whoosh_0"]  # variants in turn
    assert [c.gain_db for c in cues if "land" in c.asset] == [mo.CUE_GAIN_DB["land"]]
    # the style's mood picks the palette; no palette on this machine (or no motion): no cues
    assert {c.asset.split("_")[1] for c in _cues(_cued([STACK, TILES], sound_mood="energetic"))} == {"energetic"}
    assert _cues(_cued([STACK, TILES], idx=_synth_idx(moods=("energetic",)))) == []  # default reflective, not installed
    assert _cues(_cued([])) == [] and _cued([]).audio == _cued([], idx=IDX).audio
    # the licence gate's refusals hold for cues
    assert "syn_reflective_land_0" not in {c.asset for c in _cues(_cued([STACK], idx=_synth_idx(refused=["syn_reflective_land_0"])))}


def test_a_cue_near_an_editor_sfx_is_dropped():
    from reel.schemas.plan import SfxAnchor, SfxCue

    base = _cued([TILES])
    second = base.motion[0].reveal_f[1]
    word = 23  # the second tile's reveal word: the Editor put a sound on it
    sfx = [SfxCue(id="s01", sfx="whoosh_01", anchor=SfxAnchor.word, item="k02", word=word, gain_db=-12, reason="r")]
    tl = _cued([TILES], sfx=sfx)
    notes = sorted(a.at_f for a in _cues(tl) if "note" in a.asset)
    assert second not in notes and len(notes) == 2 and any(a.id == "s01" for a in tl.audio)
    assert len(_cues(tl)) == len(_cues(base)) - 1
    # the rule is anchor to anchor, CUE_CLASH_F frames either side: further away, both sound
    from reel.compile import motion_cues

    ev = base.motion[0]
    pal = _synth_idx().sfx
    for gap, kept in ((mo.CUE_CLASH_F, False), (mo.CUE_CLASH_F + 1, True)):
        out = motion_cues([ev], pal, "reflective", [ev.reveal_f[0] + gap], FPS, base.duration_f)
        assert (ev.reveal_f[0] in [f for _i, _a, f, _g in out]) is kept
    # two cues of the motion track that close: the later one is dropped
    a = ev.model_copy(update={"id": "a"})
    b = ev.model_copy(update={"id": "b", "reveal_f": [f + 2 for f in ev.reveal_f], "dock_f": [f + 2 for f in ev.dock_f]})
    out = motion_cues([a, b], pal, "reflective", [], FPS, base.duration_f)
    assert not any(c.startswith("cue_b_") for c, *_ in out)


def test_the_house_style_sound_mood_reaches_compile_and_its_hash(tmp_path, monkeypatch):
    from reel.runner import StageContext
    from reel.stages import edit
    from reel.workspace import Workspace

    with pytest.raises(ValueError):
        styles.Style(name="x", sound_mood="loud")
    assert "sound_mood" not in styles.LOCKABLE  # the engine places the cues: nothing in a plan can depart from it
    monkeypatch.setenv("REEL_CONFIG_DIR", str(tmp_path / "cfg"))
    ws = Workspace.create(tmp_path / "ws")
    brief = tmp_path / "brief.json"
    brief.write_text(json.dumps({"project": "p"}))
    ctx = StageContext(ws=ws, options={"brief": str(brief)})
    plain = edit._compile_hash(ctx)
    assert edit._sound_mood_key(ctx) == {}  # no style: no key, old hashes unchanged
    styles.save(styles.Style(name="moody", sound_mood="energetic"))
    styles.save(styles.Style(name="quiet"))
    brief.write_text(json.dumps({"project": "p", "style": "quiet"}))
    assert edit._compile_hash(ctx) == plain  # a style without a mood: unchanged
    brief.write_text(json.dumps({"project": "p", "style": "moody"}))
    assert edit._sound_mood_key(ctx) == {"sound_mood": "energetic"} and edit._compile_hash(ctx) != plain


# ------------------------------------------------------------------ rediff, props, preview


def test_a_motion_only_change_marks_its_span_not_nothing():
    """The stale-overlay bug: rediff compared only the lists it knew, so a motion-only change returned [] and the old
    overlay.mov was kept."""
    old, new = _props(_tl()), _props(_tl([STACK]))
    assert "motion" in new and new["captions"]["hidden"]
    m = new["motion"][0]
    ranges = changed_ranges(old, new)
    assert ranges and any(a <= m["start_f"] and m["end_f"] <= b for a, b in ranges)
    assert changed_elements(old, new) and changed_ranges(new, new) == []
    # moving the stack only marks the old and the new span
    moved = _props(_tl([STACK.model_copy(update={"from_word": 12, "to_word": 13})]))
    assert changed_ranges(new, moved)


def test_hidden_windows_are_part_of_the_caption_comparison():
    from test_rediff import _props as rediff_props

    p = rediff_props()
    p["motion"] = [{"id": "m1", "kind": "kinetic_stack", "start_f": 300, "end_f": 340}]
    p["captions"]["hidden"] = [[300, 340]]
    q = json.loads(json.dumps(p))
    q["captions"]["hidden"] = [[300, 340], [700, 720]]  # only a hide window added (no motion element changed)
    assert changed_ranges(p, q) == [(700 - 12, 720 + 12)]
    assert changed_elements(p, q) == [(700, 720)]
    assert "hidden" not in json.dumps(rediff_props())  # props without one compare as before


def test_preview_trim_cuts_motion_and_hidden_windows():
    tl = _tl([STACK, TILES])
    n = tl.captions.hidden[0][1] - 3  # inside the stack's caption-hide window
    t = preview.trim(tl, n)
    assert all(m.start_f < n and m.end_f <= n for m in t.motion) and [m.id for m in t.motion] == [m.id for m in tl.motion if m.start_f < n]
    assert all(b.end_f <= n for m in t.motion for b in m.boxes)
    assert t.captions.hidden == [[tl.captions.hidden[0][0], n]]


# ------------------------------------------------------------------ story edits


def test_reorder_keeps_a_group_only_while_its_lines_still_run_in_order():
    story, fin = _story(), _finish(motion=MOTION)
    _s, kept, meta = story_edit.reorder(story, fin, ["k01", "k02", "k03"])
    assert [m.id for m in kept.motion] == ["m1", "m2", "m3"] and "motion" not in meta["removed"]
    _s, f2, meta = story_edit.reorder(story, fin, ["k02", "k01", "k03"])  # the group's lines swapped: the list no longer reads
    assert [m.id for m in f2.motion] == ["m1", "m3"] and meta["removed"]["motion"] == 1
    _s, f3, meta = story_edit.reorder(story, fin, ["k01", "k03"])  # its last line dropped
    assert [m.id for m in f3.motion] == ["m1"] and meta["removed"]["motion"] == 2


def test_cut_words_rebinds_motion_to_the_parts_and_drops_what_lost_a_word():
    story, fin = _story(), _finish(motion=MOTION)
    # remove word 9 ("trick") from k01 → k01 = 7–8, k01b = 10–13: the stack (8–9) loses its last word; the group now starts in k01b
    s2, f2, meta = story_edit.cut_words(story, fin, "k01", [[9, 9]], WORDS)
    by = {m.id: m for m in f2.motion}
    assert "m1" not in by and meta["removed"]["motion"] == 1
    assert (by["m2"].item, by["m2"].to_item) == ("k01b", "k02")
    # a single-line element whose words land in two parts becomes a group across them
    stack = STACK.model_copy(update={"from_word": 8, "to_word": 11})
    s3, f3, _meta = story_edit.cut_words(story, _finish(motion=[stack]), "k01", [[9, 9]], WORDS)
    assert (f3.motion[0].item, f3.motion[0].to_item) == ("k01", "k01b")
    assert not errors(validate_motion(f3, s3, WORDS))
    # a reveal word cut away drops the list
    _s, f4, meta = story_edit.cut_words(story, fin, "k02", [[23, 23]], WORDS)
    assert "m2" not in {m.id for m in f4.motion} and meta["removed"]["motion"] == 1


# ------------------------------------------------------------------ the validator


def _codes(motion, **kw):
    return {i.code for i in validate_finish(_finish(motion=motion, **kw), _story(), WORDS, IDX)}


def test_a_good_motion_track_validates():
    issues = validate_finish(_finish(motion=MOTION), _story(), WORDS, IDX)
    assert not errors(issues), issues


@pytest.mark.parametrize("motion", [[ICON, MARK, ORBIT], [ICON, MARK, BURST.model_copy(update={"band": MotionBand.lower, "from_word": 25, "to_word": 26})],
                                    [STACK, ON_STACK, TRAIL], [ORBIT.model_copy(update={"style": "face", "text": ""})]])
def test_part_b_kinds_validate(motion):
    issues = validate_finish(_finish(motion=motion), _story(), WORDS, IDX)
    assert not errors(issues), issues


@pytest.mark.parametrize("motion, code", [
    ([STACK, STACK.model_copy(update={"band": MotionBand.lower, "from_word": 12, "to_word": 13})], "duplicate_id"),
    ([_m("x", "kinetic_stack", "k09", 8, 9, text="A")], "unknown_item"),
    ([STACK.model_copy(update={"from_word": 20, "to_word": 21})], "word_outside_item"),
    ([TILES.model_copy(update={"item": "k02", "to_item": "k01", "from_word": 18, "to_word": 12})], "motion_to_item_order"),
    ([STACK.model_copy(update={"from_word": 9, "to_word": 8})], "reversed_range"),
    ([STACK.model_copy(update={"text": "far too many words here"})], "motion_text"),
    ([TILES.model_copy(update={"items": ["a", "b", "c", "d", "e", "f"], "reveal_words": [11, 12, 13, 19, 23, 26]})], "motion_items"),
    ([TILES.model_copy(update={"reveal_words": [11, 23]})], "reveal_count"),
    ([TILES.model_copy(update={"reveal_words": [11, 26, 23]})], "reveal_order"),
    ([TILES.model_copy(update={"reveal_words": [11, 23, 30]})], "reveal_outside_span"),
    ([TILES, _m("m9", "number_tiles", "k02", 19, 27, band=MotionBand.center, items=["a", "b"], reveal_words=[19, 24])], "motion_tracker_overlap"),
    ([STACK, STACK.model_copy(update={"id": "m8", "from_word": 9, "to_word": 10})], "motion_band_clash"),
    ([_m("r1", "burst", "k02", 19, 19, count=8, band=MotionBand.upper), _m("r2", "orbit_ring", "k02", 26, 27, band=MotionBand.center)], "motion_too_often"),
    ([STACK.model_copy(update={"band": MotionBand.behind_head})], "motion_band_unavailable"),
    ([TILES.model_copy(update={"band": MotionBand.upper})], "motion_band"),
    ([STACK.model_copy(update={"style": "wobble"})], "bad_style"),
    ([ICON.model_copy(update={"icon": "lucide:no-such-icon"})], "unknown_icon"),
    ([ICON.model_copy(update={"icon": "fontawesome:clock"})], "unknown_icon"),
    ([ICON.model_copy(update={"icon": ""})], "motion_needs_icon"),
    ([ICON.model_copy(update={"text": "four words of label"})], "motion_text"),
    ([MARK.model_copy(update={"text": ""})], "motion_text"),
    ([MARK.model_copy(update={"mark": "scribble"})], "bad_mark"),
    ([ORBIT.model_copy(update={"items": ["lucide:clock"] * 7})], "motion_items"),
    ([ORBIT.model_copy(update={"items": ["lucide:clock", "nope:x"]})], "unknown_icon"),
    ([ORBIT.model_copy(update={"text": ""})], "motion_text"),
    ([ORBIT.model_copy(update={"icon": "lucide:clock"})], "orbit_icon_field"),
    ([ORBIT.model_copy(update={"items": [], "count": 20})], "out_of_range"),
    ([ORBIT.model_copy(update={"style": "face"})], "motion_text"),
    ([ORBIT.model_copy(update={"style": "face", "text": "", "band": MotionBand.lower})], "motion_band"),
    ([ORBIT.model_copy(update={"style": "spin"})], "bad_style"),
    ([TRAIL.model_copy(update={"reveal_words": [11, 12]})], "reveal_count"),
    ([TRAIL.model_copy(update={"text": "one two three four five"})], "motion_text"),
    ([BURST.model_copy(update={"count": 2})], "out_of_range"),
    ([BURST.model_copy(update={"icon": "lucide:nope"})], "unknown_icon"),
    ([BURST.model_copy(update={"text": "three centre words"})], "motion_text"),
    ([TRAIL, ORBIT], "motion_too_often"),  # path_trail is a designed accent too
    ([STACK, MARK.model_copy(update={"item": "k01", "from_word": 9, "to_word": 9, "text": "money", "band": MotionBand.center})], "motion_band_clash"),
    ([SWAP.model_copy(update={"face": "comic"})], "bad_face"),
    ([SWAP.model_copy(update={"to_word": 21})], "keyword_swap_one_word"),
    ([SWAP.model_copy(update={"color_role": "loud"})], "bad_color_role"),
    ([TILES.model_copy(update={"hide_caption": True})], "motion_hides_captions"),
    ([_m("m7", "kinetic_stack", "k02", 19, 20, text="20 PERCENT", band=MotionBand.center, hide_caption=True)], "number_mismatch"),
])
def test_validator_rejects(motion, code):
    assert code in _codes(motion)


def test_motion_stays_out_of_the_hook_title_band_and_top_band_graphics():
    upper = STACK.model_copy(update={"band": MotionBand.upper})
    titled = dict(hook_title=HookTitle(text="One money trick", style="card", reason="r"))
    assert "motion_under_title" in _codes([upper], **titled)
    assert "motion_under_title" not in _codes([STACK], **titled)  # the center band is free under a card title
    assert "motion_under_title" in _codes([TILES], **titled)  # the tracker docks into the top band during k01
    late = _m("m5", "kinetic_stack", "k02", 19, 20, text="TEN PERCENT", band=MotionBand.upper, hide_caption=True)
    assert "motion_graphic_clash" in _codes([late], graphics=[_g("g1", "keyword_card", 19, 21, item="k02", text="ten percent", style="pill")])
    assert "motion_graphic_clash" not in _codes([late])
    centre = _g("g2", "counter", 8, 9, text="{n} trick", value=1, position="center")  # a centred graphic owns the center band
    assert "motion_graphic_clash" in _codes([STACK], graphics=[centre])
    assert "motion_graphic_clash" not in _codes([STACK.model_copy(update={"band": MotionBand.lower})], graphics=[centre])


def test_motion_text_with_an_unconfirmed_name_is_refused():
    words = WORDS.model_copy(deep=True)
    words.words[9] = words.words[9].model_copy(update={"text": "Dioma", "original_text": "Dioma", "vocab_suspect": True})
    fin = _finish(motion=[STACK.model_copy(update={"text": "ONE DIOMA"})])
    assert "motion_unconfirmed_name" in {i.code for i in validate_finish(fin, _story(), words, IDX)}
    # the proof list says which motion element shows the word, so the owner knows a fix needs the Editor too
    tl = compile_timeline(_story(), fin, words, CLIPS, FPS, IDX)
    entry = next(p for p in proof_list(tl, _story(), words) if p["i"] == 9)
    assert entry["motion"] == ["m1"]


def test_a_keyword_swap_under_a_stack_that_hides_the_captions_is_a_warning():
    swap = SWAP.model_copy(update={"item": "k01", "from_word": 9, "to_word": 9})  # "trick", under the stack (8–9)
    issues = validate_finish(_finish(motion=[STACK, swap]), _story(), WORDS, IDX)
    assert [i.severity for i in issues if i.code == "keyword_swap_hidden"] == ["warning"]
    shown = validate_finish(_finish(motion=[STACK.model_copy(update={"hide_caption": False}), swap]), _story(), WORDS, IDX)
    assert "keyword_swap_hidden" not in {i.code for i in shown}


def test_kinetic_stack_without_hide_caption_is_a_warning():
    issues = validate_finish(_finish(motion=[STACK.model_copy(update={"hide_caption": False})]), _story(), WORDS, IDX)
    assert [i.severity for i in issues if i.code == "motion_caption_repeat"] == ["warning"]


def test_house_style_allow_list_covers_motion_kinds():
    st = styles.Style(name="list-tips", graphic_kinds=["keyword_card", "number_tiles"], graphic_styles={"number_tiles": "tracker"},
                      locked=["graphic_kinds"])
    found = {(i.code, i.path) for i in validate_style(_finish(motion=MOTION), st)}
    assert ("style_locked", "motion[0].kind") in found and ("style_locked", "motion[2].kind") in found  # stack, swap not allowed
    assert ("style_departure", "motion[1].style") in found  # tiles in the style's own style
    with pytest.raises(ValueError):
        styles.Style(name="x", graphic_kinds=["spinner"])


def test_finish_pack_describes_each_drawn_kind():
    import inspect

    src = inspect.getsource(decide.finish_pack)
    for kind in sorted(mo.DRAWN):
        assert sum(f"`{kind}`" in ln for ln in src.splitlines()) == 1, kind
    assert "`motion`" in src and "not available yet" not in src and "designed accent" in src


# ------------------------------------------------------------------ QA


def test_qa_mask_covers_motion_boxes_and_skips_hidden_caption_frames():
    tl = _tl([STACK])
    (stack,) = tl.motion
    f = stack.start_f + 5
    h, w = 192, 108
    m = qa.non_caption_mask(tl, f, (h, w), [], overlay.SAFE)
    assert m is None  # the stack hides the captions: nothing there to judge as captions
    assert any(a <= f < b for a, b in qa.skip_windows(tl))
    assert all(not any(a <= s < b for a, b in tl.captions.hidden) for s, _op in qa.page_samples(tl)
               if any(not any(a <= x < b for a, b in tl.captions.hidden) for x in range(s, s + 1)))
    tl = _tl([TILES])
    (tiles,) = tl.motion
    f2 = tiles.reveal_f[0] + 3  # a tile in the lower band, captions shown
    m2 = qa.non_caption_mask(tl, f2, (h, w), [], overlay.SAFE)
    box = next(b for b in tiles.boxes if b.start_f <= f2 < b.end_f)
    cy, cx = int((box.y + box.h / 2) * h), int((box.x + box.w / 2) * w)
    assert m2[cy, cx] and not m2[int(0.05 * h), cx]
    f3 = tiles.dock_f[-1] + 30  # the tracker in the upper band
    m3 = qa.non_caption_mask(tl, f3, (h, w), [], overlay.SAFE)
    up = mo.band_rect("upper", 1080, 1920)
    assert m3[int((up[1] + up[3]) / 2 / 1920 * h), w // 2]


def test_reading_speed_reads_motion_text_and_not_hidden_captions():
    base = _tl()
    tl = base.model_copy(deep=True)
    tl.captions.hidden = [[0, tl.duration_f]]
    assert qa.shown_text([(0, 10, 20)], tl) == []  # every caption hidden: nothing to read
    tl.motion = [MotionEvent(id="m1", kind="kinetic_stack", start_f=0, end_f=30, band="lower", text="ONE TRICK",
                             boxes=[MotionBox(start_f=0, end_f=30, x=0, y=0.7, w=1, h=0.1)])]
    assert qa.shown_text([(0, 10, 20)], tl) == [(0, 30, 9)]
    tl.captions.hidden = [[5, 10]]
    assert qa.shown_text([(0, 20, 20)], tl)[:2] == [(0, 5, 5.0), (10, 20, 10.0)]
    assert qa.reading_speed(tl).measured["max_cps"] > 0
