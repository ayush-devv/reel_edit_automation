// mark: a rough-notation stroke (highlight | strike | underline | circle | box) on its own text in the band, drawn on as
// its word is said (the joke word struck through, the answer circled). A mark on a kinetic_stack's word is drawn by that
// stack (the engine lowers it into the stack's marks), so it never reaches here.
import React from "react";
import { fitText } from "@remotion/layout-utils";
import { spring, useCurrentFrame } from "remotion";
import { MotionEvent, OverlayProps } from "../types";
import { FONT, INK, Notation, ROOMY, SHADOW, boxAt, clearOfFace, fadeOut, px, seedOf } from "./common";

export const Mark: React.FC<{ m: MotionEvent; p: OverlayProps }> = ({ m, p }) => {
  const frame = useCurrentFrame();
  const b = boxAt(m, frame);
  const text = m.text.trim().toUpperCase();
  if (!b || !text) return null;
  const r = clearOfFace(px(b, p), p, m.start_f, 110);
  // room for the stroke: a circle or box reaches past the words on every side
  const fit = fitText({ text, withinWidth: r.width * (ROOMY.has(m.mark) ? 0.62 : 0.8), fontFamily: FONT, fontWeight: 900, letterSpacing: "-1px" }).fontSize;
  const size = Math.max(28, Math.min(fit, r.height * 0.46, 130));
  const s = spring({ frame: frame - m.start_f, fps: p.fps, config: { damping: 13, stiffness: 200, mass: 0.8 } });
  return (
    <div style={{ position: "absolute", left: r.left, top: r.top, width: r.width, height: r.height, display: "flex", alignItems: "center",
      justifyContent: "center", opacity: fadeOut(frame, m.end_f) }}>
      <span style={{ fontFamily: FONT, fontWeight: 900, fontSize: size, letterSpacing: -1, color: INK, textShadow: SHADOW, lineHeight: 1.05,
        whiteSpace: "nowrap", opacity: Math.min(1, s * 1.6), transform: `scale(${0.85 + 0.15 * s})` }}>
        <Notation kind={m.mark} at={m.start_f} color={m.color || m.accent} seed={seedOf(m.id)} size={size}>{text}</Notation>
      </span>
    </div>
  );
};
