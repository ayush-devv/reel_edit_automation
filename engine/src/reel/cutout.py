"""Speaker cut-outs (P2, docs/product/fx-footage.md §4.4): a pass on the rendered base.mov, inside the render stage.

For each cut-out window: decode its frames, matte the person, refine the edge against the full-size frame, smooth it
over time, check its quality, put the person over the new background, and splice the window back into base.mov by
stream copy (video only; the audio is remuxed untouched). A window whose matte fails the check is left as shot and
recorded in render/cutout.json, which the QA gate `cutout_matte` reads. The matte is kept in render/mattes/<id>.mkv
for the overlay's behind-the-speaker layer.

The matte is MODNet (Apache-2.0; reel.matte_models), refined here against the full-size frame.
"""

from __future__ import annotations

import json
import subprocess
import time
from fractions import Fraction
from pathlib import Path

import numpy as np

from reel import config
from reel import timebase as tb
from reel.workspace import atomic_write_json, tmp_path_for

# edge refinement and temporal smoothing
GUIDED_R = 6  # px at 1080 wide: the guided filter's window (snaps the edge to the frame's own edges)
GUIDED_EPS = 2e-4
EMA = 0.6  # weight of the current frame's matte (motion-adaptive: 1 where the picture moves)
MOTION_RESET = 18.0  # mean abs grey change (0–255) in a pixel's neighbourhood above which the EMA follows the frame
CHOKE = (0.22, 0.82)  # alpha ramp after the guided filter: below → 0, above → 1 (drops the faint haze, keeps hair)
FEATHER = 0.8  # gaussian sigma of the final edge, px
DECON_SIGMA = 6  # edge colour decontamination: the person's colour spread outwards from its solid core
SHADOW = (14, 22, 0.35)  # contact shadow: y offset px, blur sigma, strength
LIGHT_WRAP = 0.22  # background light bleeding into the person's outer edge
RAMP_F = 6  # the new background dissolves in over the window's first frames and out over its last (never a hard switch)
# quality gate per window (on the real frames)
PERSON_SHARE = (0.04, 0.85)
EDGE_SHARE_MAX = 0.08
IOU_MIN = 0.90
FACE_IN_MIN = 0.9


class CutoutError(RuntimeError):
    pass


# ------------------------------------------------------------------ frames in and out


def _decode(base: Path, start_f: int, n: int, fps: Fraction, w: int, h: int):
    """Frames [start_f, start_f + n) of base.mov as RGB uint8 (all-intra ProRes: the seek is exact)."""
    seek = ["-ss", f"{float((Fraction(start_f) - Fraction(1, 2)) / fps):.6f}"] if start_f else []
    proc = subprocess.Popen([str(config.ffmpeg_path()), "-v", "error", *seek, "-i", str(base), "-frames:v", str(n),
                             "-vf", "scale=in_color_matrix=bt709:in_range=tv,format=rgb24", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                            stdout=subprocess.PIPE)
    size = w * h * 3
    try:
        for _ in range(n):
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield np.frombuffer(buf, np.uint8).reshape(h, w, 3)
    finally:
        proc.stdout.close()
        proc.wait()


def _encoder(out: Path, w: int, h: int, fps: Fraction, *, gray: bool = False) -> subprocess.Popen:
    from reel.render import encode_args

    if gray:  # the matte: lossless grey
        tail = ["-c:v", "ffv1", "-pix_fmt", "gray", str(out)]
    else:  # the window chunk, in exactly base.mov's format (ProRes 422, bt709 tv range), no audio
        tail = ["-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv422p10le", "-an", *encode_args(out)]
    return subprocess.Popen([str(config.ffmpeg_path()), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray" if gray else "rgb24",
                             "-s", f"{w}x{h}", "-r", f"{fps.numerator}/{fps.denominator}", "-i", "-", *tail], stdin=subprocess.PIPE)


def _broll_frames(path: Path, src_in_us: int, n: int, fps: Fraction, w: int, h: int):
    """A b-roll clip cover-scaled to the frame, from src_in_us, looped if short."""
    proc = subprocess.Popen([str(config.ffmpeg_path()), "-v", "error", "-stream_loop", "-1", "-ss", f"{src_in_us / 1e6:.6f}", "-i", str(path),
                             "-frames:v", str(n), "-vf", f"fps={fps.numerator}/{fps.denominator},scale={w}:{h}:force_original_aspect_ratio=increase,"
                             f"crop={w}:{h},format=rgb24", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    size, last = w * h * 3, None
    try:
        for _ in range(n):
            buf = proc.stdout.read(size)
            if len(buf) == size:
                last = np.frombuffer(buf, np.uint8).reshape(h, w, 3)
            yield last if last is not None else np.zeros((h, w, 3), np.uint8)
    finally:
        proc.stdout.close()
        proc.wait()


# ------------------------------------------------------------------ the matte


def _guided(rgb: np.ndarray, p: np.ndarray) -> np.ndarray:
    """Guided filter of `p` with the frame as the guide: OpenCV's colour-guided one (opencv-contrib, which mediapipe
    pulls in), else the grey-guided filter of He et al. written out with box filters."""
    import cv2

    if hasattr(cv2, "ximgproc"):
        return cv2.ximgproc.guidedFilter(rgb.astype(np.float32) / 255, p, GUIDED_R, GUIDED_EPS)
    i = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
    k = (2 * GUIDED_R + 1, 2 * GUIDED_R + 1)
    mi, mp = cv2.boxFilter(i, -1, k), cv2.boxFilter(p, -1, k)
    cov = cv2.boxFilter(i * p, -1, k) - mi * mp
    var = cv2.boxFilter(i * i, -1, k) - mi * mi
    a = cov / (var + GUIDED_EPS)
    b = mp - a * mi
    return cv2.boxFilter(a, -1, k) * i + cv2.boxFilter(b, -1, k)


def refine(rgb: np.ndarray, prob: np.ndarray, prev: np.ndarray | None, prev_rgb: np.ndarray | None) -> np.ndarray:
    """Model probability (any size) → a refined alpha at frame size: upsample, temporal EMA (reset where the frame
    moves), guided filter on the frame, choke ramp, feather."""
    import cv2

    h, w = rgb.shape[:2]
    up = cv2.resize(prob.astype(np.float32), (w, h), interpolation=cv2.INTER_LINEAR)
    if prev is not None and prev_rgb is not None:
        diff = np.abs(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY).astype(np.float32) - cv2.cvtColor(prev_rgb, cv2.COLOR_RGB2GRAY).astype(np.float32))
        moving = cv2.blur(diff, (15, 15)) > MOTION_RESET
        k = np.where(moving, 1.0, EMA).astype(np.float32)
        up = k * up + (1 - k) * prev
    g = _guided(rgb, up)
    lo, hi = CHOKE
    a = np.clip((g - lo) / (hi - lo), 0, 1)
    a = a * a * (3 - 2 * a)
    return cv2.GaussianBlur(a, (0, 0), FEATHER).astype(np.float32), up


def quality(alphas: list[np.ndarray], face_centres: list[tuple[float, float] | None]) -> dict:
    """Matte checks on the real frames: person share, soft-edge share, frame-to-frame IoU, face centre inside."""
    shares = [float((a > 0.5).mean()) for a in alphas]
    edges = [float(((a > 0.1) & (a < 0.9)).mean()) for a in alphas]
    ious = []
    for a, b in zip(alphas, alphas[1:]):
        x, y = a > 0.5, b > 0.5
        u = np.logical_or(x, y).sum()
        ious.append(float(np.logical_and(x, y).sum() / u) if u else 1.0)
    inside, seen = 0, 0
    for a, c in zip(alphas, face_centres):
        if c is None:
            continue
        seen += 1
        h, w = a.shape
        inside += a[min(h - 1, int(c[1] * h)), min(w - 1, int(c[0] * w))] > 0.5
    m = {"person_share": round(float(np.median(shares)), 3) if shares else 0.0, "edge_share": round(float(np.median(edges)), 4) if edges else 0.0,
         "iou_median": round(float(np.median(ious)), 3) if ious else 1.0, "face_inside": round(inside / seen, 3) if seen else None}
    why = []
    if not PERSON_SHARE[0] <= m["person_share"] <= PERSON_SHARE[1]:
        why.append(f"the person fills {m['person_share']:.0%} of the frame")
    if m["edge_share"] > EDGE_SHARE_MAX:
        why.append(f"{m['edge_share']:.1%} of the frame is an unsure edge")
    if m["iou_median"] < IOU_MIN:
        why.append(f"the matte flickers (frame-to-frame IoU {m['iou_median']:.2f})")
    if m["face_inside"] is not None and m["face_inside"] < FACE_IN_MIN:
        why.append(f"the face is outside the matte on {1 - m['face_inside']:.0%} of frames")
    return m | {"ok": not why, "why": "; ".join(why)}


# ------------------------------------------------------------------ backgrounds and the composite


def _rgb(hexs: str) -> np.ndarray:
    h = hexs.lstrip("#")
    return np.array([int(h[i:i + 2], 16) for i in (0, 2, 4)], np.float32)


def _vignette(h: int, w: int, amount: float) -> np.ndarray:
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    r = np.sqrt(((xx - w / 2) / (w / 2)) ** 2 + ((yy - h / 2) / (h / 2)) ** 2) / np.sqrt(2)
    return (1 - amount * r ** 2)[..., None].astype(np.float32)


class Background:
    """The new background for one window, frame by frame."""

    def __init__(self, ev, w: int, h: int, n: int, fps: Fraction, root: Path | None, tl, grade):
        import cv2

        self.ev, self.w, self.h, self.n, self.cv2 = ev, w, h, n, cv2
        self.grain = grade.grain if grade else 0.0
        self.vig = _vignette(h, w, 0.25 + 0.6 * grade.vignette) if grade and grade.vignette > 0 else None
        self.rng = np.random.default_rng(7)
        self.broll = None
        if ev.background == "broll":
            uri = Path(tl.assets[ev.asset].uri)
            self.broll = _broll_frames(uri if uri.is_absolute() else root / uri, ev.src_in_us, n, fps, w, h)
        if ev.background in ("color", "gradient"):
            c1 = _rgb(ev.color or "#2A3550")
            c2 = _rgb(ev.color2 or ev.color or "#10131C")
            yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
            self._xx, self._yy, self.c1, self.c2 = xx / w, yy / h, c1, c2

    def frame(self, j: int, rgb: np.ndarray, alpha: np.ndarray) -> np.ndarray:
        cv2, ev = self.cv2, self.ev
        if ev.background == "color":
            bg = np.empty((self.h, self.w, 3), np.float32)
            bg[:] = self.c1
        elif ev.background == "gradient":  # diagonal two-colour gradient with a slow drift (light enough to breathe)
            t = j / max(1, self.n)
            u = np.clip(0.55 * self._yy + 0.45 * self._xx + 0.15 * np.sin(2 * np.pi * (t * 0.5 + self._xx * 0.5)), 0, 1)[..., None]
            bg = self.c1 * (1 - u) + self.c2 * u
        elif ev.background == "broll":
            bg = next(self.broll).astype(np.float32)
        elif ev.background in ("blur", "dark"):  # portrait mode: blur the room with the person masked out (no halo)
            keep = 1 - alpha
            num = _blur(rgb.astype(np.float32) * keep[..., None], 28)
            den = _blur(keep, 28)[..., None]
            bg = num / np.maximum(den, 1e-3)
            if ev.background == "dark":
                bg = bg * 0.45
        else:  # original: the frame itself (text goes between it and the person in the overlay)
            bg = rgb.astype(np.float32)
        if ev.background in ("color", "gradient"):  # dither: a smooth dark gradient bands in 8 bits
            bg = bg + self.rng.normal(0, 1.2, (self.h, self.w, 1)).astype(np.float32)
        if self.vig is not None and ev.background != "original":
            bg = bg * self.vig
        if self.grain > 0 and ev.background != "original":
            bg = bg + self.rng.normal(0, 4 + 30 * self.grain, (self.h, self.w, 1)).astype(np.float32) * 0.6
        return bg


def _blur(x: np.ndarray, sigma: float) -> np.ndarray:
    """A wide gaussian at half size (4× cheaper; a soft blur loses nothing to the round trip)."""
    import cv2

    if sigma < 4:
        return cv2.GaussianBlur(x, (0, 0), sigma)
    h, w = x.shape[:2]
    small = cv2.resize(x, (w // 2, h // 2), interpolation=cv2.INTER_AREA)
    return cv2.resize(cv2.GaussianBlur(small, (0, 0), sigma / 2), (w, h), interpolation=cv2.INTER_LINEAR)


def composite(rgb: np.ndarray, alpha: np.ndarray, bg: np.ndarray, ramp: float = 1.0) -> np.ndarray:
    """Person over background: edge colour decontamination, a soft contact shadow, light wrap (`ramp` scales the shadow
    and wrap while the background dissolves in or out)."""
    f = rgb.astype(np.float32)
    a = alpha[..., None]
    core = (alpha > 0.97).astype(np.float32)
    num = _blur(f * core[..., None], DECON_SIGMA)
    den = _blur(core, DECON_SIGMA)[..., None]
    spread = num / np.maximum(den, 1e-3)
    band = np.clip(a * (1 - a) * 4, 0, 1)  # 1 at alpha 0.5
    fg = f * (1 - band) + np.where(den > 0.02, spread, f) * band  # the old background's colour never bleeds into the edge
    dy, blur, strength = SHADOW
    sh = _blur(np.roll(alpha, dy, axis=0), blur)[..., None]
    bg = bg * (1 - strength * ramp * sh)
    wrap = _blur(bg, 10) * LIGHT_WRAP * ramp * a * (1 - _blur(alpha, 4)[..., None])
    out = fg * a + bg * (1 - a) + wrap
    return np.clip(out, 0, 255).astype(np.uint8)


# ------------------------------------------------------------------ the pass


def _write_matte(path: Path, alphas: list[np.ndarray], fps: Fraction) -> None:
    h, w = alphas[0].shape
    p = _encoder(path, w, h, fps, gray=True)
    try:
        for a in alphas:
            p.stdin.write((np.clip(a, 0, 1) * 255).astype(np.uint8).tobytes())
    finally:
        p.stdin.close()
    if p.wait():
        raise CutoutError("matte encode failed")


def window(base: Path, ev, tl, root: Path, out_chunk: Path, matte_out: Path, face_centres: list, segment) -> dict:
    """One cut-out window: matte, check, composite, encode. Returns its metrics; the chunk exists only if ok."""
    fps = tb.parse_rate(tl.fps)
    w, h, n = tl.width, tl.height, ev.end_f - ev.start_f
    t0 = time.time()
    frames = list(_decode(base, ev.start_f, n, fps, w, h))
    if len(frames) != n:
        raise CutoutError(f"decoded {len(frames)} of {n} frames")
    probs = segment(frames)  # one probability map per frame (the backend may run keyframes and carry them by flow)
    t_seg = time.time() - t0
    alphas, prev, prev_rgb = [], None, None
    for f, p in zip(frames, probs):
        a, prev = refine(f, p, prev, prev_rgb)
        prev_rgb = f
        alphas.append(a)
    q = quality(alphas, face_centres)
    meta = {"id": ev.id, "start_f": ev.start_f, "end_f": ev.end_f, "background": ev.background, **q, "segment_s": round(t_seg, 1)}
    if not q["ok"]:
        return meta | {"applied": False, "seconds": round(time.time() - t0, 1)}
    bg = Background(ev, w, h, n, fps, root, tl, tl.grade)
    enc = _encoder(out_chunk, w, h, fps)
    try:
        for j, (f, a) in enumerate(zip(frames, alphas)):
            r = min(1.0, (j + 1) / (RAMP_F + 1), (n - j) / (RAMP_F + 1))
            r = r * r * (3 - 2 * r)
            new = bg.frame(j, f, a)
            enc.stdin.write(composite(f, a, f.astype(np.float32) * (1 - r) + new * r if r < 1 else new, ramp=r).tobytes())
    finally:
        enc.stdin.close()
    if enc.wait():
        raise CutoutError("chunk encode failed")
    matte_out.parent.mkdir(parents=True, exist_ok=True)
    _write_matte(matte_out, alphas, fps)
    return meta | {"applied": True, "seconds": round(time.time() - t0, 1)}


def splice_video(base: Path, chunks: list[tuple[int, int, Path]], total_f: int, fps: Fraction) -> None:
    """base.mov with each chunk (inclusive frame range) in place: video by stream copy, the audio remuxed untouched."""
    from reel import splice, tools

    work = base.parent / ".cutout"
    vid, spliced, out = work / "video.mov", work / "spliced.mov", tmp_path_for(base)
    tools.ffmpeg(["-y", "-i", str(base), "-map", "0:v", "-c", "copy", str(vid)])
    splice.splice(vid, chunks, spliced, total_f=total_f, fps=fps)
    tools.ffmpeg(["-y", "-i", str(spliced), "-i", str(base), "-map", "0:v", "-map", "1:a?", "-c", "copy", str(out)])
    out.replace(base)
    for f in (vid, spliced):
        f.unlink(missing_ok=True)


def face_centres_for(ev, face_spans: list[dict]) -> list[tuple[float, float] | None]:
    """Per window frame, the face box centre in output coordinates (overlay props `faces`), or None."""
    out = []
    for f in range(ev.start_f, ev.end_f):
        sp = next((s for s in face_spans if s["start_f"] <= f < s["end_f"]), None)
        b = (sp or {}).get("box")
        out.append((b["x"] + b["w"] / 2, b["y"] + b["h"] * 0.45) if b else None)
    return out


def apply(tl, base: Path, root: Path, face_spans: list[dict] | None = None, segment=None) -> dict:
    """Every cut-out window of the timeline on base.mov, in place. Writes render/cutout.json."""
    from reel import matte_models

    t0 = time.time()
    fps = tb.parse_rate(tl.fps)
    if segment is None:
        try:
            segment = matte_models.segmenter(float(fps))
        except (matte_models.MatteUnavailable, OSError) as exc:  # no model, no cut-out: every window stays as shot
            meta = {"model": None, "windows": [{"id": ev.id, "start_f": ev.start_f, "end_f": ev.end_f, "applied": False, "why": str(exc)}
                                                for ev in tl.cutouts], "seconds": round(time.time() - t0, 1)}
            atomic_write_json(base.with_name("cutout.json"), meta)
            return meta
    work = base.parent / ".cutout"
    work.mkdir(parents=True, exist_ok=True)
    windows, chunks = [], []
    try:
        for ev in tl.cutouts:
            chunk, matte_out = work / f"{ev.id}.mov", base.parent / "mattes" / f"{ev.id}.mkv"
            try:
                m = window(base, ev, tl, root, chunk, matte_out, face_centres_for(ev, face_spans or []), segment)
            except Exception as exc:  # noqa: BLE001 — a cut-out is an extra: its line stays as shot, the gate reports it
                matte_out.unlink(missing_ok=True)
                m = {"id": ev.id, "start_f": ev.start_f, "end_f": ev.end_f, "applied": False, "why": f"the cut-out pass failed: {exc}"}
            windows.append(m)
            if m["applied"]:
                chunks.append((ev.start_f, ev.end_f - 1, chunk))
        if chunks:
            try:
                splice_video(base, chunks, tl.duration_f, fps)
            except Exception as exc:  # noqa: BLE001 — base.mov is replaced only by a verified splice: it is still the plain render
                for m in windows:
                    if m.get("applied"):
                        m.update(applied=False, why=f"the splice failed: {exc}")
                        (base.parent / "mattes" / f"{m['id']}.mkv").unlink(missing_ok=True)
    finally:
        for f in work.glob("*"):
            f.unlink(missing_ok=True)
        work.rmdir()
    meta = {"model": getattr(segment, "name", "custom"), "windows": windows, "seconds": round(time.time() - t0, 1)}
    atomic_write_json(base.with_name("cutout.json"), meta)
    return meta


def gate_result(render_dir: Path):
    """QA `cutout_matte`: a cut-out the matte check refused (that line was left as shot) or that never ran."""
    from reel import qa

    f = render_dir / "cutout.json"
    if not f.exists():
        return qa.GateResult("cutout_matte", False, detail="the cut-out pass did not run")
    m = json.loads(f.read_text())
    bad = [w for w in m.get("windows", []) if not w.get("applied")]
    return qa.GateResult("cutout_matte", not bad, detail="; ".join(f"{w['id']}: {w.get('why', '')}" for w in bad)
                         or f"{len(m.get('windows', []))} cut-out(s) clean ({m.get('model')})",
                         fix_hint="Use a backdrop (dim) on that line instead, or pick a line where the speaker stands clear of the background.",
                         measured=m)
