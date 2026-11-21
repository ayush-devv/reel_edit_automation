"""Motion track, part A: a real render (Remotion 4.0.543, --gl=angle) of each drawn kit kind stays inside the boxes compile
gives it (the QA masks read them); hidden captions and keyword swaps reach the caption renderer."""

import numpy as np
import pytest

from reel import config, overlay, qa
from reel.schemas.timeline import Timeline

from test_motion import STACK, SWAP, TILES, _props, _tl

try:
    config.ffmpeg_path()
    READY = overlay.available()
except config.ToolNotFound:
    READY = False


def _alpha_at(tmp_path, tl: Timeline, f: int) -> np.ndarray:
    from reel import tools

    ov = tmp_path / f"ov_{f}.mov"
    overlay.render_overlay(_props(tl), ov, frames=(f, f))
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
    checks = [(stack, stack.reveal_f[-1] + 10), (tiles, tiles.reveal_f[0] + 12), (tiles, tiles.dock_f[-1] + 20)]
    for m, f in checks:
        a = _alpha_at(tmp_path, tl, f)
        inside, outside = _inside(a, m.boxes, f, qa.MASK_PAD)
        assert inside > 0.01, (m.kind, f, inside)
        assert outside < 0.0005, (m.kind, f, outside)  # the kit stays inside the boxes the QA mask uses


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
