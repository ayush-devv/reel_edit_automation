"""Editor decision calls: story pass, finish pass, revisions (ADR-0016, ADR-0019, ADR-0030).

Each pass is one headless Claude Code session that reads workspace files and returns a plan
as structured output. The engine validates it; on errors it resumes the same session with
the issue list (code, path, message, fix) — at most MAX_RETRIES times — and fails the stage
with plan/<pass>_issues.json if the plan still does not validate.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Callable

from pydantic import BaseModel, ValidationError

from reel import assets, claude_call, knowledge, library, project
from reel import brief as brief_mod
from reel.compile import ClipInfo, dry_run
from reel.coverage_plan import coverage_pack, scene_lines
from reel.schemas.perception import WordTable
from reel.schemas.plan import FinishPlan, Revision, StoryPlan
from reel.validate import (Issue, apply_story_patch, errors, perception_issues, stackable_items, story_seconds, validate_finish, validate_story,
                           validate_style)
from reel.workspace import Workspace, atomic_write_bytes, atomic_write_json

PERSONAS = Path(__file__).parent / "personas"
STORY_PERSONA = PERSONAS / "editor_story.md"
FINISH_PERSONA = PERSONAS / "editor_finish.md"
MAX_RETRIES = 2
STORY_EFFORT = "high"
FINISH_EFFORT = "medium"

# What the step-5 renderer can draw (render.unsupported rejects the rest). Grows in steps 6–7.
RENDERABLE_TRANSITIONS = {"cut", "flash", "zoom", "whip", "blur", "dip_to_black", "dip_to_white", "glitch"}

Caller = Callable[..., claude_call.CallResult]


class DecisionError(RuntimeError):
    pass


@dataclass
class Inputs:
    ws: Workspace
    words: WordTable
    clips: dict[str, ClipInfo]
    fps: Fraction
    idx: assets.Indexes
    kids: frozenset[str]
    edges: dict[int, tuple[int, int]] | None
    brief: brief_mod.Brief | None
    brand: brief_mod.Brand | None
    vad: dict[str, list[list[int]]] | None = None
    scenes: dict[str, list[int]] | None = None
    window: list[tuple[str, int, int]] | None = None  # Clip Factory reel: the part of the recording it may use
    style: object | None = None  # reel.styles.Style the brief names (house style), or None

    @property
    def source_s(self) -> float:
        if self.window is not None:  # a reel from a long recording: its own part, not the whole hour
            from reel.clipfactory import window_seconds

            return window_seconds(self.words, self.window)
        return sum(c.duration_us for c in self.clips.values()) / 1e6

    def window_words(self) -> list:
        if self.window is None:
            return self.words.words
        return [w for w in self.words.words if any(w.clip == c and lo <= w.i <= hi for c, lo, hi in self.window)]

    def story_issues(self, plan: StoryPlan) -> list[Issue]:
        return validate_story(plan, self.words, set(self.clips), self.kids, window=self.window)


def load_inputs(ws: Workspace, brief_path: str | None = None, brand_path: str | None = None) -> Inputs:
    from reel import clipfactory, licences, styles

    brief = brief_mod.load_brief(brief_path)
    idx = project.indexes(ws)
    use_brief = brief or brief_mod.load_brief(project.brief_path(ws))  # revise runs may not pass the brief; the project keeps it
    idx.refused = licences.refused(idx, licences.UseContext.from_brief(use_brief, ws.root.name, project.studio_client(ws)))  # gate before ranking
    return Inputs(ws=ws, words=project.word_table(ws), clips=project.clip_infos(ws), fps=project.project_fps(ws),
                  idx=idx, kids=knowledge.node_ids(), edges=project.edges(ws),
                  brief=brief, brand=brief_mod.load_brand(brand_path),
                  vad=project.vad_speech(ws), scenes=project.scene_cuts(ws), window=clipfactory.load_window(ws),
                  style=styles.for_brief(use_brief))  # an unknown style name fails here, loudly


def _allowed(idx, items: dict[str, dict]) -> dict[str, dict]:
    """A library without the assets the licence gate refuses for this brief: the Editor never sees them."""
    return {k: v for k, v in items.items() if k not in idx.refused}


def all_required(node):
    """Every property of every object is required in what Claude must return: a field with a default is
    optional in pydantic's schema, and a revision that omits it would silently reset it (graphics, effects,
    holds … dropped). Defaults stay on the models only to load plans written before a field existed."""
    if isinstance(node, dict):
        if node.get("type") == "object" and "properties" in node:
            node["required"] = list(node["properties"])
            for prop in node["properties"].values():
                prop.pop("default", None)
        for v in node.values():
            all_required(v)
    elif isinstance(node, list):
        for v in node:
            all_required(v)
    return node


def schema(model: type[BaseModel]) -> dict:
    return all_required(model.model_json_schema())


# ------------------------------------------------------------------ context packs


def effective_target(brief: brief_mod.Brief | None, source_s: float) -> tuple[float, float]:
    lo, hi = brief.target_length_s if brief else (15.0, 60.0)
    if source_s < lo:  # short footage: the brief's range is unreachable, aim for a tight cut of what exists
        return round(source_s * 0.5, 1), round(source_s, 1)
    return lo, min(hi, source_s)


def story_pack(inp: Inputs) -> str:
    lo, hi = effective_target(inp.brief, inp.source_s)
    b = inp.brief
    lines = ["# Brief", ""]
    lines.append(json.dumps(b.model_dump(exclude_none=True), indent=1, ensure_ascii=False) if b else "No client brief: make the strongest reel the footage allows.")
    if inp.brand:
        lines += ["", "# Brand kit", "", json.dumps(inp.brand.model_dump(exclude_none=True), indent=1, ensure_ascii=False)]
    from reel import client_memory

    style = client_memory.pack_md(client_memory.profile(inp.ws))
    if style:
        lines += ["", style]
    lines += ["", "# Length", "",
              f"Source footage: {inp.source_s:.1f} s in {len(inp.clips)} clip(s). Target for this reel: {lo:.0f}–{hi:.0f} s "
              f"(brief target capped to the footage). Length is a goal, not a rule: a tight reel beats a padded one.", ""]
    ref = inp.ws.path("context", "reference_style.md")
    if ref.exists():
        lines += [ref.read_text(), ""]
    lines.append(knowledge.story_context(b.genre_hint if b else None))
    lines.append(knowledge.library_pointer())
    return "\n".join(lines)


def _library(name: str, items: dict[str, dict], fields: tuple[str, ...]) -> list[str]:
    if not items:
        return [f"## {name}", "", "Empty — use none.", ""]
    return [f"## {name}", "", *(f"- `{k}` " + ", ".join(f"{f}={v[f]}" for f in fields if f in v) for k, v in items.items()), ""]


def punch_cap_note(inp: Inputs) -> str:
    """The punch-in limit this footage allows (compile.punch_cap), so the Editor plans within it; "" when none."""
    from reel.compile import punch_cap

    caps = [c for c in (punch_cap(ci, 1080, 1920) for ci in inp.clips.values()) if c]
    return f" This footage allows at most {min(caps):.2f}: the engine caps larger punch-ins (the source has too few pixels)." if caps else ""


def project_brief(inp: Inputs) -> brief_mod.Brief | None:
    """The run's brief, else the one saved in the project (revise runs may not pass it)."""
    return inp.brief or brief_mod.load_brief(project.brief_path(inp.ws))


def finish_pack(inp: Inputs, story: StoryPlan) -> str:
    from reel import fx as fx_mod

    lines = ["# What the renderer can do in this build", "",
             "- Colour: pick a look + strength (0.3–0.6 typical; `none` keeps the corrected footage).",
             "- Speed: 0.25–4× on items with no speech only (validator rejects speech); `ramp_to` eases the speed to a second value by the item's end (a speed ramp; 0 = constant).",
             "- Holds (`holds`): freeze an item's last frame for 6–45 frames — lets a punchline land, or ends the reel on a clean frame (sound stops under it; music carries on).",
             "- Beat pulse (`beat_pulse` 0.02–0.06, needs music): a short zoom pulse on every downbeat — energetic/music-led reels only; 0 for calm or talky ones. "
             "The engine already starts the music so the most cuts land on beats.",
             "- Music: bed from the library (starts on a beat at the first cut, ducked under speech), or none; `gain_db` −30…−6, "
             "`duck_db` 6…24 (extra dB under speech, a positive number).",
             "- SFX anchors: `word` is the anchor word's index, and −1 when the anchor is `cut_after_item`.",
             "- Transitions: hard cut (default, nothing to add); `flash`, `zoom`, `whip`, `blur`, `dip_to_black`, `dip_to_white` (bright reset), `glitch` (RGB split + noise; tech/energy) — 2–15 frames, centred on the cut. Use rarely, on a real beat change.",
             *fx_mod.context_lines(getattr(inp.style, "fx_max", None)),  # P2: offered only when the house style allows them
             "- Hook title: a short on-screen title over the opening line (≤ 7 words, ≤ 42 chars), or \"\" for none; style `card` or `behind` (behind the speaker's head — needs a clearly visible person).",
             "- Punch-ins: yes (scale 1.0–2.0, instant or ramped)." + punch_cap_note(inp),
             "- Split screen (`layouts`: {item, layout: `stack`, reason}; default none): the two people of a wide two-shot one above the other, each framed on "
             "their own face (left person on top) — reactions, debates, host–guest exchanges where both faces matter. Only for items whose shot shows both "
             "people the whole time (validated against the face data); never for single-speaker items; no punch-ins or zoom transitions on a stacked item. "
             + (f"Items that qualify in this reel: {', '.join(stackable)}." if (stackable := stackable_items(inp.ws, story, inp.words))
                else "No item in this reel qualifies: leave `layouts` empty."),
             "- Texture (whole reel, in `grade`): `grain` 0–0.6 (0.15–0.3 = filmic texture), `vignette` 0–0.7 (darker corners, eye to centre). 0 = off.",
             "- Footage effects (`effects`, on a word window inside one item, intensity 0–1): `shake` (decaying camera shake, ≤ 1.5 s — impact or punchline), "
             "`rgb_split` (≤ 0.7 s — glitchy/tech energy), `exposure_pulse` (bright hit peaking on the first word — a beat or reveal), "
             "`light_leak` (warm wash, ≤ 3.5 s — nostalgic, dreamy, a soft reveal). Accents only: 0–3 per reel is typical, ≤ 6.",
             "- Pauses inside lines were already tightened in the story pass (jump cuts); a punch-in on the shot after a jump cut hides the jump.",
             "- J/L cuts (`jl_cuts`, default none): split the sound from the picture at a cut between two lines by 4–10 frames — `J` (`item` = the line after the cut) "
             "starts its sound before its picture, `L` lets the previous line's sound run on under it. Only for podcast host ↔ guest exchanges and reactions where "
             "the picture changes speaker or angle, never inside a line (not at a jump cut); the engine rejects one where the extra sound isn't quiet.",
             "- Motion graphics (`graphics`, on a word window; text is read in a glance — keep it short):",
             "  - `emoji_pop` (one emoji; upper_left | upper_right | beside_face) — a reaction on a punchline, 0–3 per reel;",
             "  - `keyword_card` (1–4 words; style pill | under | marker | box | plain; upper | center) — the one idea of a beat, not a caption copy;",
             "  - `lower_third` (\"Name · Role\"; bar | tag) — first time a person is introduced;",
             "  - `callout` (circle | box | underline | arrow; position face, or point with x,y = fractions (0–1) of the SOURCE frame as seen on the contact sheet — the engine maps them through the crop; optional ≤ 3-word label);",
             "  - `counter` (value + text with {n}, e.g. \"₹{n} crore\", \"{n}%\") — when a number is the story; it appears on from_word and reaches the value exactly on to_word, so put to_word on the word that SAYS the number. Never use it to mirror a count the speaker does out loud (\"five, six, seven\");",
             "  - `text_card` (full screen, ≤ 8 words; dark | light | color) — a chapter or list beat; it hides the speaker, so use 0–2;",
             "  - `cta_card` (last item only; bar | card) — the brief's call to action;",
             "  - `progress_bar` and `logo_watermark` (whole reel; the logo needs a brand logo; top_right | top_left).",
             "  - `lottie` (an animation from the Lottie library below; `asset` = its id; style small | medium | large; position upper_left | upper_right | center | beside_face | lower) — "
             "a designed accent on one moment (a check on a claim, an arrow to a thing, a sparkle on a reveal), 0–3 per reel; it plays once from from_word and holds its last frame.",
             "  Top band = lower_third, emoji_pop upper_*, counter/keyword_card upper, cta bar: one at a time, never during the hook title (opening line). "
             "Emoji: one standard emoji (country flags and keycaps are not available).",
             "  Rules (pro motion design): sentence case, short claims without a full stop; two cards in a row never share size, entry and position; "
             "one style direction per creator — keep the same graphic styles across a reel; graphics never sit on the face or the captions.",
             "- Motion track (`motion`, default none; kit elements on words, `band` upper | center | lower; a list built across lines is one group: "
             "`item` = its first line, `to_item` = its last, else \"\"; fill every field, unused ones \"\" / [] / 0 / false; `hide_caption` only on kinetic_stack):",
             "  - `kinetic_stack` (`text` = 1–4 key words, ≤ 20 characters in all, built word by word from from_word — `reveal_words` [] or one word per stack word; auto-fitted "
             "to the band; `hide_caption` true, it replaces the caption line; `color_role` colours the last word) — show a line's key idea instead of captioning it;",
             "  - `number_tiles` (`items` = 2–5 short labels, `reveal_words` = the word where each point starts; band lower | center) — each tile pops on "
             "its word and docks into a tracker at the top that fills through the list until to_word; one list at a time;",
             "  - `keyword_swap` (from_word = to_word = one caption word; `face` script | serif | condensed | display; `color_role` problem | answer | neutral) "
             "— the line's key word changes typeface; 1–4 per reel.",
             "  - `icon_pop` (`icon` = an id from the Icon menu below, exactly as written, or one emoji; `text` = optional label of ≤ 3 words) — "
             "the icon pops on from_word, when its noun is spoken; at most one per line, never a decoration without a noun;",
             "  - `mark` (`mark` highlight | strike | underline | circle | box; `text` = the word(s) marked; `color_role` problem for a strike) — a hand-drawn "
             "stroke as from_word is said: with one word of a kinetic_stack in the same band during its span it draws on that stack word, else it shows "
             "its own 1–4 words in its band; for jokes, contrasts and the answer, 1–3 per reel;",
             "  - `orbit_ring` (`text` = 1–2 centre words, `items` = 0–6 Icon menu ids orbiting (else `count` dots, 0 = 3); style \"face\": around the speaker's "
             "face instead, band center, text \"\") — when a line names several things that belong together; a designed accent;",
             "  - `path_trail` (`text` = 1–4 words, `reveal_words` [] or one per word) — a glowing dot runs along a curve and the words fade up behind it: "
             "a line that moves from one state to another (boring → exciting); a designed accent;",
             "  - `burst` (`count` 3–24; `icon` = emoji or icon id, \"\" = stars; `text` = optional 1–2 centre words) — particles fly out and lock into a ring "
             "on a win, a result or the payoff; a designed accent.",
             "  Limits: one element per band at a time; nothing in the top band during the hook title or a top-band graphic; at most one designed accent "
             "(ring, trail or burst) per 10 s; at most 12 elements per reel, with plain beats between them. Sound comes with the motion: the engine adds a "
             "cue for each move from the style's sound palette (a note per tile, rising; a scratch per mark; a whoosh per dock), so don't add SFX for them.",
             "- Captions: kinetic captions in the family you choose, with your emphasis words; a brand kit overrides family/tokens.",
             *scene_lines(inp.style), "",
             brief_mod.inputs_line(project_brief(inp)), ""]
    if inp.brand:
        lines += ["# Brand kit (overrides your token choices)", "", json.dumps(inp.brand.model_dump(exclude_none=True), indent=1, ensure_ascii=False), ""]
    from reel.color import LOOKS

    lines += ["# Colour looks (each clip is first corrected toward neutral; the look is applied on top at `strength`)", ""]
    lines += [f"- `{k}` — {d}" for k, (_, d) in LOOKS.items()]
    lines += ["", "# Caption families", ""]
    for fid, f in inp.idx.caption_families.items():
        lines.append(f"- `{fid}` — for {', '.join(f.get('for', []))}; mood: {f.get('mood', '')}; max {f.get('max_words')} words/page; "
                     f"tokens you may override: {', '.join(sorted((f.get('tokens') or {}).keys()))}")
    lines.append("")
    lines += ["## SFX library (pick by id; a handful per reel — ~8 reads as designed, ~20 as generic)", ""]
    sfx = _allowed(inp.idx, inp.idx.sfx)
    menu = library.sfx_menu(sfx)
    if not menu:
        lines += ["Empty — use none.", ""]
    for cat, items in menu.items():
        lines.append(f"- **{cat}**: " + ", ".join(f"`{e['id']}` {e.get('name', '')} ({e['duration_ms']} ms, peak at {e['peak_ms']} ms"
                                                   + (f"; {' '.join(e['tags'])}" if e.get("tags") else "") + ")" for e in items))
    lines.append("")
    if palettes := library.sfx_palettes(sfx):
        from reel.sfx_synth import ROLE_USE

        lines += ["### Sound palettes by mood (pick the palette that fits this reel's mood and put each sound on a visible moment)", "",
                  "Roles: " + "; ".join(f"{r} = {u}" for r, u in ROLE_USE.items()) + ". Each sound's peak lands on its anchor (a rise builds up to it, a whoosh swells through it).", ""]
        for mood, roles in palettes.items():
            lines.append(f"- **{mood}**: " + "; ".join(f"{role} " + ", ".join(f"`{e['id']}` " + (e.get("pitch") or f"{e['duration_ms'] / 1000:g} s") for e in es)
                                                       for role, es in roles.items()))
        lines.append("")
    lines += _library("Music library (bed starts so a beat lands on the first cut; ducked under speech; a track with drop_ms "
                      "is started so its drop lands exactly as the hook ends — a lift into the body of the reel)",
                      _allowed(inp.idx, inp.idx.music), ("title", "mood", "energy", "bpm", "feel", "duration_ms", "drop_ms"))
    lines += ["## Lottie library (graphic kind `lottie`; our pack is recoloured to the brand accent)", ""]
    from reel import lottie as lottie_mod

    summary = inp.ws.path("tables", "summary.md")
    talk = (summary.read_text() if summary.exists() else "") + " " + " ".join(w.text for w in inp.window_words())
    lottie = lottie_mod.menu(_allowed(inp.idx, inp.idx.lottie), talk)  # our pack + the icons that match this talk
    if not lottie:
        lines += ["Empty — no lottie graphics.", ""]
    for lid, a in sorted(lottie.items(), key=lambda kv: kv[1].get("name", "")):
        lines.append(f"- `{lid}` {a.get('name', '')} — {a.get('description', '')} ({a.get('duration_ms', 0) / 1000:.1f} s, {a.get('aspect', '?')}; "
                     f"tags: {', '.join(a.get('tags', [])[:6])}; {a.get('source', '')})")
    lines.append("")
    from reel import icons

    menu_ids = icons.menu(talk)  # real ids named after this talk's nouns (an id not in the sets fails validation)
    lines += ["## Icon menu (for the motion icon pops, orbit ring items and burst icons: use these ids exactly; one standard emoji also works)", ""]
    lines += [", ".join(f"`{i}`" for i in menu_ids) if menu_ids else "Empty — the icon sets are not installed; use one standard emoji.", ""]
    lines += ["## B-roll (cutaways over the voice; `full` replaces the picture, `pip` = picture-in-picture card). "
              "Ranked by how well each clip's description matches your kept lines; “suits” names the lines it fits best.", ""]
    from reel.broll import usable

    broll = usable(_allowed(inp.idx, inp.idx.broll))  # stock clips whose frames miss their search are left out
    if not broll:
        lines += ["Empty — use none.", ""]
    from reel import asset_search
    from reel.clipfactory import batch_broll

    by = inp.words.by_index()
    kept = [(it.id, " ".join(by[i].text for i in range(it.word_start, it.word_end + 1) if i in by)) for it in story.items]
    for r in asset_search.rank_broll(broll, kept, batch_used=batch_broll(inp.ws)):
        b = broll[r["id"]]
        notes = ([f"searched for the line “{b['moment']}”"] if b.get("moment") else []) \
            + ([f"suits {', '.join(r['for'])}"] if r["for"] else []) + ([f"near-duplicate of `{r['same_as']}`: use one, not both"] if r["same_as"] else []) \
            + (["already used in a sibling reel from this recording"] if r["batch_used"] else [])
        lines.append(f"- `{r['id']}` {b.get('duration_ms', 0) / 1000:.1f} s · {b.get('shot', '?')}, {b.get('motion', '?')}, {b.get('mood', '')} — "
                     f"{b.get('description', b.get('name', ''))} ({b.get('source', 'library')})" + (f" — {'; '.join(notes)}" if notes else ""))
    lines.append("")
    from reel import client_memory, styles
    from reel.clipfactory import batch_style

    client_style = client_memory.pack_md(client_memory.profile(inp.ws))
    if client_style:
        lines += [client_style]
    house = styles.pack_md(inp.style, inp.brand)  # after client memory: the chosen style wins over the learned one
    if house:
        lines += [house]
    cover = coverage_pack(inp, story)  # coverage-first: the picture decision per line (styles with coverage targets only)
    if cover:
        lines += [cover]
    fixed = {k for k in ("caption_family", "look") if getattr(inp.style, k, None) and k in getattr(inp.style, "locked", [])}
    fixed |= {k for k in ("caption_family", "look") if inp.brand and getattr(inp.brand, k)}
    style = batch_style(inp.ws)
    if style and fixed != {"caption_family", "look"}:
        lines += ["# This reel is one of a set from the same recording", "",
                  f"Its sibling `{style['from']}` uses caption family `{style['caption_family']}` and look `{style['look']}`. Keep both so the set "
                  "looks like one series, unless this footage really differs (then say why in your plan's reasons).", ""]
    ref = inp.ws.path("context", "reference_style.md")
    if ref.exists():
        lines += [ref.read_text(), ""]
    lines.append(knowledge.finish_context(story.genre))
    lines.append(knowledge.library_pointer())
    return "\n".join(lines)


# ------------------------------------------------------------------ validate → resume loop


def _issues_json(issues: list[Issue]) -> str:
    return json.dumps([i.as_dict() for i in issues], indent=1, ensure_ascii=False)


def _parse(model: type[BaseModel], data: dict) -> tuple[BaseModel | None, list[Issue]]:
    try:
        return model.model_validate(data), []
    except ValidationError as exc:
        return None, [Issue("schema", ".".join(str(p) for p in e["loc"]), e["msg"], "Return data matching the schema.") for e in exc.errors()]


@dataclass
class Decision:
    plan: BaseModel
    session_id: str | None
    calls: int
    cost_usd: float
    warnings: list[Issue]


def _attempt_record(plan: BaseModel | None, issues: list[Issue]) -> dict:
    """One validator pass over a returned plan: its error codes and, for a finish plan, how many motion elements passed."""
    errs = errors(issues)
    rec: dict = {"ok": plan is not None and not errs, "errors": sorted(f"{i.code}@{i.path}" for i in errs)}
    motion = getattr(plan, "motion", None)
    if isinstance(motion, list):
        bad = {i.path.split(".")[0] for i in errs if i.path.startswith("motion[")}
        rec["motion"] = {"elements": len(motion), "failed": len(bad), "kinds": sorted({getattr(m.kind, "value", m.kind) for m in motion})}
    return rec


def _log_validation(ws: Workspace, label: str, attempts: list[dict], cost: float) -> None:
    """log/validation.jsonl: per decision, every validator pass and the revise rounds it took (the trial's pass rate)."""
    first = attempts[0]
    rec = {"label": label, "passed_first": first["ok"], "revise_rounds": len(attempts) - 1, "ok": attempts[-1]["ok"],
           "cost_usd": round(cost, 4), "attempts": attempts}
    if "motion" in first and first["motion"]["elements"]:
        mo_ = first["motion"]
        rec["motion_pass_rate_first"] = round(1 - mo_["failed"] / mo_["elements"], 3)
    p = ws.path("log", "validation.jsonl")
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a") as f:
        f.write(json.dumps(rec) + "\n")


def decide(caller: Caller, ws: Workspace, *, label: str, prompt: str, model: type[BaseModel], persona: Path, effort: str,
           check: Callable[[BaseModel], list[Issue]], resume: str | None = None, soft_last: set[str] | None = None) -> Decision:
    sch = schema(model)
    log_file = ws.path("log", "runs.jsonl")
    res = caller(prompt, sch, cwd=ws.root, persona_file=persona, effort=effort, resume=resume, log_file=log_file, label=label)
    calls, cost = 1, res.cost_usd or 0.0
    attempts: list[dict] = []
    for attempt in range(MAX_RETRIES + 1):
        plan, issues = _parse(model, res.data)
        if plan is not None:
            issues = check(plan)
        attempts.append(_attempt_record(plan, issues))
        if plan is not None and not errors(issues):
            _log_validation(ws, label, attempts, cost)
            return Decision(plan, res.session_id, calls, round(cost, 4), issues)
        if attempt == MAX_RETRIES and plan is not None and soft_last and all(i.code in soft_last for i in errors(issues)):
            kept = [Issue(i.code, i.path, i.message, i.fix, "warning") if i.severity == "error" else i for i in issues]
            attempts[-1]["softened"] = sorted(i.code for i in errors(issues))
            _log_validation(ws, label, attempts, cost)
            return Decision(plan, res.session_id, calls, round(cost, 4), kept)
        if attempt == MAX_RETRIES:
            atomic_write_json(ws.path("plan", f"{label}_issues.json"), {"data": res.data, "issues": [i.as_dict() for i in issues]})
            _log_validation(ws, label, attempts, cost)
            raise DecisionError(f"{label}: plan still invalid after {MAX_RETRIES} fixes — see plan/{label}_issues.json")
        fix = ("The engine rejected your plan. Fix every error below (each has a `fix`) and return the complete corrected plan.\n\n"
               + _issues_json(errors(issues)))
        res = caller(fix, sch, cwd=ws.root, persona_file=persona, effort=effort, resume=res.session_id, log_file=log_file,
                     label=f"{label}:fix{attempt + 1}", meta={"fixing": [f"{i.code}@{i.path}" for i in errors(issues)]})
        calls, cost = calls + 1, cost + (res.cost_usd or 0.0)
    raise AssertionError("unreachable")


def _sessions(ws: Workspace) -> dict:
    p = ws.path("plan", "sessions.json")
    return json.loads(p.read_text()) if p.exists() else {}


def _save_session(ws: Workspace, key: str, session_id: str | None) -> None:
    s = _sessions(ws)
    s[key] = session_id
    atomic_write_json(ws.path("plan", "sessions.json"), s)


# ------------------------------------------------------------------ passes

STORY_PROMPT = ("Edit this reel: story pass. Read context/brief_and_knowledge.md, tables/summary.md and tables/script.md first, then "
                "whatever else you need from tables/ (words.tsv for exact indices, takes.json, segments.json, the contact sheets in "
                "sheets.json). Return the story plan.")
READBACK_PROMPT = ("Here is the read-back of your cut as the engine will assemble it (times are output times):\n\n{readback}\n\n"
                   "Check it like a viewer: does the first line hook within 1–2 s, does every line follow from the one before, is "
                   "any thought cut off, is anything repeated or slow? Return the final story plan — unchanged if it is right.")
FINISH_PROMPT = ("Finish pass. Read context/finish_context.md, plan/story.json and plan/story_readback.txt, plus tables/summary.md "
                 "and the contact sheets as needed. Return the finish plan.")
REVISION_PROMPT = ("The owner asked for a revision:\n\n\"{request}\"\n\nCurrent story read-back:\n{readback}\n\n"
                   "Return a revision: `story_patch` (ops on story items by id — empty ops if the story stays), the complete new "
                   "`finish` plan (copy unchanged parts), and a one-line `reply` saying what you changed.")


def _check_story(inp: Inputs):
    return inp.story_issues


def _check_finish(inp: Inputs, story: StoryPlan):
    def check(fin: FinishPlan) -> list[Issue]:
        issues = validate_finish(fin, story, inp.words, inp.idx, inp.kids)
        issues += perception_issues(inp.ws, fin, story, inp.words)  # split screens need two people, cut-outs one (perception)
        if inp.style is not None:  # house style: locked fields are errors, the rest warnings; brand-kit fields skipped
            issues += validate_style(fin, inp.style, brand=inp.brand, idx=inp.idx, reel_s=story_seconds(story, inp.words))
        if fin.hook_title.style == "behind" and fin.hook_title.text.strip() and story.items:
            faces_p = inp.ws.path("perception", "faces.json")
            faces = json.loads(faces_p.read_text()) if faces_p.exists() else {}
            presence = (faces.get(story.items[0].clip) or {}).get("presence", 0.0)
            if presence < 0.5:
                issues.append(Issue("no_person_for_behind", "hook_title.style", f"A person is visible in only {presence:.0%} of the opening clip.",
                                    "Use style card — text behind the subject needs a clearly visible person."))
        for n, g in enumerate(fin.graphics):
            if g.kind.value == "logo_watermark" and not (inp.brand and inp.brand.logo):
                issues.append(Issue("no_brand_logo", f"graphics[{n}]", "There is no brand logo for this client.", "Remove the logo_watermark."))
        for n, t in enumerate(fin.transitions):
            if t.type.value not in RENDERABLE_TRANSITIONS:
                issues.append(Issue("not_renderable", f"transitions[{n}].type", f"'{t.type.value}' transitions are not available in this build.",
                                    "Remove it; use a hard cut (empty transitions)."))
        if fin.motion:  # list labels pop on the speaker's own shot, not on a reaction cutaway
            from reel.validate import validate_motion_shots

            issues += validate_motion_shots(fin, story, inp.words, inp.scenes)
        if fin.jl_cuts and not errors(issues):
            issues += jl_issues(inp, story, fin)
        if not errors(issues):  # coverage-first: the compiled picture against the style's targets (styles with targets only)
            from reel.coverage_plan import coverage_issues

            issues += coverage_issues(inp, story, fin)
        return issues
    return check


# The compiled picture's coverage misses are measured, not structural: when they are the only errors left after the last
# fix round, the plan is kept (the misses become warnings, and the `coverage` QA gate reports them) instead of failing the
# paid run. Every other error still fails it.
SOFT_LAST = {"coverage_talking_head", "coverage_speaker_share", "coverage_cuts", "coverage_lines"}


def jl_issues(inp: Inputs, story: StoryPlan, fin: FinishPlan) -> list[Issue]:
    """J/L checks on the compiled cut points with the clip's sound levels and speakers (validate.validate_jl)."""
    from reel import boundaries
    from reel.validate import validate_jl

    sp = inp.ws.path("perception", "speakers.json")
    speakers = json.loads(sp.read_text()) if sp.exists() else None
    return validate_jl(fin, story, inp.words, inp.clips, inp.fps, inp.idx, levels=boundaries.load_all(inp.ws.root, inp.clips) or None,
                       edges=inp.edges, vad=inp.vad, scene_cuts=inp.scenes, speakers=speakers)


def cut_signature(story: StoryPlan) -> tuple:
    """What the viewer sees: hook + ordered word ranges (ignores reworded reasons/summary)."""
    return story.hook, tuple((it.clip, it.word_start, it.word_end) for it in story.items)


def readback(inp: Inputs, story: StoryPlan) -> str:
    return dry_run(story, inp.words, inp.clips, inp.fps, inp.idx, edges=inp.edges, vad=inp.vad, scene_cuts=inp.scenes)


def story_pass(inp: Inputs, caller: Caller = claude_call.call) -> dict:
    ws = inp.ws
    knowledge.write_library(ws)
    atomic_write_bytes(ws.path("context", "brief_and_knowledge.md"), story_pack(inp).encode())
    d1 = decide(caller, ws, label="story", prompt=STORY_PROMPT, model=StoryPlan, persona=STORY_PERSONA, effort=STORY_EFFORT,
                check=_check_story(inp))
    rb = readback(inp, d1.plan)
    d2 = decide(caller, ws, label="story_readback", prompt=READBACK_PROMPT.format(readback=rb), model=StoryPlan,
                persona=STORY_PERSONA, effort=STORY_EFFORT, check=_check_story(inp), resume=d1.session_id)
    story: StoryPlan = d2.plan
    atomic_write_json(ws.path("plan", "story.json"), story.model_dump(mode="json"))
    atomic_write_bytes(ws.path("plan", "story_readback.txt"), readback(inp, story).encode())
    _save_session(ws, "story", d2.session_id)
    return {"items": len(story.items), "genre": story.genre, "calls": d1.calls + d2.calls, "cost_usd": round(d1.cost_usd + d2.cost_usd, 4),
            "changed_on_readback": cut_signature(story) != cut_signature(d1.plan), "warnings": len(d1.warnings) + len(d2.warnings)}


def finish_pass(inp: Inputs, caller: Caller = claude_call.call) -> dict:
    ws = inp.ws
    story = project.load_json_model(StoryPlan, ws.path("plan", "story.json"))
    knowledge.write_library(ws)
    atomic_write_json(ws.path("inputs.json"), brief_mod.inputs_record(project_brief(inp)))  # which extra inputs the brief gave
    atomic_write_bytes(ws.path("context", "finish_context.md"), finish_pack(inp, story).encode())
    from reel import adjustments

    # a re-run finish pass (after a story-line edit, a retry) keeps the owner's hand settings too, not only revisions
    prompt = FINISH_PROMPT + adjustments.prompt_lines(adjustments.active(ws, None))
    d = decide(caller, ws, label="finish", prompt=prompt, model=FinishPlan, persona=FINISH_PERSONA, effort=FINISH_EFFORT,
               check=_check_finish(inp, story), soft_last=SOFT_LAST)
    fin: FinishPlan = d.plan
    atomic_write_json(ws.path("plan", "finish.json"), fin.model_dump(mode="json"))
    _save_session(ws, "finish", d.session_id)
    style_warn = [f"{w.path}: {w.message}" for w in d.warnings if w.code == "style_departure"]  # soft house-style fields
    return {"punch_ins": len(fin.punch_ins), "caption_family": fin.captions.family, "calls": d.calls, "cost_usd": d.cost_usd,
            **({"style_warnings": style_warn} if style_warn else {})}


def _patched(story: StoryPlan, rev: Revision) -> tuple[StoryPlan, list[Issue]]:
    """Apply the story ops; the opener is by definition items[0], so the chosen hook follows it
    (a patch cannot edit hook_options — without this every re-ordered opening fails once)."""
    new, issues = apply_story_patch(story, rev.story_patch)
    if new.items and not errors(issues):
        first = new.items[0].id
        opts = [h.model_copy(update={"item": first, "reason": f"Revision: {rev.story_patch.request}"}) if h.id == new.hook else h
                for h in new.hook_options if h.id == new.hook or h.item in {it.id for it in new.items}]
        new = new.model_copy(update={"hook_options": opts})
    return new, issues


def revise(inp: Inputs, request: str, caller: Caller = claude_call.call) -> dict:
    """Chat revision on the finish session (it has seen the story, the read-back and the finish context)."""
    from reel import adjustments

    ws = inp.ws
    session = _sessions(ws).get("finish")
    story = project.load_json_model(StoryPlan, ws.path("plan", "story.json"))
    fin_file = ws.path("plan", "finish.json")
    adjusted = adjustments.active(ws, project.load_json_model(FinishPlan, fin_file) if fin_file.exists() else None)

    def check(rev: Revision) -> list[Issue]:
        new_story, issues = _patched(story, rev)
        issues = [Issue(i.code, f"story_patch.{i.path}", i.message, i.fix, i.severity) for i in issues]
        if errors(issues):
            return issues
        issues += [Issue(i.code, f"story_patch→{i.path}", i.message, i.fix, i.severity) for i in inp.story_issues(new_story)]
        if errors(issues):
            return issues
        issues += adjustments.reverted(adjusted, rev.finish, request)  # warnings: the owner sees them, the Editor isn't forced
        return issues + [Issue(i.code, f"finish.{i.path}", i.message, i.fix, i.severity) for i in _check_finish(inp, new_story)(rev.finish)]

    prompt = REVISION_PROMPT.format(request=request, readback=readback(inp, story)) + adjustments.prompt_lines(adjusted)
    d = decide(caller, ws, label="revision", prompt=prompt, model=Revision, persona=FINISH_PERSONA, effort=FINISH_EFFORT, check=check, resume=session)
    rev: Revision = d.plan
    new_story, _ = _patched(story, rev)
    hist = ws.path("plan", "history")
    n = len(list(hist.glob("*_story.json"))) + 1 if hist.exists() else 1
    for name in ("story", "finish"):
        src = ws.path("plan", f"{name}.json")
        if src.exists():
            atomic_write_bytes(hist / f"{n:03d}_{name}.json", src.read_bytes())
    atomic_write_json(hist / f"{n:03d}_request.json", {"request": request, "reply": rev.reply})
    atomic_write_json(ws.path("plan", "story.json"), new_story.model_dump(mode="json"))
    atomic_write_bytes(ws.path("plan", "story_readback.txt"), readback(inp, new_story).encode())
    atomic_write_json(ws.path("plan", "finish.json"), rev.finish.model_dump(mode="json"))
    _save_session(ws, "finish", d.session_id)
    kept_warnings = [w.message for w in d.warnings if w.code in ("adjustment_reverted", "style_departure")]
    return {"reply": rev.reply, "ops": len(rev.story_patch.ops), "calls": d.calls, "cost_usd": d.cost_usd,
            **({"warnings": kept_warnings} if kept_warnings else {})}
