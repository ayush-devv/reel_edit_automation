"""The motion track's kit (docs/product/motion-track-spec.md): per-kind limits, styles, minimum durations and the band
geometry shared by compile (frames, QA boxes), validate (rules) and the renderer kit (renderer/src/kit/<kind>.tsx draws
inside the boxes compile stores on each MotionEvent).

keyword_swap is drawn by the captions, the other kinds by renderer/src/kit (DRAWN: what the validator accepts). Sound comes from the
motion too: CUES is each kind's fixed cue table (mirrored in renderer/src/kit/cues.ts), which compile turns into sfx
AudioClips from the synthesised pack (reel.sfx_synth) in the house style's mood.
"""

from __future__ import annotations

KINDS = ("kinetic_stack", "number_tiles", "keyword_swap", "icon_pop", "mark", "orbit_ring", "path_trail", "burst")
DRAWN = set(KINDS)
CAPTION_KINDS = {"keyword_swap"}  # lowered into caption word fields, not a MotionEvent
HIDES_CAPTION = {"kinetic_stack"}  # kinds that show the line itself, so they may hide the captions under them
# per kind; "" = the default. orbit_ring "face": the ring circles the speaker's face (band center; no centre word)
STYLES = {"kinetic_stack": {"", "slam"}, "number_tiles": {"", "tracker"}, "orbit_ring": {"", "face"}}
ACCENT_KINDS = {"orbit_ring", "path_trail", "burst"}  # the designed accents: at most one per RING_GAP_S
MARKS = {"highlight", "strike", "underline", "circle", "box"}
FACES = {"script", "serif", "condensed", "display"}
COLOR_ROLES = {"problem", "answer", "neutral"}
PROBLEM = "#FF4D5E"  # the problem role's colour; answer = the accent, neutral = the caption base colour

STACK_MAX_WORDS = 4
STACK_MAX_CHARS = 20  # one line at the reel's biggest type: longer stacks shrank below caption size
TILES_MAX = 5
TILE_MAX_CHARS = 18  # one tile label, on one line
ICON_LABEL_MAX_WORDS = 3
CENTRE_MAX_WORDS = 2  # orbit_ring / burst centre word(s)
ORBIT_MAX = 6  # icons on an orbit ring
BURST_COUNT = (3, 24)
RING_GAP_S = 10.0  # at most one designed accent (ACCENT_KINDS) per this many seconds
MOTION_MAX = 12

# a kind stays on screen at least this long (its entrance plus a beat to read)
MIN_US = {"kinetic_stack": 1_200_000, "number_tiles": 2_500_000, "icon_pop": 1_000_000, "mark": 900_000, "orbit_ring": 2_000_000,
          "path_trail": 1_500_000, "burst": 1_200_000}
STACK_STAGGER_US = 170_000  # kinetic_stack without reveal words: one word every this long
TRAIL_STAGGER_US = 220_000  # path_trail without reveal words: the dot reaches one word every this long
REVEALS = {"kinetic_stack": STACK_STAGGER_US, "path_trail": TRAIL_STAGGER_US}  # kinds that build text word by word
TILE_HOLD_US = 1_000_000  # a tile stays in its band this long before it docks (sooner when the next tile pops)
DOCK_US = 400_000  # the flight from the band into the tracker
DOCK_LEAD_F = 2  # a tile docks at least this many frames before the next one pops

# Bands in output px from the platform-UI safe zones (overlay.SAFE): upper = under the top UI, above the head; lower =
# under the caption line (~0.64 H), above the bottom UI; center = the chest. behind_head = the hook title's matte window.
BAND_SPAN = {"upper": (None, 0.10), "center": (0.40, 0.16), "lower": (0.67, None), "behind_head": (None, 0.25)}


def band_rect(band: str, width: int, height: int, safe: dict | None = None) -> tuple[float, float, float, float]:
    """(x0, y0, x1, y1) output px of a band."""
    if safe is None:
        from reel.overlay import SAFE

        safe = SAFE
    top, size = BAND_SPAN[band]
    y0 = safe["top"] if top is None else top * height
    y1 = height - safe["bottom"] if size is None else y0 + size * height
    x0, x1 = (0, width) if band == "behind_head" else (safe["left"], width - safe["right"])
    return float(x0), float(y0), float(x1), float(y1)


def face_zone(width: int, height: int, safe: dict | None = None) -> tuple[float, float, float, float]:
    """Where an orbit_ring around the speaker's face may paint: the upper and center bands and the head between them,
    inside the side safe zones (the kit circles the face box inside it)."""
    x0, y0, x1, _ = band_rect("upper", width, height, safe)
    return x0, y0, x1, band_rect("center", width, height, safe)[3]


# ---- keep-out (P0 trial: a ring sat on the chin, the tracker across the scalp, the hook stack squeezed into a strip)
# The speaker's head, not just the detected face: hair and scalp above it, chin and beard below, ears either side, plus a
# margin. Every motion box keeps clear of it; the kit draws inside the boxes.
HEAD_UP, HEAD_DOWN, HEAD_SIDE = 0.65, 0.40, 0.25  # × the face box's height / height / width
HEAD_MARGIN_PX = 24
# the least height a kind needs to read (output px); a free strip of the band smaller than this moves the element
# (the lower band is 214 px tall on 1080×1920: everything fits there)
MIN_H_PX = {"kinetic_stack": 150, "number_tiles": 110, "icon_pop": 150, "mark": 120, "orbit_ring": 200, "path_trail": 170, "burst": 200,
            "tracker": 130}
HERO_MIN_H_PX = 200  # a hook/payoff stack needs room for the reel's biggest type
# where an element goes when its band is on the head: the band under the caption line (a stack hides the caption there)
MOVE_TO = {"center": "lower", "upper": "lower", "behind_head": "lower"}
MIN_STRIP_PX = 60  # a free strip smaller than this is no place to draw
TRACKER_H_PX = 96  # a tracker moved to the bottom of the lower band: the bar alone (the kit drops its label under 120 px)


def head_box(face: dict, width: int, height: int) -> tuple[float, float, float, float]:
    """A face box (normalised) → the head's keep-out rect in output px."""
    x, y, w, h = face["x"] * width, face["y"] * height, face["w"] * width, face["h"] * height
    m = HEAD_MARGIN_PX
    return (x - HEAD_SIDE * w - m, y - HEAD_UP * h - m, x + w * (1 + HEAD_SIDE) + m, y + h * (1 + HEAD_DOWN) + m)


def heads_in(spans: list[dict], a: int, b: int, width: int, height: int) -> list[tuple[float, float, float, float]]:
    """Every head on screen during [a, b) (face spans in output coordinates, one per shot)."""
    out = []
    for sp in spans:
        if sp["start_f"] < b and a < sp["end_f"]:
            out += [head_box(f, width, height) for f in (sp.get("boxes") or ([sp["box"]] if sp.get("box") else []))]
    return out


def free_strip(rect: tuple[float, float, float, float], heads: list) -> tuple[float, float, float, float]:
    """The tallest full-width strip of rect clear of every head (rect itself when no head reaches into it)."""
    x0, y0, x1, y1 = rect
    blocked = sorted((max(y0, hy0), min(y1, hy1)) for hx0, hy0, hx1, hy1 in heads if hx1 > x0 and hx0 < x1 and hy1 > y0 and hy0 < y1)
    best, top = (y0, y0), y0
    for a, b in blocked:
        if a - top > best[1] - best[0]:
            best = (top, a)
        top = max(top, b)
    if y1 - top > best[1] - best[0]:
        best = (top, y1)
    return x0, best[0], x1, best[1]


def keep_out(events: list, spans: list[dict], width: int, height: int, safe: dict | None = None) -> tuple[list, list[str]]:
    """Motion boxes kept off the speaker's head. A box whose band reaches the head shrinks to the band's free strip when
    that strip is tall enough for its kind; else the element moves to MOVE_TO[band] if that band is clear of the head and
    of every other element at the time, else it keeps the tallest free strip (smaller type, never on the face). A
    number_tiles tracker on the scalp moves to the bottom of the lower band, its tiles just above it. orbit_ring style
    "face" circles the face on purpose and is left alone. Returns (events, notes on what moved or could not)."""
    rect = lambda b: (b.x * width, b.y * height, (b.x + b.w) * width, (b.y + b.h) * height)  # noqa: E731
    tall = lambda r: r[3] - r[1]  # noqa: E731
    plans: dict[str, dict] = {}
    for ev in events:  # pass 1: what each element needs
        if not ev.boxes or (ev.kind == "orbit_ring" and ev.style == "face"):
            continue
        main = ev.boxes[0]
        heads = heads_in(spans, main.start_f, main.end_f, width, height)
        strip = free_strip(rect(main), heads)
        pl = {"heads": heads, "main": strip, "band": ev.band, "move": tall(strip) < (HERO_MIN_H_PX if ev.hero else MIN_H_PX.get(ev.kind, 150)),
              "tracker": None}
        if ev.kind == "number_tiles" and len(ev.boxes) > 1:
            t = ev.boxes[1]
            ts = free_strip(rect(t), heads_in(spans, t.start_f, t.end_f, width, height))
            if ts != rect(t) and tall(ts) < MIN_H_PX["tracker"]:  # on the scalp: the bottom of the lower band
                lo = band_rect("lower", width, height, safe)
                ts = (lo[0], lo[3] - TRACKER_H_PX, lo[2], lo[3])
            pl["tracker"] = ts
        plans[ev.id] = pl
    taken: list[tuple[int, int, tuple]] = []  # (start_f, end_f, rect) of every box already placed

    def windows(ev) -> list[tuple[int, int]]:  # when the main box is really painted: a tile from its pop to its dock
        if ev.kind == "number_tiles" and ev.reveal_f and len(ev.dock_f) == len(ev.reveal_f):
            fly = (ev.boxes[2].end_f - ev.boxes[2].start_f) if len(ev.boxes) > 2 else 12
            return [(r, d + fly) for r, d in zip(ev.reveal_f, ev.dock_f)]
        return [(ev.boxes[0].start_f, ev.boxes[0].end_f)]

    for ev in events:  # what stays (or only shrinks) is placed first
        pl = plans.get(ev.id)
        if pl and not pl["move"]:
            taken += [(a, b, pl["main"]) for a, b in windows(ev)]
        if pl and pl["tracker"] is not None:
            taken.append((ev.boxes[1].start_f, ev.boxes[1].end_f, pl["tracker"]))
    notes: list[str] = []
    for ev in sorted(events, key=lambda e: e.start_f):  # then the movers, in time order
        pl = plans.get(ev.id)
        if not pl or not pl["move"]:
            continue
        to = MOVE_TO.get(ev.band)
        main = ev.boxes[0]
        if to:  # the target band's tallest strip clear of the head and of whatever is painted there meanwhile
            busy = [tr for ta, tb, tr in taken if any(ta < b and a < tb for a, b in windows(ev))]
            busy += [pl["tracker"]] if pl["tracker"] is not None else []
            r = free_strip(band_rect(to, width, height, safe), pl["heads"] + busy)
            if tall(r) >= max(MIN_STRIP_PX, min(MIN_H_PX.get(ev.kind, 150), tall(pl["main"]) + 1)):
                notes.append(f"{ev.id}: {ev.band} band on the speaker's head → {to}")
                pl["main"], pl["band"] = r, to
                taken += [(a, b, r) for a, b in windows(ev)]
                continue
        if tall(pl["main"]) < MIN_STRIP_PX:  # no room at all: the band as compiled (the Reviewer sees it), never a 0 px box
            pl["main"] = rect(main)
            notes.append(f"{ev.id}: {ev.band} band covered by the speaker's head and no free band: left in place")
        else:
            notes.append(f"{ev.id}: {ev.band} band crowded by the speaker's head: kept in the free strip")
        taken += [(a, b, pl["main"]) for a, b in windows(ev)]
    out = []
    for ev in events:
        pl = plans.get(ev.id)
        if pl is None or (pl["main"] == rect(ev.boxes[0]) and (pl["tracker"] is None or pl["tracker"] == rect(ev.boxes[1]))):
            out.append(ev)
            continue
        m, t = pl["main"], pl["tracker"]
        if t is not None and t != rect(ev.boxes[1]):
            notes.append(f"{ev.id}: tracker on the speaker's head → bottom of the lower band")
            if m[3] > t[1] and m[1] < t[3]:
                m = (m[0], m[1], m[2], t[1])
        nb = [ev.boxes[0].model_copy(update=norm_box(m, width, height))]
        if t is not None:
            flight = (min(m[0], t[0]), min(m[1], t[1]), max(m[2], t[2]), max(m[3], t[3]))
            nb += [ev.boxes[1].model_copy(update=norm_box(t, width, height))] + [b.model_copy(update=norm_box(flight, width, height)) for b in ev.boxes[2:]]
        else:
            nb += [b.model_copy(update=norm_box(m, width, height)) for b in ev.boxes[1:]]
        out.append(ev.model_copy(update={"boxes": nb, "band": pl["band"]}))
    return out, notes


def norm_box(rect: tuple[float, float, float, float], width: int, height: int) -> dict:
    x0, y0, x1, y1 = rect
    return {"x": round(x0 / width, 4), "y": round(y0 / height, 4), "w": round((x1 - x0) / width, 4), "h": round((y1 - y0) / height, 4)}


def stack_words(text: str) -> list[str]:
    return [w for w in text.split() if w]


def color_of(role: str, accent: str, base: str) -> str:
    return PROBLEM if role == "problem" else base if role == "neutral" else accent


# ------------------------------------------------------------------ sound from motion (spec §3; claude-motion-and-sound.md §3.5)
# The kit's animation lengths that sound cues land on (ms), and each kind's cues as (role, anchor, offset ms). Anchors are
# frames compile already has: start (start_f), reveal (every reveal_f), last_reveal, dock (every dock_f). A mark drawn on a
# kinetic_stack's word cues from its own start. renderer/src/kit/cues.ts holds the same table (test_motion checks they agree),
# and the kit animates from it, so each sound lands on the move it belongs to.
TIMING_MS = {"mark_draw": 350, "ring_draw": 600, "burst_fly": 450, "trail_tail": 300}
CUES: dict[str, list[tuple[str, str, int]]] = {
    "kinetic_stack": [("land", "last_reveal", 0)],  # the key word slams in
    "number_tiles": [("note", "reveal", 0), ("whoosh", "dock", 200)],  # each tile a note (rising), each dock mid-flight
    "icon_pop": [("tick", "start", 0)],
    "mark": [("scratch", "start", 0)],  # the stroke starts on its word
    "orbit_ring": [("whoosh", "start", 0), ("sparkle", "start", TIMING_MS["ring_draw"])],  # the ring closes, icons lock on
    "path_trail": [("whoosh", "start", 0), ("tick", "last_reveal", 0)],  # the dot sets off; the last word lands
    "burst": [("land", "start", 0), ("sparkle", "start", TIMING_MS["burst_fly"])],  # the pop; the particles lock into the ring
    # coverage-first scenes (reel.scene_kit): the cut into the scene whooshes; then the scene's own beats. Their anchors are
    # absolute frames (compile shifts the scene's relative reveal frames); renderer/src/scenes animate from the same frames
    "type_scene": [("whoosh", "start", 0), ("land", "last_reveal", 0)],  # the last key word slams in
    "list_scene": [("whoosh", "start", 0), ("note", "reveal", 0)],  # each point a note, rising
    "icon_scene": [("whoosh", "start", 0), ("tick", "reveal", 0)],  # each icon pops on its noun
    "stat_scene": [("whoosh", "start", 0), ("land", "last_reveal", 0), ("sparkle", "last_reveal", 200)],  # the count lands
    "quote_scene": [("whoosh", "start", 0), ("scratch", "reveal", 0)],  # the marker sweeps each key word
    # a directed scene's cues are its designer's (design/manifest.json), placed by reel.compile.design_cues: none here
    "custom_scene": [],
}
# How far under the speech each cue sits (dB, K-weighted: the cue's loudest 400 ms against the speech's median momentary
# loudness). Design rule 12–20 dB under: the hits that carry a move a little nearer, the shimmer furthest under.
CUE_UNDER_SPEECH_DB = {"land": 14.0, "turn": 14.0, "note": 15.0, "scratch": 15.0, "whoosh": 16.0, "rise": 16.0, "tick": 17.0, "sparkle": 18.0}
# perception's speech level (boundaries: median 10 ms RMS dBFS of the 16 kHz voice-activity frames) → the dialogue stem's
# median momentary loudness after enhancement and the voice chain. The chain's compressor (mix.voice_chain) squeezes the
# input's spread, so the map is a line, not an offset. Fitted on the P0 trial's three stems: speech_db -24.75 / -21.56 /
# -20.58 → -16.9 / -16.5 / -15.0 LUFS (residuals ≤ 0.7 dB; a plain offset was off by up to 2.8 dB).
SPEECH_STEM_AT_DB, SPEECH_STEM_LUFS, SPEECH_STEM_SLOPE = -22.3, -16.1, 0.37
CUE_GAIN_RANGE = (-40.0, 0.0)
# fallback without a speech level or a measured cue (a guess that put cues about 6 dB under speech in the P0 trial)
CUE_GAIN_DB = {"land": -10.0, "scratch": -12.0, "tick": -14.0, "note": -12.0, "whoosh": -14.0, "turn": -10.0, "rise": -14.0, "sparkle": -15.0}
CUE_CLASH_F = 6  # a cue this close (frames, anchor to anchor) to an Editor SFX or an earlier cue is dropped
DEFAULT_MOOD = "reflective"  # the palette when the house style sets no sound_mood


def speech_stem_lufs(speech_db: list[tuple[float, float]]) -> float | None:
    """The reel's speech loudness on the dialogue stem, from perception's per-clip speech levels as (speech_db, weight =
    seconds of that clip in the reel); None without any."""
    pts = [(db, w) for db, w in speech_db if w > 0 and db > -90]
    if not pts:
        return None
    level = sum(db * w for db, w in pts) / sum(w for _db, w in pts)
    return round(SPEECH_STEM_LUFS + SPEECH_STEM_SLOPE * (level - SPEECH_STEM_AT_DB), 1)


def cue_gain_db(role: str, cue_lufs: float | None, speech_lufs: float | None) -> float:
    """The gain that puts a cue CUE_UNDER_SPEECH_DB[role] under the speech: from the cue's own measured loudness
    (sfx index `lufs_m_max`) and the speech's; without either, the fixed CUE_GAIN_DB guess."""
    if cue_lufs is None or speech_lufs is None:
        return CUE_GAIN_DB.get(role, -14.0)
    lo, hi = CUE_GAIN_RANGE
    return round(min(hi, max(lo, speech_lufs - CUE_UNDER_SPEECH_DB.get(role, 16.0) - cue_lufs)), 1)


def cues_json() -> dict:
    """The table as renderer/src/kit/cues.ts writes it."""
    return {"timing_ms": dict(TIMING_MS), "cues": {k: [{"role": r, "at": a, "ms": ms} for r, a, ms in v] for k, v in CUES.items()}}


# ------------------------------------------------------------------ icons (icon_pop, orbit_ring, burst)


def icon_uri(icon: str, colour: str = "#FFFFFF") -> str | None:
    """An iconify id (lucide:clock, ph:rocket-launch, noto:fire) or one emoji → an SVG data: URI, or None. The overlay
    gets the URI in its props (no network at render); line icons take `colour`, Noto emoji keep their own colours."""
    from reel import emoji, icons

    icon = (icon or "").strip()
    prefix, sep, name = icon.partition(":")
    if not icon:
        return None
    if not sep:
        return emoji.svg_uri(icon)
    if prefix in icons.SETS:
        return icons.svg_uri(prefix, name, colour if icons._HEX.match(colour or "") else "#FFFFFF")
    if prefix == "noto":
        return emoji.named_uri(name)
    return None
