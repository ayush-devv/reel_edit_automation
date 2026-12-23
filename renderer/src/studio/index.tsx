// The studio kit: what a DIRECTED scene is written with (engine reel.design; docs/architecture/directed-edit.md).
//
// A directed scene is a React component written for ONE line of ONE reel by the Scene Designer (Claude), not a template
// filled with words. This file is the floor under that code: the reel's look (colours, faces), the frames the words are
// said on, cinematic defaults (grain, vignette, a living background, a camera) and a few well-made moves (masked type,
// drawn paths, counters, glass). Everything is a pure function of the frame: no CSS animation, no timers, no randomness
// without a seed.
//
// The API a scene may use is exactly what this file exports (documented for the designer in knowledge/studio_kit_api.md).
import React, { createContext, useContext } from "react";
import { fitText } from "@remotion/layout-utils";
import { noise2D } from "@remotion/noise";
import { evolvePath } from "@remotion/paths";
import { AbsoluteFill, Easing, Img, interpolate, random, spring, useCurrentFrame, useVideoConfig } from "remotion";

// ------------------------------------------------------------------ data

export type Word = { text: string; f: number; end_f: number; key: boolean };
/** The reel's design system, chosen once by the Art Director; every scene of the reel draws from it. */
export type Look = {
  bg: string; // the darkest/base background
  bg2: string; // a second background tone (gradients, cards)
  ink: string; // main text colour on bg
  muted: string; // secondary text
  accent: string; // the one accent
  accent2: string; // the counter-accent (problem / contrast), used sparingly
  display: string; // display face (key words)
  body: string; // body face
  serif: string; // the editorial / emphasis face
  grain: number; // 0–1 film grain
};
export type SceneData = {
  id: string; text: string; items: string[]; reveal_f: number[]; value: number; words: Word[]; index: number;
};
export type DirectedProps = {
  fps: number; width: number; height: number; duration_f: number; scene: SceneData; look: Look;
  icons?: Record<string, { ink: string; accent: string }>;
};

export const LOOK_DEFAULT: Look = {
  bg: "#0B0C10", bg2: "#1A1C24", ink: "#FFFFFF", muted: "rgba(255,255,255,0.6)", accent: "#FFD400", accent2: "#FF4D5E",
  display: "Anton", body: "Inter", serif: "Instrument Serif", grain: 0.5,
};
export const DIRECTED_EMPTY: DirectedProps = {
  fps: 30, width: 1080, height: 1920, duration_f: 90, look: LOOK_DEFAULT,
  scene: { id: "demo", text: "", items: [], reveal_f: [], value: 0, index: 0,
    words: [{ text: "Show", f: 4, end_f: 14, key: false }, { text: "the", f: 14, end_f: 20, key: false }, { text: "idea", f: 20, end_f: 40, key: true }] },
};

/** Instagram / Shorts UI keeps these margins: text and anything that must be read stays inside. Backgrounds bleed. */
export const SAFE = { top: 220, bottom: 420, left: 60, right: 130 };
/** The reading column: centred on the frame, inside the safe zone. */
export const COL = { x: 130, w: 820 };
export const W = 1080;
export const H = 1920;

const Ctx = createContext<DirectedProps>(DIRECTED_EMPTY);
export const Provider = Ctx.Provider;

const bare = (t: string) => t.toLowerCase().replace(/[^\p{L}\p{N}%$€£₹']+/gu, "");

/** Everything a scene knows: its words with the frames they are said on (relative to the scene's first frame), the reel's
 *  look, its length. `at("rehab")` = the frame the word is said (nth occurrence, 0-based); a missing word falls back to
 *  `fallback` (default: a third of the way in), so a re-cut never breaks a scene. `beat(i)` = the i-th reveal frame the
 *  plan named (reveal_words), falling back along the scene. */
export function useScene() {
  const p = useContext(Ctx);
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const words = p.scene.words;
  const at = (token: string | number, nth = 0, fallback?: number): number => {
    if (typeof token === "number") return words[token]?.f ?? fallback ?? Math.round(durationInFrames / 3);
    const want = bare(token);
    const hit = words.filter((w) => bare(w.text) === want)[nth] ?? words.filter((w) => bare(w.text).startsWith(want))[nth];
    return hit ? hit.f : fallback ?? Math.round(durationInFrames / 3);
  };
  const beat = (i: number): number => p.scene.reveal_f[i] ?? Math.round(((i + 1) * durationInFrames) / (p.scene.reveal_f.length + 2));
  const sec = (s: number) => Math.round(s * fps);
  return { frame, fps, dur: durationInFrames, words, look: p.look, scene: p.scene, icons: p.icons ?? {}, at, beat, sec, width: p.width, height: p.height };
}

// ------------------------------------------------------------------ time

export const clamp = { extrapolateLeft: "clamp", extrapolateRight: "clamp" } as const;
/** Easing curves with names. out = fast start, soft landing (entrances). inOut = drifts, camera. back = a small overshoot.
 *  expo = a very fast start (slams, whips). in = exits. */
export const E = {
  out: Easing.bezier(0.16, 1, 0.3, 1),
  inOut: Easing.bezier(0.65, 0, 0.35, 1),
  back: Easing.bezier(0.34, 1.56, 0.64, 1),
  expo: Easing.bezier(0.19, 1, 0.22, 1),
  in: Easing.bezier(0.7, 0, 0.84, 0),
  linear: (t: number) => t,
};
/** A clamped tween: `tw(frame, [10, 22], [0, 1])`. Default ease: out. */
export function tw(frame: number, range: [number, number], out: [number, number], ease: (t: number) => number = E.out): number {
  const [a, b] = range;
  return interpolate(frame, [a, Math.max(a + 1, b)], out, { ...clamp, easing: ease });
}
/** 0 → 1 starting at `at`, over `dur` frames. */
export function prog(frame: number, at: number, dur = 12, ease: (t: number) => number = E.out): number {
  return tw(frame, [at, at + dur], [0, 1], ease);
}
/** A spring that starts on `at` (0 before it). snappy = quick settle, no bounce; bouncy = a playful pop; heavy = weight. */
export function useSpringAt(at: number, kind: "snappy" | "bouncy" | "heavy" | "soft" = "snappy"): number {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const cfg = { snappy: { damping: 200, stiffness: 220, mass: 0.6 }, bouncy: { damping: 11, stiffness: 190, mass: 0.7 },
    heavy: { damping: 16, stiffness: 120, mass: 1.2 }, soft: { damping: 26, stiffness: 90, mass: 1 } }[kind];
  return frame < at ? 0 : spring({ frame: frame - at, fps, config: cfg });
}
/** 0 → 1 over the scene's last `frames` frames: drive an exit (a push through, a blur, a slide) so the cut back to the
 *  speaker is motivated. */
export function useExit(frames = 7): number {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  return tw(frame, [durationInFrames - frames, durationInFrames - 1], [0, 1], E.in);
}
/** Smooth organic drift in −1…1 (never a jerk): for floating cards, camera sway, particles. */
export function drift(seed: string | number, frame: number, speed = 0.01): number {
  return noise2D(seed, frame * speed, 0);
}
export const rnd = (seed: string | number) => random(seed);

// ------------------------------------------------------------------ colour

export function hexA(hex: string, a: number): string {
  if (!hex.startsWith("#")) return hex;
  const h = hex.replace("#", "");
  const [r, g, b] = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  return `rgba(${r},${g},${b},${a})`;
}
/** Mix toward black (t < 0) or white (t > 0). */
export function shade(hex: string, t: number): string {
  if (!hex.startsWith("#")) return hex;
  const h = hex.replace("#", "");
  const c = [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  const m = c.map((v) => Math.round(t < 0 ? v * (1 + t) : v + (255 - v) * t));
  return `#${m.map((v) => v.toString(16).padStart(2, "0")).join("")}`;
}

// ------------------------------------------------------------------ the frame: background, light, grain, camera

/** Film grain over everything (seeded per frame). */
export const Grain: React.FC<{ amount?: number }> = ({ amount }) => {
  const { frame, look, scene } = useScene();
  const a = (amount ?? look.grain) * 0.22;
  if (a <= 0) return null;
  const id = `grain-${scene.id}`;
  return (
    <AbsoluteFill style={{ mixBlendMode: "overlay", opacity: a, pointerEvents: "none" }}>
      <svg width="100%" height="100%">
        <filter id={id}>
          <feTurbulence type="fractalNoise" baseFrequency="0.85" numOctaves={2} seed={frame % 97} stitchTiles="stitch" />
          <feColorMatrix type="saturate" values="0" />
        </filter>
        <rect width="100%" height="100%" filter={`url(#${id})`} />
      </svg>
    </AbsoluteFill>
  );
};

export const Vignette: React.FC<{ strength?: number }> = ({ strength = 0.5 }) => (
  <AbsoluteFill style={{ background: `radial-gradient(ellipse at 50% 45%, rgba(0,0,0,0) 45%, rgba(0,0,0,${strength}) 100%)`, pointerEvents: "none" }} />
);

/** A living background. `mesh`: soft colour fields drifting (default); `spot`: one light from above on a dark stage;
 *  `grid`: a faint perspective floor grid (tech, systems); `paper`: a light editorial ground; `solid`: flat. Pass `colors`
 *  to override the tones (defaults come from the look). */
export const Backdrop: React.FC<{ kind?: "mesh" | "spot" | "grid" | "paper" | "solid"; colors?: string[]; base?: string }> = ({ kind = "mesh", colors, base }) => {
  const { frame, look, scene } = useScene();
  const bg = base ?? (kind === "paper" ? "#F3EFE6" : look.bg);
  const tones = colors ?? [hexA(look.accent, 0.34), hexA(look.bg2, 0.9), hexA(look.accent2, 0.16)];
  if (kind === "solid") return <AbsoluteFill style={{ background: bg }} />;
  if (kind === "spot") {
    const x = 50 + drift(`sx${scene.id}`, frame, 0.006) * 6;
    return (
      <AbsoluteFill style={{ background: bg }}>
        <AbsoluteFill style={{ background: `radial-gradient(ellipse 70% 55% at ${x}% 30%, ${tones[0]} 0%, rgba(0,0,0,0) 70%)` }} />
        <AbsoluteFill style={{ background: `radial-gradient(ellipse 120% 40% at 50% 105%, ${tones[1]} 0%, rgba(0,0,0,0) 70%)` }} />
      </AbsoluteFill>
    );
  }
  if (kind === "grid") {
    const shift = (frame * 1.2) % 120;
    return (
      <AbsoluteFill style={{ background: bg, overflow: "hidden" }}>
        <AbsoluteFill style={{ background: `radial-gradient(ellipse 80% 50% at 50% 38%, ${tones[0]} 0%, rgba(0,0,0,0) 70%)` }} />
        <div style={{ position: "absolute", left: -W, right: -W, top: H * 0.55, height: H, perspective: 900, perspectiveOrigin: "50% 0%" }}>
          <div style={{ position: "absolute", inset: 0, transform: "rotateX(72deg)", transformOrigin: "50% 0%",
            backgroundImage: `linear-gradient(${hexA(look.ink, 0.16)} 2px, transparent 2px), linear-gradient(90deg, ${hexA(look.ink, 0.16)} 2px, transparent 2px)`,
            backgroundSize: "120px 120px", backgroundPosition: `0px ${shift}px`,
            maskImage: "linear-gradient(to bottom, rgba(0,0,0,0) 0%, rgba(0,0,0,1) 35%, rgba(0,0,0,0.9) 100%)" }} />
        </div>
      </AbsoluteFill>
    );
  }
  if (kind === "paper") {
    return (
      <AbsoluteFill style={{ background: bg }}>
        <AbsoluteFill style={{ background: `radial-gradient(ellipse 90% 60% at ${50 + drift(`p${scene.id}`, frame, 0.005) * 10}% 35%, ${colors?.[0] ?? hexA(look.accent, 0.22)} 0%, rgba(255,255,255,0) 70%)` }} />
      </AbsoluteFill>
    );
  }
  return (
    <AbsoluteFill style={{ background: bg, overflow: "hidden" }}>
      {tones.map((c, k) => {
        const x = (0.2 + 0.6 * rnd(`${scene.id}x${k}`) + drift(`${scene.id}dx${k}`, frame, 0.004) * 0.18) * W;
        const y = (0.15 + 0.6 * rnd(`${scene.id}y${k}`) + drift(`${scene.id}dy${k}`, frame, 0.004) * 0.14) * H;
        const r = (0.55 + 0.3 * rnd(`${scene.id}r${k}`)) * W;
        return <div key={k} style={{ position: "absolute", left: x - r, top: y - r, width: r * 2, height: r * 2, borderRadius: "50%",
          background: `radial-gradient(circle, ${c} 0%, rgba(0,0,0,0) 68%)` }} />;
      })}
    </AbsoluteFill>
  );
};

/** The scene's root. Draws the background, then your layers inside a slow camera push (never a still frame), then the
 *  vignette and grain. `enter`: how the scene arrives after the hard cut: "settle" (a quick scale settle, default),
 *  "none". Every directed scene returns exactly one <Shot>. */
export const Shot: React.FC<{
  children: React.ReactNode; bg?: "mesh" | "spot" | "grid" | "paper" | "solid" | "none"; colors?: string[]; base?: string;
  push?: number; enter?: "settle" | "none"; vignette?: number; grain?: number;
}> = ({ children, bg = "mesh", colors, base, push = 0.04, enter = "settle", vignette, grain }) => {
  const frame = useCurrentFrame();
  const { durationInFrames, fps } = useVideoConfig();
  const settle = enter === "settle" ? spring({ frame, fps, config: { damping: 200 }, durationInFrames: Math.round(0.4 * fps) }) : 1;
  const s = (1.05 - 0.05 * settle) * tw(frame, [0, durationInFrames], [1, 1 + push], E.inOut);
  return (
    <AbsoluteFill style={{ overflow: "hidden", background: "#000" }}>
      {bg !== "none" ? <Backdrop kind={bg} colors={colors} base={base} /> : null}
      <AbsoluteFill style={{ scale: String(s) }}>{children}</AbsoluteFill>
      <Vignette strength={vignette ?? (bg === "paper" ? 0.12 : 0.5)} />
      <Grain amount={grain} />
    </AbsoluteFill>
  );
};

/** A 3D camera: children are <Layer z={…}> planes. Animate rx / ry (degrees), x / y (px), zoom for parallax moves; nearer
 *  layers (z > 0) move more. */
export const Camera: React.FC<{ children: React.ReactNode; rx?: number; ry?: number; x?: number; y?: number; zoom?: number; perspective?: number }> = ({
  children, rx = 0, ry = 0, x = 0, y = 0, zoom = 1, perspective = 1400 }) => (
  <AbsoluteFill style={{ perspective, perspectiveOrigin: "50% 45%" }}>
    <AbsoluteFill style={{ transformStyle: "preserve-3d", transform: `translate3d(${x}px, ${y}px, 0) scale(${zoom}) rotateX(${rx}deg) rotateY(${ry}deg)` }}>{children}</AbsoluteFill>
  </AbsoluteFill>
);
export const Layer: React.FC<{ children: React.ReactNode; z?: number; style?: React.CSSProperties }> = ({ children, z = 0, style }) => (
  <AbsoluteFill style={{ transform: `translateZ(${z}px)`, transformStyle: "preserve-3d", ...style }}>{children}</AbsoluteFill>
);

/** A soft light / glow blob. */
export const Glow: React.FC<{ x: number; y: number; r: number; color?: string; opacity?: number }> = ({ x, y, r, color, opacity = 0.6 }) => {
  const { look } = useScene();
  return <div style={{ position: "absolute", left: x - r, top: y - r, width: r * 2, height: r * 2, borderRadius: "50%", opacity,
    background: `radial-gradient(circle, ${color ?? look.accent} 0%, rgba(0,0,0,0) 68%)`, pointerEvents: "none" }} />;
};

// ------------------------------------------------------------------ type

/** The font size that fits `text` in `width` on one line (never above `max`). */
export function fit(text: string, width: number, fontFamily: string, fontWeight: number | string = 400, max = 400, letterSpacing?: string): number {
  return Math.min(max, fitText({ text: text || " ", withinWidth: width, fontFamily, fontWeight, letterSpacing }).fontSize);
}

/** Kinetic type. Splits `text` by word (default), char or line and brings each piece in from `at`, `stagger` frames apart
 *  (or on the frames in `ats`, e.g. the frames the words are said on).
 *  effects: "rise" (masked: slides up from behind its own baseline, the editorial reveal) · "blur" (focus pull) · "pop"
 *  (scale spring) · "drop" (falls in with weight) · "fade". Pieces keep their place before they arrive (no re-centring). */
export const Kinetic: React.FC<{
  text: string; at?: number; ats?: number[]; stagger?: number; by?: "word" | "char" | "line"; effect?: "rise" | "blur" | "pop" | "drop" | "fade";
  dur?: number; style?: React.CSSProperties; pieceStyle?: (i: number, piece: string) => React.CSSProperties | undefined; align?: "center" | "left" | "right";
}> = ({ text, at = 0, ats, stagger = 2, by = "word", effect = "rise", dur = 14, style, pieceStyle, align = "center" }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const pieces = by === "line" ? text.split("\n") : by === "char" ? Array.from(text) : text.split(/\s+/).filter(Boolean);
  const justify = align === "center" ? "center" : align === "left" ? "flex-start" : "flex-end";
  return (
    <div style={{ display: "flex", flexWrap: by === "line" ? "nowrap" : "wrap", flexDirection: by === "line" ? "column" : "row", justifyContent: justify,
      alignItems: by === "line" ? (align === "center" ? "center" : align === "left" ? "flex-start" : "flex-end") : "baseline",
      columnGap: by === "word" ? "0.26em" : 0, lineHeight: 1.05, ...style }}>
      {pieces.map((piece, i) => {
        const t0 = ats?.[i] ?? at + i * stagger;
        const p = prog(frame, t0, dur, E.out);
        const sp = frame < t0 ? 0 : spring({ frame: frame - t0, fps, config: effect === "pop" ? { damping: 11, stiffness: 200, mass: 0.6 } : { damping: 15, stiffness: 150, mass: 1 } });
        let inner: React.CSSProperties = {};
        if (effect === "rise") inner = { translate: `0 ${(1 - p) * 110}%` };
        if (effect === "blur") inner = { opacity: p, filter: `blur(${(1 - p) * 18}px)`, translate: `0 ${(1 - p) * 14}px` };
        if (effect === "pop") inner = { opacity: Math.min(1, sp * 2), scale: String(0.5 + 0.5 * sp) };
        if (effect === "drop") inner = { opacity: Math.min(1, sp * 2.2), translate: `0 ${(1 - sp) * -80}px`, scale: String(1.25 - 0.25 * sp) };
        if (effect === "fade") inner = { opacity: p };
        const mask = effect === "rise";
        return (
          <span key={i} style={{ display: "inline-block", overflow: mask ? "hidden" : "visible", paddingBottom: mask ? "0.12em" : 0, marginBottom: mask ? "-0.12em" : 0,
            whiteSpace: by === "char" ? "pre" : "nowrap" }}>
            <span style={{ display: "inline-block", ...inner, ...(pieceStyle?.(i, piece) ?? {}) }}>{piece}</span>
          </span>
        );
      })}
    </div>
  );
};

/** The words being said, as the scene's own caption: pages of ≤ `maxWords`, the word being said in the accent. Use it
 *  whenever the scene doesn't already draw every spoken word itself (the overlay captions are hidden over a scene).
 *  Sits at the bottom of the safe zone by default; `top` moves it. */
export const Spoken: React.FC<{ top?: number; size?: number; maxWords?: number; color?: string; active?: string; font?: string; weight?: number; shadow?: boolean }> = ({
  top, size = 60, maxWords = 4, color, active, font, weight = 700, shadow = true }) => {
  const { frame, words, look } = useScene();
  const pages: Word[][] = [];
  let cur: Word[] = [];
  for (const w of words) {
    const len = cur.reduce((a, x) => a + x.text.length + 1, 0) + w.text.length;
    if (cur.length && (cur.length >= maxWords || len > 24 || /[.!?]$/.test(cur[cur.length - 1].text))) { pages.push(cur); cur = []; }
    cur.push(w);
  }
  if (cur.length) pages.push(cur);
  if (!pages.length) return null;
  let k = 0;
  pages.forEach((p, i) => { if (frame >= p[0].f) k = i; });
  const page = pages[k];
  if (frame < page[0].f - 2) return null;
  return (
    <div style={{ position: "absolute", left: COL.x, width: COL.w, top: top ?? H - SAFE.bottom - 150, display: "flex", justifyContent: "center", flexWrap: "wrap",
      columnGap: size * 0.3, textAlign: "center" }}>
      {page.map((w, i) => {
        const on = frame >= w.f && frame < Math.max(w.end_f, w.f + 5);
        const p = prog(frame, w.f, 6);
        return <span key={`${w.f}-${i}`} style={{ fontFamily: font ?? look.body, fontWeight: weight, fontSize: size, lineHeight: 1.2, color: on ? active ?? look.accent : color ?? look.ink,
          opacity: 0.25 + 0.75 * p, translate: `0 ${(1 - p) * 8}px`, textShadow: shadow ? "0 3px 16px rgba(0,0,0,0.5)" : "none" }}>{w.text}</span>;
      })}
    </div>
  );
};

/** A number that counts from `from` to `to`, landing exactly on frame `land` (ease-out), tabular figures. */
export const Counter: React.FC<{ from?: number; to: number; start?: number; land: number; decimals?: number; prefix?: string; suffix?: string; style?: React.CSSProperties }> = ({
  from = 0, to, start = 0, land, decimals = 0, prefix = "", suffix = "", style }) => {
  const frame = useCurrentFrame();
  const v = frame >= land ? to : from + (to - from) * tw(frame, [start, land], [0, 1], E.out);
  return <span style={{ fontVariantNumeric: "tabular-nums", ...style }}>{prefix}{v.toLocaleString("en-US", { minimumFractionDigits: decimals, maximumFractionDigits: decimals })}{suffix}</span>;
};

// ------------------------------------------------------------------ shapes, surfaces

/** An SVG path that draws itself from `at` over `dur` frames (a line, an arrow, a circle, a hand-drawn underline).
 *  Coordinates are frame pixels (1080×1920). */
export const Draw: React.FC<{ d: string; at?: number; dur?: number; stroke?: string; width?: number; fill?: string; ease?: (t: number) => number; opacity?: number; dash?: string; glow?: boolean }> = ({
  d, at = 0, dur = 18, stroke, width = 8, fill = "none", ease = E.inOut, opacity = 1, glow = false }) => {
  const { frame, look } = useScene();
  const p = prog(frame, at, dur, ease);
  if (frame < at) return null;
  const ev = evolvePath(p, d);
  const c = stroke ?? look.accent;
  return (
    <svg width={W} height={H} style={{ position: "absolute", left: 0, top: 0, overflow: "visible", filter: glow ? `drop-shadow(0 0 18px ${hexA(c, 0.8)})` : undefined }}>
      <path d={d} fill={fill} stroke={c} strokeWidth={width} strokeLinecap="round" strokeLinejoin="round" strokeDasharray={ev.strokeDasharray} strokeDashoffset={ev.strokeDashoffset} opacity={opacity} />
    </svg>
  );
};

/** A frosted glass card (UI cards, labels, mock windows). Position it yourself; children are its content. */
export const Glass: React.FC<{ children?: React.ReactNode; style?: React.CSSProperties; tint?: string; radius?: number; border?: string }> = ({ children, style, tint, radius = 36, border }) => {
  const { look } = useScene();
  return (
    <div style={{ position: "absolute", borderRadius: radius, background: tint ?? hexA(look.ink, 0.07), border: `1.5px solid ${border ?? hexA(look.ink, 0.18)}`,
      boxShadow: "0 30px 80px rgba(0,0,0,0.45), inset 0 1px 0 rgba(255,255,255,0.14)", backdropFilter: "blur(24px)", overflow: "hidden", ...style }}>{children}</div>
  );
};

/** A line icon the Art Director ordered for this scene (ids listed in the brief). tone: ink | accent. */
export const Icon: React.FC<{ id: string; size?: number; tone?: "ink" | "accent"; style?: React.CSSProperties }> = ({ id, size = 120, tone = "ink", style }) => {
  const { icons } = useScene();
  const uri = icons[id]?.[tone];
  if (!uri) return null;
  return <Img src={uri} style={{ width: size, height: size, ...style }} />;
};

/** Small particles drifting upward / outward (dust in light, sparks, confetti). Deterministic. */
export const Particles: React.FC<{ count?: number; color?: string; area?: { x: number; y: number; w: number; h: number }; size?: [number, number]; speed?: number; from?: number; opacity?: number }> = ({
  count = 40, color, area = { x: 0, y: 0, w: W, h: H }, size = [3, 9], speed = 1, from = 0, opacity = 0.7 }) => {
  const { frame, look, scene } = useScene();
  if (frame < from) return null;
  const t = frame - from;
  return (
    <AbsoluteFill style={{ pointerEvents: "none" }}>
      {Array.from({ length: count }).map((_, i) => {
        const sx = area.x + rnd(`${scene.id}px${i}`) * area.w;
        const sy = area.y + rnd(`${scene.id}py${i}`) * area.h;
        const sz = size[0] + rnd(`${scene.id}ps${i}`) * (size[1] - size[0]);
        const life = 60 + rnd(`${scene.id}pl${i}`) * 90;
        const ph = ((t * speed + rnd(`${scene.id}pp${i}`) * life) % life) / life;
        const x = sx + drift(`${scene.id}pdx${i}`, t, 0.02) * 40;
        const y = sy - ph * 220;
        return <div key={i} style={{ position: "absolute", left: x, top: y, width: sz, height: sz, borderRadius: "50%", background: color ?? look.accent,
          opacity: opacity * Math.sin(ph * Math.PI), filter: sz > 6 ? "blur(1.5px)" : undefined }} />;
      })}
    </AbsoluteFill>
  );
};

/** A highlighter sweep behind inline text (wrap the word): draws from `at` over `dur` frames. */
export const Mark: React.FC<{ children: React.ReactNode; at: number; dur?: number; color?: string; style?: React.CSSProperties }> = ({ children, at, dur = 10, color, style }) => {
  const { frame, look } = useScene();
  const p = prog(frame, at, dur, E.inOut);
  return (
    <span style={{ position: "relative", display: "inline-block", ...style }}>
      <span style={{ position: "absolute", left: "-0.12em", right: "-0.12em", top: "12%", bottom: "6%", background: color ?? look.accent, borderRadius: "0.12em",
        transformOrigin: "0% 50%", scale: `${p} 1`, rotate: "-1.2deg" }} />
      <span style={{ position: "relative" }}>{children}</span>
    </span>
  );
};
