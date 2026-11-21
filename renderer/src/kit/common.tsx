// Shared pieces of the motion kit (engine reel.motion). Timing comes from the MotionEvent; only animation lengths live here.
import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { MotionBox, MotionEvent, OverlayProps } from "../types";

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

/** The part of a band clear of the speaker's face on screen at frame f (props.faces): the larger free strip above or
 *  below the face when the face reaches into the band and that strip is at least `minH` tall; else the whole band. The
 *  result always lies inside the band, so the engine's boxes (QA masks) still bound what is drawn. */
export function clearOfFace(r: Rect, p: OverlayProps, f: number, minH: number): Rect {
  const span = p.faces.find((s) => f >= s.start_f && f < s.end_f);
  const boxes = span ? (span.boxes ?? (span.box ? [span.box] : [])) : [];
  let top = r.top;
  let bottom = r.top + r.height;
  for (const b of boxes) {
    const fy0 = b.y * p.height - 16;
    const fy1 = (b.y + b.h) * p.height + 16;
    if (fy1 <= top || fy0 >= bottom) continue;
    const above = fy0 - top;
    const below = bottom - fy1;
    if (Math.max(above, below) < minH) return r;
    if (below >= above) top = fy1;
    else bottom = fy0;
  }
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
