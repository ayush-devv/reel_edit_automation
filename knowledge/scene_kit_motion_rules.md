# Motion rules the scene kit follows (coverage-first, 2026-11-21)

Our own summary, in our own words, of the practices the scene kit (`renderer/src/scenes/`, engine `reel.scene_kit`) is
built on. They come from reading the installed Remotion agent skills (`remotion-best-practices`, `remotion-markup`,
`remotion-captions`). Those skill files carry no licence file, so nothing is copied from them: these are paraphrased
rules plus what the reference decodes and our own stills showed.

## Timing
- Every animation is a pure function of the frame: `interpolate()` over an explicit frame range, or `spring()` started on a
  frame. No CSS transitions or keyframe animations: the headless renderer captures frames one by one, so those don't render.
- Times come from the engine, never from the kit: word start frames, reveal frames and the count's landing frame are all
  computed in `reel.compile.scene_events` from the word table. A scene lands each word on the frame it is said.
- Seconds are turned into frames with the composition's own fps (`useVideoConfig().fps`), so a 25 or 29.97 fps reel times
  the same as a 30 fps one.

## Easing
- Entrances use a fast-start, slow-settle curve (`Easing.bezier(0.16, 1, 0.3, 1)`), or a spring with enough damping that it
  overshoots a few percent at most. Bouncy springs only on small, playful pops (icons).
- Slow background drift and the whole-scene push-in use a symmetric ease (`Easing.bezier(0.65, 0, 0.35, 1)`), so they never
  start or stop with a jerk.
- Clamp every interpolation at both ends, so nothing runs past its range on early or late frames.
- Prefer the individual `scale`, `translate` and `rotate` style properties to a combined `transform` string.

## Staggering
- A list builds item by item on the words that name each item; an icon pops on its noun; key words fill in as they are
  said. A stagger is never a fixed delay invented by the kit when the speech gives a better anchor.
- A word that has not been said yet keeps its place (invisible, or as a faint outline), so the line never re-centres as words
  arrive.

## Layout and readability at phone size
- Everything sits inside the platform safe zone (220 px top, 420 px bottom, 130 px right rail, 60 px left) and inside a
  centred 820 px column.
- Text is fitted to its box with `fitText` from `@remotion/layout-utils` and clamped to a floor that still reads on a phone
  held at arm's length: 64 px for body words, 120 px and up for key words, the spoken line at 66 px.
- One focal element at a time: the key words or the visual, with the spoken line underneath as the scene's own caption.
  The overlay captions are hidden over a scene so the words never appear twice.
- A scene is never still: two soft background blobs drift and the whole frame pushes in about 3.5 % over its length.

## Captions where they meet scenes
- Captions belong with the picture they describe. A scene therefore draws the words said over it in its own type (the
  spoken line, or the quote itself), and the engine hides the overlay captions over the scene's frames
  (`Timeline.captions.hidden`). On the speaker's own shots the normal captions carry on.

## Sound
- Every visible move in a scene has its sound placed by the engine on the same frame (`reel.motion.CUES`, mirrored in
  `renderer/src/kit/cues.ts`): a whoosh on the cut in, a note per list point, a tick per icon, a land on the last key word or
  the count, a marker scratch per quote key word.
