"""Coverage-first in the finish pass: what the Editor is told and what the validator checks on the compiled picture.

- `scene_lines(style)`: the renderer-capability lines for designed scenes (reel.scene_kit). A style without coverage targets
  (the default) gets one neutral line telling the Editor to leave `scenes` and `coverage` empty, so its plans stay as before.
- `coverage_pack(inp, story)`: the "Coverage: show each line" section for styles with targets: the rule, the budget for
  this reel (computed from the cut), the scene kinds, the said → shown examples from the six decoded reference reels.
- `coverage_issues(inp, story, fin)`: compile the plan and measure it with reel.coverage; misses are errors whose fixes
  name the lines and words to cut away from.
"""

from __future__ import annotations

import json
import logging

from reel import coverage as cov_mod
from reel import scene_kit

log = logging.getLogger(__name__)

# Said → shown pairs from the decoded reference reels (~/Downloads/reel-decode-*/decoded_timeline.json, beats where the
# picture leaves the speaker), each mapped to what this engine can draw. They teach the mapping, not a layout to copy.
REFERENCE_EXAMPLES = [
    ("cyberrshavkat", "“Here's three ways to become a kick-ass video editor.”", "speaker (the hook, 3.0 s), the joke word struck through"),
    ("cyberrshavkat", "“you need to be using keyboard shortcuts.”", "a light scene with shortcut cards → icon_scene, items [lucide:keyboard], label 'SHORTCUTS', style light"),
    ("cyberrshavkat", "“This will make you way faster and way more efficient”", "the line built word by word in a serif → quote_scene, key words 'way faster'"),
    ("cyberrshavkat", "“Number two, you need to be practicing sound design.”", "back on the speaker for the point marker (2.3 s), then away again"),
    ("cyberrshavkat", "“Sound design can make a really boring video into a really exciting video.”",
     "a dark scene, words fading up → type_scene, key words 'boring … exciting' (problem → answer colours)"),
    ("fardinpathan", "“Please stop posting static images”", "a phone post-screen mock-up → type_scene 'STOP POSTING', or an icon_scene [lucide:image] 'STATIC IMAGES'"),
    ("fardinpathan", "“Posters, product mockups, social ad or anything.”", "a cut on every noun → icon_scene with one icon per noun, each revealed as it is said"),
    ("marcel_grauu", "“that's the whole job.”", "one word per screen on electric blue → type_scene style accent, key words 'whole job'"),
    ("marcel_grauu", "“100 clips, one hour.”", "full-screen blue type → stat_scene value 100, text '{n} clips'"),
    ("marcel_grauu", "“The hard part now is deciding what to post first.”", "the creator again, wider: the payoff on the speaker"),
    ("david23garci", "“but our teeth not so much”", "full-screen 3D teeth → a frame-checked b-roll if the menu has one, else a type_scene"),
]

REFERENCE_RHYTHM = ("cyberrshavkat (the list-tips reference, 22 s): speaker 0–3.0 s (hook) → scene 3.0–9.2 s (three lines, three looks) → "
                    "speaker 2.3 s (“Number two”) → scene 3.6 s → speaker 0.9 s (“last but not least”) → scene 3.5 s → speaker 2.5 s (payoff). "
                    "Speaker 39 % of the time, never more than 3 s in a row.")


def has_targets(style) -> bool:
    return bool(cov_mod.targets(style))


def scene_lines(style) -> list[str]:
    if not has_targets(style):
        return ["- Scenes and coverage (`scenes`, `coverage`): not used in this style: leave both [] (empty)."]
    return [
        "- **Scenes** (`scenes`, full-screen designed picture: the speaker's camera is replaced while the voice carries on; captions are hidden over a "
        "scene because every scene shows the words being said, word by word, in its own type). Fill every field, unused ones \"\" / [] / 0. "
        f"Each lasts {scene_kit.MIN_US / 1e6:.0f}–{scene_kit.MAX_US['type_scene'] / 1e6:.1f} s (a list_scene up to {scene_kit.MAX_US['list_scene'] / 1e6:.0f} s), "
        "starts on a word, may run across lines (`to_item`), never in the first second:",
        "  - `type_scene` (`text` = the 1–4 key words, said in the span, drawn huge; the rest of the line builds underneath; until a key word is "
        "said it waits as a faint outline, so start the scene at most a second before its first key word) — a claim, a contrast, a punchline;",
        f"  - `list_scene` (`items` = {scene_kit.LIST_MIN}–{scene_kit.LIST_MAX} point labels ≤ {scene_kit.LIST_ITEM_MAX_CHARS} chars, `reveal_words` = the word where each is said, "
        "`text` = an optional ≤ 5-word title) — the line that names or recaps the points;",
        f"  - `icon_scene` (`items` = 1–{scene_kit.ICONS_MAX} ids from the Icon menu, `reveal_words` = the noun that brings each in, `text` = a 1–4-word label) — "
        "concrete things: tools, objects, places, feelings;",
        "  - `stat_scene` (`value` = the number the speaker says, `text` with {n}, to_word = the word that says it) — only for a spoken number (checked "
        "like a counter);",
        "  - `quote_scene` (`text` = the 1–4 key words to mark as they are said) — a line worth reading as a quote: advice, a definition, a turn.",
        "  `style` dark | light | accent (one design system: pick TWO of them for the whole reel and alternate them; three backgrounds read as "
        "three different reels), `color_role` "
        "answer | problem | neutral for the key words. Never three scenes of one kind in a row. Nothing else draws over a scene (no motion, graphic, "
        "b-roll, effect, cut-out); no transition at a cut a scene covers or touches. The engine adds the sound (a whoosh in, a note per point …).",
        *(_directed_lines() if getattr(style, "directed", False) else
          ["  `custom_scene` is not offered in this style."]),
        "- In this style a `kinetic_stack` on a speaker line holds at most 20 characters (one big line); a longer key phrase is a type_scene.",
        "- **Coverage** (`coverage`): one entry per story item, in order: `source` speaker | scene | broll | backdrop_card | pip and `shown_by` = "
        "the ids that show it ([] for speaker). Decide it first, then place the scenes and b-roll.",
    ]


def _directed_lines() -> list[str]:
    return [
        f"  - **`custom_scene`** (this style's default, {scene_kit.MIN_US / 1e6:.0f}–{scene_kit.MAX_US[scene_kit.CUSTOM] / 1e6:.0f} s): a scene DESIGNED AND ANIMATED FOR THIS ONE LINE by a "
        "motion designer who reads your `concept`. `concept` = the picture, in 1–3 sentences: WHAT THE VIEWER SEES (a thing, a place, a "
        "mechanism, a mock-up of a screen or object, a diagram that moves, a visual metaphor) and what happens ON WHICH WORD. Think like a "
        "director, not a captioner: “a slot machine's three reels spin and stop on PLEASURE · PLEASURE · REHAB as he says ‘rehab’; the "
        "machine's lights die” — not “the words PLEASURE and REHAB in big type”. Anything that can be drawn with shapes, type, light, "
        "icons and motion is possible; photographs and footage are not (that is b-roll). `text` = the 1–4 key words said in the span (they "
        "must appear in the scene); `reveal_words` = the words its main moves land on, in order (or []); `items` [] and `value` 0; `style` / "
        "`color_role` \"\" (the Art Director sets one look for the whole reel).",
        "  Use `custom_scene` for every scene unless a kit scene is exactly right (a plain numbered recap → list_scene). One idea per scene; "
        "give consecutive scenes different pictures that could belong to one film (a shared world or motif beats five unrelated metaphors). "
        "A scene may run across lines (`to_item`) when one picture carries them: fewer, richer scenes beat many thin ones.",
    ]


def line_times(inp, story) -> list[tuple[str, float, float, str]]:
    """(item, output start s, duration s, text) per line of the cut as compiled (pause tightening included)."""
    from fractions import Fraction

    from reel.compile import compile_timeline

    tl = compile_timeline(story, None, inp.words, inp.clips, inp.fps, inp.idx, edges=inp.edges, vad=inp.vad, scene_cuts=inp.scenes)
    fps = Fraction(inp.fps)
    by = inp.words.by_index()
    out = []
    for it in story.items:
        shots = [c for c in tl.video if c.id.startswith("v_") and c.src.item == it.id]
        if not shots:
            continue
        t0 = float(Fraction(shots[0].at_f) / fps)
        dur = float(Fraction(sum(c.dur_f for c in shots)) / fps)
        text = " ".join(f"{by[i].text}" for i in range(it.word_start, it.word_end + 1) if i in by)
        out.append((it.id, t0, dur, text))
    return out


def coverage_pack(inp, story) -> str:
    style = inp.style
    tg = cov_mod.targets(style)
    if not tg:
        return ""
    try:
        times = line_times(inp, story)
    except Exception as exc:  # noqa: BLE001 — the budget is a help; the validator measures the real plan anyway
        log.warning("coverage budget not computed (%s)", exc)
        times = []
    total = sum(d for _i, _t, d, _x in times)
    share, lim, cpm = tg.get("max_speaker_share"), tg.get("max_talking_head_s"), tg.get("min_cuts_per_min")
    lines = [f"# Coverage: show each line (house style `{style.name}`; the engine measures your compiled plan and rejects a miss)", "",
             "Show each line, don't just caption it. The speaker is for the hook, emotional moments and the payoff; every other line cuts away "
             "to what it says. Put frame-checked stock b-roll (the menu above) on concrete nouns when a clip really shows the line; designed "
             "scenes are the guaranteed fallback and can always be drawn. Pick the scene kind from the line's meaning (a number → stat_scene, "
             "things → icon_scene, points → list_scene, a claim or contrast → type_scene, advice → quote_scene), and vary kinds and backgrounds.", "",
             "Targets for this reel (measured on the picture: full-frame b-roll, scenes and blurred-backdrop cards count as away from the speaker):"]
    if share is not None:
        lines.append(f"- speaker on screen ≤ {share:.0%} of the reel" + (f": about {share * total:.1f} s of {total:.1f} s" if total else ""))
    if lim is not None:
        lines.append(f"- never more than {lim:.1f} s of speaker in a row (jump cuts don't break a stretch; a scene can start mid-line)")
    if cpm is not None:
        lines.append(f"- at least {cpm:.0f} picture changes per minute" + (f" (about {int(cpm * total / 60 + 0.999)} in this reel)" if total else "")
                     + "; each cutaway adds a cut in and a cut out")
    if times:
        lines += ["", "The cut as compiled (start · length · line). Lines marked ⚠ run longer than the stretch limit on their own:", ""]
        for iid, t0, d, text in times:
            warn = " ⚠" if lim is not None and d > lim else ""
            lines.append(f"- `{iid}` {t0:5.1f} s · {d:4.1f} s{warn} — {text}")
    lines += ["", "Reference rhythm: " + REFERENCE_RHYTHM, "", "Said → shown, from the decoded reference reels (the mapping, not a layout to copy):", ""]
    lines += [f"- {who}: {said} → {shown}" for who, said, shown in REFERENCE_EXAMPLES]
    lines += ["", "Fill `coverage` with one decision per line first; every line marked scene / broll names what shows it.", ""]
    return "\n".join(lines)


def coverage_issues(inp, story, fin) -> list:
    """The compiled plan's picture against the style's coverage targets (reel.coverage.plan_issues)."""
    if not has_targets(inp.style):
        return []
    from reel import boundaries
    from reel.compile import CompileError, compile_timeline

    try:
        tl = compile_timeline(story, fin, inp.words, inp.clips, inp.fps, inp.idx, edges=inp.edges, vad=inp.vad, scene_cuts=inp.scenes,
                              levels=boundaries.load_all(inp.ws.root, inp.clips) or None)
    except (CompileError, KeyError, ValueError) as exc:  # other checks name the cause; never block on our own measuring
        log.warning("coverage not measured on the plan (%s)", exc)
        return []
    issues = cov_mod.plan_issues(tl, inp.style, story, inp.words)
    if not fin.coverage:
        from reel.validate import Issue

        issues.append(Issue("coverage_lines", "coverage", f"House style `{inp.style.name}` needs a picture decision per line: `coverage` is empty.",
                            f"Give one entry per story item, in order ({[it.id for it in story.items]}): source speaker | scene | broll | "
                            "backdrop_card | pip, and shown_by = the ids that show it."))
    if issues:
        log.info("coverage: %s", json.dumps(cov_mod.summary_line(cov_mod.picture_coverage(tl))))
    return issues
