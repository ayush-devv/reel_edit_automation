"""Reviewer calibration per category against the owner's labels (priorities-design §4, ADR-0033 for gates).

For every project with both `qa/review.json` and `qa/owner_label.json`:
- the Reviewer *calls* a category when it reports a blocker/major issue there that would hold the reel (confidence
  `seen` or `measured`; `inferred` issues never hold, so they are counted separately);
- the owner *confirms* it when the label is Hold and ticks a reason that category maps to (CATEGORY_REASONS).

Per Reviewer category: precision = confirmed calls / calls, recall = confirmed calls / owner Holds with a mapped reason.
`can_block` is true only when precision ≥ MIN_PRECISION over at least MIN_REELS labelled reels with a review (and at
least MIN_CALLS calls in that category, so one lucky call cannot clear it). The
verdict uses it only behind $REEL_REVIEWER_CAN_BLOCK=1 (verdict.reviewer_blockable_categories).
Written to <eval root>/calibration/reviewer.json by `reel calibrate reviewer`.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from reel import labels
from reel.schemas.review import Category, Confidence, Review, Severity
from reel.workspace import atomic_write_json

MIN_REELS = 10
MIN_PRECISION = 0.7
MIN_CALLS = 3  # a precision from one or two calls says little: 1/1 is not "≥ 0.7" in any useful sense

# Reviewer issue category → the owner's label reasons that mean the same problem. A Reviewer category is confirmed when
# the owner ticks ANY of its reasons on a Hold.
#   visual: framing, colour, punch-ins and what is drawn on screen → the look, and graphics/titles
#   audio:  clipped words at cuts, clicks, and the SFX/music mix → cuts_audio and sound_music
#   brand:  brand colours, fonts, logo and tone show in the look and the graphics
# `other` maps to no category: it never confirms a call and is reported as unmatched.
CATEGORY_REASONS: dict[str, tuple[str, ...]] = {
    Category.hook.value: ("hook",),
    Category.story.value: ("story",),
    Category.pacing.value: ("pacing",),
    Category.captions.value: ("captions",),
    Category.visual.value: ("look", "graphics"),
    Category.audio.value: ("cuts_audio", "sound_music"),
    Category.brand.value: ("look", "graphics"),
}
HOLD_SEVERITIES = (Severity.blocker, Severity.major)


def default_path() -> Path:
    return labels.eval_root() / "calibration" / "reviewer.json"


def collect(projects_root: Path) -> list[dict]:
    """One row per project with a label and a readable review: the owner's label and the Reviewer's issues."""
    rows = []
    for qa_dir in sorted(projects_root.glob("*/qa")):
        lab = labels.read(qa_dir.parent)
        rp = qa_dir / "review.json"
        if lab is None or not rp.exists():
            continue
        try:
            review = Review.model_validate_json(rp.read_text())
        except ValueError:
            continue
        rows.append({"project": qa_dir.parent.name, "label": lab,
                     "issues": [{"category": i.category.value, "severity": i.severity.value, "confidence": i.confidence.value}
                                for i in review.issues], "reviewer_sendable": review.sendable})
    return rows


def _ratio(a: int, b: int) -> float | None:
    return round(a / b, 3) if b else None


def report(rows: list[dict]) -> dict:
    n = len(rows)
    cats = {}
    for cat, reasons in CATEGORY_REASONS.items():
        tp = fp = fn = inferred_calls = inferred_hits = 0
        for r in rows:
            owner = not r["label"]["sendable"] and bool(set(r["label"]["reasons"]) & set(reasons))
            hold_level = [i for i in r["issues"] if i["category"] == cat and i["severity"] in {s.value for s in HOLD_SEVERITIES}]
            called = any(i["confidence"] != Confidence.inferred.value for i in hold_level)
            if any(i["confidence"] == Confidence.inferred.value for i in hold_level):
                inferred_calls += 1
                inferred_hits += owner
            tp += called and owner
            fp += called and not owner
            fn += owner and not called
        precision = _ratio(tp, tp + fp)
        cats[cat] = {"reasons": list(reasons), "calls": tp + fp, "confirmed": tp, "false_alarms": fp, "missed": fn,
                     "precision": precision, "recall": _ratio(tp, tp + fn),
                     "inferred_calls": inferred_calls, "inferred_precision": _ratio(inferred_hits, inferred_calls),
                     "can_block": n >= MIN_REELS and tp + fp >= MIN_CALLS and precision is not None and precision >= MIN_PRECISION}
    holds = [r for r in rows if not r["label"]["sendable"]]
    return {"created": round(time.time(), 3), "labelled_reels": n, "owner_holds": len(holds),
            "rule": f"a category may block once its precision is ≥ {MIN_PRECISION} on ≥ {MIN_REELS} labelled reels "
                    f"(and ≥ {MIN_CALLS} calls); used only with REEL_REVIEWER_CAN_BLOCK=1",
            "mapping": {c: list(r) for c, r in CATEGORY_REASONS.items()},
            "categories": cats,
            "holds_with_unmapped_reasons_only": [r["project"] for r in holds if r["label"]["reasons"]
                                                 and not set(r["label"]["reasons"]) & {x for v in CATEGORY_REASONS.values() for x in v}],
            "projects": [r["project"] for r in rows]}


def run(projects_root: Path, out: Path | None = None) -> dict:
    rep = report(collect(projects_root))
    atomic_write_json(out or default_path(), rep)
    return rep


def load(path: Path | None = None) -> dict | None:
    try:
        return json.loads((path or default_path()).read_text())
    except (OSError, ValueError):
        return None


def blockable(rep: dict | None) -> set[str]:
    """Categories cleared to block; none without a report."""
    return {c for c, d in ((rep or {}).get("categories") or {}).items() if isinstance(d, dict) and d.get("can_block")}
