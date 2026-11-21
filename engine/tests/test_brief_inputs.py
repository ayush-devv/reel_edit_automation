"""The brief's optional `inputs` block (product screens, camera angles, originals): schema, record, finish context."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from reel import brief as brief_mod
from reel import decide
from reel.brief import Brief
from reel.workspace import Workspace, atomic_write_json

from test_plan_compile import WORDS, _story


def test_an_old_brief_loads_unchanged_with_an_empty_block(tmp_path):
    old = {"project": "p", "language": "hi", "client": "Acme", "vocabulary": ["DearMa"]}
    f = tmp_path / "brief.json"
    f.write_text(json.dumps(old))
    b = brief_mod.load_brief(f)
    assert b.inputs.product_screens == [] and b.inputs.camera_angles == [] and b.inputs.camera_originals is None and b.inputs.notes is None
    assert not b.inputs.given() and b.model_dump(include=set(old)) == old


def test_the_block_round_trips_and_stays_strict():
    raw = {"project": "p", "inputs": {"product_screens": [" /a/screens ", "", "https://x.test/demo.mp4"], "camera_angles": ["/v/A", "/v/B"],
                                      "camera_originals": False, "notes": "B starts late"}}
    b = Brief.model_validate(raw)
    assert b.inputs.product_screens == ["/a/screens", "https://x.test/demo.mp4"] and b.inputs.camera_originals is False
    assert Brief.model_validate_json(b.model_dump_json()) == b
    with pytest.raises(ValidationError):
        Brief.model_validate({"project": "p", "inputs": {"screens": ["/a"]}})  # extra="forbid", like the rest of the brief


def test_record_and_finish_line():
    assert brief_mod.inputs_record(None) == {"given": [], "product_screens": [], "camera_angles": [], "camera_originals": None, "notes": None}
    assert brief_mod.inputs_line(None).startswith("Extra inputs: none given")
    b = Brief(project="p", inputs={"product_screens": ["/a", "/b"], "camera_originals": True})
    assert brief_mod.inputs_record(b)["given"] == ["product_screens", "camera_originals"]
    line = brief_mod.inputs_line(b)
    assert "product screens: 2" in line and "camera angles: none (camera originals)" in line and "\n" not in line


def _ws(tmp_path) -> Workspace:
    ws = Workspace.create(tmp_path / "proj")
    atomic_write_json(ws.path("source", "manifest.json"), {"project_fps": "30/1", "clips": [
        {"id": "c01", "probe": {"duration_s": 10.0}}, {"id": "c02", "probe": {"duration_s": 10.0}}]})
    atomic_write_json(ws.path("perception", "words.json"), WORDS.model_dump(mode="json"))
    return ws


def test_finish_context_says_which_inputs_exist_from_the_project_brief(tmp_path):
    ws = _ws(tmp_path)
    assert "Extra inputs: none given" in decide.finish_pack(decide.load_inputs(ws), _story())
    # a revise run passes no --brief: the line still comes from the brief saved in the project
    atomic_write_json(ws.path("brief.json"), {"project": "p", "inputs": {"camera_angles": ["/v/A", "/v/B", "/v/C"]}})
    ctx = decide.finish_pack(decide.load_inputs(ws), _story())
    assert sum("Extra inputs" in line for line in ctx.splitlines()) == 1 and "camera angles: 3 (originals not said)" in ctx


def test_the_finish_pass_records_inputs_json(tmp_path, monkeypatch):
    ws = _ws(tmp_path)
    atomic_write_json(ws.path("plan", "story.json"), _story().model_dump(mode="json"))
    brief = tmp_path / "brief.json"
    brief.write_text(json.dumps({"project": "p", "inputs": {"product_screens": ["/a/screens"], "notes": "app v2"}}))

    class Stop(Exception):
        pass

    def stop(*a, **k):
        raise Stop

    monkeypatch.setattr(decide, "decide", stop)  # no Editor call: only what is written before it
    with pytest.raises(Stop):
        decide.finish_pass(decide.load_inputs(ws, str(brief)))
    rec = json.loads(ws.path("inputs.json").read_text())
    assert rec["given"] == ["product_screens", "notes"] and rec["product_screens"] == ["/a/screens"] and rec["camera_angles"] == []
