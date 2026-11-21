"""Renderer kit: bundled display fonts and Iconify line icons reach a real overlay frame (Remotion 4.0.543, --gl=angle)."""

import base64

import numpy as np
import pytest

from reel import config, icons, overlay, tools
from reel.schemas.timeline import CaptionPage, CaptionTrack, CaptionWord, GraphicEvent, Timeline
from reel.validate import token_rule

W, H, FRAME = 1080, 1920, 20

try:
    config.ffmpeg_path()
    READY = overlay.available() and icons.available("lucide")
except config.ToolNotFound:
    READY = False


@pytest.mark.skipif(not (icons.available("lucide") and icons.available("ph")), reason="needs renderer/node_modules")
def test_icon_uri_resolves_aliases_and_colours_the_icon():
    svg = base64.b64decode(icons.svg_uri("lucide", "home", "#FFD400").split(",", 1)[1]).decode()  # alias of "house"
    assert 'viewBox="0 0 24 24"' in svg and 'stroke="#FFD400"' in svg and "currentColor" not in svg
    assert 'viewBox="0 0 256 256"' in base64.b64decode(icons.svg_uri("ph", "rocket").split(",", 1)[1]).decode()
    assert icons.svg_uri("lucide", "no-such-icon") is None
    with pytest.raises(ValueError):
        icons.svg_uri("lucide", "rocket", "red")
    assert icons.name("fontawesome", "rocket") is None  # only the pinned, licence-registered sets


def test_font_token_is_free_text():
    assert token_rule("font") is None  # the renderer maps unknown names to Inter; the engine never rejects a family name


def _alpha(tmp_path, font: str) -> np.ndarray:
    words = [CaptionWord(i=0, text="SAVE", start_f=0, end_f=40), CaptionWord(i=1, text="MONEY", start_f=0, end_f=40)]
    tokens = {"font": font, "weight": "400", "case": "upper", "base_color": "#FFFFFF", "emph_color": "#FFFFFF",
              "highlight": "none", "anim": "fade", "zone": "lower_middle", "stroke": "false"}
    tl = Timeline(fps="25/1", width=W, height=H, duration_f=40, assets={}, video=[], audio=[],
                  captions=CaptionTrack(family="bold_pop", tokens=tokens, pages=[CaptionPage(start_f=0, end_f=40, words=words)]),
                  graphics=[GraphicEvent(id="ic", kind="emoji_pop", start_f=0, end_f=40, emoji="🔥", position="upper_right")])
    props = overlay.build_props(tl, tmp_path, None)
    props["graphics"] = [{**tl.graphics[0].model_dump(mode="json"), "uri": icons.svg_uri("lucide", "rocket", "#FFFFFF")}]
    ov = tmp_path / f"{font.replace(' ', '_')}.mov"
    overlay.render_overlay(props, ov, frames=(FRAME, FRAME))
    raw = tools.run([str(config.ffmpeg_path()), "-v", "error", "-i", str(ov), "-vf", "alphaextract", "-frames:v", "1",
                     "-f", "rawvideo", "-pix_fmt", "gray", "-"]).stdout
    return np.frombuffer(raw, dtype=np.uint8).reshape(H, W) > 128


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg + renderer/node_modules")
def test_bundled_display_font_and_lucide_icon_render(tmp_path):
    bebas, inter = _alpha(tmp_path, "Bebas Neue"), _alpha(tmp_path, "Inter")
    # the icon: emoji_pop upper_right sits at x 750–920, y ~270–460 (Graphics.tsx EmojiPop, SAFE margins)
    icon, left = bebas[240:490, 720:950], bebas[240:490, 60:600]
    assert icon.mean() > 0.02 and left.mean() < 0.001, (icon.mean(), left.mean())
    # the caption: drawn in the lower middle in both, but in a different face (Bebas Neue is condensed: narrower than Inter)
    band = slice(int(0.5 * H), int(0.8 * H))
    assert bebas[band].mean() > 0.002 and inter[band].mean() > 0.002
    cols_b, cols_i = np.flatnonzero(bebas[band].any(axis=0)), np.flatnonzero(inter[band].any(axis=0))
    width_b, width_i = cols_b[-1] - cols_b[0], cols_i[-1] - cols_i[0]
    assert width_b < 0.85 * width_i, (width_b, width_i)  # a fallback to Inter would give the same width
    assert (bebas[band] != inter[band]).mean() > 0.002
