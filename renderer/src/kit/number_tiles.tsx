// number_tiles (BeatMotion's Tiles → Dock and Tracker): tile i pops in its band on reveal_f[i], holds, and on dock_f[i] flies
// into slot i of a tracker in the upper band; tracker segment i fills from reveal_f[i] to the next reveal (the last to end_f)
// and the active point's label sits under it. Boxes from the engine: [tiles band, tracker band, one flight box per dock].
import React from "react";
import { fitText } from "@remotion/layout-utils";
import { Easing, interpolate, spring, useCurrentFrame } from "remotion";
import { MotionEvent, OverlayProps } from "../types";
import { FONT, INK, SHADOW, clamp, clearOfFace, dockFrames, easeOut, fadeOut, inkOn, px, Rect } from "./common";

const PILL_H = 64;
const PILL_TOP = 12; // px below the tracker band's top

function slots(t: Rect, n: number) {
  const left = t.left + 20;
  const w = (t.width - 40) / Math.max(1, n);
  return Array.from({ length: n }, (_, i) => ({ x: left + w * (i + 0.5), y: t.top + PILL_TOP + PILL_H / 2, w }));
}

const Tile: React.FC<{ m: MotionEvent; p: OverlayProps; i: number; full: Rect; slot: { x: number; y: number } }> = ({ m, p, i, full, slot }) => {
  const frame = useCurrentFrame();
  const fly = dockFrames(p.fps);
  const at = m.reveal_f[i];
  const dock = m.dock_f[i] ?? m.end_f;
  if (frame < at || frame >= dock + fly) return null;
  const s = spring({ frame: frame - at, fps: p.fps, config: { damping: 13, stiffness: 200, mass: 0.8 } });
  const go = interpolate(frame, [dock, dock + fly], [0, 1], { ...clamp, easing: Easing.in(Easing.cubic) });
  const label = m.items[i] ?? "";
  const band = clearOfFace(full, p, at, 140);  // rests off the speaker's face, inside its band
  const size = Math.max(24, Math.min(64, (band.height - 28) / 1.5, fitText({ text: label, withinWidth: band.width - 220, fontFamily: FONT, fontWeight: 800 }).fontSize));
  const h = size * 1.5 + 28;
  const cx = band.left + band.width / 2;
  const cy = band.top + band.height / 2;
  const rise = Math.max(0, Math.min(60, (band.height - h) / 2 - 8));
  const dx = (slot.x - cx) * go;
  const dy = (slot.y - cy) * go + (1 - s) * rise;
  const scale = (0.7 + 0.3 * s) * (1 - 0.65 * go);
  return (
    <div style={{ position: "absolute", left: band.left, top: cy - h / 2, width: band.width, height: h, display: "flex", justifyContent: "center",
      alignItems: "center", transform: `translate(${dx}px, ${dy}px) scale(${scale})`, opacity: Math.min(1, s * 1.5) * (1 - 0.8 * go) }}>
      <div style={{ display: "flex", alignItems: "center", gap: 16, padding: "14px 26px", borderRadius: 24, background: "rgba(10,10,12,0.72)",
        border: `3px solid ${m.accent}`, boxShadow: "0 8px 22px rgba(0,0,0,0.35)" }}>
        <span style={{ fontFamily: FONT, fontWeight: 900, fontSize: size * 0.8, color: inkOn(m.accent), background: m.accent, borderRadius: 999,
          width: size * 1.15, height: size * 1.15, display: "flex", alignItems: "center", justifyContent: "center" }}>{i + 1}</span>
        <span style={{ fontFamily: FONT, fontWeight: 800, fontSize: size, color: INK, whiteSpace: "nowrap" }}>{label}</span>
      </div>
    </div>
  );
};

const Tracker: React.FC<{ m: MotionEvent; p: OverlayProps; t: Rect }> = ({ m, p, t }) => {
  const frame = useCurrentFrame();
  const fly = dockFrames(p.fps);
  const first = m.dock_f[0];
  if (first === undefined || frame < first) return null;
  const n = m.items.length;
  const enter = interpolate(frame, [first, first + fly], [0, 1], { ...clamp, easing: easeOut });
  const out = fadeOut(frame, m.end_f, 12);
  const active = m.reveal_f.reduce((a, r, i) => (frame >= r ? i : a), 0);
  const ss = slots(t, n);
  const docked = (i: number) => frame >= (m.dock_f[i] ?? Infinity) + fly;
  const label = docked(active) && t.height >= 120 ? m.items[active] ?? "" : "";  // a compact tracker (moved off the head) is the bar alone
  const labelSize = label ? Math.max(24, Math.min(48, fitText({ text: label, withinWidth: t.width - 60, fontFamily: FONT, fontWeight: 800 }).fontSize)) : 0;
  return (
    <div style={{ position: "absolute", left: t.left, top: t.top, width: t.width, height: t.height, opacity: enter * out }}>
      <div style={{ position: "absolute", left: 20, right: 20, top: PILL_TOP, height: PILL_H, borderRadius: 999, background: "rgba(10,10,12,0.62)",
        transform: `scale(${0.92 + 0.08 * enter})` }} />
      {ss.map((s, i) => {
        const next = m.reveal_f[i + 1] ?? m.end_f;
        const fill = i < active ? 1 : i === active && docked(i) ? interpolate(frame, [m.reveal_f[i], next], [0, 1], clamp) : 0;
        const pop = i === active && docked(i) ? 1 + 0.12 * Math.max(0, 1 - (frame - (m.dock_f[i] + fly)) / 10) : 1;
        const on = docked(i);
        const bar = Math.max(16, s.w - 80);
        return (
          <div key={i} style={{ position: "absolute", left: s.x - t.left - s.w / 2, width: s.w, top: PILL_TOP, height: PILL_H, display: "flex",
            alignItems: "center", justifyContent: "center", gap: 10, transform: `scale(${pop})` }}>
            <span style={{ fontFamily: FONT, fontWeight: 900, fontSize: 26, width: 42, height: 42, borderRadius: 999, display: "flex", alignItems: "center",
              justifyContent: "center", background: on ? m.accent : "rgba(255,255,255,0.18)", color: on ? inkOn(m.accent) : "rgba(255,255,255,0.6)" }}>{i + 1}</span>
            <div style={{ position: "relative", width: bar, height: 12, borderRadius: 6, background: "rgba(255,255,255,0.22)", overflow: "hidden" }}>
              <div style={{ position: "absolute", left: 0, top: 0, bottom: 0, width: `${fill * 100}%`, background: m.accent, borderRadius: 6 }} />
            </div>
          </div>
        );
      })}
      {label ? (
        <div style={{ position: "absolute", left: 0, right: 0, top: PILL_TOP + PILL_H + 12, textAlign: "center", fontFamily: FONT, fontWeight: 800,
          fontSize: labelSize, color: INK, textShadow: SHADOW, whiteSpace: "nowrap" }}>{label}</div>
      ) : null}
    </div>
  );
};

export const NumberTiles: React.FC<{ m: MotionEvent; p: OverlayProps }> = ({ m, p }) => {
  const [bandBox, trackerBox] = m.boxes;
  if (!bandBox || !m.items.length) return null;
  const band = px(bandBox, p);
  const t = trackerBox ? px(trackerBox, p) : band;
  const ss = slots(t, m.items.length);
  return (
    <>
      {trackerBox ? <Tracker m={m} p={p} t={t} /> : null}
      {m.items.map((_, i) => (i < m.reveal_f.length ? <Tile key={i} m={m} p={p} i={i} full={band} slot={ss[i]} /> : null))}
    </>
  );
};
