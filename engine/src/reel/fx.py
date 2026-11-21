"""P2 footage effects (docs/product/fx-footage.md): limits shared by the validator, compile and the finish context, and
the compile helpers that turn a finish plan's backdrops and cut-outs into frame windows on the base picture.

The renderers are `render.py` (designed transitions, backdrops) and `reel.cutout` (speaker cut-outs, a pass on the
rendered base)."""

from __future__ import annotations

import re
from fractions import Fraction

from reel import timebase as tb
from reel.schemas.timeline import Asset, AssetKind, BackdropEvent, CutoutEvent

NEW_TRANSITIONS = ("light_leak", "zoom_blur")
# frames per designed transition (intensity > 0, or a new kind); every other transition keeps the old 2–15
FRAMES = {"light_leak": (8, 24), "zoom_blur": (6, 14), "whip": (6, 12)}
INTENSITY = (0.2, 1.0)
# engine caps per reel (a house style may lower them: Style.fx_max)
CAPS = {"light_leak": 3, "zoom_blur": 3, "whip": 4, "backdrop": 3, "cutout": 3}
DESIGNED_MAX = 6  # designed transitions per reel, all kinds
MIN_GAP_US = 2_000_000  # two designed transitions closer than this read as noise
FX_KEYS = ("light_leak", "zoom_blur", "whip", "flash", "backdrop", "cutout")  # Style.fx_max keys

# backdrops: kinds that sit over the picture as a card or a central element (not ones that point at the face)
BACKDROP_KINDS = {"keyword_card", "text_card", "counter", "lottie", "cta_card",
                  "kinetic_stack", "number_tiles", "icon_pop", "orbit_ring", "path_trail", "burst"}
BACKDROP_MAX_US = 6_000_000
BACKDROP_RAMP_US = 270_000  # eased in and out over ~8 frames at 30 fps

CUTOUT_MIN_US = 1_000_000
CUTOUT_MAX_US = 6_000_000
CUTOUT_KEEP_MIN_US = 500_000  # a window clamped clear of transitions to less than this is dropped
CUTOUT_TEXT_WORDS, CUTOUT_TEXT_CHARS = 4, 24
CUTOUT_ONE_FACE_SHARE = 0.85  # face samples over the span with exactly one face
HOOK_CLEAR_US = 1_000_000  # no cut-out in the reel's first second (the hook must read as the real speaker first)

HEX = re.compile(r"^#[0-9A-Fa-f]{6}$")


def context_lines(fx_max: dict[str, int] | None) -> list[str]:
    """The finish context's capability lines for the footage fx a house style allows. Without a style that sets
    `fx_max` the Editor gets one neutral line, so the default reel is edited as before."""
    allowed = {k: v for k, v in (fx_max or {}).items() if v > 0}
    if not allowed:
        return ['- Footage fx fields: leave transition `intensity` 0 and `color` "", every `backdrop` none and `cutouts` [] in this reel.']
    cap = ", ".join(f"{k} ≤ {v}" for k, v in allowed.items())
    out = [f"- Footage fx (this style allows {cap} per reel; fill every field, unused ones 0 / \"\" / none / []):"]
    kinds = [k for k in ("light_leak", "zoom_blur", "whip") if k in allowed]
    if kinds:
        desc = {"light_leak": "`light_leak` (8–24 frames: a warm wash and defocus peaking on the cut; a section change or a reveal)",
                "zoom_blur": "`zoom_blur` (6–14: radial zoom blur with colour fringes; an energetic push into a point; `color` = a bloom at the cut)",
                "whip": "`whip` with `intensity` > 0 (6–12: a fast pan with motion blur; into a list or the next point)"}
        out.append("  - Designed transitions at a real cut (`transitions`, `intensity` 0.2–1, `color` \"\" or #RRGGBB): " + "; ".join(desc[k] for k in kinds)
                   + ". Never where the next line continues the same take (the engine refuses it); ≥ 2 s apart. Other transition types: intensity 0, color \"\".")
    if "backdrop" in allowed:
        out.append("  - `backdrop` on a card or motion element (blur | dim | blur_dim; none = default): the footage under it defocuses and/or "
                   "darkens while it is on (≤ 6 s) — graphics over a blurred speaker. `text_card` style `clear` (no plate) needs one.")
    if "cutout" in allowed:
        out.append("  - `cutouts` ({id, item, from_word, to_word, background, asset, color, text, reason}): the speaker cut out over a new "
                   "background for 1–6 s of one line with one person on screen: `color` / `gradient` (from `color`, \"\" = accent), `blur` / "
                   "`dark` (the room defocused), `broll` (`asset` = a b-roll id), `original` (only with text); `text` = 1–4 words behind the speaker.")
    return out


def designed(t) -> bool:
    """A transition P2 renders (a new kind, or an old one with intensity): the new rules apply only to these."""
    kind = getattr(t.type, "value", t.type)
    return kind in NEW_TRANSITIONS or (kind in FRAMES and t.intensity > 0)


def _rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c))):02X}" for c in rgb)


def mix(a: str, b: str, t: float) -> str:
    ra, rb = _rgb(a), _rgb(b)
    return _hex([x + (y - x) * t for x, y in zip(ra, rb)])


def backdrop_events(finish, graphics, motion, fps: Fraction) -> list[BackdropEvent]:
    """One window per graphic / motion element with a backdrop, over the element's own frames."""
    spans = {g.id: (g.start_f, g.end_f) for g in graphics} | {m.id: (m.start_f, m.end_f) for m in motion}
    ramp = max(2, tb.us_to_frame(BACKDROP_RAMP_US, fps))
    out = []
    for el in [*finish.graphics, *finish.motion]:
        mode = el.backdrop.value
        if mode == "none" or el.id not in spans:
            continue
        s, e = spans[el.id]
        if e - s >= 2:
            out.append(BackdropEvent(id=el.id, start_f=s, end_f=e, mode=mode, ramp_f=max(1, min(ramp, (e - s) // 2))))
    return sorted(out, key=lambda b: (b.start_f, b.id))


def transition_window(t) -> tuple[int, int]:
    """Output frames [a, b) a transition touches around its cut (plus a frame each side)."""
    return t.at_f - t.frames // 2 - 1, t.at_f + (t.frames - t.frames // 2) + 1


def cutout_events(finish, by, word_out_frame, transitions, fps: Fraction, total: int, accent: str, idx, assets: dict, licence) -> list[CutoutEvent]:
    """Cut-out windows on output frames, clamped clear of the transition windows at their line's cuts (the matte must
    never see a transition frame). A b-roll background joins the timeline's assets with its licence snapshot."""
    from reel.broll import best_src_in_us

    out = []
    keep = tb.us_to_frame(CUTOUT_KEEP_MIN_US, fps, mode="ceil")
    for c in finish.cutouts:
        s = word_out_frame(by[c.from_word], c.item)
        e = min(total, max(s + 1, word_out_frame(by[c.to_word], c.item, end=True)))
        for t in transitions:
            if t.type.value == "cut":
                continue
            a, b = transition_window(t)
            if a < e and s < b:
                s, e = (max(s, b), e) if t.at_f <= s else (s, min(e, a))
        if e - s < keep:
            continue
        base = c.color if HEX.match(c.color or "") else accent if HEX.match(accent or "") else "#3A6FF7"
        kw: dict = {}
        if c.background.value == "color":
            kw = {"color": mix(base, "#000000", 0.45)}  # dark enough for white captions
        elif c.background.value == "gradient":
            kw = {"color": mix(base, "#000000", 0.25), "color2": mix(base, "#000000", 0.8)}
        elif c.background.value == "broll":
            meta = idx.broll[c.asset]
            assets.setdefault(c.asset, Asset(id=c.asset, kind=AssetKind.video, uri=meta.get("file", ""),
                                             duration_us=int(meta.get("duration_ms", 0)) * 1000, **licence(meta)))
            kw = {"asset": c.asset, "src_in_us": best_src_in_us(meta, tb.frame_to_us(e - s, fps))}
        out.append(CutoutEvent(id=c.id, start_f=s, end_f=e, background=c.background.value, **kw))
    return sorted(out, key=lambda x: (x.start_f, x.id))
