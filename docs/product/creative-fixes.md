# Creative fixes from the one-reel test (2026-11-21)

**Status:** being built on `engine/creative-fixes`, cut from `engine/integration` at 2295f01.

**Evidence.** `hubermanlab_xmEnK-WWlUY` was rendered three ways in a scratch copy:

| Version | Code | Result |
|---|---|---|
| Gold run | old code | Hold |
| Integration | new code | Sendable, but still "only captions": 0 b-roll, 0 graphics, 0 transitions |
| Beat-driven test | integration + two prompt changes | 4 b-roll, 5 cards, 3 transitions, 27 visual changes vs 13; longest plain stretch 3.6 s vs 6.8 s |

The beat-driven test was held for one mechanical slip: a b-roll ended 4 frames before a cut.

**Owner's verdict on the beat-driven test:**
- "Good, but the clips aren't relevant enough."
- "There's no After Effects motion."
- "The sound effects don't fit the reel's persona."
- "The pro edit has nothing extra; only its picture is better."

**Out of scope here:** sound-effect mood tags and motion templates. Each needs its own design.

## What is wrong, and the fix

### (a) The b-roll scout never reads the transcript (bug)
**Problem.**
- `stock.SCOUT_PROMPT` and its persona tell the scout to read `tables/summary.md` "for what the talk is about".
- That file holds only metadata: fps, palette, the proof list and on-screen text. None of the words.
- On the test reel the scout guessed from the two unconfirmed names in the proof list, Stanford and Vanderbilt, and searched for "university campus walkway" and "scientist pipetting lab".

**Fix.**
- The scout reads `tables/script.md`, the transcript.
- It writes one or two searches per beat of the talk (hook claim, each point, turn, payoff), each a filmable picture of the beat's idea. Example: "the pursuit of pleasure… is the secret to rehab" → "slot machine lights spinning".
- It skips the show's intro and outro.
- Limits: 5–8 searches, up to 10 clips (from 5 and 6).
- `moment` quotes the line the search covers.

### (b) Search results are taken without checking they show the search
**Problem.**
- The engine downloads the provider's top 2 results per search.
- On the test reel: "friends laughing around campfire" returned a campfire with nobody there; "phone scrolling late night" returned a phone on a picnic blanket; "person watching sunrise alone" returned a silhouette carrying a double bass.
- The describer wrote accurate descriptions of these clips, and nothing compared them with the search.

**Fix: two filters, no extra Claude call.**
1. **Before download.** Fetch up to 10 candidates per search. Score each by how many of the search's content words appear in the provider's own metadata (Pixabay `tags`; the slug of the Pexels page URL). Rules:
   - a candidate whose metadata names none of them is dropped;
   - a candidate with no metadata is kept (it can't be judged yet);
   - the best 2 per search are downloaded.
2. **After download.** The b-roll describer already looks at each clip's contact sheet. For a stock clip it is now also told what the clip was searched for (search + line), and returns `fits_search`: do the frames clearly show that? A clip with `fits_search: false` stays in `broll/index.json` for the record but is left out of the Editor's menu.

The menu also shows the line each stock clip was searched for, so the Editor can pair the clip with its beat.

### (c) A b-roll that stops just short of a cut flashes the speaker (level-1 auto-fix)
**Problem.** The Editor places b-roll on word spans. When the span ends a few frames before a picture cut, the speaker shows for those frames and then the shot changes. On the test reel that was 0.14 s, a major issue by the Reviewer's judgement.

**Fix, in compile.** It is deterministic: the first level-1 correction (`docs/architecture/autonomous_correction.md` §6).
- A full-frame b-roll that ends ≤ 6 frames before a base cut, or before the next full-frame b-roll, is extended to it.
- One that starts ≤ 6 frames after a base cut is moved back to the cut: the same flash at its head.
- A fix is skipped when the clip's own footage is too short to cover the longer span.
- Picture-in-picture cards are not touched: they never hide the base picture.

### (d) The number check rejects list numbering
**Problem.** The cards "1 · Enjoyment", "2 · Satisfaction" and "3 · Meaning" were flagged as numbers nobody says.

**Fix.**
- A leading list marker is not treated as a claim: "1 ·", "1.", "1)", "#1", "2/3" or "Step 2:" at the start of a title or card.
- Numbers after the marker are still checked.
- Counters are never treated as lists: their number is the claim.

### (e) "Restraint" is the only register
**Problem.**
- The finish persona says "finish it… with restraint… more effects is not better".
- On the test reel that produced 4 punch-ins and 3 soft SFX, with 0 b-roll, 0 graphics and 0 transitions.

**Fix: a shared house style, `knowledge/styles/creator-energetic.json`.** A brief selects it with `"style": "creator-energetic"`.
- **New field.** House styles gain `editor_rules`: a short list of rules printed in the finish context's "House style (follow this)" section, where they replace the default restraint.
- **The rules are the beat map from the test:**
  - the hook gets a kinetic hit;
  - a setup that announces a list shows the list;
  - each point opens with a new image (a numbered card in one consistent style, and/or b-roll that shows the line's idea);
  - the turn gets a transition and a sound change;
  - the payoff gets the reel's strongest emphasis and a hold;
  - no plain stretch longer than 3 s;
  - an unrelated cutaway is worse than none.
- **The style's other fields:** allowed transitions (zoom, blur, dip_to_black, whip), graphic kinds, instant punch-ins up to 1.25.
- **Default unchanged.** The persona and the finish context are byte-identical when no style is named, so every reel without a style keeps its current behaviour and hashes.

### (f) The picture looks worse than the pro edit
**Problem.**
- The gold source is the YouTube copy: 2560×1440 at 1.5 Mbps, about 0.015 bits per pixel per frame.
- A vertical crop of it is already a 1.33× upscale, and punch-ins add up to 1.25× more, so compression blocks are magnified.
- The pro edit was cut from the camera originals.

**Fix, in two parts:**
1. **Cap punch-ins.** Compile caps each punch-in at the scale that keeps the total upscale ≤ 1.5× the source pixels:
   - 1440p landscape → 1.125;
   - 4K → up to the validator's 2.0;
   - unknown size → unchanged.

   The finish context states the cap for the reel's footage, so the Editor plans within it.
2. **Deblock low-bitrate sources.** The base render applies a light `deblock` to clips whose source carries < 0.05 bits per pixel per frame, measured from the source file's size, duration, resolution and fps. It runs at source resolution, before the crop and scale. Camera and phone originals (≈ 0.2 bpp and up) are untouched.

## What changes for existing projects
- **(a)** The scout persona and prompt are in the stock stage's hash, so stock re-runs once per project. That is one cheap Claude call plus searches. New clips then re-run the b-roll describer and the finish pass.
- **(b)** The describer persona and schema are in the b-roll stage's hash, so it re-describes once.
- **(c), (d)** These change only compile and validation. A plan with a near-cut b-roll or list numbering compiles or validates differently.
- **(e)** No change without `"style": "creator-energetic"` in the brief.
- **(f)** `render.py` and `compile.py` change, so every project recompiles and re-renders once. Only low-bitrate sources and over-scaled punch-ins render differently.
- **Merge note:** like Track D, every project's base render re-runs once after merge.

## Tests
- **(a)** The scout is asked to read the transcript.
- **(b)** Candidates whose tags miss the search are not downloaded; untagged ones are; `fits_search: false` clips leave the menu but stay in the index; the menu names the line a clip was searched for.
- **(c)** End 4 frames before a cut → extended. End 8 before → unchanged. Start 3 after → moved. Gap of 5 to the next b-roll → closed. Footage too short → unchanged. Picture-in-picture untouched.
- **(d)** "1 · Enjoyment" and "2/3 Satisfaction" pass; "33% lean mass" against "about a third" is still flagged; a counter is still checked.
- **(e)** The shared style loads and validates; its rules reach the finish context; without a style the finish context does not change.
- **(f)** The cap for 2560×1440 → 1080×1920 is 1.125; unknown size → no cap; the low-bitrate rule; the render graph has `deblock` only for flagged clips.
