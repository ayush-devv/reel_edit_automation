// list_scene: a numbered list that builds as each point is said. An optional title on top; each point slides in on its
// reveal frame (the word where it is said) with a number badge in the accent; the point being talked about stays bright,
// the earlier ones step back. The words said sit underneath (SpokenLine).
import React from "react";
import { fitText } from "@remotion/layout-utils";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { Backdrop, COL, DISPLAY, SANS, SceneData, SpokenLine, Stage, clamp, easeOut, palette } from "./common";

export const ListScene: React.FC<{ s: SceneData }> = ({ s }) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const pal = palette(s);
  const n = s.items.length;
  const rowH = n <= 3 ? 205 : n === 4 ? 170 : 145;
  const title = s.text.trim();
  const titleSize = title ? Math.max(56, Math.min(92, fitText({ text: title.toUpperCase(), withinWidth: COL.w, fontFamily: DISPLAY, fontWeight: 400 }).fontSize)) : 0;
  const top = height * 0.18 + (title ? titleSize * 1.4 : 40);
  const active = s.reveal_f.reduce((a, r, i) => (frame >= r ? i : a), -1);
  const t = interpolate(frame, [0, Math.max(1, Math.round(0.3 * fps))], [0, 1], { ...clamp, easing: easeOut });
  return (
    <>
      <Backdrop s={s} pal={pal} />
      <Stage>
        {title ? (
          <div style={{ position: "absolute", left: COL.x, width: COL.w, top: height * 0.18, fontFamily: DISPLAY, fontSize: titleSize, color: pal.muted,
            textTransform: "uppercase", letterSpacing: 2, opacity: t, translate: `0px ${(1 - t) * 20}px` }}>{title}</div>
        ) : null}
        {s.items.map((label, i) => {
          const at = s.reveal_f[i] ?? 0;
          const sp = frame < at ? 0 : spring({ frame: frame - at, fps, config: { damping: 16, stiffness: 170, mass: 0.8 } });
          const size = Math.max(64, Math.min(104, fitText({ text: label, withinWidth: COL.w - rowH - 40, fontFamily: SANS, fontWeight: 900 }).fontSize));
          const dim = i < active ? 0.5 : 1;
          // a point not said yet waits as a faint row (its number and label at low opacity): the list's shape reads from the
          // cut in, and each point lights up and slides home as it is said
          const ghost = 0.18;
          return (
            <div key={i} style={{ position: "absolute", left: COL.x, width: COL.w, top: top + i * rowH, height: rowH - 22, display: "flex", alignItems: "center",
              gap: 30, opacity: (ghost + (1 - ghost) * Math.min(1, sp * 1.6)) * dim, translate: `${(1 - sp) * -60}px 0px` }}>
              <div style={{ width: rowH - 30, height: rowH - 30, borderRadius: 26, background: i === active ? pal.accent : "transparent",
                border: `5px solid ${pal.accent}`, display: "flex", alignItems: "center", justifyContent: "center", flexShrink: 0,
                fontFamily: DISPLAY, fontSize: (rowH - 30) * 0.62, color: i === active ? (pal.light ? "#FFFFFF" : "#111111") : pal.accent }}>{i + 1}</div>
              <div style={{ fontFamily: SANS, fontWeight: 900, fontSize: size, color: i === active ? pal.ink : pal.muted, whiteSpace: "nowrap",
                letterSpacing: -1 }}>{label}</div>
            </div>
          );
        })}
        <SpokenLine s={s} pal={pal} />
      </Stage>
    </>
  );
};
