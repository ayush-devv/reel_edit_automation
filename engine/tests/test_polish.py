"""engine/polish (after the coverage-first trial, docs/product/coverage-first.md §9): scene-file cleanup and `reel clean`,
captions kept for every word an element doesn't show, and the stricter stock b-roll relevance check."""

from pathlib import Path

from reel import cli, scene_kit
from reel.compile import compile_timeline

from test_coverage_first import _scene
from test_plan_compile import CLIPS, FPS, IDX, WORDS, _finish, _story

# ------------------------------------------------------------------ 4. scene files: cleanup after composite, `reel clean`

KEEP_OUT = ("source/talk.mp4", "mezz/c01.mov", "plan/finish.json", "plan/story.json", "render/base.mov", "render/overlay.mov",
            "render/final.mp4", "export/reel.mp4", "broll/mezz/b_1.mov", "render/stems/dialogue.wav")


def _project(tmp_path: Path) -> tuple[Path, object, list[Path], list[Path]]:
    """A project folder: a timeline with one designed scene, its render + stamp, two older scene renders (+ stamps, a
    crashed render's props file), an in-flight tmp render, and every kind of file that must never be touched."""
    root = tmp_path / "proj"
    tl = compile_timeline(_story(), _finish(scenes=[_scene()]), WORDS, CLIPS, FPS, IDX)
    (root / "timeline").mkdir(parents=True)
    (root / "timeline" / "timeline.json").write_text(tl.model_dump_json())
    used = root / tl.assets[tl.designed[0].asset].uri
    kept = [used, used.with_suffix(".json")]
    stale = []
    for h in ("0" * 20, "ab" * 10):
        stale += [root / scene_kit.DIR / f"{h}.mov", root / scene_kit.DIR / f"{h}.json"]
    stale.append(root / scene_kit.DIR / f"{'cd' * 10}.props.json")
    others = [root / p for p in KEEP_OUT] + [root / scene_kit.DIR / f".{'ef' * 10}.tmp.mov", root / scene_kit.DIR / "notes.txt"]
    for f in kept + stale + others:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x" * 1000)
    return root, tl, kept + others, stale


def test_clean_lists_only_scene_files_the_timeline_no_longer_names_and_deletes_them_with_apply(tmp_path):
    root, _tl, keep, stale = _project(tmp_path)
    dry = scene_kit.clean(root, apply=False)
    assert sorted(dry["files"]) == sorted(str(f.relative_to(root.resolve())) for f in stale)
    assert dry["bytes"] == 1000 * len(stale) and not dry["deleted"]
    assert all(f.exists() for f in keep + stale)  # a dry run deletes nothing
    done = scene_kit.clean(root, apply=True)
    assert done["deleted"] and done["files"] == dry["files"]
    assert not any(f.exists() for f in stale)
    assert all(f.exists() for f in keep)  # the scene still used, its stamp, tmp renders, sources, mezzanine, plans, outputs
    assert scene_kit.clean(root, apply=True)["files"] == []


def test_clean_deletes_nothing_without_a_readable_timeline(tmp_path):
    root, _tl, keep, stale = _project(tmp_path)
    (root / "timeline" / "timeline.json").write_text("{not json")
    res = scene_kit.clean(root, apply=True)
    assert res["skipped"] and res["files"] == [] and all(f.exists() for f in keep + stale)
    (root / "timeline" / "timeline.json").unlink()
    assert scene_kit.clean(root, apply=True)["skipped"] and all(f.exists() for f in keep + stale)


def test_clean_never_follows_a_symlink_out_of_the_scene_folder(tmp_path):
    root, _tl, _keep, _stale = _project(tmp_path)
    outside = tmp_path / "elsewhere.mov"
    outside.write_bytes(b"precious")
    (root / scene_kit.DIR / f"{'12' * 10}.mov").symlink_to(outside)
    scene_kit.clean(root, apply=True)
    assert outside.read_bytes() == b"precious"


def test_reel_clean_is_a_dry_run_unless_yes(tmp_path, capsys):
    root, _tl, keep, stale = _project(tmp_path)
    assert cli.main(["clean", str(root)]) == 0
    out = capsys.readouterr().out
    assert "would delete 5 unused scene file(s)" in out and "--yes" in out
    assert all(f.exists() for f in stale)
    assert cli.main(["clean", str(root), "--yes"]) == 0
    assert "deleted 5 unused scene file(s)" in capsys.readouterr().out
    assert not any(f.exists() for f in stale) and all(f.exists() for f in keep)
    assert cli.main(["clean", str(root)]) == 0 and "nothing to clean" in capsys.readouterr().out
    (root / "timeline" / "timeline.json").unlink()
    assert cli.main(["clean", str(root), "--yes"]) == 1 and "nothing cleaned" in capsys.readouterr().out


def test_a_successful_composite_removes_the_unused_scene_files(tmp_path, monkeypatch):
    from reel import overlay
    from reel.runner import StageContext
    from reel.stages import edit
    from reel.workspace import Workspace

    root, _tl, keep, stale = _project(tmp_path)

    def fake_composite(tl, base, ov, out, behind=None):
        out.write_bytes(b"final")
        return {"composite_s": 0.1}

    monkeypatch.setattr(overlay, "composite", fake_composite)
    meta = edit._composite(StageContext(ws=Workspace(root), options={}))
    assert meta["scenes_cleaned"] == {"files": 5, "mb": 0.0}
    assert not any(f.exists() for f in stale) and all(f.exists() for f in keep)
    assert (root / "export" / "reel.mp4").read_bytes() == b"final"


def test_a_failing_cleanup_never_fails_the_composite(tmp_path, monkeypatch):
    from reel import overlay
    from reel.runner import StageContext
    from reel.stages import edit
    from reel.workspace import Workspace

    root, _tl, _keep, stale = _project(tmp_path)
    monkeypatch.setattr(overlay, "composite", lambda tl, base, ov, out, behind=None: out.write_bytes(b"final") and {})

    def boom(*a, **k):
        raise OSError("disk says no")

    monkeypatch.setattr(scene_kit, "clean", boom)
    meta = edit._composite(StageContext(ws=Workspace(root), options={}))
    assert "scenes_cleaned" not in meta and all(f.exists() for f in stale)
