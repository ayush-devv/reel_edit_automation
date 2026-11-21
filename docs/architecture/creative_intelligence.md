# Creative intelligence: from a correct reel to a designed one (proposed, 2026-11-21)

**Status:** proposed, for the owner's review. Docs only; nothing here is built.

**Builds on:**
- `docs/architecture/quality-harness-v2.md` (v2): layers L1–L7, style registers, plan verifiers, story best-of-2–3. This doc does not restate them.
- `docs/research/quality-harness-research.md` (research): Q1 on generate–verify, Q2 on judges, Q5 on learning from small label sets.
- `docs/research/gold-run-review-2026-11-21.md` (gold review).
- `docs/architecture/autonomous_correction.md`, its sibling: what happens after a reel is rendered.

**Where it sits:** this is programme 1 of the owner's three-programme plan of 21 Nov (creative intelligence, quality evaluation, autonomous correction). The three form one loop: understand → imagine → plan → render → critique → correct → learn. The owner scores this programme 3/10 today and targets 8/10. A score counts only with measured evidence (§6), not because features exist.

## 1. The problem, in numbers

The 6-reel gold run used code with fixes 1–3 of 21 Nov applied to the real data:
- wrong caption auto-corrections went from 51 to 0;
- proof flags went from 61 to 12 distinct names;
- b-roll is on by default with the saved key.

**What the run produced:**

| Signal | Value |
|---|---|
| Owner verdict | 6 of 6 on Hold: "boring, only captions, captions wrong" |
| Blind pairwise against the pro edit of the same footage | 2 wins, 1 tie, 3 losses (n = 6, interval too wide to call parity) |
| What the finish plans used | 0 transitions, 0 b-roll, 0–2 graphics per reel |
| How the plans were made | 1 story plan and 1 finish plan per reel; no alternatives compared (6 Claude calls per reel) |
| Claude cost per reel | $0.94–1.54 |

**Root cause: the engine never decided what a moment was for.** v2 §1 lists the mechanisms:
- the knowledge is tuned for restraint;
- nothing rewards interest;
- planning works from a transcript and stills.

One more thing sits underneath them. The finish plan is a list of effects attached to words (`punch_ins`, `sfx`, `graphics`…). It has no place to say what a moment should make the viewer feel, so "no b-roll" is never decided. It is simply what an empty list means.

**How the two docs split the work.** v2 makes reels correct and in register: style minimums and verifiers. This programme makes each decision intentional:
- several editorial concepts compete before one is chosen;
- each scene states its purpose and treatment;
- treatments come from techniques whose preconditions are checked;
- references supply measured grammar, not adjectives.

## 2. Principles

1. **Claude plans; code compiles** (ADR-0016, unchanged). Claude never writes frames or timeline JSON. Every new structure is a plan field that the validator checks and the compiler lowers into the existing timeline.
2. **Alternatives only where a verifier can reject them.** Generate N = 2–3 candidates (at most 4) only where code verifiers can reject bad ones, then pick pairwise, judged in both orders. Above about 4, the proxy judge overoptimises (research Q1.1, Q1.6).
3. **Intent and execution are both written, and code checks that they agree.** A scene that claims a graphic but carries none is a plan error. So is a graphic that serves no scene.
4. **Restraint is a recorded decision.** A scene left as the plain speaker shot carries a reason (`creative_intent`, as in v2 L6), so the Reviewer and the owner can disagree with it.
5. **Techniques carry their own judgement:** when to use, when not to, preconditions, and how to tell it worked. Without that, available effects get used because they are available.
6. **References supply measured distributions** (shot length, b-roll share, SFX per minute), never timestamps to copy.
7. **No new agent without a contract.** Concept generation, scene direction and reference analysis are logical subsystems inside the existing story, finish and reference stages. Each gets a separate call only where its output is checked.

## 3. Architecture

```
reference stage ──► reference grammar (measured + structure labels)     §3.4
        │                         │
        ▼                         ▼
 story stage:  concepts ×3 ──► v2 L3 story verifiers ──► pairwise pick ──► story plan     §3.1
        │                                      (runner-ups kept for Level-3 corrections)
        ▼
 finish stage: scene direction (scene specs + concrete elements) ──► consistency verifier ──► finish plan   §3.2
        │                          ▲
        │            technique retrieval per scene (graph + preconditions)                   §3.3
        ▼
 compile (unchanged contract: plan → timeline) ──► render ──► v2 L4–L6 / autonomous_correction.md
```

### 3.1 Concepts: competing editorial strategies

**A concept is a strategy, not three openings of the same cut.** Examples:
- curiosity-led: the surprising claim first, the explanation delayed;
- emotional: a struggle, then tension, then a realisation;
- idea-led: the insight first, then support, then a takeaway.

**Schema.** A new `ConceptPlan` holds one concept. The existing `StoryPlan` becomes the winner's expansion.

| Field | Content |
|---|---|
| `id`, `strategy` | `curiosity` \| `emotional` \| `idea` \| `contrarian` \| `list` \| `story` (open enum, validated) |
| `hook` | Story item + the promise in ≤ 8 words + the opening picture (speaker, b-roll, card) |
| `sequence` | Ordered item ids with a beat label each (setup, tension, insight, payoff…) |
| `arc` | The intended viewer emotion per beat |
| `key_moments` | 1–3 items that must land; these receive treatment first in §3.2 |
| `visual_direction`, `sound_direction` | One line each; the register's ranges apply |
| `ending` | The payoff item and its tail (hold, button line, CTA) |
| `est_s` | From the read-back (`compile.dry_run`), not from Claude |

**Generation.**
- One call returns 3 concepts.
- **Distinctness is checked in code.** Each pair must differ in hook item or in strategy, and share at most 70 % of their kept items. A near-duplicate is regenerated once, then dropped.

**Verification.** Every concept is expanded to a story plan, then:
- `validate_story` and the v2 L3 story verifiers run: antecedent kept, length, hook within 2 s, ending on a sentence end;
- a failing concept gets one repair in the same session, then is dropped.

**Selection.**
- The `pairwise_judge` persona compares surviving concepts in both orders. An inconsistent result counts as a tie.
- It judges against the brief and the register, using each concept's read-back plus frames from its first 3 s (research Q3: the platform's own hook window).
- The winner becomes `plan/story.json`.
- The runner-ups are kept in `plan/concepts/` as ready Level-3 alternatives for correction (sibling doc §4).

**Relation to v2 P4.** This is v2's "story best-of-2–3" generalised from stories to strategies. Build it once, as this.

**Cost.** One concept call, up to 3 pairwise calls and one expansion call per survivor. Expected +$0.4–0.9 per reel, inside v2's ≤ $2.5 target.

### 3.2 Scene direction

**A scene** is one or more consecutive story items with one narrative purpose. The finish plan gains `scenes: [SceneSpec]`, and every concrete element (`graphics`, `broll`, `punch_ins`, `sfx`, `transitions`, `effects`, `jl_cuts`, `layouts`) gains a `scene` id.

| SceneSpec field | Values (validated enums or short text) |
|---|---|
| `id`, `items` | `sc01`, consecutive item ids; scenes cover every item exactly once |
| `purpose` | hook, setup, explain, prove, turn, payoff, cta |
| `viewer_feels` | curiosity, tension, surprise, trust, delight, urgency, calm |
| `picture` | primary (speaker close, wide, split-screen) + secondary (b-roll, graphic, card, none) |
| `motion` | none, punch, progressive reveal, energy (with intensity low/medium/high) |
| `type` | captions only, keyword emphasis, card, counter |
| `sound` | music energy (hold, build, drop, out) + SFX roles (impact, whoosh, riser, none) |
| `transition_out` | cut, J/L, match, dip, whip… (only renderable ones; §3.3) |
| `techniques` | knowledge ids the treatment uses (§3.3) |
| `restraint` | "" or the reason the scene stays plain (principle 4) |

**The consistency verifier is code, run before render:**
- every scene's declared secondary picture, motion, type and SFX role is realised by at least one element carrying that scene id; every element belongs to a scene;
- `transition_out` matches what is at that cut: `transitions`, `jl_cuts`, or a plain cut;
- a scene with no secondary, no motion and no SFX must have `restraint` filled;
- the register's minimums (v2 L2) are counted over scenes, not over the whole reel. For example: "a visual change at least every 2.5 s" becomes a per-scene check that names the scene.

**Why intent and execution live in one plan.** Lowering abstract intent to concrete elements in code would need a second creative engine written in rules. Claude already chooses concrete elements well when it chooses at all. The missing pieces were a purpose and a check, and this design adds both.

**What the Reviewer gets.** The scene list (purpose and feeling) after its blind first pass (v2 L5). It can then ask "did sc04 make you curious?" against an intent that is written down.

**Treatments the renderer cannot draw** (an animated concept graphic, a true match cut) are not dropped silently:
- the validator rejects them with a fix that names the nearest supported technique;
- each rejection is logged to `qa/capability_gaps.jsonl`.

Those counts across the gold set become the asset and technique roadmap. "What to build next" is then measured, not guessed.

### 3.3 Technique knowledge, made operational

The graph already holds 180 techniques (65 story/pacing, 65 colour/type/motion, 50 sound) and 44 anti-patterns. Each has `when_to_use`, `avoid_when`, `uses_capabilities`, `requires` and `evidence_level` (`knowledge/SCHEMA.md` §2). What is missing is operation:

| Add | Meaning | Example (`tech.broll.new_point_new_image`) |
|---|---|---|
| `preconditions` | Machine-checkable facts from perception or the plan | A kept item longer than 4 s; a b-roll asset ranked ≥ threshold for the item's nouns |
| `renderable` | Derived from `capability_status.py`; no hand edits | yes |
| `judge` | The question the Reviewer answers, and the gate that measures it | "Does each new point arrive with a new image?" · `longest_no_change_s` |
| `scope` | Genres and registers it applies to | podcast_clip, talking_head · creator-energetic, premium-explainer |

**Retrieval** happens per scene, not as one library dump:
- the finish context lists, for each scene candidate (each key moment and beat from the concept), the 3–6 techniques whose preconditions hold there;
- the validator rejects a `techniques` id whose preconditions fail, with the failing fact as the fix;
- techniques that are not renderable are listed as "not available", which stops plans asking for them.

**Anti-patterns become verifiers** wherever they are measurable. Examples: the same transition twice in a row; graphics in more than half of the scenes in the podcast-clean register; a punch on every shot.

### 3.4 Reference grammar

`reference.py` already measures pacing, captions and colour from one client reference, and `evalh/style.py` builds style vectors from the gold library. v2 P2 fits style registers to the owner's references. This programme extends the measurement into a decision log per reference: `knowledge/references/<id>.json`, which holds no media.

| Measured (code) | Labelled (one Claude call on transcript + strips) |
|---|---|
| Shot length distribution; cuts per minute | Hook type and promise |
| B-roll share, insert length, insert-to-speech relevance (VQA score, research Q3.4) | Beat structure (setup / tension / payoff) and where it turns |
| Graphic kinds per minute; caption family and animation | Which moments got the strongest treatment, and what it was |
| SFX per minute and their offset from cuts; music energy curve | The ending type |
| Transition types and their spacing; colour stats | — |

**How references are used:**
- The planner receives distributions and labelled patterns retrieved by genre and register: "references of this register put b-roll on 55–70 % of new points, 1.2–2.0 s each". It never receives timestamps.
- The same numbers set the register's ranges (v2 P2) and feed the pacing-vs-reference verifier.
- **Copy guard:** a plan whose beat sequence and treatment per beat match a single reference too closely is flagged. That means more than 80 % of beats with the same treatment, in the same order.

## 4. Data and contract changes, in summary

- **`schemas/plan.py`:**
  - new: `ConceptPlan`;
  - `FinishPlan.scenes: list[SceneSpec] = []`;
  - a `scene` id on every finish element.

  Defaults keep old plans loading. `decide.all_required` makes the fields required for Claude, so every project's finish pass re-runs once: a paid call. The same happened when Track D added `jl_cuts`.
- **`knowledge/graph`:** the `preconditions`, `judge` and `scope` fields, plus a build-time check that every precondition names a known perception or plan fact.
- **New files:**
  - `plan/concepts/*.json`;
  - `knowledge/references/*.json`;
  - `qa/capability_gaps.jsonl`.
- **Unchanged:** the timeline schema, the renderer contract, partial re-render, and the licence gate (asset choice still comes from licence-cleared menus).

## 5. Phasing

The order follows the owner's roadmap: labels → Reviewer → defect contract → fix loop → concepts → scene direction → reference learning. Concepts and scenes come after the evaluation and correction programmes can measure them; otherwise there is no way to tell a better concept from a different one.

| Step | Work | Exit condition | Owner's phase |
|---|---|---|---|
| CI-1 | Reference grammar files; techniques gain `preconditions`/`judge`/`scope`; capability-gap log | Every gold reference measured; ≥ 80 % of graph techniques carry checkable preconditions or are marked "not checkable" | 7 (data prep can start early) |
| CI-2 | Concepts ×3, distinctness check, verifiers, pairwise pick | Picked concept beats the single-plan story in blind pairwise on the gold set (both orders, n reported) | 5 |
| CI-3 | Scene specs, element→scene ids, consistency verifier, per-scene register checks | Every scene has an intent; no scene plain without a reason; register minimums met per scene | 6 |
| CI-4 | Per-scene technique retrieval; anti-pattern verifiers | Capability-gap counts reviewed; ≥ 1 gap closed from data | 6–7 |

## 6. How the score is earned

Scores come from the quality programme (v2 L5/L7) on held-out reels, always reported with n and an interval.

- **8/10 requires all of:**
  - concepts that are measurably distinct;
  - scene intent on every scene;
  - a picked edit that beats the single-plan baseline in blind pairwise on held-out footage;
  - parity or better against the pro edit. Today: 2 wins, 1 tie, 3 losses on n = 6.
- **9/10:** the same, across at least 3 genres and both registers, on unseen footage.
- **Tracked per reel:**
  - concept diversity: pairwise item overlap and strategy spread;
  - share of scenes with treatment;
  - share of plain scenes with a recorded reason;
  - capability-gap counts;
  - cost per reel.

## 7. Risks

| Risk | Mitigation |
|---|---|
| Over-busy reels (the opposite failure) | Restraint as a decision; anti-pattern verifiers; register maxima as well as minima; the Reviewer flags clutter |
| The pairwise judge overoptimises | N ≤ 3; both orders; ties count as no preference; owner labels stay the release gate |
| Six labelled reels can't tune taste | No prompt tuning on taste below about 20 reels (research Q5). CI-2 and CI-3 are judged, not tuned |
| Schema growth makes plans hard to write | Scene specs are short enums; the validator's fixes name the missing element; existing elements are unchanged |
| Intent written to satisfy the verifier, not felt | The Reviewer's blind pass judges the render before it sees the intent; disagreements are logged per scene |
| Cost | +$0.4–0.9 per reel expected; the cost guard enforces the ≤ $2.5 target |

## 8. Open questions

1. **Distinctness threshold.** Is 70 % item overlap the right bar? Check against the owner's judgement of which gold concepts feel different.
2. **Second concept pass at finish.** Should the finish pass also get a best-of-2? The research suggests the story is where alternatives pay. Measure CI-2 first.
3. **Frames for the pairwise pick.** First-3-s frames plus the read-back may be too little evidence to judge an emotional concept. This is an ablation to run on the gold set.
4. **Match cuts.** These need a perception feature (composition similarity between shot ends) that does not exist. Leave them as a logged capability gap until the counts justify building it.
