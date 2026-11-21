// type_scene: kinetic big type. The key words (the plan's `text`, said in the span; the engine marks them) fill the frame in
// the display face, one per line, stacked: each is drawn as a faint outline from the cut in and fills with colour, landing
// with weight, on the frame it is said, then stays for the rest of the scene. The last key word takes the key colour. The
// whole line said sits underneath, built word by word (SpokenLine), so nothing said is lost.
import React from "react";
import { fitText } from "@remotion/layout-utils";
import { spring, useCurrentFrame, useVideoConfig } from "remotion";
import { Backdrop, COL, DISPLAY, SceneData, SpokenLine, Stage, clean, hexA, palette } from "./common";

export const TypeScene: React.FC<{ s: SceneData }> = ({ s }) => {
  const frame = useCurrentFrame();
  const { fps, height } = useVideoConfig();
  const pal = palette(s);
  let keys = s.words.filter((w) => w.key);
  if (!keys.length) keys = s.words.slice(0, 1);  // no key word matched: the first word said carries the scene
  const texts = keys.map((w) => clean(w.text).toUpperCase());
  const sizes = texts.map((t) => Math.max(140, Math.min(keys.length > 2 ? 230 : 300, fitText({ text: t, withinWidth: COL.w, fontFamily: DISPLAY, fontWeight: 400 }).fontSize)));
  const block = sizes.reduce((a, z) => a + z * 1.0, 0);
  const top = Math.max(260, height * 0.4 - block / 2);
  let y = top;
  return (
    <>
      <Backdrop s={s} pal={pal} />
      <Stage>
        {keys.map((w, k) => {
          const size = sizes[k];
          const at = w.f;
          const sp = frame < at ? 0 : spring({ frame: frame - at, fps, config: { damping: 12, stiffness: 200, mass: 0.8 } });
          const colour = k === keys.length - 1 ? pal.key : pal.ink;
          const row = (
            <div key={k} style={{ position: "absolute", left: COL.x, width: COL.w, top: y, height: size, display: "flex", alignItems: "center",
              justifyContent: "center" }}>
              {/* the outline waits in place from the cut in: the frame is designed before the word is said */}
              <span style={{ position: "absolute", fontFamily: DISPLAY, fontSize: size, lineHeight: 1, color: "transparent", letterSpacing: 2,
                WebkitTextStroke: `4px ${hexA(pal.light ? "#141414" : "#FFFFFF", 0.42)}`, opacity: 1 - sp }}>{texts[k]}</span>
              <span style={{ position: "absolute", fontFamily: DISPLAY, fontSize: size, lineHeight: 1, color: colour, letterSpacing: 2,
                opacity: Math.min(1, sp * 1.8), scale: String(1.18 - 0.18 * sp), translate: `0px ${(1 - sp) * -30}px`,
                textShadow: pal.light ? "none" : "0 10px 40px rgba(0,0,0,0.45)" }}>{texts[k]}</span>
            </div>
          );
          y += size * 1.0;
          return row;
        })}
        <SpokenLine s={s} pal={pal} />
      </Stage>
    </>
  );
};
