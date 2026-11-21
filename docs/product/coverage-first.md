# Coverage-first editing (engine/coverage, 2026-11-21)

**Status:** built on `engine/coverage` (from `engine/integration` 90911ea + `engine/mk-p0-fixes`), trialled unattended on
the three gold reels. Results in §6.

## 1. The problem, measured

Every reel the engine made by itself showed the speaker's camera for 100 % of its runtime. The P0 trial timelines
(`reel coverage` on them): speaker 100 % of 37.1 / 45.3 / 21.1 s, longest talking-head stretch = the whole reel, 9.7–13.2
picture cuts a minute, 0 cutaways. The owner's reference reels show the speaker 18–39 % of the time and cut 22–41 times a
minute. Their defining move is cutting **away** from the speaker to show each line while the voice carries on.

Stock search rarely helps (the frame check correctly rejects most Pixabay clips; the P0 trial used 0 b-roll), so the
engine needed a picture source it can always produce: **designed full-screen scenes**.

## 2. The metric (`reel/coverage.py`, `reel coverage <project>`)

Computed from `timeline.json`, so the validator (on a compiled plan), the QA gate (on the rendered timeline), the CLI and
the reference table all use one definition:

- **Speaker frame:** the speaker's camera is visible, unblurred, over at least half the frame. Not speaker: full-frame
  b-roll (`br_*` clips), a designed scene (`sc_*` clips), a blurred backdrop (`blur` / `blur_dim`) under a card, an opaque
  full-screen card (`text_card` other than style `clear`). Still speaker: picture-in-picture cards, a dimmed backdrop,
  split screens, cut-outs (the person stays), every overlay graphic.
- **Speaker share** = speaker frames / all frames.
- **Longest talking-head stretch** = the longest run of consecutive speaker frames, in seconds. Jump cuts between speaker
  shots don't break it (the viewer still sees a talking head).
- **Picture cuts per minute:** the picture source changes: a cut between base shots (a seamless join of one take is not a
  cut), or a cutaway's in / out. Base cuts hidden under a cutaway are not seen and don't count.
- **Non-speaker shots by source:** count and seconds per source (scene, broll, backdrop_card, card), plus scene kinds.

`reel coverage <project> [--json]` prints them against the project style's targets. `reel coverage --refs
~/Downloads/reel-decode-*/decoded_timeline.json --write` measures the decoded references (their V1 talking-head track =
speaker frames; their cuts/minute = the decode's PySceneDetect count) into `knowledge/coverage_refs.json`.

The 4.2 "what wasn't checked" report shares the file (`coverage.report` / `lines`); the picture functions are separate
(`picture_coverage`, `ref_coverage`, `targets`, `misses`, `gate`, `plan_issues`).

### Reference table (`knowledge/coverage_refs.json`)

| reference | style it informs | speaker share | longest talking head | cuts / min |
|---|---|---|---|---|
| cyberrshavkat | list-tips | 39 % | 3.00 s | 21.7 |
| fardinpathan | creator-tutorial | 27 % | 4.34 s | 37.6 |
| marcel_grauu | big-word | 18 % | 3.83 s | 41.4 |
| david23garci | keyword-explainer | 76 % | 21.97 s | 16.1 |
| digithronex | keyword-explainer | 78 % | 14.44 s | 12.4 |
| shallu_nishapodcast | podcast-natural | 88 % | 13.40 s | 12.1 |

The first three are the cut-away grammar; the last three keep the speaker on screen and layer graphics on them (or cut to
listeners), so they set no coverage targets.

### Targets (style fields `max_speaker_share`, `max_talking_head_s`, `min_cuts_per_min`)

| style | speaker share ≤ | talking head ≤ | cuts / min ≥ | from |
|---|---|---|---|---|
| `list-tips` | 0.40 | 3.5 s | 20 | cyberrshavkat (39 %, 3.0 s, 21.7), with a little room on the stretch for podcast lines |
| `creator-energetic` | 0.45 | 4.5 s | 22 | fardinpathan / marcel_grauu (18–27 %, 3.8–4.3 s, 38–41), loosened for podcast footage with no product screens |
| default (no style) | — | — | — | no coverage rules, no scenes offered |

## 3. Scenes: a picture source the engine can always draw

`FinishPlan.scenes` (Claude writes them; typed, word-anchored, validated). Each is an **opaque 1080×1920 Remotion clip**
on the picture track, not an overlay:

- `type_scene`: kinetic big type: the 1–4 key words (said in the span) fill the frame in the display face, each drawn as a
  faint outline from the cut in and filling with colour on the frame it is said; the whole line said builds underneath.
- `list_scene`: a numbered list that builds as each point is said (reveal words), the current point bright.
- `icon_scene`: 1–3 icons from the existing Lucide / Phosphor / Noto menu, each popping on its noun, plus a label.
- `stat_scene`: a spoken number counting up inside a ring, landing on the word that says it (checked like a counter:
  the number must be said).
- `quote_scene`: the line in an italic serif, words fading up as said, key words swept with a hand-drawn marker.

Every scene draws the words being said in its own type, so **the overlay captions are hidden over every scene**
(`captions.hidden`, the motion track's mechanism): never doubled, and no caption-contrast failure on a light scene.

**Design system:** the style's caption accent (after footage adaptation) and the answer / problem colours, three
backgrounds (`dark`, `light`, `accent`), three faces (Anton display, Inter, Instrument Serif), all already registered
(OFL fonts, Lucide / Phosphor / Noto icons): no new asset or font, so no new licence rows.

**Pipeline:**
```
FinishPlan.scenes ──compile (reel.compile.scene_events)──► Timeline.designed (SceneEvent: frames, the words said with
     │                                                      relative frames, key words, reveal / count frames, colours)
     │                                                    + VideoClip sc_<id> over [start, end) + Asset scene_<id>
     │                                                      uri = render/scenes/<sha256(props)[:20]>.mov
     ▼
render stage: scene_kit.ensure() → bundle the renderer once → render each missing file (composition `Scene`, ProRes 422 HQ,
exactly its frames) → stamp it with the renderer's fingerprint → the base render lays sc_ clips over the cut like
full-frame b-roll (never colour-corrected) → the voice underneath is untouched
```
- **Edges:** a scene starting ≤ 6 frames after a base cut starts on it; a speaker sliver under 12 frames before the next
  cutaway is covered (the earlier scene runs on); a scene never runs into the next cutaway.
- **Cache and staleness:** a scene's file is named by the hash of its render props (position in the reel excluded), so a
  changed scene gets a new file name → the base's input hash changes → the base re-renders; an unchanged scene is a cache
  hit. A renderer change re-renders every scene (stamp) and joins the base hashes only when the reel has scenes. An accent
  adapted after compile re-names the file (`compile.scene_assets`). Overlay: the caption-hide windows change, so `rediff`
  marks them.
- **Sound:** scenes cue through the motion-cue path (`reel.motion.CUES`, mirrored in `kit/cues.ts`): a whoosh on the cut
  in, a note per list point (rising), a tick per icon, a land on the last key word or the count (+ sparkle), a scratch per
  quote mark. Same clash rule and the cue-under-speech loudness rule.
- **Speaker picture-in-picture over a scene:** not built. `pips` exists, but it plays a b-roll file in a corner; a speaker
  PiP would need the mezzanine cropped to the face and kept in sync across the jump cuts inside a scene's span.

### Remotion practice followed (from the installed `remotion-best-practices`, `remotion-markup`, `remotion-captions` skills)

The skill files carry no licence, so nothing is copied; our paraphrase is `knowledge/scene_kit_motion_rules.md`. In short:
frame-driven `interpolate` / `spring` only (no CSS animation); seconds → frames with the composition's fps; entrances on a
fast-start bezier (0.16, 1, 0.3, 1) or a well-damped spring, drifts on a symmetric ease; clamped interpolations; individual
`scale` / `translate` / `rotate` properties; staggers anchored on the words that say each item; `fitText` with
readability floors (≥ 64 px body, ≥ 120 px key words); layout inside the safe zone and a centred 820 px column; captions
kept with their picture (each scene draws its own words, the overlay's are hidden); a never-still frame (drifting
background, a 3.5 % push-in).

## 4. The picture decision per line

- **`FinishPlan.coverage`**: one entry per story item, in order: `{item, source: speaker | scene | broll | backdrop_card |
  pip, shown_by: [ids], reason}`. The validator checks every line is there and that `shown_by` names elements of that
  source on that line.
- **Finish context** (styles with targets only, `reel.coverage_plan`): "Coverage: show each line": the rule (speaker for
  the hook, emotional moments and the payoff; everything else cuts away; frame-checked stock on concrete nouns; scenes are
  the guaranteed fallback), this reel's budget (speaker seconds allowed, lines longer than the stretch limit marked ⚠, the
  cut count wanted), the reference rhythm of cyberrshavkat, and 11 said → shown pairs from the decodes. The default style
  gets one neutral line ("leave `scenes` and `coverage` empty").
- **Validator:** structure in `validate.validate_scenes` (anchors, lengths 1–6.5 s / list 10 s, never in the first second
  or under a hook title, key words said in order, list / icon reveal words, real icon ids, a stat's {n} and spoken number,
  nothing over a scene: no motion, graphic, b-roll, effect, cut-out, or transition at a cut it covers or touches; never
  three scenes of one kind in a row). Then, on the **compiled** plan (`coverage_plan.coverage_issues`, the same metric as
  the gate), misses of `max_speaker_share`, `max_talking_head_s` or `min_cuts_per_min` are errors whose fixes name the
  stretch, its lines and words, how many cutaways it needs and the word to start the cutaway by.
- **Measured misses on the last round are kept, not fatal:** if after the last fix round the only errors left are those
  three coverage codes, the plan is accepted with them as warnings (logged as `softened` in `log/validation.jsonl`) and the
  `coverage` QA gate reports the miss. Every other error still fails the paid run.
- **QA gate `coverage` (warn)** on reels with a coverage style or scenes: the numbers against the style's targets.

## 5. The creative critic (Reviewer, styles with `creative_review: true`)

The Reviewer's call also returns `creative_summary` + `creative` notes (aspects: show_dont_tell, hook_visual,
rhythm_variety, design_system, motion_quality, scene_fit, clutter), each with a timecode, the still or strip it rests on, a
suggestion and `good` true/false. Its input adds the measured coverage, the scenes, the speaker stretches and the reference
table. The notes go to `qa/creative.json` and `verdict.md`; they never join the verdict's reasons or the fix request, so
they never trigger a revision (quality-harness v2). `qa/review.json` keeps the old `Review` schema; reels without the
style send the old schema and prompt.

## 6. Trial (unattended, 3 gold reels, brief `{"style": "list-tips", "language": "en"}`)

Fresh workspaces, the normal `reel run` of a frozen copy of the branch (`scratchpad/coverage/trial/`, the P0 harness
reused: `run_trial.py`, `post.py`, `measure_cues.py`, plus a preflight that renders one scene before any spend). No hand
edits to plans, motion or output. Sources: the two Huberman sources from the P0 trial (ASR spot-check of the first 20 s:
English); the DOAC source re-fetched with the fixed downloader (`eb076fa`): the P0 copy had an Indonesian dub over
English speakers, the new one is English (checked the same way).

### Iteration 1 (code 08bcfd6, reel 1 only, then stopped)

Reel 1 (Huberman, happiness) met every target on its first unattended run: speaker 39 %, longest talking head 3.5 s,
25.2 cuts/min (6 scenes + 1 b-roll; 1 validator fix round: the first plan showed the speaker 61 % with a 6.9 s
stretch, the fix named the lines and the second plan passed). Cost $2.28, 38.7 min. But it exposed engine bugs, so
reels 2 and 3 were stopped before any Claude spend and everything re-ran from scratch on the fixed code:

| bug (found by) | fix |
|---|---|
| A one-frame flash at the end of every cutaway: over the concatenated base (time base 1/30000) the overlay ended a 1/90000 clip one frame early, so its last frame showed the speaker (Reviewer major; frames 206, 394, 758, 874 measured in the base) | `render.cutaway_overlay`: in reels with scenes the cutaway holds its last frame and is switched on by output frame number. Reproduced with the pinned ffmpeg in a test. Reels without scenes keep the old graph (pinned); **the same lost frame exists in every legacy reel with full-frame b-roll**, see §8 |
| A list's last point on screen 0.4 s ('Meaning', Reviewer major) | list and icon scenes hold 0.9 s past their last reveal |
| A scene snapped back to a base cut was clamped to its own old start (found by a new test) | the next-cutaway clamp looks at the other cutaways only |
| A stack's 1.2 s minimum ran over the next scene's first frames (Reviewer minor) | `compile.clip_to_scenes` |
| Kit: invisible quote marker on accent, small quote type, a list / icon scene that opens empty (critic notes) | kit polish (commit 0a19d87) |

A first iteration-2 launch (0a19d87) was stopped during perception to add the `clip_to_scenes` fix ($0.07 spent, one
stock-scout call); it is not counted.

### Iteration 2 (code 08e159e, all three reels from scratch) and iteration 3 (code 7805740, reel 3 from scratch)

Reel 3's iteration-2 run met every target but exposed one more engine bug (the source cut to the host 5 frames before a
scene, so the host flashed before it: a Reviewer major) and a kit weakness (a 27-character kinetic_stack fitted below
caption size on the payoff: a Reviewer major). Both were fixed with tests (7805740) and reel 3 re-ran from scratch. The
counted runs: reels 1 and 2 from iteration 2 (08e159e), reel 3 from iteration 3 (7805740).

| | speaker share | longest talking head | cuts / min (timeline) | cuts / min (detector on the file) | cutaways | verdict | Reviewer majors | fix rounds | Claude | wall | file | cue vs speech |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **target (list-tips)** | **≤ 40 %** | **≤ 3.5 s** | **≥ 20** | | | | | | | | | |
| Reel 1 · Huberman, happiness | **36 %** | **2.9 s** | **21.7** | 23.3 | 7 scenes, 1 b-roll | sendable | 0 | 1 | $1.80 | 43 min | 18 MB | −14.8 dB (−17.2…−11.5) |
| Reel 2 · Huberman, GLP-1 | **29 %** | **3.1 s** | **25.2** | 23.8 | 8 scenes, 1 b-roll | hold | 1: an irrelevant stock b-roll | 1 | $1.69 | 43 min | 19 MB | −14.4 dB (−17.2…−11.1) |
| Reel 3 · DOAC, Alzheimer's | **35 %** | **3.4 s** | **23.8** | 22.2 | 9 scenes | hold | 1: a stack hid 'pulls the trigger' | 2 | $1.92 | 23 min | 15 MB | −14.9 dB (−17.0…−8.8) |
| P0 trial (same footage) | 100 % | 37.1 / 45.3 / 21.1 s | 9.7 / 13.2 / 11.4 | | none | | | | | | | |
| cyberrshavkat (list-tips model) | 39 % | 3.0 s | | 21.7 | | | | | | | | |
| fardinpathan / marcel_grauu | 27 % / 18 % | 4.3 / 3.8 s | | 37.6 / 41.4 | | | | | | | | |

- **Gate: passed.** All three reels are under the speaker-share and talking-head targets and over the cut rate (measured
  both on the timeline and by the shot detector on the rendered file), and no Reviewer issue is text over a face
  (`caption_over_face`: 0 pages on all three). No plan needed its coverage misses softened.
- **The holds** are the pre-existing `proof_words` gate (unconfirmed ASR words: "GLP", "Alzheimer's") on reels 2 and 3,
  plus the two Reviewer majors above (neither about text over a face, and both §7 weak spots).
- **Validator rounds:** no first finish plan passed. Reels 1 and 3 missed coverage (too much speaker; reel 3 also a
  stretch over 3.5 s, then the cut rate in its second round); reel 2 named a wrong id in its coverage list and key words
  that weren't said. All were fixed in 1–2 rounds by fixes that name the lines and words (iteration 1's reel 1: from 61 %
  speaker with a 6.9 s stretch to 39 % in one round).
- **Cost:** counted runs $5.41; all trial runs including iteration 1 ($2.28), the stopped launch ($0.07) and reel 3's
  iteration 2 ($2.08) $9.84. Under the $3 per-reel stop throughout.
- **Wall time** for iteration 2 is with three reels running in parallel on one Mac (mezzanine and render contend); reel
  3's iteration 3 ran alone (23 min).
- **Frames checked by eye** (stills at 70 % into every scene and between them, at phone size): every scene is legible,
  no caption is doubled over a scene, no speaker sliver at a scene edge after the fixes.
- **Creative critic** (taste notes, shown on the judge page): all three "close to the cyberrshavkat grammar" on coverage
  and rhythm; the gaps it names are in §7 (type that restates the words instead of showing a picture, generic icons, the
  list structure not carried through, the payoff told rather than shown).

Owner judging page: `~/Downloads/reel-coverage-trial/judge.html` (each reel next to its P0 version and the reference,
coverage numbers, the critic's notes, would post / wouldn't post with a reason, JSON export). Gallery section added to
`~/Downloads/reel-gallery/index.html`.

## 7. What is still weak

From the stills I checked, the Reviewer's issues and the creative critic's notes on the counted runs:

- **Scenes look templated across reels.** Five layouts, one gold glow, the same entrance in every reel; a viewer who sees
  two of these reels will recognise the kit. The references are hand-designed per line (floating UI cards, product
  screens, a clock face, app-logo rings). Nothing here draws a picture of the *thing* beyond one line icon.
- **Some lines don't suit any scene kind.** A guest introduction ("My guest today is Dr. Arthur Brooks") became a
  type_scene of the name because the 3.5 s stretch limit pushed the last line off the speaker; the payoff should have
  been on the speaker. "A third" was shown as the word THIRD, not as a fraction; "Alzheimer's", the answer, was said over
  a list card and never shown (iteration 2). Emotional turns ("And that's a blessing") went to quote cards where the
  style wants the face.
- **Outline-first type waits too long** when the key word is said late in the span: 1.5–2 s of faint outline before it
  fills (critic, reels 1 and 3). The context now asks for the scene to start ≤ 1 s before its first key word; the
  validator doesn't enforce it.
- **The icon scene's dashed placeholder ring** (added after iteration 1 so the layout is balanced from the cut in) read as
  an empty placeholder for ~3 s when the noun came late (critic, reel 3 iteration 2).
- **Two type languages:** italic-serif quotes next to condensed display type read as two systems (critic, reel 2).
- **The list structure fades after the list scene:** the points' own lines don't come back to "1 / 2 / 3" markers the way
  cyberrshavkat keeps counting (critic, reel 1).
- **Stock b-roll on concrete nouns is not reliable yet:** a clip that passed the frame check (blurred tactile paving with
  a blue smudge) landed on reel 2's key mechanism line (Reviewer major). Scenes carried 96 % of the cutaway time.
  *Fixed on engine/polish, §9.*
- **Hook visual:** the opening second is still the speaker plus captions; nothing visual lands before the words
  (critic, reel 2).
- **Disk:** scene files are ProRes 422 HQ, ~35–80 MB each (~400–600 MB per reel) and are never cleaned; the cache is
  keyed by props, so old versions pile up across revisions. *Unused ones are cleaned on engine/polish, §9.*
- **A kinetic_stack hides the captions over its whole span** even when it shows one word of it: reel 3's payoff stack
  'LIFESTYLE' hid 'pulls the trigger' (Reviewer major). P0 behaviour, not changed (the trial had used its three
  iterations); the fix is to end a stack's caption-hide window at its last stack word. *Fixed on engine/polish, §9.*
- **Inherited caption issues** (P0, not changed here): a joined word ('BODYCOMPOSITION'), a long one-word page past the
  left safe margin, a `mark` sticker under a caption showing the same words.
- **Mezzanine optimisation** (asked for by the coordinator, optional): not done. A 1080×1920 output crops a 1215×2160
  window from the 4K source; a mezzanine scaled to 1920 high would make every punch-in (`punch_cap`) an upscale, so the
  output would not be unchanged, and a `filter_version` bump would rebuild every project's mezzanine. The cheaper safe
  win is the hardware ProRes encoder already supported (`--encoder prores_videotoolbox`), untested here.

## 8. Before merging

- **Paid re-runs:** `FinishPlan` gained `scenes` and `coverage` (left out of the JSON when empty, so old plans dump, digest
  and compile byte-identically), but `schema(FinishPlan)` is in `_finish_hash`: every project re-runs its finish pass
  once. Editing `list-tips.json` / `creator-energetic.json` re-runs those projects' finish pass too (house-style
  fingerprint).
- **QA:** `verdict.py` and `config.QA_GATES` changed (the `coverage` gate, the creative critic): every project's QA stage,
  including its paid Reviewer call, re-runs once. Reels with a coverage style also hash the style, `coverage.py` and
  `creative_critic.py` into QA.
- **Unpaid re-renders:** `render.py` changed (`sc_` clips) → one base re-render per project; the renderer sources changed
  (the `Scene` composition, `cues.ts`) → one overlay re-render per project; `motion.py` (cue table) → one recompile.
- **Output unchanged** for plans without scenes: pinned against 0068ea8 by `test_a_plan_without_coverage_renders_byte_identical`
  (timeline, digest, plan JSON, ffmpeg slice, base render command, overlay slice and props) and by the existing
  `test_legacy_*` pins.
- **A pre-existing bug the trial found, left as it was for legacy reels:** full-frame b-roll loses its LAST frame (the
  speaker shows for one frame at the b-roll's end) because the overlay ends the clip on its last timestamp over the
  1/30000-timebase concatenated base. Reels with designed scenes now use the exact form (`render.cutaway_overlay(...,
  exact=True)`) for scenes and b-roll alike; reels without scenes keep the old graph, because a plan without coverage must
  render byte-identically (pinned). Switching every reel to the exact form is a one-word change (`exact=True`), a base
  re-render per b-roll project, and an update of the `LEGACY` pin for plan "b": recommended, as its own change.
  *Done on engine/polish, §9.*
- **Validation changes for coverage styles only:** a kinetic_stack over 20 characters is refused (`validate_style`), and
  the finish pass must give a coverage list. Cached plans whose only errors are the soft coverage codes stay valid
  (`_finish_valid` ignores `decide.SOFT_LAST`), so a plan kept with a coverage miss never re-buys the finish pass.
- **Trial code versions:** reels 1–2 were counted on 08e159e, reel 3 on 7805740; b28983d after them only moved the
  stack rule behind coverage styles (list-tips behaves the same) and the cache-check fix.
- **Default finish context:** one neutral line about `scenes` / `coverage`.
- **Name clash avoided:** the timeline field is `designed`, not `scenes` (that name is the perception scene-cut dict all
  through the renderers); clip prefix `sc_`, asset prefix `scene_`.
- **Likely conflicts:** `validate.py`, `compile.py`, `decide.py`, `stages/edit.py`, `schemas/plan.py` / `timeline.py`,
  `verdict.py`, `styles.py`, the two style JSONs, `renderer/src/Root.tsx`, `kit/cues.ts` (all additive).

## 9. engine/polish (after the trial, approved by the owner)

Four fixes, code and tests only (no paid calls; `tests/test_polish.py`, fixtures copied from the trial workspaces).

1. **An element that hides the captions shows every word said under it.** `compile.shown_windows`: a kinetic_stack (or
   any kind that hides captions) hides them only while a word it shows is being said; from the first word it doesn't
   show, the captions are back (hide runs under 0.5 s are dropped: a blink). A stack that shows every word keeps its
   old window. Scenes draw every word that starts inside them, including words their edges carry over (trial reel 1's
   first list scene, held 0.9 s past its last point, hid "you need to know the" without drawing it). `close_blinks`: a
   caption gap under 0.5 s that ends where a scene starts is closed and its words open the scene's spoken line (reel 2:
   'and' would have flashed for 6 frames). The validator warns (`motion_hides_words`) with the words and the fix; a
   warning, so cached plans stay valid. Recompiling the trial plans: reel 3's payoff keeps 'Lifestyle pulls the
   trigger.' captioned and the hook captions 'you fear most'; 3 / 4 / 1 scene files of reels 1 / 2 / 3 get new props.
2. **Stock b-roll is judged on what the viewer sees.** The reel centre-crops b-roll to 9:16; reel 2's clip had its yo-yo
   in the outer thirds, so the describer (full 16:9 sheet) saw a yo-yo and the viewer saw paving. B-roll sheets now show
   the reel's window (three 360-px tiles); the describer answers `subject_seen` and `texture`; `broll.fits` (the
   Editor's menu) also needs a clear subject, no texture or whole-frame blur unless the search asks for one, and the
   description naming the search's subject, not just sharing a word with it. The stored yo-yo row still passes the
   text gate; the clip is caught by the crop-aware re-describe.
3. **The exact cutaway overlay is on for every reel** (`render.cutaway_overlay(exact=True)`): legacy reels with
   full-frame b-roll no longer lose the b-roll's last frame. Pins re-pinned on purpose: `test_fx_footage.LEGACY` plan b's
   graph and `PINNED_0068EA8`'s graph (plus its timeline / remotion / props for fix 1's caption windows).
4. **Scene files are cleaned.** After a successful composite, scene renders the current timeline no longer names are
   deleted (never one it names, never anything outside `render/scenes/`, nothing without a readable timeline).
   `reel clean <project>` lists them (dry run) or deletes them with `--yes`.

**What it costs existing projects on their next run:** compile re-runs (unpaid) everywhere; base and overlay re-render
(unpaid) everywhere (`render.py` changed), and b-roll reels differ by one frame at each cutaway end; a new final means
QA and its Reviewer call re-run (paid, once per project). Projects with b-roll or stock re-describe their pool (paid,
one call) and so re-run the finish pass (paid). No plan becomes invalid.
