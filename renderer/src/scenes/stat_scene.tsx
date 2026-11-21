// stat_scene: a spoken number. A ring draws on while the number counts up and lands exactly on the frame the speaker says it
// (count_f, from the engine), then pulses once; the words around {n} in the plan's text sit under the number. The words
// said sit underneath (SpokenLine).
import React from "react";
import { fitText } from "@remotion/layout-utils";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { Backdrop, COL, DISPLAY, SANS, SceneData, SpokenLine, Stage, clamp, easeOut, hexA, palette } from "./common";

function fmt(v: number, target: number): string {
  const dec = Number.isInteger(target) ? 0 : 1;
  return v.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
}

export const StatScene: React.FC<{ s: SceneData }> = ({ s }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const pal = palette(s);
  const start = Math.round(0.15 * fps);
  const land = Math.max(start + 6, s.count_f || Math.round(1.2 * fps));
  const prog = interpolate(frame, [start, land], [0, 1], { ...clamp, easing: easeOut });
  const value = frame >= land ? s.value : s.value * prog;
  const [pre, post] = (s.text.includes("{n}") ? s.text.split("{n}") : ["", s.text]).map((x) => x.trim());
  const num = `${pre && pre.length <= 2 ? pre : ""}${fmt(value, s.value)}${post && post.length <= 2 ? post : ""}`;
  const caption = [pre.length > 2 ? pre : "", post.length > 2 ? post : ""].filter(Boolean).join(" … ");
  const R = 330;
  const cx = width / 2;
  const cy = height * 0.37;
  const circ = 2 * Math.PI * R;
  const pulse = frame < land ? 0 : spring({ frame: frame - land, fps, config: { damping: 9, stiffness: 160 } });
  const pop = 1 + 0.08 * Math.sin(Math.min(1, pulse) * Math.PI);
  const nsize = Math.min(260, fitText({ text: `${pre && pre.length <= 2 ? pre : ""}${fmt(s.value, s.value)}${post && post.length <= 2 ? post : ""}`,
    withinWidth: R * 1.6, fontFamily: DISPLAY, fontWeight: 400 }).fontSize);
  return (
    <>
      <Backdrop s={s} pal={pal} />
      <Stage>
        <svg width={width} height={height} style={{ position: "absolute", left: 0, top: 0 }}>
          <circle cx={cx} cy={cy} r={R} fill="none" stroke={hexA(pal.light ? "#000000" : "#FFFFFF", 0.1)} strokeWidth={26} />
          <circle cx={cx} cy={cy} r={R} fill="none" stroke={pal.accent} strokeWidth={26} strokeLinecap="round"
            strokeDasharray={circ} strokeDashoffset={circ * (1 - prog)} transform={`rotate(-90 ${cx} ${cy})`} />
        </svg>
        <div style={{ position: "absolute", left: cx - R, width: R * 2, top: cy - nsize * 0.58, textAlign: "center", fontFamily: DISPLAY, fontSize: nsize,
          lineHeight: 1.1, color: pal.key, scale: String(pop), fontVariantNumeric: "tabular-nums" }}>{num}</div>
        {caption ? (
          <div style={{ position: "absolute", left: COL.x, width: COL.w, top: cy + R + 50, textAlign: "center", fontFamily: SANS, fontWeight: 900,
            fontSize: Math.max(60, Math.min(96, fitText({ text: caption, withinWidth: COL.w, fontFamily: SANS, fontWeight: 900 }).fontSize)),
            color: pal.ink, opacity: interpolate(frame, [land - 4, land + 6], [0, 1], clamp) }}>{caption}</div>
        ) : null}
        <SpokenLine s={s} pal={pal} />
      </Stage>
    </>
  );
};
