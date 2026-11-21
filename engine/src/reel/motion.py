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
}
# How far under the speech each cue sits (dB, K-weighted: the cue's loudest 400 ms against the speech's median momentary
# loudness). Design rule 12–20 dB under: the hits that carry a move a little nearer, the shimmer furthest under.
CUE_UNDER_SPEECH_DB = {"land": 14.0, "turn": 14.0, "note": 15.0, "scratch": 15.0, "whoosh": 16.0, "rise": 16.0, "tick": 17.0, "sparkle": 18.0}
# perception's speech level (boundaries: median 10 ms RMS dBFS of the 16 kHz voice-activity frames) → the dialogue stem's
# median momentary loudness after enhancement and the voice chain (compressor makeup). Measured on the P0 trial's stems.
SPEECH_STEM_OFFSET_DB = 7.9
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
    return round(sum(db * w for db, w in pts) / sum(w for _db, w in pts) + SPEECH_STEM_OFFSET_DB, 1)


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
