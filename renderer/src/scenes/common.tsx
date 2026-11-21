// Shared pieces of the coverage-first scene kit (engine reel.scene_kit). A scene is an OPAQUE full-frame picture that
// replaces the speaker over a word span while the voice carries on; every timing comes from the engine (word frames,
// reveal frames, relative to the scene's first frame). Layout stays inside the platform safe zone and the centre column
// (x 130–950: centred on the frame, clear of the right-hand rail), type is sized for a phone held at arm's length.
import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";

export type SceneWord = { text: string; f: number; end_f: number; key: boolean };
export type SceneData = {
  id: string; kind: string; text: string; items: string[]; reveal_f: number[]; value: number; count_f: number; style: string;
  color: string; accent: string; words: SceneWord[]; index: number;
};
export type SceneProps = { fps: number; width: number; height: number; duration_f: number; scene: SceneData; uris?: string[] };

export const SAFE = { top: 220, bottom: 420, left: 60, right: 130 };
export const COL = { x: 130, w: 820 }; // the content column, centred on the frame and inside the safe zone
export const SANS = "Inter";
export const DISPLAY = "Anton";
export const SERIF = "Instrument Serif";
export const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
export const easeOut = Easing.bezier(0.16, 1, 0.3, 1); // a fast start that settles: entrances
export const easeInOut = Easing.bezier(0.65, 0, 0.35, 1); // drifts and slow pushes

export function luminance(hex: string): number {
  const h = (hex || "#000000").replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16) / 255);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

export function hexA(hex: string, a: number): string {
  const h = (hex || "#000000").replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  return `rgba(${r},${g},${b},${a})`;
}

/** Mix a colour toward black (t < 0) or white (t > 0). */
export function shade(hex: string, t: number): string {
  const h = (hex || "#000000").replace("#", "");
  const c = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  const m = c.map((v) => Math.round(t < 0 ? v * (1 + t) : v + (255 - v) * t));
  return `#${m.map((v) => v.toString(16).padStart(2, "0")).join("")}`;
}

/** The scene's palette from its style and the reel's tokens: background, ink, muted ink, key colour, accent. Two or three
 *  colours in all (one design system): the style's accent, the problem/answer role colour, and the neutral ink. */
export function palette(s: SceneData) {
  const accent = s.accent || "#FFD400";
  const key = s.color || accent;
  if (s.style === "light") {
    const ink = "#141414";
    // a light accent (yellow) would vanish on paper: deepen the key colour until it reads
    const k = luminance(key) > 0.55 ? shade(key, -0.45) : key;
    return { bg: "#F4F0E8", bg2: shade(accent, 0.72), ink, muted: "rgba(20,20,20,0.55)", key: k, accent: luminance(accent) > 0.55 ? shade(accent, -0.4) : accent, light: true };
  }
  if (s.style === "accent") {
    const ink = luminance(accent) > 0.55 ? "#111111" : "#FFFFFF";
    return { bg: accent, bg2: shade(accent, luminance(accent) > 0.55 ? -0.18 : 0.18), ink, muted: hexA(ink, 0.6), key: ink, accent: ink, light: luminance(accent) > 0.55 };
  }
  return { bg: "#0C0D11", bg2: hexA(accent, 0.28), ink: "#FFFFFF", muted: "rgba(255,255,255,0.55)", key, accent, light: false };
}

export type Palette = ReturnType<typeof palette>;

/** A stable 0–1 number from the scene's index (blob placement differs from scene to scene, the same in every render). */
export function rand(seed: number, k: number): number {
  const x = Math.sin(seed * 12.9898 + k * 78.233) * 43758.5453;
  return x - Math.floor(x);
}

/** The opaque background: a flat colour with two slowly drifting soft blobs and a vignette, so the frame is never still
 *  (a frozen-frame check and the eye both notice a dead background). */
export const Backdrop: React.FC<{ s: SceneData; pal: Palette }> = ({ s, pal }) => {
  const frame = useCurrentFrame();
  const { width, height, durationInFrames } = useVideoConfig();
  const t = interpolate(frame, [0, Math.max(1, durationInFrames)], [0, 1], { ...clamp, easing: easeInOut });
  const blobs = [0, 1].map((k) => {
    const x0 = 0.15 + 0.7 * rand(s.index + 1, k);
    const y0 = 0.2 + 0.55 * rand(s.index + 7, k + 3);
    const dx = (rand(s.index + 3, k + 5) - 0.5) * 0.22;
    const dy = (rand(s.index + 5, k + 9) - 0.5) * 0.16;
    return { x: (x0 + dx * t) * width, y: (y0 + dy * t) * height, r: (0.55 + 0.25 * rand(s.index, k + 11)) * width };
  });
  return (
    <div style={{ position: "absolute", inset: 0, background: pal.bg, overflow: "hidden" }}>
      {blobs.map((b, k) => (
        <div key={k} style={{ position: "absolute", left: b.x - b.r, top: b.y - b.r, width: b.r * 2, height: b.r * 2, borderRadius: "50%",
          background: `radial-gradient(circle, ${pal.bg2} 0%, ${hexA("#000000", 0)} 68%)`, opacity: k === 0 ? 1 : 0.7 }} />
      ))}
      <div style={{ position: "absolute", inset: 0, background: pal.light ? "radial-gradient(ellipse at center, rgba(0,0,0,0) 55%, rgba(0,0,0,0.10) 100%)"
        : "radial-gradient(ellipse at center, rgba(0,0,0,0) 50%, rgba(0,0,0,0.45) 100%)" }} />
    </div>
  );
};

/** The whole scene's slow push-in and its entrance: a scale settle over the first frames after the hard cut in. */
export const Stage: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const frame = useCurrentFrame();
  const { durationInFrames, fps } = useVideoConfig();
  const enter = spring({ frame, fps, config: { damping: 200 }, durationInFrames: Math.round(0.35 * fps) });
  return (
    <div style={{ position: "absolute", inset: 0,
      scale: String((0.965 + 0.035 * enter) * interpolate(frame, [0, Math.max(1, durationInFrames)], [1, 1.035], { ...clamp, easing: easeInOut })) }}>
      {children}
    </div>
  );
};

/** A word that lands on its frame: rises and settles with a soft spring (no bounce past 4 %); invisible but in place before
 *  its frame, so a line never re-centres as its words arrive. */
export const Land: React.FC<{ at: number; children: React.ReactNode; style?: React.CSSProperties; rise?: number }> = ({ at, children, style, rise = 28 }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = frame < at ? 0 : spring({ frame: frame - at, fps, config: { damping: 14, stiffness: 180, mass: 0.7 } });
  return (
    <span style={{ display: "inline-block", opacity: Math.min(1, s * 1.8), translate: `0px ${(1 - s) * rise}px`, scale: String(0.9 + 0.1 * s), ...style }}>
      {children}
    </span>
  );
};

/** Spoken-word pages: the words said over the scene, in pages of ≤ maxWords / maxChars, each page on screen from its first
 *  word to the next page's first word (the scene's own caption, drawn in its type). */
export function pages(words: SceneWord[], maxWords: number, maxChars: number): SceneWord[][] {
  const out: SceneWord[][] = [];
  let cur: SceneWord[] = [];
  for (const w of words) {
    const len = cur.reduce((a, x) => a + x.text.length + 1, 0) + w.text.length;
    if (cur.length && (cur.length >= maxWords || len > maxChars || /[.!?]$/.test(cur[cur.length - 1].text))) {
      out.push(cur);
      cur = [];
    }
    cur.push(w);
  }
  if (cur.length) out.push(cur);
  return out;
}

export function pageAt<T extends { f: number }>(ps: T[][], frame: number): number {
  let k = 0;
  ps.forEach((p, i) => { if (p.length && frame >= p[0].f) k = i; });
  return k;
}

export const clean = (t: string) => t.replace(/^[^\p{L}\p{N}]+|[^\p{L}\p{N}%$€£₹?!]+$/gu, "");

/** The spoken line at the bottom of a scene that carries its own visual (list, icon, stat): the words said, built word by
 *  word, the word being said in the key colour. Sits above the bottom UI zone. */
export const SpokenLine: React.FC<{ s: SceneData; pal: Palette }> = ({ s, pal }) => {
  const frame = useCurrentFrame();
  const { height } = useVideoConfig();
  const ps = pages(s.words, 5, 26);
  if (!ps.length) return null;
  const page = ps[pageAt(ps, frame)];
  const bottom = height - SAFE.bottom - 40;
  return (
    <div style={{ position: "absolute", left: COL.x, width: COL.w, top: bottom - 190, height: 190, display: "flex", alignItems: "center",
      justifyContent: "center", flexWrap: "wrap", gap: "0 22px", textAlign: "center" }}>
      {page.map((w, k) => {
        const on = frame >= w.f && frame < Math.max(w.end_f, w.f + 6);
        return (
          <Land key={`${w.f}-${k}`} at={w.f} rise={16}
            style={{ fontFamily: SANS, fontWeight: 800, fontSize: 66, lineHeight: 1.15, color: on ? pal.accent : pal.ink,
              textShadow: pal.light ? "none" : "0 4px 18px rgba(0,0,0,0.45)" }}>
            {w.text}
          </Land>
        );
      })}
    </div>
  );
};
