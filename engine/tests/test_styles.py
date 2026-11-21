"""House styles (reel.styles): save/load, locks in the validator, brand-kit precedence, finish context, CLI."""

from __future__ import annotations

import json

import pytest

from reel import brief as brief_mod
from reel import decide, styles
from reel.assets import Indexes
from reel.schemas.plan import (
    CaptionPlan, Ease, FinishPlan, GradePlan, Graphic, GraphicKind, HookTitle, MusicPlan, PunchIn, SfxAnchor, SfxCue, Token, Transition,
    TransitionType,
)
from reel.validate import errors, validate_style
from reel.workspace import Workspace

from test_studio import make_project

IDX = Indexes(sfx={"whoosh_a": {"id": "whoosh_a", "category": "whoosh"}, "boom_a": {"id": "boom_a", "category": "boom"}},
              music={"calm_1": {"id": "calm_1", "mood": "calm", "energy": "low"}, "hype_1": {"id": "hype_1", "mood": "upbeat", "energy": "high"}})


def _fin(**kw) -> FinishPlan:
    base = dict(
        hook_title=HookTitle(text="Save money", style="card", reason="r"),
        grade=GradePlan(look="warm", strength=0.4, reason="r", grain=0.2, vignette=0.1),
        punch_ins=[PunchIn(id="p1", item="k01", at_word=1, scale=1.2, ramp_frames=0, ease=Ease.hold, reason="r")],
        speeds=[], transitions=[Transition(id="t1", after_item="k01", type=TransitionType.flash, frames=4, reason="r")],
        captions=CaptionPlan(family="bold_pop", tokens=[Token(key="font", value="Inter")], emphasis_words=[], script="latin", reason="r"),
        sfx=[SfxCue(id="s1", sfx="whoosh_a", anchor=SfxAnchor.cut_after_item, item="k01", word=-1, gain_db=-12, reason="r")],
        music=MusicPlan(track="calm_1", gain_db=-18, duck_db=12, reason="r"), broll=[], knowledge_used=[],
        graphics=[Graphic(id="g1", kind=GraphicKind.keyword_card, item="k01", from_word=0, to_word=1, text="Save", emoji="", value=0,
                          style="pill", position="upper", x=-1, y=-1, reason="r")])
    base.update(kw)
    return FinishPlan(**base)


def _style(**kw) -> styles.Style:
    base = dict(name="finance-explainer", caption_family="bold_pop", caption_tokens={"font": "Inter"}, look="warm", look_strength=0.4,
                grain=0.2, vignette=0.1, transitions=["flash"], sfx_categories=["whoosh"], sfx_per_min=3, music_mood="calm",
                music_energy="low", graphic_kinds=["keyword_card"], graphic_styles={"keyword_card": "pill"}, hook_title="card",
                punch_in="instant", punch_in_max_scale=1.3, max_pause_ms=350, cuts_per_min=20)
    base.update(kw)
    return styles.Style(**base)


def test_save_load_round_trip_personal_and_shared(tmp_path, monkeypatch):
    from reel import config

    monkeypatch.setattr(config, "KNOWLEDGE_DIR", tmp_path / "knowledge")
    st = _style(locked=["caption_family", "look"])
    p = styles.save(st)
    assert p.parent == styles.user_dir() and styles.load("finance-explainer") == st
    with pytest.raises(styles.StyleError, match="exists"):
        styles.save(st)
    shared = styles.save(_style(name="calm-talk", look="film"), shared=True)
    assert shared.parent == tmp_path / "knowledge" / "styles" and styles.load("calm-talk").look == "film"
    styles.save(_style(name="calm-talk", look="cool"))  # a personal style shadows the shared one
    assert styles.load("calm-talk").look == "cool"
    rows = styles.list_styles()
    assert [(r["name"], r["scope"], r["shadowed"]) for r in rows] == [("calm-talk", "personal", False), ("finance-explainer", "personal", False),
                                                                     ("calm-talk", "shared", True)]
    with pytest.raises(styles.StyleError, match="not found"):
        styles.load("nope")
    with pytest.raises(styles.StyleError):
        styles.load("../etc/passwd")


def test_style_schema_rejects_bad_fields():
    with pytest.raises(ValueError, match="unknown fields"):
        _style(locked=["font_size"])
    with pytest.raises(ValueError, match="unknown fields"):
        _style(locked=["max_pause_ms"])  # pacing is guidance only: not lockable
    with pytest.raises(ValueError, match="no value"):
        styles.Style(name="x", locked=["look"])
    with pytest.raises(ValueError, match="look 'sepia'"):
        _style(look="sepia")
    with pytest.raises(ValueError, match="unknown transitions"):
        _style(transitions=["spin"])
    with pytest.raises(ValueError, match="style name"):
        _style(name="Finance Explainer")
    with pytest.raises(ValueError, match="extra"):
        styles.Style.model_validate({"name": "x", "colour": "red"})


def test_brief_takes_an_optional_style_name():
    assert brief_mod.Brief(project="p", style="finance-explainer").style == "finance-explainer"
    assert brief_mod.Brief(project="p").style is None
    with pytest.raises(ValueError, match="style"):
        brief_mod.Brief(project="p", style="../x")


def test_matching_plan_has_no_issues_and_soft_fields_only_warn():
    assert validate_style(_fin(), _style(), idx=IDX, reel_s=30) == []
    fin = _fin(grade=GradePlan(look="punchy", strength=0.9, reason="r"), transitions=[Transition(id="t1", after_item="k01", type=TransitionType.glitch, frames=4, reason="r")])
    issues = validate_style(fin, _style(), idx=IDX, reel_s=30)
    assert {i.path for i in issues} == {"grade.look", "grade.strength", "grade.grain", "transitions[0].type"}  # vignette 0 vs 0.1: within ±0.1
    assert not errors(issues) and {i.code for i in issues} == {"style_departure"}


def test_locked_fields_are_errors_with_a_fix():
    st = _style(locked=["caption_family", "look", "transitions", "sfx_categories", "music_mood", "graphic_kinds", "graphic_styles",
                        "hook_title", "punch_in", "punch_in_max_scale", "caption_tokens"])
    fin = _fin(captions=CaptionPlan(family="minimal_calm", tokens=[], emphasis_words=[], script="latin", reason="r"),
               grade=GradePlan(look="cool", strength=0.4, reason="r", grain=0.2, vignette=0.1),
               transitions=[Transition(id="t1", after_item="k01", type=TransitionType.whip, frames=4, reason="r")],
               sfx=[SfxCue(id="s1", sfx="boom_a", anchor=SfxAnchor.cut_after_item, item="k01", word=-1, gain_db=-12, reason="r")],
               music=MusicPlan(track="hype_1", gain_db=-18, duck_db=12, reason="r"),
               graphics=[Graphic(id="g1", kind=GraphicKind.emoji_pop, item="k01", from_word=0, to_word=1, text="", emoji="🔥", value=0, style="",
                                 position="upper_left", x=-1, y=-1, reason="r"),
                         Graphic(id="g2", kind=GraphicKind.keyword_card, item="k01", from_word=0, to_word=1, text="Save", emoji="", value=0,
                                 style="box", position="upper", x=-1, y=-1, reason="r")],
               hook_title=HookTitle(text="Save money", style="behind", reason="r"),
               punch_ins=[PunchIn(id="p1", item="k01", at_word=1, scale=1.6, ramp_frames=8, ease=Ease.hold, reason="r")])
    errs = {i.path: i for i in errors(validate_style(fin, st, idx=IDX, reel_s=30))}
    assert set(errs) == {"captions.family", "captions.tokens.font", "grade.look", "transitions[0].type", "sfx[0].sfx", "music.track",
                         "graphics[0].kind", "graphics[1].style", "hook_title.style", "punch_ins[0].ramp_frames", "punch_ins[0].scale"}
    assert all(i.code == "style_locked" and i.fix for i in errs.values())
    assert "minimal_calm" in errs["captions.family"].message and errs["grade.look"].fix == "Set grade.look to 'warm'."


def test_none_values_forbid_the_feature():
    st = _style(music_mood="none", hook_title="none", punch_in="none", graphic_kinds=[], sfx_categories=[], transitions=[],
                locked=["music_mood", "hook_title", "punch_in", "graphic_kinds", "sfx_categories", "transitions"])
    paths = {i.path for i in errors(validate_style(_fin(), st, idx=IDX, reel_s=30))}
    assert paths == {"music.track", "hook_title.text", "punch_ins[0]", "graphics[0].kind", "sfx[0].sfx", "transitions[0].type"}
    clean = _fin(music=MusicPlan(track="none", gain_db=-18, duck_db=12, reason="r"), hook_title=HookTitle(text="", style="card", reason="r"),
                 punch_ins=[], graphics=[], sfx=[], transitions=[])
    assert errors(validate_style(clean, st, idx=IDX, reel_s=30)) == []


def test_sfx_density_is_checked_against_reel_length():
    st = _style(sfx_per_min=2, locked=["sfx_per_min"])
    many = _fin(sfx=[SfxCue(id=f"s{k}", sfx="whoosh_a", anchor=SfxAnchor.cut_after_item, item="k01", word=-1, gain_db=-12, reason="r") for k in range(8)])
    (e,) = errors(validate_style(many, st, idx=IDX, reel_s=60))
    assert e.path == "sfx" and "about 2 cues" in e.fix
    assert errors(validate_style(_fin(), st, idx=IDX, reel_s=60)) == []  # 1 cue/min is within ±50 % + 1


def test_brand_kit_locks_take_precedence_over_style_locks():
    st = _style(caption_family="minimal_calm", look="film", caption_tokens={"font": "Lora", "emph_color": "#00FF00"},
                locked=["caption_family", "look", "caption_tokens"])
    brand = brief_mod.Brand(client="Acme", caption_family="bold_pop", look="warm", fonts={"heading": "Inter"})
    issues = validate_style(_fin(), st, brand=brand, idx=IDX, reel_s=30)
    paths = {i.path for i in errors(issues)}
    assert "captions.family" not in paths and "grade.look" not in paths and "captions.tokens.font" not in paths  # the brand decides these
    assert paths == {"captions.tokens.emph_color"}  # a token the brand does not set is still the style's
    md = styles.pack_md(st, brand)
    assert "minimal_calm" not in md and "film" not in md and "Lora" not in md and "#00FF00" in md


def _project(tmp_path) -> Workspace:
    ws = Workspace(make_project(tmp_path, "p1"))
    ws.path("source", "manifest.json").write_text(json.dumps({"project_fps": "30/1", "clips": [{"id": "c01", "probe": {"duration_s": 3.0}}]}))
    return ws


def _ws_with_style(tmp_path, style: styles.Style, brief_extra: dict | None = None) -> tuple[Workspace, str]:
    ws = _project(tmp_path)
    styles.save(style)
    bp = tmp_path / "brief.json"
    bp.write_text(json.dumps({"project": "p1", "style": style.name, **(brief_extra or {})}))
    return ws, str(bp)


def test_finish_context_has_the_house_style_and_the_editor_must_fix_locked_fields(tmp_path):
    from reel import project
    from reel.schemas.plan import StoryPlan

    ws, bp = _ws_with_style(tmp_path, _style(caption_family="minimal_calm", look="film", locked=["caption_family", "look"]))
    inp = decide.load_inputs(ws, bp)
    story = project.load_json_model(StoryPlan, ws.path("plan", "story.json"))
    ctx = decide.finish_pack(inp, story)
    assert "# House style (follow this): `finance-explainer`" in ctx and "LOCKED" in ctx and "`caption_family`, `look`" in ctx
    assert ctx.index("# House style") > ctx.index("# Caption families")
    fin = project.load_json_model(FinishPlan, ws.path("plan", "finish.json"))  # bold_pop + clean
    errs = {i.path for i in errors(decide._check_finish(inp, story)(fin))}
    assert errs == {"captions.family", "grade.look"}
    # the brief saved in the project (revise runs pass no brief) still brings the style
    (ws.root / "brief.json").write_text(json.dumps({"project": "p1", "style": "finance-explainer"}))
    assert decide.load_inputs(ws).style.name == "finance-explainer"


def test_list_tips_style_loads_and_its_rules_and_examples_reach_the_finish_context(tmp_path):
    import re

    from reel import motion as mo
    from reel import project
    from reel.schemas.plan import MotionKind, StoryPlan

    st = styles.load("list-tips")
    assert st.sound_mood == "energetic" and st.hook_title == "none" and st.graphic_styles == {"number_tiles": "tracker"}
    assert {k.value for k in MotionKind} <= set(st.graphic_kinds)  # the whole kit is allowed
    examples = [r for r in st.editor_rules if r.startswith("Said → shown")]
    assert 4 <= len(examples) <= 6
    for ic in re.findall(r"\b(?:lucide|ph|noto):[a-z0-9-]+", " ".join(st.editor_rules)):  # every icon the examples name exists
        assert mo.icon_uri(ic), ic
    assert mo.icon_uri("✅")  # the emoji an example bursts
    ws = _project(tmp_path)
    bp = tmp_path / "brief.json"
    bp.write_text(json.dumps({"project": "p1", "style": "list-tips"}))
    inp = decide.load_inputs(ws, str(bp))
    ctx = decide.finish_pack(inp, project.load_json_model(StoryPlan, ws.path("plan", "story.json")))
    assert "# House style (follow this): `list-tips`" in ctx and '"sound_mood": "energetic"' in ctx
    assert all(r in ctx for r in st.editor_rules)
    for kind in mo.KINDS:  # each kind's line: what it draws, when to use it, its limits
        line = next(ln for ln in ctx.splitlines() if ln.strip().startswith(f"- `{kind}`"))
        assert "—" in line, kind
    assert "one designed accent" in ctx and "don't add SFX for them" in ctx
    # coverage-first: the picture decision per line, every scene kind's line, the reference said → shown examples
    assert "# Coverage: show each line (house style `list-tips`" in ctx and "speaker on screen ≤ 40%" in ctx and "never more than 3.5 s" in ctx
    for kind in ("type_scene", "list_scene", "icon_scene", "stat_scene", "quote_scene"):
        assert any(ln.strip().startswith(f"- `{kind}`") for ln in ctx.splitlines()), kind
    assert "cyberrshavkat:" in ctx and "marcel_grauu:" in ctx and "- **Coverage** (`coverage`)" in ctx


def test_finish_pass_resumes_until_the_locked_style_is_followed(tmp_path):
    from reel import claude_call

    ws, bp = _ws_with_style(tmp_path, _style(caption_family="minimal_calm", look="film", locked=["caption_family", "look"]))
    plan = json.loads(ws.path("plan", "finish.json").read_text())
    prompts = []

    def caller(prompt, schema, **kw):
        prompts.append(prompt)
        if len(prompts) > 1:
            plan["captions"]["family"], plan["grade"]["look"] = "minimal_calm", "film"
        return claude_call.CallResult(data=json.loads(json.dumps(plan)), session_id="s1", num_turns=1, cost_usd=0.0, usage={}, duration_s=0.1)

    meta = decide.finish_pass(decide.load_inputs(ws, bp), caller)
    assert meta["calls"] == 2 and "style_locked" in prompts[1] and meta["caption_family"] == "minimal_calm"
    soft = meta["style_warnings"]  # unlocked departures never block, but the owner sees them in the stage meta
    assert any(w.startswith("captions.tokens.font:") for w in soft) and any(w.startswith("music.track:") for w in soft)


def test_editing_a_house_style_reruns_finish_and_rechecks_cached_plans(tmp_path):
    from reel.runner import StageContext
    from reel.stages import edit

    ws, bp = _ws_with_style(tmp_path, _style(caption_family="bold_pop", look="clean", locked=[]))
    ctx = StageContext(ws, {"brief": bp})
    before = edit._finish_hash(ctx)
    assert edit._finish_valid(ctx)  # the cached plan (bold_pop + clean) meets the style
    styles.save(_style(caption_family="minimal_calm", look="film", locked=["caption_family", "look"]), overwrite=True)
    assert edit._finish_hash(ctx) != before  # the style file's content is part of the finish hash
    assert not edit._finish_valid(ctx)  # … and a cached plan must meet locks added since it was made
    plain = tmp_path / "plain_brief.json"
    plain.write_text(json.dumps({"project": "p1"}))
    assert edit._house_style_fp(StageContext(ws, {"brief": str(plain)})) is None  # no style: hashes as before


def test_unknown_style_in_the_brief_fails_loudly(tmp_path):
    ws = _project(tmp_path)
    bp = tmp_path / "brief.json"
    bp.write_text(json.dumps({"project": "p1", "style": "missing-style"}))
    with pytest.raises(styles.StyleError, match="missing-style"):
        decide.load_inputs(ws, str(bp))


def test_style_save_from_a_project_and_cli(tmp_path, capsys):
    from reel import cli

    ws = Workspace(make_project(tmp_path, "p1"))
    fin = json.loads(ws.path("plan", "finish.json").read_text())
    fin["transitions"] = [{"id": "t1", "after_item": "k01", "type": "zoom", "frames": 6, "reason": "r"}]
    fin["graphics"] = [{"id": "g1", "kind": "keyword_card", "item": "k01", "from_word": 0, "to_word": 1, "text": "Sugar", "emoji": "", "value": 0,
                        "style": "marker", "position": "upper", "x": -1, "y": -1, "reason": "r"}]
    ws.path("plan", "finish.json").write_text(json.dumps(fin))
    ws.path("qa", "pace.json").write_text(json.dumps({"ours": {"cuts_per_min": 24.0}}))
    assert cli.main(["style", "save", "--from", str(ws.root), "--name", "sugar-talk", "--lock", "caption_family", "look"]) == 0
    st = styles.load("sugar-talk")
    assert (st.caption_family, st.look, st.look_strength, st.caption_tokens) == ("bold_pop", "clean", 0.4, {"emph_color": "#FFD400"})
    assert st.transitions == ["zoom"] and st.graphic_kinds == ["keyword_card"] and st.graphic_styles == {"keyword_card": "marker"}
    assert (st.hook_title, st.music_mood, st.punch_in, st.punch_in_max_scale, st.cuts_per_min) == ("none", "none", "instant", 1.2, 24.0)
    assert st.sfx_categories == [] and st.locked == ["caption_family", "look"]
    assert cli.main(["style", "list"]) == 0 and "sugar-talk" in capsys.readouterr().out
    assert cli.main(["style", "show", "sugar-talk"]) == 0 and '"caption_family": "bold_pop"' in capsys.readouterr().out
    assert cli.main(["style", "save", "--from", str(ws.root), "--name", "sugar-talk"]) == 2  # exists: needs --force
    assert cli.main(["style", "save", "--from", str(ws.root), "--name", "x", "--lock", "nonsense"]) == 2


def test_manifest_cli_reports_counts_and_gaps(tmp_path, capsys):
    import re

    import yaml

    from reel import cli

    p = tmp_path / "manifest.yaml"
    p.write_text(yaml.safe_dump({"reels": [{"id": f"r{k}", "raw": "x", "language": "en", "split": "tuning"} for k in range(6)]}))
    assert cli.main(["manifest", "--path", str(p)]) == 0
    out = capsys.readouterr().out
    assert re.search(r"^en\s+6\s+0$", out, re.M) and "NOT met" in out and "hi + hinglish" in out
    p.write_text(yaml.safe_dump({"reels": [{"id": "r1", "raw": "x", "language": "fr", "split": "tuning"}]}))
    assert cli.main(["manifest", "--path", str(p)]) == 2 and "language 'fr'" in capsys.readouterr().out
