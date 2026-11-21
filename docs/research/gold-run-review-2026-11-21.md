# Gold run review (2026-11-21)

Evidence from the first full gold-set run: 5 finished reels (Huberman ×2, Diary of a CEO ×3; a sixth was still editing), produced by `engine/licence-gate` code before the 21 Nov fixes. Sources: each project's `qa/verdict.json`, `qa/review.json`, `qa/gates.json`, `qa/pace.json`, `qa/cuts.json`, `log/runs.jsonl` and `state.json`; aggregation script `run_review.py` in the session scratchpad.

## Headline

**5 of 5 reels on Hold.**
- Every reel told a coherent story: the Reviewer called them "strong and tight" and listed 4–6 strengths each.
- Every reel was held for problems a professional would not ship.
- None of those problems was sent back for fixing: the fix loop never ran.

| Reel | Length | Hold reasons | Reviewer issues (blocker / major / minor) | Failed checks |
|---|---|---|---|---|
| Huberman: weight-loss drugs | 64 s | 6 | 0 / 5 / 2 | proof_words (block), numbers, reading_speed, cut_in_word |
| Huberman: happiness | 39 s | 2 | 0 / 2 / 2 | reading_speed, cut_in_word |
| DOAC: Alzheimer's | 121 s | 5 | 0 / 4 / 3 | proof_words (block), reading_speed, cut_pop, cut_in_word |
| DOAC: honeypot (Cz-sb) | 87 s | 8 | 2 / 5 / 2 | proof_words (block), reading_speed, safe_zone, cut_in_word |
| DOAC: sugar (HAXz) | 90 s | 5 | 0 / 4 / 3 | proof_words (block), reading_speed, caption_over_face, safe_zone, cut_in_word |

**Totals.**
- Reviewer issues: 34 (2 blockers, 20 majors, 12 minors).
- By category: captions 9, pacing 9, visual 7, audio 4, story 2, brand 2, hook 1.
- Hold reasons: 22 from Reviewer majors and blockers, 4 from `proof_words`.

## What went wrong, grouped by root cause

| Root cause | Examples (reel) | Count | Fixed on 21 Nov? |
|---|---|---|---|
| **Cut placement** (clipped words, deleted or doubled speech, clicks at joins) | "…st two more", "i-n", "you" half lost (HAXz); clicks at 0:09.25/0:16.83 (Alzheimer's); 3 jump cuts in 1.7 s (GLP) | ~9 | Mostly yes: back-to-back joins and the clean-cut rule snap to quiet points. Cuts between run-together words still need a story change |
| **Caption text accuracy** (ASR errors shown on screen) | "willing to sell THE" ×5, "from the every beginning", "nvidia" lowercase (Cz-sb); "GLP -1s" (GLP) | ~5 | Only the hyphen join. **ASR errors are not addressed** |
| **Over-flagged proof words** (block) | "FBI", "AI", "Chinese", "Alzheimer's" flagged as unconfirmed names | 4 reels | **No.** Common words and well-known names need a dictionary and the brief's vocabulary |
| **Overlay placement** | Title over the eyes (happiness: pushed down by a false text zone); title on the eyebrows (GLP); captions jump 25 % ↔ 58 % of height (Cz-sb) | 4 | Title placement: yes. Caption jumps: partly (false text zones fixed) |
| **Source's own burned-in graphics/captions under ours** | Cz-sb, 5 time ranges | 1 (blocker) | **No.** Needs detect-and-cover or a re-frame when the source carries subtitles |
| **Graphic choice** | Counter with an unspoken 33 %, spinner-like icon (GLP) | 2 | Yes |
| **Story dependencies** | "they" lost its antecedent (happiness); "80 *other* genetic issues" after the comparison was cut (Alzheimer's) | 2 | **No.** Needs a dependency check on the read-back |
| **Pacing** | A 19 s tangent; 10 s for one sentence; 0.8–0.9 s silences after cuts (Alzheimer's, Cz-sb) | 4 | Partly (the clean-cut rule); a pacing gate exists only as numbers |
| **Framing: wrong speaker on screen** | Guest's answer over the host's camera (Alzheimer's); 1 s of the host on a guest line (happiness) | 2 | **No** |
| **Hook choice** | Hook over dark recreation b-roll, not the speaker (Cz-sb) | 1 | **No** |
| **Ending** | Reel ends mid-energy on "in." with no tail (HAXz) | 1 | **No** (a tail/hold rule) |
| **Content risk** | Recut allegation about an identifiable CEO and company (Cz-sb) | 1 | **No.** Needs a brief-level risk check (defamation, medical claims) |
| **Source artefact** | Near-white blank frame at a cut, from the source's own transition (Cz-sb) | 1 | **No.** The `cut_flash` check exists but measured nothing here |

## How the harness itself behaved

1. **The fix loop never ran.**
   - `verdict.decide_verdict` sends Reviewer issues back only when `config.REVIEWER_TRUSTED` (False until calibrated). Code checks are mostly `warn` and never request fixes.
   - The only blocking check, `proof_words`, is the owner's job.
   - So 22 serious issues, each with a concrete `fix` written by the Reviewer, were never attempted. The "bounded fix loop" is designed but inert.
2. **One plan per pass, no alternatives.**
   - Each reel made exactly 6 Claude calls: story, read-back, finish, one finish repair (schema/rules), review, copy.
   - No alternative hooks or cuts were rendered or compared, and no second opinion was asked on the story.
3. **The pro edit was never used as a reference during the run.** `qa/pace.json` shows `reference: null` on every gold reel, although each has a professional final of the same footage. The pairwise comparison only happens after the run, in the eval.
4. **Rubric too thin.** 3 criteria per brief (hook in 2 s, length, genre). It has no criteria for captions accuracy, framing, ending, story dependencies or content risk.
5. **The Reviewer was mostly right.**
   - Spot checks: title, typo, counter, spinner, dangling reference, clicks, burned-in source captions and the slow tangent are all real.
   - It overstated "covers the eyes" (GLP) and repeated ASR-based "clipped word" claims that the audio contradicts (k6 was a breath; "ends" was a stretched timing). Calibration is needed before it can drive fixes, but most of its majors are actionable.
6. **Cost and time.**
   - $0.94–1.54 in Claude calls per reel; 19–73 min wall time (the later ones under heavy machine load).
   - Rendering and QA dominate; Claude decisions take 3–4.5 min.

## Implications for the harness (input to the architecture plan)

- **Turn the measure-only loop into a fix loop.**
  - Mechanical issues (placement, typos, graphics, clicks, endings) should be fixed automatically when the evidence is measured or seen, even before full Reviewer calibration.
  - Taste issues (story, pacing, hook) go to the owner or a second opinion.
- **Add the missing checks:**
  - caption text accuracy (a second transcription or LLM correction against the audio);
  - a common-word dictionary for proof words;
  - source burned-in subtitles;
  - speaker-on-screen;
  - story dependencies (antecedents);
  - ending tail;
  - content risk.
- **Use the gold reference during development runs** (pace, length, hook choice versus the pro edit) and widen the rubric.
- **Explore before committing:** 2–3 hook or story candidates judged pairwise before the finish pass, rather than one plan.
