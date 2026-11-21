# Claude as motion designer and sound designer (proposed, 2026-11-21)

**Status:** proposed design, for the owner and the lead. Docs only.

**Why.** On the gold reel `hubermanlab_xmEnK-WWlUY` six versions were compared side by side (`~/Downloads/reel-rerun-xmEnK/`). The owner's verdict on version 6, where custom Remotion motion was written for that reel's beats, was "it's good". That beats everything the engine's menu of about 10 fixed card types can draw. The owner's two remaining notes:
- "the sound effects aren't related to the motion";
- "borrow the pro edit's picture quality".

Both were then fixed by hand, as versions 7–8:
- **Sound:** synthesised cues, each tied to a motion event.
- **Picture:** the same edit rendered from a 4K copy of the source, frame-aligned with the old one; the old copy was 1440p at 1.5 Mbps.

This note turns that manual work into engine behaviour. It builds on `docs/architecture/creative_intelligence.md` (scene direction) and `docs/product/creative-fixes.md` (branch fixes a–f).

## 1. What the manual run showed

| Change | What it took | Result |
|---|---|---|
| Custom motion per beat (`BeatMotion.tsx`, ≈ 250 lines of Remotion) | About 1 hour by hand. Timings came from the timeline's word frames; layout from the face boxes and safe zones; stills checked by eye, two layout fixes | A kinetic hook; a list built word by word that docks into a progress tracker; a marker-sweep headline per point; a cold turn; the payoff drawn on. The owner: "good" |
| Sound from motion | Synthesised cues: thump, scratch, plucks on E-G-B, whoosh, ticks, a downward sweep, riser, sparkle. Music muffled during the turn; loudness at −14 LUFS | Replaces the library's game and UI hits the owner called unrelated |
| Picture | The same timeline rendered from the source's 4K stream; the gold set had stored the 1.5 Mbps 1440p H.264 copy | No upscale in the vertical crop: 4K covers 1080×1920 at 0.89× |
| Delivery size | `-maxrate 20M` on the final encode | 102 MB, against 309–350 MB for the grain-heavy reels with no cap |

## 2. What the research says

| Finding | Source | Use |
|---|---|---|
| Compile/render-error retries are standard; Remotion's own starter kit retries on compile errors | [Remotion: generate code with LLMs](https://www.remotion.dev/docs/ai/generate), [Remotion system prompt](https://www.remotion.dev/docs/ai/system-prompt) | A bounded retry loop on bundling and rendering |
| Visually grounded repair (the model sees its rendered frames and fixes them) beats error-only feedback | [LogoMotion](https://arxiv.org/html/2405.07065v2), [ReLook](https://huggingface.co/papers/2510.11498.md) | A stills review in the loop |
| A verification DSL lifts correct motion graphics from 58.8 % (no iteration) to 93.6 % (up to 50 correction rounds) | [MoVer](https://arxiv.org/html/2502.13372v2) | Machine-checkable motion specs, so most checks are code, not taste |
| Generated motion often compiles and renders yet looks flat or jarring; a clean compile proves the pipeline, not the motion | [HeyGen Code2Video](https://www.heygen.com/research/introducing-code2video-benchmark), [Remotion agentic guide](https://www.digitalapplied.com/blog/video-as-code-remotion-agentic-generation-2026) | A tested primitives kit plus a taste check; don't trust compiles |
| Self-correction alone gains little; external validation is what works (consistent with quality-harness research Q1) | [ReLook](https://huggingface.co/papers/2510.11498.md), `docs/research/quality-harness-research.md` | Checks are measured; the critic gets evidence, not "improve it" |
| Open video-to-audio foley exists (MMAudio: 157 M parameters, 8 s of audio in 1.2 s, synchronised to visible events) | [MMAudio](https://github.com/hkchengrex/MMAudio), [paper](https://arxiv.org/pdf/2412.15322) | Later: foley for b-roll clips, after a licence and quality check |
| Open-source Remotion component libraries exist: Onda (70 components, 18 transitions), SwiftClip (30 vertical templates), RVE (81 templates), Remocn | [Remotion resources](https://www.remotion.dev/docs/resources), [RVE templates](https://github.com/reactvideoeditor/remotion-templates), [SwiftClip](https://github.com/zz41354899/SwiftClip/wiki) | Starting material for the primitives kit, licence-checked first |

## 3. Design

### 3.0 Editing "the way" the owner's references do: a motion track in timeline.json
Six reference reels the owner chose are decoded in `~/Downloads/reel-decode-*/decoded_timeline.json`; `~/Downloads/reel-decodes-compared.html` compares them. Five of the six share one grammar:
- every line is shown, not just captioned;
- something sits behind the speaker, or the background is swapped;
- the key word changes typeface;
- things appear on the noun as it is spoken;
- few transitions, but designed ones;
- a two- or three-colour system;
- sound effects only on visible events.

The sixth (a multicam podcast) uses silent reaction cutaways under the speaking voice.

To edit that way, not copy it, the timeline needs a **motion track of kit elements**. Each is typed, anchored to words, validated and rendered by the kit:

```json
"motion": [
  {"id": "m01", "kit": "number_tiles", "band": "lower", "from_word": 31, "to_word": 77,
   "props": {"items": ["Enjoyment", "Satisfaction", "Meaning"], "reveal_on_words": [52, 61, 70], "dock": "tracker"}},
  {"id": "m02", "kit": "keyword_swap", "word": 18, "props": {"face": "script", "color_role": "problem"}},
  {"id": "m03", "kit": "behind_text", "from_word": 0, "to_word": 9, "props": {"text": "PLEASURE ≠ HAPPINESS"}},
  {"id": "m04", "kit": "icon_pop", "word": 44, "props": {"icon": "slot-machine", "position": "beside_face"}},
  {"id": "m05", "kit": "callout_line", "from_word": 80, "to_word": 86, "props": {"label": "the happiness paradox", "target": "face"}}
],
"motion_custom": [{"id": "h01", "component": "motion/hero_payoff.tsx", "from_word": 120, "to_word": 140}],
"background": [{"from_word": 0, "to_word": 9, "mode": "blur" }],
"sound_events": "derived from the motion track (§3.5), not written by hand"
```

- **Kit elements cover most beats.** The validator checks them like any finish element: word anchors, bands, overlaps, style limits.
- **Custom components are for 1–2 hero moments**, with the sandbox and checks of §3.3–3.4.
- **The decoded references become few-shot examples for the finish pass**, as "said → shown" pairs: "please stop posting static images" → a post screen whose Upload button turns into "Stop!!!". The examples teach the mapping, not a layout to copy.

**Styles distilled from the references,** each a house style + editor rules + kit set + sound palette + pace targets:

| Style | From | Needs as input |
|---|---|---|
| `list-tips` | cyberrshavkat | transcript only |
| `big-word` | marcel_grauu | transcript (+ optional screen recordings) |
| `keyword-explainer` | david23garci, digithronex | transcript + icon pack (+ matting for background swaps) |
| `creator-tutorial` | fardinpathan | product screens / design images / generated clips |
| `podcast-natural` | shallu_nishapodcast | a second camera angle (reaction L-cuts, Track D), language from the brief |

### 3.1 The beat-map contract (engine → Claude)
Compile already knows every fact the hand-written motion used. It writes `timeline/beats.json`: one record per story item. Per item:
- **Story:** beat label and the scene it belongs to.
- **Words:** every kept word with its output start and end frame, and the caption page frames.
- **Picture:** cut frames, b-roll spans, face boxes per frame span (output coordinates).
- **Bands and style:** the free bands (top band above the head, lower band between the captions and the bottom safe zone), safe-zone insets, and the style's colour and type tokens.

Motion code never hard-codes a frame. It reads `beats.json` as Remotion props (`at("rehab")`, `item("k4").start`). A story edit, a pause change or a re-timed J/L cut then re-times the motion without Claude writing it again. Partial re-render keeps working, because the motion layer is another overlay layer.

### 3.2 Primitives kit (what Claude composes with)
A tested Remotion kit in `renderer/src/kit/` holds the moves the manual version needed, each parameterised by text, timing, band, colour and intensity:
- `Slam`, `Strike`, `MarkerSweep`, `Underline`, `TypeOn`, `Glow`;
- `Tiles→Dock` (list builder), `Tracker` (progress through a list), `Counter` with a ring, `Callout` draw-on, `SplitReveal`, `ShapeWipe` (transition).

The kit starts from the manual composition, plus licence-checked pieces of the open libraries above. Every primitive reports its sound events and its on-screen box (§3.4, §3.5).

Claude writes **one composition per reel** (`motion/<reel>.tsx`) that arranges kit primitives per beat. It may write a custom component for at most 1–2 hero moments per reel. The finish pass gets the kit's API and three worked examples, starting with the xmEnK composition, as context, alongside Remotion's own system prompt and skills.

### 3.3 Sandbox
Generated code is TypeScript limited to:
- imports from `remotion` and `./kit` only (checked before bundling);
- no `fetch`, filesystem, timers, randomness without a seed, or DOM access outside the composition.

It is bundled and rendered in the existing Remotion renderer, with the same timeouts. A composition that fails to bundle or render gets ≤ 2 repair rounds, each given the compiler or renderer error. After that the reel falls back to the template cards of today's finish plan, so a reel never fails because of motion.

### 3.4 Checks: code first, then a look
1. **Geometry, from the alpha channel (code, every frame).** Render the motion layer alone with alpha, at quarter resolution. Its non-transparent pixels must not overlap:
   - the face boxes, dilated by 10 %;
   - the caption page boxes;
   - the safe-zone margins (Instagram's right rail, the bottom 420 px).

   This catches what the hand-made pass caught by eye: the payoff overflowing the frame and the tracker running into the right edge. It needs no model.
2. **Timing (code).** Every primitive's `at` must resolve to a word in `beats.json`, and every beat the style requires (hook, list, turn, payoff for `creator-energetic`) must carry at least one primitive. Nothing may sit on screen with fewer than 8 frames of entry.
3. **Look (Claude, stills).** Stills at each beat's entry and mid-point, composited over the picture and captions, go to a critic with a fixed rubric: legible in 0.5 s at phone size; hierarchy (one focal element); consistent style across beats; no clash with the b-roll. Each finding cites a still, and fixes go back to the author. At most 2 rounds; this is a check with evidence, not "make it better" (research Q1).
4. **The owner's eye.** The run writes the side-by-side page (as in `~/Downloads/reel-rerun-xmEnK/`) next to the reel. Owner picks between motion and template versions feed the calibration of check 3.

### 3.5 Sound from motion
Every kit primitive emits sound events, `(frame, role, intensity)`. Roles:
- `land`: a slam, stamp or title landing;
- `scratch`: a strike or marker;
- `tick`: a tracker step or small reveal;
- `note`: one tile of a built list; consecutive notes rise;
- `whoosh`: a dock, wipe or transition;
- `turn`: the mood change;
- `rise`: into a payoff;
- `sparkle`: a final emphasis.

The engine renders the events from a **sound palette** chosen by the style's mood. `reflective` is soft and organic, as in the manual version; `energetic` is punchier. Each palette mixes procedural synthesis (the manual version's generator: licence-free and exactly timed) with licensed one-shots tagged by role and mood.

Built (2026-11-21): the synthesised half is `reel.sfx_synth`, 52 owned sounds (both moods × the eight roles, 3 variants each; notes as 5 rising pitches). The files go to `assets/sfx/synth/<mood>/` and are git-ignored; the index entries (source `reel synth`, tags `mood:<m>` and `role:<r>`) are committed. `reel assets synth` regenerates the pack offline in about a second, and `reel assets fetch` includes it. Until it has run on a machine, the loader leaves the entries out, as it does for any missing file. The finish context shows the tags in the SFX menu and lists each palette role by role.

Two rules:
- **The music follows the story:** muffled at the turn, open again at the payoff.
- **The mix is checked:** cues sit 12–20 dB under speech; the `cut_pop` and loudness gates run as today.

MMAudio foley for b-roll comes later, after a licence check.

### 3.6 Source quality
The gold set stored the YouTube copy the downloader picked (`tools/goldset/build.py`: `bv*[height<=1920][ext=mp4]`), which was 1440p H.264 at 1.5 Mbps. The same video has a 4K VP9 stream at about 7.5 Mbps, frame-aligned (checked: 0-frame offset, correlation 0.9999).
- **For evaluation:** fetch the best stream (`bv*` without the mp4/height limits) so the comparison with the pro edit is fair.
- **For clients:** ingest warns when a source is under 0.05 bits per pixel per frame and asks for the camera original (the branch's deblock is the fallback).

### 3.7 Remotion packages to build the kit on (we use only the core, Lottie and fonts today)
The renderer pins Remotion 4.0.538; Remotion's Agent Skills describe 4.0.543. Upgrade first, then add:

| Package | What it gives the kit | Today's equivalent |
|---|---|---|
| `@remotion/rough-notation` | Hand-drawn highlight, circle, underline, strike-through, box and bracket, driven by `progress` (frame-exact) | Hand-written marker and strike in the manual version |
| `@remotion/effects` | About 60 GPU effects on a layer: `glow`, `shine`, `lightLeak`, `zoomBlur`, `chromaticAberration`, `dropShadow`, `paper`, `halftone`, `noise`… plus `createEffect()` | ffmpeg-side shake / rgb_split / light_leak / exposure on the whole frame |
| `@remotion/transitions` | `TransitionSeries` with fade / slide / wipe and overlays at the cut (e.g. a light leak) | 7 ffmpeg transitions |
| `@remotion/motion-blur` | `HtmlInCanvasMotionBlur`: real motion blur on animated text and shapes, the "After Effects feel" of fast moves | None |
| `@remotion/layout-utils` | `fitText` / `measureText`: text never overflows its band (the manual version found its overflow by eye) | None |
| `@remotion/shapes`, `@remotion/paths`, `@remotion/noise` | Arrows, rings, pies, draw-on SVG paths, organic drift | None |
| `@remotion/video-matting` | Subject separation (`modnet` for people): text behind the speaker, background blur, effects on the subject only | Our own `matte` stage for the behind-title |
| Zod schema + `calculateMetadata` | `beats.json` as typed, validated props | Untyped props JSON |

**How others drive Remotion.**
- **Agent Skills.** Remotion's official Agent Skills, 28 rule files launched in January 2026, are now the supported way to give an agent Remotion knowledge. Remotion's hosted MCP server was shut down in October 2026.
- **Agent as orchestrator.** Agentic pipelines use the coding agent as the orchestrator, with structured JSON in and a loudness-normalised MP4 out. The open `agentic-remotion-pipeline` scaffold is one example.
- **Studio WebMCP.** Remotion Studio exposes WebMCP tools (inspect and select timeline items, seek, guides) from 4.0.518, but among the major agent harnesses only Codex implements WebMCP so far. Source edits are enough for us.
- **Editable motion.** Studio's editable (`Interactive`) markup would let the owner adjust Claude's motion by hand in Studio, with the next run keeping those edits ("preserve user changes").

### 3.8 Delivery
Cap the delivery bitrate. Grain is temporal noise, and the creator-energetic reels were 65–74 Mbps (309–350 MB) with no cap. Use `-maxrate 20M -bufsize 40M` at CRF 18 (102 MB in the manual run), or lower the grain strength.

## 4. Plan

| Step | Work | Exit condition |
|---|---|---|
| M1 | `beats.json` from compile; the kit extracted from the manual composition (Slam, Strike, MarkerSweep, Underline, TypeOn, Glow, Tiles→Dock, Tracker); delivery bitrate cap; gold downloader fixed to the best stream | The manual xmEnK motion, rebuilt from the kit and reading `beats.json`, renders the same |
| M2 | Claude writes the composition in the finish pass (kit API + examples); sandbox; bundle/render repair loop; fallback to templates | 6 gold reels each get a composition that renders, or fall back cleanly |
| M3 | Alpha-mask geometry checks; timing and beat-coverage checks | 0 overlaps on face, captions or safe zones across the gold set |
| M4 | Sound events from the kit; procedural palette `reflective` + `energetic`; music automation at turn and payoff | Owner listening check: the cues feel tied to the motion on ≥ 5 of 6 reels |
| M5 | Stills critic with rubric (≤ 2 rounds); side-by-side page per run; owner picks recorded | Owner prefers motion over template versions on ≥ 5 of 6 held-out reels |

M1 and M3 are code with tests. M2, M4 and M5 are judged by the owner on the gold set, re-run with the best-quality sources.

### 4.1 Revised after an independent code review and a package spike (2026-11-21); supersedes the table above

**Spike: Remotion 4.0.543 in a scratch project**, rendered headless with `--gl=angle` to ProRes 4444 with alpha, the overlay's format.

| Package or feature | Result |
|---|---|
| `rough-notation` highlight and strike | works |
| `effects` zoom blur + chromatic aberration on text via `HtmlInCanvas` | works |
| `motion-blur` (`HtmlInCanvasMotionBlur`) | real streaks |
| `layout-utils` `fitText` | works |
| `transitions` slide | works |
| `effects` `lightLeak` | **renders opaque**: it can't sit in a transparent overlay over footage |

Two more notes from the spike:
- **Speed:** 180 frames at 1080×1920 in 6.5 s.
- **Chrome download:** the upgrade downloads a newer headless Chrome, which needs `NODE_EXTRA_CA_CERTS`. The overlay subprocess env (`overlay.py`) must pass it, or the browser must be installed ahead of time.

**Review findings that change the plan.** File references are in the review; the main ones:
1. **The motion track belongs in the plan.** It becomes a typed `FinishPlan.motion` (flat fields per kit kind, no free-form `props`, each element tied to an `item`). Compile turns it into a frame-based `Timeline.motion` owned by Remotion; Claude still never writes the timeline (creative_intelligence.md).
2. **Partial re-render would go stale silently.** `rediff` compares only `GLOBAL_KEYS`/`ID_LISTS`, so a motion-only change returns `[]` and the old overlay.mov is kept. `motion` must join `ID_LISTS`, with `start_f`/`end_f` per element. The fix also touches:
   - `field_owners`;
   - `build_props`, `types.ts` and `Overlay.tsx`;
   - `preview.trim`;
   - `story_edit`;
   - the licence gate.
3. **The overlay can't touch footage.** That rules out light leaks on footage, whips, zoom blur or RGB split across a cut, motion blur on footage, background blur or swap, and blurring the speaker under a card. These extend the ffmpeg base (`render.py` transitions and effects already include a screen-blended leak) or a new compositing step. Text behind the speaker supports one window today (`_behind`), and needs N matte windows plus a background mode.
4. **Sound is mixed in the base render, before the overlay.** Cues must be compiled in Python as sfx `AudioClip`s from the kit kinds' fixed timings. Synthesised cues need asset files and licence rows ("self-generated"). "Music muffled at the turn" needs a new field, since `Ducking` only changes volume.
5. **Captions always render.** Kinetic type for a line would show the words twice, so a motion element must be able to hide captions over its span. `keyword_swap` belongs in the caption renderer, and it needs the fonts bundled: only Inter and Plus Jakarta Sans ship today.
6. **QA must learn the motion layer.**
   - `non_caption_mask` counts motion pixels as caption pixels, so `caption_over_face`, `safe_zone` and contrast misfire.
   - The motion layer needs its own rendered pass, like the behind layer, with per-element exemptions for purposeful overlaps (`behind_text`, face callouts).
   - The number check, the proof list and reading speed must read motion text too.
7. **Lists spanning several lines break the one-item rule.** A list built across lines needs a group element (first and last item), and story edits must rebind or drop it.
8. **Custom code has no home today.** In `renderer/src` it changes the renderer fingerprint (every project re-renders); in the workspace it isn't bundled or hashed. The finish call is read-only JSON, so it can't write files. It stays last and needs its own ADR.
9. **Not in the plan:**
   - **reaction cutaways:** multicam and the Track D L-cut;
   - **beat-synced montages:** a change to the cut;
   - **a cost check:** the whole-reel budget is ≤ $2.5 / ≤ 30 min.

**Revised order**, each step judged before the next:

| Step | Work | Exit condition |
|---|---|---|
| **P0 proof slice** (1–2 days) | **Motion end to end:** typed `FinishPlan.motion`, compiled to `Timeline.motion`, wired through rediff and every field list above. About 6 kit kinds in the overlay: number tiles, keyword swap, behind text (single window), icon on noun, marker/strike, kinetic stack. Caption hide over spans; motion boxes in the QA masks. **Engine pieces:** sfx cues compiled from kit kinds; the `list-tips` style with reference examples. **The test:** Claude emits motion in the finish pass on 3 gold reels | Owner's blind side-by-side vs version 6 and the reference: would post ≥ 2 of 3; validator pass rate and cost per reel logged |
| P1 | Remotion upgrade (4.0.543, CA bundle) and the remaining kit (callout line, glass card, big word, tracker, rough-notation set); `keyword-explainer` style; reading/number/proof checks on motion text | ≥ 5 of 6 gold reels render with 0 face/safe-zone overlaps; owner judges |
| P2 | Base layer: N matte windows, background mode (blur/swap), ffmpeg transitions and effects extended (leak, zoom/RGB whip across cuts) driven by the motion track; music filter field | Owner judges the 6 gold reels again |
| P3 | Montage beat type (cuts on music beats); reaction cutaways for multicam (Track D L-cut + a reaction element); language from the brief, never auto-detect | One multicam reel and one montage reel judged |
| P4 | Claude-written custom components: ADR, workspace storage with content hash, sandbox, full overlay re-render on change | Only if P0–P3 leave a gap the owner names |

## 5. Risks

| Risk | Mitigation |
|---|---|
| Generated code fails to bundle or render | ≤ 2 repair rounds, then template fallback; the reel never fails on motion |
| Every reel looks alike (one kit) or style drifts between reels | The style's tokens drive the kit; at most 1–2 custom hero moments per reel; owner picks calibrate the critic |
| Over-animation | The style sets maximum primitives per beat and a "plain" beat with a reason (`creative_intelligence.md` §3.2); the critic flags clutter |
| Sound fatigue | At most one cue per 1.5 s outside the hook; intensity follows the beat; palette by mood |
| Cost and time | The composition is one finish-pass output (more tokens, same call); stills and alpha checks are local renders. Budget ≤ $2.5 and ≤ 30 min per reel |
| Licence of borrowed kit pieces | Each piece passes the licence registry before it ships, like assets |

## 6. Lead review: required additions (2026-11-21)

1. **Sandbox enforced by the tools, not by text scanning.**
   - The import allowlist (`remotion`, `@remotion/*` packages we vet, `./kit`) is enforced in the bundler's resolve config, so any other import fails to bundle.
   - Generated compositions render with the network blocked: no outbound requests from Chromium, and assets only from the project's served folder.
   - A scan of the source for `fetch`, `eval`, `Function(` and `import(` stays as an early, cheap rejection.
2. **A new ADR, written before M2:** "Claude may write render code for the motion layer only".
   - It supersedes the rule that Claude only picks from menus, *for the overlay motion layer*.
   - The cut, audio, captions, QA and delivery stay declarative.
   - It records the sandbox, the fallback and the checks above as conditions.
3. **Licence gate on new pieces.**
   - The `@remotion/*` add-ons are covered by the existing Remotion licence; confirm each package anyway.
   - Code borrowed from the open libraries (Onda, SwiftClip, RVE, Remocn) gets a registry entry first.
   - MMAudio needs both its code licence and its **weights** licence checked before it is used at all.
4. **Known bug to fix in M1:** a picture-only render (`finish_audio=False`) crashes when the timeline has music or SFX, because ffmpeg rejects an unconnected input. Add a test.
5. **Remotion upgrade:** pin the exact version (4.0.543, as the skills describe). Upgrading changes the render fingerprint, so every project re-renders once.
