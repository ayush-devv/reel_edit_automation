"""Remotion overlay + ffmpeg composite (ADR-0004, build step 6).

The overlay is a transparent ProRes 4444 (straight alpha) rendered by `renderer/` from the
remotion-owned timeline fields; ffmpeg composites it onto the ProRes base and makes the one
lossy delivery encode, carrying the base audio.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import time
from fractions import Fraction
from pathlib import Path

from reel import config, mix, render, tools
from reel import timebase as tb
from reel.schemas.timeline import Timeline
from reel.workspace import atomic_write_json, file_fingerprint, hash_inputs, tmp_path_for

RENDERER_DIR = config.REPO_ROOT / "renderer"
REMOTION_BIN = RENDERER_DIR / "node_modules" / ".bin" / "remotion"
SAFE = {"top": 220, "bottom": 420, "right": 130, "left": 60}  # px on 1080×1920 (Reels/Shorts UI)


class OverlayError(RuntimeError):
    pass


def available() -> bool:
    return REMOTION_BIN.exists() and shutil.which("node") is not None


def renderer_fingerprint() -> str:
    """Changes to the overlay components must re-render overlays."""
    files = sorted(p for p in (RENDERER_DIR / "src").rglob("*") if p.is_file()) + [RENDERER_DIR / "package-lock.json"]
    return hash_inputs([file_fingerprint(p) for p in files if p.exists()])


def _overlaps(a: list[float], b: list[float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


OCR_NEAR_US = 1_500_000  # OCR samples this close to a shot's source range describe what is on screen in it


def text_zones(ocr: dict | None, asset: str, src_w: int, src_h: int, out_w: int, out_h: int, faces: dict | None,
               min_presence: float = 0.3, t_range_us: tuple[int, int] | None = None, shot=None, stack=None) -> list[dict]:
    """Burned-in text already in the footage (titles, logos, lower thirds), in normalised OUTPUT
    coordinates, so our titles and captions never sit on top of it. Only text that persists
    (≥ 30 % of OCR samples) and has ≥ 3 letters counts; timecodes and numbers are ignored.
    `t_range_us`: only the samples around this source range count (a shot's own moment: text that shows up elsewhere
    in a long recording — an intro card, a moving logo — is not on screen here; gold reel Huberman happiness: zones
    merged across the episode covered the top 19 % and pushed the hook title onto the guest's eyes). `shot`: map
    through that shot's framing (crop centre, or the whole frame fitted to the width) instead of the clip's median.
    `stack` = (geometry, crop) of a split-screen shot (overlay.stack_geo): text is mapped through both halves' windows."""
    every = ((ocr or {}).get(asset) or {}).get("items", [])
    if t_range_us is not None:
        lo, hi = t_range_us[0] - OCR_NEAR_US, t_range_us[1] + OCR_NEAR_US
        every = [it for it in every if lo <= it["t_us"] <= hi]
    items = [it for it in every if sum(ch.isalpha() for ch in it["text"]) >= 3 and it.get("score", 1) >= 0.6]
    samples = len({it["t_us"] for it in every}) or 1
    groups: list[dict] = []  # merged box + the sample times it was seen at
    for it in items:
        g = next((g for g in groups if _overlaps(g["box"], it["box"])), None)
        if g is None:
            groups.append({"box": list(it["box"]), "t": {it["t_us"]}})
        else:
            g["box"] = [min(g["box"][0], it["box"][0]), min(g["box"][1], it["box"][1]), max(g["box"][2], it["box"][2]), max(g["box"][3], it["box"][3])]
            g["t"].add(it["t_us"])
    if stack is not None:  # split screen: each half is its own window into the source, (scaled source offset, band in px)
        geo, crop = stack
        half = geo["half"]
        windows = [(geo["sw"], geo["sh"], crop[0][0], crop[0][1], 0, half), (geo["sw"], geo["sh"], crop[1][0], crop[1][1] - half, half, out_h)]
    elif shot is not None and shot.layout == "fill":  # whole frame fitted to the width, centred vertically
        windows = [(out_w, src_h * out_w / src_w, 0.0, -(out_h - src_h * out_w / src_w) / 2, 0, out_h)]
    else:
        windows = [(*render.cover_crop(src_w, src_h, out_w, out_h, shot.centre if shot is not None else render._face_centre(faces, asset)), 0, out_h)]
    out = []
    for g in groups:
        if len(g["t"]) / samples < min_presence:
            continue
        x0, y0, x1, y1 = g["box"]
        for sw, sh, x, y, band0, band1 in windows:
            bx0, by0 = max(0.0, (x0 * sw - x) / out_w), max(band0 / out_h, (y0 * sh - y) / out_h)
            bx1, by1 = min(1.0, (x1 * sw - x) / out_w), min(band1 / out_h, (y1 * sh - y) / out_h)
            if bx1 > bx0 and by1 > by0:
                out.append({"x": round(bx0, 4), "y": round(by0, 4), "w": round(bx1 - bx0, 4), "h": round(by1 - by0, 4)})
    return out


TITLE_SIZES = (70, 62, 54, 48)  # px; the hook card shrinks before it is allowed near a face
TITLE_CHAR_EM = 0.54  # renderer CHAR_EM(false)
EYE_BAND = (0.20, 0.65)  # share of a face box, from its top, that a title must never cover (eyes, glasses, nose)
CAPTION_TOP = 0.56  # a title below the faces must end above the caption line (centred at ~0.64 of the height)
SEAM_CAPTION_CLEAR = 140  # px: on a split screen the caption block is centred on the seam; a title ends this far above it


def title_layout(title: dict, spans: list[dict], width: int, height: int, safe: dict = SAFE) -> dict:
    """Where the front hook card goes (px top, font size): its usual spot near the top when that is clear of every face
    on screen during the title and of burned-in text; else above the faces (shrinking the card if needed); else below
    them if it still ends above the captions. Gold reels: the card covered the guest's eyes and glasses in 2 of 3.
    `face_overlap` stays true only when no spot was clear (QA and the Reviewer see it)."""
    max_w = width - safe["left"] - safe["right"]

    def card_h(size: int) -> float:
        lines = max(1, math.ceil(len(title["text"]) * size * TITLE_CHAR_EM / (max_w - 60)))
        return lines * size * 1.12 + 36

    live = [s for s in spans if s["start_f"] < title["end_f"] and s["end_f"] > title["start_f"]]
    eyes = [((b["y"] + EYE_BAND[0] * b["h"]) * height, (b["y"] + EYE_BAND[1] * b["h"]) * height) for s in live for b in span_boxes(s)]
    chins = [(b["y"] + b["h"]) * height for s in live for b in span_boxes(s)]
    text = [(b["y"] * height, (b["y"] + b["h"]) * height) for s in live for b in s.get("text", [])]
    seams = [s["seam_y"] * height for s in live if s.get("layout") == "stack"]
    # split screen: captions sit on the seam, so the card ends above them; it may sit between the top face and the seam
    limit = min([CAPTION_TOP * height] + [y - SEAM_CAPTION_CLEAR for y in seams])
    between = sorted((b["y"] + b["h"]) * height + 24 for s in live if s.get("layout") == "stack" for b in span_boxes(s)[:1])

    def clear(top: float, h: float) -> bool:
        return top >= safe["top"] and not any(top < z1 and z0 < top + h for z0, z1 in eyes + text)

    default = safe["top"] + 70
    for size in TITLE_SIZES:
        h = card_h(size)
        tops = [default] + ([min(z0 for z0, _ in eyes) - h - 16] if eyes else []) + sorted(z1 + 24 for _, z1 in text)
        if chins:
            tops.append(max(chins) + 24)
        tops += between
        for top in tops:
            if clear(top, h) and top + h <= limit:
                return {"top": round(top), "size": size, "face_overlap": False}
    return {"top": default, "size": TITLE_SIZES[-1], "face_overlap": bool(eyes)}


def face_spans(tl: Timeline, root: Path, faces: dict | None, ocr: dict | None = None, scenes: dict | None = None,
               speakers: dict | None = None) -> tuple[list[dict], list[tuple]]:
    """(face spans in OUTPUT coordinates, one per shot: {start_f, end_f, box | boxes, text, …}, shot spans for mapping
    source points). Camera cuts and speaker switches inside a clip get their own span."""
    fps = tb.parse_rate(tl.fps)
    spans, sizes = [], {}
    shot_spans = []  # (start_f, end_f, shot, src_w, src_h) for mapping source points to the output frame
    for c in sorted((c for c in tl.video if c.id.startswith("v_")), key=lambda c: c.at_f):
        if c.asset not in sizes:
            sizes[c.asset] = render.source_size(root / tl.assets[c.asset].uri)
        sw_, sh_ = sizes[c.asset]
        shots = render.clip_shots(c, fps, faces, scenes, (sw_, sh_), (tl.width, tl.height), speakers)
        geo = stack_geo(shots, sw_, sh_, tl.width, tl.height)
        for k, shot in enumerate(shots):
            start = c.at_f + shot.start_f
            end = c.at_f + (shots[k + 1].start_f if k + 1 < len(shots) else c.dur_f)
            src0 = c.src_in_us + int(tb.frame_to_us(start - c.at_f, fps) * c.speed)
            zones = text_zones(ocr, c.asset, sw_, sh_, tl.width, tl.height, faces,
                               t_range_us=(src0, c.src_in_us + int(tb.frame_to_us(end - c.at_f, fps) * c.speed)), shot=shot,
                               stack=(geo, geo["crops"][k]) if geo and geo["crops"][k] else None)
            box = None
            if geo and geo["crops"][k]:  # split screen: both faces, each in its own half; captions sit on the seam
                if end > start:
                    spans.append(stack_span(start, end, shot, geo, geo["crops"][k], zones, tl.width, tl.height))
                    shot_spans.append((start, end, shot, sw_, sh_, (geo, geo["crops"][k])))
                continue
            if shot.box and shot.layout == "fill":  # whole frame fitted to the width, centred vertically
                b, s = shot.box, tl.width / sw_
                top = (tl.height - sh_ * s) / 2
                box = {"x": round(b["x"], 4), "y": round((top + b["y"] * sh_ * s) / tl.height, 4),
                       "w": round(b["w"], 4), "h": round(b["h"] * sh_ * s / tl.height, 4)}
            elif shot.box:
                sw, sh, x, y = render.cover_crop(sw_, sh_, tl.width, tl.height, shot.centre)
                b = shot.box
                box = {"x": round((b["x"] * sw - x) / tl.width, 4), "y": round((b["y"] * sh - y) / tl.height, 4),
                       "w": round(b["w"] * sw / tl.width, 4), "h": round(b["h"] * sh / tl.height, 4)}
            if end > start:
                spans.append({"start_f": start, "end_f": end, "box": box, "text": zones})
                shot_spans.append((start, end, shot, sw_, sh_))
    return spans, shot_spans


def build_props(tl: Timeline, root: Path, faces: dict | None, ocr: dict | None = None, scenes: dict | None = None,
                speakers: dict | None = None) -> dict:
    """Overlay props. Face spans are per shot (camera cuts and speaker switches inside a clip get their own framing)."""
    fps = tb.parse_rate(tl.fps)
    spans, shot_spans = face_spans(tl, root, faces, ocr, scenes, speakers)
    d = tl.model_dump(mode="json")
    from reel import emoji

    for g in d["graphics"]:
        if g["kind"] == "emoji_pop":
            g["uri"] = emoji.svg_uri(g["emoji"]) or ""
        if g["kind"] == "callout" and g["position"] == "point" and g["x"] >= 0:
            hit = next((sp for sp in shot_spans if sp[0] <= g["start_f"] < sp[1]), None)
            if hit and len(hit) > 5:  # split screen: the half whose window shows the point (else the top face's centre)
                from reel import framing

                (geo_, crop_), b0 = hit[5], hit[2].boxes[0]
                g["x"], g["y"] = (framing.stack_point_out(g["x"], g["y"], geo_, crop_, tl.width, tl.height)
                                   or framing.stack_point_out(b0["x"] + b0["w"] / 2, b0["y"] + b0["h"] / 2, geo_, crop_, tl.width, tl.height)
                                   or (0.5, 0.25))
            elif hit:
                g["x"], g["y"] = source_point_to_output(hit[2], hit[3], hit[4], tl.width, tl.height, g["x"], g["y"], g["start_f"] - hit[0])
    from reel import assets as assets_mod
    from reel import lottie

    lib = assets_mod.load().lottie if any(g["kind"] == "lottie" for g in d["graphics"]) else {}
    for g in d["graphics"]:
        if g["kind"] == "lottie":  # the animation JSON travels in the props: no file or network access during the render
            meta = lib.get(g["uri"])
            g["data"] = lottie.load_for_render(meta, g.get("accent")) if meta else None
    d["graphics"] = [g for g in d["graphics"] if (g["kind"] != "emoji_pop" or g["uri"]) and (g["kind"] != "lottie" or g.get("data"))]
    if d.get("motion"):  # motion icons as data: URIs (no network at render): line icons white, a burst's in the accent
        from reel.motion import icon_uri

        for m in d["motion"]:
            if m["kind"] in ("icon_pop", "burst") and m["icon"]:
                m["uri"] = icon_uri(m["icon"], m["accent"] if m["kind"] == "burst" else "#FFFFFF") or ""
            if m["kind"] == "orbit_ring":
                m["uris"] = [u for u in (icon_uri(i) for i in m["items"]) if u]
    for t in d["titles"]:
        if t.get("layer") != "behind":  # the behind-the-subject title is meant to sit behind the head
            t.update(title_layout(t, spans, tl.width, tl.height))
    return {"fps": float(fps), "width": tl.width, "height": tl.height, "duration_f": tl.duration_f,
            "captions": d["captions"], "titles": d["titles"], "flashes": d["flashes"], "pips": d["pips"], "graphics": d["graphics"], "faces": spans, "safe": SAFE,
            **({"motion": d["motion"]} if d.get("motion") else {})}  # absent when empty: props without motion are unchanged


def stack_geo(shots: list, src_w: int, src_h: int, out_w: int, out_h: int) -> dict | None:
    """The split-screen windows of a clip's shots (reel.framing.stack_geometry), or None when none is stacked."""
    from reel import framing

    return framing.stack_geometry(shots, src_w, src_h, out_w, out_h) if any(s.layout == "stack" for s in shots) else None


def stack_span(start: int, end: int, shot, geo: dict, crop, zones: list[dict], out_w: int, out_h: int) -> dict:
    """A split-screen face span: `boxes` = both faces in OUTPUT coordinates (top half, bottom half), `box` = the top one
    (readers that place one thing beside a face), `seam_y` = the seam's height share (captions sit on it)."""
    from reel import framing

    top, bottom = (framing.stack_box_out(b, geo, crop, k == 1, out_w, out_h) for k, b in enumerate(shot.boxes))
    return {"start_f": start, "end_f": end, "box": top, "text": zones, "layout": "stack", "boxes": [top, bottom],
            "seam_y": round(geo["half"] / out_h, 4)}


def span_boxes(span: dict) -> list[dict]:
    """Every face box of a span: both halves of a split screen, else its one box (or none)."""
    return list(span.get("boxes") or ([span["box"]] if span.get("box") else []))


def source_point_to_output(shot, src_w: int, src_h: int, out_w: int, out_h: int, x: float, y: float, rel_f: int = 0) -> tuple[float, float]:
    """A point the Editor read off a contact sheet (normalised SOURCE frame) → normalised OUTPUT frame,
    through that shot's framing: fill (whole frame fitted to the width) or the cover crop (static or tracked)."""
    if shot.layout == "fill":
        s = out_w / src_w
        top = (out_h - src_h * s) / 2
        return round(x, 4), round(min(1.0, max(0.0, (top + y * src_h * s) / out_h)), 4)
    centre = shot.centre
    if shot.path:  # tracked crop: the crop centre at that moment of the shot
        pts = sorted(shot.path)
        cx = pts[0][1]
        for (f0, x0), (f1, x1) in zip(pts, pts[1:]):
            if f0 <= rel_f + shot.start_f <= f1:
                cx = x0 + (x1 - x0) * ((rel_f + shot.start_f - f0) / max(1, f1 - f0))
                break
            cx = x1
        centre = (cx, centre[1])
    sw, sh, cx0, cy0 = render.cover_crop(src_w, src_h, out_w, out_h, centre)
    return round(min(1.0, max(0.0, (x * sw - cx0) / out_w)), 4), round(min(1.0, max(0.0, (y * sh - cy0) / out_h)), 4)


def render_env(environ: dict | None = None) -> dict:
    """Environment for the Remotion subprocess. Remotion downloads its headless Chrome on first use; behind a TLS-inspecting
    proxy Node needs the proxy's CA bundle, so NODE_EXTRA_CA_CERTS is kept, or taken from SSL_CERT_FILE when only that is set."""
    env = {**(os.environ if environ is None else environ), "REMOTION_DISABLE_TELEMETRY": "1"}
    ca = env.get("SSL_CERT_FILE")
    if not env.get("NODE_EXTRA_CA_CERTS") and ca and Path(ca).is_file():
        env["NODE_EXTRA_CA_CERTS"] = ca
    return env


def render_overlay(props: dict, out: Path, *, timeout_s: int = 1800, public_dir: Path | None = None,
                   frames: tuple[int, int] | None = None) -> dict:
    """`frames` = (first, last) inclusive renders only that window (behind-the-subject titles)."""
    if not available():
        raise OverlayError(f"Remotion renderer not installed: run `npm ci` in {RENDERER_DIR}")
    out.parent.mkdir(parents=True, exist_ok=True)
    props_file = out.with_suffix(".props.json")
    atomic_write_json(props_file, props)
    tmp = tmp_path_for(out)
    cmd = [str(REMOTION_BIN), "render", "src/index.ts", "Overlay", str(tmp), f"--props={props_file}",
           "--codec=prores", "--prores-profile=4444", "--pixel-format=yuva444p10le", "--image-format=png",
           "--gl=angle", "--log=error", "--overwrite"] + ([f"--public-dir={public_dir}"] if public_dir else []) \
        + ([f"--frames={frames[0]}-{frames[1]}"] if frames else [])
    env = render_env()
    t0 = time.time()
    import subprocess

    proc = subprocess.run(cmd, cwd=RENDERER_DIR, capture_output=True, text=True, timeout=timeout_s, env=env)
    if proc.returncode != 0:
        raise OverlayError(f"Remotion render failed ({proc.returncode}): {(proc.stderr or proc.stdout)[-1500:]}")
    tmp.replace(out)
    return {"overlay_s": round(time.time() - t0, 1)}


def composite(tl: Timeline, base: Path, overlay: Path, out: Path, *, behind: dict | None = None) -> dict:
    """Base (ProRes 422 + PCM) + overlay (ProRes 4444 straight alpha) → delivery MP4.

    `behind` = {"layer": mov, "matte": grey video, "start_f", "end_f"}: a title rendered for that
    window sits on the base, and the person (base pixels where the matte is white) goes back over it.
    """
    out.parent.mkdir(parents=True, exist_ok=True)
    fps = tb.parse_rate(tl.fps)
    tmp = tmp_path_for(out)
    t0 = time.time()
    before = mix.measure(base)  # loudnorm pass 1 on the finished mix
    n = tb.frame_to_sample(tl.duration_f, fps)  # loudnorm pads its output: keep the exact sample count
    inputs = ["-i", str(base), "-i", str(overlay)]
    if isinstance(behind, list):  # P2: several behind-the-speaker windows (the hook title and cut-out texts)
        windows = sorted(behind, key=lambda w: w["start_f"])
        video, cur = [], "0:v"
        for k, w in enumerate(windows):
            s0, s1 = w["start_f"], w["end_f"]
            off = f"{s0}*{fps.denominator}/{fps.numerator}/TB"
            li, mi, bi = 2 + 3 * k, 3 + 3 * k, 4 + 3 * k
            seek = ["-ss", f"{float((Fraction(s0) - Fraction(1, 2)) / fps):.6f}"] if s0 else []
            # the person comes from its own seeked input of the base (all-intra: exact): splitting the main stream and
            # trimming it would hold every frame before a late window in memory
            inputs += ["-i", str(w["layer"]), "-i", str(w["matte"]), *seek, "-i", str(base)]
            video += [f"[{li}:v]format=yuva444p10le,setpts=PTS-STARTPTS+{off}[bh{k}]",
                      f"[{cur}][bh{k}]overlay=0:0:format=auto:alpha=straight:eof_action=pass:repeatlast=0[t{k}a]",
                      f"[{bi}:v]trim=end_frame={s1 - s0},setpts=PTS-STARTPTS,format=yuva444p10le[bw{k}]",
                      f"[{mi}:v]format=gray,trim=end_frame={s1 - s0},setpts=PTS-STARTPTS[m{k}]",
                      f"[bw{k}][m{k}]alphamerge,setpts=PTS-STARTPTS+{off}[person{k}]",
                      f"[t{k}a][person{k}]overlay=0:0:format=auto:eof_action=pass:repeatlast=0[t{k}b]"]
            cur = f"t{k}b"
        video = ";".join(video) + f";[1:v]format=yuva444p10le[ov];[{cur}][ov]overlay=0:0:format=auto:alpha=straight:eof_action=pass,format=yuv420p[v];"
    elif behind:
        s0, s1 = behind["start_f"], behind["end_f"]
        off = f"{s0}*{fps.denominator}/{fps.numerator}/TB"
        inputs += ["-i", str(behind["layer"]), "-i", str(behind["matte"])]
        video = (f"[0:v]split[b0][b1];[2:v]format=yuva444p10le,setpts=PTS-STARTPTS+{off}[bh];"
                 f"[b0][bh]overlay=0:0:format=auto:alpha=straight:eof_action=pass:repeatlast=0[t1];"
                 f"[b1]trim=start_frame={s0}:end_frame={s1},setpts=PTS-STARTPTS,format=yuva444p10le[bw];[3:v]format=gray[m];"
                 f"[bw][m]alphamerge,setpts=PTS-STARTPTS+{off}[person];"
                 f"[t1][person]overlay=0:0:format=auto:eof_action=pass:repeatlast=0[t2];"
                 f"[1:v]format=yuva444p10le[ov];[t2][ov]overlay=0:0:format=auto:alpha=straight:eof_action=pass,format=yuv420p[v];")
    else:
        video = "[1:v]format=yuva444p10le[ov];[0:v][ov]overlay=0:0:format=auto:alpha=straight:eof_action=pass,format=yuv420p[v];"
    tools.ffmpeg(["-y", *inputs,
                  "-filter_complex", video + f"[0:a]{mix.loudnorm_filter(before)},apad=whole_len={n},atrim=end_sample={n},asetpts=N/SR/TB[a]",
                  "-map", "[v]", "-map", "[a]", "-r", f"{fps.numerator}/{fps.denominator}", "-fps_mode", "cfr",
                  *render.encode_args(tmp)])
    after = mix.measure(tmp)
    problems = mix.check_delivery(after)
    if problems:
        raise OverlayError("delivery loudness out of spec: " + "; ".join(problems))
    tmp.replace(out)
    return render.verify(tl, out) | {"composite_s": round(time.time() - t0, 1), "lufs_in": before["input_i"],
                                     "lufs": after["input_i"], "true_peak_dbtp": after["input_tp"], "behind_title": bool(behind)}
