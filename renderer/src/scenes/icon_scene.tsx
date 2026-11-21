// icon_scene: 1–3 icons (Lucide / Phosphor line icons or Noto emoji, as data: URIs from the engine) each popping into a
// glass badge on the noun that brings it in (reveal frames), with a short label in the display face under them. The badges
// bob gently so the frame is never still; the words said sit underneath (SpokenLine).
import React from "react";
import { fitText } from "@remotion/layout-utils";
import { Img, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { Backdrop, COL, DISPLAY, SceneData, SceneProps, SpokenLine, Stage, hexA, palette } from "./common";

export const IconScene: React.FC<{ s: SceneData; p: SceneProps }> = ({ s, p }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const pal = palette(s);
  const uris = p.uris ?? [];
  const n = Math.max(1, s.items.length);
  const badge = n === 1 ? 380 : n === 2 ? 300 : 240;
  const gap = n === 1 ? 0 : (COL.w - n * badge) / (n - 1);
  const cy = height * 0.36;
  const label = s.text.trim().toUpperCase();
  const lastAt = s.reveal_f.length ? s.reveal_f[s.reveal_f.length - 1] : 0;
  const lsize = label ? Math.max(90, Math.min(190, fitText({ text: label, withinWidth: COL.w, fontFamily: DISPLAY, fontWeight: 400 }).fontSize)) : 0;
  // the label is the scene's headline: it lands just after the cut in, so the frame reads before the first noun is said
  const ls = spring({ frame: frame - 4, fps, config: { damping: 200 } });
  void lastAt;
  const total = n * badge + (n - 1) * gap;
  return (
    <>
      <Backdrop s={s} pal={pal} />
      <Stage>
        {s.items.map((_, i) => {
          const at = s.reveal_f[i] ?? 0;
          const sp = frame < at ? 0 : spring({ frame: frame - at, fps, config: { damping: 10, stiffness: 190, mass: 0.7 } });
          const bob = Math.sin(((frame - at) / fps) * Math.PI * 2 / 2.2 + i) * 8;
          const x = (width - total) / 2 + i * (badge + gap);
          if (sp === 0) {  // an icon not said yet: its slot waits as a faint ring, so the layout is balanced from the cut in
            return <div key={i} style={{ position: "absolute", left: x, top: cy - badge / 2, width: badge, height: badge, borderRadius: "50%",
              border: `4px dashed ${hexA(pal.light ? "#141414" : "#FFFFFF", 0.25)}` }} />;
          }
          return (
            <div key={i} style={{ position: "absolute", left: x, top: cy - badge / 2 + bob, width: badge, height: badge, borderRadius: "50%",
              // line icons come white (ink on light scenes): an accent scene gets dark glass so they read
              background: s.style === "light" ? "rgba(255,255,255,0.75)" : s.style === "accent" ? "rgba(12,13,17,0.88)" : hexA("#FFFFFF", 0.07),
              border: `6px solid ${s.style === "accent" ? "rgba(12,13,17,0.88)" : pal.accent}`,
              boxShadow: pal.light ? "0 18px 40px rgba(0,0,0,0.12)" : `0 0 60px ${hexA(pal.accent, 0.35)}`, display: "flex", alignItems: "center",
              justifyContent: "center", opacity: Math.min(1, sp * 2), scale: String(0.3 + 0.7 * sp), rotate: `${(1 - sp) * -20}deg` }}>
              {uris[i] ? <Img src={uris[i]} style={{ width: badge * 0.56, height: badge * 0.56 }} /> : null}
            </div>
          );
        })}
        {label ? (
          <div style={{ position: "absolute", left: COL.x, width: COL.w, top: cy + badge / 2 + 60, textAlign: "center", fontFamily: DISPLAY, fontSize: lsize,
            lineHeight: 1, color: pal.key, opacity: ls, translate: `0px ${(1 - ls) * 30}px`, letterSpacing: 1, whiteSpace: "nowrap" }}>{label}</div>
        ) : null}
        <SpokenLine s={s} pal={pal} />
      </Stage>
    </>
  );
};
