"""The motion track's kit (docs/product/motion-track-spec.md): per-kind limits, styles, minimum durations and the band
geometry shared by compile (frames, QA boxes), validate (rules) and the renderer kit (renderer/src/kit/<kind>.tsx draws
inside the boxes compile stores on each MotionEvent).

Part A draws kinetic_stack and number_tiles (and keyword_swap through the captions); the other kinds compile and
validate but the renderer does not draw them yet, so the validator refuses them (DRAWN).
"""

from __future__ import annotations

KINDS = ("kinetic_stack", "number_tiles", "keyword_swap", "icon_pop", "mark", "orbit_ring", "path_trail", "burst")
DRAWN = {"kinetic_stack", "number_tiles", "keyword_swap"}  # TODO(part B): icon_pop, mark, orbit_ring, path_trail, burst
CAPTION_KINDS = {"keyword_swap"}  # lowered into caption word fields, not a MotionEvent
HIDES_CAPTION = {"kinetic_stack"}  # kinds that show the line itself, so they may hide the captions under them
STYLES = {"kinetic_stack": {"", "slam"}, "number_tiles": {"", "tracker"}}  # other kinds: "" only until part B
MARKS = {"highlight", "strike", "underline", "circle", "box"}
FACES = {"script", "serif", "condensed", "display"}
COLOR_ROLES = {"problem", "answer", "neutral"}
PROBLEM = "#FF4D5E"  # the problem role's colour; answer = the accent, neutral = the caption base colour

STACK_MAX_WORDS = 4
TILES_MAX = 5
TILE_MAX_CHARS = 18  # one tile label, on one line
ICON_LABEL_MAX_WORDS = 3
RING_GAP_S = 10.0  # at most one orbit_ring / burst per this many seconds
MOTION_MAX = 12

# a kind stays on screen at least this long (its entrance plus a beat to read)
MIN_US = {"kinetic_stack": 1_200_000, "number_tiles": 2_500_000, "icon_pop": 1_000_000, "mark": 900_000, "orbit_ring": 2_000_000,
          "path_trail": 1_500_000, "burst": 1_200_000}
STACK_STAGGER_US = 170_000  # kinetic_stack without reveal words: one word every this long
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


def norm_box(rect: tuple[float, float, float, float], width: int, height: int) -> dict:
    x0, y0, x1, y1 = rect
    return {"x": round(x0 / width, 4), "y": round(y0 / height, 4), "w": round((x1 - x0) / width, 4), "h": round((y1 - y0) / height, 4)}


def stack_words(text: str) -> list[str]:
    return [w for w in text.split() if w]


def color_of(role: str, accent: str, base: str) -> str:
    return PROBLEM if role == "problem" else base if role == "neutral" else accent
