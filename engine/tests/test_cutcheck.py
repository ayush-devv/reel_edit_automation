"""Cut check (clean-cut calibration): snippets + manifest from a reel, then agreement and the QUIET_DB grid search."""

import json
import wave

import numpy as np
import pytest

from reel import boundaries, config, cutcheck, tools
from reel.schemas.perception import Word, WordTable
from reel.schemas.timeline import Provenance, Timeline, VideoClip

try:
    config.ffmpeg_path()
    READY = True
except config.ToolNotFound:
    READY = False

pytestmark = [pytest.mark.integration, pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")]

FPS, RATE = 25, 16_000


def _project(root, name="p1"):
    """A 3 s reel of three shots of c01. Cut 1 (0:01.00): ASR stretches "money" over it, the audio is quiet (old gate
    flags, new rule clean). Cut 2 (0:02.00): the out-edge is inside speech, no ASR word spans it (old gate silent, new
    rule not clean)."""
    ws = root / name
    for d in ("timeline", "perception/audio", "render"):
        (ws / d).mkdir(parents=True, exist_ok=True)
    prov = lambda item: Provenance(item=item, words=[0, 0])  # noqa: E731
    tl = Timeline(fps=f"{FPS}/1", width=270, height=480, duration_f=75, assets={}, audio=[],
                  video=[VideoClip(id="v_k1", asset="c01", at_f=0, dur_f=25, src_in_us=0, src_out_us=1_000_000, src=prov("k1")),
                         VideoClip(id="v_k2", asset="c01", at_f=25, dur_f=25, src_in_us=2_000_000, src_out_us=3_000_000, src=prov("k2")),
                         VideoClip(id="v_k3", asset="c01", at_f=50, dur_f=25, src_in_us=5_000_000, src_out_us=6_000_000, src=prov("k3"))])
    (ws / "timeline" / "timeline.json").write_text(tl.model_dump_json())
    words = WordTable(words=[Word(i=0, clip="c01", text="save", start_us=200_000, end_us=600_000),
                             Word(i=1, clip="c01", text="money", start_us=700_000, end_us=2_400_000),  # smeared over the pause
                             Word(i=2, clip="c01", text="every", start_us=2_200_000, end_us=2_900_000),  # ASR ends early; the sound runs on
                             Word(i=3, clip="c01", text="month", start_us=5_200_000, end_us=5_800_000)])
    (ws / "perception" / "words.json").write_text(words.model_dump_json())
    speech = [(0.2, 0.75), (2.15, 3.3), (5.2, 5.8)]  # quiet at 1.0 and 2.0 s, sound at 3.0 s
    t = np.arange(7 * RATE) / RATE
    amp = np.full(len(t), np.sqrt(2) * 1e-3)
    for a, b in speech:
        amp[int(a * RATE):int(b * RATE)] = np.sqrt(2) * 0.1
    with wave.open(str(ws / "perception" / "audio" / "c01.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes((amp * np.sin(2 * np.pi * 200 * t) * 32767).astype(np.int16).tobytes())
    (ws / "perception" / "vad.json").write_text(json.dumps({"c01": {"speech": [[int(a * 1e6), int(b * 1e6)] for a, b in speech]}}))
    tools.ffmpeg(["-y", "-f", "lavfi", "-i", f"testsrc2=s=270x480:r={FPS}:d=3", "-f", "lavfi", "-i", "sine=f=440:d=3",
                  "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(ws / "render" / "final.mp4")])
    return ws


def test_prepare_then_summary(tmp_path):
    root, out = tmp_path / "projects", tmp_path / "eval" / "cutcheck"
    ws = _project(root)
    m = cutcheck.prepare(root, ["p1"], out, total=2, seed=1, cache=False)
    assert not (ws / "perception" / "levels.json").exists()  # read-only use
    by_cut = {s["cut"]: s for s in m["snippets"]}
    assert set(by_cut) == {"k1→k2", "k2→k3"} and [s["id"] for s in m["snippets"]] == ["p1:01", "p1:02"]
    a, b = by_cut["k1→k2"], by_cut["k2→k3"]
    assert a["old_gate"] and a["old_words"] == ["money", "money"] and a["new_rule"]["clean"]
    assert not b["old_gate"] and not b["new_rule"]["clean"] and b["new_rule"]["rel_db_out"] > -5
    assert a["t_s"] == 1.0 and a["file"] == "p1/01.mp4"
    assert set(a["new_rule"]) >= {"clean", "rel_db_out", "rel_db_in"}
    lv = boundaries.load_levels(ws, "c01", cache=False)  # the calibration knob is the gate's rule, side by side
    for s, (t_out, t_in) in ((a, (1_000_000, 2_000_000)), (b, (3_000_000, 5_000_000))):
        gate = [boundaries.cut_report(lv, t)["clean"] for t in (t_out, t_in)]
        assert s["new_rule"]["clean"] == all(gate)
        for q in (15, 25, 35):  # and re-evaluating at another QUIET_DB agrees with clean_cut at that QUIET_DB
            with pytest.MonkeyPatch.context() as mp:
                mp.setattr(boundaries, "QUIET_DB", float(q))
                assert cutcheck.rule_clean(s["new_rule"], q) == all(boundaries.clean_cut(lv, t) for t in (t_out, t_in))
    info = tools.ffprobe_json(out / a["file"])
    v = next(x for x in info["streams"] if x["codec_type"] == "video")
    assert v["width"] == cutcheck.WIDTH and any(x["codec_type"] == "audio" for x in info["streams"])
    assert abs(float(info["format"]["duration"]) - cutcheck.SNIPPET_S) < 0.15
    assert json.loads((out / "manifest.json").read_text())["snippets"] == m["snippets"]

    # only flagged cuts when the budget is that small
    assert [s["cut"] for s in cutcheck.prepare(root, ["p1"], tmp_path / "small", total=0, cache=False)["snippets"]] == ["k1→k2"]

    # the owner: the ASR false alarm sounds fine, the cut on sound is clipped (an earlier answer is replaced)
    (out / "results.json").write_text(json.dumps({"votes": [{"id": "p1:01", "answer": "clipped", "at": 1.0},
                                                            {"id": "p1:01", "answer": "fine", "at": 2.0},
                                                            {"id": "p1:02", "answer": "clipped", "at": 3.0}]}))
    s = cutcheck.summary(out)
    assert s["votes"] == 2 and s["bad"] == 1 and s["answers"] == {"clipped": 1, "click": 0, "fine": 1}
    assert s["old_gate"]["agreement"] == 0.0 and s["new_rule"]["agreement"] == 1.0
    assert [g["quiet_db"] for g in s["grid"]] == list(range(15, 36))
    assert s["recommendation"]["quiet_db"] == boundaries.QUIET_DB and s["recommendation"]["agreement"] == 1.0
    assert {d["id"] for d in s["disagreements"]} == {"p1:01", "p1:02"}  # both the old gate's mistakes
    assert json.loads((out / "summary.json").read_text())["grid"] == s["grid"]

    with pytest.raises(RuntimeError, match="already holds 3 vote"):  # votes are never silently orphaned
        cutcheck.prepare(root, ["p1"], out, total=2, cache=False)


def test_grid_search_moves_quiet_db_when_the_answers_say_so(tmp_path):
    """Cuts at −18, −22 and −28 dB under speech; the owner hears the −18 one and calls the others fine: the best
    QUIET_DB lies in 19–22 dB (the closest to the current 25 wins a tie), and nothing is changed."""
    nr = lambda rel: {"rel_db_out": rel, "rel_db_in": -60.0, "floor_rel_out": -40.0, "floor_rel_in": -40.0}  # noqa: E731
    snippets = [{"id": f"x:{k}", "cut": "a→b", "old_gate": False, "new_rule": {"clean": cutcheck.rule_clean(nr(rel), 25), **nr(rel)}}
                for k, rel in ((1, -18.0), (2, -22.0), (3, -28.0))]
    assert [s["new_rule"]["clean"] for s in snippets] == [False, False, True]
    assert cutcheck.rule_clean({"rel_db_out": None, "rel_db_in": None}, 25)  # unmeasured: no claim
    (tmp_path / "manifest.json").write_text(json.dumps({"snippets": snippets}))
    (tmp_path / "results.json").write_text(json.dumps({"votes": [{"id": "x:1", "answer": "click", "at": 1}, {"id": "x:2", "answer": "fine", "at": 2},
                                                                 {"id": "x:3", "answer": "fine", "at": 3}]}))
    s = cutcheck.summary(tmp_path)
    assert s["new_rule"]["agreement"] == round(2 / 3, 3) and s["new_rule"]["false_alarms"] == 1
    assert s["recommendation"]["quiet_db"] == 22 and s["recommendation"]["agreement"] == 1.0
    assert {g["quiet_db"] for g in s["grid"] if g["agreement"] == 1.0} == {19, 20, 21, 22}
    assert boundaries.QUIET_DB == 25.0


def test_cli_registers_cutcheck():
    from reel import cli

    with pytest.raises(SystemExit) as e:
        cli.main(["cutcheck", "--help"])
    assert e.value.code == 0
