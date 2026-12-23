// EXAMPLE (how the kit is used; not a layout to copy). Line: "The three macronutrients of happiness are enjoyment,
// satisfaction and meaning."
// Picture: a food packet's nutrition-facts label, titled HAPPINESS, tilted in 3D on a dark stage. Its three rows are empty
// when the scene cuts in; each fills (name rises, bar grows, percentage counts) on the word that says it. Three states:
// empty label swinging in · rows filling one by one · the full label, camera pushing through it.
import React from "react";
import { Camera, Counter, E, Glow, H, Kinetic, Layer, Particles, Shot, W, hexA, prog, tw, useExit, useScene, useSpringAt } from "@studio";

const ROWS = [{ word: "enjoyment", label: "ENJOYMENT" }, { word: "satisfaction", label: "SATISFACTION" }, { word: "meaning", label: "MEANING" }];

export default function Scene() {
  const { frame, look, at, dur } = useScene();
  const exit = useExit(8);
  const arrive = useSpringAt(0, "heavy");
  const paper = "#F4EFE4";
  const ink = "#15130F";
  const card = { x: 150, y: 330, w: 780, h: 1010 };
  // the frame each row fills on: the word that says it (hooks stay out of the map below: prog() is a plain function)
  const ts = ROWS.map((r, i) => at(r.word, 0, Math.round(dur * (0.35 + 0.2 * i))));
  return (
    <Shot bg="spot" push={0.05}>
      {/* the label swings in from a tilt and keeps turning slowly; the exit pushes the camera into it */}
      <Camera ry={tw(frame, [0, dur], [14, -6], E.inOut) + (1 - arrive) * 24} rx={6 - 4 * arrive} zoom={0.86 + 0.14 * arrive + exit * 0.6} y={(1 - arrive) * 160}>
        <Layer z={-260}>
          <Glow x={W / 2} y={H * 0.42} r={700} opacity={0.35} />
        </Layer>
        <Layer z={0}>
          <div style={{ position: "absolute", left: card.x, top: card.y, width: card.w, height: card.h, background: paper, borderRadius: 28,
            boxShadow: `0 60px 140px rgba(0,0,0,0.6), 0 0 0 10px ${paper}, 0 0 0 14px ${ink}`, padding: "44px 52px", boxSizing: "border-box", color: ink }}>
            <div style={{ fontFamily: look.body, fontWeight: 600, fontSize: 34, letterSpacing: "0.22em", opacity: 0.6 }}>DAILY FACTS</div>
            <div style={{ fontFamily: look.display, fontSize: 150, lineHeight: 1, marginTop: 6 }}>HAPPINESS</div>
            <div style={{ height: 16, background: ink, marginTop: 18 }} />
            {ROWS.map((r, i) => {
              const p = prog(frame, ts[i], 16, E.out);
              return (
                <div key={r.word} style={{ marginTop: 44, opacity: 0.22 + 0.78 * p }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
                    <Kinetic text={r.label} at={ts[i]} effect="rise" align="left" style={{ fontFamily: look.body, fontWeight: 800, fontSize: 62, color: ink }} />
                    <Counter to={100} start={ts[i]} land={ts[i] + 16} suffix="%" style={{ fontFamily: look.body, fontWeight: 800, fontSize: 54, color: ink, opacity: p }} />
                  </div>
                  <div style={{ height: 30, marginTop: 14, borderRadius: 15, background: hexA(ink, 0.1), overflow: "hidden" }}>
                    <div style={{ height: "100%", width: `${p * 100}%`, borderRadius: 15, background: i === 2 ? look.accent2 : ink }} />
                  </div>
                  <div style={{ height: 3, background: hexA(ink, 0.25), marginTop: 36 }} />
                </div>
              );
            })}
          </div>
        </Layer>
        <Layer z={160}>
          {/* a stamp lands on the last word: the near layer, so it parallaxes over the label */}
          <div style={{ position: "absolute", left: 610, top: 1210, padding: "14px 30px", border: `8px solid ${look.accent2}`, borderRadius: 18, rotate: "-9deg",
            fontFamily: look.display, fontSize: 76, color: look.accent2, opacity: prog(frame, ts[2] + 8, 4), scale: String(2.2 - 1.2 * prog(frame, ts[2] + 8, 7, E.expo)) }}>
            3 OF 3
          </div>
        </Layer>
      </Camera>
      <Particles count={24} opacity={0.4} area={{ x: 60, y: 260, w: 960, h: 1100 }} />
    </Shot>
  );
}
