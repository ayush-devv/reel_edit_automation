"""ffmpeg graphs for the P2 footage effects (docs/product/fx-footage.md §4): designed transitions across cuts and
backdrops under cards. `render.build_command` calls these only when a timeline has them, so a timeline without P2 fx
builds the same command as before.

Every effect is computed on its own frames only:
- **segments:** `split → trim [0,a) | trim [a,b) → fx | trim [b,end) → concat`, then the timestamps are rebuilt from the
  frame index. Nothing buffers (concat drains the segments in order) and the work is proportional to the window.
- **per-frame unrolling** (whip, zoom blur): each window frame is its own one-frame segment with fixed numbers (zoom,
  offset, blur radius): no per-frame expression evaluation, no filter that changes the frame size mid-stream.
"""

from __future__ import annotations

import math
from fractions import Fraction

ZOOM_TAPS = 6  # copies averaged into the radial zoom blur
ZOOM_SPREAD = 0.045  # scale step between taps at full strength
ZOOM_PUNCH = 0.22  # extra zoom at the cut at full strength
FRINGE = 0.045  # red scaled this much more than blue at full strength (radial colour fringes, as in the reference)
WHIP_TRAVEL = 1.0  # frame widths the picture travels by the cut at full strength
LEAK_WARM = ("0xffd27a", "0xff8a1e", "0xff4a5e", "0x2a0a12")  # hot amber core, orange, a rose edge, then nothing
BACKDROP_SIGMA_Q = 9  # gaussian sigma at quarter size (≈ 36 px at full size)
DIM = 0.42  # luma multiplied by 1 − DIM at full weight
DESAT = 0.25


def _pts(fps: Fraction) -> str:
    return f"setpts=N*{fps.denominator}/{fps.numerator}/TB"


def _q(w: int, h: int) -> tuple[int, int]:
    return w // 4 // 2 * 2, h // 4 // 2 * 2


def _hex(c: str) -> str:
    return "0x" + c.lstrip("#").upper()


def segments(inp: str, out: str, total: int, windows: list[tuple[int, int, object]], fps: Fraction, tag: str) -> list[str]:
    """Cut [inp] (frames 0..total) into pieces around non-overlapping `windows` (start, end, fn); fn(label_in,
    label_out, length, start) returns the statements that process that window's frames. Pieces join in order."""
    windows = sorted((max(0, a), min(total, b), fn) for a, b, fn in windows if min(total, b) > max(0, a))
    pieces: list[tuple[int, int, object]] = []
    pos = 0
    for a, b, fn in windows:
        if a < pos:  # overlapping windows: the caller runs them in separate passes
            raise ValueError("fx windows overlap")
        if a > pos:
            pieces.append((pos, a, None))
        pieces.append((a, b, fn))
        pos = b
    if pos < total:
        pieces.append((pos, total, None))
    stmts = [f"[{inp}]split={len(pieces)}" + "".join(f"[{tag}s{j}]" for j in range(len(pieces))) if len(pieces) > 1 else f"[{inp}]null[{tag}s0]"]
    labels = []
    for j, (a, b, fn) in enumerate(pieces):
        cut = f"[{tag}s{j}]trim=start_frame={a}:end_frame={b},setpts=PTS-STARTPTS"
        if fn is None:
            stmts.append(f"{cut}[{tag}p{j}]")
        else:
            stmts.append(f"{cut}[{tag}w{j}]")
            stmts += fn(f"{tag}w{j}", f"{tag}q{j}", b - a, a)
            # scale / crop chains may leave a non-square SAR, and RGB filters an RGB format: pin both, so concat keeps the
            # untouched pieces in the base's own yuv420p (no conversion round trip outside the window)
            stmts.append(f"[{tag}q{j}]setsar=1,format=yuv420p[{tag}p{j}]")
        labels.append(f"[{tag}p{j}]")
    stmts.append("".join(labels) + f"concat=n={len(labels)}:v=1:a=0,{_pts(fps)}[{out}]")
    return stmts


def _passes(inp: str, out: str, total: int, windows: list[tuple[int, int, object]], fps: Fraction, tag: str) -> list[str]:
    """Windows that overlap go to later passes (each pass is one `segments`)."""
    passes: list[list] = []
    for w in sorted(windows, key=lambda x: x[0]):
        for p in passes:
            if all(w[0] >= q[1] or w[1] <= q[0] for q in p):
                p.append(w)
                break
        else:
            passes.append([w])
    stmts, cur = [], inp
    for k, p in enumerate(passes):
        nxt = out if k == len(passes) - 1 else f"{tag}{k}x"
        stmts += segments(cur, nxt, total, p, fps, f"{tag}{k}")
        cur = nxt
    return stmts


# ------------------------------------------------------------------ reel-level windows (after the concat and b-roll)


def _smooth(x: float) -> float:
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def _blur_q(i: str, o: str, w: int, h: int, sigma: float) -> str:
    qw, qh = _q(w, h)
    return f"[{i}]scale={qw}:{qh}:flags=area,gblur=sigma={sigma},scale={w}:{h}:flags=bicubic[{o}]"


def _mix(a: str, b: str, o: str, wb: float) -> str:
    """[a]·(1 − wb) + [b]·wb (a fixed-weight mix: no per-pixel expression)."""
    return f"[{a}][{b}]mix=inputs=2:weights='{1 - wb:.4f} {wb:.4f}'[{o}]"


def backdrop_frames(b, w: int, h: int) -> list[tuple[int, int, object]]:
    """A backdrop as windows: one per eased frame (fixed weight) plus the plateau between them (weight 1)."""
    n, r = b.end_f - b.start_f, max(1, min(b.ramp_f, (b.end_f - b.start_f) // 2))

    def fn_for(wt: float):
        def fn(i: str, o: str, _n: int, _a: int) -> list[str]:
            st, cur = [], i
            if b.mode in ("blur", "blur_dim"):
                if wt >= 0.999:
                    st.append(_blur_q(cur, f"{i}bb", w, h, BACKDROP_SIGMA_Q))
                    cur = f"{i}bb"
                else:
                    st += [f"[{cur}]split[{i}a][{i}b]", _blur_q(f"{i}b", f"{i}bb", w, h, BACKDROP_SIGMA_Q), _mix(f"{i}a", f"{i}bb", f"{i}bl", wt)]
                    cur = f"{i}bl"
            if b.mode in ("dim", "blur_dim"):
                d, s = 1 - DIM * wt, 1 - DESAT * wt
                st.append(f"[{cur}]lutyuv=y='16+(val-16)*{d:.4f}':u='128+(val-128)*{s:.4f}':v='128+(val-128)*{s:.4f}'[{i}dm]")
                cur = f"{i}dm"
            st.append(f"[{cur}]null[{o}]")
            return st
        return fn

    out = []
    for j in range(r):  # ease in: frames 0..r-1, ease out: the last r frames
        out.append((b.start_f + j, b.start_f + j + 1, fn_for(_smooth((j + 1) / (r + 1)))))
        out.append((b.end_f - 1 - j, b.end_f - j, fn_for(_smooth((j + 1) / (r + 1)))))
    if n > 2 * r:
        out.append((b.start_f + r, b.end_f - r, fn_for(1.0)))
    return out


LEAK_PATH = ((0.0, 1.0), (1.0, 0.0))  # the flare's centre travels bottom-left → top-right across the window


def light_leak_frames(t, w: int, h: int, fps: Fraction) -> list[tuple[int, int, object]]:
    """A light-leak wash centred on the cut, one window per frame: the picture defocuses by w, a procedural flare
    (radial gradients at ¼ size, its centre sweeping across the frame) is screen-blended in, and the peak blooms toward
    white. At intensity 1 the peak is near white, as in the fardinpathan reference."""
    qw, qh = _q(w, h)
    i = max(0.2, min(1.0, t.intensity or 0.7))
    if t.color:
        from reel.fx import mix

        c = "#" + t.color.lstrip("#")
        cols = tuple(_hex(x) for x in (mix(c, "#FFFFFF", 0.55), c, mix(c, "#000000", 0.35))) + ("0x140808",)
    else:
        cols = LEAK_WARM
    g = ":".join(f"c{j}={c}" for j, c in enumerate(cols))
    a = t.at_f - t.frames // 2
    n = t.frames
    (x0, y0), (x1, y1) = LEAK_PATH
    out = []
    for j in range(n):
        u = (j + 0.5) / n
        wt = math.sin(math.pi * u) ** 1.6
        cx, cy = x0 + (x1 - x0) * u, y0 + (y1 - y0) * u

        def fn(inp: str, o: str, _n: int, _a: int, wt=wt, cx=cx, cy=cy) -> list[str]:
            px, py = round(cx * qw), round(cy * qh)  # gradients: points must be >= 0 (-1 = random)
            return [f"gradients=s={qw}x{qh}:{g}:n=4:type=radial:x0={px}:y0={py}:x1={px + round(0.9 * qw)}:y1={max(0, py - round(0.6 * qh))}:speed=0:"
                    f"r={fps.numerator}/{fps.denominator}:d={1 / float(fps):.5f},trim=end_frame=1,gblur=sigma=12,"
                    f"scale={w}:{h}:flags=bicubic,format=gbrp,setpts=PTS-STARTPTS[{inp}lk]",
                    f"[{inp}]split[{inp}a][{inp}b]", _blur_q(f"{inp}b", f"{inp}bb", w, h, 7), _mix(f"{inp}a", f"{inp}bb", f"{inp}bl", 0.8 * i * wt),
                    f"[{inp}bl]format=gbrp[{inp}g]",
                    f"[{inp}g][{inp}lk]blend=all_mode=screen:all_opacity={min(1.0, 0.95 * i * wt):.4f}[{inp}sc]",
                    f"[{inp}sc]lutrgb=r='val+(255-val)*{0.5 * i * i * wt ** 3:.4f}':g='val+(255-val)*{0.5 * i * i * wt ** 3:.4f}':"
                    f"b='val+(255-val)*{0.5 * i * i * wt ** 3:.4f}',format=yuv420p[{o}]"]

        out.append((a + j, a + j + 1, fn))
    return out


def reel_windows(tl, inp: str, out: str, fps: Fraction) -> list[str]:
    """Backdrops, then light-leak transitions, on the cut reel (before the grade's grain and vignette)."""
    w, h = tl.width, tl.height
    stmts, cur = [], inp
    bds = [x for b in tl.backdrops for x in backdrop_frames(b, w, h)]
    if bds:
        stmts += _passes(cur, "fxbd", tl.duration_f, bds, fps, "bd")
        cur = "fxbd"
    leaks = [x for t in tl.transitions if t.type.value == "light_leak" for x in light_leak_frames(t, w, h, fps)]
    if leaks:
        stmts += _passes(cur, "fxlk", tl.duration_f, leaks, fps, "lk")
        cur = "fxlk"
    stmts.append(f"[{cur}]null[{out}]")
    return stmts


# ------------------------------------------------------------------ per-clip windows (whip, zoom blur)


def _zoom_frame(i: str, o: str, s: float, w: int, h: int, color: str, bloom: float) -> list[str]:
    """One frame of the zoom blur at strength s (0..1): a punch-in, a radial blur (taps averaged), radial colour
    fringes (red scaled up most, blue least) and, near the cut, a bloom into `color`."""
    z = 1 + ZOOM_PUNCH * s
    taps = ZOOM_TAPS if s > 0.05 else 1

    def sc(f: float) -> str:
        sw, sh = max(w, round(w * f / 2) * 2), max(h, round(h * f / 2) * 2)
        return f"scale={sw}:{sh}:flags=bilinear,crop={w}:{h}:{(sw - w) // 2}:{(sh - h) // 2}"

    st = [f"[{i}]split={taps}" + "".join(f"[{i}t{j}]" for j in range(taps))] if taps > 1 else [f"[{i}]null[{i}t0]"]
    st += [f"[{i}t{j}]{sc(z * (1 + j * ZOOM_SPREAD * s))}[{i}u{j}]" for j in range(taps)]
    st.append("".join(f"[{i}u{j}]" for j in range(taps)) + (f"mix=inputs={taps}" if taps > 1 else "null") + f",format=gbrp[{i}m]")
    f = FRINGE * s
    if f > 0.002:
        st += [f"[{i}m]split=3[{i}r][{i}g][{i}b]", f"[{i}r]{sc(1 + f)}[{i}r2]", f"[{i}g]{sc(1 + f / 2)}[{i}g2]",
               # gbrp planes: c0 = G, c1 = B, c2 = R
               f"[{i}g2][{i}r2]blend=c0_expr='A':c1_expr='A':c2_expr='B'[{i}gr]",
               f"[{i}gr][{i}b]blend=c0_expr='A':c1_expr='B':c2_expr='A'[{i}f]"]
        cur = f"{i}f"
    else:
        cur = f"{i}m"
    tail = []
    if color and bloom > 0.01:
        tail = [f"eq=brightness={0.18 * bloom:.3f}", f"drawbox=x=0:y=0:w={w}:h={h}:t=fill:color={_hex(color)}@{min(0.95, bloom):.3f}"]
    st.append(f"[{cur}]format=yuv420p{''.join(',' + x for x in tail)}[{o}]")
    return st


def _whip_frame(i: str, o: str, off: float, vel: float, w: int, h: int, s: float) -> list[str]:
    """One frame of the whip: the picture shifted by `off` px (positive = content moved left) inside a mirror-tiled
    strip (no border ever shows), smeared by a directional blur as long as its speed `vel` px/frame."""
    x = round(w + off)
    x = min(max(0, x), 2 * w)
    r = int(min(w * 0.4, abs(vel) * 0.5))
    d = int(min(14, 0.05 * r * s))
    st = [f"[{i}]split=3[{i}l][{i}c][{i}r]", f"[{i}l]hflip[{i}lf]", f"[{i}r]hflip[{i}rf]",
          f"[{i}lf][{i}c][{i}rf]hstack=inputs=3,crop={w}:{h}:{x}:0" + (f",dblur=angle=0:radius={r}" if r >= 2 else "")
          + (f",rgbashift=rh={d}:bh={-d}:edge=smear" if d >= 2 else "") + f"[{o}]"]
    return st


def clip_windows(k: int, inp: str, out: str, dur: int, head, tail, w: int, h: int, fps: Fraction) -> list[str]:
    """Designed whip / zoom blur on a base clip's first (head) and last (tail) frames. head / tail = (event, frames)."""
    nh = min(head[1], dur) if head else 0
    nt = min(tail[1], dur - nh) if tail else 0
    wins = []

    def frames(ev, n: int, side: str, first: int):
        kind, s0 = ev.type.value, max(0.2, min(1.0, ev.intensity or 0.7))
        ws = [((j + 1) / n if side == "tail" else (n - j) / n) for j in range(n)]  # 1 on the frame next to the cut
        if kind == "whip":
            travel = WHIP_TRAVEL * s0 * w
            offs = [travel * x * x for x in ws]
            offs = offs if side == "tail" else [-o for o in offs]
            prev = [travel * (((j) / n) ** 2) for j in range(n)] if side == "tail" else [-travel * (((n - j - 1) / n) ** 2) for j in range(n)]
        for j in range(n):
            if kind == "whip":
                fn = (lambda i, o, _n, _a, off=offs[j], v=offs[j] - prev[j], x=ws[j]: _whip_frame(i, o, off, v, w, h, s0 * x))
            else:
                x = ws[j] ** 1.5
                bloom = (ws[j] ** 4) * s0 if j in ((n - 1,) if side == "tail" else (0,)) or ws[j] > 0.8 else 0.0
                fn = (lambda i, o, _n, _a, x=x, b=bloom: _zoom_frame(i, o, s0 * x, w, h, ev.color, b))
            wins.append((first + j, first + j + 1, fn))

    if nh:
        frames(head[0], nh, "head", 0)
    if nt:
        frames(tail[0], nt, "tail", dur - nt)
    return segments(inp, out, dur, wins, fps, f"c{k}")


def designed_sides(c, tl) -> tuple:
    """(head, tail) designed per-clip transitions touching this base clip: (event, frames) or None."""
    from reel.fx import designed

    head = tail = None
    for t in tl.transitions:
        if not designed(t) or t.type.value not in ("whip", "zoom_blur"):
            continue
        if t.at_f == c.at_f:
            head = (t, max(1, t.frames - t.frames // 2))
        if t.at_f == c.at_f + c.dur_f:
            tail = (t, max(1, t.frames // 2))
    return head, tail


def peak_frames(tl) -> list[tuple[int, int]]:
    """Bright frames of designed washes (light leaks, zoom-blur blooms, colour flashes): caption contrast isn't judged
    there (the verdict's flash windows)."""
    out = []
    for t in tl.transitions:
        if t.type.value == "light_leak" or (t.type.value == "zoom_blur" and t.color):
            q = max(1, math.ceil(t.frames / 3))
            out.append((t.at_f - q, t.at_f + q))
    return out
