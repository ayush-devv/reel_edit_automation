# The studio kit: what a directed scene is written with

A directed scene is one TSX file: `export default function Scene() { … }`, no props. It is an opaque 1080×1920 picture
that replaces the speaker while one line is said. You may import from **`react`**, **`remotion`**
(`AbsoluteFill, Easing, interpolate, spring, useCurrentFrame, useVideoConfig, Sequence, random, Img`),
**`@remotion/paths`**, **`@remotion/shapes`**, **`@remotion/noise`**, **`@remotion/layout-utils`** and **`@studio`**
(below). Nothing else.

Hard rules (the engine rejects the file otherwise):

- Every pixel is a pure function of the frame. No CSS `animation` / `transition` / `@keyframes`, no `useState` /
  `useEffect`, no timers, no `Math.random` / `Date` (use `rnd(seed)`, `drift(seed, frame)`), no network, no files, no
  `<Video>` / `<Audio>` / external images, no `window` / `document`.
- Exactly one `<Shot>` as the root.
- Coordinates are frame pixels: `W` = 1080, `H` = 1920. Anything that must be **read** stays inside the safe zone:
  `SAFE = { top: 220, bottom: 420, left: 60, right: 130 }`; the reading column is `COL = { x: 130, w: 820 }`.
  Backgrounds, glows and big shapes may bleed past it.
- Never hard-code a word's frame: `at("word")`. Times that are yours (how long a move lasts) are frames at ~30 fps, or
  `sec(0.4)`.
- Inline styles only. Prefer the separate `scale`, `translate`, `rotate` style properties (strings) to one `transform`.
- SVG is welcome (`<svg width={W} height={H}>`): it is how you draw things. Give every `<filter>` / `<linearGradient>` /
  `<clipPath>` an id that starts with the scene's id (`${scene.id}-glow`).

## `useScene()`

```ts
const { frame, fps, dur, words, look, scene, at, beat, sec } = useScene();
```

| | |
|---|---|
| `frame` | the current frame, 0 = the hard cut into the scene |
| `dur` | the scene's length in frames; its last frame cuts away |
| `words` | `{ text, f, end_f, key }[]`: every word said over the scene, `f` = the frame it is said on |
| `at(word, nth = 0, fallback?)` | the frame `word` is said (case and punctuation ignored; `nth` for repeats; a number = the word's index). If the word is missing, `fallback` or a third of the way in |
| `beat(i)` | the i-th beat frame the Editor named (may be empty; falls back along the scene) |
| `look` | the reel's design system: `bg, bg2, ink, muted, accent, accent2` (colours), `display, body, serif` (font families), `grain` |
| `scene` | `{ id, text (the key words), value, index … }` |
| `sec(s)` | seconds → frames |

## Time

- `E`: easing curves. `E.out` (fast start, soft landing: entrances) · `E.inOut` (camera, drifts) · `E.back` (a small
  overshoot) · `E.expo` (slams, whips) · `E.in` (exits) · `E.linear`.
- `tw(frame, [a, b], [x, y], ease = E.out)`: a clamped tween.
- `prog(frame, at, dur = 12, ease = E.out)`: 0 → 1 starting at `at`.
- `useSpringAt(at, kind)`: a spring from frame `at` (0 before). `"snappy"` (no bounce) · `"bouncy"` (a playful pop) ·
  `"heavy"` (weight) · `"soft"`.
- `useExit(frames = 7)`: 0 → 1 over the scene's last frames. Drive an exit with it (push the camera through, blur, slide
  the content off) so the cut out is motivated.
- `drift(seed, frame, speed = 0.01)`: smooth noise in −1…1 (floating, sway). `rnd(seed)`: a stable 0–1 number.

## The frame

- `<Shot bg="mesh" | "spot" | "grid" | "paper" | "solid" | "none" colors? base? push={0.04} enter="settle" | "none" vignette? grain?>`
  The root. Background, then your children inside a slow camera push (the frame is never still), then vignette and grain.
  `mesh`: soft drifting colour fields · `spot`: one light from above on a dark stage · `grid`: a perspective floor grid
  receding to a horizon at 55 % height · `paper`: a light editorial ground (use dark ink: `#141414`) · `solid`: flat
  `base` · `none`: draw your own. `colors` overrides the tones.
- `<Camera rx ry x y zoom perspective>` with `<Layer z={…}>` children: a real 3D camera. Animate `ry` / `rx` (degrees) a
  few degrees over the scene and give layers different `z` (−300 far … +200 near) for parallax. Depth is what separates a
  designed scene from a slide.
- `<Glow x y r color? opacity?>`: a soft light. `<Vignette>`, `<Grain>`: already in `Shot`.
- `<Particles count color area size speed from opacity>`: dust in light, sparks.

## Type

- `fit(text, width, fontFamily, weight = 400, max = 400)`: the font size that fits one line in `width`.
- `<Kinetic text at stagger by="word" | "char" | "line" effect="rise" | "blur" | "pop" | "drop" | "fade" ats? dur? style pieceStyle? align>`
  Type in motion. `rise` = each piece slides up from behind its own baseline (the editorial reveal); `blur` = a focus pull;
  `pop` = a scale spring; `drop` = falls in with weight. `ats` = a frame per piece (`words.map(w => w.f)` lands each word
  as it is said). `pieceStyle(i, piece)` styles one piece (colour the key word). Pieces keep their place before they
  arrive. Set `fontFamily`, `fontSize`, `color` in `style`.
- `<Mark at dur color>word</Mark>`: a highlighter sweep behind inline text.
- `<Counter from to start land decimals prefix suffix style>`: a number that lands on frame `land`.
- `<Spoken top? size? maxWords? color? active? />`: the words being said, as the scene's own caption (bottom of the safe
  zone, the word being said in the accent). The overlay captions are hidden over your scene, so **include `<Spoken />`
  unless your scene already draws every word of the line itself.**

Faces (use the look's): `look.display` for key words (Anton and Bebas Neue are caps-only display faces at weight 400),
`look.body` for labels and UI (weights 300–900), `look.serif` for the editorial or emotional word (italic available for
Instrument Serif and Playfair Display). Minimum sizes on a phone: 56 px for anything that must be read, 110 px and up for
key words.

## Drawing

- `<Draw d at dur stroke width fill ease glow>`: an SVG path (frame pixels) that draws itself: lines, arrows, circles,
  underlines, graphs, outlines of objects.
- `<Glass style tint radius border>`: a frosted card (position with `style: { left, top, width, height }`): UI mock-ups,
  labels, windows, tickets.
- `<Icon id size tone="ink" | "accent" style>`: only the ids your brief lists.
- `hexA(hex, alpha)`, `shade(hex, t)` (t < 0 darker, > 0 lighter).
- `evolvePath`, `getLength`, `getPointAtLength` from `@remotion/paths`; `noise2D` / `noise3D` from `@remotion/noise`;
  `makeCircle`, `makeStar`, `makePie` … from `@remotion/shapes`.

Build **things** out of these: a dial is two `<Draw>` arcs and a rotating needle div; a phone is a rounded `Glass` with
rows inside; a graph is a `<Draw>` polyline over a faint grid; a scale is two plates on a beam that rotates with a spring;
a road is the `grid` backdrop with a path receding. Divs with gradients, borders, shadows, `clipPath`, SVG paths and
`mixBlendMode` go a long way.

## Sound

You do not make sound; you say where it belongs. Return `cues`: `{ role, at, nth, offset_ms }` with `at` = `"start"` or a
word said in the scene. Roles: `whoosh` (the cut in, a fast move) · `land` (something heavy arrives) · `note` (one item
of a series; successive notes rise) · `tick` (a small reveal, a counter step) · `scratch` (a strike-through, a marker) ·
`rise` (a build into a payoff) · `turn` (a mood change) · `sparkle` (a final emphasis). One cue per move that matters,
at most 8; a move with no cue is silent, a cue with no visible move is a mistake.
