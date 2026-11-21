"""The spoken language is required, never auto-detected (a Hindi podcast was labelled English and translated)."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from reel import cli, config
from reel.brief import Brief
from reel.runner import StageContext
from reel.workspace import Workspace


@pytest.fixture
def no_pipeline(monkeypatch):
    """`reel run --analyse-only` with the pipeline faked: only what `_cmd_run` decides is under test."""
    from reel import runner

    calls = []
    monkeypatch.setattr(runner, "run_pipeline", lambda ws, stages, *, options=None, force=None: calls.append(options) or {"stages": {}})
    return calls


def _clip(tmp_path):
    clip = tmp_path / "talk.mp4"
    clip.write_bytes(b"\0")
    return clip


def test_run_without_a_language_fails_early_and_writes_nothing(tmp_path, no_pipeline, capsys):
    project = tmp_path / "p"
    assert cli.main(["run", str(_clip(tmp_path)), "--project", str(project), "--analyse-only"]) == 2
    err = capsys.readouterr().err
    assert "--language en|hi|hinglish" in err and "never auto-detected" in err
    assert not project.exists() and not no_pipeline  # no workspace, no run_options.json, no stage


def test_run_rejects_an_unknown_language(tmp_path, no_pipeline):
    with pytest.raises(SystemExit) as exc:
        cli.main(["run", str(_clip(tmp_path)), "--project", str(tmp_path / "p"), "--language", "fr"])
    assert exc.value.code == 2 and not no_pipeline


def test_run_records_the_language_given(tmp_path, no_pipeline):
    project = tmp_path / "p"
    assert cli.main(["run", str(_clip(tmp_path)), "--project", str(project), "--language", "hinglish", "--analyse-only"]) == 0
    assert json.loads((project / "run_options.json").read_text())["language"] == "hinglish"
    assert no_pipeline[-1]["language"] == "hinglish"


def test_the_brief_language_is_enough_and_is_not_copied(tmp_path, no_pipeline):
    brief = tmp_path / "brief.json"
    brief.write_text(json.dumps({"project": "p", "language": "hi"}))
    project = tmp_path / "p"
    assert cli.main(["run", str(_clip(tmp_path)), "--project", str(project), "--brief", str(brief), "--analyse-only"]) == 0
    assert json.loads((project / "run_options.json").read_text())["language"] is None  # perception reads the brief: old hashes unchanged


def test_a_rerun_keeps_the_language_the_project_recorded(tmp_path, no_pipeline):
    project = tmp_path / "p"
    project.mkdir()
    (project / "run_options.json").write_text(json.dumps({"input": "x", "language": "hi"}))
    assert cli.main(["run", str(_clip(tmp_path)), "--project", str(project), "--analyse-only"]) == 0
    assert json.loads((project / "run_options.json").read_text())["language"] == "hi"
    assert cli.main(["run", str(_clip(tmp_path)), "--project", str(project), "--language", "en", "--analyse-only"]) == 0
    assert json.loads((project / "run_options.json").read_text())["language"] == "en"  # the flag wins


def test_an_invalid_brief_is_refused_before_the_run(tmp_path, no_pipeline, capsys):
    brief = tmp_path / "brief.json"
    brief.write_text(json.dumps({"project": "p", "language": "auto"}))
    assert cli.main(["run", str(_clip(tmp_path)), "--project", str(tmp_path / "p"), "--brief", str(brief)]) == 2
    assert "brief" in capsys.readouterr().err and not no_pipeline


def test_perception_refuses_to_run_without_a_language(tmp_path):
    from reel.stages import perception

    ws = Workspace.create(tmp_path / "p")
    with pytest.raises(config.LanguageRequired, match="--language en\\|hi\\|hinglish"):
        perception.STAGE.run(StageContext(ws=ws, options={"input": "x"}))
    with pytest.raises(config.LanguageRequired, match="'fr'"):
        perception.STAGE.run(StageContext(ws=ws, options={"input": "x", "language": "fr"}))


def test_brief_language_is_checked_and_whisper_codes():
    assert Brief(project="p").language is None and Brief(project="p", language="hinglish").language == "hinglish"
    with pytest.raises(ValidationError, match="language"):
        Brief(project="p", language="auto")
    assert [config.whisper_language(x) for x in ("en", "hi", "hinglish")] == ["en", "hi", "hi"]
    assert set(config.LANGUAGES) == set(config.ASR_ENGINES)
    with pytest.raises(config.LanguageRequired):
        config.whisper_language(None)
