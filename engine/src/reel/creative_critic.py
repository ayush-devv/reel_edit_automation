"""The creative critic: the Reviewer's taste notes for styles with `creative_review` on (coverage-first).

The Reviewer already looks at the finished reel's contact sheets and cut strips. For a style that enables it, the same call
also returns `creative` notes (schemas.review.CreativeReview) judged against the style and the decoded reference reels:
show-don't-tell coverage, the hook visual in 1 s, rhythm and variety, one design system, motion quality, scene fit, clutter.
Each note cites a timecode and the still or strip it rests on.

They are taste notes: they never hold a reel, never join the fix request, and never trigger a revision (quality-harness v2:
taste is evidence, not a blind self-revision trigger). They are stored in qa/creative.json, apart from qa/review.json, so
the Review schema and every reel without the style are unchanged. The owner reads them next to their own judgement; the
engine's maintainers use them to improve the finish context, the examples and the scene kit.
"""

from __future__ import annotations

import json
from pathlib import Path

from reel import config

PROMPT_ADD = (" This style also asks for your creative critique: read the section \"Creative critic\" at the end of qa/review_input.md and "
              "fill `creative_summary` and `creative` as it says. Creative notes are taste notes for the owner; they never change the verdict.")


def enabled(style) -> bool:
    return bool(getattr(style, "creative_review", False))


def refs() -> dict:
    p = config.KNOWLEDGE_DIR / "coverage_refs.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return {}


def input_section(tl, style) -> list[str]:
    """The part of qa/review_input.md the critic works from: the style's targets, the measured coverage, the scenes, the
    reference table and the aspects to judge."""
    from reel import coverage, qa
    from reel import timebase as tb

    fps = tb.parse_rate(tl.fps)
    cov = coverage.picture_coverage(tl)
    lines = ["", "## Creative critic (taste notes: they never change the verdict)", "",
             f"House style `{style.name}`: {style.description}", "",
             f"Measured coverage of this reel: {coverage.summary_line(cov)}.",
             f"Style targets: {json.dumps(coverage.targets(style))}.", ""]
    if tl.designed:
        lines.append("Designed scenes (full-screen, the voice continues under them):")
        lines += [f"- {qa.tc(ev.start_f, fps)}–{qa.tc(ev.end_f, fps)} {ev.kind} ({ev.style})" + (f": “{ev.text}”" if ev.text else "")
                  + (f" items {ev.items}" if ev.items else "") for ev in tl.designed]
    brolls = [c for c in tl.video if c.id.startswith("br_")]
    if brolls:
        lines.append("Full-frame b-roll: " + ", ".join(f"{qa.tc(c.at_f, fps)}–{qa.tc(c.at_f + c.dur_f, fps)} {c.asset}" for c in brolls))
    lines.append("Speaker stretches: " + ", ".join(f"{a:.1f}–{b:.1f} s" for a, b in cov["talking_head"]))
    table = refs().get("references") or {}
    if table:
        lines += ["", "Decoded reference reels (the owner's taste; same metric):", "", "| reel | speaker share | longest talking head | cuts/min |", "|---|---|---|---|"]
        lines += [f"| {k} | {v['speaker_share']:.0%} | {v['longest_talking_head_s']:.1f} s | {v.get('cuts_per_min')} |" for k, v in sorted(table.items())]
    lines += ["", "Judge like a senior motion designer who knows those references. One note per real observation (good or weak), 4–10 "
              "notes in all, each with `at` (timecode or range), `evidence` (the contact sheet or cut strip and timecode), a concrete "
              "`suggestion`, and `good` true when it works and should be kept. Aspects:",
              "- `show_dont_tell`: is each line shown (scene, b-roll, the speaker at the right moment), or only captioned?",
              "- `hook_visual`: does the opening picture land within 1 s, before the words do?",
              "- `rhythm_variety`: does the picture change on the beat of the speech; no three identical scenes or treatments in a row?",
              "- `design_system`: one consistent system of type, colour and motion across speaker shots and scenes?",
              "- `motion_quality`: eased entrances, nothing static longer than about 1.5 s, no jarring pops?",
              "- `scene_fit`: does each scene fit what the line means (a number for a number, things for things), or is it decoration?",
              "- `clutter`: one focal point at a time; nothing fighting the words?",
              "`creative_summary`: two or three sentences: how close this is to the references and the single biggest gap."]
    return lines


def split(review) -> tuple[object, dict | None]:
    """(the plain Review stored in qa/review.json, the creative part for qa/creative.json or None)."""
    from reel.schemas.review import CreativeReview, Review

    if not isinstance(review, CreativeReview):
        return review, None
    d = review.model_dump(mode="json")
    creative = {"summary": d.pop("creative_summary"), "notes": d.pop("creative")}
    return Review.model_validate(d), creative


def load(ws_root: Path) -> dict | None:
    p = Path(ws_root) / "qa" / "creative.json"
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def md(creative: dict | None) -> list[str]:
    if not creative:
        return []
    out = ["## Creative critic (taste notes: never auto-fixed, never blocking)", "", creative.get("summary", ""), ""]
    for n in creative.get("notes", []):
        out.append(f"- {'✓' if n.get('good') else '△'} **{n.get('aspect')}** at {n.get('at') or '—'}: {n.get('note')} → {n.get('suggestion')}"
                   + (f" _Evidence: {n['evidence']}_" if n.get("evidence") else ""))
    return out + [""]
