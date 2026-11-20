"""CLI commands for house styles (`reel style …`) and the gold-set manifest report (`reel manifest`).

Kept out of cli.py (one `register(sub)` line there) so parallel work on cli.py does not collide.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def _cmd_style_save(args: argparse.Namespace) -> int:
    from reel import styles
    from reel.workspace import Workspace

    ws = Workspace(Path(args.from_project).resolve())
    try:
        st = styles.from_project(ws, args.name, description=args.description or "", locked=args.lock or [])
        p = styles.save(st, shared=args.shared, overwrite=args.force)
    except (styles.StyleError, ValueError) as exc:
        print(f"error: {exc}")
        return 2
    print(f"saved style {st.name!r} → {p}" + (f" (locked: {', '.join(st.locked)})" if st.locked else ""))
    print(f'use it with "style": "{st.name}" in a brief')
    return 0


def _cmd_style_list(args: argparse.Namespace) -> int:
    from reel import styles

    rows = styles.list_styles()
    if not rows:
        print(f"no styles yet ({styles.user_dir()} or {styles.shared_dir()}); make one with `reel style save --from <project> --name <n>`")
    for r in rows:
        lock = f" · locked: {', '.join(r['locked'])}" if r["locked"] else ""
        print(f"{r['name']:<24} {r['scope']:<8}{' (shadowed)' if r['shadowed'] else ''} {r['description']}{lock}")
    return 0


def _cmd_style_show(args: argparse.Namespace) -> int:
    from reel import styles

    try:
        st = styles.load(args.name)
    except styles.StyleError as exc:
        print(f"error: {exc}")
        return 2
    print(f"# {styles.find(args.name)}")
    print(json.dumps(st.model_dump(exclude_none=True), indent=1, ensure_ascii=False))
    return 0


def _cmd_manifest(args: argparse.Namespace) -> int:
    from reel.evalh import harness
    from reel.evalh import manifest as mf

    path = Path(args.path) if args.path else harness.MANIFEST
    try:
        m = mf.load(path)
    except mf.ManifestError as exc:
        print(exc)
        return 2
    print(f"{path}: {len(m.get('reels') or [])} gold pairs")
    print(mf.report(m))
    return 0


def register(sub) -> None:
    p = sub.add_parser("style", help="reusable house styles (save from a reel you liked, list, show)")
    ssub = p.add_subparsers(dest="style_cmd", required=True)
    p = ssub.add_parser("save", help="save a project's finish choices as a named style")
    p.add_argument("--from", dest="from_project", required=True, help="the project folder of a reel you liked")
    p.add_argument("--name", required=True, help="e.g. finance-explainer")
    p.add_argument("--description", help="one line: what the style is for")
    p.add_argument("--lock", nargs="*", help="fields the validator enforces (e.g. caption_family look transitions)")
    p.add_argument("--shared", action="store_true", help="save to knowledge/styles/ (committed) instead of ~/.config/reel/styles/")
    p.add_argument("--force", action="store_true", help="replace an existing style of that name")
    p.set_defaults(func=_cmd_style_save)
    p = ssub.add_parser("list", help="personal and shared styles")
    p.set_defaults(func=_cmd_style_list)
    p = ssub.add_parser("show", help="print one style")
    p.add_argument("name")
    p.set_defaults(func=_cmd_style_show)

    p = sub.add_parser("manifest", help="gold-set manifest: check language/split, counts per language and split, ADR-0021 holdout gaps")
    p.add_argument("--path", help="manifest file (default eval/manifest.yaml)")
    p.set_defaults(func=_cmd_manifest)
