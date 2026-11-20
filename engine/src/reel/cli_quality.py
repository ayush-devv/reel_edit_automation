"""CLI pieces for the owner's labels and the Reviewer's calibration, kept out of cli.py (one register call there).

- `reel eval labels [--dir <eval>/labels] [--json]`: Sendable rate and Hold reasons by category.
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


def register(sub) -> None:
    ev = sub.choices["eval"]
    ev.add_argument("what", nargs="?", choices=["labels"], help="labels: summarise the owner's labels in eval/labels/")
    ev.add_argument("--dir", help="(labels) folder of label files (default: <eval root>/labels)")
    ev.add_argument("--json", action="store_true", help="(labels) print the summary as JSON")
    _chain(ev, "labels", _eval_labels)
