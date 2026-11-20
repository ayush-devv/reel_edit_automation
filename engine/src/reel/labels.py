"""The owner's Sendable/Hold labels with reasons (docs/product/priorities-design.md §2a).

A label lives in `<project>/qa/owner_label.json` `{"sendable", "reasons", "note"}` (older labels have no `reasons`) and
is copied, without media, to `<eval root>/labels/<project id>.json` so the gold labels can be committed. The eval root
is `$REEL_EVAL_ROOT` when set, else the repo's `eval/` folder (the Studio passes its own default).
`reel eval labels` summarises them: the Sendable rate and the Hold reasons by category.
"""

from __future__ import annotations

import json
import os
import re
import time
from collections import Counter
from pathlib import Path

from reel import config
from reel.workspace import atomic_write_json

# What is wrong with a reel: problems only, never what was good (a Hold ticks every problem; a Sendable may tick small
# ones). Fixed set: the calibration maps Reviewer categories onto these (reviewer_cal.py).
REASONS = ("hook", "story", "pacing", "cuts_audio", "captions", "graphics", "look", "sound_music", "other")
REASON_TEXT = {"hook": "Hook", "story": "Story", "pacing": "Pacing", "cuts_audio": "Cuts / clipped audio", "captions": "Captions",
               "graphics": "Graphics / titles", "look": "Look / framing", "sound_music": "Sound effects / music", "other": "Other"}
MAX_NOTE = 4000


class LabelError(ValueError):
    pass


def eval_root(default: Path | None = None) -> Path:
    v = os.environ.get("REEL_EVAL_ROOT")
    return Path(v).expanduser().resolve() if v else (default or config.EVAL_DIR)


def clean_reasons(reasons) -> list[str]:
    """Validated, de-duplicated, in the fixed order. Accepts a list or a comma-separated string."""
    if isinstance(reasons, str):
        reasons = [r for r in re.split(r"[,\s]+", reasons) if r]
    bad = [r for r in reasons or [] if r not in REASONS]
    if bad:
        raise LabelError(f"unknown reason(s) {', '.join(map(str, bad))}; choose from {', '.join(REASONS)}")
    return [r for r in REASONS if r in set(reasons or [])]


def write(project_dir: Path, sendable: bool, reasons=(), note: str = "", *, eval_dir: Path | None = None) -> dict:
    """Write qa/owner_label.json and its copy in <eval root>/labels/. Returns the stored label."""
    note = note or ""
    if len(note) > MAX_NOTE:
        raise LabelError(f"the note is longer than {MAX_NOTE} characters")
    label = {"sendable": bool(sendable), "reasons": clean_reasons(reasons), "note": note}
    atomic_write_json(project_dir / "qa" / "owner_label.json", label)
    labels_dir = (eval_dir or eval_root()) / "labels"
    labels_dir.mkdir(parents=True, exist_ok=True)
    atomic_write_json(labels_dir / f"{project_dir.name}.json", {"project": project_dir.name, **label, "at": round(time.time(), 3)})
    return label


def normalise(raw: dict | None) -> dict | None:
    """A stored label in today's shape (older ones lack `reasons`; unknown reasons are dropped, not fatal)."""
    if not isinstance(raw, dict) or "sendable" not in raw:
        return None
    reasons = [r for r in REASONS if r in set(raw.get("reasons") or [])]
    return {"sendable": bool(raw["sendable"]), "reasons": reasons, "note": str(raw.get("note") or "")}


def read(project_dir: Path) -> dict | None:
    try:
        return normalise(json.loads((project_dir / "qa" / "owner_label.json").read_text()))
    except (OSError, ValueError):
        return None


def load_dir(labels_dir: Path) -> dict[str, dict]:
    """project id → label, from <eval root>/labels/*.json (unreadable files are skipped)."""
    out = {}
    for f in sorted(labels_dir.glob("*.json")) if labels_dir.is_dir() else []:
        try:
            lab = normalise(json.loads(f.read_text()))
        except (OSError, ValueError):
            lab = None
        if lab is not None:
            out[f.stem] = lab
    return out


def summary(labels: dict[str, dict]) -> dict:
    n = len(labels)
    good = [p for p, lab in labels.items() if lab["sendable"]]
    hold = [p for p, lab in labels.items() if not lab["sendable"]]
    reasons = Counter(r for p in hold for r in labels[p]["reasons"])
    return {"labels": n, "sendable": len(good), "hold": len(hold),
            "sendable_rate": round(len(good) / n, 3) if n else None,
            "hold_reasons": {r: reasons[r] for r in REASONS if reasons[r]},
            "hold_without_reason": [p for p in hold if not labels[p]["reasons"]],
            "projects": {p: labels[p] for p in sorted(labels)}}


def summary_text(s: dict) -> str:
    if not s["labels"]:
        return "no labels yet (label reels in Studio, or `reel label --project <p> --sendable yes|no --reasons a,b`)"
    lines = [f"{s['labels']} labelled reel(s): {s['sendable']} Sendable, {s['hold']} Hold "
             f"(Sendable rate {s['sendable_rate']:.0%})"]
    if s["hold"]:
        lines.append("Hold reasons (a reel can have several):")
        lines += [f"  {REASON_TEXT[r]:<24} {c:>3}  ({c / s['hold']:.0%} of Holds)" for r, c in
                  sorted(s["hold_reasons"].items(), key=lambda kv: (-kv[1], REASONS.index(kv[0])))]
        if s["hold_without_reason"]:
            lines.append(f"  no reason given: {', '.join(s['hold_without_reason'])}")
    return "\n".join(lines)
