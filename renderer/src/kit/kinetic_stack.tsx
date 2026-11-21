// kinetic_stack: 1–4 words built word by word in the element's band (each lands on its reveal frame), auto-fitted to the
// band with @remotion/layout-utils fitText; the last word carries the colour of the element's role. A `mark` on one of its
// words (m.marks, lowered by the engine) draws on that word with rough-notation as the word is said.
import React from "react";
import { fitText } from "@remotion/layout-utils";
import { useCurrentFrame } from "remotion";
import { MotionEvent, OverlayProps } from "../types";
import { boxAt, clearOfFace, FONT, INK, Notation, ROOMY, Slam, fadeOut, px, seedOf } from "./common";

const GAP_EM = 0.24;

export const KineticStack: React.FC<{ m: MotionEvent; p: OverlayProps }> = ({ m, p }) => {
  const frame = useCurrentFrame();
  const b = boxAt(m, frame);
  const words = m.text.split(/\s+/).filter(Boolean).map((w) => w.toUpperCase());
  if (!b || !words.length) return null;
  const r = clearOfFace(px(b, p), p, m.start_f, 110);  // never on the speaker's face: the free strip of the band
  // room for the spring's overshoot (scale ≤ ~1.05) and the shadow inside the band
  const roomy = (m.marks ?? []).some((x) => ROOMY.has(x.mark));  // a circle or box reaches past its word: a narrower line
  const fit = fitText({ text: words.join(" "), withinWidth: r.width * (roomy ? 0.62 : 0.86), fontFamily: FONT, fontWeight: 900, letterSpacing: "-2px" }).fontSize;
  // the hook and payoff lines (m.hero) get the reel's biggest type; a short band never shrinks a stack below a caption's
  // size (Overlay.tsx: 66–88 px): only the line's width may (it must fit the frame)
  const size = Math.max(24, Math.min(fit, m.hero ? Math.max(112, Math.min(r.height * 0.62, 190)) : Math.max(88, Math.min(r.height * 0.58, 150))));
  const rise = Math.max(0, Math.min(40, (r.height - size) / 2 - 12));
  const key = m.color || m.accent;
  return (
    <div style={{ position: "absolute", left: r.left, top: r.top, width: r.width, height: r.height, display: "flex", alignItems: "center",
      justifyContent: "center", opacity: fadeOut(frame, m.end_f) }}>
      <div style={{ display: "flex", gap: size * GAP_EM, whiteSpace: "nowrap", alignItems: "baseline" }}>
        {words.map((w, k) => {
          const mk = (m.marks ?? []).find((x) => x.word === k);
          return (
            <Slam key={k} at={m.reveal_f[k] ?? m.start_f} size={size} rise={rise} color={k === words.length - 1 ? key : INK}>
              {mk ? <Notation kind={mk.mark} at={mk.at_f} color={mk.color || m.accent} seed={seedOf(mk.id)} size={size}>{w}</Notation> : w}
            </Slam>
          );
        })}
      </div>
    </div>
  );
};
