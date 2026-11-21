"""Coverage-first (docs/product/coverage-first.md): the picture-coverage metric, designed full-screen scenes on the picture
track, the picture decision per line, the validator's coverage rules, the QA gate and the creative critic. The first test
pins that a plan without scenes or coverage compiles and renders exactly as on 0068ea8 (motion track, b-roll, transitions)."""

import hashlib
import json
from pathlib import Path

import pytest

from reel import coverage, render, scene_kit
from reel.compile import _digest, compile_timeline
from reel.schemas.plan import Broll, Coverage, CoverageSource, Motion, MotionBand, MotionKind, Scene, SceneKind, Transition, TransitionType
from reel.schemas.timeline import FFMPEG_FIELDS, REMOTION_FIELDS, part
from reel.validate import errors, validate_finish

from test_motion import STACK, TILES
from test_plan_compile import CLIPS, FPS, IDX, WORDS, _finish, _story

IDX.broll["br_city"] = {"id": "br_city", "file": "broll/city.mp4", "duration_ms": 8000}
ROOT = Path("/fx-root")
BY = WORDS.by_index()


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def _scene(id_="s1", kind="type_scene", item="k02", a=21, b=27, text="separate account", items=None, reveal=None, value=0.0, style="dark", to_item=""):
    return Scene(id=id_, kind=SceneKind(kind), item=item, to_item=to_item, from_word=a, to_word=b, text=text, items=items or [],
                 reveal_words=reveal or [], value=value, style=style, color_role="answer", reason="r")


def _codes(issues):
    return [i.code for i in issues]


# ------------------------------------------------------------------ byte-identical without scenes


# Pinned on 0068ea8 (engine/integration + mk-p0-fixes, before coverage-first): a P0 plan with motion, b-roll and a
# transition. A plan without scenes or coverage must compile, digest and render exactly as before.
# Re-pinned on engine/polish, deliberately:
# - "graph" (was "d6373f63815c879e"): its full-frame b-roll now uses the exact cutaway overlay (render.cutaway_overlay(exact=True));
# - "timeline", "remotion", "props" (were "28ba88f00da0cee7", "f03462c9501d8089", "6d9023ee7f9c15b9"): only captions.hidden
#   moved. STACK ('ONE TRICK') hid the captions over its whole 1.2 s, into 'to save'; now only over the words it shows
#   (compile.shown_windows). With shown_windows forced back to [start, end) the old three hashes come back.
PINNED_0068EA8 = {"timeline": "1844a5ca4c463230", "digest": "88ff08bf02354ff1", "plan_json": "bfdb9ed9a74c741a", "ffmpeg": "286645435a08bd93",
                  "graph": "50b272e65895ff67", "remotion": "3b8e3baeca9fff1a", "props": "36937bd3cd90c5f7"}


def test_a_plan_without_coverage_renders_byte_identical(monkeypatch):
    from reel import overlay

    monkeypatch.setattr(render, "source_size", lambda p: (1920, 1080))
    fin = _finish(motion=[STACK, TILES], transitions=[Transition(id="t1", after_item="k01", type=TransitionType.whip, frames=8, reason="r")],
                  broll=[Broll(id="b1", asset="br_city", item="k02", from_word=19, to_word=21, mode="full", reason="r")])
    tl = compile_timeline(_story(), fin, WORDS, CLIPS, FPS, IDX)
    props = overlay.build_props(tl.model_copy(update={"video": [], "audio": []}), None, None)
    got = {"timeline": _h(tl.model_dump_json()), "digest": _digest(fin), "plan_json": _h(fin.model_dump_json()),
           "ffmpeg": _h(json.dumps(part(tl, FFMPEG_FIELDS), sort_keys=True)),
           "graph": _h(json.dumps(render.build_command(tl, ROOT, ROOT / "o.mov")[1:])),
           "remotion": _h(json.dumps(part(tl, REMOTION_FIELDS), sort_keys=True)), "props": _h(json.dumps(props, sort_keys=True))}
    assert got == PINNED_0068EA8
    assert "scenes" not in fin.model_dump(mode="json") and "coverage" not in fin.model_dump(mode="json")
    assert "designed" not in tl.model_dump(mode="json")


# ------------------------------------------------------------------ the metric


# The V1 talking-head tracks of three decoded reference reels (~/Downloads/reel-decode-*/decoded_timeline.json)
REFS = {
    "cyberrshavkat": (22.12, [[0.0, 2.46], [2.46, 3.0], [9.22, 11.55], [15.14, 16.02], [19.65, 22.12]], 0.39, 3.0),
    "fardinpathan": (41.47, [[0.0, 2.27], [3.73, 5.03], [7.93, 11.3], [37.13, 41.47]], 0.27, 4.34),
    "marcel_grauu": (37.64, [[0.0, 3.83], [32.63, 35.67]], 0.18, 3.83),
}


@pytest.mark.parametrize("name", sorted(REFS))
def test_reference_coverage_reproduces_the_decoded_shares(name):
    dur, v1, share, longest = REFS[name]
    r = coverage.ref_coverage({"format": {"duration_s": dur}, "tracks": {"V1_talking_head": v1}, "pace": {"cuts_per_min": 20.0}})
    assert r["speaker_share"] == pytest.approx(share, abs=0.006)
    assert r["longest_talking_head_s"] == pytest.approx(longest, abs=0.01)
    assert sum(v["s"] for v in r["non_speaker"].values()) == pytest.approx(dur - r["speaker_s"], abs=0.02)


def test_the_reference_table_in_knowledge_matches_the_metric():
    from reel import config

    table = json.loads((config.KNOWLEDGE_DIR / "coverage_refs.json").read_text())["references"]
    for name, (_dur, _v1, share, longest) in REFS.items():
        assert table[name]["speaker_share"] == pytest.approx(share, abs=0.006)
        assert table[name]["longest_talking_head_s"] == pytest.approx(longest, abs=0.01)


def test_picture_coverage_counts_speaker_frames_stretches_and_cuts():
    plain = compile_timeline(_story(), _finish(), WORDS, CLIPS, FPS, IDX)
    c0 = coverage.picture_coverage(plain)
    assert c0["speaker_share"] == 1.0 and c0["longest_talking_head_s"] == c0["duration_s"] and c0["non_speaker"] == {}
    base = [v for v in plain.video if v.id.startswith("v_")]
    assert c0["cuts"] == len(base) - 1 - len(render.continuous_joins(base))  # base cuts; a seamless join is no cut
    tl = compile_timeline(_story(), _finish(scenes=[_scene()]), WORDS, CLIPS, FPS, IDX)
    c = coverage.picture_coverage(tl)
    sc = next(v for v in tl.video if v.id == "sc_s1")
    assert c["non_speaker"]["scene"]["count"] == 1 and c["scene_kinds"] == {"type_scene": 1}
    assert c["speaker_share"] == pytest.approx(1 - sc.dur_f / tl.duration_f, abs=0.002)
    assert c["longest_talking_head_s"] < c0["longest_talking_head_s"]
    assert len(c["talking_head"]) == 2  # the scene splits the speaker into two stretches
    base_cuts = {v.at_f for v in tl.video if v.id.startswith("v_") and v.at_f > 0}
    hidden = [k for k in base_cuts if sc.at_f < k < sc.at_f + sc.dur_f]
    shared = [k for k in (sc.at_f, sc.at_f + sc.dur_f) if k in base_cuts]  # a scene edge on a base cut is one cut, not two
    assert c["cuts"] == c0["cuts"] - len(hidden) + 2 - len(shared)  # in and out of the scene; base cuts under it are not seen


def test_a_blurred_backdrop_counts_as_away_but_a_pip_does_not():
    tl = compile_timeline(_story(), _finish(broll=[Broll(id="b1", asset="br_city", item="k02", from_word=19, to_word=21, mode="pip", reason="r")]),
                          WORDS, CLIPS, FPS, IDX)
    assert coverage.picture_coverage(tl)["speaker_share"] == 1.0
    from reel.schemas.timeline import BackdropEvent

    tl2 = tl.model_copy(update={"backdrops": [BackdropEvent(id="m1", start_f=10, end_f=40, mode="blur_dim", ramp_f=8)]})
    c = coverage.picture_coverage(tl2)
    assert c["non_speaker"]["backdrop_card"]["count"] == 1 and c["speaker_share"] < 1.0
    tl3 = tl.model_copy(update={"backdrops": [BackdropEvent(id="m1", start_f=10, end_f=40, mode="dim", ramp_f=8)]})
    assert coverage.picture_coverage(tl3)["speaker_share"] == 1.0  # dimmed, still the speaker


# ------------------------------------------------------------------ compile: a picture clip, hidden captions, a hashed file


def test_a_scene_compiles_to_a_picture_clip_with_its_words_and_hidden_captions():
    tl = compile_timeline(_story(), _finish(scenes=[_scene()]), WORDS, CLIPS, FPS, IDX)
    ev = tl.designed[0]
    clip = next(v for v in tl.video if v.id == "sc_s1")
    assert (clip.at_f, clip.at_f + clip.dur_f) == (ev.start_f, ev.end_f) and clip.asset == "scene_s1"
    asset = tl.assets["scene_s1"]
    assert asset.uri.startswith("render/scenes/") and asset.uri.endswith(".mov") and asset.license.startswith("owned")
    assert [ev.start_f, ev.end_f] in tl.captions.hidden or any(a <= ev.start_f and ev.end_f <= b for a, b in tl.captions.hidden)
    said = [BY[i].text for i in range(21, 28)]
    assert [w.text for w in ev.words] == said
    assert [w.text for w in ev.words if w.key] == ["separate", "account"]
    assert ev.reveal_f == [w.f for w in ev.words if w.key] and all(0 <= w.f < ev.end_f - ev.start_f for w in ev.words)
    assert "designed" in part(tl, FFMPEG_FIELDS)


def test_a_changed_scene_gets_a_new_file_and_the_others_keep_theirs():
    two = [_scene(), _scene("s2", "quote_scene", "k03", 0, 4, "today")]
    a = compile_timeline(_story(), _finish(scenes=two), WORDS, CLIPS, FPS, IDX)
    b = compile_timeline(_story(), _finish(scenes=[two[0].model_copy(update={"text": "account"}), two[1]]), WORDS, CLIPS, FPS, IDX)
    assert a.assets["scene_s1"].uri != b.assets["scene_s1"].uri  # changed: a new file, so the base render's input changes
    assert a.assets["scene_s2"].uri == b.assets["scene_s2"].uri  # untouched: a cache hit
    assert part(a, FFMPEG_FIELDS) != part(b, FFMPEG_FIELDS)


def test_an_accent_adapted_after_compile_renames_the_scene_file():
    from reel.compile import recolor_accent

    tl = compile_timeline(_story(), _finish(scenes=[_scene()]), WORDS, CLIPS, FPS, IDX)
    old = tl.designed[0].accent
    new = recolor_accent(tl, old, "#33CCFF")
    assert new.designed[0].accent == "#33CCFF" and new.assets["scene_s1"].uri != tl.assets["scene_s1"].uri


def test_the_base_render_lays_the_scene_over_the_cut_and_never_colour_corrects_it(monkeypatch):
    monkeypatch.setattr(render, "source_size", lambda p: (1080, 1920) if "scenes" in str(p) else (1920, 1080))
    tl = compile_timeline(_story(), _finish(scenes=[_scene()]), WORDS, CLIPS, FPS, IDX)
    args = render.build_command(tl, ROOT, ROOT / "o.mov")
    assert str(ROOT / tl.assets["scene_s1"].uri) in args
    graph = args[args.index("-filter_complex") + 1]
    assert "[brv0]overlay=0:0" in graph
    assert render.unsupported(tl) == []
    from reel.stages import edit

    class _Ctx:  # clip_luts only reads assets through read_frames: a scene must never be measured or corrected
        pass

    seen = []
    monkeypatch.setattr("reel.perception.audio.read_frames", lambda p, **k: seen.append(str(p)) or [__import__("numpy").zeros((90, 160, 3), "uint8")])
    ctx = _Ctx()
    ctx.ws = type("W", (), {"root": ROOT, "path": lambda self, *a: Path("/tmp/x").joinpath(*a)})()
    monkeypatch.setattr("reel.color.write_lut", lambda *a, **k: Path("/tmp/x.cube"))
    edit.clip_luts(ctx, tl)
    assert seen and not any("render/scenes" in s for s in seen)


def test_scenes_cue_through_the_motion_cue_path(monkeypatch):
    from reel import library

    pal = {"energetic": {"whoosh": [{"id": "w1", "lufs_m_max": -20.0}], "land": [{"id": "l1", "lufs_m_max": -20.0}],
                         "note": [{"id": "n1"}], "tick": [{"id": "t1"}], "scratch": [{"id": "x1"}], "sparkle": [{"id": "p1"}]}}
    monkeypatch.setattr(library, "sfx_palettes", lambda sfx: pal)
    for k in ("w1", "l1"):
        IDX.sfx[k] = {"id": k, "file": f"assets/sfx/{k}.wav", "duration_ms": 400, "peak_ms": 50}
    tl = compile_timeline(_story(), _finish(sfx=[], scenes=[_scene()]), WORDS, CLIPS, FPS, IDX, sound_mood="energetic")
    cues = [a for a in tl.audio if a.id.startswith("cue_s1_")]
    assert {a.asset for a in cues} == {"w1", "l1"}  # a whoosh into the scene, a land on its last key word


# ------------------------------------------------------------------ validation


def test_scene_rules():
    story = _story()
    ok = validate_finish(_finish(scenes=[_scene()]), story, WORDS, IDX)
    assert not errors(ok), ok
    bad_key = validate_finish(_finish(scenes=[_scene(text="salary money")]), story, WORDS, IDX)
    assert "scene_key_not_said" in _codes(errors(bad_key))
    hook = validate_finish(_finish(scenes=[_scene(item="k01", a=7, b=10, text="one trick")]), story, WORDS, IDX)
    assert "scene_in_hook" in _codes(errors(hook))
    stat = validate_finish(_finish(scenes=[_scene("s9", "stat_scene", "k02", 19, 24, "{n}%", value=25.0)]), story, WORDS, IDX)
    assert "counter_unspoken" in _codes(errors(stat)) or "number_mismatch" in _codes(errors(stat))
    stat_ok = validate_finish(_finish(scenes=[_scene("s9", "stat_scene", "k02", 19, 24, "{n}%", value=10.0)]), story, WORDS, IDX)
    assert not [i for i in errors(stat_ok) if i.path.startswith("scenes")], stat_ok
    lst = validate_finish(_finish(scenes=[_scene("s3", "list_scene", "k02", 19, 27, "", items=["Ten percent", "Salary day"], reveal=[19])]),
                          story, WORDS, IDX)
    assert "reveal_count" in _codes(errors(lst))
    icon = validate_finish(_finish(scenes=[_scene("s4", "icon_scene", "k02", 19, 27, "account", items=["lucide:not-a-real-icon"], reveal=[24])]),
                           story, WORDS, IDX)
    assert "unknown_icon" in _codes(errors(icon))


def test_nothing_draws_over_a_scene_and_no_transition_at_its_cut():
    story = _story()
    over = Motion(id="m1", kind=MotionKind.kinetic_stack, item="k02", to_item="", from_word=23, to_word=24, band=MotionBand.center, style="",
                  reason="r", text="SEPARATE ACCOUNT", hide_caption=True)
    iss = validate_finish(_finish(scenes=[_scene(a=18)], motion=[over]), story, WORDS, IDX)
    assert "under_scene" in _codes(errors(iss))
    tr = Transition(id="t1", after_item="k01", type=TransitionType.whip, frames=8, reason="r")
    iss = validate_finish(_finish(scenes=[_scene(a=18)], transitions=[tr]), story, WORDS, IDX)
    assert "fx_under_scene" in _codes(errors(iss))
    br = Broll(id="b1", asset="br_city", item="k02", from_word=25, to_word=27, mode="full", reason="r")
    assert "under_scene" in _codes(errors(validate_finish(_finish(scenes=[_scene()], broll=[br]), story, WORDS, IDX)))


def test_three_scenes_of_one_kind_in_a_row_are_refused():
    story = _story()
    three = [_scene("a", "type_scene", "k02", 18, 21, "ten percent"), _scene("b", "type_scene", "k02", 23, 27, "salary day"),
             _scene("c", "type_scene", "k03", 0, 4, "today")]
    assert "scene_repeat" in _codes(errors(validate_finish(_finish(scenes=three), story, WORDS, IDX)))
    mixed = [three[0], three[1], _scene("c", "quote_scene", "k03", 0, 4, "today")]
    assert "scene_repeat" not in _codes(validate_finish(_finish(scenes=mixed), story, WORDS, IDX))


def test_the_coverage_list_names_every_line_and_what_shows_it():
    story = _story()
    good = [Coverage(item="k01", source=CoverageSource.speaker, shown_by=[], reason="hook"),
            Coverage(item="k02", source=CoverageSource.scene, shown_by=["s1"], reason="r"),
            Coverage(item="k03", source=CoverageSource.speaker, shown_by=[], reason="payoff")]
    assert not errors(validate_finish(_finish(scenes=[_scene()], coverage=good), story, WORDS, IDX))
    missing = validate_finish(_finish(scenes=[_scene()], coverage=good[:2]), story, WORDS, IDX)
    assert "coverage_lines" in _codes(errors(missing))
    wrong = [good[0], Coverage(item="k02", source=CoverageSource.broll, shown_by=["s1"], reason="r"), good[2]]
    assert "coverage_shown_by" in _codes(errors(validate_finish(_finish(scenes=[_scene()], coverage=wrong), story, WORDS, IDX)))
    elsewhere = [good[0], good[1].model_copy(update={"item": "k03"}), good[1].model_copy(update={"item": "k02", "source": CoverageSource.speaker, "shown_by": []})]
    assert errors(validate_finish(_finish(scenes=[_scene()], coverage=elsewhere), story, WORDS, IDX))


def _style(**kw):
    from reel.styles import Style

    return Style(name="cov-test", **kw)


def test_plan_issues_name_the_lines_and_words_to_cut_away_from():
    style = _style(max_speaker_share=0.4, max_talking_head_s=2.0, min_cuts_per_min=20)
    tl = compile_timeline(_story(), _finish(), WORDS, CLIPS, FPS, IDX)
    issues = coverage.plan_issues(tl, style, _story(), WORDS)
    codes = _codes(issues)
    assert {"coverage_talking_head", "coverage_speaker_share"} <= set(codes)
    th = next(i for i in issues if i.code == "coverage_talking_head")
    assert "k01 words 7" in th.message and "start the cutaway by about" in th.fix and "'" in th.fix
    assert all(i.severity == "error" for i in issues)
    assert coverage.plan_issues(tl, None, _story(), WORDS) == [] and coverage.plan_issues(tl, _style(), _story(), WORDS) == []


def test_the_last_fix_round_keeps_a_plan_that_only_misses_coverage(tmp_path):
    from reel import decide
    from reel.claude_call import CallResult
    from reel.schemas.plan import FinishPlan
    from reel.validate import Issue
    from reel.workspace import Workspace

    ws = Workspace.create(tmp_path / "p")
    data = _finish().model_dump(mode="json")
    calls = []

    def caller(prompt, schema, **kw):
        calls.append(kw.get("label"))
        return CallResult(data=data, session_id="s", num_turns=1, cost_usd=0.01, usage={}, duration_s=0.1)

    miss = [Issue("coverage_talking_head", "coverage", "too long", "cut away")]
    d = decide.decide(caller, ws, label="finish", prompt="p", model=FinishPlan, persona=decide.FINISH_PERSONA, effort="low",
                      check=lambda fin: list(miss), soft_last=decide.SOFT_LAST)
    assert len(calls) == decide.MAX_RETRIES + 1 and [i.severity for i in d.warnings] == ["warning"]
    log = json.loads(ws.path("log", "validation.jsonl").read_text().splitlines()[-1])
    assert log["attempts"][-1]["softened"] == ["coverage_talking_head"]
    other = miss + [Issue("unknown_item", "scenes[0].item", "no", "fix")]
    with pytest.raises(decide.DecisionError):  # any other error still fails the run
        decide.decide(caller, ws, label="finish2", prompt="p", model=FinishPlan, persona=decide.FINISH_PERSONA, effort="low",
                      check=lambda fin: list(other), soft_last=decide.SOFT_LAST)


# ------------------------------------------------------------------ rendering cache, style, context, QA, critic


def test_scene_files_are_cached_by_props_and_redrawn_by_a_new_renderer(monkeypatch, tmp_path):
    from reel import overlay

    tl = compile_timeline(_story(), _finish(scenes=[_scene()]), WORDS, CLIPS, FPS, IDX)
    drawn = []

    def fake_render(p, out, bundle=None, timeout_s=900):
        drawn.append(p["scene"]["id"])
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(b"mov")
        return 0.1

    monkeypatch.setattr(scene_kit, "render_one", fake_render)
    monkeypatch.setattr(scene_kit, "_bundle", lambda d: d)
    monkeypatch.setattr(overlay, "renderer_fingerprint", lambda: "r1")
    assert scene_kit.ensure(tl, tmp_path)["rendered"] == ["s1"]
    assert scene_kit.ensure(tl, tmp_path)["cached"] == ["s1"] and drawn == ["s1"]
    monkeypatch.setattr(overlay, "renderer_fingerprint", lambda: "r2")  # the kit changed: draw it again
    assert scene_kit.ensure(tl, tmp_path)["rendered"] == ["s1"] and scene_kit.code_key(tl) == {"scene_kit": "r2"}
    assert scene_kit.code_key(compile_timeline(_story(), _finish(), WORDS, CLIPS, FPS, IDX)) == {}


def test_style_coverage_fields_are_validated_not_lockable_and_out_of_the_style_json():
    from reel import styles

    st = styles.load("list-tips")
    assert (st.max_speaker_share, st.max_talking_head_s, st.min_cuts_per_min, st.creative_review) == (0.4, 3.5, 20, True)
    assert not set(styles.COVERAGE) & set(styles.LOCKABLE)
    assert "max_speaker_share" not in styles.pack_md(st)
    with pytest.raises(ValueError):
        _style(max_speaker_share=1.5)
    ce = styles.load("creator-energetic")
    assert coverage.targets(ce) == {"max_speaker_share": 0.45, "max_talking_head_s": 4.5, "min_cuts_per_min": 22}


def test_the_default_finish_context_gets_one_neutral_line():
    from reel.coverage_plan import scene_lines

    assert scene_lines(None) == ["- Scenes and coverage (`scenes`, `coverage`): not used in this style: leave both [] (empty)."]
    assert any("type_scene" in ln for ln in scene_lines(_style(max_speaker_share=0.4)))


def test_the_coverage_gate_warns_against_the_style_targets():
    tl = compile_timeline(_story(), _finish(), WORDS, CLIPS, FPS, IDX)
    g = coverage.gate(tl, _style(max_speaker_share=0.4, max_talking_head_s=3.5))
    assert not g.ok and "speaker share 100%" in g.detail and g.measured["targets"]["max_speaker_share"] == 0.4
    assert coverage.gate(tl, None).ok
    from reel import config

    assert config.QA_GATES["coverage"] == "warn"


def test_the_creative_critic_is_stored_apart_and_never_holds_a_reel():
    from reel import creative_critic, verdict
    from reel.schemas.review import CreativeNote, CreativeReview, Review

    r = CreativeReview(sendable=True, summary="ok", issues=[], strengths=[], creative_summary="close to cyberrshavkat",
                       creative=[CreativeNote(id="c1", aspect="rhythm_variety", at="0:04.0", note="three dark scenes in a row", evidence="sheet 1",
                                              suggestion="alternate light and dark", good=False)])
    plain, creative = creative_critic.split(r)
    assert type(plain) is Review and creative["notes"][0]["aspect"] == "rhythm_variety"
    assert "creative" not in Review.model_fields
    v = verdict.decide_verdict([], plain)
    assert v["status"] == "sendable" and not v["fix_request"]
    assert creative_critic.split(plain) == (plain, None)
    assert any("rhythm_variety" in ln for ln in creative_critic.md(creative))


# ------------------------------------------------------------------ trial fixes (coverage trial, reel 1)


def test_a_list_holds_its_last_point_long_enough_to_read():
    """Trial reel 1: the list ended 0.4 s after 'Meaning' popped and the Reviewer never saw it."""
    from fractions import Fraction

    s = _scene("s3", "list_scene", "k02", 18, 26, "", items=["Ten percent", "Salary day"], reveal=[19, 26])
    tl = compile_timeline(_story(), _finish(scenes=[s]), WORDS, CLIPS, FPS, IDX)
    ev = tl.designed[0]
    assert ev.end_f - (ev.start_f + ev.reveal_f[-1]) >= int(Fraction(9, 10) * FPS)
    nxt = _scene("s4", "type_scene", "k03", 0, 4, "today")  # never into the next cutaway
    tl2 = compile_timeline(_story(), _finish(scenes=[s, nxt]), WORDS, CLIPS, FPS, IDX)
    a, b = tl2.designed
    assert a.end_f <= b.start_f


def test_a_scene_snaps_onto_a_camera_cut_just_before_it():
    """Trial reel 3: the source cut to the host 5 frames before a scene began, so the host flashed before the scene."""
    plain = compile_timeline(_story(), _finish(scenes=[_scene()]), WORDS, CLIPS, FPS, IDX)
    ev = plain.designed[0]
    shot = next(v for v in plain.video if v.id.startswith("v_") and v.at_f < ev.start_f < v.at_f + v.dur_f)
    cut_f = ev.start_f - 5  # a camera change inside the shot, 5 frames before the scene
    cut_us = shot.src_in_us + int((cut_f - shot.at_f) * 1_000_000 / FPS)
    tl = compile_timeline(_story(), _finish(scenes=[_scene()]), WORDS, CLIPS, FPS, IDX, scene_cuts={shot.asset: [cut_us]})
    assert tl.designed[0].start_f == cut_f
    assert compile_timeline(_story(), _finish(scenes=[_scene()]), WORDS, CLIPS, FPS, IDX,
                            scene_cuts={shot.asset: [cut_us - 400_000]}).designed[0].start_f == ev.start_f  # too far back: no snap


def test_a_stack_too_long_for_one_big_line_is_refused_in_coverage_styles():
    """Trial reel 3: a 27-character stack fitted at caption size on the payoff (a Reviewer major). The default style's
    validation is unchanged."""
    from reel.validate import validate_style

    long = STACK.model_copy(update={"text": "LIFESTYLE PULLS THE TRIGGER", "reveal_words": []})
    cov_style = _style(max_speaker_share=0.4)
    assert "motion_text_long" in _codes(errors(validate_style(_finish(motion=[long]), cov_style)))
    assert "motion_text_long" not in _codes(validate_style(_finish(motion=[STACK]), cov_style))
    assert "motion_text_long" not in _codes(validate_finish(_finish(motion=[long]), _story(), WORDS, IDX))  # no style: as before
    assert "motion_text_long" not in _codes(validate_style(_finish(motion=[long]), _style()))


def test_a_plan_kept_with_soft_coverage_misses_stays_cached(tmp_path, monkeypatch):
    """A plan the last fix round accepted with only coverage misses must not fail the cache check and re-buy the finish."""
    from reel import decide
    from reel.stages import edit
    from reel.validate import Issue

    monkeypatch.setattr(edit, "_inputs", lambda ctx: type("I", (), {"words": WORDS, "idx": IDX, "kids": None, "style": None, "brand": None})())
    monkeypatch.setattr(edit.project, "load_json_model", lambda model, path: _story() if model.__name__ == "StoryPlan" else _finish())
    monkeypatch.setattr(edit, "perception_issues", lambda *a: [], raising=False)
    import reel.validate as v

    monkeypatch.setattr(v, "perception_issues", lambda *a: [])
    soft = [Issue("coverage_lines", "coverage", "m", "f")]
    monkeypatch.setattr(edit, "validate_finish", lambda *a, **k: list(soft))
    ctx = type("C", (), {"ws": type("W", (), {"path": lambda self, *a: tmp_path.joinpath(*a)})()})()
    assert edit._finish_valid(ctx) and "coverage_lines" in decide.SOFT_LAST
    soft.append(Issue("unknown_item", "scenes[0].item", "m", "f"))
    assert not edit._finish_valid(ctx)


def test_overlay_elements_end_where_a_scene_begins():
    """Trial reel 1: a kinetic_stack's 1.2 s minimum carried 'SATISFACTION' over the next scene's first frames."""
    stack = Motion(id="m1", kind=MotionKind.kinetic_stack, item="k02", to_item="", from_word=18, to_word=18, band=MotionBand.center, style="",
                   reason="r", text="PUT", hide_caption=True)
    scene = _scene(a=20, b=27, text="separate account")
    tl = compile_timeline(_story(), _finish(motion=[stack], scenes=[scene]), WORDS, CLIPS, FPS, IDX)
    m, ev = tl.motion[0], tl.designed[0]
    assert m.end_f <= ev.start_f and all(b.end_f <= ev.start_f for b in m.boxes) and all(f < ev.start_f for f in m.reveal_f)
    alone = compile_timeline(_story(), _finish(motion=[stack]), WORDS, CLIPS, FPS, IDX).motion[0]
    assert alone.end_f > ev.start_f  # without the scene it would have run on into those frames


def test_every_reel_lays_its_cutaways_by_frame_number(monkeypatch):
    """engine/polish: the exact cutaway is on everywhere, so a legacy reel's full-frame b-roll keeps its last frame too."""
    monkeypatch.setattr(render, "source_size", lambda p: (1080, 1920) if "scenes" in str(p) else (1920, 1080))
    br = Broll(id="b1", asset="br_city", item="k02", from_word=19, to_word=20, mode="full", reason="r")
    tl = compile_timeline(_story(), _finish(scenes=[_scene(a=23)], broll=[br]), WORDS, CLIPS, FPS, IDX)
    graph = render.build_command(tl, ROOT, ROOT / "o.mov")
    graph = graph[graph.index("-filter_complex") + 1]
    for c in (v for v in tl.video if v.id.startswith(("br_", "sc_"))):  # b-roll too, in a reel with scenes
        assert f"eof_action=repeat:enable='between(n\\,{c.at_f}\\,{c.at_f + c.dur_f - 1})'" in graph
    legacy = compile_timeline(_story(), _finish(broll=[br]), WORDS, CLIPS, FPS, IDX)  # no scenes
    lg = render.build_command(legacy, ROOT, ROOT / "o.mov")
    lg = lg[lg.index("-filter_complex") + 1]
    assert "eof_action=pass" not in lg
    (c,) = [v for v in legacy.video if v.id.startswith("br_")]
    assert f"eof_action=repeat:enable='between(n\\,{c.at_f}\\,{c.at_f + c.dur_f - 1})'" in lg


@pytest.mark.integration
@pytest.mark.skipif(not __import__("reel.config", fromlist=["x"]).ffmpeg_path().exists(), reason="needs pinned ffmpeg")
def test_the_exact_cutaway_covers_its_last_frame_over_a_concatenated_base(tmp_path):
    """The bug the trial found: over a base concatenated from 1/30000-timescale shots, the legacy overlay drops a
    1/90000-timescale clip's LAST frame (the speaker flashes for one frame at the end of every cutaway)."""
    import subprocess

    import numpy as np

    from reel import config

    ff, r = str(config.ffmpeg_path()), "30000/1001"
    m1, m2, sec = tmp_path / "m1.mov", tmp_path / "m2.mov", tmp_path / "sec.mov"
    for p, c in ((m1, "gray"), (m2, "darkgray")):
        subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", f"color={c}:s=64x64:r={r}", "-frames:v", "40", "-c:v", "prores_ks",
                        "-video_track_timescale", "30000", str(p)], check=True)
    subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=white:s=64x64:r={r}", "-frames:v", "10", "-c:v", "prores_ks",
                    "-video_track_timescale", "90000", str(sec)], check=True)
    at, dur = 12, 10
    base = "[0:v]trim=end_frame=15,setpts=PTS-STARTPTS[a];[1:v]trim=end_frame=25,setpts=PTS-STARTPTS[b];[a][b]concat=n=2:v=1:a=0[m]"
    clip = f"[2:v]trim=end_frame={dur},setpts=PTS-STARTPTS+{at}*1001/30000/TB,setsar=1[s]"

    def covered(exact: bool) -> list[int]:
        out = tmp_path / f"{exact}.raw"
        g = f"{base};{clip};" + render.cutaway_overlay("m", "s", "v", at, dur, exact=exact)
        subprocess.run([ff, "-v", "error", "-y", "-i", str(m1), "-i", str(m2), "-i", str(sec), "-filter_complex", g, "-map", "[v]",
                        "-r", r, "-fps_mode", "cfr", "-f", "rawvideo", "-pix_fmt", "gray", str(out)], check=True)
        arr = np.fromfile(out, np.uint8).reshape(-1, 64, 64)
        return [k for k, f in enumerate(arr) if f.mean() > 200]

    assert covered(True) == list(range(at, at + dur))
    assert covered(False) == list(range(at, at + dur - 1))  # the old graph's lost frame (no reel uses it since engine/polish)


# ------------------------------------------------------------------ the real renderer (one still per kind)


def _ready() -> bool:
    from reel import config, overlay

    return overlay.available() and config.ffmpeg_path().exists()


@pytest.mark.integration
@pytest.mark.skipif(not _ready(), reason="needs renderer/node_modules + pinned ffmpeg")
@pytest.mark.parametrize("kind", ["type_scene", "list_scene", "stat_scene"])
def test_the_scene_kit_renders_an_opaque_clip_of_exactly_its_frames(tmp_path, kind):
    import subprocess

    import numpy as np

    from reel import config

    scenes = {"type_scene": _scene(), "list_scene": _scene("s3", "list_scene", "k02", 18, 27, "", items=["Ten percent", "Salary day"], reveal=[19, 26]),
              "stat_scene": _scene("s9", "stat_scene", "k02", 18, 24, "{n}%", value=10.0)}
    tl = compile_timeline(_story(), _finish(scenes=[scenes[kind]]), WORDS, CLIPS, FPS, IDX)
    ev = tl.designed[0]
    out = tmp_path / "s.mov"
    scene_kit.render_one(scene_kit.props(ev, 30.0, tl.width, tl.height), out)
    n = int(subprocess.run([str(config.ffprobe_path()), "-v", "error", "-count_packets", "-select_streams", "v:0", "-show_entries", "stream=nb_read_packets",
                            "-of", "csv=p=0", str(out)], capture_output=True, text=True, check=True).stdout.strip())
    assert n == ev.end_f - ev.start_f
    raw = subprocess.run([str(config.ffmpeg_path()), "-v", "error", "-i", str(out), "-vf", "select=eq(n\\,{})".format(n - 1), "-frames:v", "1",
                          "-s", "108x192", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True, check=True).stdout
    img = np.frombuffer(raw, np.uint8).reshape(192, 108, 3).astype(float)
    assert img.std() > 8  # something is drawn on the opaque background
