// quote_scene: the line set as a designed quote. A large serif opening mark in the accent, then the words said over the
// scene in an italic serif, each fading up from faint as it is said; the key words get a hand-drawn marker sweep
// (@remotion/rough-notation) as they are said. Pages of up to 12 words.
import React from "react";
import { Highlight } from "@remotion/rough-notation";
import { interpolate, useCurrentFrame, useVideoConfig } from "remotion";
import { Backdrop, COL, SERIF, SceneData, Stage, clamp, easeOut, hexA, pageAt, pages, palette } from "./common";

export const QuoteScene: React.FC<{ s: SceneData }> = ({ s }) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const pal = palette(s);
  // short pages in big type: a quote must read at a glance on a phone (the creative critic found 96-128 px too small)
  const ps = pages(s.words, 8, 44);
  const page = ps[pageAt(ps, frame)] ?? [];
  const chars = page.reduce((a, w) => a + w.text.length + 1, 0);
  const size = chars > 34 ? 124 : chars > 22 ? 142 : 160;
  const linesEst = Math.max(1, Math.ceil((chars * size * 0.42) / COL.w));
  const blockTop = Math.max(height * 0.26, height * 0.43 - (linesEst * size * 1.3) / 2);
  const mark = interpolate(frame, [0, Math.round(0.4 * fps)], [0, 1], { ...clamp, easing: easeOut });
  return (
    <>
      <Backdrop s={s} pal={pal} />
      <Stage>
        <div style={{ position: "absolute", left: COL.x - 10, top: blockTop - 250, fontFamily: SERIF, fontSize: 340, lineHeight: 1, color: pal.accent,
          opacity: mark, translate: `0px ${(1 - mark) * 40}px` }}>“</div>
        <div style={{ position: "absolute", left: COL.x, width: COL.w, top: blockTop, display: "flex", flexWrap: "wrap", gap: `${size * 0.18}px ${size * 0.26}px`,
          fontFamily: SERIF, fontStyle: "italic", fontSize: size, lineHeight: 1.12, color: pal.ink }}>
          {page.map((w, k) => {
            const on = interpolate(frame, [w.f - 2, w.f + Math.round(0.18 * fps)], [0.16, 1], { ...clamp, easing: easeOut });
            const sweep = interpolate(frame, [w.f, w.f + Math.round(0.35 * fps)], [0, 1], { ...clamp, easing: easeOut });
            return (
              <span key={`${w.f}-${k}`} style={{ opacity: on, display: "inline-block" }}>
                {w.key ? (
                  <Highlight progress={sweep} seed={s.index * 31 + k} color={s.style === "accent" ? "rgba(255,255,255,0.85)" : hexA(pal.light ? s.accent || pal.key : pal.key, 0.8)} iterations={1}
                    padding={{ left: 8, right: 8, top: 0, bottom: 0 }} style={{ display: "inline-block" }}>
                    <span style={{ color: sweep > 0.55 ? "#111111" : pal.ink }}>{w.text}</span>
                  </Highlight>
                ) : w.text}
              </span>
            );
          })}
        </div>
      </Stage>
    </>
  );
};
