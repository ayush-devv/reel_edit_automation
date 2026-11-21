# Motion track: implementation spec (P0 foundation + code-only kit), 2026-11-21

**Status:** spec for `engine/motion-kit`. It implements §4.1 of `docs/product/claude-motion-and-sound.md` (the plan revised after the independent review and the Remotion spike). It is the foundation every code-only unblocker needs before it can reach a reel: orbit rings, paths, particles, keyword fonts, icons on nouns, synthesised sound cues, and 3D text later.

## 1. Data flow

```
FinishPlan.motion  (Claude writes; typed, word-anchored, validated)
      │  compile (word_out_frame → frames)
      ▼
Timeline.motion    (frames; owner remotion)
      │  overlay.build_props → props.motion
      ▼
renderer/src/kit/* (one component per kind)  ──► overlay.mov
      │
      └─ compile also emits: sfx AudioClips per kit kind (fixed cue offsets, mood from the style)
                             caption-hide windows (motion elements that replace the caption)
                             motion boxes for QA masks (kit kinds with known geometry)
```

Claude never writes the timeline or frames (creative_intelligence.md). Custom components (P4) are out of scope here.

## 2. Plan schema (`schemas/plan.py`)

`MotionKind` enum, plus one flat `Motion` model; no free-form `props`, per the structured-output rules (plan.py header). Shared fields:
- `id`;
- `kind`;
- `item` (story item id; a list group names its first item);
- `to_item` (`""` for one item);
- `from_word`, `to_word` (global indices inside those items);
- `band`: `upper` | `center` | `lower` | `behind_head`. `behind_head` is the existing single matte window only, until P2.
- `style` (per kind; `""` = the house style's default);
- `reason`.

Kind-specific fields are optional with neutral defaults, and `decide.all_required` makes them required for Claude:
- `text`, `items` (list[str], ≤ 5), `reveal_words` (list[int]), `icon` (iconify id such as `lucide:clock`, or an emoji);
- `mark` (`highlight` | `strike` | `underline` | `circle` | `box`);
- `face` (`script` | `serif` | `condensed` | `display`) and `color_role` (`problem` | `answer` | `neutral`);
- `count` (particles), `hide_caption` (bool).

`FinishPlan.motion: list[Motion] = []`. An empty list keeps old plans valid. Because of `schema(FinishPlan)` in `_finish_hash`, the finish pass re-runs once per project; list that in the merge notes.

### P0 kinds (code only; needed packages are in the `engine/mk-renderer` upgrade)

| kind | What it draws | Packages |
|---|---|---|
| `kinetic_stack` | 1–4 words built word by word, auto-fit to the band; `hide_caption` true by default | layout-utils |
| `number_tiles` | `items` as numbered tiles revealed on `reveal_words`, then docked into a progress tracker until `to_word` | layout-utils |
| `keyword_swap` | Not drawn by the kit: tells the caption renderer to set word `from_word` in `face` with the colour of `color_role` | fonts |
| `icon_pop` | An icon (Lucide / Phosphor / Noto) with an optional ≤ 3-word label, popping on the word | iconify-json |
| `mark` | A rough-notation stroke on a `kinetic_stack`'s word or a caption word | rough-notation |
| `orbit_ring` | Icons or dots orbiting a thin ring around a centre word or the face box | paths, shapes |
| `path_trail` | A glowing dot leading text along a curve | paths |
| `burst` | `count` shapes or emoji flying out and locking into a ring, with motion blur | shapes, noise, motion-blur |

3D text (`@remotion/three`) comes after P0: it needs three.js and a font-to-geometry step.

## 3. Compile (`compile.py`)

- **Word frames:** `word_out_frame(by[from_word], item)` / `(by[to_word], to_item or item, end=True)` gives `start_f`/`end_f`. Kinds have minimum durations, like `GRAPHIC_MIN_US_BY_KIND`.
- **Output:** `Timeline.motion: list[MotionEvent]`, owner `remotion`, with `id`, `kind`, `start_f`, `end_f`, the kind fields, and word frames for `reveal_words` (`reveal_f`). Join `REMOTION_FIELDS`, and `field_owners` (`schemas/timeline.py`).
- **Sound:** each kind has fixed cue offsets, the same table in Python and in `kit/cues.ts`: `land`, `note` per reveal, `whoosh` on dock, `scratch` on a mark, `sparkle`, and so on. Compile appends sfx `AudioClip`s from the synth pack (`engine/mk-sfx`) matching the style's mood. They're ordinary SFX, so ducking, the licence gate and stems work unchanged. A cue clashing with an Editor SFX within 6 frames is dropped.
- **Captions:** `hide_caption` elements emit `Timeline.captions.hidden: list[[start_f, end_f]]`, honoured by `Overlay.tsx`. `keyword_swap` sets `CaptionWord.face` and `CaptionWord.color`. Both are new optional fields.

## 4. Wiring the review found missing (each needs a test)

| File | Change |
|---|---|
| `rediff.py` | `"motion"` in `ID_LISTS`; `captions.hidden` part of the caption comparison. **The test:** a motion-only change marks its span, not `[]` (the stale-overlay bug) |
| `overlay.py build_props` | Pass `motion` and `captions.hidden` / word faces through |
| `renderer/src/types.ts`, `Overlay.tsx` | Render `props.motion` with `kit/<kind>.tsx` above the captions; respect `hidden`; per-word face and colour |
| `preview.py trim` | Cut `motion` like `graphics` |
| `story_edit.py` | `reorder` / `cut_words` keep, rebind or drop motion like graphics, with group elements spanning items handled |
| `licences.py` | Icons and fonts are covered by registry rows (mk-renderer); synth cues by `owned` (mk-sfx) |
| `validate.py` | `validate_motion`: ids; items and words inside items; `to_item` after `item`; per-kind limits (stack ≤ 4 words, tiles ≤ 5, one tracker at a time, ≤ 1 `orbit_ring`/`burst` per 10 s); bands not stacked; no motion during the hook title's band; style allow-list (house style `graphic_kinds` extended to motion kinds) |
| `numbers.py` / `validate.number_checks` | `kinetic_stack` / `number_tiles` / `icon_pop` text checked like graphics (list markers allowed) |
| `qa.py non_caption_mask` | Motion boxes from compile join the non-caption mask, so `caption_over_face` and `safe_zone` stop misfiring; `orbit_ring` / `burst` get a full-band box |
| `qa.py reading_speed`, proof list | Read `kinetic_stack` text |
| `decide.finish_pack` | Lines describing each kind, its fields, when to use it and limits; the reference "said → shown" examples for the chosen style |

### Part B as built (`engine/mk-motion-b`)
- **All eight kinds drawn.** `mark` on a `kinetic_stack` word (its `text` is one of the stack's words, same band, said during the stack) is lowered into the stack's `marks`, like `keyword_swap` into a caption word; otherwise it shows its own text. `orbit_ring` style `face` circles the face box inside a face zone (upper + center bands, the QA box). `path_trail` counts as a designed accent with `orbit_ring` and `burst`: one per 10 s.
- **Cue table** (`reel.motion.CUES`, `kit/cues.ts`, checked equal): stack `land` on its last word; tiles `note` per reveal (rising pitch), `whoosh` 200 ms into each dock; icon `tick`; mark `scratch`; ring `whoosh` + `sparkle` when it closes; trail `whoosh` + `tick` on its last word; burst `land` + `sparkle` when the particles lock. Palette = house style `sound_mood` (default `reflective`); a cue within 6 frames (anchor to anchor) of an Editor SFX or an earlier cue is dropped; refused assets are skipped.
- **`list-tips`** house style: `knowledge/styles/list-tips.json` (editor rules + "said → shown" examples, `sound_mood` energetic, no hook title).

## 5. Tests and exit
- **Unit:** schema round trip with and without `motion`; compile frames and cues; rediff marks motion changes; validator rejects each rule; `story_edit` rebinding; QA mask includes motion.
- **Renderer:** one integration test renders each kind once (still) through `render_overlay` with the real renderer and checks non-empty pixels in the band.
- **Exit (P0):** 3 gold reels edited by the engine in `list-tips` style; the owner judges them blind next to version 6 and the reference.
