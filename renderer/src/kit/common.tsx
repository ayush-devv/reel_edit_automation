// Shared pieces of the motion kit (engine reel.motion). Timing comes from the MotionEvent; only animation lengths live here.
import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { Box, Circle, Highlight, StrikeThrough, Underline } from "@remotion/rough-notation";
import { MotionBox, MotionEvent, OverlayProps } from "../types";
import { msFrames } from "./cues";

export const INK = "#FFFFFF";
export const FONT = "Inter";
export const SHADOW = "0 6px 24px rgba(0,0,0,0.55)";
export const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
export const easeOut = Easing.bezier(0.22, 1, 0.36, 1);

/** reel.motion.DOCK_US: a tile's flight into the tracker (compile sizes the flight box with the same length). */
export const dockFrames = (fps: number) => Math.ceil(0.4 * fps);

/** keyword_swap faces → bundled families (index.ts imports them; OFL-1.1, assets/licenses/registry.yaml). */
export const FACES: Record<string, { family: string; weight: number; style?: "italic" }> = {
  script: { family: "Caveat", weight: 700 },
  serif: { family: "Instrument Serif", weight: 400, style: "italic" },
  condensed: { family: "Bebas Neue", weight: 400 },
  display: { family: "Anton", weight: 400 },
};

/** A motion box in output px. */
export type Rect = { left: number; top: number; width: number; height: number };
export const px = (b: MotionBox, p: OverlayProps): Rect => ({ left: b.x * p.width, top: b.y * p.height, width: b.w * p.width, height: b.h * p.height });

/** The box live at frame f (the first one whose window holds it), else the event's first box. */
export function boxAt(m: MotionEvent, f: number): MotionBox | undefined {
  return m.boxes.find((b) => f >= b.start_f && f < b.end_f) ?? m.boxes[0];
}

/** reel.motion.HEAD_*: the speaker's head around the detected face (hair and scalp above, chin and beard below). */
export const HEAD = { up: 0.65, down: 0.4, margin: 24 };

/** The part of a band clear of the speaker's head on screen at frame f (props.faces): the larger free strip above or
 *  below the head when the head reaches into the band. The engine (reel.motion.keep_out) already moved boxes off the
 *  head, so this only trims a box the engine could not clear; the result always lies inside the band (the QA box). A
 *  strip under `minH` is still used: small type beats type on a face. */
export function clearOfFace(r: Rect, p: OverlayProps, f: number, minH: number): Rect {
  const span = p.faces.find((s) => f >= s.start_f && f < s.end_f);
  const boxes = span ? (span.boxes ?? (span.box ? [span.box] : [])) : [];
  let top = r.top;
  let bottom = r.top + r.height;
  for (const b of boxes) {
    const fy0 = (b.y - HEAD.up * b.h) * p.height - HEAD.margin;
    const fy1 = (b.y + b.h * (1 + HEAD.down)) * p.height + HEAD.margin;
    if (fy1 <= top || fy0 >= bottom) continue;
    const above = fy0 - top;
    const below = bottom - fy1;
    if (Math.max(above, below) <= 0) return r;  // the head fills the band: nowhere else to go inside it
    if (below >= above) top = fy1;
    else bottom = fy0;
  }
  void minH;
  return { left: r.left, width: r.width, top, height: bottom - top };
}

export function fadeOut(frame: number, out: number, len = 8): number {
  return interpolate(frame, [out - len, out], [1, 0], clamp);
}

export function luminance(hex: string): number {
  const h = hex.replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}
export const inkOn = (bg: string) => (luminance(bg) > 0.55 ? "#111111" : "#FFFFFF");

/** A stable seed from an element id (rough strokes and drift look the same in every render, partial or full). */
export function seedOf(id: string): number {
  let h = 2166136261;
  for (let i = 0; i < id.length; i++) h = Math.imul(h ^ id.charCodeAt(i), 16777619);
  return (h >>> 0) % 100000;
}

/** A rough-notation stroke (reel.motion.MARKS) around `children`, drawn on over KIT.timing_ms.mark_draw from `at`.
 *  Paddings stay small: the stroke must stay inside the element's band (the QA box). A circle reaches about a third of the
 *  word's width past each side (ROOMY: callers leave that room). */
export const ROOMY = new Set(["circle", "box"]);
export const Notation: React.FC<{ kind: string; at: number; color: string; seed: number; size: number; children: React.ReactNode }> = (
  { kind, at, color, seed, size, children }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const progress = interpolate(frame, [at, at + msFrames("mark_draw", fps)], [0, 1], { ...clamp, easing: easeOut });
  const stroke = Math.max(4, Math.round(size * 0.07));
  const pad = Math.round(size * 0.12);
  const common = { progress, seed, color, style: { display: "inline-block" } };
  if (kind === "highlight") {
    return <Highlight {...common} color={hexA(color, 0.85)} padding={{ left: pad, right: pad, top: 0, bottom: 0 }} iterations={1}>
      <span style={{ color: progress > 0.6 ? inkOn(color) : undefined }}>{children}</span></Highlight>;
  }
  if (kind === "strike") return <StrikeThrough {...common} strokeWidth={stroke} iterations={2}>{children}</StrikeThrough>;
  if (kind === "underline") return <Underline {...common} strokeWidth={stroke} iterations={2} padding={{ top: Math.round(size * 0.02) }}>{children}</Underline>;
  if (kind === "circle") return <Circle {...common} strokeWidth={stroke} iterations={1} padding={{ left: pad / 2, right: pad / 2, top: pad / 2, bottom: pad / 2 }}>{children}</Circle>;
  if (kind === "box") return <Box {...common} strokeWidth={stroke} iterations={1} padding={{ left: pad, right: pad, top: pad, bottom: pad }}>{children}</Box>;
  return <>{children}</>;
};

export function hexA(hex: string, a: number): string {
  const h = hex.replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  return `rgba(${r},${g},${b},${a})`;
}

/** A word that drops in with weight (BeatMotion's Slam): scale overshoot + rise, no blur. Rises at most `rise` px. */
export const Slam: React.FC<{ at: number; children: React.ReactNode; color?: string; size: number; rise?: number; style?: React.CSSProperties }> = (
  { at, children, color = INK, size, rise = 40, style }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  // before its frame the word keeps its place, invisible: the line never re-centres as words land
  const s = frame < at ? 0 : spring({ frame: frame - at, fps, config: { damping: 11, stiffness: 220, mass: 0.8 } });
  return (
    <span style={{ display: "inline-block", fontFamily: FONT, fontWeight: 900, fontSize: size, letterSpacing: -2, color, textShadow: SHADOW,
      lineHeight: 1, transform: `translateY(${(1 - s) * rise}px) scale(${0.6 + 0.4 * s})`, opacity: Math.min(1, s * 1.6), ...style }}>{children}</span>
  );
};
