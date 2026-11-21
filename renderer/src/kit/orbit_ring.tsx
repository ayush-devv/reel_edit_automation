// orbit_ring: a thin accent ring draws on (KIT.timing_ms.ring_draw) and icons (m.uris, from `items`) or dots fly out onto it
// and orbit, the front of the ring a little larger. Style "": around a centre word in the band. Style "face": around the
// speaker's face box (props.faces at the element's start), inside the face zone the engine gave as the element's box.
import React from "react";
import { fitText, measureText } from "@remotion/layout-utils";
import { evolvePath } from "@remotion/paths";
import { makeEllipse } from "@remotion/shapes";
import { Img, interpolate, spring, useCurrentFrame } from "remotion";
import { MotionEvent, OverlayProps } from "../types";
import { FONT, INK, SHADOW, boxAt, clamp, clearOfFace, easeOut, fadeOut, px, Rect } from "./common";
import { msFrames } from "./cues";

const OMEGA = 0.55; // rad per second

function faceRing(m: MotionEvent, p: OverlayProps, z: Rect, iconR: number) {
  const span = p.faces.find((s) => m.start_f >= s.start_f && m.start_f < s.end_f);
  const f = span ? (span.box ?? span.boxes?.[0] ?? null) : null;
  let cx = z.left + z.width / 2;
  let cy = z.top + z.height / 2;
  let rx = z.width * 0.3;
  let ry = z.height * 0.32;
  if (f) {
    cx = Math.min(Math.max((f.x + f.w / 2) * p.width, z.left + z.width * 0.25), z.left + z.width * 0.75);
    cy = Math.min(Math.max((f.y + f.h / 2) * p.height, z.top + z.height * 0.3), z.top + z.height * 0.7);
    rx = (f.w * p.width) / 2 * 1.45;
    ry = (f.h * p.height) / 2 * 1.45;
  }
  const room = 10 + iconR;
  rx = Math.max(60, Math.min(rx, cx - z.left - room, z.left + z.width - cx - room));
  ry = Math.max(60, Math.min(ry, cy - z.top - room, z.top + z.height - cy - room));
  return { cx, cy, rx, ry };
}

export const OrbitRing: React.FC<{ m: MotionEvent; p: OverlayProps }> = ({ m, p }) => {
  const frame = useCurrentFrame();
  const b = boxAt(m, frame);
  if (!b) return null;
  const face = m.style === "face";
  const z = face ? px(b, p) : clearOfFace(px(b, p), p, m.start_f, 150);
  const iconR = Math.min(44, Math.max(18, z.height * (face ? 0.06 : 0.15)));
  const text = face ? "" : m.text.trim().toUpperCase();
  let size = 0;
  let ring: { cx: number; cy: number; rx: number; ry: number };
  if (face) {
    ring = faceRing(m, p, z, iconR);
  } else {
    size = text ? Math.max(26, Math.min(fitText({ text, withinWidth: z.width * 0.5, fontFamily: FONT, fontWeight: 900 }).fontSize, z.height * 0.3, 104)) : 0;
    const tw = text ? measureText({ text, fontFamily: FONT, fontWeight: 900, fontSize: size }).width : 0;
    const cx = z.left + z.width / 2;
    const cy = z.top + z.height / 2;
    ring = { cx, cy, rx: Math.min(z.width / 2 - iconR - 10, Math.max(150, tw / 2 + 80)), ry: Math.max(40, z.height / 2 - iconR - 10) };
  }
  const draw = msFrames("ring_draw", p.fps);
  const t = frame - m.start_f;
  const on = interpolate(t, [0, draw], [0, 1], { ...clamp, easing: easeOut });
  const out = fadeOut(frame, m.end_f, 10);
  const shape = makeEllipse({ rx: ring.rx, ry: ring.ry });
  const dash = evolvePath(on, shape.path);
  const n = (m.uris ?? []).length || m.count || 3;
  const sw = 4;
  return (
    <div style={{ position: "absolute", left: 0, top: 0, width: p.width, height: p.height, opacity: out }}>
      <svg style={{ position: "absolute", left: ring.cx - ring.rx - sw, top: ring.cy - ring.ry - sw, overflow: "visible" }}
        width={shape.width + 2 * sw} height={shape.height + 2 * sw}>
        <path d={shape.path} transform={`translate(${sw} ${sw})`} fill="none" stroke={m.accent} strokeWidth={sw} strokeLinecap="round"
          strokeDasharray={dash.strokeDasharray} strokeDashoffset={dash.strokeDashoffset} opacity={0.9} />
      </svg>
      {text ? (
        <div style={{ position: "absolute", left: ring.cx - ring.rx, width: ring.rx * 2, top: ring.cy - size * 0.6, height: size * 1.2, display: "flex",
          alignItems: "center", justifyContent: "center", fontFamily: FONT, fontWeight: 900, fontSize: size, lineHeight: 1, color: INK, textShadow: SHADOW,
          whiteSpace: "nowrap", opacity: on, transform: `scale(${0.85 + 0.15 * on})` }}>{text}</div>
      ) : null}
      {Array.from({ length: n }, (_, k) => {
        const fly = spring({ frame: t - k * 2, fps: p.fps, config: { damping: 12, stiffness: 150, mass: 0.8 } });
        const th = -Math.PI / 2 + (2 * Math.PI * k) / n + OMEGA * (t / p.fps);
        const x = ring.cx + Math.cos(th) * ring.rx * fly;
        const y = ring.cy + Math.sin(th) * ring.ry * fly;
        const depth = 0.85 + 0.15 * Math.sin(th);
        const uri = m.uris?.[k];
        const d = iconR * 2 * depth;
        return uri ? (
          <div key={k} style={{ position: "absolute", left: x - d / 2, top: y - d / 2, width: d, height: d, borderRadius: 999, background: "rgba(10,10,12,0.72)",
            border: `3px solid ${m.accent}`, display: "flex", alignItems: "center", justifyContent: "center", opacity: Math.min(1, fly * 2) }}>
            <Img src={uri} style={{ width: d * 0.6, height: d * 0.6 }} />
          </div>
        ) : (
          <div key={k} style={{ position: "absolute", left: x - d * 0.25, top: y - d * 0.25, width: d * 0.5, height: d * 0.5, borderRadius: 999,
            background: m.accent, boxShadow: `0 0 ${d * 0.3}px ${m.accent}`, opacity: Math.min(1, fly * 2) }} />
        );
      })}
    </div>
  );
};
