# Next priorities: implementation designs (2026-11-21)

Designs for the priority table agreed on 21 Nov 2026, after the first three gold reels and the outside architecture review. **No code is written for P0–P2 until the owner approves this document.** Each item says what exists today (with file references), the design, how it is tested, the effort, and what it needs from the owner.

| Priority | Item | Effort (dev) | Needs from you |
|---|---|---|---|
| Now | [0. Integration branch](#0-integration-branch) | running | nothing |
| P0 | [1. One clean-cut rule](#1-one-clean-cut-rule-sound-level) | 2–2.5 days | ~5 min "clipped / click / fine" check |
| P0 | [2. Gold labels, then 12+ pairs](#2-gold-labels-then-12-pairs) | 1 day + machine time | labels on 6 reels (~30 min) |
| P0 | [3. Hindi and Hinglish gold sets](#3-hindi-and-hinglish-gold-sets) | 0.5–1 day + machine time | 10-min transcript answer key |
| P0 | [4. Reviewer evidence and calibration](#4-reviewer-evidence-and-calibration) | 1.5 days | your labels (item 2) |
| P1 | [5. J and L cuts](#5-j-and-l-cuts) | 2–3 days | — |
| P1 | [6. Split-screen layout](#6-split-screen-layout) | 1.5–2 days | — |
| P1 | [7. Reusable style templates](#7-reusable-style-templates) | 1–1.5 days | name 1–2 house styles |
| P2 | [8. Parallel render workers](#8-parallel-render-workers) | 0.5 day local; 3–5 days remote | only when volume needs it |

**Order:** 0 → 2a (label reasons + cut-check page) → you label and check cuts → 1 → 4 → 3 → re-run the gold set → P1 items. P0 totals about 5–6 days of development plus about 45 minutes of your time.

---

## 0. Integration branch

- **Exists:** `engine/integration` = `engine/licence-gate` + `engine/generated-sfx` + `engine/edit-fixes`, merged with no conflicts (commits `41e7f07`, `dda7962`).
- **Acceptance:** the full suite, including the real Remotion render test, passes on the merged code. All P0/P1 work branches from here; `master` is updated only after the gold labels and the re-run.

---

## 1. One clean-cut rule (sound level)

**Problem.** Three parts of the engine decide where a word is, three different ways:

| Part | Today's definition | Code |
|---|---|---|
| Compile (where cuts go) | heard edges + voice activity (Silero) + 80–100 ms breath pads | `compile.py` `_source_range`, `split_on_silence`, `continuous_join` |
| `cut_in_word` gate | ASR word times ∩ heard edges, deeper than a frame + 10 ms | `cuts.py` `words_cut` |
| Reviewer | repeats the gate's flags | `verdict.py` review input |

Evidence from the gold reels: of 15 "cut inside a word" flags, about 8 came from ASR timings stretched over pauses ("ends" timed at 1.96 s). The "clipped And" (Huberman happiness, 28.10 s) was a cut through a breath at −38 dB, while speech began at 28.28 s. The remaining click (DOAC 0:16.83) is a real cut where the speaker runs two words together (−23 dB on both sides).

**Design: `reel/boundaries.py`, the single source of truth.**

- **Level envelope.** Per clip, 10 ms RMS in dBFS from `perception/audio/<clip>.wav` (16 kHz mono), cached beside the audio as `perception/levels/<clip>.npy`, with `perception/levels.json` holding `hop_ms=10` and, per clip, `speech_db` (median level of voice-activity frames), `floor_db` (10th percentile) and the fingerprints of the audio file and of the clip's voice activity. It is **not** a perception-stage output (that would re-run ASR, faces and OCR on every project): `boundaries.load_levels` builds it lazily the first time it is needed and rebuilds it when a fingerprint differs. The compile stage builds the cache before hashing and its input hash includes `levels.json`'s content, so a changed envelope recompiles.
- **Definitions** (all thresholds in one place, `reel/boundaries.py`, calibrated in step 1c):
  - `quiet(level) = level ≤ max(floor_db + 6, speech_db − QUIET_DB)`, with `QUIET_DB` starting at 25 dB.
  - `clean_cut(levels, t)`: every 10 ms frame within 20 ms either side of `t` is quiet. A gap shorter than 40 ms can therefore never be clean, which keeps cuts out of the pause before a "t" or "k" inside a word.
  - `cut_report(levels, t) → {t_us, level_db (loudest frame within ±20 ms), rel_db (vs speech_db), clean, nearest_quiet_ms (signed, within ±150 ms, else null)}`.
  - `snap(levels, t, lo, hi)`: the best clean point inside `[t−150 ms, t+150 ms] ∩ [lo, hi]` that does not cross a speech-level frame (within 10 dB of `speech_db`). A deeper point is worth 0.05 dB per ms of movement. Points with 40 ms of quiet on both sides (a lead-in before the attack of the next word) win over points with only the ±20 ms. When there is no quiet point, it returns `t` with `clean=False`. Compile passes the frame grid and the kept side, so a cut inside sound only moves outward and never trims the kept word.
- **Compile.** After `_source_range`, `split_on_silence`, the camera-cut snap and `continuous_join`, every real cut edge goes through `boundaries.snap`. Continuous joins and the source clip's own start and end are left alone. The bounds: never into a word that is cut away (its ASR ∩ heard extent), never into another shot of the same clip, never across a camera cut or within 250 ms of one. `compile_timeline(levels=None)` behaves as before. Per-edge quality is measured by the `cut_clean` gate on the compiled times (`qa/cuts.json` `levels`); the timeline schema is unchanged.
- **Gates.**
  - `cut_in_word` becomes `cut_clean`: the same `clean_cut` measured on the source at every base cut, with the measured level in the detail.
  - The ASR-overlap check stays as information only. "ASR says mid-word, audio says quiet" is not a defect.
  - `cut_pop` (measured on the final mix) is unchanged.
- **Cut check, for calibration (1c).**
  - `reel cutcheck prepare --projects <ids…>` writes 1.5 s snippets from each reel's final MP4 to `eval/cutcheck/<project>/<NN>.mp4`: every cut the old gate flagged plus a seeded random sample of the others, about 40 in total. It also writes `eval/cutcheck/manifest.json`.
  - A Studio page "Cut check" (reusing the listening-test components) offers three buttons: **Clipped / Click / Fine**. Answers go to `eval/cutcheck/results.json`.
  - `reel cutcheck summary` picks `QUIET_DB` for the best agreement with your answers, and reports agreement for the old gate and the new rule side by side.

**Tests.**
- Synthetic speech with breaths: snap picks the dip, keeps the lead-in, and refuses a 20 ms in-word gap.
- Compile moves an edge off a loud point.
- The gate agrees with `clean_cut`.
- The level envelope is cached and rebuilt when the audio changes.
- A fixture replicating the k6 case (breath before speech), using the real envelope.
  - At the original point (28.095 s, inside the −38 dB breath) the new rule says not clean.
  - Snap moves the edge into the dip before "And", keeping the lead-in. There the new rule calls it clean, while the old gate still flags it.

**Effort:** 1.5–2 days, plus 0.5 day for the cut-check page. **Needs:** your ~5-minute check of about 40 snippets.

---

## 2. Gold labels, then 12+ pairs

**Exists.**
- Studio's label route writes `qa/owner_label.json` `{sendable, note}` (`studio/app.py:719`, and `reel label`).
- The gold eval puts each reel in Studio as "Gold · <id>".
- `tools/goldset` builds raw/pro pairs, with matching by captions, local Whisper, or audio fingerprint (`audiomatch.py`).
- The harness (`evalh/harness.py`) runs pairwise judging against the pro final.

**Design.**
- **2a. Reasons with every label** (needed to tell "brain" problems from "hands" problems).
  - The label body gains `reasons: [hook, story, pacing, cuts_audio, captions, graphics, look, sound_music, other]` plus the free note.
  - Studio shows them as checkboxes next to Sendable/Hold.
  - Labels are also copied to `eval/labels/<gold id>.json`. That file holds no media, so it can be committed.
  - `reel eval labels` summarises: Sendable rate, and Hold reasons by category.
- **2b. Grow English to 12+ pairs.**
  - Run `tools/goldset` with audio-fingerprint matching first, so YouTube caption limits stop mattering.
  - Sources: more podcast channels whose official Shorts are cut from full episodes.
  - Keep a pair only if at least 70 % of the Short is found in one episode (the existing rejection rule).
  - The manifest gets `split: tuning | holdout`, aiming for 6 + 6 (ADR-0021).

**Tests:** the label schema, the summary counts, and manifest validation (language and split present).

**Effort:** 0.5 day for 2a; 0.5 day plus a few hours of downloads for 2b. **Needs:** your labels on the 6 reels (~30 min).

---

## 3. Hindi and Hinglish gold sets

**Why it failed before:** YouTube throttled caption downloads (HTTP 429), and many Hindi creators' Shorts are standalone recordings, not cuts from episodes.

**Design: caption-free discovery** (`tools/goldset`).
1. List each channel's Shorts and long episodes with `yt-dlp --flat-playlist`. No captions are needed.
2. Download **audio only** for the Shorts and the last N episodes.
3. Match every Short against every episode with `audiomatch.py` (2 s chunks, Z ≥ 7). Keep pairs at or above a 70 % match share.
4. Only for kept pairs, download the matched episode stretch as video (`--download-sections`) plus the Short.
5. Rate-limit and resume. No browser cookies are used unless you explicitly allow it. A phone hotspot stays the fallback.

**The set.**
- Manifest `language: en | hi | hinglish`, with at least 2 held-out pairs per language (ADR-0021).
- Candidate channels are podcast-style with clipped Shorts; the list is confirmed with you before downloading.
- **Answer key** (ADR-0032): Claude drafts transcripts for 3–5 clips, and you correct them in about 10 minutes. This measures Hinglish ASR and caption accuracy separately from edit quality.

**Effort:** 0.5–1 day of wiring, plus machine time. **Needs:** the 10-minute answer key, and your OK on the channel list.

---

## 4. Reviewer evidence and calibration

**Today:**
- `verdict.py` writes `qa/review_input.md`: gate results, cut strips and contact sheets. The Reviewer (`personas/reviewer.md`) returns issues with severity.
- Gate flags arrive as facts. In the gold reels it repeated a false "clipped word" and overstated "title covers the eyes".

**Design.**
- **Evidence, not conclusions.** Each gate item in the review input carries its measurement and how reliable it is:
  - cut level and `rel_db` (item 1);
  - whether the ASR timing of the words involved is reliable (suspect or stretched);
  - title and caption boxes against face boxes in pixels;
  - for numbers, what was said nearby.

  The persona says: treat gate items as hypotheses, and report a defect only when the frames, strips or numbers support it.
- **Schema change.** Each Reviewer issue gains:
  - `evidence`: which strip, frame or measurement it rests on;
  - `confidence`: `seen` | `measured` | `inferred`.

  Only `seen`/`measured` major issues put a reel on Hold; `inferred` ones become notes.
- **Calibration** (after item 2a labels):
  - `reel calibrate reviewer` compares Reviewer issues with your Hold reasons per category (precision and recall), and writes `eval/calibration/reviewer.json`.
  - A category may block only once its precision is measured at or above 0.7 on at least 10 labelled reels (in line with ADR-0033 for gates).

**Tests:** review input contains evidence fields; the schema validates; the verdict ignores `inferred`-only majors; calibration maths on fixtures.

**Effort:** 1 day, plus 0.5 day once labels exist. **Needs:** your labels.

---

## 5. J and L cuts

**Today:** `render.build_command` concatenates `[video][audio]` per base clip, so picture and sound always cut on the same frame (5 ms voice fades, none at continuous joins).

**Design.**
- **Separate voice track.** Render builds the voice as its own mix: each voice segment is placed with `adelay` and mixed (`amix`), with 15 ms equal-power crossfades where segments touch. Video keeps its concat.
  - This is what makes J/L possible, and it also removes fade dips at every join.
  - Partial re-render benefits too: an audio-only change already uses the audio remux path.
- **Where J/L happens.**
  - Compile adds `audio_lead_f` (J: the next line's sound starts before its picture) or `audio_tail_f` (L: the previous sound runs under the new picture), 4–10 frames.
  - Only at item boundaries where the picture changes speaker or angle, and only when both source points pass `boundaries.clean_cut`.
  - The finish plan can ask for it per boundary (`jl_cuts`); default off until judged in a listening round.
- **QA.** `cut_pop` and `cut_clean` are measured on the new joins. Duration and frame-count checks are unchanged.

**Tests:**
- the mixed voice track equals the old concat when there is no J/L (sample-level comparison within tolerance);
- J/L offsets land on the right frames;
- the crossfade removes the step;
- splice and partial re-render still match a full render.

**Effort:** 2–3 days. It is the riskiest P1 item because it touches the renderer.

---

## 6. Split-screen layout

**Today:** `framing.Shot.layout` is `crop | fill`. Wide two-shots follow the active speaker using `perception/speakers.json`.

**Design.**
- **New layout `stack`:** two 1080×960 crops, speaker A on top and B below, each centred on its own face box, joined with `vstack`. A thin divider is optional.
- **When.** The finish plan sets `layout: stack` per item. The validator allows it only when the source shot really holds two distinct faces for the whole item (from faces and speakers). Good uses: reactions, debates, host–guest exchanges.
- **Overlay.**
  - Captions sit on the seam line.
  - The title placement (`overlay.title_layout`) and face spans get two boxes for that shot.
  - The `face_cut` gate checks both crops.

**Tests:** the validator rule; geometry for both crops; overlay boxes; one rendered frame shows two faces.

**Effort:** 1.5–2 days.

---

## 7. Reusable style templates

**Today:**
- brand kit with locked fields;
- per-client style memory from approved reels;
- reference-reel style;
- caption families and colour looks.

None of these is a named, reusable "house style".

**Design.**
- **A style is a named file** (`~/.config/reel/styles/<name>.json`, or `knowledge/styles/` for shared ones), containing:
  - caption family and tokens;
  - look and strength, grain and vignette;
  - allowed transitions;
  - SFX categories and density;
  - music mood and energy;
  - allowed graphic kinds and styles;
  - hook title style;
  - pacing: pause limit and target cut rate;
  - punch-in style.
- **Make one:** `reel style save --from <project> --name finance-explainer` (from a reel you liked), or write it by hand.
- **Use one:** `style:` in the brief, or a picker in Studio's New edit.
- **Apply.**
  - The finish context gains a "House style (follow this)" section.
  - Locked fields are enforced by the validator, reusing the brand-kit lock mechanism; soft fields become warnings.
- **Relation to client memory:** a style is chosen deliberately, while memory is learned. When both exist, the style wins on its locked fields.

**Tests:** save/load round-trip; locked fields enforced; finish context includes the style; brand-kit locks still take precedence over style.

**Effort:** 1–1.5 days. **Needs:** your first 1–2 styles, named after reels you approve.

---

## 8. Parallel render workers

**Today:** Studio's job queue (`studio/jobs.py`) persists across restarts and already runs jobs side by side while their estimated memory fits.

**Design.**
- **Local** (when needed): a separate CPU slot for heavy stages, with at most one render/overlay/composite at a time. Perception and Claude stages of other jobs keep running. About 0.5 day.
- **Remote** (later): a render worker receives the stage inputs (mezzanines, timeline, assets — all files already) and runs `reel run --from render`, then returns `render/` and `qa/`. About 3–5 days.
- **Trigger:** queue wait regularly above 30 minutes, or more than about 10 reels a day.

---

## Out of scope here

Packaging for other users (Claude connection by API key, installer, per-user licences, Remotion licence) is designed separately once the P0 items are done.
