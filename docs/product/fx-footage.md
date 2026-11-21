# P2: effects on the footage (design, 2026-11-21)

**Status:** design for `engine/fx-footage` (from `engine/motion-kit` 37ebbba). It implements step P2 of
`docs/product/claude-motion-and-sound.md` §4.1. The code review's finding #3 says the transparent Remotion overlay can't
touch the footage: a light leak there rendered as an opaque block. So everything here changes the **base picture**, in
the ffmpeg base render (`render.py`) or in a compositing pass inside the render stage.

Four pieces:
1. designed transitions across cuts;
2. a blurred or dimmed backdrop under cards;
3. speaker cut-outs over a new background, with several behind-the-speaker windows;
4. the wiring and safety around them.

## 1. What the references do (frames in `~/Downloads/reel-decode-*/sheets/`)

| Look | Where | What the frames show |
|---|---|---|
| Light-leak flash at a cut | fardinpathan 5.0–5.6 s, digithronex 9.5 / 15.7 s | A magenta wash, then an orange flare rising from the bottom. It peaks near white with the picture blurred, then dissolves into the next shot. About 0.5 s in all. |
| Zoom-blur + RGB-split whip | fardinpathan 17.9–18.4 s; david23garci "zoom-through to white" | A radial zoom blur that grows over 4–5 frames, with strong colour fringes (red outward, blue inward) at the edges. It hits a dark or white frame on the cut. |
| Whip with motion blur | marcel_grauu (card entrances), david23garci (pills) | A horizontal smear, with the speed easing in and out. |
| White flash | david23garci, digithronex ("white haze dissolve") | A bloom to white that dissolves into the next shot. |
| Graphics over a blurred speaker | fardinpathan 5.6–6.3 s, david23garci portfolio | The whole frame is defocused and darkened, and the card sits on it. |
| Background swapped | marcel_grauu (collage behind the head), david23garci (white room) | The person is cut out with clean edges, and the words sit between the new background and the person. |
| Speaker in a designed world | digithronex | A full-body cut-out on an illustrated world. That needs a full-body shot, which our gold footage doesn't have. |

## 2. Plan schema (`schemas/plan.py`)

Every new field has a neutral default and is **left out of the JSON at that default** (`exclude_if`). So a plan without
fx dumps, digests (`compile._digest`) and compiles exactly as before. `decide.all_required` still makes every field
required in the schema Claude fills.

```
TransitionType += light_leak, zoom_blur            (whip, flash: extended, not duplicated)
Transition += intensity: float = 0   # 0 = the type's classic look (every plan written before P2)
                                     # 0.2–1 = designed: required for light_leak / zoom_blur; on whip = the designed whip
           += color: str = ""        # "#RRGGBB" or "": light_leak tint ("" = warm), zoom_blur bloom at the cut
                                     # ("" = none), flash colour ("" = white)
Backdrop = none | blur | dim | blur_dim
Graphic.backdrop, Motion.backdrop: Backdrop = none   # the base under the element while it is on
CutoutBackground = color | gradient | blur | dark | broll | original
Cutout {id, item, from_word, to_word, background, asset ("" or a b-roll menu id), color ("" = style accent),
        text ("" or 1–4 words drawn between the background and the person), reason}
FinishPlan.cutouts: list[Cutout] = []
```

The existing `light_leak` **effect** (a wash on a word window) stays. The new `light_leak` **transition** is the one
bound to a cut. The legacy `whip`, `zoom`, `blur`, `glitch`, the dips and the overlay `flash` render exactly as before
when `intensity` is 0. That's what `test_legacy_fx_render_byte_identical` pins.

## 3. Timeline (`schemas/timeline.py`), compile

- `TransitionEvent` gets `intensity` and `color`, and `FlashEvent` gets `color`, each left out at its default.
- New ffmpeg-owned lists, each left out when empty and both in `FFMPEG_FIELDS`, so the render hash and the
  picture fingerprint (`stages/edit._video_fp`) see every change:
  - `backdrops: [{id, start_f, end_f, mode, ramp_f}]`, one per element with a backdrop, over the element's frames;
  - `cutouts: [{id, start_f, end_f, background, color, color2, asset, src_in_us}]`.
- A cut-out with `text` also compiles to a `TitleEvent(layer="behind", role="cutout")` over its frames. That is the
  overlay's existing behind layer, now with N windows instead of one.
- Compile clamps a cut-out's frames clear of the transition windows at its item's edges, so a cut-out never sees a
  transition frame.

## 4. Rendering

### 4.1 One mechanism: frame windows that cost only their frames

The existing light-leak effect builds gradients for the whole reel and runs a full-resolution σ30 blur and a blend on
every frame; `enable` only hides the result. P2 uses **segments** instead:
`split → trim [0,a) | trim [a,b) → fx | trim [b,end) → concat`.

- Only the window's frames are processed.
- The trims are frame-exact.
- Nothing buffers: concat drains the segments in order.

Per-clip windows (whip, zoom blur) do the same inside the clip's chain. Most effects are **unrolled per frame**: each
window frame gets fixed numbers (zoom, offset, blur radius), so no per-frame expression evaluation is needed. Windows
are at most 12 frames per side.

### 4.2 Designed transitions (`render.py`)

| Kind | Window | Graph |
|---|---|---|
| `light_leak` | after the concat, centred on the cut: the last ⌊N/2⌋ and first ⌈N/2⌉ frames, N = 8–24 | Weight w = a smooth bell peaking on the cut. The texture is procedural: `gradients` (radial, 4 warm colours or a tint from `color`), animated, generated at ¼ size only for the window's length, blurred and scaled up. The picture gets a ¼-size Gaussian blur mixed in by w, an exposure lift, and the texture screen-blended at w·intensity. At intensity 1 the peak is near white, as in fardinpathan. |
| `zoom_blur` | per clip: the out-going clip's last ⌊N/2⌋ frames and the in-coming clip's first ⌈N/2⌉, N = 6–14 | Per frame k with weight w: a radial zoom blur, the mean of 6 copies scaled 1 + j·0.035·w. A punch-in of 1 + 0.25·w. Per-plane colour fringes: R scaled up, B down (true radial fringes; a uniform `rgbashift` reads as a glitch). With `color`, the frames nearest the cut bloom into that colour. |
| `whip` (intensity > 0) | per clip, as above, N = 6–12 | Each frame is cut from a mirror-tiled strip three frames wide (hflip, frame, hflip), so the move never shows a border. The out-going shot accelerates out (ease-in, travel up to 1 frame width), the in-coming one decelerates in from the other side. Directional blur (`dblur`) radius follows the speed, with a light chroma offset along the motion at the peak. |
| `flash` + `color` | overlay, unchanged timing | The existing white flash in another colour. |

No clip handles are needed: every window uses the clip's own frames. Audio is never touched: the voice graph is built
from the clips, not from the picture windows. **Real picture cuts only:** see §5.

### 4.3 Backdrop under a card

After the concat and the full-frame b-roll, before the grade's grain and vignette, so grain stays sharp. It covers the
element's frames, with an eased weight ramping over 8 frames in and 8 out.
- `blur`: a ¼-size Gaussian blur (σ 9 at ¼ size, about σ 36 at full size), mixed in by the weight.
- `dim`: brightness −0.28 and saturation −20 % times the weight (`eq`, evaluated per frame).
- `blur_dim`: both.

A `text_card` paints an opaque background, so a backdrop under it would be invisible. The card gets a new style,
`clear`: no plate, white text with a soft shadow, over the base. The validator requires a backdrop under `clear`.

### 4.4 Speaker cut-out (`reel/cutout.py`, a pass inside the render stage)

The matte must come from the rendered frames, so the cut-out is a pass after `render.render_base` and before the
beauty pass, like `beauty.apply`. For each window:
1. **Decode** the window's frames of `base.mov` (RGB, full size).
2. **Matte:** the backend (§7 Sources and choices) at its own resolution, then:
   - a guided filter (`cv2.ximgproc.guidedFilter`) with the full-size frame as the guide, so the edge snaps to real
     image edges;
   - a temporal EMA (α 0.65), with motion-adaptive reset where the frame changes a lot;
   - a 1–2 px choke and a ~1.5 px feather.
3. **Edge colour decontamination:** inside the soft edge, the person's colour is replaced by the colour of the nearest
   solid person pixels, a normalised blur of the person core. This removes the dark ring a black studio leaves around
   the head.
4. **Background:**
   - `color`: flat, the style or brand accent darkened for contrast with white captions;
   - `gradient`: two colours with slow drift and light grain;
   - `blur`: portrait-mode blur, a normalised blur of the frame with the person masked out, so no person halo;
   - `dark`: `blur` at 45 % brightness;
   - `broll`: the b-roll clip, cover-scaled, from its best start;
   - `original`: the frame itself, used only with `text`.
5. **Composite:** background, then a soft contact shadow (the matte blurred and offset 12 px down), then the person,
   then a light wrap (the blurred background bleeding 25 % into the outer edge band). Grain and vignette are
   re-applied to the background only, so it matches the rest of the reel.
6. **Encode** the window as a ProRes chunk in exactly the base's format, splice it in by stream copy (`splice.py`,
   video only), and remux the untouched audio (`-c:a copy`).
7. **Keep** the matte as `render/mattes/<id>.mkv`. The overlay's behind window for this cut-out reuses it, so text
   behind the speaker uses the same edge.

**Quality gate, per window, on the real frames:**
- person share 4–85 %;
- uncertain-edge share (0.1 < α < 0.9) ≤ 6 % of the frame;
- median frame-to-frame IoU ≥ 0.92;
- the face centre (faces.json, through the crop) inside the matte on ≥ 90 % of frames.

If a check fails, that window is **not cut out**: it renders as the plain shot, and `render/cutout.json` records why.
The QA gate `cutout_matte` then fails with a fix ("use backdrop dim on this line, or pick a line where the speaker is
clear of the background"). A bad cut-out never reaches the reel.

### 4.5 Several behind-the-speaker windows

`stages/edit._behind` becomes a list:
- the hook title, which keeps its legacy matte path (`matte.make_matte`) byte for byte;
- one window per cut-out with `text`, which uses the cut-out's matte.

`overlay.composite` takes the list. Each window adds its own behind layer, its matte and a **separately seeked** input
of `base.mov` (ProRes is all-intra, so the seek is exact). It doesn't split and trim one decoded stream, which would
buffer every frame before a late window. With only a hook title the filter string is the same as today (pinned).
`dub.py` passes its single window through the same path.

## 5. Validation (`validate.py`; rules only for new kinds and fields, so cached legacy plans stay valid)

**Transitions** with `intensity > 0` or a new kind:
- **Only at real picture cuts.** The validator refuses one between two items that the compiler joins into one take.
  That is the same clip with the next item starting at the next word (`compile.continuous_join`); in the gold reel,
  k1→k2, k4→k5, k5→k6 and k7→k8a. It also refuses a cut that a full-frame b-roll covers or touches.
- **Frames per kind:** `light_leak` 8–24, `zoom_blur` 6–14, designed `whip` 6–12, `flash` 2–15 (as now).
- **Intensity** 0.2–1 (0 only for the legacy types). **`color`** "" or `#RRGGBB`.
- **Engine caps per reel:** light leak 3, zoom blur 3, designed whip 4, designed transitions 6 in all, and no two
  within 2 s.

**Backdrops:**
- Only on kinds that make sense: `keyword_card`, `text_card`, `counter`, `lottie`, `cta_card`, `kinetic_stack`,
  `number_tiles`, `icon_pop`, `orbit_ring`, `path_trail`, `burst`.
- Not on `callout` (it points at the face), `emoji_pop`, `lower_third`, `progress_bar`, `logo_watermark`,
  `keyword_swap` or `mark`.
- ≤ 6 s each, ≤ 3 per reel. A `text_card` style `clear` needs one.

**Cut-outs:**
- One item, words inside it, 1–6 s, ≤ 3 per reel, never on the hook line's first second.
- No overlap with an effect, full b-roll, a backdrop, a split screen or another cut-out.
- `broll` needs a b-roll id from this reel's menu that the licence gate allows; `color` "" or `#RRGGBB`;
  `text` ≤ 4 words, ≤ 24 characters.
- **Perception** (`cutout_face_issues`, wired where `layout_face_issues` is, at all three call sites): face samples
  over the span show exactly one face in ≥ 85 % of samples. Otherwise "the segmenter would cut out both people / a
  missing person". That is the plan-time refusal; the render-time matte gate above is the backstop.

**Style:** `Style.fx_max: dict[str, int]` lists the footage fx the style allows and the per-reel maximum of each
(`light_leak`, `zoom_blur`, `whip`, `flash`, `backdrop`, `cutout`):
- a key that is absent means not allowed, for the new kinds;
- the existing kinds keep their old rules;
- `validate_style` enforces it.

`list-tips` and `creator-energetic` allow some fx with low caps. **No style, the default, is unchanged:** the finish
context lists the new options only when the style allows them. The schema enum does show the new values to Claude in
every run; a plan without a style that uses them still passes the engine caps (hand edits and Studio).

## 6. Wiring and safety

- **Hashes.** New fields are left out at their defaults, so old plans, timelines, `part()` slices and render commands
  hash as before (pinned by `test_legacy_*`). The cut-out code and the matte model's fingerprint join the render hash
  only when the timeline has cut-outs (the beauty pattern).
- **Partial re-render.** A transition, backdrop or cut-out change alters `part(tl, FFMPEG_FIELDS)`, so the base
  re-renders in full: no stale picture. Overlay changes (flash colour, behind text) go through `rediff` as before;
  `titles` and `flashes` are id lists already.
- **Audio-only path.** No fx adds an input in `audio_only` mode. The cut-out pass runs only after a full picture
  render, and the audio-only path keeps the picture (and so the cut-outs) as it is.
- **QA.**
  - `cut_clean` and `cut_pop` measure audio, which none of this touches.
  - `cut_flash` already skips frames near any `TransitionEvent`.
  - `caption_contrast` is not judged on the bright peak frames of a light leak or a coloured flash (added to the
    verdict's flash windows).
  - Face and safe-zone checks are unchanged; they use the perception face boxes, which don't move.
  - The new gate `cutout_matte` reads `render/cutout.json`.
- **Licences.** No bundled textures: the leak is procedural. Matte model rows go in the registry (§7).
- **Performance.** The whole render stage, cut-out pass included, runs in the existing heavy-render slot. Per-effect
  cost was measured on a real 1080×1920 clip (§8).

## 7. Sources and choices

(Filled in after the survey and the matte spike: what each open source offers, its licence verified at the source,
what we took, and why.)

## 8. Performance

(Measured per effect on a real 1080×1920 clip, in the heavy-render slot.)

## 9. Edge cases

- A shot shorter than the window: the half-window is clamped to the clip, and the weights are computed from the
  clamped length.
- A transition next to a freeze (`hold_f`) or a speed ramp: the window frames are output frames. The chain runs after
  timing, so a whip over a held frame still moves.
- Stacked (split-screen) items: no zoom blur or whip into or out of them (the existing stack rule extended), and no
  cut-out on them.
- Cut-out windows next to a cut are clamped away from the transition windows. A window clamped to under 1 s is
  dropped by compile and reported by the validator.
- No faces.json: the cut-out refuses, with a "no face data" fix.

## 10. What this does not do

- No gl-transitions or WebGL compositing step. The looks above are reachable in ffmpeg at a known cost; a second
  compositor isn't worth its weight yet (§7).
- No moving or scaling of the cut-out speaker (the "designed world" placement). That needs a full-body shot.
- No motion-track `behind_head` band beyond the cut-out text windows. Kit elements behind the head need the kit to
  render into the behind layer, which is a renderer change for P3.
- No double-exposure dissolve or warp shapes (fardinpathan's bending dark shape): both need both clips overlapped,
  which means handles and a change to the cut.
- No music filter field (the plan's P2 line): it is audio, outside this branch's no-audio-change rule.
