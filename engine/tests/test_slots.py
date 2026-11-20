"""Heavy-stage slot (reel.slots + runner): one render at a time across jobs, light stages keep going."""

import json
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from reel import slots
from reel.runner import Stage, run_pipeline
from reel.workspace import Workspace, atomic_write_json

SRC = Path(__file__).resolve().parents[1] / "src"


def _stage(name, log, *, gate: threading.Event | None = None, entered: threading.Event | None = None, fail=False, sleep=0.0):
    def run(ctx):
        log.append((ctx.ws.root.name, name, "start", time.monotonic()))
        if entered:
            entered.set()
        if gate:
            assert gate.wait(10), "test gate never opened"
        time.sleep(sleep)
        if fail:
            raise RuntimeError("render crashed")
        atomic_write_json(ctx.ws.path("log", f"{name}.json"), {})
        log.append((ctx.ws.root.name, name, "end", time.monotonic()))
        return {}

    return Stage(name=name, input_hash=lambda ctx: "1", outputs=lambda ctx: [ctx.ws.path("log", f"{name}.json")], run=run)


def _state(ws):
    p = ws.state_file
    return json.loads(p.read_text()) if p.exists() else {}


def test_second_job_waits_visibly_for_the_render_slot_while_its_light_stages_run(tmp_path):
    log: list = []
    gate, in_render = threading.Event(), threading.Event()
    a, b = Workspace.create(tmp_path / "a"), Workspace.create(tmp_path / "b")
    ta = threading.Thread(target=run_pipeline, args=(a, [_stage("story", log), _stage("render", log, gate=gate, entered=in_render),
                                                         _stage("overlay", log), _stage("qa", log)]))
    tb = threading.Thread(target=run_pipeline, args=(b, [_stage("story", log), _stage("render", log), _stage("qa", log)]))
    ta.start()
    assert in_render.wait(5)
    tb.start()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:  # b's light stage ran, and its render shows it is waiting for the slot
        entry = _state(b).get("stages", {}).get("render", {})
        if entry.get("meta", {}).get("waiting_for") == "render slot":
            break
        time.sleep(0.02)
    else:
        pytest.fail("b never showed it was waiting for the render slot")
    assert entry["status"] == "running" and entry["meta"]["held_by"] == "a:render"
    assert ("b", "story", "end") in [(w, n, e) for w, n, e, _ in log]
    time.sleep(0.6)  # b keeps waiting while a holds the slot
    gate.set()
    ta.join(10)
    tb.join(10)
    t = {(w, n, e): ts for w, n, e, ts in log}
    assert t[("b", "render", "start")] >= t[("a", "overlay", "end")]  # a held the slot through render AND overlay
    assert _state(b)["stages"]["render"]["meta"]["slot_wait_s"] >= 0.5
    assert "slot_wait_s" not in _state(a)["stages"]["render"]["meta"]


def test_slot_is_released_when_a_heavy_stage_raises(tmp_path):
    ws = Workspace.create(tmp_path / "p")
    with pytest.raises(RuntimeError, match="render crashed"):
        run_pipeline(ws, [_stage("render", [], fail=True)])
    assert _state(ws)["stages"]["render"]["status"] == "failed"
    with slots.heavy_slot(timeout_s=1.0) as s:  # free again: acquired at once
        assert s is not None and s.waited_s < 0.5


def test_up_to_date_heavy_stages_never_take_the_slot(tmp_path):
    ws = Workspace.create(tmp_path / "p")
    log: list = []
    run_pipeline(ws, [_stage("render", log)])
    with slots.heavy_slot():  # someone else renders; the skipped render must not wait for it
        t0 = time.monotonic()
        run_pipeline(ws, [_stage("render", log)])
        assert time.monotonic() - t0 < 0.5
    assert [n for _, n, e, _ in log if e == "start"] == ["render"]


def test_zero_slots_disables_and_two_slots_allow_two(tmp_path, monkeypatch):
    for n, expect_parallel in (("0", True), ("2", True), ("1", False)):
        monkeypatch.setenv("REEL_HEAVY_SLOTS", n)
        log: list = []
        wss = [Workspace.create(tmp_path / f"{n}_{k}") for k in range(2)]
        th = [threading.Thread(target=run_pipeline, args=(w, [_stage("render", log, sleep=0.4)])) for w in wss]
        for x in th:
            x.start()
        for x in th:
            x.join(10)
        t = {(w, e): ts for w, _, e, ts in log}
        a, b = wss[0].root.name, wss[1].root.name
        overlap = t[(a, "start")] < t[(b, "end")] and t[(b, "start")] < t[(a, "end")]
        assert overlap == expect_parallel, n


def test_another_process_holding_the_slot_makes_us_wait(tmp_path):
    ready = tmp_path / "ready"
    child = tmp_path / "hold.py"
    child.write_text(
        "import sys, time, pathlib\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        "from reel import slots\n"
        "with slots.heavy_slot(label='child:render'):\n"
        f"    pathlib.Path({str(ready)!r}).write_text('1')\n"
        "    time.sleep(1.0)\n")
    p = subprocess.Popen([sys.executable, str(child)])
    try:
        deadline = time.monotonic() + 10
        while not ready.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert ready.exists()
        seen = []
        with slots.heavy_slot(on_wait=seen.append, timeout_s=10) as s:
            assert s.waited_s >= 0.5
        assert seen and seen[0]["label"] == "child:render" and seen[0]["pid"] == p.pid
    finally:
        p.wait(10)


def test_a_killed_holder_frees_the_slot(tmp_path):
    ready = tmp_path / "ready"
    child = tmp_path / "hold.py"
    child.write_text(
        "import sys, time, pathlib\n"
        f"sys.path.insert(0, {str(SRC)!r})\n"
        "from reel import slots\n"
        "with slots.heavy_slot():\n"
        f"    pathlib.Path({str(ready)!r}).write_text('1')\n"
        "    time.sleep(60)\n")
    p = subprocess.Popen([sys.executable, str(child)])
    deadline = time.monotonic() + 10
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.02)
    p.kill()
    p.wait(10)
    with slots.heavy_slot(timeout_s=2) as s:
        assert s is not None
