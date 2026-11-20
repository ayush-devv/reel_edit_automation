"""Evidence behind the automatic QA findings, for the Reviewer (priorities-design §4: evidence, not conclusions).

Gate flags reached the Reviewer as facts, and it repeated them: a "clipped word" that was an ASR timing stretched over
a pause, a title "covering the eyes" that sat above them. This section of `qa/review_input.md` gives each finding its
measurement and how far it can be trusted:
- cuts: the sound level either side (Track A's `levels` in qa/cuts.json when present: level_db, rel_db, clean,
  nearest_quiet_ms), the pop/flash numbers, and whether the ASR timing of the words involved is reliable;
- the hook title's card and the faces' eye bands in pixels, and the face boxes where captions are said to cover a face;
- for on-screen numbers the gate questions, what the speaker says around them.
Every part degrades to "not available" on older projects: building this must never fail QA.
"""

from __future__ import annotations

import json
import logging
import math
from pathlib import Path

from reel import qa

log = logging.getLogger(__name__)

STRETCHED_S = 1.2  # a word longer than this is a timing stretched over a pause (perception.asr SUSPECT_US)
MAX_CUTS = 20
MAX_AT = 6


def _read(path: Path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _words(ws) -> dict:
    from reel import project

    try:
        return project.word_table(ws).by_index()
    except Exception:  # noqa: BLE001 — no word table on this project: no timing reliability either
        return {}


def word_timing(w) -> str:
    """'reliable' or why the ASR timing of this word is not."""
    dur = (w.end_us - w.start_us) / 1e6
    why = [x for x, on in (("flagged suspect by speech recognition", getattr(w, "suspect", False)),
                           (f"timed {dur:.2f} s long, stretched over a pause", dur > STRETCHED_S)) if on]
    return "UNRELIABLE (" + "; ".join(why) + ")" if why else f"reliable ({dur:.2f} s)"


def _level(side: str, lv: dict | None) -> str:
    if not isinstance(lv, dict) or lv.get("level_db") is None:
        return f"{side}: not measured"
    s = f"{side} {lv['level_db']:.1f} dBFS"
    if lv.get("rel_db") is not None:
        s += f" ({lv['rel_db']:+.1f} dB vs speech)"
    if lv.get("clean") is True:
        s += ", quiet = clean"
    elif lv.get("clean") is False:
        s += ", NOT quiet" + (f" (nearest quiet point {lv['nearest_quiet_ms']:.0f} ms away)" if lv.get("nearest_quiet_ms") is not None else "")
    return s


def _flagged(c: dict) -> bool:
    lv = c.get("levels") or {}
    return bool(c.get("in_word") or (c.get("pop") or {}).get("pop") or (c.get("flash") or {}).get("flash")
                or any(isinstance(v, dict) and v.get("clean") is False for v in lv.values()))


def levels_calibrated() -> bool:
    """True once the owner's cut check has been summarised (eval/cutcheck/summary.json): until then the level threshold
    (boundaries.QUIET_DB) is a starting guess and its calls are hints, not evidence."""
    from reel import labels

    return (labels.eval_root() / "cutcheck" / "summary.json").exists()


def cut_lines(ws, words: dict) -> list[str]:
    rep = _read(ws.path("qa", "cuts.json"))
    if not isinstance(rep, dict):
        return ["- Cuts: no cut report (qa/cuts.json) on this render."]
    cuts = [c for c in rep.get("cuts", []) if isinstance(c, dict)]
    has_levels = any(isinstance(c.get("levels"), dict) for c in cuts)
    out = [f"- Cuts: {len(cuts)} in the reel. " + (
        "Sound level is measured either side of every cut: a cut in a quiet stretch is clean even when word timings say mid-word."
        if has_levels else "Sound level at the cuts was not measured on this render; the in-word check uses speech-recognition word "
                           "timings only, which can be stretched over pauses (check the waveform in the strip).")]
    if has_levels and not levels_calibrated():
        out.append("  - The clean / not-clean call uses a starting threshold the owner has not yet checked by ear (reel cutcheck): "
                   "many natural joins between run-together words read as not clean. Never report a cut from its level alone — "
                   "only when the strip's waveform shows a word chopped, or a click or flash is measured.")
    flagged = [c for c in cuts if _flagged(c)][:MAX_CUTS]
    for c in flagged:
        bits = []
        for w in c.get("in_word") or []:
            word = words.get(w.get("i"))
            timing = word_timing(word) if word is not None else "timing unknown"
            bits.append(f"word gate: {'end' if w.get('side') == 'out' else 'start'} of {w.get('clip')} cuts “{w.get('text')}” "
                        f"{w.get('into_ms')} ms in, {w.get('left_ms')} ms left — ASR timing of “{w.get('text')}”: {timing}")
        pop, flash = c.get("pop") or {}, c.get("flash") or {}
        if pop.get("pop"):
            bits.append(f"click: +{pop.get('db', 0):.0f} dB burst {pop.get('offset_ms', 0):+.0f} ms from the cut")
        if flash.get("flash"):
            bits.append(f"flash: frame {flash.get('frame')} {flash.get('why', '')}".rstrip())
        lv = c.get("levels")
        bits.append("sound: " + (", ".join(_level(k, lv.get(k)) for k in ("out", "in")) if isinstance(lv, dict) else "level not measured"))
        out.append(f"  - cut {c.get('n')} at {c.get('tc')} ({c.get('label', '')}): " + "; ".join(bits) + f". Strip: {c.get('strip')}")
    for k in ("head", "tail"):
        for w in (rep.get(k) or {}).get("in_word") or []:
            word = words.get(w.get("i"))
            out.append(f"  - the reel {'starts' if k == 'head' else 'ends'} inside “{w.get('text')}” per word timings — ASR timing: "
                       f"{word_timing(word) if word is not None else 'unknown'}. Strip: {(rep.get(k) or {}).get('strip')}")
    if not flagged:
        out.append("  - no cut is flagged.")
    return out


def _card_h(text: str, size: int, width: int, safe: dict) -> float:
    from reel.overlay import TITLE_CHAR_EM

    max_w = width - safe.get("left", 60) - safe.get("right", 130)
    return max(1, math.ceil(len(text) * size * TITLE_CHAR_EM / max(1, max_w - 60))) * size * 1.12 + 36


def overlap_lines(ws, gates: list[qa.GateResult]) -> list[str]:
    from reel.overlay import EYE_BAND

    props = _read(ws.path("render", "overlay.props.json"))
    if not isinstance(props, dict):
        return ["- Title and captions against faces: no overlay layout (render/overlay.props.json) on this render."]
    w, h = int(props.get("width") or 1080), int(props.get("height") or 1920)
    fps = props.get("fps") or 30
    safe = props.get("safe") or {}
    faces = [s for s in props.get("faces", []) if isinstance(s, dict) and s.get("box")]

    def px(b: dict) -> tuple[int, int, int, int]:
        return round(b["x"] * w), round(b["y"] * h), round((b["x"] + b["w"]) * w), round((b["y"] + b["h"]) * h)

    def tc(f: int) -> str:
        t = f / float(fps)
        return f"{int(t // 60)}:{t % 60:05.2f}"

    out = []
    for t in props.get("titles", []):
        if not isinstance(t, dict):
            continue
        laid_out = t.get("top") is not None and bool(t.get("size"))
        top = float(t["top"]) if laid_out else 0.0
        ch = _card_h(str(t.get("text", "")), int(t["size"]), w, safe) if laid_out else 0.0
        live = [s for s in faces if s["start_f"] < t.get("end_f", 0) and s["end_f"] > t.get("start_f", 0)]
        line = f"- Title {tc(t.get('start_f', 0))}–{tc(t.get('end_f', 0))} “{t.get('text', '')}”: " + (
            f"card y {top:.0f}–{top + ch:.0f} px (font {t['size']} px)" if laid_out else
            "card position not recorded on this render (laid out before title placement was logged): judge it on the contact sheets")
        if t.get("layer") == "behind":
            line += ", drawn behind the subject on purpose"
        bands = []
        for s in live:
            b = s["box"]
            e0, e1 = (b["y"] + EYE_BAND[0] * b["h"]) * h, (b["y"] + EYE_BAND[1] * b["h"]) * h
            ov = max(0.0, min(top + ch, e1) - max(top, e0))
            bands.append(f"eyes y {e0:.0f}–{e1:.0f} px" + ("" if not laid_out else
                         f" → {'overlaps them by ' + format(ov, '.0f') + ' px' if ov else 'clear of them'}"))
        line += ("; faces on screen: " + "; ".join(sorted(set(bands))[:4])) if bands else "; no face found on screen during it"
        if t.get("face_overlap"):
            line += ". Layout found no spot clear of every face."
        out.append(line + f" (frame {w}×{h})")
    cof = next((g for g in gates if g.gate == "caption_over_face" and not g.ok), None)
    if cof:
        for at in cof.at[:MAX_AT]:
            f = round(_tc_s(at) * float(fps))
            s = next((s for s in faces if s["start_f"] <= f < s["end_f"]), None)
            out.append(f"- Captions at {at}: the gate measured caption pixels on more than {qa.FACE_OVERLAP_MAX:.0%} of the face box"
                       + (f" x {px(s['box'])[0]}–{px(s['box'])[2]}, y {px(s['box'])[1]}–{px(s['box'])[3]} px" if s else " (no face box at that time)")
                       + "; check the contact sheet: hair or chin under a caption is not covering the face.")
    return out or ["- No title on screen, and no caption-over-face finding."]


def _tc_s(tc: str) -> float:
    m, _, s = tc.partition(":")
    try:
        return int(m) * 60 + float(s)
    except ValueError:
        return 0.0


def number_lines(ws, story, gates: list[qa.GateResult], words: dict) -> list[str]:
    g = next((g for g in gates if g.gate == "numbers" and not g.ok), None)
    if g is None:
        return []
    from reel.validate import NUMBER_WINDOW

    fin = _read(ws.path("plan", "finish.json")) or {}
    items = {it.id: it for it in story.items}

    def said(item_id: str, lo: int, hi: int) -> str:
        it = items.get(item_id)
        if not it:
            return ""
        return " ".join(words[i].text for i in range(max(it.word_start, lo), min(it.word_end, hi) + 1) if i in words)

    out = []
    for path, shown, status, *_ in g.measured.get("checks", []):
        spoken = ""
        if path == "hook_title.text" and story.items:
            first = story.items[0]
            spoken = said(first.id, first.word_start, first.word_end)
        elif path.startswith("graphics["):
            try:
                gr = fin.get("graphics", [])[int(path[9:path.index("]")])]
                spoken = said(gr.get("item"), gr.get("from_word", 0) - NUMBER_WINDOW, gr.get("to_word", 0) + NUMBER_WINDOW)
            except (ValueError, IndexError, AttributeError):
                spoken = ""
        out.append(f"- Number {path} “{shown}” ({status}): said around it: “{spoken or 'not available'}”")
    return out


def lines(ws, story, gates: list[qa.GateResult]) -> list[str]:
    out = ["", "## Evidence behind the automatic findings (hypotheses to confirm in the strips and frames, not facts)", ""]
    words = _words(ws)
    for part in (lambda: cut_lines(ws, words), lambda: overlap_lines(ws, gates), lambda: number_lines(ws, story, gates, words)):
        try:
            out += part()
        except Exception as exc:  # noqa: BLE001 — evidence is advisory: an old or odd project must not fail QA
            log.warning("review evidence: %s", exc)
            out.append(f"- (part of the evidence is not available: {type(exc).__name__})")
    return out
