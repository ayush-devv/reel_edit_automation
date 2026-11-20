"""eval/manifest.yaml: schema check and the per-language / per-split counts (ADR-0021, ADR-0031).

Every reel carries `language: en | hi | hinglish` and `split: tuning | holdout`. The release rule
(ADR-0021, priorities-design §3): a holdout of 6 reels, and at least 2 held-out reels for every language
the set contains (plus ≥ 2 Hindi/Hinglish in all, the release lock harness/catalog already apply).
"""

from __future__ import annotations

from pathlib import Path

import yaml

LANGUAGES = ("en", "hi", "hinglish")
SPLITS = ("tuning", "holdout")
HOLDOUT_TOTAL = 6
HOLDOUT_PER_LANGUAGE = 2
HOLDOUT_MIN_HI_HINGLISH = 2


class ManifestError(ValueError):
    pass


def problems(manifest: dict) -> list[str]:
    """Every schema problem in a loaded manifest (empty list = valid)."""
    out: list[str] = []
    reels = manifest.get("reels")
    if reels is None:
        return []  # an empty manifest (no gold pairs yet) is valid
    if not isinstance(reels, list):
        return ["`reels` must be a list"]
    seen: set[str] = set()
    for n, r in enumerate(reels):
        if not isinstance(r, dict) or not r.get("id"):
            out.append(f"reels[{n}]: needs an `id`")
            continue
        rid = r["id"]
        if rid in seen:
            out.append(f"{rid}: listed twice")
        seen.add(rid)
        if r.get("language") not in LANGUAGES:
            out.append(f"{rid}: language {r.get('language')!r} must be one of {', '.join(LANGUAGES)}")
        if r.get("split") not in SPLITS:
            out.append(f"{rid}: split {r.get('split')!r} must be one of {', '.join(SPLITS)}")
        if not r.get("raw"):
            out.append(f"{rid}: needs `raw`")
    return out


def validate(manifest: dict) -> dict:
    bad = problems(manifest)
    if bad:
        raise ManifestError("eval/manifest.yaml is invalid:\n  " + "\n  ".join(bad))
    return manifest


def load(path: Path) -> dict:
    """Read and validate the manifest (ManifestError lists every problem at once)."""
    data = yaml.safe_load(Path(path).read_text()) or {}
    if not isinstance(data, dict):
        raise ManifestError(f"{path}: expected a mapping with `reels`")
    return validate(data)


def counts(manifest: dict) -> dict[str, dict[str, int]]:
    """{language: {tuning: n, holdout: n}} for every language in LANGUAGES (zeros included)."""
    out = {lang: {s: 0 for s in SPLITS} for lang in LANGUAGES}
    for r in manifest.get("reels") or []:
        lang, split = r.get("language"), r.get("split")
        if lang in out and split in SPLITS:
            out[lang][split] += 1
    return out


def holdout_gaps(manifest: dict) -> list[str]:
    """What the holdout still lacks under ADR-0021 (empty = the rule is met)."""
    c = counts(manifest)
    present = [lang for lang in LANGUAGES if sum(c[lang].values())]
    gaps = []
    total = sum(c[lang]["holdout"] for lang in LANGUAGES)
    if total < HOLDOUT_TOTAL:
        gaps.append(f"holdout has {total}/{HOLDOUT_TOTAL} reels: add {HOLDOUT_TOTAL - total} more")
    for lang in present:
        h = c[lang]["holdout"]
        if h < HOLDOUT_PER_LANGUAGE:
            gaps.append(f"{lang}: {h}/{HOLDOUT_PER_LANGUAGE} held-out reels — hold out {HOLDOUT_PER_LANGUAGE - h} more {lang} pair(s)")
    hi = c["hi"]["holdout"] + c["hinglish"]["holdout"]
    if hi < HOLDOUT_MIN_HI_HINGLISH:
        gaps.append(f"hi + hinglish: {hi}/{HOLDOUT_MIN_HI_HINGLISH} held-out reels (ADR-0021 release lock) — "
                    + ("no Hindi/Hinglish gold pairs yet" if not (sum(c["hi"].values()) + sum(c["hinglish"].values())) else "hold out more"))
    return gaps


def report(manifest: dict) -> str:
    c = counts(manifest)
    lines = ["language   tuning  holdout", *(f"{lang:<10} {c[lang]['tuning']:>6}  {c[lang]['holdout']:>7}" for lang in LANGUAGES)]
    gaps = holdout_gaps(manifest)
    lines += ["", "ADR-0021 holdout rule: " + ("met" if not gaps else "NOT met"), *(f"  - {g}" for g in gaps)]
    return "\n".join(lines)
