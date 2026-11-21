// burst: `count` particles (the icon or emoji in m.uri, else accent stars and dots) fly out from the band's centre and lock
// into a ring over KIT.timing_ms.burst_fly, with real motion blur on the flight (@remotion/motion-blur
// HtmlInCanvasMotionBlur, sized to the band; where HTML-in-canvas is unavailable it draws without blur). An optional centre
// word (≤ 2) slams in. Particle angles come from the element's id: no randomness between renders.
import React from "react";
import { fitText } from "@remotion/layout-utils";
import { HtmlInCanvasMotionBlur } from "@remotion/motion-blur";
import { Star } from "@remotion/shapes";
import { Img, interpolate, spring, useCurrentFrame } from "remotion";
import { MotionEvent, OverlayProps } from "../types";
import { FONT, Slam, boxAt, clamp, clearOfFace, fadeOut, px, seedOf } from "./common";
import { msFrames } from "./cues";

const SPIN = 0.35; // rad per second once locked

const Particles: React.FC<{ m: MotionEvent; p: OverlayProps; w: number; h: number; pr: number }> = ({ m, p, w, h, pr }) => {
  const frame = useCurrentFrame();
  const t = frame - m.start_f;
  const n = Math.max(3, m.count);
  const fly = msFrames("burst_fly", p.fps);
  const ry = h / 2 - pr - 14;
  const rx = Math.min(w / 2 - pr - 14, ry * 2.4);  // a ring, not a line across the band
  const phase = (seedOf(m.id) % 360) * (Math.PI / 180);
  const go = interpolate(t, [0, fly], [0, 1], { ...clamp, easing: (x) => 1 - Math.pow(1 - x, 3) });
  const settle = spring({ frame: t - fly + 2, fps: p.fps, config: { damping: 10, stiffness: 240, mass: 0.6 } });
  const spin = SPIN * Math.max(0, t - fly) / p.fps;
  return (
    <div style={{ position: "absolute", left: 0, top: 0, width: w, height: h }}>
      {Array.from({ length: n }, (_, k) => {
        const th = phase + (2 * Math.PI * k) / n + spin;
        const reach = go * (0.94 + 0.06 * settle);
        const x = w / 2 + Math.cos(th) * rx * reach;
        const y = h / 2 + Math.sin(th) * ry * reach;
        const s = (0.35 + 0.65 * go) * (k % 2 ? 0.8 : 1);
        const d = pr * 2 * s;
        const style: React.CSSProperties = { position: "absolute", left: x - d / 2, top: y - d / 2, width: d, height: d, opacity: Math.min(1, t / 2 + 0.3) };
        if (m.uri) return <Img key={k} src={m.uri} style={style} />;
        return k % 2 ? (
          <div key={k} style={{ ...style, borderRadius: 999, background: m.accent, transform: "scale(0.55)" }} />
        ) : (
          <div key={k} style={{ ...style, transform: `rotate(${(th * 180) / Math.PI}deg)` }}>
            <Star points={5} innerRadius={d * 0.22} outerRadius={d * 0.5} cornerRadius={d * 0.05} edgeRoundness={null} fill={m.accent} />
          </div>
        );
      })}
    </div>
  );
};

export const Burst: React.FC<{ m: MotionEvent; p: OverlayProps }> = ({ m, p }) => {
  const frame = useCurrentFrame();
  const b = boxAt(m, frame);
  if (!b) return null;
  const r = clearOfFace(px(b, p), p, m.start_f, 150);
  const pr = Math.min(34, Math.max(14, r.height * 0.12));
  const text = m.text.trim().toUpperCase();
  const size = text ? Math.max(26, Math.min(fitText({ text, withinWidth: r.width * 0.42, fontFamily: FONT, fontWeight: 900 }).fontSize, r.height * 0.34, 110)) : 0;
  const w = Math.round(r.width);
  const h = Math.round(r.height);
  return (
    <div style={{ position: "absolute", left: r.left, top: r.top, width: w, height: h, opacity: fadeOut(frame, m.end_f, 10) }}>
      <HtmlInCanvasMotionBlur width={w} height={h} samples={8} shutterAngle={200}>
        <Particles m={m} p={p} w={w} h={h} pr={pr} />
      </HtmlInCanvasMotionBlur>
      {text ? (
        <div style={{ position: "absolute", left: 0, top: 0, width: w, height: h, display: "flex", alignItems: "center", justifyContent: "center" }}>
          <Slam at={m.start_f} size={size} rise={Math.min(24, h * 0.08)} color={m.color || m.accent}>{text}</Slam>
        </div>
      ) : null}
    </div>
  );
};
