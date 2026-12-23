# The directed edit: a scene designed per line

Status: built on `engine/director` (style `directed`). Kit styles (`list-tips`, `creator-energetic`) are unchanged.

## Why

The engine's reels looked like the engine. Every cutaway was one of five layouts (`type / list / icon / stat / quote`
scene) filled with the line's words, so the Editor's only real choice was *which template*. The reels we are compared
with design a picture for each line: a mock-up, a mechanism, a diagram that moves. That is not a sixth template; it is a
different division of labour. Templates put the ceiling at whatever the kit's author imagined. Claude can write the
motion design itself, and judge the rendered frames, so the ceiling should be Claude's, with the engine supplying
timing, safety and consistency.

## What changed

```
story → finish ──► DESIGN ──► compile → render → overlay → composite → qa …
        (Editor)   Art Director → Scene Designer ×N → Design Critic ⟲
```

| Role | Decides | Output |
|---|---|---|
| Editor (finish pass, as before) | which lines leave the speaker and the *idea* of each picture | `Scene{kind: custom_scene, concept, text, reveal_words}` in `plan/finish.json` |
| Art Director (1 call) | one look for the reel (6 colours, 3 faces, grain), its motif and motion language, a shot script per scene | `design/art_direction.json` |
| Scene Designer (1 session per scene, 3 at once) | the scene itself, as a React/Remotion component against the studio kit, plus its sound cues | `design/<id>.tsx` |
| Design Critic (≤ 2 rounds) | pass / fix per scene from the **rendered stills**, against a fixed rubric | `design/review_r<n>.json` |

The loop is render-grounded: a designer's code is statically checked, bundled and rendered to stills before anyone
judges it. Build errors go back to the same session (≤ 2 fixes). The Critic sees contact sheets, not code; a "fix"
verdict goes back to that scene's designer together with its own stills.

`design/manifest.json` records, per scene: status, code hash, cues, icons, score. **Compile** reads it: a scene with
status `ok` becomes a `SceneEvent` carrying `code` (the hash), `look` and `icons`; anything else falls back to the kit's
`type_scene` on the same key words. A reel never fails because a design did.

## The studio kit (`renderer/src/studio`)

Designers do not start from an empty file. The kit gives them the parts that make a frame look produced and that are
easy to get wrong: `Shot` (background, slow camera push, vignette, film grain), `Camera` / `Layer` (3D parallax),
`Kinetic` (masked rises, focus pulls, per-word timing), `Draw` (self-drawing SVG paths), `Counter`, `Glass`, `Glow`,
`Particles`, `Spoken` (the scene's own caption), and `useScene()` for word timing: `at("word")` returns the frame a word
is said, so scenes are locked to the voice and re-time themselves after a re-cut. The API a designer reads is
`knowledge/studio_kit_api.md`; `knowledge/studio_examples/` holds finished scenes.

The kit is a vocabulary, not a set of layouts. Adding to it (a new background, a chart primitive, a device frame) raises
every future reel.

## Timing and sound

Designers never see or write absolute times. The design stage compiles a provisional timeline to learn each scene's
length and the frame of every word, and hands those over as props. Sound stays "from the picture": a designer returns
cues (`role` + the word it lands on); compile turns them into the same synthesised palette the kit scenes use.

## Safety: Claude-written code

This is the one place the engine runs code Claude wrote. Containment:

- Static check before anything is bundled (`design.code_issues`): imports only from `react`, `remotion`, four
  `@remotion/*` packages and `@studio`; no `fetch` / `require` / dynamic `import` / `eval`, no `window` / `document` /
  `process`, no timers, state or effects, no external media or URLs, no CSS animation.
- It executes only in Remotion's headless browser, as a pure function of the frame. What leaves is pixels.
- The scene file is hashed into the timeline; the renderer refuses a file that is not the one that was judged, unless it
  still passes the check (so the owner can edit `design/<id>.tsx` by hand and re-run).

The bundler (webpack) does run on the file, on the host. The import whitelist is what stands between a scene file and
host-side code at build time; keep it tight.

## Caching

`design` re-runs when the finish plan, the cut, the personas, the kit or the design model change. Final scene clips are
cached in `render/scenes/` by a hash of their props, which include the code hash and the look.

## Cost and time

Per reel with N custom scenes: 1 art-direction call, N designer sessions (plus repairs), ≤ 2 critic calls. Model:
`REEL_DESIGN_MODEL` (default `claude-fable-5-2`). Kit styles cost nothing extra: with no custom scene the stage is a
no-op.

## Using it

```
reel run <footage> --project <dir> --brief <brief.json>     # brief: "style": "directed"
reel scene-preview <scene.tsx> --props <props.json> --out <dir>   # stills of one scene file
```

## Next

1. Scenes with the speaker inside them (cut-out or framed footage as a layer), so a scene need not leave the speaker.
2. Designed overlays on speaker lines from the same designers (alpha output), replacing the fixed motion kinds.
3. Designed transitions between speaker and scene (alpha in/out), instead of hard cuts.
4. A library of the owner's approved scenes fed back as examples: the house taste, learned.
5. Critic on motion, not just stills (short frame strips at 6 fps around each key word).
