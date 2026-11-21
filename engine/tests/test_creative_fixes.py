"""Creative fixes from the one-reel test (docs/product/creative-fixes.md): b-roll edge snap, list numbering,
the creator-energetic style, punch-in cap and deblock on low-bitrate sources."""

from reel import numbers
from reel.compile import BROLL_SNAP_F, snap_broll_edges


# ------------------------------------------------------------------ (c) b-roll edges land on the cut


def test_a_broll_that_stops_just_short_of_a_cut_runs_on_to_it():
    cuts = [100, 200, 300]
    # ends 4 frames before the cut at 200 (the gold reel's 0.14 s flash) → extended to it
    assert snap_broll_edges([(150, 196)], [0], cuts, {0: 400}) == [(150, 200)]
    # ends 8 frames before: a deliberate return to the speaker → unchanged
    assert snap_broll_edges([(150, 192)], [0], cuts, {0: 400}) == [(150, 192)]
    # starts 3 frames after a cut → starts on it
    assert snap_broll_edges([(103, 150)], [0], cuts, {0: 400}) == [(100, 150)]
    assert BROLL_SNAP_F == 6


def test_back_to_back_brolls_close_a_short_gap_and_footage_limits_the_move():
    spans = [(110, 150), (155, 190)]  # 5 frames of speaker between two b-rolls
    assert snap_broll_edges(spans, [0, 1], [100, 300], {0: 400, 1: 400}) == [(110, 155), (155, 190)]
    # the first clip's footage is only 42 frames: running on to 155 would need 45 → left as planned
    assert snap_broll_edges(spans, [0, 1], [100, 300], {0: 42, 1: 400}) == [(110, 150), (155, 190)]
    assert snap_broll_edges([(150, 196)], [0], [200], {0: 40}) == [(150, 196)]
    # unknown footage length (0) does not block the move
    assert snap_broll_edges([(150, 196)], [0], [200], {0: 0}) == [(150, 200)]
    # a picture-in-picture card never hides the base picture: it is left alone
    assert snap_broll_edges([(150, 196)], [], [200], {}) == [(150, 196)]


# ------------------------------------------------------------------ (d) list numbering is not a spoken-number claim


def test_list_markers_are_not_claims_but_numbers_after_them_are():
    for shown, rest in (("1 · Enjoyment", "Enjoyment"), ("2/3 Satisfaction", "Satisfaction"), ("3. Meaning", "Meaning"),
                        ("#1 habit", "habit"), ("Step 2: breathe", "breathe"), ("1) Sleep 8 hours", "Sleep 8 hours")):
        assert numbers.strip_list_marker(shown) == rest, shown
    for claim in ("1.5 million", "33% lean mass", "3 ingredients", "2/3 of people", "3/2 split"):
        assert numbers.strip_list_marker(claim) == claim, claim


def test_validator_accepts_numbered_cards_and_still_checks_counters_and_claims():
    from reel import assets
    from reel.schemas.perception import Word, WordTable
    from reel.schemas.plan import (CaptionPlan, FinishPlan, GradePlan, Graphic, GraphicKind, HookOption, HookTitle, KeepItem, MusicPlan,
                                   StoryPlan)
    from reel.validate import validate_finish

    text = "the happiest people have enjoyment satisfaction and meaning about a third of them".split()
    words = WordTable(words=[Word(i=i, clip="c01", text=t, start_us=500_000 + i * 400_000, end_us=800_000 + i * 400_000) for i, t in enumerate(text)])
    item = KeepItem(id="k1", clip="c01", word_start=0, word_end=len(text) - 1, first_word="the", last_word="them", beat="point", reason="r")
    story = StoryPlan(genre="genre.podcast_clip", summary="s", hook_options=[HookOption(id="h", item="k1", rank=1, reason="r")], hook="h",
                      items=[item], knowledge_used=[])

    def g(gid, kind, txt, value=0.0):
        return Graphic(id=gid, kind=GraphicKind(kind), item="k1", from_word=4, to_word=5, text=txt, emoji="", value=value, style="",
                       position="", x=-1, y=-1, reason="r")

    fin = FinishPlan(hook_title=HookTitle(text="", style="card", reason="r"), grade=GradePlan(look="none", strength=0, reason="r"),
                     punch_ins=[], speeds=[], transitions=[], captions=CaptionPlan(family="bold_pop", tokens=[], emphasis_words=[], script="latin", reason="r"),
                     sfx=[], music=MusicPlan(track="none", gain_db=-18, duck_db=12, reason="r"), broll=[], knowledge_used=[],
                     graphics=[g("g1", "keyword_card", "1 · Enjoyment"), g("g2", "keyword_card", "2/3 Satisfaction"),
                               g("g3", "keyword_card", "33% lean mass"), g("g4", "counter", "{n}%", 33)])
    issues = {(i.code, i.path) for i in validate_finish(fin, story, words, assets.load())}
    assert not any(p in ("graphics[0].text", "graphics[1].text") for _c, p in issues)  # list numbering passes
    assert ("number_unspoken", "graphics[2].text") in issues or ("number_mismatch", "graphics[2].text") in issues
    assert any(p == "graphics[3].text" and c in ("counter_unspoken", "number_mismatch") for c, p in issues)  # a counter is a claim


# ------------------------------------------------------------------ (e) creator-energetic: a selectable register


def test_creator_energetic_is_a_shared_style_whose_rules_reach_the_finish_context():
    from reel import styles

    st = styles.load("creator-energetic")
    assert st.editor_rules and any("beat map" in r for r in st.editor_rules)
    assert "editor_rules" not in styles.LOCKABLE  # guidance, never an error the Editor must fix
    md = styles.pack_md(st)
    assert "# House style (follow this): `creator-energetic`" in md
    assert "## Editing rules for this style (they replace the persona's default restraint)" in md
    assert "- No plain stretch: the picture changes" in md and '"editor_rules"' not in md  # rules as text, not in the json
    assert {"zoom", "blur", "dip_to_black"} <= set(st.transitions) and st.punch_in == "instant"


def test_without_a_style_nothing_changes():
    from reel import styles
    from reel.decide import FINISH_PERSONA

    assert styles.pack_md(None) == ""
    persona = FINISH_PERSONA.read_text()
    assert "with restraint" in persona and "beat map" not in persona  # the default register is untouched
    assert styles.Style(name="plain").editor_rules == [] and "## Editing rules" not in styles.pack_md(styles.Style(name="plain"))
