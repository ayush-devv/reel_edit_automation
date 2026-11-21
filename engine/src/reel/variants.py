"""Delivery variants + client review copy (build step 10b).

The 9:16 master (export/reel.mp4) serves Reels, Shorts and TikTok. Other aspect ratios are not
crops of the finished reel: the base is cropped around the face and the overlay is re-rendered
at the new size, so captions and titles are laid out for that frame (never cut off).
"""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path

from reel import overlay, tools
from reel.schemas.timeline import Timeline
from reel.workspace import tmp_path_for

PROFILES = {
    "feed_4x5": {"size": (1080, 1350), "safe": {"top": 90, "bottom": 140, "left": 60, "right": 60}, "label": "Instagram/Facebook feed 4:5"},
    "square": {"size": (1080, 1080), "safe": {"top": 80, "bottom": 120, "left": 60, "right": 60}, "label": "square 1:1"},
}
PLATFORM_MAX_S = {"Instagram Reels": 180, "YouTube Shorts": 180, "TikTok": 600}
REVIEW_W = 540


def crop_y(props: dict, src_h: int, out_h: int) -> int:
    """Top of the crop window. The face comes first (kept at ~40 % from the top); text already
    burned into the footage (brand banners, logos) is kept inside the window when the face allows it."""
    faces = [s["box"] for s in props.get("faces", []) if s.get("box")]
    zones = [z for s in props.get("faces", []) for z in s.get("text", [])]
    lo, hi = 0, src_h - out_h  # allowed range for the window top
    if faces:
        f = sorted(faces, key=lambda b: b["y"])[len(faces) // 2]
        f0, f1 = f["y"] * src_h, (f["y"] + f["h"]) * src_h
        lo, hi = max(lo, int(f1 - out_h)), min(hi, int(f0))  # whole face inside
        target = (f0 + f1) / 2 - 0.40 * out_h
    else:
        target = 0.45 * src_h - out_h / 2
    if zones:
        z0 = min(z["y"] for z in zones) * src_h
        z1 = max(z["y"] + z["h"] for z in zones) * src_h
        zlo, zhi = int(z1 - out_h), int(z0)  # window tops that contain every text zone
        if max(lo, zlo) <= min(hi, zhi):
            lo, hi = max(lo, zlo), min(hi, zhi)
    return int(min(max(target, lo), hi)) if lo <= hi else int(min(max(target, 0), src_h - out_h))


def stack_windows(props: dict, src_h: int, out_h: int) -> list[dict]:
    """Split-screen spans of the master, re-framed for a shorter variant frame: each half keeps its own face, cropped to
    half the variant's height around it (the master's halves are 960 px; a 4:5 or 1:1 window can't hold both faces whole,
    so a stack stays a stack and each half shrinks instead). Per span: frames, the seam (px, master), the two crop tops
    (px, inside each master half) and the variant's half heights."""
    from reel import framing

    ht = out_h // 2 // 2 * 2
    hb = out_h - ht
    out = []
    for s in props.get("faces", []):
        if s.get("layout") != "stack" or len(s.get("boxes") or []) != 2:
            continue
        seam = round(s.get("seam_y", 0.5) * src_h)
        top, bot = s["boxes"]
        ya = (top["y"] + top["h"] / 2) * src_h - framing.STACK_FACE_Y * ht
        yb = (bot["y"] + bot["h"] / 2) * src_h - seam - framing.STACK_FACE_Y * hb
        out.append({"start_f": s["start_f"], "end_f": s["end_f"], "seam": seam, "ht": ht, "hb": hb,
                    "ya": int(min(max(ya, 0), seam - ht)), "yb": int(min(max(yb, 0), src_h - seam - hb))})
    return out


def _y_map(y: float, h: float, src_h: int, out_h: int, crop_y: int, win: dict | None) -> tuple[float, float]:
    """A normalised (y, h) of the master → the variant frame: through the one crop window, or a split screen's halves."""
    if win is None:
        return (y * src_h - crop_y) / out_h, h * src_h / out_h
    if y * src_h < win["seam"]:
        return (y * src_h - win["ya"]) / out_h, h * src_h / out_h
    return (win["ht"] + y * src_h - win["seam"] - win["yb"]) / out_h, h * src_h / out_h


def _variant_vf(w: int, h: int, y: int, wins: list[dict]) -> list[str]:
    """ffmpeg args re-framing the master base: one crop window; split-screen spans re-stack their two halves on top."""
    if not wins:
        return ["-vf", f"crop={w}:{h}:0:{y}"]
    from reel import framing

    def expr(key: str) -> str:
        e = "0"
        for wn in reversed(wins):
            e = f"if(between(n,{wn['start_f']},{wn['end_f'] - 1}),{wn[key]},{e})"
        return e

    ht, hb, seam = wins[0]["ht"], wins[0]["hb"], wins[0]["seam"]
    d = framing.STACK_DIVIDER_PX
    on = "+".join(f"between(n,{wn['start_f']},{wn['end_f'] - 1})" for wn in wins)
    fc = (f"[0:v]split[vm][vs];[vm]crop={w}:{h}:0:{y}[vmc];[vs]split[vt][vb];[vt]crop={w}:{ht}:0:'{expr('ya')}'[vtc];"
          f"[vb]crop={w}:{hb}:0:'{seam}+{expr('yb')}'[vbc];[vtc][vbc]vstack,drawbox=x=0:y={ht - d // 2}:w={w}:h={d}:color={framing.STACK_DIVIDER}:t=fill[vst];"
          f"[vmc][vst]overlay=0:0:enable='{on}'[v]")
    return ["-filter_complex", fc, "-map", "[v]", "-map", "0:a?"]


def make_variant(ws, tl: Timeline, name: str) -> dict:
    prof = PROFILES[name]
    w, h = prof["size"]
    out_dir = ws.path("render", "variants", name)
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    props_main = json.loads(ws.path("render", "overlay.props.json").read_text())
    y = crop_y({**props_main, "faces": [s for s in props_main.get("faces", []) if s.get("layout") != "stack"]}, tl.height, h)
    wins = stack_windows(props_main, tl.height, h)
    base = out_dir / "base.mov"
    tmp = tmp_path_for(base)
    tools.ffmpeg(["-y", "-i", str(ws.path("render", "base.mov")), *_variant_vf(w, h, y, wins), "-c:v", "prores_ks", "-profile:v", "2",
                  "-pix_fmt", "yuv422p10le", "-c:a", "copy", str(tmp)])
    tmp.replace(base)
    vtl = tl.model_copy(update={"width": w, "height": h})
    props = copy.deepcopy(props_main) | {"width": w, "height": h, "safe": prof["safe"]}
    shift_props(props, tl.height, h, y, wins)
    ov = out_dir / "overlay.mov"
    overlay.render_overlay(props, ov, public_dir=ws.root)
    final = ws.path("export", "variants", f"reel_{name}.mp4")
    meta = overlay.composite(vtl, base, ov, final)
    return meta | {"variant": name, "crop_y": y, "variant_s": round(time.time() - t0, 1)}


def shift_props(props: dict, src_h: int, h: int, y: int, wins: list[dict]) -> None:
    """Faces, text zones and point callouts move with the crop (in place): their y shifts and rescales into the variant
    frame; inside a split-screen span, through the half they are in, and the seam moves to the variant's seam."""

    def win_at(f: int) -> dict | None:
        return next((wn for wn in wins if wn["start_f"] <= f < wn["end_f"]), None)

    for span in props["faces"]:
        win = win_at(span["start_f"]) if span.get("layout") == "stack" else None
        for key in ("box",):
            b = span.get(key)
            if b:
                yy, hh = _y_map(b["y"], b["h"], src_h, h, y, win)
                span[key] = {**b, "y": yy, "h": hh}
        if span.get("boxes"):
            span["boxes"] = [{**b, **dict(zip(("y", "h"), _y_map(b["y"], b["h"], src_h, h, y, win)))} for b in span["boxes"]]
        if win:
            span["seam_y"] = round(win["ht"] / h, 4)
        span["text"] = [{**z, **dict(zip(("y", "h"), _y_map(z["y"], z["h"], src_h, h, y, win)))} for z in span.get("text", [])]
    for g in props.get("graphics", []):  # point callouts aim at a spot in the picture: it moves with the crop too
        if g.get("kind") == "callout" and g.get("position") == "point" and g.get("y", -1) >= 0:
            g["y"] = min(1.0, max(0.0, _y_map(g["y"], 0.0, src_h, h, y, win_at(g["start_f"]))[0]))


def review_copy(ws, tl: Timeline, verdict: str | None) -> dict:
    """Small, watermarked, timecoded copy for client notes ("0:12 make this faster")."""
    src = ws.path("render", "final.mp4")
    out = ws.path("export", "review", "review.mp4")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = tmp_path_for(out)
    font = render_font()
    fontarg = f":fontfile='{font}'" if font else ""
    label = "REVIEW COPY - not for publishing"
    vf = (f"scale={REVIEW_W}:-2,drawtext=text='%{{pts\\:hms}}'{fontarg}:x=12:y=12:fontsize=26:fontcolor=white:box=1:boxcolor=black@0.6:boxborderw=6,"
          f"drawtext=text='{label}'{fontarg}:x=(w-tw)/2:y=h-th-18:fontsize=20:fontcolor=white@0.85:box=1:boxcolor=black@0.5:boxborderw=6")
    tools.ffmpeg(["-y", "-i", str(src), "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(tmp)])
    tmp.replace(out)
    return {"review": str(out.relative_to(ws.root)), "size_mb": round(out.stat().st_size / 1e6, 2)}


def render_font() -> str | None:
    from reel import sheets

    f = sheets._font()
    return str(f) if f else None


def platform_notes(duration_s: float) -> list[str]:
    return [f"{p}: {duration_s:.0f} s exceeds the {m} s limit" for p, m in PLATFORM_MAX_S.items() if duration_s > m]
