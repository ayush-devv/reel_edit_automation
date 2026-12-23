"""reel.design: the checks that stand between Claude-written scene code and the renderer."""

from pathlib import Path

import pytest

from reel import config, design

GOOD = '''import React from "react";
import { Shot, Spoken, useScene } from "@studio";

export default function Scene() {
  const { frame } = useScene();
  return <Shot><div style={{ opacity: frame / 10 }}>hi</div><Spoken /></Shot>;
}
'''


def test_good_scene_passes():
    assert design.code_issues(GOOD) == []


@pytest.mark.parametrize("name", sorted(p.name for p in (config.KNOWLEDGE_DIR / "studio_examples").glob("*.tsx")))
def test_shipped_examples_pass_the_checks(name):
    assert design.code_issues((config.KNOWLEDGE_DIR / "studio_examples" / name).read_text()) == []


@pytest.mark.parametrize("bad", [
    'import fs from "fs";',
    'import x from "../../../engine/secret";',
    'const a = require("child_process");',
    'const m = await import("node:fs");',
    'fetch("http://example.com");',
    "const r = Math.random();",
    "const t = Date.now();",
    "window.location.href;",
    "document.cookie;",
    "process.env.HOME;",
    "setTimeout(() => 0, 1);",
    "React.useEffect(() => {}, []);",
    'const s = { transition: "all 1s" };',
    "eval('1');",
    '<Img src={staticFile("x.png")} />;',
])
def test_banned_code_is_rejected(bad):
    assert design.code_issues(GOOD.replace("const { frame } = useScene();", "const { frame } = useScene();\n  " + bad)) or \
        design.code_issues(bad + "\n" + GOOD)


def test_scene_must_use_the_kit_and_default_export():
    assert any("studio kit" in i for i in design.code_issues(GOOD.replace('import { Shot, Spoken, useScene } from "@studio";', "")))
    assert any("export default" in i for i in design.code_issues(GOOD.replace("export default function Scene()", "function Scene()")))


def test_look_checks():
    ok = design.Look(bg="#0B0C10", bg2="#1A1C24", ink="#FFFFFF", muted="#A0A4B0", accent="#FFD400", accent2="#FF4D5E", display="Anton", body="Inter",
                     serif="Instrument Serif", grain=0.5)
    assert design.look_issues(ok) == []
    assert design.look_issues(ok.model_copy(update={"ink": "#333333"}))  # unreadable on bg
    assert design.look_issues(ok.model_copy(update={"display": "Comic Sans"}))
    assert design.look_issues(ok.model_copy(update={"accent": "yellow"}))


def test_cue_checks():
    words = [{"text": "Not", "f": 0, "end_f": 5, "key": True}, {"text": "pleasure.", "f": 5, "end_f": 20, "key": True}]
    cue = lambda **k: design.Cue(**({"role": "land", "at": "pleasure", "nth": 0, "offset_ms": 0} | k))  # noqa: E731
    assert design.cue_issues([cue(), cue(at="start", role="whoosh")], words) == []
    assert design.cue_issues([cue(at="happiness")], words)
    assert design.cue_issues([cue(role="boom")], words)


def test_still_frames_cover_arrival_keys_and_end():
    sc = {"duration_f": 120, "reveal_f": [], "words": [{"text": "a", "f": 10, "end_f": 20, "key": False}, {"text": "b", "f": 60, "end_f": 70, "key": True}]}
    fr = design.still_frames(sc)
    assert fr[0] == 3 and fr[-1] == 117 and 66 in fr and len(fr) <= design.STILLS_MAX


def test_materialise_points_the_kit_import_at_the_renderer(tmp_path, monkeypatch):
    monkeypatch.setattr(design, "_work_root", lambda: tmp_path)
    d = design.materialise("k", "s1", GOOD)
    assert '"../../../src/studio"' in (d / "scene.tsx").read_text() and "@studio" not in (d / "scene.tsx").read_text()
    assert "directedRoot(Scene)" in (d / "index.tsx").read_text()


def test_manifest_downgrades_a_scene_whose_file_fails_the_checks(tmp_path: Path):
    import json

    (tmp_path / "design").mkdir()
    (tmp_path / "design" / "a.tsx").write_text(GOOD)
    (tmp_path / "design" / "b.tsx").write_text(GOOD + "\nfetch('x');")
    (tmp_path / "design" / "manifest.json").write_text(json.dumps({"look": {}, "scenes": {
        "a": {"status": "ok", "sha": "stale"}, "b": {"status": "ok", "sha": "stale"}, "c": {"status": "ok", "sha": "x"}}}))
    m = design.load_manifest(tmp_path)
    assert m["scenes"]["a"]["status"] == "ok" and m["scenes"]["a"]["sha"] == design.code_sha(GOOD)  # a hand edit that passes is adopted
    assert m["scenes"]["b"]["status"] == "failed" and m["scenes"]["c"]["status"] == "failed"
