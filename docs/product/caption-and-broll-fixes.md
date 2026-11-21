# Caption accuracy, proof-list noise and b-roll: design (2026-11-21)

From the gold-run review (`docs/research/gold-run-review-2026-11-21.md`). These are bugs and missing setup, independent of the style work that waits on the owner's reference reels.

## Evidence

**1. Captions corrupted by on-screen text.**
- `brief.vocabulary()` adds every capitalised word of 3+ letters seen in the footage's burned-in text (OCR) to the "spell these right" list.
- `asr.apply_vocabulary()` then rewrites any heard word that is ≥ 85 % similar to a list entry.
- In DOAC Cz-sb that made **37 wrong corrections**:
  - "you" → "YOU'D" ×18;
  - "they"/"them"/"then" → "THE" ×8;
  - "ever" → "EVERY" ×3;
  - "were" → "Where" ×2;
  - "human" → "HIUMAN" ×2 (an OCR misread).
- The ASR had heard every one of them right, at p ≥ 0.99. HAXz also changed "oranges" to "ORANGE".

**2. Proof list flooded.**
- Every capitalised word that isn't at a sentence start is flagged "unconfirmed name", once per occurrence. That includes "When", "No", "right", "gender", Stanford, Harvard, FBI, AI, and GLP ×5.
- `proof_words` is a blocking gate, so 4 of 5 gold reels were held on it.

**3. B-roll never searched.**
- The stock stage runs only with `options["stock"]` (the `--stock` flag or a Studio checkbox), and only with an API key in the job's environment.
- The Pixabay key is saved in Studio settings (`pixabay_key`), but runs started outside Studio (the gold eval) never see it.
- So the editor's b-roll menu was empty in every gold reel.

## Design

### Fix 1: speech is never rewritten to match noisy on-screen text
- **Two vocabularies**, from `brief.vocabulary_sources(brief, brand, ocr_texts) -> (trusted, seen)`:
  - **trusted** = the brief's product names, vocabulary and client, plus the brand's client;
  - **seen** = filtered on-screen tokens.
  - `vocabulary()` keeps returning both, for the Whisper prompt hint.
- **On-screen tokens** count only with ≥ 4 letters and when not a common English word (see the lexicon below). So THE, EVERY and YOU'D never enter.
- **Auto-correct** goes only toward **trusted** terms of ≥ 4 letters, and never rewrites a word that is itself a common English word. A misheard brand such as DearMa → "Dioma" is still fixed; "you" can never become anything else.
- **On-screen tokens only confirm.** A heard word that exactly matches an on-screen token counts as confirmed and is not flagged.

### Fix 2: flag only words that really need a human
- **Lexicon** (`reel/lexicon.py`):
  - common words = the lowercase entries of `/usr/share/dict/words` (236k words on macOS), plus a built-in list of about 200 function words as a fallback;
  - known names = the capitalised entries of the same file, plus built-in acronyms (AI, FBI, CEO, GDP, NASA, IPO, EMI, GST, UPI, SEBI, RBI, IIT, COVID, DNA, …).
  - Lookups strip possessives and plurals ('s, s, es).
- **`name_like`** now needs all four of:
  - capitalised mid-sentence;
  - not a common word (so "When", "No", "right" are out);
  - not a known name or acronym;
  - not confirmed by the trusted list or on-screen text.

  Low-confidence words keep being flagged as before (`low_conf`).
- **One check per name.**
  - `compile.proof_list` marks repeats of the same unconfirmed name with `same_as: <first index>`.
  - `qa.proof_words` treats a repeat as confirmed once its first occurrence is confirmed.
  - Corrections given with `reel proof --fix i=Text` apply to every occurrence of that name.

### Fix 3: b-roll on by default
- The stock stage runs unless it is **explicitly** off: brief or option `stock: false`, or the `--no-stock` flag. Before, it ran only when explicitly on.
- **Keys:** `stock.available_keys()` falls back to the Studio settings file (`pexels_key`, `pixabay_key`, chmod 600) when the environment has none. Keys are never logged.
- **When no key is found:** the stage records `status: "no_key"`, and the verdict adds a warning ("b-roll unavailable: no stock key"), so an empty b-roll menu is visible, not silent.
- **Cost and licence:** unchanged. At most 6 clips per project; the licence gate still refuses before ranking.

## Effects on existing projects
- **Perception output changes** for projects whose captions had on-screen vocabulary or flagged names. Perception re-runs once (ASR included, about 1–2 min per gold reel).
- **The stock stage** now runs on the next edit of every project that has a key.

## Tests
- On-screen common words never enter the vocabulary or rewrite speech: the Cz-sb cases as fixtures.
- A trusted misheard brand is still corrected.
- An exact on-screen match confirms a word.
- "When", "No", "right", Harvard, FBI and AI are not flagged; an unknown name ("Megaspeed") is flagged once.
- The proof gate counts a repeated name once; a fix applies to all its occurrences.
- Stock: on by default with a key, off when asked, `no_key` reported.
- **Real data:** re-apply the vocabulary step to the five gold reels' original ASR words, and report the number of wrong corrections (target 0) and flagged words, before and after.
