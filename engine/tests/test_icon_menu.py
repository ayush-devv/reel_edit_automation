"""P0 icon menu: real Lucide/Phosphor ids named after the reel's talk, nearest-id fixes, and the validation log."""

import json

import pytest

from reel import decide, icons
from reel.claude_call import CallResult
from reel.schemas.plan import FinishPlan
from reel.validate import Issue, validate_finish
from reel.workspace import Workspace

from test_motion import ICON, ORBIT
from test_plan_compile import IDX, WORDS, _finish, _story

needs_sets = pytest.mark.skipif(not (icons.available("lucide") and icons.available("ph")), reason="renderer/node_modules not installed")

TALK = ("Morning sunlight is the most important thing you can do for your sleep. Get outside, view sunlight for ten minutes, "
        "delay caffeine, have coffee after ninety minutes, cold water, exercise, your brain and your body clock, phone screens at night.")


@needs_sets
def test_menu_is_real_ids_named_after_the_talk():
    m = icons.menu(TALK)
    assert 40 <= len(m) <= 90 and len(set(m)) == len(m)
    for i in m:
        prefix, _, n = i.partition(":")
        assert icons.name(prefix, n) is not None, i  # every id resolves in its set
        assert not n.endswith(icons.PH_WEIGHTS)
    top = m[:20]
    for want in ("lucide:sun", "lucide:coffee", "lucide:brain", "lucide:clock", "lucide:bed", "lucide:snowflake", "lucide:smartphone"):
        assert want in top, (want, top)
    assert sum(i.startswith("lucide:clock-") for i in m) <= 2  # not clock-1 … clock-12
    assert icons.menu(TALK, k=30) == m[:30] or len(icons.menu(TALK, k=30)) == 30


@needs_sets
def test_menu_without_matches_is_the_staples():
    m = icons.menu("zzz qqq")
    assert m and all(i in icons.STAPLES for i in m)


@needs_sets
@pytest.mark.parametrize("unknown, expect", [("lucide:alarm-clok", "lucide:alarm-clock"), ("lucide:sunlight", "lucide:sun"),
                                             ("lucide:running", "lucide:footprints"), ("ph:sleeping", "ph:bed"), ("dopamine", "lucide:brain")])
def test_nearest_names_three_real_ids(unknown, expect):
    near = icons.nearest(unknown)
    assert len(near) == 3 and expect in near
    assert all(icons.name(*i.split(":", 1)) for i in near)


@needs_sets
def test_unknown_icon_fix_names_the_nearest_real_ids():
    bad = ICON.model_copy(update={"icon": "lucide:alarm-clok"})
    (issue,) = [i for i in validate_finish(_finish(motion=[bad]), _story(), WORDS, IDX) if i.code == "unknown_icon"]
    assert "lucide:alarm-clock" in issue.fix and issue.fix.count("lucide:") >= 3
    orbit = ORBIT.model_copy(update={"items": ["lucide:wallet", "ph:calender"]})
    (issue,) = [i for i in validate_finish(_finish(motion=[orbit]), _story(), WORDS, IDX) if i.code == "unknown_icon"]
    assert issue.path.endswith("items[1]") and "ph:calendar" in issue.fix


def test_validation_log_records_pass_rate_and_revise_rounds(tmp_path):
    ws = Workspace.create(tmp_path / "proj")
    bad = _finish(motion=[ICON.model_copy(update={"icon": "lucide:nope"}), ORBIT]).model_dump(mode="json")
    good = _finish(motion=[ICON, ORBIT]).model_dump(mode="json")
    replies = [bad, good]

    def caller(prompt, schema, **kw):
        return CallResult(data=replies.pop(0), session_id="s", num_turns=1, cost_usd=0.05, usage={}, duration_s=0.0)

    def check(fin: FinishPlan) -> list[Issue]:
        return [Issue("unknown_icon", f"motion[{n}].icon", "x", "y") for n, m in enumerate(fin.motion) if m.icon == "lucide:nope"]

    d = decide.decide(caller, ws, label="finish", prompt="p", model=FinishPlan, persona=decide.FINISH_PERSONA, effort="low", check=check)
    assert d.calls == 2
    (rec,) = [json.loads(ln) for ln in ws.path("log", "validation.jsonl").read_text().splitlines()]
    assert rec["label"] == "finish" and rec["revise_rounds"] == 1 and not rec["passed_first"] and rec["ok"]
    assert rec["motion_pass_rate_first"] == 0.5 and rec["attempts"][0]["motion"]["failed"] == 1
    assert rec["attempts"][0]["errors"] == ["unknown_icon@motion[0].icon"] and rec["cost_usd"] == 0.1


@needs_sets
def test_finish_pack_lists_the_icon_menu(tmp_path):
    from reel.workspace import atomic_write_json

    ws = Workspace.create(tmp_path / "proj")
    atomic_write_json(ws.path("source", "manifest.json"), {"project_fps": "30/1", "clips": [
        {"id": "c01", "probe": {"duration_s": 10.0}}, {"id": "c02", "probe": {"duration_s": 10.0}}]})
    atomic_write_json(ws.path("perception", "words.json"), WORDS.model_dump(mode="json"))
    ctx = decide.finish_pack(decide.load_inputs(ws), _story())
    lines = ctx.splitlines()
    k = next(n for n, ln in enumerate(lines) if ln.startswith("## Icon menu"))
    offered = [t.strip("` ") for t in lines[k + 2].split(",")]
    assert offered == icons.menu(" ".join(w.text for w in WORDS.words))
    assert "an id from the Icon menu below" in ctx
