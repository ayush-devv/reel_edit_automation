"""`reel validate`: semantic checks the JSON Schema cannot express (ADR-0016, ADR-0030).

Every issue names the field (`path`), the rule (`code`), what is wrong (`message`) and a
concrete `fix`, so a resumed Claude call can correct the plan without guessing.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import asdict, dataclass

from reel.assets import Indexes
from reel.schemas.perception import WordTable
from reel.schemas.plan import FinishPlan, PatchOpKind, SfxAnchor, StoryPatch, StoryPlan

SCRIPTS = {"latin", "devanagari", "mixed"}
BROLL_MODES = {"full", "pip"}
TITLE_MAX_CHARS = 42
TITLE_MAX_WORDS = 7


@dataclass
class Issue:
    code: str
    path: str
    message: str
    fix: str
    severity: str = "error"  # error | warning

    def as_dict(self) -> dict:
        return asdict(self)


def _refused(idx, aid: str, path: str, what: str) -> list[Issue]:
    """The licence gate refuses this asset for this brief (reel.licences): name the reason, never just 'unknown'."""
    rs = (getattr(idx, "refused", None) or {}).get(aid)
    if not rs:
        return []
    return [Issue("licence_refused", path, f"{what} '{aid}' can't be used in this reel: {'; '.join(m for _c, m in rs)}.",
                  f"Pick another {what.lower()} from the menu (it only lists assets this reel may use).")]


def errors(issues: list[Issue]) -> list[Issue]:
    return [i for i in issues if i.severity == "error"]


def norm(text: str) -> str:
    """Case/punctuation-insensitive comparison key (keeps Devanagari letters and marks)."""
    text = unicodedata.normalize("NFC", text).casefold()
    return re.sub(r"[^\wऀ-ॿ]+", "", text)


HEX = r"#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?"
TOKEN_RULES = {
    "stroke": (rf"true|false|{HEX}", '"true", "false" or a hex colour like #000000'),
    "box": (rf"true|false|{HEX}", '"true", "false" or a hex colour like #000000B3'),
    "case": ("upper|lower|sentence|title", "upper | lower | sentence | title"),
    "highlight": ("word|scale|none", "word | scale | none"),
    "anim": ("pop|fade|slide_fade", "pop | fade | slide_fade"),
    "zone": ("lower_middle|lower_third|beside_face", "lower_middle | lower_third | beside_face"),
    "weight": (r"[1-9]00", "a font weight 100–900"),
    "anim_ms": (r"\d{2,4}", "milliseconds, e.g. 150"),
    "emph_scale": (r"\d(\.\d+)?", "a number like 1.4"),
}


def token_rule(key: str) -> tuple[str, str] | None:
    """Value contract for caption tokens (the overlay renderer only understands these values)."""
    if key.endswith("_color") or key in ("speaker_a", "speaker_b"):
        return HEX, "a hex colour like #FFD400"
    return TOKEN_RULES.get(key)


def _range_check(issues: list[Issue], path: str, value: float, lo: float, hi: float, what: str) -> None:
    if not (lo <= value <= hi):
        issues.append(Issue("out_of_range", path, f"{what} {value} is outside {lo}–{hi}.", f"Set {path} between {lo} and {hi}."))


def _nearest_match(words: WordTable, clip: str, idx: int, quote: str, window: int = 8) -> int | None:
    target = norm(quote)
    if not target:
        return None
    by = words.by_index()
    for d in range(0, window + 1):
        for j in (idx - d, idx + d):
            w = by.get(j)
            if w and w.clip == clip and norm(w.text) == target:
                return j
    return None


# ------------------------------------------------------------------ story


def validate_story(plan: StoryPlan, words: WordTable, clips: set[str], knowledge_ids: set[str] | None = None,
                   window: list[tuple[str, int, int]] | None = None) -> list[Issue]:
    """`window` (Clip Factory reels): (clip, first, last) global word ranges the reel may use."""
    issues: list[Issue] = []
    if window is not None:
        for n, it in enumerate(plan.items):
            if not any(c == it.clip and lo <= it.word_start and it.word_end <= hi for c, lo, hi in window):
                spans = ", ".join(f"{c} words {lo}–{hi}" for c, lo, hi in window)
                issues.append(Issue("outside_window", f"items[{n}]", f"Item {it.id} uses words {it.word_start}–{it.word_end}, outside this reel's part "
                                    f"of the recording.", f"Use only {spans} (the words in tables/)."))
    by = words.by_index()
    if not plan.items:
        issues.append(Issue("empty_plan", "items", "The plan keeps no material.", "Add at least one keep item."))
        return issues

    seen: set[str] = set()
    for n, it in enumerate(plan.items):
        p = f"items[{n}]"
        if not it.id or it.id in seen:
            issues.append(Issue("duplicate_id", f"{p}.id", f"Item id '{it.id}' is empty or repeated.", "Give every item a unique id like 'k07'."))
        seen.add(it.id)
        if it.clip not in clips:
            issues.append(Issue("unknown_clip", f"{p}.clip", f"Clip '{it.clip}' does not exist.", f"Use one of: {sorted(clips)}."))
            continue
        if it.word_start > it.word_end:
            issues.append(Issue("reversed_range", p, f"word_start {it.word_start} > word_end {it.word_end}.", "Swap them or fix the indices."))
            continue
        for field_name, idx, quote in (("word_start", it.word_start, it.first_word), ("word_end", it.word_end, it.last_word)):
            w = by.get(idx)
            if w is None:
                issues.append(Issue("unknown_word", f"{p}.{field_name}", f"Word index {idx} does not exist.", "Use indices from the word table."))
                continue
            if w.clip != it.clip:
                issues.append(Issue("word_clip_mismatch", f"{p}.{field_name}", f"Word {idx} belongs to clip {w.clip}, not {it.clip}.", f"Set clip to {w.clip} or pick a word from {it.clip}."))
            if norm(w.text) != norm(quote):
                near = _nearest_match(words, it.clip, idx, quote)
                fix = (f"Did you mean index {near}? Set {field_name}={near}." if near is not None
                       else f"Quote the actual word at {idx}: '{w.text}', or fix the index.")
                issues.append(Issue("quote_mismatch", f"{p}.{field_name}", f"Quoted '{quote}' but word {idx} is '{w.text}'.", fix))

    # overlapping reuse of the same words
    spans = sorted(((it.clip, it.word_start, it.word_end, it.id) for it in plan.items if it.word_start <= it.word_end))
    for (c1, s1, e1, id1), (c2, s2, e2, id2) in zip(spans, spans[1:]):
        if c1 == c2 and s2 <= e1:
            issues.append(Issue("overlap", f"items[{id2}]", f"Items {id1} and {id2} both use words {s2}–{min(e1, e2)}.",
                                "Trim one item so no word is used twice (repeat a line only via a deliberate b-roll/callback)."))

    if plan.max_pause_ms and not 300 <= plan.max_pause_ms <= 3000:
        issues.append(Issue("out_of_range", "max_pause_ms", f"max_pause_ms {plan.max_pause_ms} is outside 300–3000.",
                            "Use 0 to keep every pause, or 300–3000 (400 is a tight talking-head default)."))

    # hooks
    opt_ids = [h.id for h in plan.hook_options]
    if len(set(opt_ids)) != len(opt_ids):
        issues.append(Issue("duplicate_id", "hook_options", "Hook option ids repeat.", "Give each hook option a unique id."))
    item_ids = {it.id for it in plan.items}
    for n, h in enumerate(plan.hook_options):
        if h.item not in item_ids:
            issues.append(Issue("unknown_item", f"hook_options[{n}].item", f"Hook option points at missing item '{h.item}'.", "Point it at a keep item id."))
    chosen = next((h for h in plan.hook_options if h.id == plan.hook), None)
    if chosen is None:
        issues.append(Issue("unknown_hook", "hook", f"Chosen hook '{plan.hook}' is not among hook_options.", f"Use one of {opt_ids}."))
    elif plan.items and chosen.item != plan.items[0].id:
        issues.append(Issue("hook_not_first", "items[0]", f"The chosen hook item '{chosen.item}' is not the first item.", f"Move item '{chosen.item}' to the start of items."))

    if knowledge_ids is not None:
        for k in plan.knowledge_used:
            if k not in knowledge_ids:
                issues.append(Issue("unknown_knowledge", "knowledge_used", f"'{k}' is not a knowledge node id.", "Cite ids from the provided playbook.", "warning"))
    return issues


# ------------------------------------------------------------------ finish


GRAPHIC_STYLES = {
    "emoji_pop": ({""}, {"", "upper_left", "upper_right", "beside_face"}),
    "keyword_card": ({"", "pill", "under", "marker", "box", "plain"}, {"", "upper", "center"}),
    "lower_third": ({"", "bar", "tag"}, {""}),
    "callout": ({"", "circle", "box", "underline", "arrow"}, {"", "face", "point"}),
    "counter": ({""}, {"", "upper", "center"}),
    "text_card": ({"", "dark", "light", "color", "clear"}, {""}),  # clear (P2): no plate, over a backdrop
    "cta_card": ({"", "bar", "card"}, {""}),
    "progress_bar": ({""}, {""}),
    "logo_watermark": ({""}, {"", "top_left", "top_right"}),
    "lottie": ({"", "small", "medium", "large"}, {"", "upper_left", "upper_right", "center", "beside_face", "lower"}),
}
LOTTIE_MAX = 3
GRAPHIC_MAX_WORDS = {"keyword_card": 4, "lower_third": 6, "callout": 3, "counter": 4, "text_card": 8, "cta_card": 6}
GRAPHICS_MAX = 12


EFFECT_MAX_MS = {"shake": 1500, "rgb_split": 700, "light_leak": 3500, "exposure_pulse": 1500}
EFFECTS_MAX = 6


def validate_finish(fin: FinishPlan, story: StoryPlan, words: WordTable, idx: Indexes, knowledge_ids: set[str] | None = None) -> list[Issue]:
    issues: list[Issue] = []
    items = {it.id: it for it in story.items}
    order = [it.id for it in story.items]
    by = words.by_index()
    ids: set[str] = set()

    def uid(path: str, value: str) -> None:
        if not value or value in ids:
            issues.append(Issue("duplicate_id", path, f"Id '{value}' is empty or repeated in the finish plan.", "Use unique ids (e.g. p01, s01, t01)."))
        ids.add(value)

    def need_item(path: str, item_id: str) -> bool:
        if item_id not in items:
            issues.append(Issue("unknown_item", path, f"Story item '{item_id}' does not exist.", f"Use one of {order}."))
            return False
        return True

    def in_item(path: str, item_id: str, word: int) -> None:
        it = items[item_id]
        if not (it.word_start <= word <= it.word_end):
            issues.append(Issue("word_outside_item", path, f"Word {word} is outside item {item_id} ({it.word_start}–{it.word_end}).",
                                f"Pick a word between {it.word_start} and {it.word_end}."))

    title = fin.hook_title.text.strip()
    if len(title) > TITLE_MAX_CHARS or len(title.split()) > TITLE_MAX_WORDS:
        issues.append(Issue("title_too_long", "hook_title.text", f"Hook title '{title}' has {len(title)} chars / {len(title.split())} words.",
                            f"Cut it to ≤ {TITLE_MAX_WORDS} words and ≤ {TITLE_MAX_CHARS} characters — a viewer reads it in under 2 s."))
    if fin.hook_title.style not in ("card", "behind"):
        issues.append(Issue("bad_title_style", "hook_title.style", f"Style '{fin.hook_title.style}' is not supported.", "Use card or behind."))
    unconfirmed = {norm(w.original_text or w.text) for w in words.words if w.vocab_suspect}
    if title and any(norm(tok) in unconfirmed for tok in title.split()):
        issues.append(Issue("title_unconfirmed_name", "hook_title.text", "The hook title uses a name the ASR could not confirm.",
                            "Use the confirmed spelling from the brief, or leave the name out."))

    from reel.color import LOOKS

    if fin.grade.look not in LOOKS:
        issues.append(Issue("unknown_look", "grade.look", f"Look '{fin.grade.look}' does not exist.", f"Use one of {sorted(LOOKS)}."))
    _range_check(issues, "grade.strength", fin.grade.strength, 0.0, 1.0, "Look strength")

    for n, p in enumerate(fin.punch_ins):
        path = f"punch_ins[{n}]"
        uid(f"{path}.id", p.id)
        if need_item(f"{path}.item", p.item):
            in_item(f"{path}.at_word", p.item, p.at_word)
        _range_check(issues, f"{path}.scale", p.scale, 1.0, 2.0, "Scale")
        _range_check(issues, f"{path}.ramp_frames", p.ramp_frames, 0, 120, "Ramp")

    sped = set()
    for n, s in enumerate(fin.speeds):
        path = f"speeds[{n}]"
        uid(f"{path}.id", s.id)
        if s.item in sped:
            issues.append(Issue("duplicate_speed", f"{path}.item", f"Item {s.item} already has a speed change.",
                                "Keep one speed entry per item (use ramp_to for a change within it)."))
        sped.add(s.item)
        _range_check(issues, f"{path}.rate", s.rate, 0.25, 4.0, "Speed")
        if s.ramp_to:
            _range_check(issues, f"{path}.ramp_to", s.ramp_to, 0.25, 4.0, "Ramp target speed")
        if need_item(f"{path}.item", s.item):
            it = items[s.item]
            spoken = [w for i in range(it.word_start, it.word_end + 1) if (w := by.get(i)) and not w.filler]
            if spoken:
                issues.append(Issue("speed_on_speech", f"{path}.item", f"Item {s.item} contains speech; speech is never retimed (ADR-0015).",
                                    "Remove this speed change, or apply it to b-roll / non-speech action only."))

    for n, t in enumerate(fin.transitions):
        path = f"transitions[{n}]"
        uid(f"{path}.id", t.id)
        if need_item(f"{path}.after_item", t.after_item) and t.after_item == order[-1]:
            issues.append(Issue("transition_after_last", f"{path}.after_item", "There is no cut after the last item.", "Attach it to an earlier item."))
        from reel.fx import designed

        if not designed(t):  # designed transitions have their own ranges (validate_fx)
            _range_check(issues, f"{path}.frames", t.frames, 2, 15, "Transition length")

    cap = fin.captions
    fam = idx.caption_families.get(cap.family)
    if fam is None:
        issues.append(Issue("unknown_family", "captions.family", f"Caption family '{cap.family}' does not exist.", f"Use one of {sorted(idx.caption_families)}."))
    else:
        allowed = set((fam.get("tokens") or {}).keys())
        for n, tok in enumerate(cap.tokens):
            if tok.key not in allowed:
                issues.append(Issue("unknown_token", f"captions.tokens[{n}].key", f"Token '{tok.key}' is not part of family {cap.family}.", f"Use one of {sorted(allowed)}."))
                continue
            rule = token_rule(tok.key)
            if rule and not re.fullmatch(rule[0], tok.value):
                issues.append(Issue("bad_token_value", f"captions.tokens[{n}].value", f"Token '{tok.key}' = '{tok.value}' is not valid.", f"Use {rule[1]}."))
    if cap.script not in SCRIPTS:
        issues.append(Issue("bad_script", "captions.script", f"Script '{cap.script}' is not supported.", f"Use one of {sorted(SCRIPTS)}."))
    kept = {i for it in story.items for i in range(it.word_start, it.word_end + 1)}
    for n, w in enumerate(cap.emphasis_words):
        if w not in kept:
            issues.append(Issue("emphasis_not_kept", f"captions.emphasis_words[{n}]", f"Word {w} is not in the edit.", "Emphasise only words that are kept."))

    for n, c in enumerate(fin.sfx):
        path = f"sfx[{n}]"
        uid(f"{path}.id", c.id)
        if c.sfx not in idx.sfx:
            issues.append(Issue("unknown_sfx", f"{path}.sfx", f"SFX '{c.sfx}' is not in the library.", "Pick an id from the SFX index."))
        issues += _refused(idx, c.sfx, f"{path}.sfx", "SFX")
        if need_item(f"{path}.item", c.item):
            if c.anchor == SfxAnchor.word:
                in_item(f"{path}.word", c.item, c.word)
            elif c.word != -1:
                issues.append(Issue("anchor_word_unused", f"{path}.word", "word must be -1 when anchor is cut_after_item.", "Set word to -1."))
        _range_check(issues, f"{path}.gain_db", c.gain_db, -30, 0, "SFX gain")

    m = fin.music
    if m.track != "none" and m.track not in idx.music:
        issues.append(Issue("unknown_music", "music.track", f"Track '{m.track}' is not in the music library.", "Pick an id from the music index or 'none'."))
    if m.track != "none":
        issues += _refused(idx, m.track, "music.track", "Track")
        _range_check(issues, "music.gain_db", m.gain_db, -30, -6, "Music gain")
        _range_check(issues, "music.duck_db", m.duck_db, 6, 24, "Ducking depth")

    held = set()
    for n, h in enumerate(fin.holds):
        path = f"holds[{n}]"
        uid(f"{path}.id", h.id)
        need_item(f"{path}.item", h.item)
        _range_check(issues, f"{path}.frames", h.frames, 6, 45, "Hold")
        if h.item in held:
            issues.append(Issue("duplicate_hold", path, f"Item {h.item} already has a hold.", "Keep one hold per item."))
        held.add(h.item)
    issues += _jl_structure(fin, items, order)
    _range_check(issues, "beat_pulse", fin.beat_pulse, 0.0, 0.08, "Beat pulse")
    if fin.beat_pulse > 0 and fin.music.track == "none":
        issues.append(Issue("pulse_without_music", "beat_pulse", "Beat pulses need a music bed.", "Set beat_pulse to 0 or pick a track."))
    _range_check(issues, "grade.grain", fin.grade.grain, 0.0, 0.6, "Grain")
    _range_check(issues, "grade.vignette", fin.grade.vignette, 0.0, 0.7, "Vignette")
    for n, e in enumerate(fin.effects):
        path = f"effects[{n}]"
        uid(f"{path}.id", e.id)
        _range_check(issues, f"{path}.intensity", e.intensity, 0.0, 1.0, "Effect intensity")
        if need_item(f"{path}.item", e.item):
            in_item(f"{path}.from_word", e.item, e.from_word)
            in_item(f"{path}.to_word", e.item, e.to_word)
            if e.from_word <= e.to_word and by.get(e.from_word) and by.get(e.to_word):
                dur_ms = (by[e.to_word].end_us - by[e.from_word].start_us) / 1000
                cap = EFFECT_MAX_MS[e.type.value]
                if dur_ms > cap:
                    issues.append(Issue("effect_too_long", path, f"{e.type.value} spans {dur_ms:.0f} ms; the limit is {cap} ms.",
                                        f"Shorten the word window — {e.type.value} only works as a short accent."))
        if e.from_word > e.to_word:
            issues.append(Issue("reversed_range", path, "from_word is after to_word.", "Swap them."))
    if len(fin.effects) > EFFECTS_MAX:
        issues.append(Issue("too_many_effects", "effects", f"{len(fin.effects)} effects in one reel.",
                            f"Keep at most {EFFECTS_MAX}: effects lose their punch when they are everywhere.", "warning"))

    issues += validate_graphics(fin, items, order, uid, need_item, in_item, idx)
    issues += validate_motion(fin, story, words, uid)
    issues += validate_layouts(fin, story)  # structure only; the two-face rule needs perception (validate_layout_faces)
    issues += validate_fx(fin, story, words, idx, uid)  # P2 footage fx; the one-face rule for cut-outs needs perception
    issues += validate_scenes(fin, story, words, idx, uid)  # coverage-first: designed scenes and the picture decision per line
    issues += number_issues(fin, story, words)

    for n, b in enumerate(fin.broll):
        path = f"broll[{n}]"
        uid(f"{path}.id", b.id)
        if b.asset not in idx.broll:
            issues.append(Issue("unknown_broll", f"{path}.asset", f"B-roll '{b.asset}' is not in the library.", "Pick an id from the b-roll index."))
        issues += _refused(idx, b.asset, f"{path}.asset", "B-roll")
        if need_item(f"{path}.item", b.item):
            in_item(f"{path}.from_word", b.item, b.from_word)
            in_item(f"{path}.to_word", b.item, b.to_word)
        if b.from_word > b.to_word:
            issues.append(Issue("reversed_range", f"{path}", "from_word is after to_word.", "Swap them."))
        elif b.asset in idx.broll and need_item(f"{path}.item", b.item) and by.get(b.from_word) and by.get(b.to_word):
            need_us = by[b.to_word].end_us - by[b.from_word].start_us
            have_us = int(idx.broll[b.asset].get("duration_ms", 0)) * 1000
            if have_us and need_us > have_us:
                issues.append(Issue("broll_too_short", f"{path}", f"B-roll {b.asset} is {have_us / 1e6:.1f} s but the words span {need_us / 1e6:.1f} s.",
                                    "Cover fewer words, or pick a longer clip."))
        if b.mode not in BROLL_MODES:
            issues.append(Issue("bad_mode", f"{path}.mode", f"Mode '{b.mode}' is not supported.", f"Use one of {sorted(BROLL_MODES)}."))

    if knowledge_ids is not None:
        for k in fin.knowledge_used:
            if k not in knowledge_ids:
                issues.append(Issue("unknown_knowledge", "knowledge_used", f"'{k}' is not a knowledge node id.", "Cite ids from the provided playbook.", "warning"))
    return issues


# ------------------------------------------------------------------ split-screen layouts (finish.layouts)


def validate_layouts(fin: FinishPlan, story: StoryPlan) -> list[Issue]:
    """What a stacked item may not have, from the plans alone: a split screen never zooms (each half is framed on its own
    face; a punch-in or a zoom transition would push a face out of its half)."""
    issues: list[Issue] = []
    order = [it.id for it in story.items]
    seen: set[str] = set()
    for n, lay in enumerate(fin.layouts):
        path = f"layouts[{n}]"
        if lay.item not in order:
            issues.append(Issue("unknown_item", f"{path}.item", f"Story item '{lay.item}' does not exist.", f"Use one of {order}."))
            continue
        if lay.item in seen:
            issues.append(Issue("duplicate_layout", f"{path}.item", f"Item {lay.item} has more than one layout.", "Keep one layout per item."))
        seen.add(lay.item)
        for k, p in enumerate(fin.punch_ins):
            if p.item == lay.item:
                issues.append(Issue("stack_punch_in", f"punch_ins[{k}]", f"Punch-in {p.id} is on item {lay.item}, which is a split screen (stack).",
                                    f"Remove punch-in {p.id}, or remove the stack layout of {lay.item}: a split screen never zooms."))
        k = order.index(lay.item)
        touching = {lay.item} | ({order[k - 1]} if k > 0 else set())  # the cut into the item and the cut out of it
        for j, t in enumerate(fin.transitions):
            if t.type.value in ("zoom", "zoom_blur") and t.after_item in touching:
                issues.append(Issue("stack_zoom_transition", f"transitions[{j}].type",
                                    f"A zoom transition at the cut after {t.after_item} touches split-screen item {lay.item}.",
                                    "Use a hard cut or another transition type (blur, whip, dip) there."))
    return issues


# ------------------------------------------------------------------ P2 footage fx (docs/product/fx-footage.md §5; reel.fx)


def joins_into_one_take(a, b, fin: FinishPlan, words: WordTable, max_pause_ms: int) -> bool:
    """compile.continuous_join's rule from the plans alone: item b picks up the same clip at the very next word, with no
    speed change or freeze on either and a pause no longer than the story's limit, so the two play as one take (no cut)."""
    if a.clip != b.clip:
        return False
    retimed = {s.item for s in fin.speeds} | {h.item for h in fin.holds}
    if a.id in retimed or b.id in retimed:
        return False
    cw = words.clip_words(a.clip)
    pos = {w.i: k for k, w in enumerate(cw)}
    if a.word_end not in pos or b.word_start not in pos or pos[b.word_start] != pos[a.word_end] + 1:
        return False
    gap = cw[pos[b.word_start]].start_us - cw[pos[a.word_end]].end_us
    return not (max_pause_ms and gap > max_pause_ms * 1000)


def validate_fx(fin: FinishPlan, story: StoryPlan, words: WordTable, idx: Indexes, uid=None) -> list[Issue]:
    """Designed transitions, backdrops and cut-outs. Rules apply only to the new kinds and fields: a plan written before
    P2 gets no new issue (else every cached plan would re-run the paid finish pass)."""
    from reel import fx

    issues: list[Issue] = []
    items = {it.id: it for it in story.items}
    order = [it.id for it in story.items]
    by = words.by_index()
    pos = _out_us(story, words)

    def t_us(item_id: str, w: int, end: bool = False) -> int:
        start, src0 = pos.get(item_id, (0, 0))
        word = by.get(w)
        return start + (((word.end_us if end else word.start_us) - src0) if word else 0)

    def span_us(item_id: str, a: int, b: int) -> tuple[int, int]:
        return t_us(item_id, a), t_us(item_id, b, end=True)

    full_broll = [b for b in fin.broll if b.mode != "pip" and b.item in items]
    counts: dict[str, int] = {}
    at: list[tuple[int, int]] = []  # (output µs of the cut, index) of designed transitions
    for n, t in enumerate(fin.transitions):
        path, kind = f"transitions[{n}]", t.type.value
        if t.color and not fx.HEX.match(t.color):
            issues.append(Issue("bad_color", f"{path}.color", f"Colour '{t.color}' is not #RRGGBB.", 'Use a hex colour like "#FF7A1A", or "".'))
        if t.color and kind not in ("light_leak", "zoom_blur", "flash"):
            issues.append(Issue("color_unused", f"{path}.color", f"{kind} has no colour.", 'Set color to "".'))
        if not fx.designed(t):
            if t.intensity and kind not in fx.FRAMES:
                issues.append(Issue("intensity_unused", f"{path}.intensity", f"{kind} has no intensity.", "Set intensity to 0."))
            continue
        lo, hi = fx.FRAMES[kind]
        if not lo <= t.frames <= hi:
            issues.append(Issue("fx_frames", f"{path}.frames", f"A {kind} lasts {lo}–{hi} frames; this one is {t.frames}.", f"Set frames between {lo} and {hi}."))
        if not fx.INTENSITY[0] <= t.intensity <= fx.INTENSITY[1]:
            issues.append(Issue("fx_intensity", f"{path}.intensity", f"{kind} intensity {t.intensity} is outside {fx.INTENSITY[0]}–{fx.INTENSITY[1]}.",
                                "Use 0.5–0.8 for a clear accent, 1 for the strongest."))
        counts[kind] = counts.get(kind, 0) + 1
        a = items.get(t.after_item)
        if a is None or t.after_item == order[-1]:
            continue  # validate_finish reports these
        b = items[order[order.index(t.after_item) + 1]]
        if joins_into_one_take(a, b, fin, words, story.max_pause_ms):
            issues.append(Issue("fx_not_a_cut", f"{path}.after_item", f"{t.after_item} and {b.id} play as one continuous take (the next line picks up "
                                f"at the very next word): there is no picture cut for a {kind}.", "Move it to a real cut (a jump in the source or another clip), or remove it."))
        for br in full_broll:
            if (br.item == a.id and br.to_word == a.word_end) or (br.item == b.id and br.from_word == b.word_start):
                issues.append(Issue("fx_under_broll", f"{path}.after_item", f"Full-frame b-roll {br.id} covers the cut after {t.after_item}.",
                                    "Move the transition to another cut, or end the b-roll a word earlier / start it a word later."))
        at.append((t_us(a.id, a.word_end, end=True), n))
    for kind, c in counts.items():
        if c > fx.CAPS.get(kind, fx.DESIGNED_MAX):
            issues.append(Issue("too_many_fx", "transitions", f"{c} {kind} transitions in one reel (at most {fx.CAPS[kind]}).",
                                "Keep the strongest; a designed transition loses its punch when it repeats."))
    if len(at) > fx.DESIGNED_MAX:
        issues.append(Issue("too_many_fx", "transitions", f"{len(at)} designed transitions (at most {fx.DESIGNED_MAX}).", "Keep them for section changes."))
    at.sort()
    for (t0, _n0), (t1, n1) in zip(at, at[1:]):
        if t1 - t0 < fx.MIN_GAP_US:
            issues.append(Issue("fx_too_close", f"transitions[{n1}]", f"Two designed transitions {(t1 - t0) / 1e6:.1f} s apart.",
                                f"Keep them ≥ {fx.MIN_GAP_US / 1e6:.0f} s apart: use a hard cut for one of them."))

    # ---- backdrops under cards
    bd_spans: list[tuple[int, int, str]] = []
    for lst, name in ((fin.graphics, "graphics"), (fin.motion, "motion")):
        for n, el in enumerate(lst):
            kind, path = el.kind.value, f"{name}[{n}]"
            if name == "graphics" and kind == "text_card" and el.style == "clear" and el.backdrop.value == "none":
                issues.append(Issue("clear_needs_backdrop", f"{path}.backdrop", "A clear text_card has no plate: the words need the footage behind them quietened.",
                                    "Set backdrop to blur_dim (or dim), or use style dark / light / color."))
            if el.backdrop.value == "none":
                continue
            if kind not in fx.BACKDROP_KINDS:
                issues.append(Issue("backdrop_kind", f"{path}.backdrop", f"{kind} can't have a backdrop.", f"Set backdrop to none; backdrops go under {', '.join(sorted(fx.BACKDROP_KINDS))}."))
                continue
            if name == "graphics" and kind == "text_card" and el.style in ("", "dark", "light", "color"):
                issues.append(Issue("backdrop_hidden", f"{path}.backdrop", "This text_card paints an opaque plate: the backdrop under it would never show.",
                                    "Use text_card style clear with the backdrop, or set backdrop to none.", "warning"))
            item_id = el.item
            end_item = getattr(el, "to_item", "") or item_id  # a motion group ends in its last line
            if item_id in items and end_item in items:
                s, e = t_us(item_id, el.from_word), t_us(end_item, el.to_word, end=True)
                if e - s > fx.BACKDROP_MAX_US:
                    issues.append(Issue("backdrop_too_long", f"{path}.backdrop", f"The footage would stay blurred/dimmed for {(e - s) / 1e6:.1f} s.",
                                        f"Keep a backdrop ≤ {fx.BACKDROP_MAX_US / 1e6:.0f} s: viewers lose the speaker."))
                bd_spans.append((s, e, path))
    if len(bd_spans) > fx.CAPS["backdrop"]:
        issues.append(Issue("too_many_fx", "graphics", f"{len(bd_spans)} backdrops in one reel (at most {fx.CAPS['backdrop']}).", "Keep them for the main cards."))

    # ---- speaker cut-outs
    co_spans: list[tuple[int, int, str]] = []
    stacked = {lay.item for lay in fin.layouts}
    for n, c in enumerate(fin.cutouts):
        path = f"cutouts[{n}]"
        if uid is not None:
            uid(f"{path}.id", c.id)
        if c.item not in items:
            issues.append(Issue("unknown_item", f"{path}.item", f"Story item '{c.item}' does not exist.", f"Use one of {order}."))
            continue
        it = items[c.item]
        for f, w in (("from_word", c.from_word), ("to_word", c.to_word)):
            if not it.word_start <= w <= it.word_end:
                issues.append(Issue("word_outside_item", f"{path}.{f}", f"Word {w} is outside item {c.item} ({it.word_start}–{it.word_end}).",
                                    f"Pick a word between {it.word_start} and {it.word_end}."))
        if c.from_word > c.to_word:
            issues.append(Issue("reversed_range", path, "from_word is after to_word.", "Swap them."))
            continue
        s, e = span_us(c.item, c.from_word, c.to_word)
        if not fx.CUTOUT_MIN_US <= e - s <= fx.CUTOUT_MAX_US:
            issues.append(Issue("cutout_length", path, f"The cut-out spans {(e - s) / 1e6:.1f} s.",
                                f"Cover {fx.CUTOUT_MIN_US / 1e6:.0f}–{fx.CUTOUT_MAX_US / 1e6:.0f} s of one line (a phrase, not the whole reel)."))
        if s < fx.HOOK_CLEAR_US:
            issues.append(Issue("cutout_in_hook", path, "The cut-out starts in the reel's first second.",
                                "Let the viewer see the real speaker first: start it later in the hook line, or on a later line."))
        from reel.compile import TITLE_MAX_US

        if fin.hook_title.style == "behind" and fin.hook_title.text.strip() and s < TITLE_MAX_US:
            issues.append(Issue("cutout_under_behind_title", path, "The cut-out overlaps the hook title behind the speaker (the opening "
                                f"{TITLE_MAX_US / 1e6:.0f} s): two behind-the-speaker layers would stack on the same frames.",
                                "Start the cut-out after the hook title, or give the words to the cut-out's `text` and use a card hook title."))
        if c.item in stacked:
            issues.append(Issue("cutout_on_stack", f"{path}.item", f"Item {c.item} is a split screen.", "Remove the cut-out or the stack layout."))
        bg = c.background.value
        if bg == "broll":
            if c.asset not in idx.broll:
                issues.append(Issue("unknown_broll", f"{path}.asset", f"B-roll '{c.asset}' is not in this reel's menu.", "Pick an id from the b-roll menu, or another background."))
            else:
                issues += _refused(idx, c.asset, f"{path}.asset", "B-roll")
        elif c.asset:
            issues.append(Issue("asset_unused", f"{path}.asset", f"A {bg} background takes no asset.", 'Set asset to "".'))
        if c.color and not fx.HEX.match(c.color):
            issues.append(Issue("bad_color", f"{path}.color", f"Colour '{c.color}' is not #RRGGBB.", 'Use a hex colour, or "" for the style accent.'))
        text = c.text.strip()
        if len(text.split()) > fx.CUTOUT_TEXT_WORDS or len(text) > fx.CUTOUT_TEXT_CHARS:
            issues.append(Issue("cutout_text_too_long", f"{path}.text", f"'{text}' is too long to sit behind the head.",
                                f"Use ≤ {fx.CUTOUT_TEXT_WORDS} words, ≤ {fx.CUTOUT_TEXT_CHARS} characters."))
        if bg == "original" and not text:
            issues.append(Issue("cutout_does_nothing", path, "An original background with no text changes nothing.", "Give it words behind the speaker, or another background."))
        for k, ef in enumerate(fin.effects):
            if ef.item == c.item and ef.from_word <= c.to_word and c.from_word <= ef.to_word:
                issues.append(Issue("cutout_overlap", path, f"Effect {ef.id} plays during the cut-out.", "Move the effect or the cut-out: the matte must see the plain shot."))
        for br in full_broll:
            if br.item == c.item and br.from_word <= c.to_word and c.from_word <= br.to_word:
                issues.append(Issue("cutout_overlap", path, f"Full-frame b-roll {br.id} covers the cut-out.", "Move one of them."))
        for bs, be, bpath in bd_spans:
            if bs < e and s < be:
                issues.append(Issue("cutout_overlap", path, f"The backdrop of {bpath} blurs the footage during the cut-out.", "Move one of them."))
        for cs, ce, cpath in co_spans:
            if cs < e and s < ce:
                issues.append(Issue("cutout_overlap", path, f"It overlaps {cpath}.", "Merge them into one cut-out or move one."))
        co_spans.append((s, e, path))
    if len(fin.cutouts) > fx.CAPS["cutout"]:
        issues.append(Issue("too_many_fx", "cutouts", f"{len(fin.cutouts)} cut-outs in one reel (at most {fx.CAPS['cutout']}).", "Keep one or two strong moments."))
    return issues


def cutout_face_issues(ws, fin: FinishPlan, story: StoryPlan, words: WordTable) -> list[Issue]:
    """A cut-out needs exactly one person on screen through its span (perception/faces.json): with two people the
    segmenter cuts out both, with none it has nothing to cut. Nothing to read when the plan has no cut-outs."""
    if not fin.cutouts:
        return []
    from reel import fx

    faces = _perception(ws, "faces.json") or {}
    items = {it.id: it for it in story.items}
    by = words.by_index()
    issues = []
    drop = "Use a backdrop (dim) on this line instead, or pick a line where one speaker is clearly on screen."
    for n, c in enumerate(fin.cutouts):
        it, a, b = items.get(c.item), by.get(c.from_word), by.get(c.to_word)
        if it is None or a is None or b is None:
            continue
        window = [s for s in (faces.get(it.clip) or {}).get("samples", []) if a.start_us <= s["t_us"] <= b.end_us]
        if len(window) < 2:
            issues.append(Issue("cutout_no_face_data", f"cutouts[{n}]", f"Item {c.item} has {len(window)} face sample(s) over the cut-out: too few "
                                "to check that one person is on screen.", drop))
            continue
        one = sum(1 for s in window if len(s.get("faces") or []) == 1) / len(window)
        if one < fx.CUTOUT_ONE_FACE_SHARE:
            issues.append(Issue("cutout_needs_one_person", f"cutouts[{n}]", f"Exactly one face in only {one:.0%} of the samples over the cut-out "
                                f"(needs {fx.CUTOUT_ONE_FACE_SHARE:.0%}): the matte would cut out several people, or nobody.", drop))
    return issues


def perception_issues(ws, fin: FinishPlan, story: StoryPlan, words: WordTable) -> list[Issue]:
    """Every check that needs the workspace's perception: split screens and cut-outs."""
    return layout_face_issues(ws, fin, story, words) + cutout_face_issues(ws, fin, story, words)


def validate_layout_faces(fin: FinishPlan, story: StoryPlan, words: WordTable, faces: dict | None, speakers: dict | None = None) -> list[Issue]:
    """A `stack` needs two people side by side through the whole item (perception/faces.json, speakers.json): two
    comparable faces whose boxes don't overlap (reel.framing.face_pair) in at least STACK_MIN_SHARE of the item's face
    samples, and not an over-the-shoulder angle (speakers.json sees one readable face: the other is the back of a head)."""
    from reel import framing

    items = {it.id: it for it in story.items}
    by = words.by_index()
    issues: list[Issue] = []
    drop = "Remove this layout (a split screen needs both people on screen for the whole line), or stack an item from a wide two-shot."
    for n, lay in enumerate(fin.layouts):
        it = items.get(lay.item)
        a, b = (by.get(it.word_start), by.get(it.word_end)) if it else (None, None)
        if it is None or a is None or b is None:
            continue  # validate_layouts / validate_story report these
        path = f"layouts[{n}]"
        clip_faces = (faces or {}).get(it.clip) or {}
        window = [s for s in clip_faces.get("samples", []) if a.start_us <= s["t_us"] <= b.end_us]
        if len(window) < framing.STACK_MIN_SAMPLES:
            issues.append(Issue("stack_no_face_data", path, f"Item {lay.item} has {len(window)} face sample(s): too few to check that two people are on screen.",
                                drop))
            continue
        pairs = sum(1 for s in window if framing.face_pair(s.get("faces")))
        share = pairs / len(window)
        if share < framing.STACK_MIN_SHARE:
            two = sum(1 for s in window if len(s.get("faces") or []) >= 2) / len(window)
            why = ("most of the time the shot shows one face" if two < 0.5 else
                   "the second face comes and goes" if two < framing.STACK_MIN_SHARE else
                   "the two faces overlap, or one is small, in the background")
            issues.append(Issue("stack_needs_two_faces", path, f"Item {lay.item}: two people side by side in only {share:.0%} of its face samples "
                                f"(needs {framing.STACK_MIN_SHARE:.0%}): {why}.", drop))
            continue
        sp = (speakers or {}).get(it.clip)
        tracks = {t["id"]: t for t in (sp or {}).get("tracks") or []}
        if framing.only_visible_face(a.start_us, b.end_us, sp, tracks) is not None:
            issues.append(Issue("stack_back_of_head", path, f"Item {lay.item} is an over-the-shoulder angle: only one face can be read, the other "
                                "is the back of a head.", drop))
    return issues


def _perception(ws, name: str) -> dict | None:
    import json

    p = ws.path("perception", name)
    return json.loads(p.read_text()) if p.exists() else None


def layout_face_issues(ws, fin: FinishPlan, story: StoryPlan, words: WordTable) -> list[Issue]:
    """validate_layout_faces with the workspace's perception (nothing to read when the plan stacks nothing)."""
    if not fin.layouts:
        return []
    return validate_layout_faces(fin, story, words, _perception(ws, "faces.json"), _perception(ws, "speakers.json"))


def stackable_items(ws, story: StoryPlan, words: WordTable) -> list[str]:
    """Story items a `stack` layout would pass validate_layout_faces for (the finish context names them)."""
    from reel.schemas.plan import Layout

    faces, speakers = _perception(ws, "faces.json"), _perception(ws, "speakers.json")
    if not faces:
        return []
    probe = FinishPlan.model_construct(layouts=[Layout(item=it.id, layout="stack", reason="probe") for it in story.items])
    bad = {i.path for i in validate_layout_faces(probe, story, words, faces, speakers)}
    return [it.id for n, it in enumerate(story.items) if f"layouts[{n}]" not in bad]


# ------------------------------------------------------------------ J and L cuts (finish.jl_cuts)


def _jl_structure(fin: FinishPlan, items: dict, order: list[str]) -> list[Issue]:
    """J/L cuts (priorities-design §5), the checks a plan alone can answer: at a line boundary, 4–10 frames, one per
    cut, between lines at normal speed with no hold. The sound and picture checks need the compiled cut points and the
    sound levels: `validate_jl`."""
    from reel.compile import JL_MAX_F, JL_MIN_F

    issues: list[Issue] = []
    altered = {s.item for s in fin.speeds} | {h.item for h in fin.holds}
    seen: set[str] = set()
    for n, c in enumerate(fin.jl_cuts):
        path = f"jl_cuts[{n}]"
        _range_check(issues, f"{path}.frames", c.frames, JL_MIN_F, JL_MAX_F, "J/L length")
        if c.item not in items:
            line = c.item.rsplit(".", 1)[0]
            if line in items:  # a shot id ("k03.2"): a pause-tightening jump cut inside line k03
                issues.append(Issue("jl_inside_line", f"{path}.item", f"'{c.item}' is a jump cut inside line {line}; J/L cuts go only between lines.",
                                    f"Name the line after a cut between two lines (one of {order[1:]}), or remove it."))
            else:
                issues.append(Issue("unknown_item", f"{path}.item", f"Story item '{c.item}' does not exist.", f"Use one of {order[1:]}."))
            continue
        if c.item == order[0]:
            issues.append(Issue("jl_first_item", f"{path}.item", f"{c.item} is the first line: there is no cut before it.",
                                "`item` is the line AFTER the cut; name a later line or remove it."))
            continue
        if c.item in seen:
            issues.append(Issue("jl_duplicate", f"{path}.item", f"The cut before {c.item} already has a J/L.", "Keep one J/L per cut."))
        seen.add(c.item)
        prev = order[order.index(c.item) - 1]
        if {prev, c.item} & altered:
            issues.append(Issue("jl_not_plain", path, f"{prev} or {c.item} has a speed change or a hold.",
                                "J/L cuts only join lines at normal speed with no freeze; remove it or the speed/hold."))
    return issues


def validate_jl(fin: FinishPlan, story: StoryPlan, words: WordTable, clips: dict, fps, idx: Indexes, *, levels: dict | None,
                edges: dict | None = None, vad: dict | None = None, scene_cuts: dict | None = None, speakers: dict | None = None) -> list[Issue]:
    """The J/L checks that need the compiled cut points (compile.jl_plan, the same rule compile cuts by): never inside a
    continuous take, only where the picture changes, and only where the extra sound is quiet. Run it on a plan that
    passes `validate_finish` (it compiles the plan)."""
    from reel.compile import JL_STRUCTURE, CompileError, compile_timeline, jl_plan

    if not fin.jl_cuts:
        return []
    try:
        tl = compile_timeline(story, fin.model_copy(update={"jl_cuts": []}), words, clips, fps, idx, edges=edges, vad=vad,
                              scene_cuts=scene_cuts, levels=levels or None)
    except (CompileError, KeyError):
        return []  # the plan has other errors; validate_finish names them
    _ok, problems = jl_plan(tl.video, story, fin.jl_cuts, words, clips, fps, levels, edges=edges, scene_cuts=scene_cuts, speakers=speakers)
    return [Issue(p.code, f"jl_cuts[{p.n}]", p.message, p.fix) for p in problems if p.code not in JL_STRUCTURE]


# ------------------------------------------------------------------ patches


def apply_story_patch(plan: StoryPlan, patch: StoryPatch) -> tuple[StoryPlan, list[Issue]]:
    """Apply insert/replace/delete ops by item id. Untouched items are carried over unchanged."""
    items = list(plan.items)
    issues: list[Issue] = []

    def pos(item_id: str) -> int | None:
        return next((k for k, it in enumerate(items) if it.id == item_id), None)

    for n, op in enumerate(patch.ops):
        path = f"ops[{n}]"
        if op.op == PatchOpKind.delete:
            k = pos(op.target)
            if k is None:
                issues.append(Issue("unknown_item", f"{path}.target", f"Cannot delete missing item '{op.target}'.", "Use an existing item id."))
            else:
                items.pop(k)
        elif op.op == PatchOpKind.replace:
            k = pos(op.target)
            if k is None or op.item is None:
                issues.append(Issue("bad_replace", path, "replace needs an existing target and an item.", "Set target to an existing id and provide item."))
            else:
                items[k] = op.item
        elif op.op == PatchOpKind.insert:
            if op.item is None:
                issues.append(Issue("bad_insert", path, "insert needs an item.", "Provide the new item."))
                continue
            if op.after == "^":
                items.insert(0, op.item)
            else:
                k = pos(op.after)
                if k is None:
                    issues.append(Issue("unknown_item", f"{path}.after", f"Cannot insert after missing item '{op.after}'.", "Use an existing item id or '^'."))
                else:
                    items.insert(k + 1, op.item)
    return plan.model_copy(update={"items": items}), issues


NUMBER_WINDOW = 8  # words either side of a graphic's window where its number may be said
NUMBER_KINDS = ("keyword_card", "counter", "text_card", "cta_card", "lower_third", "callout")


def number_checks(fin: FinishPlan, story: StoryPlan, words: WordTable) -> list[tuple[str, str, str, list[str]]]:
    """On-screen numbers against the numbers said around them (reel.numbers): (path, shown text, status, detail)
    for every title/graphic that is not 'ok'. Used by validate_finish (before render) and the `numbers` QA gate."""
    from reel import numbers

    items = {it.id: it for it in story.items}
    by = words.by_index()

    def said(item_id: str, lo: int, hi: int) -> str:
        it = items.get(item_id)
        if not it:
            return ""
        return " ".join(by[i].text for i in range(max(it.word_start, lo), min(it.word_end, hi) + 1) if i in by)

    checks = []
    if fin.hook_title.text.strip() and story.items:
        first = story.items[0]
        checks.append(("hook_title.text", fin.hook_title.text, said(first.id, first.word_start, first.word_end)))
    for n, g in enumerate(fin.graphics):
        if g.kind.value not in NUMBER_KINDS or g.item not in items:
            continue
        # a counter's number is the claim; any other card may number a list the reel shows ("1 · Enjoyment")
        shown = numbers.counter_text(g.text, g.value) if g.kind.value == "counter" else numbers.strip_list_marker(g.text)
        checks.append((f"graphics[{n}].text", shown, said(g.item, g.from_word - NUMBER_WINDOW, g.to_word + NUMBER_WINDOW)))
    for n, m in enumerate(fin.motion):  # motion text is checked like a card's (list markers allowed); a group hears all its lines
        if m.item not in items or (m.to_item and m.to_item not in items):
            continue
        for suffix, text in motion_texts(m):
            checks.append((f"motion[{n}].{suffix}", numbers.strip_list_marker(text), motion_said(m, story, words, NUMBER_WINDOW)))
    for n, s in enumerate(fin.scenes):  # scene text like a card's; a stat_scene's number like a counter's (it must be said)
        if s.item not in items or (s.to_item and s.to_item not in items):
            continue
        said_s = motion_said(s, story, words, NUMBER_WINDOW)
        if s.kind.value == "stat_scene":
            checks.append((f"scenes[{n}].text", numbers.counter_text(s.text, s.value), said_s))
            continue
        texts = [("text", s.text)] if s.text.strip() else []
        if s.kind.value == "list_scene":
            texts += [(f"items[{k}]", x) for k, x in enumerate(s.items)]
        checks += [(f"scenes[{n}].{suffix}", numbers.strip_list_marker(t), said_s) for suffix, t in texts]
    out = []
    for path, shown, spoken in checks:
        status, detail = numbers.compare(shown, spoken)
        if status != "ok":
            out.append((path, shown, status, detail))
    return out


def number_issues(fin: FinishPlan, story: StoryPlan, words: WordTable) -> list[Issue]:
    """A clear mismatch is an error (the Editor fixes it before any render); a number nobody says nearby is a warning —
    except on a counter: it exists to land on a number the speaker says, and its count-up flashes more numbers nobody
    said (gold reel: "~33% lean mass" counting up through 29% for "about a third" in medical advice)."""
    out = []
    for path, shown, status, detail in number_checks(fin, story, words):
        counter = (path.startswith("graphics[") and fin.graphics[int(path[9:path.index("]")])].kind.value == "counter") or (
            path.startswith("scenes[") and fin.scenes[int(path[7:path.index("]")])].kind.value == "stat_scene")
        if status == "mismatch":
            out.append(Issue("number_mismatch", path, f"“{shown}”: {'; '.join(detail)}.",
                             "Show the number the speaker says (or drop it): on-screen numbers must match the speech."))
        elif counter:
            out.append(Issue("counter_unspoken", path, f"“{shown}”: {'; '.join(detail)}.",
                             "A counter must land on a number the speaker says, on the word that says it. When the speech has "
                             "no exact number (\"about a third\"), drop the counter or use a keyword_card with the speaker's words."))
        else:
            out.append(Issue("number_unspoken", path, f"“{shown}”: {'; '.join(detail)}.",
                             "Check the number is right; on-screen numbers should echo what is said.", "warning"))
    return out


def validate_graphics(fin, items, order, uid, need_item, in_item, idx, has_logo: bool | None = None) -> list[Issue]:
    issues: list[Issue] = []
    from reel.compile import WHOLE_REEL_GRAPHICS

    seen_whole: set[str] = set()
    for n, g in enumerate(fin.graphics):
        path, kind = f"graphics[{n}]", g.kind.value
        uid(f"{path}.id", g.id)
        styles, positions = GRAPHIC_STYLES[kind]
        if g.style not in styles:
            issues.append(Issue("bad_style", f"{path}.style", f"Style '{g.style}' is not valid for {kind}.", f"Use one of {sorted(styles)}."))
        if g.position not in positions:
            issues.append(Issue("bad_position", f"{path}.position", f"Position '{g.position}' is not valid for {kind}.", f"Use one of {sorted(positions)}."))
        if kind in WHOLE_REEL_GRAPHICS:
            if kind in seen_whole:
                issues.append(Issue("duplicate_graphic", path, f"Only one {kind} per reel.", "Remove the extra one."))
            seen_whole.add(kind)
        elif need_item(f"{path}.item", g.item):
            in_item(f"{path}.from_word", g.item, g.from_word)
            in_item(f"{path}.to_word", g.item, g.to_word)
            if g.from_word > g.to_word:
                issues.append(Issue("reversed_range", path, "from_word is after to_word.", "Swap them."))
        words = len(g.text.split())
        if kind in GRAPHIC_MAX_WORDS and words > GRAPHIC_MAX_WORDS[kind]:
            issues.append(Issue("graphic_text_too_long", f"{path}.text", f"{kind} text has {words} words.",
                                f"Cut it to ≤ {GRAPHIC_MAX_WORDS[kind]} words — on-screen text is read in a glance."))
        needs_text = {"keyword_card", "lower_third", "text_card", "cta_card", "counter"}
        if kind in needs_text and not g.text.strip():
            issues.append(Issue("graphic_needs_text", f"{path}.text", f"{kind} needs text.", "Write the on-screen text."))
        if kind == "emoji_pop":
            from reel import emoji as emoji_mod

            if not g.emoji.strip():
                issues.append(Issue("graphic_needs_emoji", f"{path}.emoji", "emoji_pop needs one emoji.", "Put a single emoji in `emoji`."))
            elif emoji_mod.ICON_SET.exists() and emoji_mod.name(g.emoji) is None:
                issues.append(Issue("unknown_emoji", f"{path}.emoji", f"'{g.emoji}' is not a single standard emoji.",
                                    "Use one standard emoji character (no text, no custom sequences)."))
        if kind == "counter":
            if "{n}" not in g.text:
                issues.append(Issue("counter_format", f"{path}.text", "Counter text must contain {n} where the number goes.", 'E.g. "{n}%" or "₹{n} crore".'))
            if g.value <= 0:
                issues.append(Issue("counter_value", f"{path}.value", "Counter value must be positive.", "Set the number it counts up to."))
        if kind == "callout" and g.position == "point" and not (0 <= g.x <= 1 and 0 <= g.y <= 1):
            issues.append(Issue("callout_point", path, "A point callout needs x and y between 0 and 1 (fractions of the source frame on the contact sheet).",
                                "Read the point off the contact sheet, or use position face."))
        if kind == "counter" and g.value > 0 and round(g.value, 2) != g.value:
            issues.append(Issue("counter_decimals", f"{path}.value", f"Counter value {g.value} has more than 2 decimals.",
                                "Round it the way it is said (the counter shows the exact number)."))
        if kind == "lottie":
            known = getattr(idx, "lottie", {}) or {}
            if not g.asset.strip():
                issues.append(Issue("graphic_needs_asset", f"{path}.asset", "lottie needs an animation id in `asset`.", "Pick one from the Lottie library list."))
            elif g.asset not in known:
                issues.append(Issue("unknown_lottie", f"{path}.asset", f"'{g.asset}' is not in the Lottie library.", "Use an id from the Lottie library list."))
            else:
                issues += _refused(idx, g.asset, f"{path}.asset", "Animation")
        if kind == "cta_card" and g.item != order[-1]:
            issues.append(Issue("cta_not_last", f"{path}.item", "The CTA card belongs on the last item.", f"Use item {order[-1]}."))
    issues += _top_band_clashes(fin, items, order)
    if sum(g.kind.value == "lottie" for g in fin.graphics) > LOTTIE_MAX:
        issues.append(Issue("too_many_lottie", "graphics", f"More than {LOTTIE_MAX} Lottie animations in one reel.",
                            "Keep 0–3: an animation is an accent on a moment, not decoration."))
    if len(fin.graphics) > GRAPHICS_MAX:
        issues.append(Issue("too_many_graphics", "graphics", f"{len(fin.graphics)} graphics in one reel.",
                            f"Keep at most {GRAPHICS_MAX}: graphics compete with the speaker.", "warning"))
    return issues


CENTER_GRAPHICS = {("keyword_card", "center"), ("counter", "center"), ("lottie", "center")}  # graphics drawn near 0.46 H (motion's center band)
TOP_BAND = {("lower_third", ""), ("lower_third", "bar"), ("lower_third", "tag"), ("emoji_pop", ""), ("emoji_pop", "upper_left"),
            ("emoji_pop", "upper_right"), ("counter", ""), ("counter", "upper"), ("keyword_card", ""), ("keyword_card", "upper"),
            ("cta_card", ""), ("cta_card", "bar"), ("lottie", "upper_left"), ("lottie", "upper_right")}


def _band(g) -> bool:
    key = (g.kind.value, g.position if g.kind.value != "lower_third" else g.style)
    return (g.kind.value, g.position) in TOP_BAND or key in TOP_BAND


def _top_band_clashes(fin, items, order) -> list[Issue]:
    """Graphics placed in the top band must not share it in time: with each other, or with the hook title over
    the opening line (both would draw in the same place)."""
    from reel.compile import WHOLE_REEL_GRAPHICS

    issues = []
    tops = [(n, g) for n, g in enumerate(fin.graphics) if g.kind.value not in WHOLE_REEL_GRAPHICS and _band(g) and g.item in items]
    if fin.hook_title.text.strip() and order:
        for n, g in tops:
            if g.item == order[0]:
                issues.append(Issue("graphic_under_title", f"graphics[{n}]", f"{g.kind.value} sits in the top band during the opening line, "
                                    "where the hook title is.", "Move it to a later item, use position center/beside_face, or drop the hook title."))
    for (n1, a), (n2, b) in ((x, y) for i, x in enumerate(tops) for y in tops[i + 1:]):
        if a.item == b.item and a.from_word <= b.to_word and b.from_word <= a.to_word:
            issues.append(Issue("graphics_overlap", f"graphics[{n2}]", f"{b.kind.value} and {a.kind.value} (graphics[{n1}]) share the top band at the same time.",
                                "Give them different words, or move one to another position."))
    return issues


# ------------------------------------------------------------------ motion track (finish.motion; reel.motion)


def _out_us(story: StoryPlan, words: WordTable) -> dict[str, tuple[int, int]]:
    """Per item: (approximate output start µs, its first word's source start µs), from the kept word ranges (before
    pause tightening): enough to tell which elements share the screen."""
    by = words.by_index()
    out, t = {}, 0
    for it in story.items:
        a, b = by.get(it.word_start), by.get(it.word_end)
        if a is None or b is None:
            continue
        out[it.id] = (t, a.start_us)
        t += max(0, b.end_us - a.start_us)
    return out


def motion_said(m, story: StoryPlan, words: WordTable, window: int) -> str:
    """The words said over a motion element's span (a group: across its items), `window` words either side."""
    from reel.compile import group_items

    by = words.by_index()
    items = {it.id: it for it in story.items}
    ids = group_items(story, m.item, m.to_item)
    out = []
    for k, iid in enumerate(ids):
        it = items[iid]
        lo = m.from_word - window if k == 0 else it.word_start
        hi = m.to_word + window if k == len(ids) - 1 else it.word_end
        out += [by[i].text for i in range(max(it.word_start, lo), min(it.word_end, hi) + 1) if i in by]
    return " ".join(out)


def motion_texts(m) -> list[tuple[str, str]]:
    """(path suffix, on-screen text) a motion element shows."""
    if m.kind.value == "number_tiles":
        return [(f"items[{k}]", s) for k, s in enumerate(m.items)]
    return [("text", m.text)] if m.text.strip() else []  # orbit_ring items are icons, not text


CUTAWAY_MAX_US = 2_000_000  # a camera shot inside a clip this short is a cutaway (a reaction shot of someone else)


def validate_motion_shots(fin: FinishPlan, story: StoryPlan, words: WordTable, scene_cuts: dict[str, list[int]] | None) -> list[Issue]:
    """A list point's label pops on the speaker's own shot, never on a cutaway (P0 trial: '2 Satisfaction' popped over the
    host's reaction shot). A shot is a cutaway when the camera cuts away and back inside a clip within CUTAWAY_MAX_US;
    the fix names the first word of the point said after the cutaway ends."""
    if not scene_cuts:
        return []
    by = words.by_index()
    issues = []
    for k, m in enumerate(fin.motion):
        if m.kind.value != "number_tiles":
            continue
        for n, w in enumerate(m.reveal_words):
            word = by.get(w)
            if word is None:
                continue
            cuts = sorted(scene_cuts.get(word.clip) or [])
            a = max((c for c in cuts if c <= word.start_us), default=None)
            b = min((c for c in cuts if c > word.start_us), default=None)
            if a is None or b is None or b - a >= CUTAWAY_MAX_US:
                continue
            it = next((x for x in story.items if x.clip == word.clip and x.word_start <= w <= x.word_end), None)
            after = [i for i in range(w + 1, (it.word_end if it else w) + 1) if i in by and by[i].start_us >= b]
            label = m.items[n] if n < len(m.items) else f"point {n + 1}"
            fix = (f"Start point {n + 1} on word {after[0]} ('{by[after[0]].text}'), said once the camera is back on the speaker"
                   if after and (n + 1 >= len(m.reveal_words) or after[0] < m.reveal_words[n + 1]) else
                   "Start that point on a word said on the speaker's own shot, not during the cutaway")
            issues.append(Issue("motion_on_cutaway", f"motion[{k}].reveal_words[{n}]",
                                f"Tile {n + 1} ('{label}') pops on '{word.text}' during a {(b - a) / 1e6:.1f} s cutaway (the camera is on "
                                "someone else): the label would sit on the wrong person.", fix))
    return issues


def _hidden_words_issue(path: str, m, span: list[int], by: dict) -> list[Issue]:
    """An element that hides the captions must show every word said over it (coverage trial, reel 3: the payoff stack
    'LIFESTYLE' hid 'pulls the trigger'). Compile keeps the captions on for the words it doesn't show
    (compile.shown_windows), so this is a warning that names them and how to make the element carry the line."""
    from reel import motion as mo
    from reel.compile import _bare

    shown = {_bare(t) for t in mo.stack_words(m.text)}
    said = [(i, by[i].text) for i in span if i in by and not by[i].filler]
    missing = [t for _i, t in said if _bare(t) not in shown]
    if not missing:
        return []
    on = [i for i, t in said if _bare(t) in shown]
    trim = []
    if on and on[0] != m.from_word:
        trim.append(f"from_word {on[0]} ('{by[on[0]].text}')")
    if on and on[-1] != m.to_word:
        trim.append(f"to_word {on[-1]} ('{by[on[-1]].text}')")
    span_fix = f"Set {' and '.join(trim)} so it spans only the words it shows, or " if trim else ""
    return [Issue("motion_hides_words", f"{path}.text", f"{m.kind.value} '{m.text}' hides the captions over "
                  f"'{' '.join(t for _i, t in said)}' but doesn't show {', '.join(repr(t) for t in missing)}: the captions stay on for "
                  "those words, under the element.",
                  f"{span_fix}set hide_caption false, or show those words in text (≤ {mo.STACK_MAX_WORDS} words).", "warning")]


def validate_motion(fin: FinishPlan, story: StoryPlan, words: WordTable, uid=None) -> list[Issue]:
    """The motion track (docs/product/motion-track-spec.md §4): ids; items and words inside items; a group's `to_item`
    after its `item`; reveal words inside the span and in order; per-kind limits (stack ≤ 4 words, tiles ≤ 5, one tracker
    at a time, ≤ 1 orbit_ring / burst per 10 s); no two elements in one band at once (nor with a top-band graphic); none
    in the hook title's band during the opening line; only kinds the renderer draws."""
    from reel import motion as mo
    from reel.compile import GRAPHIC_MIN_US, GRAPHIC_MIN_US_BY_KIND, TITLE_MAX_US, TITLE_MIN_US, WHOLE_REEL_GRAPHICS, group_items, mark_target, span_words

    issues: list[Issue] = []
    items = {it.id: it for it in story.items}
    order = [it.id for it in story.items]
    by = words.by_index()
    pos = _out_us(story, words)
    unconfirmed = {norm(w.original_text or w.text) for w in words.words if w.vocab_suspect}

    def t_us(item_id: str, w: int, end: bool = False) -> int:
        start, src0 = pos.get(item_id, (0, 0))
        word = by.get(w)
        return start + (((word.end_us if end else word.start_us) - src0) if word else 0)

    spans: list[tuple[int, object, int, int, set[str]]] = []  # (n, element, start µs, end µs, bands it occupies)
    for n, m in enumerate(fin.motion):
        path, kind = f"motion[{n}]", m.kind.value
        if uid is not None:
            uid(f"{path}.id", m.id)
        if kind not in mo.DRAWN:
            issues.append(Issue("motion_not_drawn", f"{path}.kind", f"{kind} is not drawn in this build.",
                                f"Remove it, or use one of {sorted(mo.DRAWN)}."))
        if m.style not in mo.STYLES.get(kind, {""}):
            issues.append(Issue("bad_style", f"{path}.style", f"Style '{m.style}' is not valid for {kind}.",
                                f"Use one of {sorted(mo.STYLES.get(kind, {''}))}."))
        if m.band.value == "behind_head":
            issues.append(Issue("motion_band_unavailable", f"{path}.band", "behind_head is the hook title's single matte window in this build.",
                                "Use band upper, center or lower."))
        if m.item not in items:
            issues.append(Issue("unknown_item", f"{path}.item", f"Story item '{m.item}' does not exist.", f"Use one of {order}."))
            continue
        last = m.item
        if m.to_item:
            if m.to_item not in items:
                issues.append(Issue("unknown_item", f"{path}.to_item", f"Story item '{m.to_item}' does not exist.", f"Use one of {order}, or \"\" for one item."))
                continue
            if order.index(m.to_item) <= order.index(m.item):
                issues.append(Issue("motion_to_item_order", f"{path}.to_item", f"to_item {m.to_item} does not come after item {m.item}.",
                                    "A group names its first line in `item` and a later line in `to_item`; use \"\" for one line."))
                continue
            last = m.to_item
        ok = True
        for fld, iid, w in (("from_word", m.item, m.from_word), ("to_word", last, m.to_word)):
            it = items[iid]
            if not it.word_start <= w <= it.word_end:
                issues.append(Issue("word_outside_item", f"{path}.{fld}", f"Word {w} is outside item {iid} ({it.word_start}–{it.word_end}).",
                                    f"Pick a word between {it.word_start} and {it.word_end}."))
                ok = False
        if not ok:
            continue
        if last == m.item and m.from_word > m.to_word:
            issues.append(Issue("reversed_range", path, "from_word is after to_word.", "Swap them."))
            continue
        ids = group_items(story, m.item, m.to_item)
        seq = [i for iid in ids for i in range(items[iid].word_start, items[iid].word_end + 1)]  # the span's words in output order
        span = seq[seq.index(m.from_word):seq.index(m.to_word) + 1]
        at = {w: k for k, w in enumerate(span)}
        bad_reveal = [w for w in m.reveal_words if w not in at]
        if bad_reveal:
            issues.append(Issue("reveal_outside_span", f"{path}.reveal_words", f"Reveal word(s) {bad_reveal} are not between from_word and to_word.",
                                "Use words inside the element's span."))
        elif any(at[a] >= at[b] for a, b in zip(m.reveal_words, m.reveal_words[1:])):
            issues.append(Issue("reveal_order", f"{path}.reveal_words", "Reveal words are not in spoken order.", "List them in the order they are said."))
        n_words = len(mo.stack_words(m.text))
        if kind == "kinetic_stack":
            if not 1 <= n_words <= mo.STACK_MAX_WORDS:
                issues.append(Issue("motion_text", f"{path}.text", f"kinetic_stack shows {n_words} words.",
                                    f"Write 1–{mo.STACK_MAX_WORDS} words: the line's key words, not the whole caption."))
            elif m.reveal_words and len(m.reveal_words) != n_words:
                issues.append(Issue("reveal_count", f"{path}.reveal_words", f"{len(m.reveal_words)} reveal words for {n_words} stack words.",
                                    "Give one reveal word per stack word, or [] for an even build."))
            if not m.hide_caption:
                issues.append(Issue("motion_caption_repeat", f"{path}.hide_caption", "The captions repeat the stacked words under it.",
                                    "Set hide_caption true: the stack replaces the caption line.", "warning"))
        if kind == "number_tiles":
            if not 2 <= len(m.items) <= mo.TILES_MAX:
                issues.append(Issue("motion_items", f"{path}.items", f"number_tiles has {len(m.items)} items.", f"Use 2–{mo.TILES_MAX} short labels."))
            for k, s in enumerate(m.items):
                if not s.strip() or len(s.strip()) > mo.TILE_MAX_CHARS:
                    issues.append(Issue("motion_item_text", f"{path}.items[{k}]", f"Tile label '{s}' is empty or longer than {mo.TILE_MAX_CHARS} characters.",
                                        "One or two words per tile."))
            if len(m.reveal_words) != len(m.items):
                issues.append(Issue("reveal_count", f"{path}.reveal_words", f"{len(m.reveal_words)} reveal words for {len(m.items)} tiles.",
                                    "Give one reveal word per item: the word where that point starts."))
            if m.band.value == "upper":
                issues.append(Issue("motion_band", f"{path}.band", "number_tiles docks into a tracker in the upper band; its tiles can't start there.",
                                    "Use band lower or center."))
        if kind == "keyword_swap":
            if m.to_word != m.from_word or m.to_item:
                issues.append(Issue("keyword_swap_one_word", path, "keyword_swap changes one caption word.", "Set to_word = from_word and to_item \"\"."))
            if m.face not in mo.FACES:
                issues.append(Issue("bad_face", f"{path}.face", f"Face '{m.face}' is not available.", f"Use one of {sorted(mo.FACES)}."))
            if m.color_role not in mo.COLOR_ROLES:
                issues.append(Issue("bad_color_role", f"{path}.color_role", f"Colour role '{m.color_role}' is not known.", f"Use one of {sorted(mo.COLOR_ROLES)}."))
            if m.hide_caption:
                issues.append(Issue("keyword_swap_hides", f"{path}.hide_caption", "keyword_swap styles a caption word; it can't hide the captions.",
                                    "Set hide_caption false."))
            w = by.get(m.from_word)
            if w is not None and w.filler:
                issues.append(Issue("keyword_swap_not_captioned", f"{path}.from_word", f"Word {m.from_word} ('{w.text}') is a filler: captions skip it.",
                                    "Swap a word that is captioned.", "warning"))
            continue  # a caption word: no band, no box
        if m.hide_caption and kind not in mo.HIDES_CAPTION:
            issues.append(Issue("motion_hides_captions", f"{path}.hide_caption", f"{kind} does not show the line: hiding the captions under it "
                                "would leave the speech unread.", f"Set hide_caption false (only {', '.join(sorted(mo.HIDES_CAPTION))} replaces the captions)."))
        if m.hide_caption and kind in mo.HIDES_CAPTION:
            issues += _hidden_words_issue(path, m, span, by)
        if m.color_role and m.color_role not in mo.COLOR_ROLES:
            issues.append(Issue("bad_color_role", f"{path}.color_role", f"Colour role '{m.color_role}' is not known.", f"Use one of {sorted(mo.COLOR_ROLES)} or \"\"."))
        def icon_ok(fld: str, icon: str) -> None:
            if icon.strip() and mo.icon_uri(icon) is None:
                from reel import icons

                near = icons.nearest(icon)
                issues.append(Issue("unknown_icon", f"{path}.{fld}", f"Icon '{icon}' is not a real id in the icon sets.",
                                    (f"Use one of the nearest real ids: {', '.join(near)} — or another id from the icon menu in the finish "
                                     "context, or one standard emoji." if near else
                                     "Use an id from the icon menu in the finish context, or one standard emoji (the icon sets come with "
                                     "the renderer: renderer/node_modules is missing).")))

        def words_between(lo: int, hi: int, what: str) -> None:
            if not lo <= n_words <= hi:
                issues.append(Issue("motion_text", f"{path}.text", f"{kind} {what} has {n_words} words.", f"Use {lo}–{hi} words." if lo else f"Use ≤ {hi} words."))

        if kind == "icon_pop":
            if not m.icon.strip():
                issues.append(Issue("motion_needs_icon", f"{path}.icon", "icon_pop needs an icon.", "Use an iconify id like lucide:clock, or one emoji."))
            icon_ok("icon", m.icon)
            words_between(0, mo.ICON_LABEL_MAX_WORDS, "label")
        if kind == "mark":
            if m.mark not in mo.MARKS:
                issues.append(Issue("bad_mark", f"{path}.mark", f"Mark '{m.mark}' is not available.", f"Use one of {sorted(mo.MARKS)}."))
            words_between(1, mo.STACK_MAX_WORDS, "text")
        if kind == "path_trail":
            words_between(1, mo.STACK_MAX_WORDS, "text")
            if m.reveal_words and len(m.reveal_words) != n_words:
                issues.append(Issue("reveal_count", f"{path}.reveal_words", f"{len(m.reveal_words)} reveal words for {n_words} words of text.",
                                    "Give one reveal word per word of text, or [] for an even build."))
        if kind == "orbit_ring":
            if m.icon.strip():
                issues.append(Issue("orbit_icon_field", f"{path}.icon", "orbit_ring takes its icons in `items`.", "Move the icon into items; set icon \"\"."))
            if len(m.items) > mo.ORBIT_MAX:
                issues.append(Issue("motion_items", f"{path}.items", f"{len(m.items)} icons on the ring.", f"Use ≤ {mo.ORBIT_MAX} icons, or [] for dots."))
            for k, ic in enumerate(m.items):
                icon_ok(f"items[{k}]", ic)
            if not m.items and not (m.count == 0 or 3 <= m.count <= mo.ORBIT_MAX + 2):
                issues.append(Issue("out_of_range", f"{path}.count", f"orbit_ring count {m.count} is outside 3–{mo.ORBIT_MAX + 2}.", "Use 0 (three dots) or 3–8 dots."))
            if m.style == "face":
                if m.text.strip():
                    issues.append(Issue("motion_text", f"{path}.text", "A ring around the face has no centre word.", "Set text \"\", or use style \"\" for a ring around a word."))
                if m.band.value != "center":
                    issues.append(Issue("motion_band", f"{path}.band", "A ring around the face sits in the center band (it spans the head up to the top band).",
                                        "Set band center."))
            else:
                words_between(1, mo.CENTRE_MAX_WORDS, "centre word")
        if kind == "burst":
            lo, hi = mo.BURST_COUNT
            if not lo <= m.count <= hi:
                issues.append(Issue("out_of_range", f"{path}.count", f"burst count {m.count} is outside {lo}–{hi}.", "Use 6–12 particles."))
            icon_ok("icon", m.icon)
            words_between(0, mo.CENTRE_MAX_WORDS, "centre word")
        for suffix, text in motion_texts(m):
            if any(norm(tok) in unconfirmed for tok in text.split()):
                issues.append(Issue("motion_unconfirmed_name", f"{path}.{suffix}", "The text uses a name the ASR could not confirm.",
                                    "Use the confirmed spelling from the brief, or leave the name out."))
        if mark_target(m, fin.motion, story) is not None:
            continue  # drawn on a kinetic_stack's word, inside that stack: it takes no band of its own
        start = t_us(m.item, m.from_word)
        end = max(start + mo.MIN_US.get(kind, 1_000_000), t_us(last, m.to_word, end=True))
        bands = {m.band.value} | ({"upper"} if kind == "number_tiles" or (kind == "orbit_ring" and m.style == "face") else set())
        spans.append((n, m, start, end, bands))

    def overlap(a0: int, a1: int, b0: int, b1: int) -> bool:
        return a0 < b1 and b0 < a1

    for k, (n1, a, a0, a1, ba) in enumerate(spans):
        for n2, b, b0, b1, bb in spans[k + 1:]:
            if not overlap(a0, a1, b0, b1):
                continue
            if a.kind.value == b.kind.value == "number_tiles":
                issues.append(Issue("motion_tracker_overlap", f"motion[{n2}]", f"Two lists (motion[{n1}] and motion[{n2}]) are on screen at once.",
                                    "One tracker at a time: end the first list before the next starts."))
            elif ba & bb:
                issues.append(Issue("motion_band_clash", f"motion[{n2}]", f"{b.kind.value} and {a.kind.value} (motion[{n1}]) share the "
                                    f"{'/'.join(sorted(ba & bb))} band at the same time.", "Give them different words, or another band."))
    rings = sorted((s, n) for n, m, s, _e, _b in spans if m.kind.value in mo.ACCENT_KINDS)
    for (s1, _n1), (s2, n2) in zip(rings, rings[1:]):
        if s2 - s1 < mo.RING_GAP_S * 1e6:
            issues.append(Issue("motion_too_often", f"motion[{n2}]", f"A designed accent ({' / '.join(sorted(mo.ACCENT_KINDS))}) again after {(s2 - s1) / 1e6:.1f} s.",
                                f"Keep at most one per {mo.RING_GAP_S:.0f} s: it is the reel's big moment."))
    # the hook title over the opening line owns the upper band; graphics own the band they are placed in
    if fin.hook_title.text.strip() and order:
        first = items[order[0]]
        a, b = by.get(first.word_start), by.get(first.word_end)
        dur = (b.end_us - a.start_us) if a and b else 0
        title_end = min(max(dur, TITLE_MIN_US), TITLE_MAX_US)
        taken = {"upper"} if fin.hook_title.style != "behind" else {"upper", "center"}
        for n, m, s, _e, bands in spans:
            if s < title_end and bands & taken:
                issues.append(Issue("motion_under_title", f"motion[{n}]", f"{m.kind.value} uses the {'/'.join(sorted(bands & taken))} band while the "
                                    "hook title is on screen.", "Start it after the opening line, use another band, or drop the hook title."))
    for g_n, g in enumerate(fin.graphics):
        g_band = "upper" if _band(g) else "center" if (g.kind.value, g.position) in CENTER_GRAPHICS else None
        if g.kind.value in WHOLE_REEL_GRAPHICS or g_band is None or g.item not in items:
            continue
        g0 = t_us(g.item, g.from_word)
        g1 = max(g0 + GRAPHIC_MIN_US_BY_KIND.get(g.kind.value, GRAPHIC_MIN_US), t_us(g.item, g.to_word, end=True))
        for n, m, s, e, bands in spans:
            if g_band in bands and overlap(s, e, g0, g1):
                issues.append(Issue("motion_graphic_clash", f"motion[{n}]", f"{m.kind.value} and {g.kind.value} (graphics[{g_n}]) share the {g_band} band "
                                    "at the same time.", "Give them different words, or move one to another band."))
    if len(spans) > mo.MOTION_MAX:
        issues.append(Issue("too_much_motion", "motion", f"{len(spans)} motion elements in one reel.",
                            f"Keep at most {mo.MOTION_MAX}: leave plain beats between them.", "warning"))
    # a keyword swap under an element that hides the captions is never seen
    hidden = {w: n for n, m in enumerate(fin.motion) if m.hide_caption and m.kind.value in mo.HIDES_CAPTION and m.item in items
              for w in span_words(story, m)}
    for n, m in enumerate(fin.motion):
        if m.kind.value in mo.CAPTION_KINDS and m.from_word in hidden:
            issues.append(Issue("keyword_swap_hidden", f"motion[{n}]", f"Word {m.from_word} is under motion[{hidden[m.from_word]}], which hides the captions: "
                                "the swap would never be seen.", "Swap a word on a line that is not stacked, or colour the stack's word instead.", "warning"))
    return issues


# ------------------------------------------------------------------ house style (reel.styles)


def story_seconds(story: StoryPlan, words: WordTable) -> float:
    """Approximate reel length from the kept word ranges (before pause tightening)."""
    by = words.by_index()
    total = 0
    for it in story.items:
        a, b = by.get(it.word_start), by.get(it.word_end)
        if a and b:
            total += max(0, b.end_us - a.start_us)
    return total / 1e6


def fx_counts(fin: FinishPlan) -> dict[str, int]:
    """How many of each P2 footage fx a plan uses (the Style.fx_max keys)."""
    from reel import fx

    out: dict[str, int] = {}
    for t in fin.transitions:
        k = t.type.value
        if k in ("light_leak", "zoom_blur", "flash") or (k == "whip" and fx.designed(t)):
            out[k] = out.get(k, 0) + 1
    bd = sum(el.backdrop.value != "none" for el in [*fin.graphics, *fin.motion])
    if bd:
        out["backdrop"] = bd
    if fin.cutouts:
        out["cutout"] = len(fin.cutouts)
    return out


def fx_style_issues(fin: FinishPlan, style) -> list[Issue]:
    """A style that sets `fx_max` allows only those footage fx, at most that many each (errors: they are caps, like the
    engine's). A style without it has no opinion (the engine caps apply; the finish context offers none)."""
    if style is None or not style.fx_max:
        return []
    issues = []
    for k, n in fx_counts(fin).items():
        if k == "flash" and k not in style.fx_max:
            continue  # the old overlay flash keeps its old rule (style.transitions)
        cap = style.fx_max.get(k, 0)
        if n > cap:
            issues.append(Issue("style_fx_max", "transitions" if k in ("light_leak", "zoom_blur", "whip", "flash") else
                                "cutouts" if k == "cutout" else "graphics",
                                f"House style `{style.name}` allows {cap} {k} per reel; the plan has {n}.",
                                f"Keep at most {cap}" + (" (remove it)." if not cap else ": keep the strongest.")))
    return issues


def validate_style(fin: FinishPlan, style, *, brand=None, idx: Indexes | None = None, reel_s: float | None = None) -> list[Issue]:
    """Departures from the brief's house style. A field in `style.locked` is an error (the Editor must fix it,
    like a brand-kit lock); any other field the style sets gives a warning. Fields the brand kit fixes are never
    checked: brand-kit locks take precedence over the style (styles.brand_fixed / skip_tokens)."""
    from reel import styles as styles_mod

    if style is None:
        return []
    skip, skip_tok = styles_mod.brand_fixed(brand), styles_mod.skip_tokens(brand)
    issues: list[Issue] = []

    def bad(field: str, path: str, message: str, fix: str) -> None:
        if field in skip:
            return
        locked = field in style.locked
        issues.append(Issue("style_locked" if locked else "style_departure", path,
                            f"House style `{style.name}`{' (locked)' if locked else ''}: {message}", fix, "error" if locked else "warning"))

    def near(a: float | None, b: float | None, tol: float = 0.1) -> bool:
        return a is None or b is None or abs(a - b) <= tol + 1e-9

    if style.caption_family and fin.captions.family != style.caption_family:
        bad("caption_family", "captions.family", f"caption family is {fin.captions.family!r}, the style uses {style.caption_family!r}.",
            f"Set captions.family to {style.caption_family!r}.")
    toks = {t.key: t.value for t in fin.captions.tokens}
    for k, v in style.caption_tokens.items():
        if k not in skip_tok and toks.get(k) != v:
            bad("caption_tokens", f"captions.tokens.{k}", f"token {k} is {toks.get(k)!r}, the style sets {v!r}.", f"Add token {k}={v!r}.")
    if style.look and fin.grade.look != style.look:
        bad("look", "grade.look", f"look is {fin.grade.look!r}, the style uses {style.look!r}.", f"Set grade.look to {style.look!r}.")
    for f, attr in (("look_strength", "strength"), ("grain", "grain"), ("vignette", "vignette")):
        want, got = getattr(style, f), getattr(fin.grade, attr)
        if not near(got, want):
            bad(f, f"grade.{attr}", f"grade.{attr} is {got}, the style uses {want}.", f"Set grade.{attr} to {want} (±0.1).")
    if style.transitions is not None:
        for n, t in enumerate(fin.transitions):
            if t.type.value != "cut" and t.type.value not in style.transitions:
                bad("transitions", f"transitions[{n}].type", f"'{t.type.value}' is not one of the style's transitions "
                    f"({', '.join(style.transitions) or 'hard cuts only'}).", "Use an allowed transition or a hard cut (remove it).")
    if style.sfx_categories is not None:
        for n, c in enumerate(fin.sfx):
            cat = ((idx.sfx.get(c.sfx) if idx else None) or {}).get("category", "other")
            if cat not in style.sfx_categories:
                bad("sfx_categories", f"sfx[{n}].sfx", f"SFX category {cat!r} is not one the style uses ({', '.join(style.sfx_categories) or 'no SFX'}).",
                    "Pick an SFX from an allowed category, or drop the cue.")
    if style.sfx_per_min is not None and reel_s and reel_s > 0:
        rate = len(fin.sfx) / (reel_s / 60)
        if not style.sfx_per_min * 0.5 - 1 <= rate <= style.sfx_per_min * 1.5 + 1:
            bad("sfx_per_min", "sfx", f"{rate:.1f} SFX cues per minute, the style uses about {style.sfx_per_min}.",
                f"Use about {round(style.sfx_per_min * reel_s / 60)} cues for this {reel_s:.0f} s reel.")
    track = fin.music.track
    if style.music_mood is not None:
        mood = "none" if track == "none" else ((idx.music.get(track) if idx else None) or {}).get("mood")
        if mood != style.music_mood:
            bad("music_mood", "music.track", f"music mood is {mood!r}, the style uses {style.music_mood!r}.",
                "Use no music (track none)." if style.music_mood == "none" else f"Pick a {style.music_mood!r} track from the music library.")
    if style.music_energy is not None and track != "none":
        energy = ((idx.music.get(track) if idx else None) or {}).get("energy")
        if energy is not None and energy != style.music_energy:
            bad("music_energy", "music.track", f"music energy is {energy!r}, the style uses {style.music_energy!r}.",
                f"Pick a track with energy {style.music_energy!r}.")
    for n, g in enumerate(fin.graphics):
        k = g.kind.value
        if style.graphic_kinds is not None and k not in style.graphic_kinds:
            bad("graphic_kinds", f"graphics[{n}].kind", f"{k} is not one of the style's graphics ({', '.join(style.graphic_kinds) or 'none'}).",
                "Remove it or use an allowed kind.")
        elif k in style.graphic_styles and (g.style or "") != style.graphic_styles[k]:
            bad("graphic_styles", f"graphics[{n}].style", f"{k} style is {g.style!r}, the style uses {style.graphic_styles[k]!r}.",
                f"Set style to {style.graphic_styles[k]!r}.")
    for n, m in enumerate(fin.motion):  # the allow-list covers motion kinds too
        k = m.kind.value
        if style.graphic_kinds is not None and k not in style.graphic_kinds:
            bad("graphic_kinds", f"motion[{n}].kind", f"{k} is not one of the style's graphic or motion kinds ({', '.join(style.graphic_kinds) or 'none'}).",
                "Remove it or use an allowed kind.")
        elif k in style.graphic_styles and (m.style or "") != style.graphic_styles[k]:
            bad("graphic_styles", f"motion[{n}].style", f"{k} style is {m.style!r}, the style uses {style.graphic_styles[k]!r}.",
                f"Set style to {style.graphic_styles[k]!r}.")
    issues += fx_style_issues(fin, style)
    from reel import coverage as coverage_mod
    from reel import motion as mo

    if coverage_mod.targets(style):  # coverage styles only (the default style's validation is unchanged)
        for n, m in enumerate(fin.motion):
            if m.kind.value == "kinetic_stack" and len(m.text.strip()) > mo.STACK_MAX_CHARS:
                # coverage trial reel 3: 'Lifestyle pulls the trigger' fitted into one line at caption size, smaller than the
                # captions it hid (a Reviewer major on the payoff)
                issues.append(Issue("motion_text_long", f"motion[{n}].text", f"'{m.text.strip()}' is {len(m.text.strip())} characters: one line "
                                    "of it would be smaller than the captions it replaces.", f"Keep a stack ≤ {mo.STACK_MAX_CHARS} characters: its "
                                    "1–3 key words; leave the rest to the captions, or show the line as a type_scene."))
    titled = bool(fin.hook_title.text.strip())
    if style.hook_title == "none" and titled:
        bad("hook_title", "hook_title.text", "the style uses no hook title.", 'Set hook_title.text to "".')
    elif style.hook_title in ("card", "behind") and titled and fin.hook_title.style != style.hook_title:
        bad("hook_title", "hook_title.style", f"hook title style is {fin.hook_title.style!r}, the style uses {style.hook_title!r}.",
            f"Set hook_title.style to {style.hook_title!r}.")
    for n, p in enumerate(fin.punch_ins):
        if style.punch_in == "none":
            bad("punch_in", f"punch_ins[{n}]", "the style uses no punch-ins.", "Remove the punch-ins.")
        elif style.punch_in == "instant" and p.ramp_frames > 0:
            bad("punch_in", f"punch_ins[{n}].ramp_frames", "the style punches in instantly.", "Set ramp_frames to 0.")
        elif style.punch_in == "ramped" and p.ramp_frames == 0:
            bad("punch_in", f"punch_ins[{n}].ramp_frames", "the style ramps its punch-ins.", "Give it ramp_frames (6–12 typical).")
        if style.punch_in_max_scale is not None and p.scale > style.punch_in_max_scale + 1e-9:
            bad("punch_in_max_scale", f"punch_ins[{n}].scale", f"scale {p.scale} is above the style's {style.punch_in_max_scale}.",
                f"Use a scale ≤ {style.punch_in_max_scale}.")
    # pacing (max_pause_ms, cuts_per_min) is decided by the story pass and the cut engine, and measured only after the
    # render (qa/pace.json): it is guidance in the context, not checked against a finish plan
    return issues


# ------------------------------------------------------------------ coverage-first scenes (finish.scenes / finish.coverage)


def _scene_span(s, story: StoryPlan) -> list[int]:
    """The global word indices a scene spans, in output order (across its items); [] when its anchors don't fit."""
    from reel.compile import span_words

    return span_words(story, s)


def _said_in_order(keys: list[str], said: list[str]) -> bool:
    k = 0
    for w in said:
        if k < len(keys) and w == keys[k]:
            k += 1
    return k == len(keys)


def validate_scenes(fin: FinishPlan, story: StoryPlan, words: WordTable, idx: Indexes, uid=None) -> list[Issue]:
    """Designed full-screen scenes (reel.scene_kit) and the coverage list. Rules apply only when a plan has scenes or a
    coverage list: a plan written before them gets no new issue (cached plans stay valid).
    - anchors: items, words inside them, `to_item` after `item`, reveal words inside the span and in order;
    - length: scene_kit.MIN_US … MAX_US[kind]; never in the reel's first second or under the hook title;
    - per kind: key words that are said in the span (type / quote), 2–5 short list points, 1–3 real icons, a stat's {n};
    - nothing else draws over a scene: no motion element, graphic, b-roll, effect, cut-out or transition at a cut it covers;
    - variety: never more than scene_kit.SAME_KIND_RUN scenes of one kind in a row."""
    from reel import motion as mo
    from reel import scene_kit
    from reel.compile import TITLE_MAX_US, TITLE_MIN_US, WHOLE_REEL_GRAPHICS, _bare, group_items

    if not fin.scenes and not fin.coverage:
        return []
    issues: list[Issue] = []
    items = {it.id: it for it in story.items}
    order = [it.id for it in story.items]
    by = words.by_index()
    pos = _out_us(story, words)

    def t_us(item_id: str, w: int, end: bool = False) -> int:
        start, src0 = pos.get(item_id, (0, 0))
        word = by.get(w)
        return start + (((word.end_us if end else word.start_us) - src0) if word else 0)

    def quote(w: int) -> str:
        return f"{w} '{by[w].text}'" if w in by else str(w)

    spans: list[tuple[int, int, int]] = []  # (start µs, end µs, n)
    for n, s in enumerate(fin.scenes):
        path, kind = f"scenes[{n}]", s.kind.value
        if uid is not None:
            uid(f"{path}.id", s.id)
        if s.style not in ("", *scene_kit.STYLES):
            issues.append(Issue("bad_style", f"{path}.style", f"Scene style '{s.style}' is not available.", f"Use one of {list(scene_kit.STYLES)} (\"\" = dark)."))
        if s.color_role not in ("", *scene_kit.COLOR_ROLES):
            issues.append(Issue("bad_color_role", f"{path}.color_role", f"Colour role '{s.color_role}' is not known.", f"Use one of {list(scene_kit.COLOR_ROLES)} or \"\"."))
        if s.item not in items:
            issues.append(Issue("unknown_item", f"{path}.item", f"Story item '{s.item}' does not exist.", f"Use one of {order}."))
            continue
        last = s.item
        if s.to_item:
            if s.to_item not in items:
                issues.append(Issue("unknown_item", f"{path}.to_item", f"Story item '{s.to_item}' does not exist.", f"Use one of {order}, or \"\" for one item."))
                continue
            if order.index(s.to_item) < order.index(s.item):
                issues.append(Issue("scene_to_item_order", f"{path}.to_item", f"to_item {s.to_item} comes before item {s.item}.",
                                    "Name the line the scene starts on in `item` and a later one (or \"\") in `to_item`."))
                continue
            last = s.to_item
        bad = False
        for fld, iid, w in (("from_word", s.item, s.from_word), ("to_word", last, s.to_word)):
            it = items[iid]
            if not it.word_start <= w <= it.word_end:
                issues.append(Issue("word_outside_item", f"{path}.{fld}", f"Word {w} is outside item {iid} ({it.word_start}–{it.word_end}).",
                                    f"Pick a word between {it.word_start} and {it.word_end}."))
                bad = True
        span = [] if bad else _scene_span(s, story)
        if bad or not span:
            if not bad:
                issues.append(Issue("reversed_range", path, "from_word is after to_word.", "Swap them."))
            continue
        start, end = t_us(s.item, s.from_word), t_us(last, s.to_word, end=True)
        dur = end - start
        hi = scene_kit.MAX_US.get(kind, 6_500_000)
        if dur < scene_kit.MIN_US:
            issues.append(Issue("scene_too_short", path, f"The scene covers {dur / 1e6:.1f} s of speech (words {quote(s.from_word)}–{quote(s.to_word)}).",
                                f"Cover at least {scene_kit.MIN_US / 1e6:.0f} s: end it a few words later (or start earlier)."))
        if dur > hi:
            issues.append(Issue("scene_too_long", path, f"The scene covers {dur / 1e6:.1f} s.",
                                f"Keep a {kind} ≤ {hi / 1e6:.1f} s: split it into two different scenes, or give part of it back to the speaker."))
        if start < scene_kit.HOOK_CLEAR_US:
            issues.append(Issue("scene_in_hook", path, "The scene starts in the reel's first second.",
                                "Open on the speaker: start the scene later in the hook line, or on a later line."))
        if fin.hook_title.text.strip() and order:
            first = items[order[0]]
            a, b = by.get(first.word_start), by.get(first.word_end)
            title_end = min(max((b.end_us - a.start_us) if a and b else 0, TITLE_MIN_US), TITLE_MAX_US)
            if start < title_end:
                issues.append(Issue("scene_under_title", path, "The scene starts while the hook title is on screen.",
                                    "Start it after the opening line, or drop the hook title."))
        said = [_bare(by[i].text) for i in span if i in by and not by[i].filler]
        key = [_bare(t) for t in mo.stack_words(s.text)]
        if kind == scene_kit.CUSTOM and len(s.concept.strip()) < 30:
            issues.append(Issue("scene_concept", f"{path}.concept", "A custom_scene needs its visual idea in `concept`.",
                                "Say in 1–3 sentences what the viewer SEES while the line is said (a thing, a metaphor, a mock-up, a diagram "
                                "in motion) and what happens on which word. Not 'big text of the line'."))
        if kind != scene_kit.CUSTOM and s.concept.strip():
            issues.append(Issue("concept_unused", f"{path}.concept", f"{kind} is a kit scene: it takes no concept.", "Set concept \"\", or make it a custom_scene."))
        if kind in ("type_scene", "quote_scene", scene_kit.CUSTOM):
            if not 1 <= len(key) <= scene_kit.KEY_MAX_WORDS:
                issues.append(Issue("scene_text", f"{path}.text", f"{kind} has {len(key)} key words.",
                                    f"Give 1–{scene_kit.KEY_MAX_WORDS} key words, exactly as said in the span (the scene shows every word said anyway)."))
            elif not _said_in_order(key, said):
                issues.append(Issue("scene_key_not_said", f"{path}.text", f"'{s.text}' is not said, word for word and in order, between words "
                                    f"{quote(s.from_word)} and {quote(s.to_word)}.", "Use words the speaker says during the scene, in their order."))
            if kind == "quote_scene" and len(said) < 3:
                issues.append(Issue("scene_text", path, "A quote needs a line: fewer than 3 words are said in this span.", "Cover the whole phrase, or use a type_scene."))
        if kind == "list_scene":
            if not scene_kit.LIST_MIN <= len(s.items) <= scene_kit.LIST_MAX:
                issues.append(Issue("scene_items", f"{path}.items", f"list_scene has {len(s.items)} points.", f"Use {scene_kit.LIST_MIN}–{scene_kit.LIST_MAX} short labels."))
            for k, x in enumerate(s.items):
                if not x.strip() or len(x.strip()) > scene_kit.LIST_ITEM_MAX_CHARS:
                    issues.append(Issue("scene_item_text", f"{path}.items[{k}]", f"Point '{x}' is empty or longer than {scene_kit.LIST_ITEM_MAX_CHARS} characters.",
                                        "One to three words per point."))
            if len(mo.stack_words(s.text)) > scene_kit.TITLE_MAX_WORDS:
                issues.append(Issue("scene_text", f"{path}.text", "The list title is too long.", f"Use ≤ {scene_kit.TITLE_MAX_WORDS} words, or \"\"."))
        if kind == "icon_scene":
            if not 1 <= len(s.items) <= scene_kit.ICONS_MAX:
                issues.append(Issue("scene_items", f"{path}.items", f"icon_scene has {len(s.items)} icons.", f"Use 1–{scene_kit.ICONS_MAX} icon ids from the Icon menu."))
            for k, ic in enumerate(s.items):
                if mo.icon_uri(ic) is None:
                    from reel import icons

                    near = icons.nearest(ic)
                    issues.append(Issue("unknown_icon", f"{path}.items[{k}]", f"Icon '{ic}' is not a real id in the icon sets.",
                                        f"Use one of the nearest real ids: {', '.join(near)} — or another id from the Icon menu." if near else
                                        "Use an id from the Icon menu in the finish context, or one standard emoji."))
            if not 1 <= len(key) <= scene_kit.KEY_MAX_WORDS:
                issues.append(Issue("scene_text", f"{path}.text", f"The icon label has {len(key)} words.", f"Give a 1–{scene_kit.KEY_MAX_WORDS}-word label."))
        if kind in ("list_scene", "icon_scene"):
            at = {w: k for k, w in enumerate(span)}
            if len(s.reveal_words) != len(s.items):
                issues.append(Issue("reveal_count", f"{path}.reveal_words", f"{len(s.reveal_words)} reveal words for {len(s.items)} items.",
                                    "Give one reveal word per item: the word where that point / noun is said."))
            elif any(w not in at for w in s.reveal_words):
                issues.append(Issue("reveal_outside_span", f"{path}.reveal_words", f"Reveal word(s) {[w for w in s.reveal_words if w not in at]} are not between "
                                    "from_word and to_word.", "Use words inside the scene's span."))
            elif any(at[a] >= at[b] for a, b in zip(s.reveal_words, s.reveal_words[1:])):
                issues.append(Issue("reveal_order", f"{path}.reveal_words", "Reveal words are not in spoken order.", "List them in the order they are said."))
        elif kind == scene_kit.CUSTOM:  # optional beats: the words the scene's moves land on, in spoken order
            at = {w: k for k, w in enumerate(span)}
            if any(w not in at for w in s.reveal_words):
                issues.append(Issue("reveal_outside_span", f"{path}.reveal_words", f"Beat word(s) {[w for w in s.reveal_words if w not in at]} are not between "
                                    "from_word and to_word.", "Use words inside the scene's span, or []."))
            elif any(at[a] >= at[b] for a, b in zip(s.reveal_words, s.reveal_words[1:])):
                issues.append(Issue("reveal_order", f"{path}.reveal_words", "Beat words are not in spoken order.", "List them in the order they are said."))
            if s.items:
                issues.append(Issue("items_unused", f"{path}.items", "A custom_scene takes no items (describe the picture in `concept`).", "Set items []."))
        elif s.reveal_words:
            issues.append(Issue("reveal_unused", f"{path}.reveal_words", f"{kind} takes no reveal words (its key words reveal as they are said).", "Set reveal_words []."))
        if kind == "stat_scene":
            if s.value <= 0:
                issues.append(Issue("stat_value", f"{path}.value", "stat_scene needs the spoken number in `value`.", "Set value to the number the speaker says."))
            if "{n}" not in s.text:
                issues.append(Issue("stat_format", f"{path}.text", "stat_scene text needs {n} where the number goes.", 'E.g. "{n}%" or "{n} hours a day".'))
        elif s.value:
            issues.append(Issue("value_unused", f"{path}.value", f"{kind} has no number.", "Set value 0 (a number that is the story: stat_scene)."))
        spans.append((start, end, n))

    # ---- nothing else draws over a scene
    def over(a0: int, a1: int) -> list[int]:
        return [n for s0, s1, n in spans if a0 < s1 and s0 < a1]

    spans.sort()
    for (s0, s1, n0), (t0, t1, n1) in zip(spans, spans[1:]):
        if t0 < s1:
            issues.append(Issue("scene_overlap", f"scenes[{n1}]", f"It overlaps scenes[{n0}].", "End the first scene before the next one starts."))
    run, prev = 1, None
    for _s0, _s1, n in spans:
        k = fin.scenes[n].kind.value
        run = run + 1 if k == prev and k != scene_kit.CUSTOM else 1  # custom scenes are each their own design
        prev = k
        if run > scene_kit.SAME_KIND_RUN:
            issues.append(Issue("scene_repeat", f"scenes[{n}].kind", f"{run} {k}s in a row look templated.",
                                f"Use another kind here (type_scene, list_scene, icon_scene, stat_scene, quote_scene), or a b-roll / the speaker."))
    for lst, name in ((fin.motion, "motion"), (fin.graphics, "graphics"), (fin.effects, "effects"), (fin.cutouts, "cutouts"), (fin.broll, "broll")):
        for n, el in enumerate(lst):
            kind = getattr(getattr(el, "kind", None), "value", getattr(el, "kind", ""))
            if name == "motion" and kind in mo.CAPTION_KINDS:
                continue
            if name == "graphics" and kind in WHOLE_REEL_GRAPHICS:
                continue
            if el.item not in items:
                continue
            end_item = getattr(el, "to_item", "") or el.item
            if end_item not in items:
                continue
            a0, a1 = t_us(el.item, el.from_word), t_us(end_item, el.to_word, end=True)
            hit = over(a0, a1)
            if hit:
                what = f"scenes[{hit[0]}] ({fin.scenes[hit[0]].kind.value})"
                issues.append(Issue("under_scene", f"{name}[{n}]", f"It plays while {what} covers the picture: it would never be seen, or would sit on the scene.",
                                    "Move it to a line the speaker or b-roll shows, or drop it (the scene is the picture there)."))
    for n, m in enumerate(fin.motion):
        if m.kind.value in mo.CAPTION_KINDS and m.item in items and over(t_us(m.item, m.from_word), t_us(m.item, m.to_word, end=True)):
            issues.append(Issue("keyword_swap_hidden", f"motion[{n}]", "The captions are hidden under a scene: the swap would never be seen.",
                                "Swap a word on a line the speaker shows.", "warning"))
    for n, t in enumerate(fin.transitions):
        a = items.get(t.after_item)
        if a is None or t.after_item == order[-1]:
            continue
        cut = t_us(a.id, a.word_end, end=True)
        hit = [k for s0, s1, k in spans if s0 - 150_000 <= cut <= s1 + 150_000]
        if hit:
            issues.append(Issue("fx_under_scene", f"transitions[{n}].after_item", f"scenes[{hit[0]}] covers or touches the cut after {t.after_item}: "
                                "the transition would play under the scene, or half-hidden at its edge.",
                                "Remove it (the cut into or out of a scene is the picture change), or move it to a cut between two speaker shots."))

    # ---- the coverage list: one decision per line
    if fin.coverage:
        issues += _coverage_list_issues(fin, story, items, order, group_items)
    return issues


def _coverage_list_issues(fin: FinishPlan, story: StoryPlan, items: dict, order: list[str], group_items) -> list[Issue]:
    issues: list[Issue] = []
    got = [c.item for c in fin.coverage]
    if got != order:
        missing = [i for i in order if i not in got]
        extra = [i for i in got if i not in order]
        issues.append(Issue("coverage_lines", "coverage", "The coverage list must name every story item once, in order"
                            + (f"; missing {missing}" if missing else "") + (f"; unknown {extra}" if extra else "") + ".",
                            f"Give one entry per item: {order}."))
    scenes = {s.id: s for s in fin.scenes}
    full = {b.id: b for b in fin.broll if b.mode != "pip"}
    pip = {b.id: b for b in fin.broll if b.mode == "pip"}
    cards = {g.id: g for g in fin.graphics if g.kind.value == "text_card" or g.backdrop.value in ("blur", "blur_dim")}
    cards |= {m.id: m for m in fin.motion if m.backdrop.value in ("blur", "blur_dim")}
    for n, c in enumerate(fin.coverage):
        path, src = f"coverage[{n}]", c.source.value
        pool = {"scene": scenes, "broll": full, "pip": pip, "backdrop_card": cards}.get(src)
        if pool is None:
            if c.shown_by:
                issues.append(Issue("coverage_shown_by", f"{path}.shown_by", "A speaker line is shown by the speaker.", "Set shown_by [] (or name the source that shows it).", "warning"))
            continue
        if not c.shown_by:
            issues.append(Issue("coverage_shown_by", f"{path}.shown_by", f"Line {c.item} is marked {src} but names no element.", f"List the id(s) of the {src} that show it."))
        for k, eid in enumerate(c.shown_by):
            el = pool.get(eid)
            if el is None:
                issues.append(Issue("coverage_shown_by", f"{path}.shown_by[{k}]", f"'{eid}' is not a {src} in this plan.", f"Name a {src} id from the plan."))
                continue
            span_items = group_items(story, el.item, getattr(el, "to_item", "")) or [el.item]
            if c.item not in span_items:
                issues.append(Issue("coverage_shown_by", f"{path}.shown_by[{k}]", f"{src} '{eid}' is not on line {c.item} (it is on {span_items}).",
                                    "Name the element that plays over this line."))
    return issues
