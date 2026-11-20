"""eval/manifest.yaml schema (language + split) and the ADR-0021 holdout report."""

import pytest
import yaml

from reel import config
from reel.evalh import manifest as mf


def _reel(i, lang="en", split="tuning"):
    return {"id": f"r{i}", "raw": f"samples/gold/r{i}/raw", "final": f"samples/gold/r{i}/final.mp4", "language": lang, "split": split}


def test_repo_manifest_is_valid_and_all_english_tuning():
    m = mf.load(config.EVAL_DIR / "manifest.yaml")
    assert m["reels"] and all(r["language"] == "en" and r["split"] == "tuning" for r in m["reels"])
    assert mf.counts(m)["en"] == {"tuning": len(m["reels"]), "holdout": 0}


def test_missing_or_unknown_language_and_split_are_rejected(tmp_path):
    bad = {"reels": [_reel(1), {**_reel(2), "language": "fr"}, {k: v for k, v in _reel(3).items() if k != "split"},
                     {**_reel(4), "split": "test"}, _reel(1)]}
    probs = mf.problems(bad)
    assert any("r2: language 'fr'" in p for p in probs)
    assert any("r3: split None" in p for p in probs)
    assert any("r4: split 'test'" in p for p in probs)
    assert any("r1: listed twice" in p for p in probs)
    p = tmp_path / "manifest.yaml"
    p.write_text(yaml.safe_dump(bad))
    with pytest.raises(mf.ManifestError, match="r2: language"):
        mf.load(p)


def test_holdout_gaps_per_language():
    six_en = {"reels": [_reel(i) for i in range(6)]}
    gaps = mf.holdout_gaps(six_en)
    assert any("0/6" in g for g in gaps) and any(g.startswith("en: 0/2") for g in gaps)
    assert any("no Hindi/Hinglish gold pairs yet" in g for g in gaps)
    mixed = {"reels": [_reel(i, "en", "holdout") for i in range(2)] + [_reel(10 + i, "hinglish", "holdout") for i in range(3)]
             + [_reel(20, "hi", "holdout"), _reel(21, "hi", "tuning")] + [_reel(30 + i) for i in range(4)]}
    gaps = mf.holdout_gaps(mixed)
    assert gaps == ["hi: 1/2 held-out reels — hold out 1 more hi pair(s)"]
    mixed["reels"][-1] = _reel(99, "hi", "holdout")
    assert mf.holdout_gaps(mixed) == []
    assert "ADR-0021 holdout rule: met" in mf.report(mixed)


def test_run_eval_refuses_an_invalid_manifest(tmp_path, monkeypatch):
    from reel.evalh import harness

    monkeypatch.setattr(harness, "MANIFEST", tmp_path / "manifest.yaml")
    harness.MANIFEST.write_text(yaml.safe_dump({"reels": [{**_reel(1), "language": None}]}))
    with pytest.raises(mf.ManifestError, match="language None"):
        harness.run_eval("tuning")


def test_init_manifest_takes_language_from_source_json(tmp_path, monkeypatch):
    import json

    from reel.evalh import harness

    d = tmp_path / "gold" / "chan_abc"
    (d / "raw").mkdir(parents=True)
    (d / "source.json").write_text(json.dumps({"language": "hinglish", "channel": "@chan"}))
    monkeypatch.setattr(harness, "GOLD_DIR", tmp_path / "gold")
    monkeypatch.setattr(harness, "MANIFEST", tmp_path / "eval" / "manifest.yaml")
    monkeypatch.setattr(config, "EVAL_DIR", tmp_path / "eval")
    m = harness.init_manifest()
    assert m["reels"][0]["language"] == "hinglish" and not mf.problems(m)
