"""§4 `reel calibrate reviewer`: per-category precision / recall of the Reviewer against the owner's Hold reasons."""

from __future__ import annotations

import json

from reel import cli, reviewer_cal
from reel.workspace import atomic_write_json


def _issue(cat, sev="major", conf="seen"):
    return {"id": "r", "severity": sev, "category": cat, "at": "", "problem": "p", "fix_target": "finish", "fix": "f", "evidence": "e", "confidence": conf}


# project: (owner sendable, owner reasons, reviewer issues)
FIXTURE = {
    **{f"p{k}": (False, ["hook"], [_issue("hook")]) for k in range(6)},  # 6 confirmed hook calls
    "p6": (True, [], [_issue("hook")]),  # false alarm: the owner would send it
    "p7": (False, ["captions"], [_issue("hook", "blocker")]),  # false alarm for hook, missed captions
    "p8": (False, ["hook"], [_issue("hook", "minor")]),  # a minor never holds: missed hook
    "p9": (False, ["captions"], [_issue("captions", conf="inferred")]),  # inferred: counted apart, not a call
    "p10": (False, ["sound_music"], [_issue("audio", conf="measured")]),  # audio ↔ cuts_audio / sound_music
}


def _projects(tmp_path, fixture=FIXTURE):
    root = tmp_path / "projects"
    for pid, (ok, reasons, issues) in fixture.items():
        atomic_write_json(root / pid / "qa" / "owner_label.json", {"sendable": ok, "reasons": reasons, "note": ""})
        atomic_write_json(root / pid / "qa" / "review.json", {"sendable": ok, "summary": "s", "strengths": [], "issues": issues})
    atomic_write_json(root / "unlabelled" / "qa" / "review.json", {"sendable": True, "summary": "s", "strengths": [], "issues": []})
    atomic_write_json(root / "no_review" / "qa" / "owner_label.json", {"sendable": False, "reasons": ["hook"]})
    return root


def test_precision_recall_and_can_block(tmp_path):
    rep = reviewer_cal.report(reviewer_cal.collect(_projects(tmp_path)))
    assert rep["labelled_reels"] == 11 and rep["owner_holds"] == 10
    hook = rep["categories"]["hook"]
    assert (hook["calls"], hook["confirmed"], hook["false_alarms"], hook["missed"]) == (8, 6, 2, 1)
    assert hook["precision"] == 0.75 and hook["recall"] == 0.857 and hook["can_block"] is True
    cap = rep["categories"]["captions"]
    assert cap["calls"] == 0 and cap["precision"] is None and cap["recall"] == 0.0 and cap["can_block"] is False
    assert cap["inferred_calls"] == 1 and cap["inferred_precision"] == 1.0
    audio = rep["categories"]["audio"]
    assert audio["precision"] == 1.0 and audio["recall"] == 1.0 and audio["can_block"] is False  # 1 call < MIN_CALLS
    assert rep["mapping"]["visual"] == ["look", "graphics"] and rep["mapping"]["audio"] == ["cuts_audio", "sound_music"]
    assert reviewer_cal.blockable(rep) == {"hook"} and reviewer_cal.blockable(None) == set()


def test_fewer_than_ten_labelled_reels_never_block(tmp_path):
    few = {k: v for k, v in FIXTURE.items() if k in ("p0", "p1", "p2", "p3", "p4")}
    rep = reviewer_cal.report(reviewer_cal.collect(_projects(tmp_path, few)))
    assert rep["categories"]["hook"]["precision"] == 1.0 and not rep["categories"]["hook"]["can_block"]


def test_legacy_labels_and_reviews(tmp_path):
    root = tmp_path / "projects"
    atomic_write_json(root / "old" / "qa" / "owner_label.json", {"sendable": False, "note": "no reasons yet"})
    atomic_write_json(root / "old" / "qa" / "review.json", {"sendable": False, "summary": "s", "strengths": [], "issues": [
        {"id": "r1", "severity": "major", "category": "hook", "at": "", "problem": "p", "fix_target": "story", "fix": "f"}]})
    rep = reviewer_cal.report(reviewer_cal.collect(root))
    assert rep["categories"]["hook"]["calls"] == 1 and rep["categories"]["hook"]["false_alarms"] == 1  # a Hold without reasons confirms nothing


def test_cli_writes_report_and_plain_calibrate_still_works(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("REEL_EVAL_ROOT", str(tmp_path / "eval"))
    root = _projects(tmp_path)
    assert cli.main(["calibrate", "reviewer", "--projects", str(root)]) == 0
    out = capsys.readouterr().out
    assert "CAN BLOCK" in out and "hook" in out
    rep = json.loads((tmp_path / "eval" / "calibration" / "reviewer.json").read_text())
    assert rep["categories"]["hook"]["can_block"] and reviewer_cal.load()["labelled_reels"] == 11
    assert cli.main(["calibrate", "--projects", str(root)]) == 0  # the Studio's Calibrate job, unchanged
    assert json.loads(capsys.readouterr().out)["labels"] == 12
