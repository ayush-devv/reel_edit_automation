"""Plan → timeline compiler (ADR-0002, ADR-0003, ADR-0015).

Deterministic: the same plans + word table + clip info always give the same timeline.
Claude never supplies a timestamp; every frame comes from word edges via the shared
time-map (reel.timebase).
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from fractions import Fraction

from reel import boundaries
from reel import motion as mo
from reel import timebase as tb
from reel.assets import Indexes
from reel.boundaries import Levels
from reel.schemas.perception import Word, WordTable
from reel.schemas.plan import CaptionPlan, Ease, FinishPlan, GradePlan, HookTitle, MusicPlan, SfxAnchor, StoryPlan, TransitionType
from reel.schemas.timeline import (
    Asset,
    AssetKind,
    AudioClip,
    BackdropEvent,
    CaptionPage,
    CaptionTrack,
    CaptionWord,
    CutoutEvent,
    Ducking,
    EffectEvent,
    FlashEvent,
    GraphicEvent,
    Grade,
    PipEvent,
    Keyframe,
    MotionBox,
    MotionEvent,
    Provenance,
    StackMark,
    Timeline,
    TitleEvent,
    TransitionEvent,
    VideoClip,
)

BREATH_PAD_US = 80_000  # breath around a kept range when only ASR edges are known
HEARD_PAD_US = 100_000  # breath around heard (snapped) edges (ADR-0002)
MIN_CAPTION_US = 350_000  # a caption page stays at least this long
PAGE_HOLD_US = 600_000  # bridge pauses up to this between pages (no blinking)
PAGE_MIN_US = 600_000  # a page stays readable at least this long (unless the next page starts sooner)
TITLE_MIN_US = 1_500_000  # hook title on screen at least this long …
TITLE_MAX_US = 3_000_000
GRAPHIC_MIN_US = 1_200_000  # a graphic stays at least this long (it has to be read)
TEXT_CARD_MIN_US = 2_000_000  # a full-screen card needs its word entrance plus a beat to read
# entrance animation + time to read before the 0.3 s exit (counter: 1.3 s count-up; keyword marks draw after the words)
GRAPHIC_MIN_US_BY_KIND = {"text_card": TEXT_CARD_MIN_US, "counter": 2_200_000, "keyword_card": 2_000_000, "callout": 1_600_000, "lottie": 1_200_000}
WHOLE_REEL_GRAPHICS = {"progress_bar", "logo_watermark"}  # … and at most this long (or to the end of the first item, if sooner past the minimum)


@dataclass(frozen=True)
class ClipInfo:
    id: str
    uri: str  # mezzanine path relative to the workspace
    duration_us: int
    width: int = 0  # source picture size (0 = unknown: no punch-in cap)
    height: int = 0
    bpp: float = 0.0  # source bits per pixel per frame (0 = unknown); low = a heavily compressed copy


MAX_UPSCALE = 1.5  # a punch-in never enlarges the source's own pixels more than this, crop to the output included


def punch_cap(clip: ClipInfo | None, width: int, height: int) -> float | None:
    """The largest punch-in scale this source takes (docs/product/creative-fixes.md §f): the vertical crop of a 1440p
    landscape copy is already a 1.33× upscale, so a 1.25 punch-in magnified its compression blocks 1.67×. None = no cap
    (size unknown, or the cap is above the validator's 2.0)."""
    if not clip or not clip.width or not clip.height:
        return None
    cover = max(width / clip.width, height / clip.height)
    cap = round(max(1.0, MAX_UPSCALE / cover), 3)
    return cap if cap < 2.0 else None


class CompileError(ValueError):
    pass


def empty_finish(family: str = "bold_pop") -> FinishPlan:
    return FinishPlan(
        hook_title=HookTitle(text="", style="card", reason="default"), grade=GradePlan(look="none", strength=0.0, reason="default"), punch_ins=[], speeds=[], transitions=[],
        captions=CaptionPlan(family=family, tokens=[], emphasis_words=[], script="latin", reason="default"),
        sfx=[], music=MusicPlan(track="none", gain_db=-18, duck_db=12, reason="default"),
        broll=[], knowledge_used=[],
    )


def _digest(model) -> str:
    d = model.model_dump(mode="json")
    for k in ("jl_cuts", "motion"):  # a plan without split edits / motion digests as it did before the field existed
        if d.get(k) == []:
            d.pop(k)
    return hashlib.sha256(json.dumps(d, sort_keys=True).encode()).hexdigest()[:16]


def pause_groups(item_words: list[Word], max_pause_us: int, edges: dict[int, tuple[int, int]] | None = None) -> list[list[Word]]:
    """Split a kept line at pauses longer than `max_pause_us` (heard edges when known): each group
    becomes its own shot, so dead air inside a line is cut out (a jump cut). 0 keeps every pause."""
    edges = edges or {}
    groups = [[item_words[0]]]
    for a, b in zip(item_words, item_words[1:]):
        gap = edges.get(b.i, (b.start_us, b.end_us))[0] - edges.get(a.i, (a.start_us, a.end_us))[1]
        if max_pause_us and gap > max_pause_us:
            groups.append([b])
        else:
            groups[-1].append(b)
    return groups


def split_on_silence(start_us: int, end_us: int, group: list[Word], speech: list[list[int]], max_pause_us: int) -> list[tuple[int, int, list[Word]]]:
    """Cut silences the word times hide. ASR word times smear across pauses (a 0.1 s "I" stretched to 0.8 s over a
    silence), so a long pause can sit inside a word's span. Voice-activity gaps longer than `max_pause_us` inside the
    range split it; each part keeps the words that start in it (a part with no word joins its neighbour)."""
    if not max_pause_us or not speech:
        return [(start_us, end_us, group)]
    # voice activity can miss soft speech (a trailing "n", a breathy start): only clearly long silences are cut
    need = max_pause_us + VAD_MARGIN_US
    silences = [(a[1], b[0]) for a, b in zip(speech, speech[1:])
                if b[0] - a[1] > need and start_us + HEARD_PAD_US < a[1] and b[0] < end_us - HEARD_PAD_US]
    parts, cur = [], start_us
    for s0, s1 in silences:
        parts.append((cur, s0 + HEARD_PAD_US))
        cur = s1 - HEARD_PAD_US
    parts.append((cur, end_us))
    # every word goes to exactly one part, in order: the last part that starts at or before it (a word whose ASR
    # start falls inside a removed silence is heard after it, so it belongs to the next part)
    starts = [a for a, _b in parts]
    buckets: list[list[Word]] = [[] for _ in parts]
    for w in group:
        k = max((n for n, a in enumerate(starts) if a <= w.start_us), default=0)
        if w.start_us >= parts[k][1] and k + 1 < len(parts):
            k += 1
        buckets[k].append(w)
    out: list[tuple[int, int, list[Word]]] = []
    for (a, b), ws in zip(parts, buckets):
        if ws:
            out.append((a, b, ws))
        elif out:  # nothing starts here (a smeared word spans it): keep it with the previous part
            pa, _pb, pw = out[-1]
            out[-1] = (pa, b, pw)
    return out or [(start_us, end_us, group)]


JUMP_CUT_ZOOM = 1.08  # alternate shots inside a tightened line
VAD_MARGIN_US = 50_000  # a little extra silence before a voice-activity gap (not a word gap) becomes a cut (jump cuts are hidden by the alternating punch)
SNAP_US = 160_000  # a source camera cut this close to a shot edge would flash a few frames of the other angle
MIN_ANGLE_US = 250_000  # … unless the other angle is shown at least this long


def snap_off_camera_cuts(start_us: int, end_us: int, group: list[Word], cuts_us: list[int],
                         edges: dict[int, tuple[int, int]] | None = None, lo_us: int = 0, hi_us: int | None = None) -> tuple[int, int]:
    """Keep a shot from starting or ending a few frames away from a camera cut in the source (a stray frame of the
    other angle). In the silent pad around the words the edge moves onto the cut; inside speech the other angle is
    kept long enough to read as a cut instead (never trims a word, never reaches into the words cut out on either
    side: `lo_us` / `hi_us` are the neighbouring words' heard edges)."""
    edges = edges or {}
    first = edges.get(group[0].i, (group[0].start_us, group[0].end_us))[0]
    last = edges.get(group[-1].i, (group[-1].start_us, group[-1].end_us))[1]
    for c in cuts_us:
        if start_us < c <= start_us + SNAP_US:
            start_us = c if c <= first else max(lo_us, min(start_us, c - MIN_ANGLE_US))
        if end_us - SNAP_US <= c < end_us:
            end_us = c if c >= last else max(end_us, c + MIN_ANGLE_US)
            if hi_us is not None:
                end_us = min(end_us, hi_us)
    return start_us, end_us


def continuous_join(prev: tuple, first: list, it, clip_words: list[Word], pos: dict[int, int],
                    edges: dict[int, tuple[int, int]] | None, max_pause_us: int, fps: Fraction, plain: set[str]) -> tuple[tuple, list]:
    """Two kept lines that sit back to back in the source, with a pause no longer than the story's own pause limit
    between them, play as one continuous take. Each side computed its edge on its own (breath pads, the neighbour's
    heard edge) and heard edges overlap, so the edges used to miss each other by a few frames: a sliver of speech was
    deleted (a click, a stutter) or played twice (an echo). They now share one frame, midway between the two words'
    ASR times (render does not fade the sound at such a join). `prev` is the previous span (item, shot no., in_f,
    out_f, first word, last word); `first` this line's first shot [in_f, out_f, first word, last word]."""
    p_it, p_n, p_in, p_out, p_w0, p_w1 = prev
    if p_it.clip != it.clip or p_it.id not in plain or it.id not in plain or first[2] not in pos or p_w1 not in pos:
        return prev, first
    if pos[first[2]] != pos[p_w1] + 1:
        return prev, first
    a, b = clip_words[pos[p_w1]], clip_words[pos[first[2]]]
    heard = (edges or {})
    gap = heard.get(b.i, (b.start_us, b.end_us))[0] - heard.get(a.i, (a.start_us, a.end_us))[1]
    if max_pause_us and gap > max_pause_us:  # a real pause the story trims: a normal cut
        return prev, first
    boundary_us = b.start_us if a.end_us >= b.start_us else (a.end_us + b.start_us) // 2
    f = tb.us_to_frame(boundary_us, fps, mode="round")
    if not p_in < f < first[1]:
        return prev, first
    return (p_it, p_n, p_in, f, p_w0, p_w1), [f, first[1], first[2], first[3]]


def snap_cut_edges(spans: list[tuple], words: WordTable, clips: dict[str, ClipInfo], fps: Fraction, levels: dict[str, Levels],
                   edges: dict[int, tuple[int, int]] | None = None, scene_cuts: dict[str, list[int]] | None = None) -> list[tuple]:
    """Every real cut edge onto a quiet point of the source (boundaries.snap, on the frame grid). Left alone: the
    clip's own start and end, joins continuous_join made (one shared frame), and clips without an envelope. An edge
    never moves into a word that is cut away (its extent: where its ASR times and heard edges agree — heard edges
    overlap the neighbours by design and would block every move), never into another shot of the same clip, never
    across a camera cut nor so close to one that a few frames of the other angle would flash; snap itself never
    crosses speech and never trims the word the shot keeps."""
    edges = edges or {}
    spans = list(spans)
    fr = lambda f: tb.frame_to_us(f, fps)  # noqa: E731

    def core(w: Word) -> tuple[int, int]:
        hs, he = edges.get(w.i, (w.start_us, w.end_us))
        return max(w.start_us, hs), min(w.end_us, he)

    for j, (it, n, in_f, out_f, w0, w1) in enumerate(spans):
        lv, clip = levels.get(it.clip), clips.get(it.clip)
        if lv is None or clip is None:
            continue
        cw = words.clip_words(it.clip)
        pos = {w.i: k for k, w in enumerate(cw)}
        same = [s for k, s in enumerate(spans) if k != j and s[0].clip == it.clip]
        kept = {i for s in same for i in range(s[4], s[5] + 1)}  # a neighbour shown in another shot bounds by that shot
        cuts = sorted((scene_cuts or {}).get(it.clip, []))
        last_f = tb.us_to_frame(clip.duration_us, fps, mode="floor")
        joined_before = j > 0 and spans[j - 1][0].clip == it.clip and spans[j - 1][3] == in_f
        joined_after = j + 1 < len(spans) and spans[j + 1][0].clip == it.clip and spans[j + 1][2] == out_f
        if in_f > 0 and not joined_before:
            t, k0 = fr(in_f), pos[w0]
            lo = core(cw[k0 - 1])[1] if k0 > 0 and cw[k0 - 1].i not in kept else 0
            lo = max([lo] + [fr(s[3]) for s in same if s[3] <= in_f] + [c for c in cuts if c <= t])
            hi = min([fr(out_f - 1)] + [c - MIN_ANGLE_US for c in cuts if c > t])
            t2, _ok = boundaries.snap(lv, t, lo, max(hi, t), fps=fps, keep="after")
            in_f = tb.us_to_frame(t2, fps)
        if out_f < last_f and not joined_after:
            t, k1 = fr(out_f), pos[w1]
            hi = core(cw[k1 + 1])[0] if k1 + 1 < len(cw) and cw[k1 + 1].i not in kept else clip.duration_us
            hi = min([hi, fr(last_f)] + [fr(s[2]) for s in same if s[2] >= out_f] + [c for c in cuts if c >= t])
            lo = max([fr(in_f + 1)] + [c + MIN_ANGLE_US for c in cuts if c < t])
            t2, _ok = boundaries.snap(lv, t, min(lo, t), hi, fps=fps, keep="before")
            out_f = tb.us_to_frame(t2, fps)
        spans[j] = (it, n, in_f, out_f, w0, w1)
    return spans


BROLL_SNAP_F = 6  # a full-frame b-roll edge this close to a picture cut lands on it (else the speaker flashes)


def snap_broll_edges(spans: list[tuple[int, int]], full: list[int], cuts: list[int], frames_of: dict[int, int]) -> list[tuple[int, int]]:
    """Level-1 auto-fix (docs/product/creative-fixes.md §c): a full-frame b-roll that ends ≤ BROLL_SNAP_F frames before
    a base cut, or before the next full-frame b-roll, runs on to it; one that starts ≤ BROLL_SNAP_F frames after a base
    cut starts on the cut. Otherwise those few frames show the speaker between the b-roll and the cut, which reads as a
    flash (gold reel xmEnK: 4 frames, a Reviewer major). An edge moves only when the clip's own footage covers the
    longer span. `spans` are (start, end) output frames per b-roll; `full` the indexes that replace the picture."""
    out = list(spans)
    for k in full:
        s, e = out[k]
        room = frames_of.get(k, 0)  # 0 = footage length unknown: no limit
        cut_before = max((c for c in cuts if s - BROLL_SNAP_F <= c < s), default=None)
        if cut_before is not None and (not room or e - cut_before <= room):
            s = cut_before
        others = [out[j][0] for j in full if j != k]
        ahead = min((c for c in cuts + others if e < c <= e + BROLL_SNAP_F), default=None)
        if ahead is not None and (not room or ahead - s <= room):
            e = ahead
        out[k] = (s, e)
    return out


# ------------------------------------------------------------------ J and L cuts (priorities-design §5)

JL_MIN_F, JL_MAX_F = 4, 10
JL_SPEAKER_US = 1_000_000  # who is talking at a line's edge: the speakers.json track covering most of this much of it
JL_STRUCTURE = {"jl_unknown_item", "jl_first_item", "jl_duplicate", "jl_frames", "jl_not_plain"}  # validate_finish says these


@dataclass(frozen=True)
class JLProblem:
    n: int  # index in finish.jl_cuts
    code: str
    message: str
    fix: str


def _dominant_track(segments: list[dict] | None, a_us: int, b_us: int):
    cover: dict = {}
    for g in segments or []:
        o = min(b_us, int(g["end_us"])) - max(a_us, int(g["start_us"]))
        if o > 0 and g.get("track") is not None:
            cover[g["track"]] = cover.get(g["track"], 0) + o
    return max(cover, key=cover.get) if cover else None


def picture_changes(a: VideoClip, b: VideoClip, scene_cuts: dict | None = None, speakers: dict | None = None) -> bool:
    """The picture changes at the cut from shot a to shot b: another clip, another camera angle (a source scene cut
    between the two points), or — in a wide two-shot that crops to whoever talks — another speaker (speakers.json)."""
    if a.asset != b.asset:
        return True
    lo, hi = sorted((a.src_out_us, b.src_in_us))
    if any(lo <= c <= hi for c in (scene_cuts or {}).get(a.asset, [])):
        return True
    segs = ((speakers or {}).get(a.asset) or {}).get("segments")
    ta = _dominant_track(segs, a.src_out_us - JL_SPEAKER_US, a.src_out_us)
    tb_ = _dominant_track(segs, b.src_in_us, b.src_in_us + JL_SPEAKER_US)
    return ta is not None and tb_ is not None and ta != tb_


def jl_plan(video: list[VideoClip], story: StoryPlan, jl_cuts: list, words: WordTable, clips: dict[str, ClipInfo], fps: Fraction,
            levels: dict[str, Levels] | None, *, edges: dict[int, tuple[int, int]] | None = None, scene_cuts: dict | None = None,
            speakers: dict | None = None, plain: set[str] | None = None, picture: bool = True) -> tuple[dict[int, tuple[str, int]], list[JLProblem]]:
    """Which J/L cuts can be made — {index in jl_cuts: (kind, frames)} — and why the others can't, each with a fix.

    A J moves the start of the next line's sound `frames` earlier (its source starts that much earlier too: the sound
    stays in sync with its own picture, only the point where the sound changes moves); an L moves the end of the
    previous line's sound that much later. The extra sound is the source just outside the line, so it is allowed only
    where that is quiet: inside the source, not into another kept shot of the same clip (it would play twice), not
    into a word that was cut away, no speech-level frame in it (reel.boundaries), and both points where the sound now
    changes — the new edge and the other line's edge — pass `boundaries.clean_cut`. Never inside a line: only between
    two lines that are cut (not a continuous take), both at normal speed with no freeze, and (`picture`, validator
    only — compile has no speaker data) only where the picture changes clip or framing.

    Compile makes only the cuts this accepts; the validator turns the problems into issues — one rule, no drift."""
    base = sorted((c for c in video if c.id.startswith("v_")), key=lambda c: c.at_f)
    shots: dict[str, list[VideoClip]] = {}
    for c in base:
        shots.setdefault(c.src.item, []).append(c)
    order = [it.id for it in story.items]
    items = {it.id: it for it in story.items}
    edges = edges or {}
    fr = lambda f: tb.frame_to_us(f, fps)  # noqa: E731
    ok: dict[int, tuple[str, int]] = {}
    problems: list[JLProblem] = []
    seen: set[str] = set()

    def core(w: Word) -> tuple[int, int]:
        hs, he = edges.get(w.i, (w.start_us, w.end_us))
        return max(w.start_us, hs), min(w.end_us, he)

    def sound(kind: str, n_f: int, a: VideoClip, b: VideoClip) -> tuple[str, str] | None:
        """(code, what is wrong) for a J/L of n_f frames between shots a and b, or None when it can be made."""
        if kind == "J":
            ext, own, other, other_t = b, items[b.src.item], a, a.src_out_us
            in_f = tb.us_to_frame(b.src_in_us, fps)
            x0_f, x1_f, edge_f, room = in_f - n_f, in_f, in_f - n_f, a.dur_f
            if x0_f < 0:
                return "jl_no_source", f"the clip has only {in_f} frame(s) before line {b.src.item}"
        else:
            ext, own, other, other_t = a, items[a.src.item], b, b.src_in_us
            out_f = tb.us_to_frame(a.src_out_us, fps)
            x0_f, x1_f, edge_f, room = out_f, out_f + n_f, out_f + n_f, b.dur_f
            clip = clips.get(a.asset)
            last_f = tb.us_to_frame(clip.duration_us, fps, mode="floor") if clip else out_f
            if x1_f > last_f:
                return "jl_no_source", f"the clip has only {last_f - out_f} frame(s) after line {a.src.item}"
        if n_f > room:
            return "jl_too_long", f"the {'previous' if kind == 'J' else 'next'} picture is on screen for only {room} frame(s) there"
        x0, x1 = fr(x0_f), fr(x1_f)
        for c in base:
            if c is not ext and c.asset == ext.asset and c.src_in_us < x1 and x0 < c.src_out_us:
                return "jl_replays_line", f"the extra sound is part of line {c.src.item}, which the reel already plays"
        for w in words.clip_words(ext.asset):
            s, e = core(w)
            if s < e and s < x1 and x0 < e and not (own.word_start <= w.i <= own.word_end):
                return "jl_cut_word", f"the extra sound reaches into the word \"{w.text}\" (#{w.i}), which the story cut"
        lv, lo = (levels or {}).get(ext.asset), (levels or {}).get(other.asset)
        if lv is None or lo is None:
            return "jl_unverified", "there is no sound-level envelope for this clip, so the extra sound can't be checked"
        seg = lv.frames(x0, x1)
        if len(seg) and float(seg.max()) >= lv.loud_min_db:
            return "jl_speech", f"the extra sound holds speech-level sound ({float(seg.max()):.0f} dBFS; speech here is {lv.speech_db:.0f})"
        for lvl, t, what in ((lv, fr(edge_f), "the new sound edge"), (lo, other_t, f"line {other.src.item}'s edge")):
            if not boundaries.clean_cut(lvl, t):
                r = boundaries.cut_report(lvl, t)
                return "jl_loud_edge", f"{what} is not quiet ({r['level_db']} dBFS, {r['rel_db']:+} dB vs speech)"
        return None

    for n, cut in enumerate(jl_cuts):
        kind, n_f = cut.kind.value, cut.frames
        if cut.item not in items or cut.item not in shots:
            problems.append(JLProblem(n, "jl_unknown_item", f"'{cut.item}' is not a line of the story.", f"Use the id of the line after the cut, one of {order[1:]}."))
            continue
        k = order.index(cut.item)
        if k == 0:
            problems.append(JLProblem(n, "jl_first_item", f"{cut.item} is the first line: there is no cut before it.", "Name the line AFTER the cut."))
            continue
        if cut.item in seen:
            problems.append(JLProblem(n, "jl_duplicate", f"The cut before {cut.item} already has a J/L.", "Keep one J/L per cut."))
            continue
        seen.add(cut.item)
        if not JL_MIN_F <= n_f <= JL_MAX_F:
            problems.append(JLProblem(n, "jl_frames", f"{n_f} frames is outside {JL_MIN_F}–{JL_MAX_F}.", f"Set frames between {JL_MIN_F} and {JL_MAX_F}."))
            continue
        prev = order[k - 1]
        if plain is not None and not {prev, cut.item} <= plain:
            problems.append(JLProblem(n, "jl_not_plain", f"{prev} or {cut.item} has a speed change or a freeze.", "J/L cuts only join lines at normal speed with no hold; remove it."))
            continue
        a, b = shots[prev][-1], shots[cut.item][0]
        if a.asset == b.asset and a.src_out_us == b.src_in_us:
            problems.append(JLProblem(n, "jl_inside_line", f"{prev} and {cut.item} play as one continuous take: there is no cut to split.",
                                      "Remove it: a J/L needs a real cut between two lines."))
            continue
        if picture and not picture_changes(a, b, scene_cuts, speakers):
            problems.append(JLProblem(n, "jl_same_picture", f"The picture stays on the same framing from {prev} to {cut.item}.",
                                      "Use J/L only where the picture changes speaker, camera or clip (host ↔ guest, a reaction); remove it here."))
            continue
        why = sound(kind, n_f, a, b)
        if why is None:
            ok[n] = (kind, n_f)
            continue
        fewer = next((f for f in range(n_f - 1, JL_MIN_F - 1, -1) if sound(kind, f, a, b) is None), None)
        other_kind = "L" if kind == "J" else "J"
        swap = next((f for f in range(n_f, JL_MIN_F - 1, -1) if sound(other_kind, f, a, b) is None), None)
        fix = ([f"Use frames={fewer}"] if fewer else []) + ([f"use kind={other_kind} with frames={swap}"] if swap else [])
        problems.append(JLProblem(n, why[0], f"A {kind} of {n_f} frames before {cut.item}: {why[1]}.",
                                  (" or ".join(fix) + "; or remove it.") if fix else "Remove it: this cut can only be straight."))
    return ok, problems


def apply_jl(audio: list[AudioClip], video: list[VideoClip], story: StoryPlan, jl_cuts: list, accepted: dict[int, tuple[str, int]],
             fps: Fraction) -> list[AudioClip]:
    """The accepted J/L cuts on the voice clips: J starts the next line's first voice clip earlier (source and output
    alike), L ends the previous line's last voice clip later. The picture is untouched."""
    order = [it.id for it in story.items]
    shots: dict[str, list[VideoClip]] = {}
    for c in sorted((c for c in video if c.id.startswith("v_")), key=lambda c: c.at_f):
        shots.setdefault(c.src.item, []).append(c)
    pos = {a.id: k for k, a in enumerate(audio)}
    out = list(audio)
    for n, (kind, n_f) in sorted(accepted.items()):
        item = jl_cuts[n].item
        if kind == "J":
            k = pos[f"a_{shots[item][0].id[2:]}"]
            a = out[k]
            out[k] = a.model_copy(update={"at_f": a.at_f - n_f, "dur_f": a.dur_f + n_f,
                                          "src_in_us": tb.frame_to_us(tb.us_to_frame(a.src_in_us, fps) - n_f, fps)})
        else:
            k = pos[f"a_{shots[order[order.index(item) - 1]][-1].id[2:]}"]
            out[k] = out[k].model_copy(update={"dur_f": out[k].dur_f + n_f})
    return out


def _source_range(item_words: list[Word], clip_words: list[Word], clip: ClipInfo,
                  edges: dict[int, tuple[int, int]] | None = None) -> tuple[int, int]:
    """Cut points: heard speech edges (step 4 snapping) when known, else ASR edges; plus a breath,
    never crossing into the neighbouring words' heard sound."""
    edges = edges or {}

    def heard(w: Word) -> tuple[int, int]:
        return edges.get(w.i, (w.start_us, w.end_us))

    first, last = item_words[0], item_words[-1]
    pos = {w.i: k for k, w in enumerate(clip_words)}
    prev = clip_words[pos[first.i] - 1] if pos[first.i] > 0 else None
    nxt = clip_words[pos[last.i] + 1] if pos[last.i] + 1 < len(clip_words) else None
    pad = BREATH_PAD_US if not edges else HEARD_PAD_US
    start = max(heard(first)[0] - pad, heard(prev)[1] if prev else 0, 0)
    end = min(heard(last)[1] + pad, heard(nxt)[0] if nxt else clip.duration_us, clip.duration_us)
    if end <= start:
        raise CompileError(f"empty source range for words {first.i}-{last.i}")
    return start, end


UNRELIABLE_SHARE = 0.15  # above this share of suspect/zero-length kept words, captions fall back to phrases


HYPHEN_JOIN_US = 300_000  # two ASR tokens this close, one ending or starting with "-", are one hyphenated word
SENTENCE_END = ".?!।॥"  # the danda (।) and double danda (॥) end Hindi sentences
PUNCT = ".,!?;:।॥"


def clean_caption_words(ws: list, prev_text: str | None = None) -> list:
    """Captions read like writing, not raw ASR: stutters ("i i thought") drop the repeat, "i" → "I",
    a line starts with a capital, and a hyphenated term the ASR split in two ("GLP" + "-1s," → "GLP-1s,";
    "COVID-" + "19") is one caption word again. The audio is unchanged; only the on-screen text is tidied."""
    joined: list = []
    for w in ws:  # first put hyphenated terms back together, so every rule below sees the whole word
        if joined and w.start_us - joined[-1].end_us <= HYPHEN_JOIN_US and (
                (w.text[:1] == "-" and w.text[1:2].isalnum()) or (joined[-1].text[-1:] == "-" and w.text[:1].isalnum())):
            joined[-1] = joined[-1].model_copy(update={"text": joined[-1].text + w.text, "end_us": max(joined[-1].end_us, w.end_us)})
        else:
            joined.append(w)
    out = []
    for w in joined:
        key = w.text.strip(PUNCT).casefold()
        if out and key and key == out[-1].text.strip(PUNCT).casefold():
            continue
        t = w.text
        core = t.strip(PUNCT)
        # ASR writes shouted words in caps ("ORANGE."); acronyms (≤ 4 letters) and names with digits (COVID-19) stay
        if sum(c.isalpha() for c in core) > 4 and core.isupper() and not any(c.isdigit() for c in core):
            t = t.replace(core, core.lower())
        if key in ("i", "i'm", "i've", "i'll", "i'd"):
            t = "I" + t[1:]
        before = out[-1].text if out else prev_text  # the line before, in OUTPUT order (a join is not a new sentence)
        if (before is None or before.rstrip()[-1:] in SENTENCE_END) and t[:1].islower():
            t = t[:1].upper() + t[1:]
        out.append(w.model_copy(update={"text": t}) if t != w.text else w)
    return out


def _fixed(w, original, word_fixes: dict | None) -> str:
    """A proofed word's text; when the caption word carries a joined hyphen piece ("GLP" + "-1s,"), the owner's fix
    replaces only the word it was made on and the piece stays."""
    fix = (word_fixes or {}).get(w.i)
    if fix is None:
        return w.text
    return fix + w.text[len(original.text):] if w.end_us != original.end_us else fix


def caption_text(text: str, script: str) -> str:
    """Caption script (brief): latin → Devanagari words romanised; devanagari/mixed → as transcribed."""
    from reel import script as sc

    return sc.deva_to_roman(text) if script == "latin" and sc.script_of(text) == "devanagari" else text


# English words that should not end a caption page (they lean on the next word) and Hindi
# postpositions/auxiliaries that should not start one (they lean on the previous word).
LEANS_FORWARD = {"a", "an", "the", "to", "of", "into", "in", "on", "at", "for", "with", "from", "by", "and", "or", "but",
                 "your", "my", "our", "their", "his", "her", "its", "this", "that", "these", "those", "will", "can", "is",
                 "are", "was", "were", "be", "i", "you", "we", "they", "not", "very", "so", "just", "more", "most",
                 "one", "two", "three", "some", "any", "every", "each", "no", "all", "few", "many"}
LEANS_BACK = {"ka", "ki", "ke", "ko", "se", "me", "mein", "par", "ne", "tak", "hai", "hain", "tha", "thi", "the", "hi", "bhi",
              "का", "की", "के", "को", "से", "में", "पर", "ने", "तक", "है", "हैं", "था", "थी", "थे", "ही", "भी"}


def _bare(text: str) -> str:
    return text.strip(PUNCT + "—\"'“”").casefold()


def _break_cost(w, nxt) -> float:
    """Cost of ending a caption page after word `w`: free after punctuation, cheap at a pause,
    expensive inside a phrase (after a word that leans forward, or before one that leans back)."""
    if nxt is None or w.text.rstrip()[-1:] in PUNCT + "—":
        return 0.0
    gap_ms = (nxt.start_us - w.end_us) / 1000
    cost = 0.5 if gap_ms >= 250 else 2.0 if gap_ms >= 120 else 3.0
    if _bare(w.text) in LEANS_FORWARD:
        cost += 3.0
    if _bare(nxt.text) in LEANS_BACK:
        cost += 3.0
    if _bare(nxt.text) in LEANS_FORWARD:
        cost -= 1.0  # breaking before "to save…", "and never…" keeps the phrase together
    return max(cost, 0.25)


def page_char_budget(tokens: dict) -> int:
    """Characters that fit one caption line at the family's size (mirrors the overlay's estimate)."""
    if tokens.get("case") == "upper":
        return 14
    return 16 if int(tokens.get("weight", "700") or 700) >= 800 else 20


PAGE_SHORT_US = 600_000  # pages shorter than this flash by: the paging pays a penalty for them


def balanced_pages(ws: list, max_words: int, max_chars: int = 999) -> list[list]:
    """Caption pages of ≤ max_words that break at phrase boundaries (punctuation, pauses), with
    as few pages as possible and no one-word orphan page (dynamic programming over break points)."""
    n = len(ws)
    if n == 0:
        return []
    best = [0.0] + [float("inf")] * n  # best[k] = cost of paging ws[:k]
    prev = [0] * (n + 1)
    for k in range(1, n + 1):
        for size in range(1, min(max_words, k) + 1):
            j = k - size
            if size > 1 and sum(len(w.text) + 1 for w in ws[j:k]) - 1 > max_chars:
                continue  # would need a smaller font: re-page instead of shrinking
            cost = best[j] + _break_cost(ws[k - 1], ws[k] if k < n else None) + 1.0  # +1 per page: prefer fewer pages
            dur = ws[k - 1].end_us - ws[j].start_us
            if dur < PAGE_SHORT_US:
                cost += 3.0 * (PAGE_SHORT_US - dur) / PAGE_SHORT_US  # fast talkers: fuller pages instead of flicker
            if size == 1 and n > 1:
                cost += 3.0  # orphan word
            if cost < best[k]:
                best[k], prev[k] = cost, j
    pages, k = [], n
    while k > 0:
        pages.append(ws[prev[k]:k])
        k = prev[k]
    return pages[::-1]


def unreliable_timing(words: list[Word]) -> bool:
    """Word-by-word highlighting needs trustworthy word times; Hinglish ASR sometimes smears them."""
    if not words:
        return False
    bad = sum(1 for w in words if w.suspect or w.end_us - w.start_us <= 20_000)
    return bad / len(words) > UNRELIABLE_SHARE


def proof_list(tl: Timeline, story: StoryPlan, words: WordTable) -> list[dict]:
    """Kept words the ASR was unsure of, with output timecodes, for the owner's ~30 s check (ADR-0021).
    Uses the same word → output-frame mapping as the compiler."""
    fps = tb.parse_rate(tl.fps)
    by = words.by_index()
    shots = [c for c in tl.video if c.id.startswith("v_")]
    out = []
    first_name: dict[str, int] = {}  # a name repeated in the reel is checked once: later copies point at the first
    for it in story.items:
        for i in range(it.word_start, it.word_end + 1):
            w = by[i]
            c = next((s for s in shots if s.src.item == it.id and s.src.words[0] <= i <= s.src.words[1]), None)
            if c is None:
                continue
            in_f = tb.us_to_frame(c.src_in_us, fps)
            if w.filler or not (w.low_conf or w.vocab_suspect or w.suspect):
                continue
            f = c.at_f + max(0, min(tb.src_to_out_frame(w.start_us - c.src_in_us, fps, c.speed, c.speed_to, c.src_out_us - c.src_in_us), c.dur_f))
            t = float(Fraction(f) / fps)
            why = ", ".join(r for r, flag in (("unconfirmed name", w.vocab_suspect), ("low confidence", w.low_conf), ("timing", w.suspect)) if flag)
            entry = {"i": w.i, "text": w.text, "suggestion": w.vocab_suggestion, "frame": f, "at": f"{int(t // 60)}:{t % 60:05.2f}", "why": why}
            shown = [m.id for m in tl.motion if m.start_f <= f < m.end_f
                     and _bare(w.text) in {_bare(tok) for s in (m.text, *m.items) for tok in s.split()}]
            if shown:  # the word is also on screen in motion text (a kinetic stack, a tile): a fix there is the Editor's
                entry["motion"] = shown
            if w.vocab_suspect and not (w.low_conf or w.suspect):
                key = _bare(w.text)
                if key in first_name:
                    entry["same_as"] = first_name[key]
                else:
                    first_name[key] = w.i
            out.append(entry)
    return out


def expand_name_fixes(fixes: dict[int, str], words: WordTable) -> dict[int, str]:
    """A correction the owner made to one occurrence of an unconfirmed name applies to every occurrence of that name
    (proof_list checks a repeated name once)."""
    by = words.by_index()
    out = dict(fixes)
    for i, text in fixes.items():
        w = by.get(i)
        if w is None or not w.vocab_suspect:
            continue
        key = _bare(w.text)
        for other in words.words:
            if other.i not in out and other.vocab_suspect and _bare(other.text) == key:
                tail = other.text[len(other.text.rstrip(PUNCT)):]
                out[other.i] = text.rstrip(PUNCT) + tail
    return out


def _licence(meta: dict) -> dict:
    return {k: str(meta.get(k) or "").strip() for k in ("license", "attribution", "credit", "restrictions")}


def _ease_value(e: Ease, t: float) -> float:
    """Progress 0..1 of an eased move at time fraction t (same curves as render.scale_expr)."""
    t = min(1.0, max(0.0, t))
    return {Ease.hold: 0.0, Ease.linear: t, Ease.ease_in: t * t, Ease.ease_out: 1 - (1 - t) * (1 - t),
            Ease.ease_in_out: t * t * (3 - 2 * t)}.get(e, t)


BEAT_TOL_US = 45_000  # a cut within this of a beat reads as "on the beat"


def ramp_factor(r0: float, r1: float) -> float:
    """Output length / source length for a speed easing linearly (in source time) from r0 to r1."""
    import math

    if not r1 or abs(r1 - r0) < 1e-6:
        return 1.0 / r0
    return math.log(r1 / r0) / (r1 - r0)


def music_offset_us(meta: dict, cut_us: int, total_us: int, cuts_us: list[int] | None = None, hook_end_us: int | None = None) -> int:
    """Where to start the track. When the track has a drop (music_structure.find_drop, on a downbeat) and the reel has
    a hook that ends before the reel does, the drop lands exactly on the hook's end cut: a cold open into the body.
    Otherwise a downbeat (a beat if none known) lands on the first cut, keeping enough track to cover the reel when
    possible; with all the cut times given, among those offsets, pick the one that puts the most other cuts on a beat
    (cut-to-beat without ever moving a speech cut)."""
    beats = [int(b) * 1000 for b in (meta.get("downbeats_ms") or meta.get("beats_ms") or [])]
    every = sorted(int(b) * 1000 for b in (meta.get("beats_ms") or meta.get("downbeats_ms") or []))
    dur = int(meta.get("duration_ms", 0)) * 1000
    if meta.get("drop_ms") and hook_end_us and 0 < hook_end_us < total_us:
        off = int(meta["drop_ms"]) * 1000 - hook_end_us
        if off >= 0 and (not dur or dur - off >= total_us):
            return off
    fits = [b - cut_us for b in beats if b >= cut_us and (not dur or dur - (b - cut_us) >= total_us)]
    if not fits:
        later = [b - cut_us for b in beats if b >= cut_us]
        return later[0] if later else 0
    if not cuts_us or len(cuts_us) < 2:
        return fits[0]
    import bisect

    def on_beat(off: int) -> int:
        n = 0
        for c in cuts_us:
            t = c + off
            k = bisect.bisect_left(every, t)
            n += any(0 <= j < len(every) and abs(every[j] - t) <= BEAT_TOL_US for j in (k - 1, k))
        return n

    return max(fits[:64], key=lambda off: (on_beat(off), -off))


PULSE_UP_F, PULSE_DOWN_F = 2, 7  # a pulse snaps in on the beat and settles over a quarter second


def add_beat_pulses(video: list[VideoClip], meta: dict, offset_us: int, total_f: int, fps: Fraction, strength: float) -> int:
    """A short zoom pulse on every downbeat of the bed, on top of whatever scale the shot has.
    Skipped where a punch-in is animating or a shot is too short to hold it. Returns pulses added."""
    downs = [int(b) * 1000 - offset_us for b in (meta.get("downbeats_ms") or [])]
    base = sorted((c for c in video if c.id.startswith("v_")), key=lambda c: c.at_f)
    added = 0
    for t in downs:
        f = tb.us_to_frame(t, fps)
        if not 0 < f < total_f:
            continue
        clip = next((c for c in base if c.at_f <= f < c.at_f + c.dur_f), None)
        if clip is None or clip.layout == "stack":
            continue
        k = f - clip.at_f
        if k + PULSE_UP_F + PULSE_DOWN_F >= clip.dur_f - clip.hold_f:
            continue
        if any(k - 2 <= kf.f <= k + PULSE_UP_F + PULSE_DOWN_F + 2 for kf in clip.scale):
            continue
        ks = sorted(clip.scale, key=lambda kf: kf.f)
        if any(a.f < k < b.f and b.ease != Ease.hold and a.v != b.v for a, b in zip(ks, ks[1:])):
            continue  # a punch-in is ramping here: a pulse would bend its curve
        v = 1.0
        for kf in sorted(clip.scale, key=lambda kf: kf.f):
            if kf.f <= k:
                v = kf.v
        if not clip.scale:
            clip.scale.append(Keyframe(f=0, v=1.0, ease=Ease.hold))
        clip.scale += [Keyframe(f=k, v=v, ease=Ease.hold), Keyframe(f=k + PULSE_UP_F, v=round(v * (1 + strength), 4), ease=Ease.ease_out),
                       Keyframe(f=k + PULSE_UP_F + PULSE_DOWN_F, v=v, ease=Ease.ease_in_out)]
        clip.scale.sort(key=lambda kf: kf.f)
        added += 1
    return added


def merge_windows(ws: list[list[int]]) -> list[list[int]]:
    """Half-open [start, end) frame windows, sorted, overlapping or touching ones merged."""
    out: list[list[int]] = []
    for a, b in sorted(w for w in ws if w[1] > w[0]):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def group_items(story: StoryPlan, item: str, to_item: str) -> list[str]:
    """The story items a motion element spans, in output order: `item` alone, or `item` … `to_item` (a group)."""
    order = [it.id for it in story.items]
    if item not in order:
        return []
    k0 = order.index(item)
    k1 = order.index(to_item) if to_item in order else k0
    return order[k0:max(k0, k1) + 1]


HIDE_MIN_US = 500_000  # captions are never hidden for less than this: a shorter gap in them reads as a blink


def said_frames(story: StoryPlan, by: dict[int, Word], word_out_frame, text_of=None) -> list[tuple[int, int, str, int, str]]:
    """Every captioned (non-filler) word kept in the reel: (output start frame, end frame, item id, word index, text), in
    frame order. Each word's frames come through its own item. `text_of(word)` = its caption text (default: as transcribed)."""
    out = []
    for it in story.items:
        for i in range(it.word_start, it.word_end + 1):
            w = by.get(i)
            if w is not None and not w.filler:
                out.append((word_out_frame(w, it.id), word_out_frame(w, it.id, end=True), it.id, i, text_of(w) if text_of else w.text))
    return sorted(out, key=lambda r: r[0])


def close_blinks(hidden: list[list[int]], said: list[tuple[int, int, str, int, str]], designed: list, min_f: int) -> tuple[list, list]:
    """(caption-hide windows, scenes): a visible gap shorter than `min_f` between two merged hide windows, ending where a
    designed scene starts, is closed, and the words said in it join the front of that scene's spoken line (drawn from its
    first frame). Otherwise the captions would flash for a few frames between an element and the scene (trial reel 2:
    'and' for 6 frames between the stack 'body composition' and a type_scene) or a stale page would blink back."""
    from reel.schemas.timeline import SceneWord

    starts = {ev.start_f: n for n, ev in enumerate(designed)}
    designed = list(designed)
    out: list[list[int]] = []
    for w in hidden:
        if out and 0 < w[0] - out[-1][1] < min_f and w[0] in starts:
            n = starts[w[0]]
            ev = designed[n]
            lead = [SceneWord(text=t, f=0, end_f=max(1, e - ev.start_f), key=False) for f, e, _iid, _i, t in said if out[-1][1] <= f < w[0]]
            if lead:
                designed[n] = ev.model_copy(update={"words": lead + list(ev.words)})
            out[-1][1] = w[1]
        else:
            out.append(list(w))
    return out, designed


def shown_windows(start: int, end: int, said: list[tuple[int, int, str, int, str]], shown: list[str], min_f: int) -> list[list[int]]:
    """The caption-hide windows of an element on screen over [start, end) that draws the words `shown`: the captions hide
    only while the word being said is one the element shows. From the first word said that it doesn't show, the captions
    are back until it shows a word again (coverage trial, reel 3: a stack showing only LIFESTYLE hid 'pulls the trigger').
    Windows shorter than `min_f` are dropped (a blink); an element that shows every word said keeps [start, end)."""
    keys = {_bare(t) for t in shown}
    out: list[list[int]] = []
    open_at: int | None = start
    for f, _e, _iid, _i, text in said:
        if not start <= f < end:
            continue
        if _bare(text) in keys:
            if open_at is None:
                open_at = f
        elif open_at is not None:
            out.append([open_at, f])
            open_at = None
    if open_at is not None:
        out.append([open_at, end])
    return [w for w in out if w[1] - w[0] >= min_f]


def motion_events(finish: FinishPlan, story: StoryPlan, by: dict[int, Word], word_out_frame, fps: Fraction, total: int,
                  width: int, height: int, accent: str, base_color: str, text_of=None) -> tuple[list[MotionEvent], list[list[int]]]:
    """FinishPlan.motion → (MotionEvents, caption-hide windows). Frames come from the words through the same word →
    output-frame map as the captions; a group's words map through the item that holds them. Every frame the kit animates on
    (reveals, docks) is computed here, and so is every box it may paint in (the QA masks read them). An element that hides
    the captions hides them only over the words it shows itself (shown_windows): every word said stays readable."""
    items = {it.id: it for it in story.items}
    sec = lambda us: tb.us_to_frame(us, fps, mode="ceil")  # noqa: E731
    said = said_frames(story, by, word_out_frame, text_of)
    events: list[MotionEvent] = []
    hidden: list[list[int]] = []
    on_stack: list[tuple] = []  # marks drawn on a kinetic_stack's word: lowered into that stack's event below
    for m in finish.motion:
        k = m.kind.value
        if k in mo.CAPTION_KINDS:
            continue
        target = mark_target(m, finish.motion, story)
        if target is not None:
            on_stack.append((m, *target))
            continue
        ids = group_items(story, m.item, m.to_item) or [m.item]

        def frame(w: int, end: bool = False, ids=ids) -> int:
            it = next((i for i in ids if items[i].word_start <= w <= items[i].word_end), ids[0])
            return word_out_frame(by[w], it, end=end)

        start = frame(m.from_word)
        end = max(start + sec(mo.MIN_US.get(k, 1_000_000)), frame(m.to_word, end=True))
        reveal = [frame(w) for w in m.reveal_words]
        dock: list[int] = []
        band = mo.band_rect(m.band.value, width, height)
        boxes = [(start, end, band)]
        if k in mo.REVEALS and not reveal:  # text built word by word: an even build from from_word
            step = max(1, tb.us_to_frame(mo.REVEALS[k], fps))
            reveal = [start + n * step for n in range(len(mo.stack_words(m.text)))]
        if k == "path_trail" and reveal:  # the dot runs on past the last word, then the line reads a beat
            end = max(end, reveal[-1] + sec(mo.TIMING_MS["trail_tail"] * 1000) + sec(mo.MIN_US["kinetic_stack"]))
        if k == "orbit_ring" and m.style == "face":
            boxes = [(start, end, mo.face_zone(width, height))]
        if k == "number_tiles" and reveal:
            hold, fly = sec(mo.TILE_HOLD_US), sec(mo.DOCK_US)
            for n, r in enumerate(reveal):
                nxt = reveal[n + 1] if n + 1 < len(reveal) else None
                d = r + hold if nxt is None else min(r + hold, nxt - fly - mo.DOCK_LEAD_F)
                dock.append(max(r + 1, d))
            end = max(end, dock[-1] + fly + sec(mo.MIN_US["kinetic_stack"]))  # the tracker reads a beat after the last dock
            upper = mo.band_rect("upper", width, height)
            flight = (min(band[0], upper[0]), upper[1], max(band[2], upper[2]), band[3])
            boxes = [(min(start, reveal[0]), dock[-1] + fly, band), (dock[0], end, upper)] + [(d, d + fly + 1, flight) for d in dock]
        end = min(end, total)
        boxes = [MotionBox(start_f=a, end_f=min(b, end), **mo.norm_box(r, width, height)) for a, b, r in boxes if a < min(b, end)]
        events.append(MotionEvent(id=m.id, kind=k, start_f=start, end_f=end, band=m.band.value, style=m.style, text=m.text.strip(),
                                  items=[s.strip() for s in m.items], reveal_f=reveal, dock_f=dock, icon=m.icon.strip(), mark=m.mark,
                                  color=mo.color_of(m.color_role, accent, base_color), accent=accent, count=m.count, boxes=boxes,
                                  hero=k == "kinetic_stack" and bool(story.items) and (ids[0] == story.items[0].id or ids[-1] == story.items[-1].id)))
        if m.hide_caption:
            hidden += shown_windows(start, end, said, mo.stack_words(m.text), sec(HIDE_MIN_US))
    stacks = {ev.id: ev for ev in events}
    for m, stack, word in on_stack:
        ev = stacks.get(stack.id)
        ids = group_items(story, m.item, m.to_item) or [m.item]
        it = next((i for i in ids if items[i].word_start <= m.from_word <= items[i].word_end), ids[0])
        at = word_out_frame(by[m.from_word], it)
        if ev is None or at >= ev.end_f:
            continue
        mark = StackMark(id=m.id, word=word, at_f=at, mark=m.mark, color=mo.color_of(m.color_role, accent, base_color))
        stacks[stack.id] = ev.model_copy(update={"marks": [*ev.marks, mark]})
    return [stacks[ev.id] for ev in events], merge_windows(hidden)


def span_words(story: StoryPlan, m) -> list[int]:
    """The words a motion element spans, in output order (a group: across its items); [] when its anchors don't fit."""
    items = {it.id: it for it in story.items}
    seq = [i for iid in group_items(story, m.item, m.to_item) for i in range(items[iid].word_start, items[iid].word_end + 1)]
    if m.from_word not in seq or m.to_word not in seq or seq.index(m.from_word) > seq.index(m.to_word):
        return []
    return seq[seq.index(m.from_word):seq.index(m.to_word) + 1]


def mark_target(m, motion: list, story: StoryPlan) -> tuple[object, int] | None:
    """(the kinetic_stack, word index) a `mark` draws on: its `text` is one word of a stack in the same band, said while
    the stack builds (from_word inside the stack's span). Else None: the mark draws its own text in its band."""
    words = mo.stack_words(m.text)
    if m.kind.value != "mark" or len(words) != 1:
        return None
    key = _bare(words[0])
    for s in motion:
        if s.kind.value == "kinetic_stack" and s.band == m.band and m.from_word in span_words(story, s):
            shown = [_bare(w) for w in mo.stack_words(s.text)]
            if key in shown:
                return s, shown.index(key)
    return None


def motion_cues(events: list[MotionEvent], sfx: dict[str, dict], mood: str, editor_f: list[int], fps: Fraction,
                total: int, speech_lufs: float | None = None, extra: list[tuple[str, str, int]] | None = None) -> list[tuple[str, str, int, float]]:
    """(clip id, sfx asset id, anchor frame, gain dB) for every motion event's cues (reel.motion.CUES), in time order.

    Sounds come from the synthesised palette of `mood` (index tags mood:/role:; reel.sfx_synth): the n-th tile of a
    number_tiles list gets the n-th note up the scale (notes rise through a list); other roles take the role's variants
    in turn. Clash rule: a cue whose anchor frame is within CUE_CLASH_F frames of an Editor SFX's anchor frame (or of a
    cue already kept) is dropped — the Editor's sound wins. No palette on this machine (`reel assets synth` not run):
    no cues. Gain: each cue sits its role's CUE_UNDER_SPEECH_DB under `speech_lufs` (reel.motion.cue_gain_db)."""
    from reel.library import sfx_palettes

    pal = sfx_palettes(sfx).get(mood) or {}
    if not (events or extra) or not pal:
        return []
    ms = lambda v: tb.us_to_frame(v * 1000, fps)  # noqa: E731
    wanted: list[tuple[int, int, str, str, int]] = []  # (frame, order, clip id, role, note step)
    for ev in events:
        last = ev.reveal_f[-1:] or [ev.start_f]
        frames = {"start": [ev.start_f], "reveal": ev.reveal_f, "last_reveal": last, "dock": ev.dock_f}
        cues = [(role, f + ms(off), n) for role, at, off in mo.CUES.get(ev.kind, []) for n, f in enumerate(frames[at])]
        cues += [(role, mk.at_f + ms(off), 0) for mk in ev.marks for role, _at, off in mo.CUES["mark"]]  # marks on its words
        for k, (role, f, n) in enumerate(sorted(cues, key=lambda c: c[1])):
            if 0 <= f < total:
                wanted.append((f, len(wanted), f"cue_{ev.id}_{k}", role, n))
    notes: dict[str, int] = {}
    for sid, role, f in sorted(extra or [], key=lambda c: c[2]):  # a directed scene's own cues (design_cues); notes rise per scene
        if 0 <= f < total:
            n = notes.get(sid, 0) if role == "note" else 0
            notes[sid] = n + (role == "note")
            wanted.append((f, len(wanted), f"cue_{sid}_d{len(wanted)}", role, n))
    out, kept, used = [], list(editor_f), {}
    for f, _o, cid, role, n in sorted(wanted):
        choices = pal.get(role) or []
        if not choices or any(abs(f - g) <= mo.CUE_CLASH_F for g in kept):
            continue
        if role == "note":
            e = choices[min(n, len(choices) - 1)]
        else:
            e = choices[used.get(role, 0) % len(choices)]
            used[role] = used.get(role, 0) + 1
        kept.append(f)
        out.append((cid, e["id"], f, mo.cue_gain_db(role, e.get("lufs_m_max"), speech_lufs)))
    return out


def recolor_accent(tl: Timeline, old: str, new: str) -> Timeline:
    """The accent changed after compile (caption colours adapted to the footage): motion elements, designed scenes and
    keyword-swapped caption words in the answer colour follow it."""
    motion = [m.model_copy(update={"accent": new, "color": new if m.color == old else m.color}) for m in tl.motion]
    caps = tl.captions
    if caps and any(w.color == old for p in caps.pages for w in p.words):
        caps = caps.model_copy(update={"pages": [p.model_copy(update={"words": [w.model_copy(update={"color": new}) if w.color == old else w for w in p.words]})
                                                 for p in caps.pages]})
    out = tl.model_copy(update={"motion": motion, "captions": caps})
    if tl.designed:
        designed = [s.model_copy(update={"accent": new, "color": new if s.color == old else s.color}) for s in tl.designed]
        out = scene_assets(out.model_copy(update={"designed": designed}))
    return out


def scene_assets(tl: Timeline) -> Timeline:
    """Each designed scene's asset file is named after the hash of its render props (reel.scene_kit): recomputed whenever
    a scene's fields change after compile (an accent adapted to the footage), so the base never reuses a stale file."""
    from reel import scene_kit

    if not tl.designed:
        return tl
    fps = tb.parse_rate(tl.fps)
    assets = dict(tl.assets)
    for ev in tl.designed:
        a = assets[ev.asset]
        assets[ev.asset] = a.model_copy(update={"uri": scene_kit.uri_for(scene_kit.props(ev, float(fps), tl.width, tl.height))})
    return tl.model_copy(update={"assets": assets})


def camera_cuts(video: list, scene_cuts: dict[str, list[int]] | None, fps: Fraction) -> list[int]:
    """Output frames where the source cuts to another camera inside a base shot (perception scene cuts, µs on each clip's
    own clock, mapped through the shot's source range and speed)."""
    out = []
    for c in video:
        if not c.id.startswith("v_"):
            continue
        for t in (scene_cuts or {}).get(c.asset, []):
            if c.src_in_us < t < c.src_out_us:
                f = c.at_f + tb.us_to_frame(int((t - c.src_in_us) / (c.speed or 1.0)), fps)
                if c.at_f < f < c.at_f + c.dur_f:
                    out.append(f)
    return out


def clip_to_scenes(events: list, designed: list) -> list:
    """Overlay elements (motion, graphics) end where a designed scene begins; one that starts inside a scene is dropped
    (the validator refuses those; this is the frame-exact backstop after minimum durations and edge snaps)."""
    out = []
    for e in events:
        end = e.end_f
        if any(ev.start_f <= e.start_f < ev.end_f for ev in designed):
            continue
        for ev in designed:
            if e.start_f < ev.start_f < end:
                end = ev.start_f
        if end == e.end_f:
            out.append(e)
            continue
        upd = {"end_f": end}
        for k in ("reveal_f", "dock_f"):  # a beat that would land under the scene is gone (no cue for it either)
            if getattr(e, k, None):
                upd[k] = [f for f in getattr(e, k) if f < end]
        if getattr(e, "boxes", None):
            upd["boxes"] = [b.model_copy(update={"end_f": min(b.end_f, end)}) for b in e.boxes if b.start_f < end]
        out.append(e.model_copy(update=upd))
    return out


def scene_events(finish: FinishPlan, story: StoryPlan, by: dict[int, Word], word_out_frame, fps: Fraction, total: int, accent: str,
                 base_color: str, cutaways: list[tuple[int, int]], cuts: list[int], word_fixes: dict | None, script: str,
                 design: dict | None = None) -> list:
    """FinishPlan.scenes → SceneEvents on output frames. Frames come from the words like the motion track's; edges then:
    - a scene starting ≤ BROLL_SNAP_F frames after a base cut starts on it (no speaker flash before it);
    - a speaker sliver shorter than scene_kit.GAP_MERGE_F before the next cutaway (scene or full b-roll) is covered: the
      scene runs on to it;
    - a scene never runs into the next cutaway.
    Each scene carries the words said over it (relative frames), its key words marked, and its reveal frames. The captions
    are hidden over the whole scene, so "said over it" is every word that starts inside [start, end): its own span's and
    any the edges above carry it over (a list held past its last point, a sliver covered), each framed through its own
    item (and compile's close_blinks may add the words of a caption flash just before it)."""
    from reel import scene_kit
    from reel.schemas.timeline import SceneEvent, SceneWord

    items = {it.id: it for it in story.items}
    sec = lambda us: tb.us_to_frame(us, fps, mode="ceil")  # noqa: E731
    said = said_frames(story, by, word_out_frame)
    raw = []
    for s in finish.scenes:
        ids = group_items(story, s.item, s.to_item) or [s.item]

        def frame(w: int, end: bool = False, ids=ids) -> int:
            it = next((i for i in ids if items[i].word_start <= w <= items[i].word_end), ids[0])
            return word_out_frame(by[w], it, end=end)

        start = frame(s.from_word)
        end = max(start + sec(scene_kit.MIN_US), frame(s.to_word, end=True))
        count_f = 0
        if s.kind.value == "stat_scene":  # the count lands as the number is said, then holds to be read
            count_f = max(sec(500_000), frame(s.to_word) - start)
            end = max(end, start + count_f + sec(900_000))
        if s.kind.value in ("list_scene", "icon_scene") and s.reveal_words and s.reveal_words[-1] in by:
            # the last point / icon must be read, not flashed: hold the scene a beat past it (never into the next cutaway:
            # the clamp below). Coverage trial reel 1: 'Meaning' was on screen 0.4 s and the Reviewer never saw it
            end = max(end, frame(s.reveal_words[-1]) + sec(scene_kit.LAST_REVEAL_HOLD_US))
        raw.append((s, ids, frame, start, end, count_f))
    events = []
    for s, ids, frame, start, end, count_f in sorted(raw, key=lambda r: r[3]):
        # the next cutaway's start: the other scenes' and the full b-roll's (never this scene's own nominal start, which the
        # cut snap below may move: clamping to it cut a list to 3 frames)
        starts = sorted([a for a, _b in cutaways] + [r[3] for r in raw if r[0] is not s])
        cut_before = max((c for c in cuts if start - BROLL_SNAP_F <= c < start), default=None)
        if cut_before is not None and (not events or cut_before >= events[-1].end_f):
            start = cut_before
        prev_end = max([b for _a, b in cutaways if b <= start] + [e.end_f for e in events], default=None)
        if prev_end is not None and 0 < start - prev_end < scene_kit.GAP_MERGE_F:  # a b-roll just before: no speaker sliver between
            start = prev_end
        nxt = min((a for a in starts if a > start), default=total)
        if nxt - end < scene_kit.GAP_MERGE_F:
            end = nxt
        ahead = min((c for c in cuts if end < c <= end + BROLL_SNAP_F), default=None)
        if ahead is not None and ahead <= nxt:
            end = ahead
        end = min(end, nxt, total)
        if end - start < 2:
            continue
        span = [i for iid in ids for i in range(items[iid].word_start, items[iid].word_end + 1)]
        span = span[span.index(s.from_word):span.index(s.to_word) + 1] if s.from_word in span and s.to_word in span else []
        keys = [_bare(t) for t in mo.stack_words(s.text)] if s.kind.value in ("type_scene", "quote_scene", scene_kit.CUSTOM) else []
        ws, k = [], 0
        for i in span:
            w = by.get(i)
            if w is None or w.filler:
                continue
            text = caption_text(_fixed(w, w, word_fixes), script)
            is_key = k < len(keys) and _bare(text) == keys[k]
            k += is_key
            ws.append(SceneWord(text=text, f=max(0, frame(i) - start), end_f=max(1, frame(i, end=True) - start), key=is_key))
        # words said over the scene outside its own span (its edges moved past from_word / to_word): drawn too, never key
        mine = set(span)
        extra = [(f, e, i) for f, e, _iid, i, _t in said if start <= f < end and i not in mine]
        if extra:
            for f, e, i in extra:
                w = by[i]
                ws.append(SceneWord(text=caption_text(_fixed(w, w, word_fixes), script), f=f - start, end_f=max(1, e - start), key=False))
            ws.sort(key=lambda x: x.f)
        kind, extra = s.kind.value, {}
        if kind == scene_kit.CUSTOM:
            # the scene's own code, look and icons come from the design stage (design/manifest.json). `design` None = the
            # provisional compile the design stage itself runs (the scene keeps its kind, no code yet); a scene whose design
            # failed, or was never made, falls back to the kit's type_scene of its key words: a reel never fails on design
            made = ((design or {}).get("scenes") or {}).get(s.id) or {}
            if design is not None and made.get("status") != "ok":
                kind = "type_scene"
            elif design is not None:
                extra = {"code": made["sha"], "look": dict(design.get("look") or {}), "icons": list(made.get("icons") or [])}
        if kind in ("list_scene", "icon_scene") or (kind == scene_kit.CUSTOM and s.reveal_words):
            reveal = [max(0, frame(w) - start) for w in s.reveal_words]
        elif kind == "stat_scene":
            reveal = [count_f]
        else:
            reveal = [w.f for w in ws if w.key]
        events.append(SceneEvent(id=s.id, kind=kind, start_f=start, end_f=end, asset=f"{scene_kit.ASSET_PREFIX}{s.id}", text=s.text.strip(),
                                 items=[x.strip() for x in s.items], reveal_f=reveal, value=s.value, count_f=count_f, style=s.style or "dark",
                                 color=mo.color_of(s.color_role or "answer", accent, base_color), accent=accent, words=ws, index=len(events), **extra))
    return events


def design_cues(designed: list, design: dict | None, fps: Fraction) -> list[tuple[str, str, int]]:
    """(scene id, role, absolute frame) for every sound cue a directed scene's designer asked for (design/manifest.json:
    `cues` = [{role, at, nth, offset_ms}], `at` = "start" or a word said in the scene). Resolved against the scene's words
    as compiled, so a re-timed cut moves the sound with the move it belongs to."""
    from reel import scene_kit

    out = []
    for ev in designed:
        if ev.kind != scene_kit.CUSTOM:
            continue
        for c in (((design or {}).get("scenes") or {}).get(ev.id) or {}).get("cues") or []:
            if c.get("role") not in mo.CUE_UNDER_SPEECH_DB:
                continue
            at = str(c.get("at") or "start")
            if at == "start":
                f = 0
            else:
                hits = [w.f for w in ev.words if _bare(w.text) == _bare(at)]
                if not hits:
                    continue
                f = hits[min(int(c.get("nth") or 0), len(hits) - 1)]
            out.append((ev.id, c["role"], ev.start_f + f + tb.us_to_frame(int(c.get("offset_ms") or 0) * 1000, fps)))
    return out


def speech_regions(story: StoryPlan, by: dict[int, Word], word_out_frame, fps: Fraction, merge_us: int = 300_000) -> list[list[int]]:
    """Kept speech as merged [start, end) output-frame spans (for ducking)."""
    spans = sorted((word_out_frame(by[i], it.id), word_out_frame(by[i], it.id, end=True))
                   for it in story.items for i in range(it.word_start, it.word_end + 1))
    gap = tb.us_to_frame(merge_us, fps)
    out: list[list[int]] = []
    for s, e in spans:
        if out and s - out[-1][1] <= gap:
            out[-1][1] = max(out[-1][1], e)
        else:
            out.append([s, e])
    return out


def compile_timeline(
    story: StoryPlan,
    finish: FinishPlan | None,
    words: WordTable,
    clips: dict[str, ClipInfo],
    fps: Fraction,
    idx: Indexes,
    *,
    width: int = 1080,
    height: int = 1920,
    edges: dict[int, tuple[int, int]] | None = None,
    brand_family: str | None = None,
    brand_tokens: dict[str, str] | None = None,
    brand_look: str | None = None,
    word_fixes: dict[int, str] | None = None,
    brand_accent: str | None = None,
    brand_logo: str | None = None,
    vad: dict[str, list[list[int]]] | None = None,
    scene_cuts: dict[str, list[int]] | None = None,
    levels: dict[str, Levels] | None = None,
    sound_mood: str | None = None,
    design: dict | None = None,
) -> Timeline:
    """Brand kit (family lock + tokens) overrides the Editor's caption choices (ADR-0017). `levels` (per-clip sound
    level envelopes, reel.boundaries) move every real cut edge onto a quiet point; None keeps the edges as computed.
    `sound_mood` (the house style's) picks the synthesised palette the motion track's cues come from (default reflective)."""
    finish = finish or empty_finish()
    by = words.by_index()
    assets: dict[str, Asset] = {c.id: Asset(id=c.id, kind=AssetKind.video, uri=c.uri, duration_us=c.duration_us) for c in clips.values()}

    # ---- base clips: word ranges → mezzanine frames → output grid. A line with long inner pauses
    # becomes several shots (pause tightening); every shot keeps its own words for provenance.
    max_pause_us = max(0, story.max_pause_ms) * 1000
    # items whose picture and sound play at normal speed with no freeze: only these can continue seamlessly into the next
    plain = {it.id for it in story.items} - ({sp.item for sp in finish.speeds} | {h.item for h in finish.holds} if finish else set())
    spans = []  # (item, shot no., in_f, out_f, first word, last word)
    for it in story.items:
        clip = clips.get(it.clip)
        item_words = [by.get(i) for i in range(it.word_start, it.word_end + 1)]
        if clip is None or not item_words or any(w is None or w.clip != it.clip for w in item_words):
            raise CompileError(f"item {it.id}: invalid clip/word range — run `reel validate` first")
        shots: list[list] = []
        ranges = []
        for group in pause_groups(item_words, max_pause_us, edges):
            start_us, end_us = _source_range(group, words.clip_words(it.clip), clip, edges)
            ranges += split_on_silence(start_us, end_us, group, (vad or {}).get(it.clip, []), max_pause_us)
        cw = words.clip_words(it.clip)
        pos = {w.i: k for k, w in enumerate(cw)}
        for start_us, end_us, group in ranges:
            k0, k1 = pos[group[0].i], pos[group[-1].i]
            lo = (edges or {}).get(cw[k0 - 1].i, (0, cw[k0 - 1].end_us))[1] if k0 > 0 else 0
            hi = (edges or {}).get(cw[k1 + 1].i, (cw[k1 + 1].start_us, 0))[0] if k1 + 1 < len(cw) else clip.duration_us
            start_us, end_us = snap_off_camera_cuts(start_us, end_us, group, (scene_cuts or {}).get(it.clip, []), edges, lo, hi)
            in_f = tb.us_to_frame(start_us, fps, mode="floor")
            out_f = min(tb.us_to_frame(end_us, fps, mode="ceil"), tb.us_to_frame(clip.duration_us, fps, mode="floor"))
            if out_f <= in_f:
                out_f = in_f + 1
            if shots and in_f <= shots[-1][1]:  # the pause is shorter than a frame after padding: no cut
                shots[-1][1], shots[-1][3] = max(out_f, shots[-1][1]), group[-1].i
            else:
                shots.append([in_f, out_f, group[0].i, group[-1].i])
        if spans:
            spans[-1], shots[0] = continuous_join(spans[-1], shots[0], it, cw, pos, edges, max_pause_us, fps, plain)
        spans += [(it, n, a, b, w0, w1) for n, (a, b, w0, w1) in enumerate(shots)]
    if levels:
        spans = snap_cut_edges(spans, words, clips, fps, levels, edges, scene_cuts)
    # validator: non-speech items only, 0.25–4×; a ramp uses its average rate for the length and word mapping
    rate = {sp.item: 1.0 / ramp_factor(sp.rate, sp.ramp_to) for sp in finish.speeds}
    ramp = {sp.item: (sp.rate, sp.ramp_to) for sp in finish.speeds if sp.ramp_to}
    hold = {h.item: h.frames for h in finish.holds}
    last_shot = {it.id: max(n for (i2, n, *_r) in spans if i2.id == it.id) for it in story.items}
    segments = tb.layout_segments([max(1, round((out - inn) / rate.get(it.id, 1.0))) + (hold.get(it.id, 0) if n == last_shot[it.id] else 0)
                                   for it, n, inn, out, _a, _b in spans])

    video: list[VideoClip] = []
    audio: list[AudioClip] = []
    item_seg: dict[str, list[tuple[int, int, int, int, int]]] = {}  # item id → shots (at_f, dur_f, in_f, first word, last word)
    vclips: dict[str, list[VideoClip]] = {}
    for (it, n, in_f, out_f, w0, w1), seg in zip(spans, segments):
        prov = Provenance(item=it.id, words=[w0, w1])
        sid = it.id if n == 0 else f"{it.id}.{n + 1}"
        r0, r1 = ramp.get(it.id, (rate.get(it.id, 1.0), 0.0))
        v = VideoClip(id=f"v_{sid}", asset=it.clip, at_f=seg.out_start, dur_f=seg.out_frames,
                      src_in_us=tb.frame_to_us(in_f, fps), src_out_us=tb.frame_to_us(out_f, fps), speed=r0, speed_to=r1,
                      hold_f=hold.get(it.id, 0) if n == last_shot[it.id] else 0, src=prov)
        video.append(v)
        audio.append(AudioClip(
            id=f"a_{sid}", asset=it.clip, at_f=seg.out_start, dur_f=seg.out_frames,
            src_in_us=tb.frame_to_us(in_f, fps), speed=rate.get(it.id, 1.0), role="voice", src=prov,
        ))
        item_seg.setdefault(it.id, []).append((seg.out_start, seg.out_frames, in_f, w0, w1))
        vclips.setdefault(it.id, []).append(v)
    total = segments[-1].out_end if segments else 0
    if finish.jl_cuts and levels:
        # J/L: only the voice clips move, each still in sync with its own picture, so every kept word is heard on the
        # frame it was heard before — captions, punch-ins, SFX on words and ducking (all mapped from words through the
        # picture) are unaffected. The picture rule is the validator's (it needs speakers.json); the sound rules apply here.
        accepted, _problems = jl_plan(video, story, finish.jl_cuts, words, clips, fps, levels, edges=edges, scene_cuts=scene_cuts,
                                      plain=plain, picture=False)
        audio = apply_jl(audio, video, story, finish.jl_cuts, accepted, fps)

    # ---- split-screen layouts: every shot of a stacked item (no zoom on a stack: no jump-cut zoom or beat pulse either)
    stacked = {lay.item for lay in finish.layouts}
    for item_id in stacked:
        for v in vclips.get(item_id, []):
            v.layout = "stack"

    def shot_of(item_id: str, wi: int) -> int:
        shots = item_seg[item_id]
        return next((k for k, s in enumerate(shots) if s[3] <= wi <= s[4]), len(shots) - 1)

    def item_end(item_id: str) -> int:
        at_f, dur_f, *_ = item_seg[item_id][-1]
        return at_f + dur_f

    def word_out_frame(w: Word, item_id: str, *, end: bool = False) -> int:
        at_f, dur_f, in_f, _w0, _w1 = item_seg[item_id][shot_of(item_id, w.i)]
        f = tb.us_to_frame(w.end_us if end else w.start_us, fps, mode="ceil" if end else "floor") - in_f
        f = round(f / rate.get(item_id, 1.0))
        return at_f + max(0, min(f, dur_f))

    # ---- punch-ins (clip-relative keyframes); a punch holds through the rest of its line, across
    # the jump cuts that pause tightening made inside it
    by_shot: dict[tuple[str, int], list] = {}
    for p in finish.punch_ins:
        by_shot.setdefault((p.item, shot_of(p.item, p.at_word)), []).append(p)
    for item_id, shots in vclips.items():
        if item_id in stacked:
            continue
        carried = 1.0
        for n, clip in enumerate(shots):
            ps = sorted(by_shot.get((item_id, n), []), key=lambda p: p.at_word)
            if not ps and carried == 1.0 and n % 2 == 1:
                # a pause-tightening jump cut on the same framing reads as a mistake; a subtle punch on every other
                # shot makes it read as intended (the pro way to hide a jump cut). The Editor's own punches win.
                clip.scale.append(Keyframe(f=0, v=JUMP_CUT_ZOOM, ease=Ease.hold))
                continue
            if ps or carried != 1.0:
                clip.scale.append(Keyframe(f=0, v=carried, ease=Ease.hold))
            cap = punch_cap(clips.get(clip.asset), width, height)
            for p in ps:
                scale = min(p.scale, cap) if cap else p.scale  # within what the source's pixels allow
                k = word_out_frame(by[p.at_word], p.item) - clip.at_f
                if clip.scale and clip.scale[-1].f > k:  # the previous ramp is still running: stop it where it is now
                    a, b = clip.scale[-2], clip.scale[-1]
                    t = (k - a.f) / max(1, b.f - a.f)
                    clip.scale[-1] = Keyframe(f=k, v=round(a.v + (b.v - a.v) * _ease_value(b.ease, t), 4), ease=b.ease)
                if p.ramp_frames == 0:
                    clip.scale.append(Keyframe(f=k, v=scale, ease=Ease.hold))
                else:
                    clip.scale.append(Keyframe(f=k, v=clip.scale[-1].v, ease=p.ease))
                    clip.scale.append(Keyframe(f=min(k + p.ramp_frames, clip.dur_f), v=scale, ease=p.ease))
            if clip.scale:
                carried = clip.scale[-1].v

    # ---- transitions at cuts
    # ---- transitions at cuts: flashes are overlay events (Remotion), the rest need both shots (ffmpeg)
    transitions, flashes = [], []
    for t in finish.transitions:
        if t.type == TransitionType.flash:
            flashes.append(FlashEvent(id=t.id, at_f=item_end(t.after_item), frames=t.frames, color=t.color))
        else:  # P2: intensity / color are left out of the JSON at 0 / "" (the classic look)
            transitions.append(TransitionEvent(id=t.id, at_f=item_end(t.after_item), type=t.type, frames=t.frames,
                                               intensity=t.intensity, color=t.color))

    # ---- hook title over the opening line
    titles = []
    if finish.hook_title.text.strip() and story.items:
        first_end = item_end(story.items[0].id)
        lo, hi = tb.us_to_frame(TITLE_MIN_US, fps, mode="ceil"), tb.us_to_frame(TITLE_MAX_US, fps)
        titles.append(TitleEvent(id="hook_title", text=finish.hook_title.text.strip(), start_f=0, end_f=min(max(first_end, lo), hi, total),
                                 layer="behind" if finish.hook_title.style == "behind" else "front"))

    # ---- captions on output frames
    family = brand_family if brand_family in idx.caption_families else finish.captions.family
    fam = idx.caption_families.get(family, {})
    max_words = int(fam.get("max_words", 3))
    editor_tokens = {tok.key: tok.value for tok in finish.captions.tokens} if family == finish.captions.family else {}
    tokens = {**(fam.get("tokens") or {}), **editor_tokens, **(brand_tokens or {})}
    emph = set(finish.captions.emphasis_words)
    cap_script = finish.captions.script
    accent = brand_accent or tokens.get("emph_color") or "#FFD400"
    base_color = tokens.get("base_color") or tokens.get("speaker_a") or "#FFFFFF"
    # motion keyword_swap: the word in another face, coloured by its role (the caption renderer draws it)
    swaps = {m.from_word: (m.face, mo.color_of(m.color_role, accent, base_color)) for m in finish.motion if m.kind.value in mo.CAPTION_KINDS}
    kept = [by[i] for it in story.items for i in range(it.word_start, it.word_end + 1) if not by[i].filler]
    timing = "phrase" if unreliable_timing(kept) else "word"
    pages: list[CaptionPage] = []
    prev_caption: str | None = None
    for it in story.items:
        ws = clean_caption_words([by[i] for i in range(it.word_start, it.word_end + 1) if not by[i].filler], prev_caption)
        prev_caption = ws[-1].text if ws else prev_caption
        # one line per page (pro reference: 1–3 word pages on a fixed line); fuller pages only when speech is fast
        for group in balanced_pages(ws, max_words, page_char_budget(tokens)):
            cw = [CaptionWord(i=w.i, text=caption_text(_fixed(w, by[w.i], word_fixes), cap_script), start_f=word_out_frame(w, it.id),
                              end_f=word_out_frame(w, it.id, end=True), emph=w.i in emph,
                              **(dict(zip(("face", "color"), swaps[w.i])) if w.i in swaps else {}))
                  for w in group]
            start_f = cw[0].start_f
            end_f = max(cw[-1].end_f, start_f + tb.us_to_frame(MIN_CAPTION_US, fps, mode="ceil"))
            pages.append(CaptionPage(start_f=start_f, end_f=end_f, words=cw))
    # captions must not blink: a page holds through short pauses until the next page starts, and
    # stays at least PAGE_MIN_US (found on a real podcast: 0.2 s pages and gaps read as flicker)
    hold = tb.us_to_frame(PAGE_HOLD_US, fps)
    min_f = tb.us_to_frame(PAGE_MIN_US, fps, mode="ceil")
    for a, b in zip(pages, pages[1:]):
        if 0 < b.start_f - a.end_f <= hold:
            a.end_f = b.start_f
        a.end_f = max(a.end_f, min(a.start_f + min_f, b.start_f))
        if a.end_f > b.start_f:  # no overlapping pages
            a.end_f = b.start_f
    if pages:
        pages[-1].end_f = min(max(pages[-1].end_f, pages[-1].start_f + min_f), total)
    captions = CaptionTrack(family=family, tokens=tokens, script=cap_script, timing=timing, pages=pages)

    # ---- SFX, peak-aligned
    def place_sfx(clip_id: str, asset_id: str, anchor_f: int, gain_db: float) -> None:
        """An sfx clip whose peak lands on anchor_f (an Editor SFX or a motion cue)."""
        meta = idx.sfx[asset_id]
        peak_f = tb.us_to_frame(int(meta.get("peak_ms", 0)) * 1000, fps)
        dur_sfx = max(1, tb.us_to_frame(int(meta.get("duration_ms", 500)) * 1000, fps, mode="ceil"))
        start = anchor_f - peak_f
        skip_f = max(0, -start)  # anchor earlier than the sound's lead-in: drop the head so the peak still lands
        start = max(0, start)
        dur_sfx = min(dur_sfx - skip_f, total - start)
        if dur_sfx <= 0:
            return
        assets.setdefault(asset_id, Asset(id=asset_id, kind=AssetKind.sfx, uri=meta.get("file", ""), duration_us=int(meta.get("duration_ms", 0)) * 1000,
                                          **_licence(meta)))
        audio.append(AudioClip(id=clip_id, asset=asset_id, at_f=start, dur_f=dur_sfx, src_in_us=tb.frame_to_us(skip_f, fps), gain_db=gain_db, role="sfx"))

    editor_sfx_f: list[int] = []  # where the Editor's SFX land (motion cues keep clear of them)
    for c in finish.sfx:
        if c.anchor == SfxAnchor.cut_after_item:
            anchor_f = item_end(c.item)
        else:
            anchor_f = word_out_frame(by[c.word], c.item)
        editor_sfx_f.append(anchor_f)
        place_sfx(c.id, c.sfx, anchor_f, c.gain_db)

    # ---- music bed: a beat lands on the first cut; ducked under every kept speech span
    ducking = []
    if finish.music.track != "none":
        meta = idx.music[finish.music.track]
        assets.setdefault(finish.music.track, Asset(id=finish.music.track, kind=AssetKind.music, uri=meta.get("file", ""),
                                                    duration_us=int(meta.get("duration_ms", 0)) * 1000, **_licence(meta)))
        first_cut_us = tb.frame_to_us(segments[0].out_end, fps) if len(segments) > 1 else 0
        cuts_us = [tb.frame_to_us(sg.out_end, fps) for sg in segments[:-1]]
        hook_shots = item_seg.get(story.items[0].id) if story.items else None
        hook_end_us = tb.frame_to_us(hook_shots[-1][0] + hook_shots[-1][1], fps) if hook_shots else None
        offset_us = music_offset_us(meta, first_cut_us, tb.frame_to_us(total, fps), cuts_us, hook_end_us)
        audio.append(AudioClip(id="music", asset=finish.music.track, at_f=0, dur_f=total, src_in_us=offset_us, gain_db=finish.music.gain_db, role="music"))
        ducking.append(Ducking(depth_db=finish.music.duck_db, regions_f=speech_regions(story, by, word_out_frame, fps)))
        if finish.beat_pulse > 0:
            add_beat_pulses(video, meta, offset_us, total, fps, finish.beat_pulse)

    # ---- b-roll: `full` replaces the base picture (ffmpeg), `pip` is a card in the overlay (Remotion)
    pips = []
    from reel.broll import best_src_in_us

    spans = [(word_out_frame(by[b.from_word], b.item), word_out_frame(by[b.to_word], b.item, end=True)) for b in finish.broll]
    spans = [(s, max(s + 1, e)) for s, e in spans]
    full = [k for k, b in enumerate(finish.broll) if b.mode != "pip"]
    spans = snap_broll_edges(spans, full, [v.at_f for v in video if v.id.startswith("v_") and v.at_f > 0],
                             {k: tb.us_to_frame(int(idx.broll[finish.broll[k].asset].get("duration_ms", 0)) * 1000, fps, mode="floor") for k in full})
    for b, (start, end) in zip(finish.broll, spans):
        meta = idx.broll[b.asset]
        src_in = best_src_in_us(meta, tb.frame_to_us(end - start, fps))
        if b.mode == "pip":
            pips.append(PipEvent(id=b.id, uri=meta.get("file", ""), start_f=start, end_f=end, src_in_us=src_in))
            continue
        assets.setdefault(b.asset, Asset(id=b.asset, kind=AssetKind.video, uri=meta.get("file", ""), duration_us=int(meta.get("duration_ms", 0)) * 1000,
                                         **_licence(meta)))
        video.append(VideoClip(id=f"br_{b.id}", asset=b.asset, at_f=start, dur_f=end - start, src_in_us=src_in,
                               src_out_us=src_in + tb.frame_to_us(end - start, fps), src=Provenance(item=b.item, words=[b.from_word, b.to_word])))

    # ---- footage effects on word windows (ffmpeg, after the cut)
    effects = []
    for e in finish.effects:
        start = word_out_frame(by[e.from_word], e.item)
        end = max(start + 2, word_out_frame(by[e.to_word], e.item, end=True))
        effects.append(EffectEvent(id=e.id, type=e.type.value, start_f=start, end_f=min(end, total), intensity=e.intensity))

    # ---- motion graphics (overlay): word windows; progress bar and logo span the whole reel
    graphics = []
    for g in finish.graphics:
        if g.kind.value in WHOLE_REEL_GRAPHICS:
            start, end = 0, total
        else:
            start = word_out_frame(by[g.from_word], g.item)
            min_us = GRAPHIC_MIN_US_BY_KIND.get(g.kind.value, GRAPHIC_MIN_US)
            end = max(start + tb.us_to_frame(min_us, fps, mode="ceil"), word_out_frame(by[g.to_word], g.item, end=True))
        count_end = 0
        if g.kind.value == "counter":  # the count lands on the word that says the number, then holds to be read
            count_end = max(start + tb.us_to_frame(500_000, fps), word_out_frame(by[g.to_word], g.item))
            end = max(end, count_end + tb.us_to_frame(1_200_000, fps))
        if g.kind.value == "cta_card":
            end = total  # an end card stays to the last frame
        if g.kind.value == "logo_watermark" and not brand_logo:
            continue  # validated upstream; never draw an empty logo
        graphics.append(GraphicEvent(id=g.id, kind=g.kind.value, start_f=start, end_f=min(end, total), text=g.text.strip(), emoji=g.emoji.strip(),
                                     value=g.value, style=g.style, position=g.position, x=g.x, y=g.y, accent=accent,
                                     uri=brand_logo if g.kind.value == "logo_watermark" else g.asset if g.kind.value == "lottie" else "",
                                     count_end_f=count_end))

    # ---- motion track (overlay kit): word anchors → frames, caption-hide windows, the boxes each element paints in
    motion, captions.hidden = motion_events(finish, story, by, word_out_frame, fps, total, width, height, accent, base_color,
                                            text_of=lambda w: caption_text(_fixed(w, w, word_fixes), cap_script))

    # ---- coverage-first: designed full-screen scenes on the picture track (reel.scene_kit). Each shows the words said over
    # it, so the captions are hidden there; its file is named by the hash of its render props (scene_assets below)
    designed = []
    if finish.scenes:
        from reel import scene_kit

        full_broll = [(c.at_f, c.at_f + c.dur_f) for c in video if c.id.startswith("br_")]
        base_cuts = [v.at_f for v in video if v.id.startswith("v_") and v.at_f > 0]
        # camera changes inside a base shot are picture cuts too: a scene starting 5 frames after the source cut to another
        # camera left those frames of the other person showing (trial reel 3, a Reviewer major); the scene snaps onto them
        base_cuts = sorted(set(base_cuts) | set(camera_cuts(video, scene_cuts, fps)))
        designed = scene_events(finish, story, by, word_out_frame, fps, total, accent, base_color, full_broll, base_cuts, word_fixes, cap_script, design)
        for ev in designed:
            s = next(x for x in finish.scenes if x.id == ev.id)
            assets[ev.asset] = Asset(id=ev.asset, kind=AssetKind.video, uri="", duration_us=tb.frame_to_us(ev.end_f - ev.start_f, fps),
                                     license=scene_kit.LICENCE)
            video.append(VideoClip(id=f"{scene_kit.PREFIX}{ev.id}", asset=ev.asset, at_f=ev.start_f, dur_f=ev.end_f - ev.start_f, src_in_us=0,
                                   src_out_us=tb.frame_to_us(ev.end_f - ev.start_f, fps), src=Provenance(item=s.item, words=[s.from_word, s.to_word])))
        captions.hidden, designed = close_blinks(merge_windows(captions.hidden + [[ev.start_f, ev.end_f] for ev in designed]),
                                                 said_frames(story, by, word_out_frame, lambda w: caption_text(_fixed(w, w, word_fixes), cap_script)),
                                                 designed, tb.us_to_frame(HIDE_MIN_US, fps, mode="ceil"))
        # nothing in the overlay draws over a scene: an element's minimum on-screen time (a stack's 1.2 s) must not carry it
        # into the scene that follows (trial reel 1: 'SATISFACTION' ghosted over the icon scene's first frames)
        motion = clip_to_scenes(motion, designed)
        graphics = [g for g in clip_to_scenes([g for g in graphics if g.kind not in WHOLE_REEL_GRAPHICS], designed)] + \
            [g for g in graphics if g.kind in WHOLE_REEL_GRAPHICS]

    # ---- P2 footage fx under cards and behind the speaker (docs/product/fx-footage.md)
    from reel import fx

    backdrops = fx.backdrop_events(finish, graphics, motion, fps)
    cutouts = fx.cutout_events(finish, by, word_out_frame, transitions, fps, total, accent, idx, assets, _licence)
    words_behind = {c.id: c.text.strip() for c in finish.cutouts}
    titles += [TitleEvent(id=f"cutout_{e.id}", text=words_behind[e.id], start_f=e.start_f, end_f=e.end_f, role="cutout", layer="behind")
               for e in cutouts if words_behind.get(e.id)]
    # ---- sound from motion: each element's fixed cues, from the synthesised pack in the style's mood (ordinary sfx clips)
    allowed = {k: v for k, v in idx.sfx.items() if k not in idx.refused} if motion or designed else {}  # the licence gate's refusals hold for cues too
    used_s: dict[str, float] = {}
    for it in story.items:  # the speech the cues sit under: each clip's level, weighted by its words' time in the reel
        ws_ = [by[i] for i in range(it.word_start, it.word_end + 1) if i in by]
        if ws_:
            used_s[it.clip] = used_s.get(it.clip, 0.0) + (ws_[-1].end_us - ws_[0].start_us) / 1e6
    speech = mo.speech_stem_lufs([(levels[c].speech_db, s) for c, s in used_s.items() if levels and c in levels])
    cue_events = motion + [MotionEvent(id=ev.id, kind=ev.kind, start_f=ev.start_f, end_f=ev.end_f, band="center",  # scenes cue like the kit
                                       reveal_f=[ev.start_f + r for r in ev.reveal_f]) for ev in designed]
    for clip_id, asset_id, at_f, gain in motion_cues(cue_events, allowed, sound_mood or mo.DEFAULT_MOOD, editor_sfx_f, fps, total, speech,
                                                     extra=design_cues(designed, design, fps)):
        place_sfx(clip_id, asset_id, at_f, gain)

    return scene_assets(Timeline(
        fps=f"{fps.numerator}/{fps.denominator}", width=width, height=height, duration_f=total,
        assets=assets, video=video, audio=audio, transitions=transitions, ducking=ducking, captions=captions,
        titles=titles, flashes=flashes, pips=pips, effects=effects, graphics=graphics, motion=motion, backdrops=backdrops, cutouts=cutouts, designed=designed,
        grade=Grade(look=brand_look or finish.grade.look, strength=finish.grade.strength if finish.grade.look != "none" or brand_look else 0.0,
                    grain=finish.grade.grain, vignette=finish.grade.vignette),
        plan_ref={"story": _digest(story), "finish": _digest(finish)},
    ))


def dry_run(story: StoryPlan, words: WordTable, clips: dict[str, ClipInfo], fps: Fraction, idx: Indexes,
            edges: dict[int, tuple[int, int]] | None = None, vad: dict | None = None, scene_cuts: dict | None = None) -> str:
    """Read-back script Claude sees before committing a story (ADR-0016)."""
    tl = compile_timeline(story, None, words, clips, fps, idx, edges=edges, vad=vad, scene_cuts=scene_cuts)
    by = words.by_index()
    lines = []
    tightened = 0
    for it in story.items:
        shots = [c for c in tl.video if c.src.item == it.id]
        t0 = float(Fraction(shots[0].at_f) / fps)
        dur = float(Fraction(sum(c.dur_f for c in shots)) / fps)
        text = " ".join(by[i].text for i in range(it.word_start, it.word_end + 1))
        tightened += len(shots) - 1
        cut = f" [{len(shots) - 1} pause(s) cut]" if len(shots) > 1 else ""
        lines.append(f"[{t0:6.2f}s +{dur:5.2f}s] {it.id} ({it.beat}): {text}{cut}")
    total_s = float(Fraction(tl.duration_f) / fps)
    cuts = max(0, len(story.items) - 1)
    lines.append(f"TOTAL {total_s:.2f}s · {len(story.items)} items · {cuts} cuts + {tightened} pause cuts (max_pause_ms={story.max_pause_ms}) · "
                 f"{(cuts + tightened) / total_s * 60 if total_s else 0:.1f} cuts/min")
    return "\n".join(lines)
