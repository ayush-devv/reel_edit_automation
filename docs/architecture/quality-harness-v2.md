# Quality harness v2: from "no mistakes" to "a reel a client would post" (proposed, 2026-11-21)

**Status:** proposed, for the owner's review. **Evidence:**
- the gold-run review: `docs/research/gold-run-review-2026-11-21.md` (6 reels, all on Hold);
- the owner's verdict on those reels: "boring, only captions, captions wrong";
- the quality-harness research: session scratchpad `research/quality-harness-research.md`, with 40+ sources, tagged.

## 1. Why v1 produced boring, wrong reels

v1 was built to **avoid mistakes**, and it never had to **make a reel worth posting**:

| v1 property | Effect seen in the gold run |
|---|---|
| "Good" = the gold set, which is plain podcast Shorts; knowledge tuned toward restraint ("effects are accents, 0–3", "transitions rarely") | 0 transitions, 0 b-roll and 0–2 graphics per reel; the beat pulse always off |
| Rules punish errors and nothing rewards interest | With an empty brief, Claude chose the safe minimum every time |
| Claude plans from a transcript and still frames, and the Reviewer judges from stills | Nobody "watches" pace, motion or energy |
| Fix loop gated on `REVIEWER_TRUSTED=False`; almost every check is a warning | 22 serious, fixable problems found; **0 fix rounds ran** |
| One plan per pass | No alternative hooks or stories compared |
| The Reviewer is handed the gates' conclusions | It repeated false "clipped word" alarms (research: judges anchor on provided findings) |
| Unit tests check code, not reels | "you" → "YOU'D" ×18 shipped with 543 tests green |
| Perception trusted noisy inputs (OCR as vocabulary; Whisper word times as boundaries) | 51 wrong caption corrections; clicks and cuts in breaths |

## 2. Design principles for v2

1. **Quality has two halves, and both are checked:** *correct* (no defects) and *engaging* (fits the target style, keeps visual and audio interest). A dull reel is a defect, like a clipped word.
2. **The target style is explicit.** Every edit has a **style register** (creator-energetic, premium-explainer, podcast-clean) tuned from the owner's reference reels, plus the client's house style and memory.
3. **Measure, then fix what is measurable.** Automatic fix rounds act on defects that a check measured or the Reviewer *saw*. Taste notes trigger a second candidate or a Hold, never a blind self-revision (research Q1: self-revision without an external signal doesn't help objective tasks and hurts subjective ones).
4. **Reject at plan time when possible.** A defect caught before render costs nothing; after render it costs a re-render.
5. **Independent judges.** The Reviewer forms its own observations before it sees the automatic findings, and it judges motion and sound, not only stills.
6. **Humans calibrate; the engine doesn't grade itself.** Owner labels decide which checks and Reviewer categories may block. Taste prompts are not tuned on fewer than about 20 labelled reels (research Q5).
7. **Real reels are the test.** Every change is checked by re-running gold reels and watching them, as well as by unit tests.

## 3. Architecture

```
 brief + STYLE REGISTER + references + client memory/house style
        │
 ┌──────▼──────────────────────────────────────────────────────┐
 │ L1  Perception truth                                        │
 │     ASR → vocabulary (trusted vs seen) ✅  · sound levels ✅ │
 │     forced alignment of kept words (P3) · source-caption OCR│
 └──────┬──────────────────────────────────────────────────────┘
 ┌──────▼──────────────────────────────────────────────────────┐
 │ L2  Generate                                                │
 │     story: 2–3 candidates (P4) → plan verifiers → pairwise  │
 │     finish: style register sets REQUIRED ranges (P2)        │
 └──────┬──────────────────────────────────────────────────────┘
 ┌──────▼──────────────────────────────────────────────────────┐
 │ L3  Plan verifiers (code, before render)                    │
 │     numbers ✅ · counters ✅ · title clear of eyes ✅        │
 │     NEW: references keep their antecedent · text ∩ face for  │
 │     all graphics · style minimums · pacing vs reference ·    │
 │     ending tail · speaker on screen                          │
 └──────┬──────────────────────────────────────────────────────┘
 ┌──────▼──────────────────────────────────────────────────────┐
 │ L4  Render + measure (gates on pixels/audio)                │
 │     cut_clean ✅ cut_pop · loudness · contrast · faces ·     │
 │     NEW: source captions under ours · dull stretch           │
 │     (no visual change > N s for the register)                │
 └──────┬──────────────────────────────────────────────────────┘
 ┌──────▼──────────────────────────────────────────────────────┐
 │ L5  Independent review (blind two-pass)                     │
 │     pass 1: own observations from video strips + audio      │
 │     pass 2: joined to gate results IN CODE                   │
 │     categories: technical · story · STYLE/ENERGY             │
 └──────┬──────────────────────────────────────────────────────┘
 ┌──────▼──────────────────────────────────────────────────────┐
 │ L6  Decide and fix                                          │
 │     measurable/seen defects → auto-fix round (≤ 3), ON      │
 │     taste notes → second candidate or Hold with the note     │
 │     each finding gets a disposition: fix / best possible /  │
 │     creative intent (Netflix QC pattern)                    │
 └──────┬──────────────────────────────────────────────────────┘
 ┌──────▼──────────────────────────────────────────────────────┐
 │ L7  Human + learning                                        │
 │     owner labels + reasons ✅ → frozen regression cases      │
 │     → gate/Reviewer calibration ✅ (blocking earned)         │
 │     daily watch-and-label loop · references per register    │
 └─────────────────────────────────────────────────────────────┘
```
✅ = built on 21 Nov (in `engine/integration`).

## 4. Components

### L1 Perception truth
- **Done:**
  - on-screen text only confirms, never rewrites (51 → 0 wrong corrections);
  - the proof list holds only unknown names (61 → 12 distinct);
  - the sound-level clean-cut rule.
- **P3, forced alignment:** re-time kept words with a forced aligner before compile and QA, so cut points and gates use true word edges (research #1; MFA on clean speech is within about 19 ms). **Licence first:**
  - Montreal Forced Aligner (MIT code; its acoustic models need checking);
  - for Hinglish, Meta MMS is reportedly **CC-BY-NC**, which is not usable for client work; candidates to check are a wav2vec2/CTC aligner with a permissive model, or Whisper's cross-attention alignment.
  - A 20-clip hand-labelled check is needed for Hinglish accuracy, since no published figure exists.
- **Source captions:** detect burned-in subtitles in the source (OCR boxes persistent in the lower third, per shot). Then cover them (blur/plate), or re-frame, or reject that footage window; never caption on top of them.

### L2 Generate
- **Style registers (P2, from your references):** each register is a house style (built today) plus a rules section the Editor must meet. For example, creator-energetic:
  - b-roll or graphics on at least 60 % of new points;
  - a visual change at least every 2.5 s;
  - at least 6 SFX on cuts and reveals;
  - beat pulse on;
  - at least 2 transitions;
  - a caption style from the energetic set;
  - music energy medium or high.

  Ranges are fitted to the reference reels' measured numbers, not invented.
- **Caption styles (P2):** add 4–6 families seen in the references: highlight box, keyword pop, colour per keyword, emoji, bounce/shake on emphasis, word reveal. Allow caption position per composition.
- **Story best-of-2–3 (P4):** two or three story candidates, filtered by the L3 verifiers, then a both-orders pairwise pick against the brief and register. That's one or two extra Claude calls, about $0.4–0.8 per reel.

### L3 Plan verifiers (new checks)
| Check | Rule | Catches (gold run) |
|---|---|---|
| Antecedent kept | A kept line with a reference word (they/it/other/that/this one) whose referent sits in a dropped line → error with a fix | "they", "80 *other* genetic issues" |
| Text ∩ face (all graphics) | Every graphic and title box against the face spans | Title over face (graphics not covered yet) |
| Style minimums | Register ranges (above) → error under the minimum | 0 transitions, 0 b-roll |
| Pacing vs reference | Longest stretch with no visual change ≤ register limit; cut rate within the reference's range | The 19 s tangent, 10 s for one sentence |
| Ending | The last line ends on a sentence end with a ≥ 0.3 s tail or a hold | Reel ending on "in." mid-energy |
| Speaker on screen | When a line's speaker is known, the shot shows that speaker unless the item marks a reaction | Guest's voice over the host's camera |

### L4 Gates (render-time)
- **Kept:** loudness, contrast, reading speed, faces, safe zones, `cut_clean`, `cut_pop`.
- **New:** source captions under ours (OCR on our final against our caption track), and a dull stretch (no visual change for longer than the register limit).
- **Every gate stays warn-only until calibrated** on owner labels (ADR-0033). A blocking gate needs measured agreement.

### L5 Blind two-pass review
- **Pass 1:** the Reviewer watches short **video strips** (2–4 s around each cut and key moment, with the audio waveform) plus contact sheets. It writes its own observations with evidence before any gate result is shown.
- **Pass 2:** code joins its observations to the gate results.
  - A gate-only finding is reported as the gate's, never as the Reviewer's.
  - The Reviewer can dismiss a gate finding with evidence ("breath, not a word").
- **New category: style/energy.** "Visually static for 14 s", "captions monotone", "no b-roll on 5 points" — judged against the register.

### L6 Decide and fix
- **Turn the fix loop on now for measurable defects:** blocking or calibrated gates, plus Reviewer issues with `confidence: seen|measured` in mechanical categories (captions, visual placement, audio, ending). Story, hook and pacing taste notes go to a second candidate or a Hold.
- **Dispositions per finding:**
  - `fix` (auto-fix round);
  - `best_possible` (source limitation, explained);
  - `creative_intent` (the Editor's reason, shown to the owner).

### L7 Human and learning
- **Labels:** each owner label with reasons becomes a frozen regression case (re-run before accepting changes).
- **Calibration:** reports agreement with n and confidence intervals. Blocking is earned per check (ADR-0033 / Track B).
- **Daily loop:** about 15 minutes labelling, fixes, re-run; progress = Sendable rate on held-out reels per register.

## 5. Metrics
| Metric | Target for release |
|---|---|
| Sendable (owner) on held-out reels, per register | ≥ 5 of 6 (ADR-0021) |
| Mechanical defects per reel (clicks, clipped words, wrong captions, text over face) | 0 |
| Style fit vs register (b-roll share, visual-change interval, SFX density, transitions) | within the reference range |
| Pairwise vs reference/pro (both orders) | ≥ parity |
| Fix rounds per reel / Claude cost / time | ≤ 2 / ≤ $2.5 / ≤ 30 min |

## 6. Plan
| Phase | Work | Effort | Needs |
|---|---|---|---|
| **P1 (now)** | Fix loop on for measurable defects; blind two-pass Reviewer with video strips; verifiers: antecedent, text ∩ face for graphics, ending, speaker-on-screen, pacing; gates: source captions, dull stretch | 3–4 days | — |
| **P2** | Three style registers fitted to the references; caption style pack; the Editor and Reviewer see reference strips; style minimums as verifiers | 3–4 days | **your reference reels** |
| **P3** | Forced alignment (licence-checked); source-caption cover or re-frame | 2–3 days | aligner licence decision |
| **P4** | Story best-of-2–3 with pairwise pick; label-driven regression suite; dispositions | 2–3 days | ~20 labelled reels |

After each phase: re-run the gold set in all three registers and label.

## 7. Risks
- **Over-correcting to "busy".** Style minimums are fitted to your references, and the Reviewer flags clutter too.
- **Cost:** best-of-N and two-pass review add roughly $0.5–1 per reel.
- **Small label set:** blocking only when earned; no prompt tuning on fewer than 20 reels.
- **Aligner licence for Hinglish:** may require a different aligner than the research's top pick.
