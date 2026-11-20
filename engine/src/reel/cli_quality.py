"""CLI pieces for the owner's labels and the Reviewer's calibration, kept out of cli.py (one register call there).

- `reel eval labels [--dir <eval>/labels] [--json]`: Sendable rate and Hold reasons by category.
- `reel calibrate reviewer [--projects projects] [--out file]`: Reviewer precision/recall per category vs the owner's
  label reasons → <eval root>/calibration/reviewer.json (reviewer_cal.py).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def _chain(parser: argparse.ArgumentParser, word: str, handler) -> None:
    """Let an existing command take an optional first word (`reel eval labels`) without touching its own handler."""
    orig = parser.get_default("func")
    parser.set_defaults(func=lambda a: handler(a) if getattr(a, "what", None) == word else orig(a))


def _eval_labels(args: argparse.Namespace) -> int:
    from reel import labels

    d = Path(args.dir).resolve() if args.dir else labels.eval_root() / "labels"
    s = labels.summary(labels.load_dir(d))
    print(json.dumps(s, indent=2) if args.json else labels.summary_text(s))
    return 0


def _calibrate_reviewer(args: argparse.Namespace) -> int:
    from reel import reviewer_cal

    out = Path(args.out).resolve() if args.out else reviewer_cal.default_path()
    rep = reviewer_cal.run(Path(args.projects).resolve(), out)
    print(f"{rep['labelled_reels']} labelled reel(s) with a review, {rep['owner_holds']} Hold; {rep['rule']}")
    for cat, d in rep["categories"].items():
        pr = "—" if d["precision"] is None else f"{d['precision']:.2f}"
        rc = "—" if d["recall"] is None else f"{d['recall']:.2f}"
        print(f"  {cat:<9} → {'/'.join(d['reasons']):<22} calls {d['calls']:>3}  precision {pr:>4}  recall {rc:>4}  "
              f"inferred {d['inferred_calls']:>2}  {'CAN BLOCK' if d['can_block'] else ''}")
    print(f"written: {out}")
    return 0


def register(sub) -> None:
    cal = sub.choices["calibrate"]
    cal.add_argument("what", nargs="?", choices=["reviewer"],
                     help="reviewer: per-category precision/recall of the Reviewer vs owner label reasons → eval/calibration/reviewer.json")
    _chain(cal, "reviewer", _calibrate_reviewer)

    ev = sub.choices["eval"]
    ev.add_argument("what", nargs="?", choices=["labels"], help="labels: summarise the owner's labels in eval/labels/")
    ev.add_argument("--dir", help="(labels) folder of label files (default: <eval root>/labels)")
    ev.add_argument("--json", action="store_true", help="(labels) print the summary as JSON")
    _chain(ev, "labels", _eval_labels)
