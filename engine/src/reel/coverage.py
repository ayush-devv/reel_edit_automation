"""What the verdict did NOT check (roadmap 4.2; harness comparison §4 idea 6, "unknown is not missing").

Decided by code from the stored QA results (qa/gates.json, qa/review.json), never from a Claude claim, and kept out of
the QA stage's fingerprint (verdict.py / qa.py / cuts.py): adding this changes no hash, so no project re-buys a Reviewer
call. Three lists:
- not_measured: a check that ran but couldn't measure (no reference, no face, decode failure). It is shown as a problem
  to look at, never as a pass (these gates already return ok=False in warn mode);
- partial: a check that skipped some of what it should look at (`measured.skipped`);
- never: what no gate looks at, so the owner knows where their own eyes are needed.
"""

from __future__ import annotations

import json
from pathlib import Path

NOT_MEASURED_MARKS = ("not measured", "could not", "couldn't", "unmeasured", "no reference", "not available", "failed to")

NEVER_CHECKED = [
    "whether the story is interesting or persuasive for this audience",
    "whether the music suits the client (taste), beyond loudness and ducking",
    "comic and emotional timing (a joke landing, a pause for effect)",
    "whether a claim in the speech is true (only the brief's banned claims are checked)",
    "how the reel looks on the client's own phone and in their feed",
]


def _read(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def report(ws: Path) -> dict | None:
    gates = _read(Path(ws) / "qa" / "gates.json")
    if gates is None:
        return None
    not_measured, partial = [], []
    for g in gates:
        detail = str(g.get("detail") or "")
        if any(m in detail.casefold() for m in NOT_MEASURED_MARKS):
            not_measured.append({"gate": g.get("gate"), "why": detail})
            continue
        skipped = (g.get("measured") or {}).get("skipped") or []
        if skipped:
            partial.append({"gate": g.get("gate"), "skipped": len(skipped), "why": f"{len(skipped)} item(s) couldn't be checked"})
    review = (Path(ws) / "qa" / "review.json").exists()
    if not review:
        not_measured.append({"gate": "reviewer", "why": "no Reviewer look at this render (QA ran with --skip-review)"})
    return {"not_measured": not_measured, "partial": partial, "never": NEVER_CHECKED, "reviewer": review}


def lines(rep: dict | None) -> list[str]:
    """Plain lines for a terminal or a reply."""
    if not rep:
        return []
    out = [f"couldn't check {x['gate']}: {x['why']}" for x in rep["not_measured"]]
    out += [f"{x['gate']}: {x['why']}" for x in rep["partial"]]
    return out


def reply_tail(ws: Path) -> str:
    rep = report(ws)
    n = len((rep or {}).get("not_measured", [])) + len((rep or {}).get("partial", []))
    return f"; {n} check(s) couldn't run fully: look at those yourself" if n else ""


# ====================================================================== picture coverage (coverage-first)
# How much of a reel shows the speaker, measured from timeline.json (docs/product/coverage-first.md §2). The same numbers
# drive the finish validator (on a compiled plan), the `coverage` QA gate (on the compiled timeline), `reel coverage` and
# the reference table (knowledge/coverage_refs.json, from the decoded reference reels).
#
# - speaker frame: the speaker's camera is visible, unblurred, over at least half the frame. Not speaker: full-frame b-roll,
#   a designed scene, a blurred backdrop (blur / blur_dim) under a card, an opaque full-screen card (text_card). Still
#   speaker: picture-in-picture cards, a dimmed backdrop, split screens, cut-outs (the person stays), overlay graphics.
# - talking-head stretch: consecutive speaker frames, across jump cuts (a cut between two speaker shots is not a cutaway).
# - picture cut: the picture changes source: a cut between base shots (not a seamless join of one take), or a cutaway's
#   in/out. Base cuts hidden under a cutaway are not seen and don't count.

OPAQUE_CARDS = {"text_card"}  # graphics that paint the whole frame (style clear = no plate: its backdrop decides)


def picture_coverage(tl) -> dict:
    """{duration_s, speaker_share, speaker_s, longest_talking_head_s, talking_head (stretches [start_s, end_s]), cuts,
    cuts_per_min, non_speaker {source: {count, s}}, scene_kinds {kind: n}} for a Timeline."""
    from fractions import Fraction

    from reel import render
    from reel import timebase as tb

    fps = tb.parse_rate(tl.fps)
    total = tl.duration_f
    label: list[str] = [""] * total  # what is on screen per frame
    src: list[str] = ["speaker"] * total
    base = sorted((c for c in tl.video if c.id.startswith("v_")), key=lambda c: c.at_f)
    joins = render.continuous_joins(base)
    take = 0
    for k, c in enumerate(base):
        take += k not in joins  # a seamless join keeps the same take: no picture change
        for f in range(max(0, c.at_f), min(total, c.at_f + c.dur_f)):
            label[f] = f"take{take}"
    non: dict[str, dict] = {}
    kinds: dict[str, int] = {}
    scene_kind = {f"sc_{ev.id}": ev.kind for ev in getattr(tl, "designed", [])}

    def cover(a: int, b: int, what: str, lab: str | None, key: str) -> None:
        a, b = max(0, a), min(total, b)
        if b <= a:
            return
        e = non.setdefault(what, {"count": 0, "s": 0.0, "ids": []})
        e["count"] += 1
        e["ids"].append(key)
        for f in range(a, b):
            src[f] = what
            if lab is not None:
                label[f] = lab
    for c in tl.video:
        if c.id.startswith("br_"):
            cover(c.at_f, c.at_f + c.dur_f, "broll", c.id, c.id)
        elif c.id.startswith("sc_"):
            cover(c.at_f, c.at_f + c.dur_f, "scene", c.id, c.id)
            kinds[scene_kind.get(c.id, "?")] = kinds.get(scene_kind.get(c.id, "?"), 0) + 1
    for b in getattr(tl, "backdrops", []):
        if b.mode in ("blur", "blur_dim"):
            cover(b.start_f, b.end_f, "backdrop_card", None, b.id)
    for g in tl.graphics:
        if g.kind in OPAQUE_CARDS and g.style != "clear":
            cover(g.start_f, g.end_f, "card", None, g.id)
    for e in non.values():
        e["s"] = 0.0
    for f in range(total):
        if src[f] != "speaker":
            non[src[f]]["s"] += 1
    sec = lambda n: float(Fraction(n) / fps)  # noqa: E731
    for e in non.values():
        e["s"] = round(sec(int(e["s"])), 2)
    stretches, run0 = [], None
    for f in range(total + 1):
        on = f < total and src[f] == "speaker"
        if on and run0 is None:
            run0 = f
        elif not on and run0 is not None:
            stretches.append((run0, f))
            run0 = None
    cuts = sum(1 for f in range(1, total) if label[f] != label[f - 1])
    dur = sec(total)
    speaker_f = sum(1 for s in src if s == "speaker")
    return {"duration_s": round(dur, 2), "speaker_share": round(speaker_f / total, 3) if total else 0.0, "speaker_s": round(sec(speaker_f), 2),
            "longest_talking_head_s": round(max((sec(b - a) for a, b in stretches), default=0.0), 2),
            "talking_head": [[round(sec(a), 2), round(sec(b), 2)] for a, b in stretches], "talking_head_f": [list(x) for x in stretches],
            "cuts": cuts, "cuts_per_min": round(cuts / (dur / 60), 1) if dur else 0.0, "non_speaker": non, "scene_kinds": kinds}


def targets(style) -> dict:
    """The style's coverage targets ({} when it sets none: no coverage rules for it)."""
    if style is None:
        return {}
    out = {k: getattr(style, k, None) for k in ("max_speaker_share", "max_talking_head_s", "min_cuts_per_min")}
    return {k: v for k, v in out.items() if v is not None}


def misses(cov: dict, tg: dict) -> list[str]:
    """What misses the targets, in plain words ([] = meets them all)."""
    out = []
    if "max_speaker_share" in tg and cov["speaker_share"] > tg["max_speaker_share"] + 1e-9:
        out.append(f"speaker share {cov['speaker_share']:.0%} > {tg['max_speaker_share']:.0%}")
    if "max_talking_head_s" in tg and cov["longest_talking_head_s"] > tg["max_talking_head_s"] + 1e-9:
        out.append(f"longest talking head {cov['longest_talking_head_s']:.1f} s > {tg['max_talking_head_s']:.1f} s")
    if "min_cuts_per_min" in tg and cov["cuts_per_min"] < tg["min_cuts_per_min"] - 1e-9:
        out.append(f"{cov['cuts_per_min']:.1f} cuts/min < {tg['min_cuts_per_min']:.0f}")
    return out


def summary_line(cov: dict) -> str:
    srcs = ", ".join(f"{k} {v['count']} ({v['s']:.1f} s)" for k, v in sorted(cov["non_speaker"].items())) or "none"
    return (f"speaker {cov['speaker_share']:.0%} of {cov['duration_s']:.1f} s · longest talking head {cov['longest_talking_head_s']:.1f} s · "
            f"{cov['cuts_per_min']:.1f} cuts/min · cutaways: {srcs}")


def gate(tl, style):
    """QA gate `coverage` (warn): the reel against its style's targets. A style without targets: measured, always ok."""
    from reel import qa

    cov = picture_coverage(tl)
    tg = targets(style)
    miss = misses(cov, tg)
    detail = summary_line(cov) + (f" — misses {getattr(style, 'name', 'style')}: {'; '.join(miss)}" if miss else
                                  (f" — meets {style.name}'s targets" if tg else " (no coverage targets for this style)"))
    measured = {k: v for k, v in cov.items() if k not in ("talking_head_f",)} | {"targets": tg}
    return qa.GateResult("coverage", not miss, detail=detail, fixable=False, measured=measured,
                         fix_hint="Cut away from the speaker on more lines (a scene or a frame-checked b-roll per line), keeping the "
                                  "speaker for the hook, emotional beats and the payoff.")


def _words_at(story, words, tl, a_f: int, b_f: int) -> list[tuple[str, int, int]]:
    """(item, first word, last word) of the speech said in output frames [a_f, b_f), through the base clips' provenance."""
    from reel import timebase as tb

    fps = tb.parse_rate(tl.fps)
    by = words.by_index()
    items = {it.id: it for it in story.items}
    out: dict[str, list[int]] = {}
    for c in sorted((c for c in tl.video if c.id.startswith("v_")), key=lambda c: c.at_f):
        if c.at_f >= b_f or c.at_f + c.dur_f <= a_f or c.src.item not in items:
            continue
        lo_us = c.src_in_us + int(tb.frame_to_us(max(0, a_f - c.at_f), fps) * c.speed)
        hi_us = c.src_in_us + int(tb.frame_to_us(min(c.dur_f, b_f - c.at_f), fps) * c.speed)
        it = items[c.src.item]
        for i in range(max(it.word_start, c.src.words[0]), min(it.word_end, c.src.words[1]) + 1):
            w = by.get(i)
            if w is not None and w.start_us < hi_us and w.end_us > lo_us:
                out.setdefault(it.id, []).append(i)
    return [(iid, min(ws), max(ws)) for iid, ws in out.items()]


def plan_issues(tl, style, story, words) -> list:
    """Validator errors for a compiled finish plan whose picture misses the style's speaker-share or talking-head targets
    (and its cut rate), each with a fix that names the lines and words to cut away from, and by how much."""
    from reel.validate import Issue

    tg = targets(style)
    if not tg:
        return []
    cov = picture_coverage(tl)
    by = words.by_index()
    q = lambda i: f"{i} '{by[i].text}'" if i in by else str(i)  # noqa: E731
    fps = float(tl.fps.split("/")[0]) / float(tl.fps.split("/")[1])
    issues = []
    lim = tg.get("max_talking_head_s")
    if lim is not None:
        for (a, b), (a_s, b_s) in zip(cov["talking_head_f"], cov["talking_head"]):
            if b_s - a_s <= lim + 1e-9:
                continue
            by_f = int(a + lim * fps) - int(0.3 * fps)  # cut away by here so the stretch before it fits
            lines = _words_at(story, words, tl, a, b)
            where = "; ".join(f"{iid} words {q(w0)}–{q(w1)}" for iid, w0, w1 in lines)
            first = _words_at(story, words, tl, max(a, by_f - int(0.5 * fps)), by_f + 1)
            start_hint = f" — start the cutaway by about {by_f / fps:.1f} s, e.g. on {first[0][0]} word {q(first[0][2])}" if first else ""
            length = b_s - a_s
            n_cut = max(1, int((length - lim) // (lim + 1.0)) + (1 if (length - lim) % (lim + 1.0) > 1e-6 else 0))
            how = (f"one cutaway of at least {max(1.0, length - 2 * lim):.1f} s" if n_cut == 1 else f"{n_cut} cutaways")
            issues.append(Issue("coverage_talking_head", "coverage", f"The speaker is on screen for {length:.1f} s straight ({a_s:.1f}–{b_s:.1f} s: {where}); "
                                f"house style `{style.name}` allows {lim:.1f} s.",
                                f"Cut away inside it with {how} (a scene, or a b-roll on a concrete noun){start_hint}; every speaker stretch "
                                f"left must be ≤ {lim:.1f} s."))
    share = tg.get("max_speaker_share")
    if share is not None and cov["speaker_share"] > share + 1e-9:
        over_s = (cov["speaker_share"] - share) * cov["duration_s"]
        ranked = sorted(((b_s - a_s, a_f, b_f) for (a_f, b_f), (a_s, b_s) in zip(cov["talking_head_f"], cov["talking_head"])), reverse=True)
        cands = []
        for _d, a_f, b_f in ranked[:4]:
            cands += [f"{iid} words {q(w0)}–{q(w1)}" for iid, w0, w1 in _words_at(story, words, tl, a_f, b_f)]
        issues.append(Issue("coverage_speaker_share", "coverage", f"The speaker fills {cov['speaker_share']:.0%} of the reel "
                            f"({cov['speaker_s']:.1f} of {cov['duration_s']:.1f} s); house style `{style.name}` allows {share:.0%}.",
                            f"Cut away from about {over_s + 0.5:.1f} s more of speaker time. Longest speaker stretches now: {'; '.join(cands[:6])}. "
                            "Keep the speaker for the hook, an emotional beat and the payoff; show the other lines."))
    cpm = tg.get("min_cuts_per_min")
    if cpm is not None and cov["cuts_per_min"] < cpm - 1e-9:
        need = int(cpm * cov["duration_s"] / 60 + 0.999) - cov["cuts"]
        issues.append(Issue("coverage_cuts", "coverage", f"{cov['cuts']} picture changes in {cov['duration_s']:.1f} s = {cov['cuts_per_min']:.1f} per minute; "
                            f"house style `{style.name}` wants ≥ {cpm:.0f}.",
                            f"Add about {need} picture change(s): split a long scene into two different ones on its phrase break, or cut "
                            "away on a line now on the speaker (each cutaway adds a cut in and a cut out)."))
    return issues


# ---------------------------------------------------------------------- the decoded reference reels


def ref_coverage(decoded: dict) -> dict:
    """The same metric on a decoded reference reel (~/Downloads/reel-decode-*/decoded_timeline.json): speaker frames are
    its V1 talking-head track (a talking head with a swapped background counts, as a cut-out does here); every other
    stretch is a cutaway, labelled by the tracks over it (V2 footage and images → broll, V3 UI / graphics → scene). Its
    cuts per minute are the decode's measured shot changes (PySceneDetect on the delivered file)."""
    dur = float(decoded["format"]["duration_s"])
    tracks = decoded.get("tracks") or {}
    talk = sorted((float(x[0]), float(x[1])) for x in tracks.get("V1_talking_head") or [])
    merged: list[list[float]] = []
    for a, b in talk:
        if merged and a <= merged[-1][1] + 1e-6:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    speaker_s = sum(b - a for a, b in merged)
    gaps, t = [], 0.0
    for a, b in merged + [[dur, dur]]:
        if a - t > 0.05:
            gaps.append((t, a))
        t = max(t, b)
    footage = [(float(x[0]), float(x[1])) for x in tracks.get("V2_footage_and_images") or [] if isinstance(x, list)]
    non: dict[str, dict] = {}
    for a, b in gaps:
        what = "broll" if any(fa < b and a < fb for fa, fb in footage) else "scene"
        e = non.setdefault(what, {"count": 0, "s": 0.0})
        e["count"] += 1
        e["s"] = round(e["s"] + b - a, 2)
    pace = decoded.get("pace") or {}
    return {"duration_s": round(dur, 2), "speaker_share": round(speaker_s / dur, 3) if dur else 0.0, "speaker_s": round(speaker_s, 2),
            "longest_talking_head_s": round(max((b - a for a, b in merged), default=0.0), 2),
            "talking_head": [[round(a, 2), round(b, 2)] for a, b in merged], "cuts_per_min": pace.get("cuts_per_min"),
            "non_speaker": non, "decoded_talking_head_share": pace.get("talking_head_share")}
