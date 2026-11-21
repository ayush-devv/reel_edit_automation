# Quality harness research: making the first reel professional (2026-11-21)

**Scope.** This builds on `research_notes/harness-comparison.md` and `docs/research/{eval-harness-design, self-improvement-design, agent-harness-best-practices, craft-playbook}.md`, plus ADR-0021/0033/0034. It does not repeat them. Already-verified facts from those files are cited in one line as **[repo]**.

**Tags.** [paper] [docs] [eng-blog] [README] [marketing] [user-report] [inference]. "Verified" means I re-read the number on the source page today. Everything else is from the abstract or a search snippet.

**Repo correction.** `craft-playbook.md` §3 still marks Timeline-Bench's 0.72× shot-change rate as UNVERIFIED. `harness-comparison.md` §5 verified it on 2026-11-20 (0.72× shot-change rate, 1.5× longest static shot, κ ≈ 0.15 per edit). The playbook note is stale.

**Failures this file targets** (from the first 5/5 Hold run):
- **E1** clicks at cuts
- **E2** titles over faces
- **E3** an unspoken statistic on a counter
- **E4** a caption typo
- **S1** a cut aside that a later pronoun depends on
- **S2** a 19 s slow stretch
- **J1** the Reviewer inherited false alarms from the gates (ASR timings stretched over pauses)

---

## Q1. Generate–verify architectures

**Findings**
1. **Repeated sampling pays only with a reliable verifier.**
   - Coverage keeps rising with N: SWE-bench Lite went from 15.9% at 1 sample to 56% at 250 (verified).
   - Without an automatic checker, majority vote and reward-model selection "plateau around 100 samples" (verified, §4.1).
   - Source: https://arxiv.org/html/2407.21787v3 [paper]
2. **Self-correction without external feedback does not help, and can hurt.**
   - Intrinsic self-correction fails on reasoning and sometimes degrades it; it helps only for style or appropriateness. https://arxiv.org/abs/2310.01798 [paper]
   - A TACL survey found no prior work showing successful self-correction from prompted-LLM feedback on general tasks. It works "when reliable external feedback is available". https://arxiv.org/abs/2406.01297 [paper]
3. **On subjective tasks LLM revision is net negative.**
   - Reflection behaves like "neutral re-generation indistinguishable from re-sampling" on objective tasks, and moves *away* from the target on subjective ones.
   - It degrades even good human-written inputs, which puts the failure in the revision step itself.
   - Source: https://arxiv.org/abs/2607.28908 (2026-07) [paper]
4. **Gains diminish with each round.** Self-Refine reports "diminishing returns … as the number of iterations increases". Its example rises 29.0 → 49.7 over 3 iterations. https://arxiv.org/pdf/2303.17651 [paper]
5. **External critics turn LLM plans into correct plans.**
   - In LLM-Modulo, a generator is vetted by external verifiers before anything is output.
   - GPT-4o on TravelPlanner went from 8.3% to 23.89%, and on Natural Plan from 3.43% to 40%.
   - Sources: https://arxiv.org/abs/2411.14484 and https://arxiv.org/abs/2402.01817 [paper]
6. **Best-of-N against a proxy judge overoptimises.** True reward rises and then falls as N grows, and HedgeTune picks an N that stops before the "hacking threshold". https://arxiv.org/abs/2506.19248 (NeurIPS 2025) [paper]
7. **Images: random search plus best-of-N is a strong baseline.**
   - It was the best strategy in https://arxiv.org/pdf/2501.09732 (CVPR 2025) [paper].
   - Reflect-DiT, which feeds VLM critique back to the generator, beat best-of-2048 from a larger model at about the latency of best-of-20. https://arxiv.org/html/2503.12271v1 [paper]
   - RL-trained VLMs are weak self-verifiers in best-of-N. https://arxiv.org/pdf/2506.17417 [paper]

**Implications for our harness**
- **Fix rounds should be driven by gates, not by the Reviewer's taste.**
  - Spend the 3 auto-fix rounds only on defects with a measurable external signal: a cut-boundary RMS spike, a face-box ∩ text-box overlap, a number missing from the transcript, a caption-vs-ASR diff.
  - For subjective Reviewer notes (pacing, story), don't run a revise loop. Re-sample and select, or Hold with the note. This follows findings 2 and 3 [inference].
- **Plan-level verification is the cheapest lever, and we already own it.** Add verifiers for story dependency (Q6), claims and numbers, and text-over-face *before* render. That is LLM-Modulo applied at the stage where a fix costs no render.
- **Best-of-N belongs at the story plan, with N = 2–3.**
  - Only where a code verifier can reject candidates: dependency violations, longest gap, hook timing.
  - Then a pairwise judge picks between survivors. Don't go past about 3–4, because the proxy judge will overoptimise (finding 6) [inference on N].
- **Cap fix rounds at 2 for any one gate. Re-run all gates every round**, so a fix that breaks another gate counts as a regression.

---

## Q2. LLM/VLM-as-judge for video and creative quality

**Findings**
1. **Video-edit judges are weak on single reels, useful in aggregate.**
   - Timeline-Bench VLM panel: κ ≈ 0.15 per edit (human–human 0.14), ρ = 0.93 across agents; single human judgments α ≈ 0.10. [repo, verified 2026-11-20]
   - EditDuet: a pairwise judge on keyframe grids matched human–human agreement (80.6% vs 78.7%). [repo]
2. **Pairwise vs pointwise is not settled, and each wins somewhere.**
   - MLLM-as-a-Judge: GPT-4V reached 0.773 agreement on pair comparison (non-tie) but 0.490 on scoring. "Huge gap" on scoring and batch ranking; hallucinated and inconsistent judgments persist. https://arxiv.org/abs/2402.04788 (ICML 2024) [paper]
   - Under distractors, pairwise preferences "flip in about 35% of the cases, compared to only 9% for absolute scores" (verified). https://arxiv.org/abs/2504.14716 [paper]
3. **Judges anchor on cues they are given.**
   - "Substantial cue-anchored rationalization under label and placebo perturbations."
   - A *proof-before-preference* protocol (lock criterion-wise evidence, then score, then rank) "markedly improves cue invariance".
   - Source: https://arxiv.org/abs/2605.23970 (2026-05) [paper]
   - Rubrics and reference answers given as auxiliary context induce biases whose magnitude scales with task complexity. https://arxiv.org/abs/2509.03419 [paper]
4. **Self-preference is real and tracks self-recognition.** It is linear in how well the model recognises its own outputs. https://arxiv.org/abs/2404.13076 (NeurIPS 2024) [paper]
   - Long chain-of-thought before the verdict mitigates the harmful part. https://arxiv.org/html/2504.03846v3 [paper]
5. **Panels help only if every member is competent.**
   - PoLL: 3 smaller judges from different families beat one GPT-4 judge at 7–8× lower cost. https://arxiv.org/abs/2404.18796 [paper]
   - For video LLM judges, adding less reliable judges "does not necessarily improve" accuracy and "can introduce noise". https://arxiv.org/abs/2503.05977 [paper]
6. **Purpose-built video scorers are generative-video metrics, not editing metrics.** VideoScore2 reaches 44.35 accuracy in-domain and 50.37 out of domain, scoring visual quality, alignment and physics; there is no pacing or story dimension. https://arxiv.org/abs/2509.22799 [paper]
   - Uniformly sampled frames miss transient defects; motion-salient sampling finds more of them. https://arxiv.org/html/2601.20297 [paper]
7. **Calibration practice.**
   - Use binary pass/fail. Start around 30 labels and "keep going until … no new failure modes"; aim for "about 100 examples per failure mode"; "below 60 examples, the confidence intervals are often too wide".
   - Report TPR and TNR separately, not raw agreement. Freeze the prompt, then run once on a held-out test set. Three prompt iterations reached >90% agreement with the expert (all verified).
   - Source: https://hamel.dev/blog/posts/llm-judge/ [eng-blog]
   - Criteria drift: criteria cannot be fully fixed before humans grade outputs. https://arxiv.org/abs/2404.12272 (UIST 2024) [paper]
   - Prediction-powered inference corrects a judge's aggregate estimate using a small human-labelled set, and a worse judge gives wider intervals rather than invalid ones. https://arxiv.org/pdf/2605.31278 and https://arxiv.org/html/2511.21140v3 [paper]

**Implications for our harness**
- **J1 is anchoring by construction. Blind the Reviewer to gate findings.**
  - Pass 1: the Reviewer sees only raw evidence (frames, cut strips, transcript with *aligned* timings) and writes timecoded observations, which are locked.
  - Pass 2: code joins those observations to the gate results. A gate finding the Reviewer didn't independently confirm stays a gate-only warning and never becomes a "Reviewer-confirmed" Hold reason.
  - This is proof-before-preference (finding 3).
- **Resolve the repo contradiction by use** [inference from findings 1–2]:
  - **pairwise, both orders, inconsistent = tie** for *ours vs pro* and for N-candidate selection;
  - **pointwise binary checklist** for the Sendable gate, which has no comparison partner and must resist distractors.
  - Update `eval-harness-design.md` §5.7 accordingly.
- **Give the judge numbers, not adjectives.** Next to each sheet, put the cut rate, the longest no-change stretch, LUFS and the per-cut click energy. Sample frames around cuts and motion peaks, not uniformly (finding 6).
- **Label budget.**
  - 30 Hold/Sendable labels finds failure modes; about 60 or more is needed before trusting a TPR/TNR.
  - Today's 5 labels are failure-mode discovery, not calibration. Track TNR (catches bad) separately from TPR (passes good).
- **No panel of weak judges.** If you add a second judge, use a different strong family, or the same model with a different evidence view (audio-only, text-only). Never a small VLM.

---

## Q3. Objective quality signals for short-form edits

**Findings**
1. **The platform's own hook metric is a 3 s window.**
   - Meta defines `reels_skip_rate` as "the percentage of views from people who skipped during the first 3 seconds of the reel", and marks it "estimated and in development" (verified). https://developers.facebook.com/documentation/instagram-platform/reference/instagram-media/insights.md [docs]
   - YouTube Shorts reports "Viewed (vs. swiped away)". https://support.google.com/youtube/answer/12220281 [docs]
2. **Pacing gap vs pro edits.** Agents cut 0.72× as often as the reference and had a 1.5× longer longest static stretch. Shortformkit's median shot is about 2.3 s and about 25 cuts/min. [repo]
   - Engagement predictors reach SROCC ≈ 0.71 on the 5 s continuation rate: usable to rank, not to gate. [repo]
3. **Audio clarity has a validated non-intrusive proxy.** DNSMOS P.835 reports PCC 0.94 (speech) and 0.98 (background, overall) against human P.835 ratings. These are the developers' own figures. https://arxiv.org/abs/2110.01763 [paper]
4. **B-roll relevance.** VQAScore (the probability a VQA model answers "yes, this image shows <text>") agrees with humans better than CLIPScore, which behaves like a bag of words. https://linzhiqiu.github.io/papers/vqascore [paper]
5. **Caption placement.** In a 40-person eye-tracking study, speaker-following subtitles gave more fixations on relevant image regions and shorter saccades. This is small-sample lab work: Kurzhals et al., CHI 2017. The DOI came from a search index; the publisher page returned 403, so the title was not confirmed on the page. https://doi.org/10.1145/3025453.3025772 [paper]
6. **No public study ties cut rate or caption style to Reels retention with effect sizes.** A 2025 YouTube Shorts VLM-feature study claims "strong correlations" but gives no numbers in its abstract. https://arxiv.org/abs/2512.21402 [paper]

**Implications for our harness**
- **S2: add `longest_no_change_s` as a gate.** Count any visual change: cut, punch-in or b-roll.
  - Threshold is relative to the gold or reference reel: ≤1.5× its value, or about 4 s absolute for talking-head [inference]. That catches the 19 s stretch.
  - Add `words_per_min_kept` and the hook-span speech rate.
- **Score "first 3 s" as its own Reviewer item.** Use the same window Meta measures, with frames at 0, 0.3, 1, 2 and 3 s plus the transcript of 0–3 s.
- **Add DNSMOS OVRL/SIG as a warn gate.** Per reel and per segment, to catch bad voice-enhancement passes. Calibrate on the 6 pro finals first.
- **B-roll gate.** Score VQA-style "does this frame show <noun the speaker says>" for each insert. Low scores go to the Reviewer as evidence, not as an automatic Hold.

---

## Q4. How pros and tools QA a reel

**Findings**
1. **Pros review in two passes.**
   - First, an uninterrupted full-screen watch "as an audience member", taking notes only and targeting pacing and awkward cuts. Then a checklist pass for "specific, tangible errors". https://app.studyraid.com/en/read/55181/2651762/reviewing-the-final-cut-for-errors [user-report]
   - NPR: first impressions "are most similar to the impressions your audience will have". https://www.npr.org/sections/npr-training/2025/05/28/g-s1-67202/how-to-edit-with-your-ears [eng-blog]
2. **Agency checklists split technical QA from content QA.**
   - The content pass covers spelling, captions, logos and claims. The technical pass covers flash frames, audio glitches and safe zones, played on several devices.
   - Sources: https://advids.co/insights/the-quality-control-checklist-for-final-video-delivery and https://www.ecgprod.com/quality-control-drinking-game/ [user-report]
3. **Fix notes carry a disposition.** Netflix QC lets the partner answer each note "Production Will Fix", "Best Possible" or "Creative Intent", and the last two require a written reason. https://backlothelp.netflix.com/hc/en-us/articles/360001531188-Dub-Audio-QC-Netflix-Overview [docs]
4. **Reviewers and approvers are separate roles.**
   - Frame.io/Workfront: reviewers comment and approvers make binding decisions; nothing is approved until every approver approves.
   - Comments are frame-anchored.
   - Source: https://experienceleague.adobe.com/en/docs/workfront/using/review-and-approve-work/document-reviews-and-approvals/frame-wf-get-started [docs]
5. **Revision norms.** Freelance reel gigs typically include 2 revision rounds per video, where a "round" is one batch of feedback, and deliver in 1–2 days. https://contra.com/s/vAPNWPM7-short-form-video-editing [user-report]

**Implications for our harness**
- **Mirror the two passes and keep them independent.**
  - Pass A, "first watch": the Reviewer sees the reel's frames and transcript, with no gate output, and writes gut notes on story and pacing.
  - Pass B, "technical": code gates plus a checklist.
  - This is also the fix for J1.
- **Give every gate finding a disposition**: `fix | best_possible | creative_intent(reason)`.
  - Pro finals that use a style a gate dislikes (for example 1–3-word caption pages) become `creative_intent` exemptions, logged instead of raised again. That turns ADR-0033's false alarms into structured data.
- **Content-QA pass in code.** Extend the existing proof list and number check (see Q6) to every on-screen string: titles and counters as well as captions (E3, E4).
- **Budget for 2 client rounds.** Pros typically include 2; make "≤ 1 round needed" the product's target metric.

---

## Q5. Learning from feedback safely

**Findings**
1. **Small dev sets can't tell variants apart.** A 24-example dev set "cannot distinguish" two prompt configurations: both scored 16/24, but they differ by 8.34 points on a 120-example held-out set (verified). https://arxiv.org/html/2608.00243 [paper]
2. **Reflective optimisers overfit tiny training sets.** With N_train = 30, GEPA's optimised prompts scored 34.0% at test, against 62.4% for the unoptimised seed (verified). https://arxiv.org/html/2607.11944 [paper]
   - OPRO's train scores ran 5–20% above test. [repo]
3. **Learning from user edits.** CIPHER infers a textual preference from each user edit, retrieves the preferences from similar past contexts, and gets the lowest edit cost with short prompts. https://arxiv.org/abs/2404.15269 (NeurIPS 2024) [paper]
4. **Judge criteria can be calibrated from a small labelled golden set** by drafting, filtering and refining criteria against the labels, with no gradients. https://arxiv.org/abs/2309.13308 (LREC-COLING 2024) [paper]
5. **Label counts used in practice.**
   - Start at about 30, trust only after 60 or more, and aim for about 100 per failure mode (Hamel, Q2).
   - Descript uses 100+ cases. [repo]
   - Timeline-Bench needed 2,582 judgments to rank agents. [repo]
   - Decagon reports 20–100 training samples worked best for GEPA. https://decagon.ai/blog/optimizing-gepa-for-production [eng-blog]

**Implications for our harness**
- **With 5–6 gold reels, `reel improve` should not optimise prompts on taste at all.**
  - Restrict it to defect-class rules with an external check. For example: "never place text over a face box", tested against the defect injector with N = 10 or more synthetic cases per rule.
  - Taste and story rules wait until there are 20 or more reels plus a holdout (findings 1–2).
- **Turn owner Hold reasons into regression cases, not prompt edits.** Each labelled Hold becomes a frozen test: a project, the defect and its timecode, and the expected gate or Reviewer catch.
  - It counts toward the defect miss rate, not toward P.
- **Per-client style memory, CIPHER-style.** On each owner or client revision, extract one short preference sentence, store it under the client, and retrieve it by genre or brief.
  - Promote a preference to a client rule only after it recurs on 2 or more reels [inference].
- **Report label counts with every metric.** Show `TNR = 4/5 (n=5, CI wide)` rather than a bare percentage.

---

## Q6. Failure-specific mitigations

**Findings**
1. **Whisper timestamps are unreliable, which matters for E1 and J1.**
   - Whisper's utterance timestamps "can be inaccurate by several seconds".
   - WhisperX fixes this with VAD pre-segmentation plus wav2vec2 forced alignment. Tokens like "£13.60" "cannot be aligned and therefore are not given a timing".
   - Source: https://github.com/m-bain/whisperx [README]; https://arxiv.org/abs/2303.00747 [paper]
2. **Aligner word-boundary error, TIMIT mean absolute error (verified):**

   | Aligner | Error | Median start / end bias |
   |---|---|---|
   | MFA | 19.1 ms | −3 / +2 ms |
   | MMS (torchaudio) | 37.5 ms | +40 / −18 ms |
   | Whisper cross-attention + DTW (what we use) | 41.2 ms | — |
   | WhisperX | 46.9 ms | +60 / +1 ms |
   | stable-ts | 77.5 ms | −22 / −51 ms (ends early) |

   - "CTC aligners consistently start words late"; torchaudio words "start a median 40 ms late and end 18 ms early".
   - MFA is the most precise of the published aligners.
   - These are clean read-speech figures. On landline calls MFA was 36.5 ms, so podcast audio will likely fall between the two.
   - Source: https://arxiv.org/html/2610.17782 (2026-10) [paper]
   - The MMS aligner needs romanised text (uroman), which matters for Hindi. https://docs.pytorch.org/audio/stable/tutorials/forced_alignment_for_multilingual_data_tutorial.html [docs]
3. **VAD choice.**
   - Frame-level MCC: Silero 0.72, WebRTC 0.41, RMS energy 0.11. https://arxiv.org/html/2601.17270v1 [paper]
   - Silero can merge speech across pauses longer than 250 ms; the maintainer calls it a "known limitation". https://github.com/snakers4/silero-vad/discussions/786 [user-report]
4. **Clicks.** Snap edits to zero crossings, and use short crossfades because stereo channels cross zero at different points. Remove DC offset first. https://manual.audacityteam.org/man/select_menu_at_zero_crossings.html [docs]
5. **Dangling references (S1).**
   - Anaphoricity constraint: "for each pronoun included … the pronoun's antecedent is included as well or the pronoun is rewritten". https://arxiv.org/abs/1603.08887 [paper]
   - In extractive summaries, 30% of 1,600 summaries had at least one unfaithfulness issue, with incorrect or incomplete coreference among them. https://arxiv.org/abs/2209.03549 [paper]
6. **Numbers (E3).**
   - NLI and QA factuality metrics under-check numbers: QA-based pipelines' answer extraction "may overlook numerical values". https://arxiv.org/pdf/2503.08890 [paper]
   - "No prior metric specifically isolates numerical hallucination". https://arxiv.org/pdf/2609.33343 [paper]
7. **Text over faces (E2).** Standard practice is to detect faces and text, build saliency/intrusiveness maps, and place overlays at minimum covered saliency with temporal smoothing. https://openaccess.thecvf.com/content_WACV_2020/papers/Hegde_SmartOverlays_A_Visual_Saliency_Driven_Label_Placement_for_Intelligent_Human-Computer_WACV_2020_paper.pdf [paper]

**Repo state, checked in code today**
- **ASR timings.** `perception/asr.py:44` uses `mlx_whisper.transcribe(word_timestamps=True)`, which gives Whisper's cross-attention DTW timings. No forced aligner runs. Silero VAD is in `perception/vad.py`.
- **Cut fades.** `render.py:524` applies 5 ms `afade` at each segment edge. `craft-playbook.md` rule 10 says 30 ms.
- **Cut clicks.** The `cut_pop` gate (`cuts.py`, LPC residual) exists but only warns.
- **Text over faces.** `caption_over_face` (`qa.py:546`) checks captions only. Titles get only a plan-time top-band clash check (`validate.py:536`).
- **Numbers.** `number_unspoken` (`validate.py:453`) exists but is only a warning.
- **Conclusion.** The gaps are mostly in prevention and severity, not detection. The clicks persisted despite the fades, which points at cut *timing*.

**Implications for our harness**
- **E1 and J1: one root cause, one fix.**
  - Re-time every kept word with a forced aligner: MFA for English, MMS + uroman for Hinglish. Keep Whisper only for the text.
  - Treat each pause as aligner end → next aligner start, cross-checked against Silero plus an energy floor.
  - Every gate and the Reviewer consume the *aligned* timings, so stretched words stop producing "dead air" or "mid-word cut" false alarms.
- **Cut placement.**
  - Correct for the aligner first:
    - MFA: no correction.
    - MMS: start −40 ms, end +18 ms.
  - Then pad: out-point = end + 30–80 ms, in-point = start − 30 ms.
  - Whisper DTW word ends (today's input) carry ±41 ms of error, so a 5 ms fade can land on a voiced tail and click.
  - Snap both points to the nearest zero crossing within ±5 ms. Lengthen fades toward the playbook's 30 ms when the point is not in silence.
  - Make `cut_pop` blocking once ADR-0033 calibration allows it [inference on thresholds].
- **S1: a code verifier on the story plan.**
  - Tag each kept line's pronouns and deictics ("that", "this one", "he", "it", "as I said") with an LLM or coreference pass during perception.
  - Reject any plan that keeps the reference but drops its antecedent line, unless the plan rewrites it with a caption or title.
  - This is cheap and deterministic once tagged, so it should run before render.
- **E3: number-claim lineage.**
  - Every number in a title, counter or graphic must map to a span of kept spoken words, after normalising "2.5 lakh", "250,000" and "two and a half lakh".
  - Promote `number_unspoken` from a warning to an error for counters, stats and titles. Don't rely on NLI metrics (finding 6).
- **E2: compute it, don't prompt for it.**
  - Before render: for titles and graphics as well as captions, text-box ∩ (face box dilated by 15%) must be 0 on every frame of the overlay's span. Code picks the slot (top, middle or bottom band) with minimum face and saliency coverage.
  - After render: extend `caption_over_face` to all text layers.
- **E4: spell-check against a whitelist, not just ASR confidence.** Check every caption and title token against a dictionary, the brief, brand, OCR and the transcript. Low confidence *or* out-of-vocabulary sends it to the proof list (ADR-0021 §4).

---

## Top 10 harness changes, ranked by leverage

Status: **new** = not in code; **extend** = partly in code; **exists** = already there.

| # | Change | Status | Fixes | Expected impact | Evidence |
|---|---|---|---|---|---|
| 1 | Forced-align every kept word (MFA for English, MMS+uroman for Hinglish); all gates and the Reviewer read aligned timings | new | E1, J1 | Removes the main false-alarm source, and gives correct cut points | Strong [paper] Q6.1–2 |
| 2 | Cut placement: aligner-bias-corrected pads, zero-crossing snap, longer fades off-silence; `cut_pop` warn → block after calibration | extend (5 ms fades and `cut_pop` exist) | E1 | Clicks prevented by construction | Medium [docs]; thresholds [inference] |
| 3 | Blind two-pass review: Reviewer's evidence is locked first, then joined to gates in code; a gate-only finding never becomes a Reviewer reason | new | J1 | Stops inherited alarms; restores the Reviewer's independent signal | Medium [paper] Q2.3, Q4.1 |
| 4 | Pre-render plan verifiers: reference→antecedent dependency (new); `number_unspoken` → error (extend); text ∩ face for titles and graphics (extend) | new / extend | S1, E3, E2 | These defects become plan rejections, at zero render cost | Strong for the pattern (LLM-Modulo) [paper]; per-check [inference] |
| 5 | Auto-fix rounds only for gate-measurable defects; subjective notes trigger re-sample/select or Hold | extend | all | Avoids net-negative self-revision on taste | Strong [paper] Q1.2–3 |
| 6 | Pacing gates `longest_no_change_s` and cut rate, relative to the reference, passed to the Reviewer as numbers | new | S2 | Catches slow stretches; this is the agents' measured gap | Strong [repo, paper] |
| 7 | Add an out-of-vocabulary check (dictionary + brief + brand + OCR + transcript) to the existing proof list, for captions **and** titles | extend (proof list exists) | E4 | Typos become a Hold with a proof list | Medium [user-report]; [inference] |
| 8 | Story best-of-2–3, filtered by #4's verifiers, then a both-orders pairwise pick | new | S1, S2 | Better story at one extra call; bounded to avoid overoptimisation | Medium [paper] Q1.1, Q1.6 |
| 9 | Each owner Hold label becomes a frozen regression case; report TPR/TNR with n; no taste-prompt optimisation below about 20 reels | extend | calibration | Prevents overfitting a 5-reel set; builds toward about 60 labels | Strong [paper] Q5.1–2; [eng-blog] |
| 10 | Gate dispositions (`fix`/`best_possible`/`creative_intent`) and pro-final exemptions | new | J1, calibration | Converts false alarms into structured, reusable data | Medium [docs] Netflix |

Lower priority:
- DNSMOS warn gate.
- VQA-style b-roll score.
- CIPHER-style per-client memory.
- Doc fix: pairwise for ours-vs-pro, pointwise for Sendable.

## Open questions (unresolved)
1. **Hinglish aligner accuracy.** I found no published word-boundary error figures for MMS or MFA on Hindi or code-mixed speech. A 20-clip hand-labelled check is needed before trusting #1 on Hinglish.
2. **Click threshold.** No published perceptual threshold for cut transients in speech, in dB above local baseline, was found. Calibrate it on the pro finals plus injected clicks.
3. **Pacing and retention.** No study gives effect sizes linking cut rate or longest static stretch to Reels/Shorts retention. Pacing targets stay relative to the reference, not absolute.
4. **Pointwise vs pairwise for video judges.** The evidence is from text and image judges, plus EditDuet. No video-edit paper compares the two protocols under distractors.
5. **Frames vs summaries for the Reviewer.** I found no direct comparison of a judge given raw frames and audio against one given a structured summary, for edit QA. Run it as our own ablation on the 5 labelled reels plus injected defects.
6. **Minimum labels for a Sendable judge.** The only figures are practitioner heuristics (30 / 60 / 100) and none are video-specific. At 6 pro labels (ADR-0033), κ will have a CI too wide to be decisive.
7. **Unverified numbers.**
   - The DNSMOS PCC figures are the developers' own.
   - The eye-tracking study size (40 participants) and the Decagon 20–100 sample figure come from search snippets, not page reads.
