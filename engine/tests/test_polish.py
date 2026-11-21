"""engine/polish (after the coverage-first trial, docs/product/coverage-first.md §9): scene-file cleanup and `reel clean`,
captions kept for every word an element doesn't show, and the stricter stock b-roll relevance check."""

from fractions import Fraction
from pathlib import Path

import pytest

from reel import cli, scene_kit
from reel.compile import ClipInfo, _bare, compile_timeline
from reel.schemas.perception import Word, WordTable
from reel.schemas.plan import HookOption, KeepItem, StoryPlan
from reel.validate import errors, validate_motion

from test_coverage_first import _scene
from test_motion import _m
from test_plan_compile import CLIPS, FPS, IDX, WORDS, _finish, _story

# ------------------------------------------------------------------ 1. an element that hides the captions shows every word said

# Trial reel 3 (thediaryofaceo_Aop2MN2s-7w.4, tables/words.tsv): the hook question and the payoff, start/end ms.
DOAC = {50: ("You", 17360, 17500), 51: ("ask", 17500, 17920), 52: ("people", 17920, 18240), 53: ("what", 18240, 18580),
        54: ("disease", 18580, 19060), 55: ("you", 19060, 19320), 56: ("fear", 19320, 19680), 57: ("most.", 19680, 20200),
        271: ("genetics", 96500, 97020), 272: ("loads", 97020, 98160), 273: ("the", 98160, 98380), 274: ("gun.", 98380, 98640),
        275: ("Lifestyle", 99000, 99440), 276: ("pulls", 99440, 100340), 277: ("the", 100340, 100500), 278: ("trigger.", 100500, 100740)}
DOAC_WORDS = WordTable(words=[Word(i=i, clip="c01", text=t, start_us=a * 1000, end_us=b * 1000) for i, (t, a, b) in DOAC.items()])
DOAC_CLIPS = {"c01": ClipInfo("c01", "mezz/c01.mov", 110_000_000)}
# the trial plan's two stacks (plan/finish.json m1, m4), both hide_caption true
HOOK_STACK = _m("m1", "kinetic_stack", "k1", 53, 56, text="What disease", reveal_words=[53, 54], hide_caption=True, color_role="answer")
PAYOFF_STACK = _m("m4", "kinetic_stack", "k7", 275, 278, text="Lifestyle", reveal_words=[275], hide_caption=True, color_role="answer")
# the Reviewer (qa/review.json, major): "While he says 'pulls the trigger', the payoff caption shows only a big 'LIFESTYLE'."


def _doac_story() -> StoryPlan:
    by = DOAC_WORDS.by_index()
    items = [KeepItem(id=k, clip="c01", word_start=a, word_end=b, first_word=by[a].text, last_word=by[b].text, beat=beat, reason="r")
             for k, a, b, beat in (("k1", 50, 57, "hook"), ("k7", 271, 278, "payoff"))]
    return StoryPlan(genre="genre.talking_head", summary="s", hook_options=[HookOption(id="h1", item="k1", rank=1, reason="r")],
                     hook="h1", items=items, knowledge_used=[])


def _doac(motion):
    fin = _finish(motion=motion, punch_ins=[], sfx=[], music=_finish().music.model_copy(update={"track": "none"}))
    return compile_timeline(_doac_story(), fin, DOAC_WORDS, DOAC_CLIPS, Fraction(30), IDX)


def _hidden_but_not_shown(tl) -> list[str]:
    """Captioned words that start inside a caption-hide window but that nothing drawn in that window shows: the motion text
    on screen as the word starts, or the spoken line of a scene in the same window."""
    out = []
    for p in tl.captions.pages:
        for w in p.words:
            win = next(((a, b) for a, b in tl.captions.hidden if a <= w.start_f < b), None)
            if win is None:
                continue
            shown = {_bare(t) for m in tl.motion if m.start_f <= w.start_f < m.end_f for t in m.text.split()}
            shown |= {_bare(sw.text) for ev in tl.designed if ev.start_f < win[1] and win[0] < ev.end_f for sw in ev.words}
            if _bare(w.text) not in shown:
                out.append(w.text)
    return out


def test_the_payoff_stack_no_longer_hides_pulls_the_trigger():
    tl = _doac([PAYOFF_STACK])
    (m,) = tl.motion
    said = {w.i: w.start_f for p in tl.captions.pages for w in p.words}
    assert all(m.start_f <= said[i] < m.end_f for i in (275, 276, 277, 278))  # all said while LIFESTYLE is on screen
    assert _hidden_but_not_shown(tl) == []
    # 'Lifestyle' alone lasts 0.44 s: hiding the captions for it and bringing them back would blink, so they stay on
    assert tl.captions.hidden == []


def test_the_hook_stack_hides_only_what_disease_and_the_captions_carry_you_fear():
    tl = _doac([HOOK_STACK])
    said = {w.i: w.start_f for p in tl.captions.pages for w in p.words}
    (win,) = tl.captions.hidden
    assert win == [said[53], said[55]]  # 'what disease' (0.82 s) replaced by the stack; 'you fear most.' captioned
    assert _hidden_but_not_shown(tl) == []


def test_a_stack_that_shows_every_word_said_hides_its_whole_span():
    full = _m("m4", "kinetic_stack", "k7", 276, 278, text="pulls the trigger", hide_caption=True)
    tl = _doac([full])
    (m,) = tl.motion
    assert tl.captions.hidden == [[m.start_f, m.end_f]]  # unchanged from before engine/polish


def test_the_validator_names_the_hidden_words_and_how_to_fix_them_as_a_warning():
    issues = validate_motion(_finish(motion=[PAYOFF_STACK, HOOK_STACK]), _doac_story(), DOAC_WORDS)
    hid = [i for i in issues if i.code == "motion_hides_words"]
    assert len(hid) == 2 and not errors(hid)  # a warning: cached plans stay valid (no paid finish re-run)
    pay = next(i for i in hid if i.path.startswith("motion[0]"))
    assert "'pulls', 'the', 'trigger.'" in pay.message and "to_word 275 ('Lifestyle')" in pay.fix
    hook = next(i for i in hid if i.path.startswith("motion[1]"))
    assert "'you', 'fear'" in hook.message and "to_word 54 ('disease')" in hook.fix
    ok = _m("m4", "kinetic_stack", "k7", 276, 278, text="pulls the trigger", hide_caption=True)
    assert not [i for i in validate_motion(_finish(motion=[ok]), _doac_story(), DOAC_WORDS) if i.code == "motion_hides_words"]


def test_a_scene_draws_the_words_said_over_its_extended_edges():
    """A one-word type_scene on 'into' (word 21): its 1 s minimum runs on over 'a separate'. The captions are hidden over
    the whole scene, so those words are drawn by the scene (its SpokenLine) too, never as key words. Before engine/polish
    it drew only 'into' and 'a separate' was neither captioned nor drawn."""
    tl = compile_timeline(_story(), _finish(scenes=[_scene(a=21, b=21, text="into")]), WORDS, CLIPS, FPS, IDX)
    (ev,) = tl.designed
    assert [w.text for w in ev.words] == ["into", "a", "separate"]
    assert [w.text for w in ev.words if w.key] == ["into"]
    assert [w.f for w in ev.words] == sorted(w.f for w in ev.words)
    assert any(a <= ev.start_f and ev.end_f <= b for a, b in tl.captions.hidden)
    assert _hidden_but_not_shown(tl) == []


def test_a_caption_flash_between_a_stack_and_a_scene_is_closed_and_its_word_drawn_by_the_scene():
    """Trial reel 2: the stack 'body composition' doesn't show 'and', so the captions came back for 6 frames before the next
    scene. A gap shorter than HIDE_MIN_US ending on a scene is closed, and its words open the scene's spoken line."""
    from reel import timebase as tb
    from reel.compile import HIDE_MIN_US

    stack = _m("m1", "kinetic_stack", "k02", 18, 19, text="PUT TEN", hide_caption=True)  # 'percent' (20) is said in its 1.2 s
    tl = compile_timeline(_story(), _finish(motion=[stack], scenes=[_scene(a=21, b=23, text="separate")]), WORDS, CLIPS, FPS, IDX)
    (ev,) = tl.designed
    said = {w.i: w.start_f for p in tl.captions.pages for w in p.words}
    assert 0 < ev.start_f - said[20] < tb.us_to_frame(HIDE_MIN_US, FPS)  # the captions would have flashed 'percent'
    assert [ev.start_f, ev.end_f] not in tl.captions.hidden and any(a <= said[18] and ev.end_f <= b for a, b in tl.captions.hidden)
    assert [(w.text, w.f, w.key) for w in ev.words][:2] == [("percent", 0, False), ("into", 0, False)]
    assert _hidden_but_not_shown(tl) == []
    # a longer gap stays open: its words are read in the captions
    far = compile_timeline(_story(), _finish(motion=[stack.model_copy(update={"from_word": 18, "to_word": 18, "text": "PUT"})],
                                             scenes=[_scene(a=22, b=23, text="separate")]), WORDS, CLIPS, FPS, IDX)
    assert all(w.text != "ten" for w in far.designed[0].words) and _hidden_but_not_shown(far) == []


# ------------------------------------------------------------------ 2. stricter stock b-roll relevance

# The trial's stock index rows (scratchpad/coverage/trial/ws/*/broll/index.json), as the describer wrote them from the
# old full-frame (16:9) contact sheets: (id, searched for, description, subjects, fits_search).
TRIAL_ACCEPTED = [
    ("b_f5835af4", "yo-yo bouncing up and down", "blue yo-yo on a string bobbing up and down against a grey concrete step", ["yo-yo", "string"]),
    ("b_c898e8fc", "hourglass sand running out", "hourglass on a stand with sand trickling into the lower bulb, dark grey backdrop", ["hourglass", "sand"]),
    ("b_f1a11657", "person watching sunrise alone", "lone silhouetted person sitting on seaside rocks facing the ocean at dusk, pink-blue horizon",
     ["person", "rocks", "ocean"]),
    ("b_f1a11657", "person watching sunrise alone", "silhouette of a person sitting alone on seaside rocks facing the sea at dusk, pink horizon",
     ["person", "rocks", "sea"]),
]
TRIAL_REJECTED = [
    ("b_e69ddbd6", "hand pinching belly fat", "plated crispy pork belly cubes with cucumber roll and yellow sauce on a black plate", ["pork belly"]),
    ("b_a2560de7", "pharmacist measuring small pill dose", "small ginger dog standing on a paved patio by a garden lawn and flower pot", ["dog"]),
    ("b_b3fcdd0c", "insulin syringe drawing from vial", "syringe with blue fluid and needle angled up against a black background", ["syringe"]),
    ("b_5900955e", "person stepping on bathroom scale", "person in dark parka walking away across snowy field toward wind turbines", ["person"]),
    ("b_3e95628c", "hourglass sand running out", "overcast beach with a large rock outcrop and distant small figures by the surf", ["beach"]),
    ("b_12b47572", "insulin syringe drawing from vial", "empty plastic syringe rotating on a lit turntable against a dark blue background", ["syringe"]),
    ("b_600d5755", "family laughing at dinner", "children eating meals from trays at a long wooden table in a dark wood-panelled dining hall, warm light, shallow focus",
     ["children", "table"]),
    ("b_b1c53793", "family laughing at dinner", "close-up of a toddler looking around and smiling outdoors, adult beside them, green blurred background",
     ["toddler", "adult"]),
    ("b_c4476222", "slot machine lights spinning", "dark, moody interior with a record player tonearm in silhouette against a blurred bright window", ["record player"]),
    ("b_86af3ddc", "DNA double helix rotating", "3D render of many grey-blue cubes drifting in a dense field", ["cubes"]),
    ("b_f5412d50", "son holding elderly father's hand", "blurry hand holding a child's crayon drawing of a family under an umbrella", ["hand", "drawing"]),
    ("b_6464db63", "worried senior man staring window", "shirtless young man in a dim room, looking at camera then glancing down", ["man"]),
]
# What the viewer saw of b_f5835af4 (the reel crops the centre 9:16 of the 16:9 clip; the yo-yo swings at the edges), in
# the Reviewer's words (qa/review.json, major): "a blurred close-up of grey tactile paving with a blue smudge passing through"
PAVING = "blurred close-up of grey tactile paving with a blue smudge passing through"


def _row(q, desc, subjects, ok=True, **kw):
    return {"searched_for": q, "description": desc, "subjects": subjects, "fits_search": ok, "source": "Pixabay", **kw}


def test_the_clips_the_trial_accepted_still_pass_and_its_rejections_stay_out():
    from reel import broll

    for _id, q, desc, subj in TRIAL_ACCEPTED:
        assert broll.fits(_row(q, desc, subj)), (_id, q)
    for _id, q, desc, subj in TRIAL_REJECTED:
        assert not broll.fits(_row(q, desc, subj, ok=False)), (_id, q)
    # client footage (no search) and rows indexed before any of these fields always pass
    assert broll.fits({"description": "blurred abstract texture"}) and broll.fits({"description": "indexed long ago"})


def test_the_paving_clip_fails_however_the_describer_answers():
    """The clip the trial cut to on reel 2's key line. Described from the reel's crop (what the Reviewer saw), it fails on
    every count, even with fits_search wrongly true: a whole-frame blur, no yo-yo named, the subject cut off, a texture."""
    from reel import broll

    q = "yo-yo bouncing up and down"
    assert not broll.fits(_row(q, PAVING, ["tactile paving", "blue smudge"]))  # the old fields only (fits_search true)
    assert not broll.shows_subject(q, PAVING, ["tactile paving", "blue smudge"])
    assert broll.WHOLE_BLUR.search(PAVING)
    sharp_paving = "grey tactile paving and a concrete kerb, a blue disc at the right edge"
    assert not broll.fits(_row(q, sharp_paving, ["paving"], texture=True))
    yoyo_at_edge = "blue yo-yo on a string at the right edge of grey paving"
    assert broll.fits(_row(q, yoyo_at_edge, ["yo-yo"]))  # the text alone can't see the crop …
    assert not broll.fits(_row(q, yoyo_at_edge, ["yo-yo"], subject_seen="cut_off"))  # … the describer's new field does
    for seen in ("small", "blurred", "absent"):
        assert not broll.fits(_row(q, yoyo_at_edge, ["yo-yo"], subject_seen=seen))


def test_the_subject_must_be_named_not_just_a_word_shared():
    from reel import broll

    assert broll.search_subject("hourglass sand running out") == ["hourglass", "sand"]
    assert broll.search_subject("insulin syringe drawing from vial") == ["insulin", "syringe"]
    assert broll.search_subject("runner exhausted on track") == ["runner", "exhausted"]
    assert not broll.shows_subject("hourglass sand running out", "overcast beach with wet sand and surf")
    assert not broll.shows_subject("insulin syringe drawing from vial", "syringe with blue fluid on black")
    assert broll.shows_subject("person watching sunrise alone", "a woman sitting on rocks at dawn")  # any person is a person
    assert broll.shows_subject("friends laughing at dinner", "three women laughing around a table")  # any group is a group
    assert not broll.shows_subject("friends laughing at dinner", "a plate of pasta on a table")


def test_a_texture_passes_only_when_the_search_asks_for_one():
    from reel import broll

    assert broll.fits(_row("concrete texture background", "grey concrete wall texture, soft light", ["concrete"], texture=True))
    assert broll.fits(_row("abstract blue bokeh", "abstract blue bokeh lights, out of focus", ["bokeh"], texture=True))
    assert not broll.fits(_row("coffee cup steaming", "out of focus brown blur, a cup shape at the edge", ["cup"]))
    # a sharp subject on a soft background is a normal shot, not a blur
    for ok in ("close-up of a coffee cup steaming, blurred background", "coffee cup steaming on a desk, shallow focus",
               "coffee cup steaming, out of focus background"):
        assert broll.fits(_row("coffee cup steaming", ok, ["coffee cup"])), ok


def test_the_describer_must_answer_the_new_fields_and_its_schema_joins_the_stage_hash():
    from reel import broll
    from reel.decide import all_required

    item = all_required(broll.BrollDescriptions.model_json_schema())["$defs"]["BrollDescription"]
    assert {"subject_seen", "texture", "fits_search"} <= set(item["required"])
    persona = broll.PERSONA.read_text()
    assert "as the reel will show it" in persona and "`subject_seen`" in persona and "`texture`" in persona
    import inspect

    from reel.stages import edit

    src = inspect.getsource(edit._broll_hash)
    assert "model_json_schema" in src and "REEL_CROP" in src  # a schema or sheet change re-describes the pool


@pytest.mark.integration
@pytest.mark.skipif(not __import__("reel.config", fromlist=["x"]).ffmpeg_path().exists(), reason="needs pinned ffmpeg")
def test_the_contact_sheet_shows_the_reels_crop(tmp_path):
    """A 16:9 clip whose subject (a blue square) sits in the right third: the full frame shows it, the reel's centre 9:16
    window (what b-roll sheets now show the describer) doesn't, like the trial's yo-yo over paving."""
    import numpy as np

    from reel import broll, sheets, tools

    clip = tmp_path / "wide.mp4"
    tools.ffmpeg(["-y", "-f", "lavfi", "-i", "color=c=gray:s=640x360:r=25:d=2", "-vf", "drawbox=x=520:y=140:w=80:h=80:color=blue:t=fill",
                  "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(clip)])

    def pixels(png):
        raw = tmp_path / f"{png.stem}.raw"
        tools.ffmpeg(["-y", "-i", str(png), "-f", "rawvideo", "-pix_fmt", "rgb24", str(raw)])
        return np.fromfile(raw, np.uint8).reshape(-1, 3).astype(int)

    def blue_share(px):
        return float(((px[:, 2] > 150) & (px[:, 0] < 100) & (px[:, 1] < 100)).mean())

    stamps = [(0.2, "a"), (1.0, "b"), (1.8, "c")]
    full = pixels(sheets.make_sheets(clip, stamps, tmp_path / "full", tile_w=broll.SHEET_TILE_W, grid=(3, 1))[0])
    crop = pixels(sheets.make_sheets(clip, stamps, tmp_path / "crop", crop=broll.REEL_CROP, tile_w=broll.SHEET_TILE_W, grid=(3, 1))[0])
    assert blue_share(full) > 0.01 and blue_share(crop) == 0.0
    w = 3 * broll.SHEET_TILE_W + 2 * 6  # three tiles in one row, 6 px padding
    assert len(crop) % w == 0 and 630 <= len(crop) // w <= 650  # 9:16 tiles (360 × ~640) …
    assert len(full) % w == 0 and 195 <= len(full) // w <= 210  # … where the full frame gives 16:9 ones (360 × ~202)


# ------------------------------------------------------------------ 4. scene files: cleanup after composite, `reel clean`

KEEP_OUT = ("source/talk.mp4", "mezz/c01.mov", "plan/finish.json", "plan/story.json", "render/base.mov", "render/overlay.mov",
            "render/final.mp4", "export/reel.mp4", "broll/mezz/b_1.mov", "render/stems/dialogue.wav")


def _project(tmp_path: Path) -> tuple[Path, object, list[Path], list[Path]]:
    """A project folder: a timeline with one designed scene, its render + stamp, two older scene renders (+ stamps, a
    crashed render's props file), an in-flight tmp render, and every kind of file that must never be touched."""
    root = tmp_path / "proj"
    tl = compile_timeline(_story(), _finish(scenes=[_scene()]), WORDS, CLIPS, FPS, IDX)
    (root / "timeline").mkdir(parents=True)
    (root / "timeline" / "timeline.json").write_text(tl.model_dump_json())
    used = root / tl.assets[tl.designed[0].asset].uri
    kept = [used, used.with_suffix(".json")]
    stale = []
    for h in ("0" * 20, "ab" * 10):
        stale += [root / scene_kit.DIR / f"{h}.mov", root / scene_kit.DIR / f"{h}.json"]
    stale.append(root / scene_kit.DIR / f"{'cd' * 10}.props.json")
    others = [root / p for p in KEEP_OUT] + [root / scene_kit.DIR / f".{'ef' * 10}.tmp.mov", root / scene_kit.DIR / "notes.txt"]
    for f in kept + stale + others:
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x" * 1000)
    return root, tl, kept + others, stale


def test_clean_lists_only_scene_files_the_timeline_no_longer_names_and_deletes_them_with_apply(tmp_path):
    root, _tl, keep, stale = _project(tmp_path)
    dry = scene_kit.clean(root, apply=False)
    assert sorted(dry["files"]) == sorted(str(f.relative_to(root.resolve())) for f in stale)
    assert dry["bytes"] == 1000 * len(stale) and not dry["deleted"]
    assert all(f.exists() for f in keep + stale)  # a dry run deletes nothing
    done = scene_kit.clean(root, apply=True)
    assert done["deleted"] and done["files"] == dry["files"]
    assert not any(f.exists() for f in stale)
    assert all(f.exists() for f in keep)  # the scene still used, its stamp, tmp renders, sources, mezzanine, plans, outputs
    assert scene_kit.clean(root, apply=True)["files"] == []


def test_clean_deletes_nothing_without_a_readable_timeline(tmp_path):
    root, _tl, keep, stale = _project(tmp_path)
    (root / "timeline" / "timeline.json").write_text("{not json")
    res = scene_kit.clean(root, apply=True)
    assert res["skipped"] and res["files"] == [] and all(f.exists() for f in keep + stale)
    (root / "timeline" / "timeline.json").unlink()
    assert scene_kit.clean(root, apply=True)["skipped"] and all(f.exists() for f in keep + stale)


def test_clean_never_follows_a_symlink_out_of_the_scene_folder(tmp_path):
    root, _tl, _keep, _stale = _project(tmp_path)
    outside = tmp_path / "elsewhere.mov"
    outside.write_bytes(b"precious")
    (root / scene_kit.DIR / f"{'12' * 10}.mov").symlink_to(outside)
    scene_kit.clean(root, apply=True)
    assert outside.read_bytes() == b"precious"


def test_reel_clean_is_a_dry_run_unless_yes(tmp_path, capsys):
    root, _tl, keep, stale = _project(tmp_path)
    assert cli.main(["clean", str(root)]) == 0
    out = capsys.readouterr().out
    assert "would delete 5 unused scene file(s)" in out and "--yes" in out
    assert all(f.exists() for f in stale)
    assert cli.main(["clean", str(root), "--yes"]) == 0
    assert "deleted 5 unused scene file(s)" in capsys.readouterr().out
    assert not any(f.exists() for f in stale) and all(f.exists() for f in keep)
    assert cli.main(["clean", str(root)]) == 0 and "nothing to clean" in capsys.readouterr().out
    (root / "timeline" / "timeline.json").unlink()
    assert cli.main(["clean", str(root), "--yes"]) == 1 and "nothing cleaned" in capsys.readouterr().out


def test_a_successful_composite_removes_the_unused_scene_files(tmp_path, monkeypatch):
    from reel import overlay
    from reel.runner import StageContext
    from reel.stages import edit
    from reel.workspace import Workspace

    root, _tl, keep, stale = _project(tmp_path)

    def fake_composite(tl, base, ov, out, behind=None):
        out.write_bytes(b"final")
        return {"composite_s": 0.1}

    monkeypatch.setattr(overlay, "composite", fake_composite)
    meta = edit._composite(StageContext(ws=Workspace(root), options={}))
    assert meta["scenes_cleaned"] == {"files": 5, "mb": 0.0}
    assert not any(f.exists() for f in stale) and all(f.exists() for f in keep)
    assert (root / "export" / "reel.mp4").read_bytes() == b"final"


def test_a_failing_cleanup_never_fails_the_composite(tmp_path, monkeypatch):
    from reel import overlay
    from reel.runner import StageContext
    from reel.stages import edit
    from reel.workspace import Workspace

    root, _tl, _keep, stale = _project(tmp_path)
    monkeypatch.setattr(overlay, "composite", lambda tl, base, ov, out, behind=None: out.write_bytes(b"final") and {})

    def boom(*a, **k):
        raise OSError("disk says no")

    monkeypatch.setattr(scene_kit, "clean", boom)
    meta = edit._composite(StageContext(ws=Workspace(root), options={}))
    assert "scenes_cleaned" not in meta and all(f.exists() for f in stale)
