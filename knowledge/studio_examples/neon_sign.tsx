// EXAMPLE (how the kit is used; not a layout to copy). Line: "The pursuit of pleasure is not the secret."
// Picture: a neon sign PLEASURE glowing on a dark stage. It flickers as the line approaches "not", dies on "not" (a red
// stroke cuts through it), and the serif answer rises underneath. Three states: lit · flicker · dead + answer.
import React from "react";
import { Camera, Draw, E, Glow, H, Kinetic, Layer, Particles, Shot, Spoken, W, fit, prog, tw, useExit, useScene, useSpringAt } from "@studio";

export default function Scene() {
  const { frame, look, at, dur } = useScene();
  const tNot = at("not");
  // state: the light. Full until 10 frames before "not", flickers, then dies over 6 frames
  const off = prog(frame, tNot, 6, E.in);
  const flicker = frame > tNot - 10 && frame < tNot ? (Math.sin(frame * 2.7) > 0.2 ? 1 : 0.35) : 1;
  const lit = (1 - off) * flicker;
  const exit = useExit();
  const size = fit("PLEASURE", 820, look.display, 400, 300);
  const top = H * 0.27;
  const answer = useSpringAt(tNot + 4, "heavy");
  return (
    <Shot bg="spot" push={0.06}>
      {/* the camera drifts across the sign and pushes through it on the way out */}
      <Camera ry={tw(frame, [0, dur], [-7, 5], E.inOut)} rx={3} zoom={1 + exit * 0.5}>
        <Layer z={-200}>
          <Glow x={W / 2} y={top + size / 2} r={620} opacity={0.55 * lit} />
        </Layer>
        <Layer z={0}>
          <div style={{ position: "absolute", left: 130, width: 820, top, textAlign: "center", fontFamily: look.display, fontSize: size, lineHeight: 1,
            color: lit > 0.5 ? "#FFF8D6" : "rgba(255,255,255,0.14)", textShadow: lit > 0.5 ? `0 0 24px ${look.accent}, 0 0 90px ${look.accent}` : "none",
            WebkitTextStroke: lit > 0.5 ? "0" : "2px rgba(255,255,255,0.25)" }}>PLEASURE</div>
          <Draw d={`M 150 ${top + size * 0.58} L 930 ${top + size * 0.46}`} at={tNot} dur={7} stroke={look.accent2} width={18} glow />
        </Layer>
        <Layer z={120}>
          <div style={{ position: "absolute", left: 130, width: 820, top: top + size + 70, opacity: Math.min(1, answer * 2), scale: String(0.8 + 0.2 * answer) }}>
            <Kinetic text="is not the secret" at={tNot + 4} stagger={3} effect="rise" style={{ fontFamily: look.serif, fontStyle: "italic", fontSize: 96, color: look.ink }} />
          </div>
        </Layer>
      </Camera>
      <Particles count={30} opacity={0.5 * lit} area={{ x: 100, y: H * 0.2, w: 880, h: 500 }} />
      <Spoken />
    </Shot>
  );
}
