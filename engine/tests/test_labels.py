"""§2a owner labels with reasons: Studio route, `reel label --reasons`, the eval/labels copy, `reel eval labels`."""

from __future__ import annotations

import json

import pytest
from test_studio import env, make_project  # noqa: F401  (the shared Studio fixture)

from reel import cli, labels


def test_label_route_with_reasons_writes_project_and_eval_copy(env):  # noqa: F811
    c = env["c"]
    ws = make_project(env["root"])
    assert c.get("/api/projects/p1/label").json()["label"] is None
    r = c.post("/api/projects/p1/label", json={"sendable": False, "reasons": ["pacing", "hook", "pacing"], "note": "slow open"})
    assert r.status_code == 204
    want = {"sendable": False, "reasons": ["hook", "pacing"], "note": "slow open"}  # fixed order, no duplicates
    assert json.loads((ws / "qa" / "owner_label.json").read_text()) == want
    copy = json.loads((env["s"].eval_manifest.parent / "labels" / "p1.json").read_text())
    assert {k: copy[k] for k in want} == want and copy["project"] == "p1" and copy["at"] > 0
    got = c.get("/api/projects/p1/label").json()
    assert got["label"] == want and got["reasons"] == list(labels.REASONS) and got["reason_text"]["cuts_audio"]
    # a re-label replaces the earlier one, both places
    assert c.post("/api/projects/p1/label", json={"sendable": True}).status_code == 204
    assert c.get("/api/projects/p1/label").json()["label"] == {"sendable": True, "reasons": [], "note": ""}
    assert json.loads((env["s"].eval_manifest.parent / "labels" / "p1.json").read_text())["sendable"] is True


def test_label_route_validates(env):  # noqa: F811
    c = env["c"]
    make_project(env["root"])
    assert c.post("/api/projects/p1/label", json={"sendable": False, "reasons": ["vibes"]}).status_code == 400
    assert c.post("/api/projects/p1/label", json={"sendable": False, "note": "x" * 4001}).status_code == 400
    assert c.post("/api/projects/p1/label", json={"reasons": ["hook"]}).status_code == 400
    assert c.post("/api/projects/nope/label", json={"sendable": True}).status_code == 404
    assert not (env["root"] / "p1" / "qa" / "owner_label.json").exists()


def test_eval_root_env_override(env, tmp_path, monkeypatch):  # noqa: F811
    make_project(env["root"])
    monkeypatch.setenv("REEL_EVAL_ROOT", str(tmp_path / "elsewhere"))
    assert env["c"].post("/api/projects/p1/label", json={"sendable": True, "reasons": ["story"]}).status_code == 204
    assert json.loads((tmp_path / "elsewhere" / "labels" / "p1.json").read_text())["reasons"] == ["story"]


def test_cli_label_reasons_and_summary(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("REEL_EVAL_ROOT", str(tmp_path / "eval"))
    for pid, yes, reasons in (("a", "no", "hook,cuts_audio"), ("b", "no", "cuts_audio"), ("c", "yes", ""), ("d", "no", "")):
        (tmp_path / pid).mkdir()
        assert cli.main(["label", "--project", str(tmp_path / pid), "--sendable", yes, "--reasons", reasons, "--note", "n"]) == 0
    assert json.loads((tmp_path / "a" / "qa" / "owner_label.json").read_text()) == {"sendable": False, "reasons": ["hook", "cuts_audio"], "note": "n"}
    assert cli.main(["label", "--project", str(tmp_path / "a"), "--sendable", "no", "--reasons", "hook,nope"]) == 2
    assert "unknown reason" in capsys.readouterr().err
    capsys.readouterr()
    assert cli.main(["eval", "labels", "--json"]) == 0
    s = json.loads(capsys.readouterr().out)
    assert (s["labels"], s["sendable"], s["hold"], s["sendable_rate"]) == (4, 1, 3, 0.25)
    assert s["hold_reasons"] == {"hook": 1, "cuts_audio": 2} and s["hold_without_reason"] == ["d"]
    assert cli.main(["eval", "labels"]) == 0
    out = capsys.readouterr().out
    assert "Sendable rate 25%" in out and "Cuts / clipped audio" in out and "67% of Holds" in out


def test_summary_and_legacy_labels(tmp_path):
    d = tmp_path / "labels"
    d.mkdir()
    (d / "old.json").write_text(json.dumps({"sendable": False, "note": "legacy, no reasons"}))
    (d / "bad.json").write_text("{not json")
    (d / "odd.json").write_text(json.dumps({"sendable": False, "reasons": ["story", "retired_reason"]}))
    s = labels.summary(labels.load_dir(d))
    assert s["labels"] == 2 and s["hold_reasons"] == {"story": 1} and s["hold_without_reason"] == ["old"]
    assert labels.summary({})["sendable_rate"] is None and "no labels yet" in labels.summary_text(labels.summary({}))
    with pytest.raises(labels.LabelError):
        labels.clean_reasons(["hook", "bogus"])
    assert labels.clean_reasons("other, hook") == ["hook", "other"]
