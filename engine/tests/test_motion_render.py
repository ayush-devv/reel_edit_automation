"""Motion track, part A: a real render (Remotion 4.0.543, --gl=angle) of each drawn kit kind stays inside the boxes compile
gives it (the QA masks read them); hidden captions and keyword swaps reach the caption renderer."""

import math

import numpy as np
import pytest

from reel import config, overlay, qa
from reel import motion as mo
from reel.schemas.timeline import Timeline

from test_motion import BURST, ICON, MARK, ON_STACK, ORBIT, STACK, SWAP, TILES, TRAIL, _props, _tl


def dock_frames(fps: int) -> int:  # kit/common.tsx dockFrames
    return math.ceil(mo.DOCK_US / 1e6 * fps)


try:
    config.ffmpeg_path()
    READY = overlay.available()
except config.ToolNotFound:
    READY = False


def _alpha_at(tmp_path, tl: Timeline, f: int, faces: list | None = None) -> np.ndarray:
    from reel import tools

    ov = tmp_path / f"ov_{f}.mov"
    props = _props(tl) | ({"faces": faces} if faces else {})
    overlay.render_overlay(props, ov, frames=(f, f))
    raw = tools.run([str(config.ffmpeg_path()), "-v", "error", "-i", str(ov), "-vf", "alphaextract", "-frames:v", "1",
                     "-f", "rawvideo", "-pix_fmt", "gray", "-"]).stdout
    return np.frombuffer(raw, dtype=np.uint8).reshape(tl.height, tl.width).astype(float)


def _inside(a: np.ndarray, boxes, f: int, pad: int) -> tuple[float, float]:
    """(share of drawn pixels inside the live boxes, share of drawn pixels outside them, padded)."""
    H, W = a.shape
    m = np.zeros_like(a, dtype=bool)
    for b in boxes:
        if b.start_f <= f < b.end_f:
            m[max(0, int(b.y * H) - pad):int((b.y + b.h) * H) + pad, max(0, int(b.x * W) - pad):int((b.x + b.w) * W) + pad] = True
    drawn = a > 128
    return float(drawn[m].mean()) if m.any() else 0.0, float(drawn[~m].mean())


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg + renderer/node_modules")
def test_each_drawn_kind_renders_inside_its_band(tmp_path):
    tl = _tl([STACK, TILES]).model_copy(update={"captions": None})  # the kit's own pixels only
    stack, tiles = tl.motion
    fly = dock_frames(30)  # the fixtures run at 30 fps
    checks = [(stack, stack.reveal_f[-1] + 10), (tiles, tiles.reveal_f[0] + 12), (tiles, tiles.dock_f[0] + fly // 2), (tiles, tiles.dock_f[-1] + 20)]
    for m, f in checks:
        a = _alpha_at(tmp_path, tl, f)
        inside, outside = _inside(a, m.boxes, f, qa.MASK_PAD)
        assert inside > 0.01, (m.kind, f, inside)
        assert outside < 0.0005, (m.kind, f, outside)  # the kit stays inside the boxes the QA mask uses


def _after(ms: int) -> int:
    return round(ms / 1000 * 30)  # the fixtures run at 30 fps


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg + renderer/node_modules")
@pytest.mark.parametrize("motion, at, faces", [
    ([ICON], lambda m: m.start_f + 12, None),
    ([MARK], lambda m: m.start_f + _after(mo.TIMING_MS["mark_draw"]) + 4, None),
    ([STACK, ON_STACK], lambda m: m.marks[0].at_f + _after(mo.TIMING_MS["mark_draw"]) + 4, None),
    ([ORBIT], lambda m: m.start_f + _after(mo.TIMING_MS["ring_draw"]) + 6, None),
    ([ORBIT.model_copy(update={"style": "face", "text": ""})], lambda m: m.start_f + _after(mo.TIMING_MS["ring_draw"]) + 6,
     [{"start_f": 0, "end_f": 10_000, "box": {"x": 0.32, "y": 0.2, "w": 0.36, "h": 0.24}, "text": []}]),
    ([TRAIL], lambda m: m.reveal_f[1] + 2, None),  # mid-run: the dot leads the second word
    ([TRAIL], lambda m: m.reveal_f[-1] + _after(mo.TIMING_MS["trail_tail"]) + 4, None),
    ([BURST], lambda m: m.start_f + 4, None),  # mid-flight, motion-blurred
    ([BURST.model_copy(update={"icon": ""})], lambda m: m.start_f + _after(mo.TIMING_MS["burst_fly"]) + 6, None),  # stars, locked
], ids=["icon_pop", "mark", "mark_on_stack", "orbit_ring", "orbit_face", "path_trail_mid", "path_trail_end", "burst_flight", "burst_locked"])
def test_each_part_b_kind_renders_inside_its_band(tmp_path, motion, at, faces):
    tl = _tl(motion).model_copy(update={"captions": None})
    m = tl.motion[0]
    f = at(m)
    assert m.start_f <= f < m.end_f
    a = _alpha_at(tmp_path, tl, f, faces=faces)
    inside, outside = _inside(a, m.boxes, f, qa.MASK_PAD)
    assert inside > 0.01, (m.kind, f, inside)
    assert outside < 0.0005, (m.kind, f, outside)
    if faces:  # the ring circles the face; it never paints on it
        b = faces[0]["box"]
        H, W = a.shape
        core = a[int((b["y"] + 0.2 * b["h"]) * H):int((b["y"] + 0.8 * b["h"]) * H), int((b["x"] + 0.2 * b["w"]) * W):int((b["x"] + 0.8 * b["w"]) * W)]
        assert (core > 128).mean() < 0.002


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg + renderer/node_modules")
def test_a_stack_in_the_center_band_steps_below_the_face(tmp_path):
    """The chin and beard reach the center band: compile's keep-out (reel.motion.keep_out) moves the stack under the
    caption line, and the kit draws nothing on the head (face box + hair above, chin and beard below)."""
    from reel import motion as mo

    tl = _tl([STACK]).model_copy(update={"captions": None})
    face = {"x": 0.3, "y": 0.17, "w": 0.4, "h": 0.30}  # chin at 0.47 H, inside the center band (0.40–0.56 H)
    spans = [{"start_f": 0, "end_f": tl.duration_f, "box": face, "text": []}]
    events, _notes = mo.keep_out(tl.motion, spans, tl.width, tl.height)
    tl = tl.model_copy(update={"motion": events})
    (m,) = tl.motion
    assert m.band == "lower"
    a = _alpha_at(tmp_path, tl, m.reveal_f[-1] + 10, faces=spans)
    head_bottom = int(mo.head_box(face, tl.width, tl.height)[3])
    drawn = a > 128
    assert drawn[head_bottom:].any() and not drawn[:head_bottom].any()


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg + renderer/node_modules")
def test_hidden_captions_and_a_swapped_word_render(tmp_path):
    tl = _tl([SWAP])
    f = next(w.start_f for p in tl.captions.pages for w in p.words if w.i == 20) + 2
    swapped = _alpha_at(tmp_path, tl.model_copy(update={"motion": []}), f)
    plain = _alpha_at(tmp_path, _tl(), f)
    assert (swapped > 128).mean() > 0.0005 and np.abs(swapped - plain).mean() > 0.05  # the word is drawn, in another face
    hid = _tl([STACK]).model_copy(update={"motion": []})  # a hide window with nothing drawn over it
    g = hid.captions.hidden[0][0] + 4
    assert (_alpha_at(tmp_path, hid, g) > 128).mean() == 0.0
