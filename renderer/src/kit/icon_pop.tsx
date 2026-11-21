// icon_pop: an icon (Lucide / Phosphor line icon in white, or a Noto emoji; m.uri from the engine) pops on its word in a
// glass badge ringed in the accent, with an optional ≤ 3-word label beside it. Centred in the band, off the face.
import React from "react";
import { fitText } from "@remotion/layout-utils";
import { Img, spring, useCurrentFrame } from "remotion";
import { MotionEvent, OverlayProps } from "../types";
import { FONT, INK, SHADOW, boxAt, clearOfFace, fadeOut, px } from "./common";

export const IconPop: React.FC<{ m: MotionEvent; p: OverlayProps }> = ({ m, p }) => {
  const frame = useCurrentFrame();
  const b = boxAt(m, frame);
  if (!b || !m.uri) return null;
  const r = clearOfFace(px(b, p), p, m.start_f, 120);
  const badge = Math.min(r.height * 0.72, 170);
  const label = m.text.trim();
  const gap = badge * 0.22;
  const labelSize = label
    ? Math.max(28, Math.min(badge * 0.5, fitText({ text: label, withinWidth: r.width * 0.92 - badge - gap, fontFamily: FONT, fontWeight: 900 }).fontSize))
    : 0;
  const s = spring({ frame: frame - m.start_f, fps: p.fps, config: { damping: 9, stiffness: 210, mass: 0.7 } });
  const t = spring({ frame: frame - m.start_f - 4, fps: p.fps, config: { damping: 14, stiffness: 160 } });
  const bob = Math.sin((frame - m.start_f) / p.fps * Math.PI * 2 / 1.8) * 4;
  return (
    <div style={{ position: "absolute", left: r.left, top: r.top, width: r.width, height: r.height, display: "flex", alignItems: "center",
      justifyContent: "center", gap, opacity: fadeOut(frame, m.end_f) }}>
      <div style={{ width: badge, height: badge, borderRadius: 999, background: "rgba(10,10,12,0.72)", border: `4px solid ${m.accent}`,
        boxShadow: "0 8px 20px rgba(0,0,0,0.4)", display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0,
        transform: `translateY(${bob}px) scale(${0.2 + 0.8 * s}) rotate(${(1 - s) * -18}deg)`, opacity: Math.min(1, s * 2) }}>
        <Img src={m.uri} style={{ width: badge * 0.58, height: badge * 0.58 }} />
      </div>
      {label ? (
        <span style={{ fontFamily: FONT, fontWeight: 900, fontSize: labelSize, color: INK, textShadow: SHADOW, whiteSpace: "nowrap", lineHeight: 1,
          opacity: Math.min(1, t * 1.5), transform: `translateX(${(1 - t) * -24}px)` }}>{label.toUpperCase()}</span>
      ) : null}
    </div>
  );
};
