"""§4 Reviewer evidence: review_input carries measurements and their reliability; the verdict holds only on seen /
measured blockers and majors; old reviews keep their verdict; the calibration switch."""

from __future__ import annotations

import json

import pytest
from test_studio import make_project

from reel import config, project, qa, verdict
from reel.schemas.plan import StoryPlan
from reel.schemas.review import Review
from reel.schemas.timeline import Timeline
from reel.workspace import Workspace, atomic_write_json


def _ws(tmp_path):
    root = make_project(tmp_path, "p1")
    ws = Workspace(root)
    (root / "plan" / "story_readback.txt").write_text("k01 How much sugar\nk02 is in here")
    words = json.loads((root / "perception" / "words.json").read_text())
    words["words"][2]["end_us"] = words["words"][2]["start_us"] + 1_960_000  # "sugar" stretched over a pause
    words["words"][3]["suspect"] = True
    atomic_write_json(root / "perception" / "words.json", words)
    return ws


def _cuts(ws, levels: bool):
    cut = {"n": 1, "f": 36, "t": 1.2, "tc": "0:01.20", "label": "k01 → k02", "kinds": ["base"], "intended": [],
           "in_word": [{"i": 2, "text": "sugar", "side": "out", "clip": "v_k01", "into_ms": 120, "left_ms": 40}],
           "pop": {}, "flash": {}, "strip": "qa/cuts/cut_001.png", "suspicion": 2.0}
    quiet = {"n": 2, "f": 50, "t": 1.67, "tc": "0:01.67", "label": "k02 pause", "in_word": [], "pop": {}, "flash": {}, "strip": "qa/cuts/cut_002.png"}
    if levels:
        cut["levels"] = {"out": {"level_db": -48.2, "rel_db": -30.1, "clean": True, "nearest_quiet_ms": 0},
                         "in": {"level_db": -22.0, "rel_db": -3.5, "clean": False, "nearest_quiet_ms": 60}}
        quiet["levels"] = {"out": {"level_db": -50.0, "rel_db": -32.0, "clean": True, "nearest_quiet_ms": 0},
                           "in": {"level_db": -51.0, "rel_db": -33.0, "clean": True, "nearest_quiet_ms": 0}}
    atomic_write_json(ws.path("qa", "cuts.json"), {"cuts": [cut, quiet], "head": {"strip": "qa/cuts/head.png", "in_word": []},
                                                   "tail": {"strip": "qa/cuts/tail.png", "in_word": [{"i": 5, "text": "here", "side": "out"}]}})


def _input(ws, gates):
    tl = Timeline.model_validate_json(ws.path("timeline", "timeline.json").read_text())
    story = project.load_json_model(StoryPlan, ws.path("plan", "story.json"))
    return verdict.review_input(ws, tl, story, None, gates, [], [], None)


def test_review_input_carries_levels_and_word_timing(tmp_path):
    ws = _ws(tmp_path)
    _cuts(ws, levels=True)
    md = _input(ws, [qa.GateResult("cut_in_word", False, detail="1 cut inside a word", at=["0:01.20"])])
    assert "## Evidence behind the automatic findings" in md
    assert "Sound level is measured either side of every cut" in md
    line = next(x for x in md.splitlines() if "cut 1 at 0:01.20" in x)
    assert "out -48.2 dBFS (-30.1 dB vs speech), quiet = clean" in line
    assert "in -22.0 dBFS (-3.5 dB vs speech), NOT quiet (nearest quiet point 60 ms away)" in line
    assert "ASR timing of “sugar”: UNRELIABLE (timed 1.96 s long, stretched over a pause)" in line and "qa/cuts/cut_001.png" in line
    assert "cut 2 at" not in md  # clean on both sides and no finding: not listed
    assert "ends inside “here”" in md and "reliable (0.30 s)" in md


def test_uncalibrated_cut_levels_are_hints_until_the_owner_checks_cuts(tmp_path, monkeypatch):
    """At the starting QUIET_DB the level rule calls 29–48 of 69 gold-reel cuts not clean (run-together words): until the
    owner's cut check is summarised, the Reviewer must not report a cut from its level alone."""
    monkeypatch.setenv("REEL_EVAL_ROOT", str(tmp_path / "eval"))
    ws = _ws(tmp_path)
    _cuts(ws, levels=True)
    assert "not yet checked by ear" in _input(ws, [])
    (tmp_path / "eval" / "cutcheck").mkdir(parents=True)
    (tmp_path / "eval" / "cutcheck" / "summary.json").write_text("{}")
    assert "not yet checked by ear" not in _input(ws, [])


def test_review_input_falls_back_without_levels(tmp_path):
    ws = _ws(tmp_path)
    _cuts(ws, levels=False)
    md = _input(ws, [])
    assert "Sound level at the cuts was not measured" in md
    assert "sound: level not measured" in next(x for x in md.splitlines() if "cut 1 at" in x)
    ws.path("qa", "cuts.json").unlink()
    assert "no cut report (qa/cuts.json)" in _input(ws, [])


def test_review_input_title_boxes_numbers_and_never_crashes(tmp_path):
    ws = _ws(tmp_path)
    atomic_write_json(ws.path("render", "overlay.props.json"), {
        "fps": 30.0, "width": 1080, "height": 1920, "safe": {"top": 220, "bottom": 420, "left": 60, "right": 130},
        "titles": [{"text": "How much sugar?", "start_f": 0, "end_f": 60, "top": 290, "size": 70, "face_overlap": False}],
        "faces": [{"start_f": 0, "end_f": 72, "box": {"x": 0.3, "y": 0.3, "w": 0.4, "h": 0.3}}]})
    gates = [qa.GateResult("numbers", False, measured={"checks": [["hook_title.text", "40 g", "unspoken"]]}),
             qa.GateResult("caption_over_face", False, at=["0:01.00"])]
    md = _input(ws, gates)
    assert "card y 290–404 px (font 70 px)" in md and "eyes y 691–950 px → clear of them" in md
    assert "Captions at 0:01.00" in md and "x 324–756, y 576–1152 px" in md
    assert "Number hook_title.text “40 g” (unspoken): said around it: “How much sugar”" in md
    props = json.loads(ws.path("render", "overlay.props.json").read_text())
    props["titles"] = [{"text": "Older render", "start_f": 0, "end_f": 60, "layer": "front"}]  # laid out before `top` was logged
    atomic_write_json(ws.path("render", "overlay.props.json"), props)
    line = next(x for x in _input(ws, []).splitlines() if "Older render" in x)
    assert "card position not recorded on this render" in line and "eyes y 691–950 px" in line and "clear of them" not in line
    props["titles"] = []
    atomic_write_json(ws.path("render", "overlay.props.json"), props)
    assert "No title on screen, and no caption-over-face finding." in _input(ws, [])
    ws.path("render", "overlay.props.json").write_text("{broken")
    ws.path("perception", "words.json").write_text("{broken")
    assert "no overlay layout" in _input(ws, gates)  # older or odd projects degrade, QA goes on


# ------------------------------------------------------------------ verdict


def _review(*issues, sendable=False):
    return Review.model_validate({"sendable": sendable, "summary": "s", "strengths": [], "issues": [
        {"id": f"r{k}", "at": "0:01.00", "problem": f"problem {k}", "fix_target": "finish", "fix": "fix it", **i} for k, i in enumerate(issues)]})


def test_inferred_only_majors_are_notes_not_holds(monkeypatch):
    monkeypatch.setattr(config, "REVIEWER_TRUSTED", True)
    rv = _review({"severity": "major", "category": "audio", "confidence": "inferred", "evidence": "the gate says so"},
                 {"severity": "blocker", "category": "visual", "confidence": "inferred", "evidence": ""})
    v = verdict.decide_verdict([], rv)
    assert v["status"] == "sendable" and v["reasons"] == [] and v["fix_request"] == ""
    assert any("not blocking: inferred" in w for w in v["warnings"]) and any("not sendable" in w for w in v["warnings"])
    md = verdict.verdict_md(v, [], rv, [])
    assert "(inferred)" in md and "Evidence: the gate says so" in md


@pytest.mark.parametrize("conf", ["seen", "measured"])
def test_seen_or_measured_majors_hold(conf):
    v = verdict.decide_verdict([], _review({"severity": "major", "category": "captions", "confidence": conf, "evidence": "sheet 0:01"},
                                           {"severity": "major", "category": "audio", "confidence": "inferred", "evidence": ""}))
    assert v["status"] == "hold" and len(v["reasons"]) == 1 and "captions" in v["reasons"][0]


def test_legacy_reviews_keep_their_verdict():
    old = Review.model_validate({"sendable": False, "summary": "slow open", "strengths": [], "issues": [
        {"id": "r1", "severity": "major", "category": "hook", "at": "0:00.00", "problem": "slow open", "fix_target": "story", "fix": "start at k2"}]})
    assert old.issues[0].confidence.value == "seen" and old.issues[0].evidence == ""
    assert verdict.decide_verdict([], old)["status"] == "hold"
    bare = Review.model_validate({"sendable": False, "summary": "meh", "strengths": [], "issues": []})
    assert verdict.decide_verdict([], bare)["reasons"] == ["reviewer: not sendable — meh"]
    minor = _review({"severity": "minor", "category": "hook", "confidence": "inferred", "evidence": ""})
    assert verdict.decide_verdict([], minor)["status"] == "hold"  # not sendable with only a minor: as before


def test_schema_asks_claude_for_evidence_and_confidence():
    from reel import decide

    item = decide.schema(Review)["$defs"]["ReviewIssue"]
    assert {"evidence", "confidence"} <= set(item["required"])


def test_calibration_switch(tmp_path, monkeypatch):
    monkeypatch.setenv("REEL_EVAL_ROOT", str(tmp_path / "eval"))
    rv = _review({"severity": "major", "category": "hook", "confidence": "seen", "evidence": "sheet"},
                 {"severity": "major", "category": "captions", "confidence": "measured", "evidence": "px"})
    assert verdict.decide_verdict([], rv)["status"] == "hold" and len(verdict.decide_verdict([], rv)["reasons"]) == 2  # switch off
    monkeypatch.setenv("REEL_REVIEWER_CAN_BLOCK", "1")
    v = verdict.decide_verdict([], rv)  # no calibration report yet: no category may block
    assert v["status"] == "sendable" and sum("not calibrated to block" in w for w in v["warnings"]) == 2
    atomic_write_json(tmp_path / "eval" / "calibration" / "reviewer.json",
                      {"categories": {"hook": {"can_block": True}, "captions": {"can_block": False}}})
    v = verdict.decide_verdict([], rv)
    assert v["status"] == "hold" and len(v["reasons"]) == 1 and "(hook)" in v["reasons"][0]
