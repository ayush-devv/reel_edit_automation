# Autonomous correction: diagnose, patch, re-render, prove it is better (proposed, 2026-11-21)

**Status:** proposed, for the owner's review. Docs only; nothing here is built.

**Builds on:**
- `docs/architecture/quality-harness-v2.md` (v2): L5 blind review, L6 decide and fix, dispositions;
- `docs/research/quality-harness-research.md` (research): Q1 on generate–verify, Q4 on QA practice, Q5 on learning;
- `docs/research/gold-run-review-2026-11-21.md` (gold review);
- `docs/architecture/creative_intelligence.md` (concepts reused as Level-3 alternatives).

**Where it sits:** this is programme 3 of the owner's three-programme plan of 21 Nov. The owner scores it 2/10 today and targets 8/10.

## 1. Where we are

**The loop exists in code and did nothing in the gold run.**
- `autofix.run`: render → QA → `verdict.fix_request` → `decide.revise` → full pipeline again, at most `MAX_FIX_LOOPS = 3` times.
- `verdict.decide_verdict` adds a Reviewer issue to the fix request only when `config.REVIEWER_TRUSTED` is set, and it is `False`.
- Gates request fixes only when they are blocking, and almost all are warn-only.
- **Result on the 6 gold reels:** all on Hold, 0 fix rounds run. The 5-reel review counted 22 serious Reviewer issues (blockers + majors), each with a concrete `fix`. None was attempted.

**Even when the loop runs, it is the wrong shape:**

| Today | Problem |
|---|---|
| The fix request is natural language: a list of "Fix: …" lines | Nothing checks that the change made matches the change asked for |
| `decide.revise` returns a **complete new finish plan** and a story patch | Unrelated parts can change (`adjustments.reverted` only warns about owner settings) |
| Every round re-runs the pipeline from the finish stage on | A one-graphic fix costs a full render unless the partial-render diff happens to catch it |
| Accept = "the next verdict" | No before/after comparison, so a fix that adds a new defect is kept |
| Taste notes and mechanical defects take the same path | Self-revision on subjective notes is net negative (research Q1.3) |

**What can be built on:**
- `ReviewIssue` already carries `severity`, `category`, `at`, `fix_target`, `fix`, `evidence` and `confidence` (seen, measured or inferred).
- `GateResult` carries `fixable` and `fix_hint`.
- Plans are versioned in `plan/history/`. Owner hand settings persist (`adjustments`).
- Deterministic story operations exist: `story_edit.reorder`, `story_edit.cut_words`.
- Partial re-render exists: `rediff` and `splice` for overlay spans, an audio-only remux for sound. Track D made J/L and other sound-only changes take the audio-only path.

## 2. Principles

1. **Patch the plan, never the timeline.** The timeline is a pure function of the plans (ADR-0003/0016). A correction is a small typed patch on `story.json` or `finish.json`, followed by recompile. Editing `timeline.json` would bypass validation and provenance, be overwritten by the next compile, and break partial re-render.

   The owner's plan sketches patches against timeline tracks (V2 b-roll, A2 gain). Those map one to one onto plan elements: `broll`, `music.gain_db` and so on. Only the layer changes.
2. **A fix needs an external signal** (research Q1.2–Q1.3). Automatic rounds act on defects that a gate measured or the Reviewer *saw* with evidence. Taste notes produce a competing candidate or a Hold, never a blind self-revision.
3. **Address by stable ids, not positions.** Every defect and patch names story item ids, word indices and element ids (`g01`, `s01`, `p01`, the `jl_cuts` index). Output frames move after every edit.
4. **Every patch declares how it will be verified:** which check must flip, plus the full regression set.
5. **Keep a correction only if it is better.** Re-run every gate, re-review the changed spans, and compare before with after. A regression anywhere means rollback.
6. **Bounded and cheap:** at most 2 rounds per defect, at most 3 overall, a cost cap per reel, and the smallest re-render the diff allows.

## 3. The loop

```
render ──► gates (L4) + blind review (L5) ──► defects (§4) ──► classify risk (§6)
                                                            │
             ┌──────────────── Level 1: code fixer ─────────┤
             │                 Level 2: Claude patch ───────┤
             │                 Level 3: competing candidate ┘
             ▼
 patch (§5) ──► validate (validate_finish/story + verifiers) ──► recompile ──► partial re-render (rediff/splice/audio-only)
             ▼
 re-measure: all gates + review of changed spans ──► before/after comparison (§7)
             ├─ better, no regression ──► accept · new plan version · memory (§8)
             └─ otherwise ──────────────► rollback · next option or Hold with the evidence
```

## 4. The defect contract

One record type, `Defect`. At first, code builds it from gates and Reviewer issues through an adapter, so it needs no new Claude output. Later, the Reviewer schema adds `anchor` and `verify` directly.

| Field | Content | Comes from today |
|---|---|---|
| `id`, `source` | `gate:<name>` \| `reviewer:<issue id>` \| both (the same defect confirmed twice) | GateResult / ReviewIssue |
| `category`, `severity`, `confidence` | v2 L5 categories + style/energy; blocker/major/minor; seen/measured/inferred | ReviewIssue |
| `span` | Output frames `[start, end)` at detection time (for strips and re-review) | `at`, gate `at` |
| `anchor` | Item id + word range, or element id: what to change, valid across edits | **new**: resolved by code from span → timeline provenance (`src.item`, element ids) |
| `observation`, `evidence` | What is wrong; artefact path + measurement | `problem`, `evidence`, gate `detail` |
| `proposal` | An op family from §5 (not free text), with arguments if known | **new**; `fix` / `fix_hint` kept as a hint |
| `verify` | The check that must flip: a gate name, a verifier, or "Reviewer re-review of span" + its question | **new** |
| `risk` | 1, 2 or 3 (§6) | **new**: from category × op family |
| `disposition` | `fix` \| `best_possible(reason)` \| `creative_intent(reason)` (v2 L6) | **new** |

**Merging.** A gate finding and a Reviewer issue on the same anchor and category become one defect with `source: both`. That is stronger evidence, and it prevents fixing the same thing twice.

## 5. Correction operations

Patches are lists of typed ops on the plans. Each op names its target by stable id, carries its own preconditions, and passes the existing validators. The diff of the recompiled timeline predicts the re-render scope before anything is rendered.

| Op | Target | Re-render scope | Typical defect (gold run) |
|---|---|---|---|
| `place_text` (band / zone token / position) | title, graphic, caption zone | overlay span | Title over the eyes; captions jumping 25 % ↔ 58 % |
| `set_gain` / `set_duck` | sfx id, music | audio only | Music over speech; loudness |
| `add_sfx` / `remove(sfx)` | item or cut | audio only | Missing impact on a reveal; SFX clutter |
| `add_broll` (asset from the licence-cleared menu, item, words) | item | base span + overlay | Long static stretch; hook over unrelated b-roll |
| `remove(element)` | graphic, effect, b-roll id | span | Counter with an unspoken number |
| `set_transition` / `set_jl` | the cut after item X | span / audio only | Repeated transition; abrupt sound change |
| `set_layout` | item | base span | Wrong speaker on screen (split screen or the other camera) |
| `set_hold` / ending tail | last item | tail span | Reel ends mid-energy on "in." |
| `trim_words` (`story_edit.cut_words`) | item + word ranges | from the item on | Tangent, filler, a 10 s sentence |
| `reorder` / `swap_line` (`story_edit.reorder`) | story | full | Lost antecedent ("they", "80 *other*…") |
| `fix_text` (proof-list style) | caption/title word index | overlay span | ASR error on screen |
| `replace_candidate` | the whole story or finish plan | full | Weak hook, flat structure (Level 3 only) |

**Who writes the patch depends on the level.**
- **Level 1:** code, with no Claude call. The fixer computes the answer. Examples:
  - the band with the least face coverage for a title (research E2: "compute it, don't prompt for it");
  - the gain that meets the dialogue-to-music target;
  - the hold length that gives a ≥ 0.3 s tail;
  - removing a counter whose number was never spoken.
- **Level 2:** Claude returns a **patch in this op schema**, not a revised plan. Its context is the defect, its evidence strip, the allowed ops for that category and the menus. The validator rejects ops outside the defect's anchor scope, so a b-roll fix cannot also restyle the captions.
- **Level 3:** no patch. A competing candidate goes through §7. Its sources are a concept runner-up from `plan/concepts/` (creative_intelligence.md §3.1) or a fresh story or finish candidate.

**Conflicts.** Each element gets at most one op per round, and higher-severity defects claim first. A Level-1 fix lands before Level-2 work on the same span, so Claude sees the corrected state.

## 6. Risk levels

| Level | Who decides | Examples | Auto-accept? | Rounds |
|---|---|---|---|---|
| **1 · deterministic** | Code | Text over faces and safe zones; loudness and gains; caption zone; ending tail; unspoken counter; a proof-list fix the owner confirmed; cut snapping (`boundaries.snap`) | Yes, if verify flips and nothing regresses | ≤ 2 per defect |
| **2 · AI patch** | Claude patch, code verifies | B-roll for a static stretch; emphasis graphic or SFX on a key moment; transition change; trimming a tangent; speaker-on-screen layout | Yes, if verify flips, nothing regresses, and the before/after review is not worse; otherwise rollback | ≤ 2 per defect, ≤ 3 overall |
| **3 · creative rework** | Competing candidate, pairwise | Hook change; restructure; new ending; different direction | **No.** The winner is proposed to the owner with both versions; never an in-place overwrite | 1 candidate per run by default |

**Trust is earned per category, not switched on globally.** `REVIEWER_TRUSTED` becomes a per-category, per-confidence table filled from owner labels: the Track B calibration and ADR-0033 agreement with n and interval.
- Level 1 needs no Reviewer trust, because the gate measures the defect. This is the part that can be switched on now (v2 P1).
- Level 2 needs `seen` or `measured` confidence in a category whose Reviewer agreement has been earned.
- Everything else becomes a Hold note with its evidence.

## 7. Verification and acceptance

A correction is accepted only when **all** of these hold:
1. **The target is fixed.** The defect's `verify` check flips: the gate passes, the verifier is clean, or the re-review of the span says resolved.
2. **No regression.**
   - Every gate is re-run on the new render. A gate that was passing and now fails, or a new blocker or major in the changed spans, is a regression (research Q1: re-run all gates every round).
   - The owner's hand settings still hold: `adjustments.reverted` must be empty.
3. **Not worse to a viewer** (Level 2 only). A blind pairwise judgement of before vs after on the changed span (±3 s, video strip + audio), in both orders.
   - An inconsistent result is a tie.
   - A tie or a loss rolls back, unless the defect was `measured` and the judge cites no new problem.
4. **Within budget:** a cost and time cap per reel. Cost is reported per round.

**Rollback is cheap:**
- the previous plan version is in `plan/history/`;
- the previous render is kept until acceptance;
- spliced spans can be restored by splicing the old chunk back.

**Escalation.** A defect that fails twice, or that has no op family, goes to the owner with its strip and both attempts. "Correctly escalated" is a metric (§9), not a failure.

## 8. Correction memory

Each attempt writes one row to `qa/corrections.jsonl`:
- defect class and anchor context: client, genre, register, scene purpose when creative_intelligence.md §3.2 exists;
- the op;
- the outcome: verified, rolled back, owner accepted, or owner rejected;
- cost.

What happens to that data:
- **Client preference.** A correction the owner accepts on 2 or more reels of the same client becomes a one-line client preference, retrieved by genre and brief (research Q5, CIPHER-style). One acceptance is never a rule.
- **House-style rule:** only when the owner promotes it.
- **Engine rule:** only through `reel improve` against the regression suite, never directly. Example: "explainers in this register get b-roll when a ranked asset exists".
- **Regression cases.** Every owner Hold, and every rolled-back correction, becomes a frozen regression case with project, anchor, defect, and the expected catch and fix (research Q5).

## 9. Metrics and the 8/10 bar

| Metric | Definition | Target |
|---|---|---|
| Fix success | Defects whose `verify` flipped / defects attempted, per level | Level 1 ≥ 95 %; Level 2 ≥ 70 % |
| Regression rate | Accepted corrections later found to have caused a defect | ≈ 0 (each one becomes a regression case) |
| Escalation precision | Escalated defects the owner agrees were not auto-fixable | ≥ 80 % |
| Repeat defect rate | The same defect class on the next reel of the same client | Falling |
| Mechanical defects left at delivery | Clicks, clipped words, wrong captions, text over face (v2 §5) | 0 |
| Rounds / cost / time per reel | — | ≤ 2 / ≤ $2.5 / ≤ 30 min (v2 §5) |

**8/10:** the engine diagnoses, patches, re-renders and verifies most supported defects on held-out reels without regressions, and escalates the uncertain creative ones correctly. Every number is reported with n.

## 10. Phasing

The order follows the owner's roadmap: phase 3 (defect contract and correction planner), then phase 4 (fix-and-verify loop).

| Step | Work | Exit condition |
|---|---|---|
| AC-1 | `Defect` adapter from gates + Reviewer; anchors via timeline provenance; `qa/defects.json` | Every gold-run Hold reason maps to a defect with an anchor and a `verify` |
| AC-2 | Level-1 fixers for the gold-run classes (text placement, gains, tail, unspoken counter, confirmed proof fixes); full-gate re-check; rollback | Gold set re-run: every Level-1 defect fixed or escalated, 0 regressions |
| AC-3 | Patch op schema; Level-2 patches from Claude; before/after pairwise on spans; per-category trust table | Level-2 fix success measured on the gold set + injected defects (n ≥ 10 per class) |
| AC-4 | Level 3 via concept runner-ups (after CI-2); correction memory → client preferences; regression suite | Owner accepts or rejects Level-3 proposals; repeat defect rate tracked |

**Needs from the quality programme:**
- the blind first-pass Reviewer (v2 L5), so `verify` re-reviews are not anchored on gate output;
- owner labels for the trust table.

AC-1 and AC-2 do not need either and can start now.

## 11. Risks and open questions

| Risk | Mitigation |
|---|---|
| Fixes that please a check but not a viewer | Level-2 before/after pairwise; owner labels stay the release gate |
| Partial renders drift from a full render | The equivalence tests exist (splice, audio-only); a full render before delivery whenever more than one round ran |
| The span re-review is anchored by the defect text | Re-review shows the span blind first, then the defect (v2 L5 protocol) |
| Patch ops can't express a needed fix | It escalates, and the miss is logged by category; new ops are added from those counts |
| Cost of extra rounds | Smallest re-render the diff allows; cost cap; Level 1 calls no model |

**Open questions:**
1. **Verify signals for taste-adjacent Level-2 defects** such as a static stretch. Is "the gate `longest_no_change_s` passes" enough, or does it always need the span pairwise?
2. **Several defects in one span.** Patch them together (cheaper) or in sequence (clearer attribution)? Start in sequence, and measure.
3. **Should Level-3 candidates run automatically on every Hold,** or only when the owner asks? Start owner-asked, because of cost.
