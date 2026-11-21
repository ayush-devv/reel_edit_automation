"""Line and fill icons as SVG data: URIs, from the Iconify sets pinned in renderer/package.json.

`lucide` (ISC, 24-unit stroke icons) and `ph` (Phosphor, MIT, 256-unit fill icons); licences in
assets/licenses/registry.yaml. Like reel.emoji, the overlay receives a data: URI (no network at
render); `currentColor` is replaced by the requested colour, since an <img> has no CSS colour.
"""

from __future__ import annotations

import base64
import json
import re
from functools import lru_cache

from reel import config

ICON_DIR = config.REPO_ROOT / "renderer" / "node_modules" / "@iconify-json"
SETS = ("lucide", "ph")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$")


@lru_cache(maxsize=None)
def _set(prefix: str) -> dict:
    if prefix not in SETS:
        raise ValueError(f"unknown icon set {prefix!r} (one of {', '.join(SETS)})")
    return json.loads((ICON_DIR / prefix / "icons.json").read_text())


def available(prefix: str) -> bool:
    return prefix in SETS and (ICON_DIR / prefix / "icons.json").is_file()


def name(prefix: str, icon: str) -> str | None:
    """The icon's own name in the set (an alias resolves to its parent), or None."""
    if not available(prefix):
        return None
    d = _set(prefix)
    icon = (d.get("aliases") or {}).get(icon, {}).get("parent", icon)
    return icon if icon in d["icons"] else None


def svg_uri(prefix: str, icon: str, colour: str = "#FFFFFF") -> str | None:
    if not _HEX.match(colour):
        raise ValueError(f"icon colour must be a hex colour like #FFFFFF, not {colour!r}")
    n = name(prefix, icon)
    if n is None:
        return None
    d = _set(prefix)
    ic = d["icons"][n]
    w, h = ic.get("width", d.get("width", 16)), ic.get("height", d.get("height", 16))
    body = ic["body"].replace("currentColor", colour)
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{ic.get("left", 0)} {ic.get("top", 0)} {w} {h}">{body}</svg>'
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
