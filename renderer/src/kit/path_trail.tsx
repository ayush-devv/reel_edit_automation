// path_trail: a glowing dot runs along a thin curve under the line, leading it: each word fades up (defocus-in) on its
// reveal frame as the dot passes its end, then the dot runs on (KIT.timing_ms.trail_tail) and swells. Serif face, the last
// word in the element's colour. Everything stays in the band, off the face.
import React from "react";
import { fitText, measureText } from "@remotion/layout-utils";
import { evolvePath, getLength, getPointAtLength } from "@remotion/paths";
import { interpolate, useCurrentFrame } from "remotion";
import { MotionEvent, OverlayProps } from "../types";
import { FACES, INK, SHADOW, boxAt, clamp, clearOfFace, easeOut, fadeOut, px } from "./common";
import { msFrames } from "./cues";

const SERIF = FACES.serif;

export const PathTrail: React.FC<{ m: MotionEvent; p: OverlayProps }> = ({ m, p }) => {
  const frame = useCurrentFrame();
  const b = boxAt(m, frame);
  const words = m.text.split(/\s+/).filter(Boolean);
  if (!b || !words.length) return null;
  const r = clearOfFace(px(b, p), p, m.start_f, 120);
  const font = { fontFamily: SERIF.family, fontWeight: SERIF.weight, fontStyle: SERIF.style };
  const fit = fitText({ text: words.join(" "), withinWidth: r.width * 0.8, fontFamily: SERIF.family, fontWeight: SERIF.weight }).fontSize;
  const size = Math.max(30, Math.min(fit, r.height * 0.36, 120));
  const gap = size * 0.28;
  const widths = words.map((w) => measureText({ text: w, fontFamily: SERIF.family, fontWeight: SERIF.weight, fontSize: size }).width * 1.04);
  const total = widths.reduce((a, w) => a + w, 0) + gap * (words.length - 1);
  const cx = r.left + r.width / 2;
  const cy = r.top + r.height / 2 - size * 0.12;
  const x0 = cx - total / 2;
  const ends = widths.map((_, k) => x0 + widths.slice(0, k + 1).reduce((a, w) => a + w, 0) + gap * k);
  // the curve: from just before the first word to past the last, dipping under the line and rising at the end
  const yb = cy + size * 0.62;
  const ax = x0 - size * 0.4;
  const zx = Math.min(r.left + r.width - 24, x0 + total + size * 0.5);
  const d = `M ${ax} ${yb} C ${ax + (zx - ax) * 0.3} ${yb + size * 0.32} ${ax + (zx - ax) * 0.7} ${yb - size * 0.22} ${zx} ${yb - size * 0.08}`;
  const len = getLength(d);
  const tail = msFrames("trail_tail", p.fps);
  const reveal = words.map((_, k) => m.reveal_f[k] ?? m.start_f);
  // knots: the dot is at a word's end as that word appears; it starts at the curve's head and runs on to its end
  const knots: [number, number][] = [[m.start_f, 0]];
  reveal.forEach((f, k) => knots.push([f, Math.min(1, (ends[k] - ax) / (zx - ax))]));
  knots.push([reveal[reveal.length - 1] + tail, 1]);
  const fs: number[] = [];
  const us: number[] = [];
  for (const [f, u] of knots) {
    if (fs.length && f <= fs[fs.length - 1]) {
      us[us.length - 1] = Math.max(us[us.length - 1], u);
      continue;
    }
    fs.push(f);
    us.push(u);
  }
  const u = fs.length > 1 ? interpolate(frame, fs, us, clamp) : 1;
  const dot = getPointAtLength(d, u * len) ?? { x: ax, y: yb };
  const trail = evolvePath(u, d);
  const swell = interpolate(frame, [fs[fs.length - 1] - tail, fs[fs.length - 1]], [1, 1.6], { ...clamp, easing: easeOut });
  const key = m.color || m.accent;
  return (
    <div style={{ position: "absolute", left: 0, top: 0, width: p.width, height: p.height, opacity: fadeOut(frame, m.end_f, 10) }}>
      <svg style={{ position: "absolute", left: 0, top: 0 }} width={p.width} height={p.height}>
        <path d={d} fill="none" stroke={m.accent} strokeWidth={3} strokeLinecap="round" opacity={0.55}
          strokeDasharray={trail.strokeDasharray} strokeDashoffset={trail.strokeDashoffset} />
      </svg>
      {words.map((w, k) => {
        const v = interpolate(frame, [reveal[k], reveal[k] + 8], [0, 1], { ...clamp, easing: easeOut });
        return (
          <span key={k} style={{ position: "absolute", left: ends[k] - widths[k], top: cy - size * 0.6, width: widths[k], ...font, fontSize: size,
            lineHeight: 1.2, whiteSpace: "nowrap", color: k === words.length - 1 ? key : INK, textShadow: SHADOW, opacity: v,
            transform: `translateY(${(1 - v) * 14}px)`, filter: `blur(${(1 - v) * 6}px)` }}>{w}</span>
        );
      })}
      <div style={{ position: "absolute", left: dot.x - 10, top: dot.y - 10, width: 20, height: 20, borderRadius: 999, background: "#FFFFFF",
        boxShadow: `0 0 14px 5px ${m.accent}`, transform: `scale(${swell})`, opacity: interpolate(frame, [m.start_f, m.start_f + 3], [0, 1], clamp) }} />
    </div>
  );
};
