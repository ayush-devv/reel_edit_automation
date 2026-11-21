"""P2 footage effects (docs/product/fx-footage.md): designed transitions across cuts, backdrops under cards, speaker
cut-outs. The first test pins what the base render builds for timelines that use only the effects that existed before
P2: none of them may change by a byte."""

import hashlib
import json
from pathlib import Path

import pytest

from reel import render
from reel.compile import _digest, compile_timeline
from reel.schemas.plan import Broll, Effect, EffectType, GradePlan, Transition, TransitionType
from reel.schemas.timeline import FFMPEG_FIELDS, part

from test_plan_compile import CLIPS, FPS, IDX, WORDS, _finish, _item, _story

IDX.broll["br_city"] = {"id": "br_city", "file": "broll/city.mp4", "duration_ms": 8000}
ROOT = Path("/fx-root")  # build_command never touches it (source_size is patched)

# four cuts: k01 | k02 | k03 | k04 | k05 (clips alternate, so every boundary is a real picture cut)
STORY5 = [_item("k01", "c01", 7, 13, "hook"), _item("k02", "c02", 18, 22), _item("k03", "c01", 0, 4, "setup"),
          _item("k04", "c02", 23, 27), _item("k05", "c01", 14, 16)]


def _h(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:16]


def _t(id_, after, kind, frames=8):
    return Transition(id=id_, after_item=after, type=TransitionType(kind), frames=frames, reason="r")


def _e(id_, kind, item, a, b, i=0.6):
    return Effect(id=id_, type=EffectType(kind), item=item, from_word=a, to_word=b, intensity=i, reason="r")


def _legacy_plans():
    """Every ffmpeg feature that existed before P2, spread over two timelines."""
    grade = GradePlan(look="clean", strength=0.4, reason="r", grain=0.2, vignette=0.3)
    a = _finish(transitions=[_t("t1", "k01", "whip"), _t("t2", "k02", "dip_to_white", 10), _t("t3", "k03", "zoom"), _t("t4", "k04", "glitch", 6)],
                effects=[_e("e1", "shake", "k01", 8, 10), _e("e2", "light_leak", "k02", 19, 21), _e("e3", "rgb_split", "k04", 24, 24)],
                grade=grade)
    b = _finish(transitions=[_t("t1", "k01", "blur", 12), _t("t2", "k02", "dip_to_black"), _t("t3", "k03", "flash", 6), _t("t4", "k04", "cut", 2)],
                effects=[_e("e1", "exposure_pulse", "k03", 1, 2, 0.8)],
                broll=[Broll(id="b1", asset="br_city", item="k02", from_word=19, to_word=21, mode="full", reason="r")])
    return a, b


def _graph_hash(tl, tmp=None, **kw) -> str:
    args = render.build_command(tl, ROOT, ROOT / "o.mov", **kw)
    s = json.dumps(args[1:])  # args[0] is this machine's ffmpeg path
    return _h(s.replace(str(tmp), "T") if tmp else s)


# Pinned on engine/motion-kit 37ebbba, before any P2 code. Update only for an intended change to compile or render.
# Re-pinned on engine/polish, deliberately: plan "b"'s base graph (column 4) only, because every full-frame b-roll now
# uses the exact cutaway overlay (render.cutaway_overlay(exact=True): the b-roll's last frame is no longer lost to the
# speaker). Was "f821b5ba9ec43234". Its timeline, digest, ffmpeg slice and audio-only graph are unchanged.
LEGACY = (
    ("a", "da783fc546a33488", "f89b840dc2b972f8", "e9c2159c6bc3989d", "6c1e66e65a9f118d", "01ec943e86c6091c"),
    ("b", "7d44a13b27315db2", "f5fe6a271d35ea9c", "bd40da98e9e1d766", "20124a64a8b9c3fc", "a303849cfe59d45b"),
)


def test_legacy_fx_render_byte_identical(monkeypatch, tmp_path):
    monkeypatch.setattr(render, "source_size", lambda p: (1920, 1080))
    got = []
    for fin in _legacy_plans():
        tl = compile_timeline(_story(STORY5), fin, WORDS, CLIPS, FPS, IDX)
        dumped = tl.model_dump_json()
        got.append((_h(dumped), _digest(fin), _h(json.dumps(part(tl, FFMPEG_FIELDS), sort_keys=True)),
                    _graph_hash(tl, stems_dir=tmp_path / "stems", tmp=tmp_path), _graph_hash(tl, audio_only=ROOT / "a.wav")))
    want = [row[1:] for row in LEGACY]
    assert [list(g) for g in got] == [list(w) for w in want]


def test_legacy_overlay_slice_byte_identical():
    """The overlay's slice and props of the legacy plans (flash events included), pinned on 37ebbba."""
    from reel import overlay
    from reel.schemas.timeline import REMOTION_FIELDS

    got = []
    for fin in _legacy_plans():
        tl = compile_timeline(_story(STORY5), fin, WORDS, CLIPS, FPS, IDX)
        props = overlay.build_props(tl.model_copy(update={"video": [], "audio": []}), None, None)
        got.append([_h(json.dumps(part(tl, REMOTION_FIELDS), sort_keys=True)), _h(json.dumps(props, sort_keys=True))])
    assert got == LEGACY_OVERLAY, json.dumps(got)


LEGACY_OVERLAY = [["867edf61f45346b5", "ae82b3856fd11268"], ["0b440c2c624b9692", "f9ee863824b24a31"]]


# ------------------------------------------------------------------ schema, compile, validation, styles


def _codes(issues):
    return [i.code for i in issues]


def _cut(id_, item, a, b, bg="gradient", **kw):
    from reel.schemas.plan import Cutout, CutoutBackground

    base = dict(id=id_, item=item, from_word=a, to_word=b, background=CutoutBackground(bg), asset="", color="", text="", reason="r")
    return Cutout(**(base | kw))


def _card(id_, item, a, b, kind="text_card", style="clear", backdrop="blur_dim"):
    from reel.schemas.plan import Backdrop, Graphic, GraphicKind

    return Graphic(id=id_, kind=GraphicKind(kind), item=item, from_word=a, to_word=b, text="Save ten percent", emoji="", value=0, style=style,
                   position="", x=-1, y=-1, reason="r", backdrop=Backdrop(backdrop))


def test_new_fields_stay_out_of_old_plans_and_are_required_for_claude():
    from reel import decide
    from reel.schemas.plan import FinishPlan

    fin = _finish(transitions=[_t("t1", "k01", "whip")], graphics=[_card("g1", "k02", 19, 21, style="dark", backdrop="none")])
    d = fin.model_dump(mode="json")
    assert "cutouts" not in d and "intensity" not in d["transitions"][0] and "color" not in d["transitions"][0] and "backdrop" not in d["graphics"][0]
    assert FinishPlan.model_validate(d) == fin  # an old plan loads unchanged
    sch = decide.schema(FinishPlan)
    assert "cutouts" in sch["required"]
    assert {"intensity", "color"} <= set(sch["$defs"]["Transition"]["required"])
    assert "backdrop" in sch["$defs"]["Graphic"]["required"] and "backdrop" in sch["$defs"]["Motion"]["required"]
    assert set(sch["$defs"]["Cutout"]["required"]) == {"id", "item", "from_word", "to_word", "background", "asset", "color", "text", "reason"}


def test_compile_carries_transitions_backdrops_and_cutouts():
    fin = _finish(transitions=[Transition(id="t1", after_item="k01", type=TransitionType.light_leak, frames=12, intensity=0.8, color="#FF3D6E", reason="r"),
                               Transition(id="t2", after_item="k02", type=TransitionType.flash, frames=6, color="#00AAFF", reason="r")],
                  graphics=[_card("g1", "k02", 19, 22)],
                  cutouts=[_cut("c1", "k03", 1, 4, text="ONE TRICK"), _cut("c2", "k02", 18, 21, bg="broll", asset="br_city")],
                  punch_ins=[])
    tl = compile_timeline(_story(STORY5), fin, WORDS, CLIPS, FPS, IDX)
    (t1,) = tl.transitions
    assert (t1.type.value, t1.intensity, t1.color) == ("light_leak", 0.8, "#FF3D6E") and tl.flashes[0].color == "#00AAFF"
    (bd,) = tl.backdrops
    g = next(g for g in tl.graphics if g.id == "g1")
    assert (bd.start_f, bd.end_f, bd.mode) == (g.start_f, g.end_f, "blur_dim") and 1 <= bd.ramp_f <= 8
    c1, c2 = sorted(tl.cutouts, key=lambda c: c.id)
    assert c1.background == "gradient" and c1.color and c1.color2
    # c2 starts on its line's first word, right after the light leak's cut: clamped clear of the transition window
    assert c2.start_f >= t1.at_f + (t1.frames - t1.frames // 2) + 1 and c2.asset == "br_city" and "br_city" in tl.assets
    (beh,) = [t for t in tl.titles if t.role == "cutout"]
    assert (beh.id, beh.text, beh.layer, beh.start_f, beh.end_f) == ("cutout_c1", "ONE TRICK", "behind", c1.start_f, c1.end_f)
    from reel.schemas.timeline import FFMPEG_FIELDS, Timeline

    assert {"backdrops", "cutouts"} <= set(part(tl, FFMPEG_FIELDS)) and Timeline.model_validate_json(tl.model_dump_json()) == tl


def test_fx_changes_reach_the_base_hash_and_only_it():
    """Partial re-render: an fx change alters the ffmpeg slice (the base re-renders, no stale picture); a backdrop-only
    change leaves the overlay's slice alone (the overlay is not re-rendered for it)."""
    from reel.schemas.timeline import FFMPEG_FIELDS, REMOTION_FIELDS

    def parts(**kw):
        tl = compile_timeline(_story(STORY5), _finish(**kw), WORDS, CLIPS, FPS, IDX)
        return json.dumps(part(tl, FFMPEG_FIELDS), sort_keys=True), json.dumps(part(tl, REMOTION_FIELDS), sort_keys=True)

    plain = parts(graphics=[_card("g1", "k02", 19, 22, style="dark", backdrop="none")])
    whip0 = parts(graphics=[_card("g1", "k02", 19, 22, style="dark", backdrop="none")], transitions=[_t("t1", "k01", "whip")])
    whip8 = parts(graphics=[_card("g1", "k02", 19, 22, style="dark", backdrop="none")],
                  transitions=[Transition(id="t1", after_item="k01", type=TransitionType.whip, frames=8, intensity=0.8, reason="r")])
    backdrop = parts(graphics=[_card("g1", "k02", 19, 22, style="dark", backdrop="blur")])
    cut = parts(graphics=[_card("g1", "k02", 19, 22, style="dark", backdrop="none")], cutouts=[_cut("c1", "k03", 1, 4)])
    assert whip0[0] != whip8[0]  # intensity is part of the picture
    assert backdrop[0] != plain[0] and backdrop[1] == plain[1]
    assert cut[0] != plain[0]


def test_validator_refuses_designed_transitions_off_real_cuts():
    from reel.validate import validate_finish

    one_take = [_item("k01", "c01", 7, 13, "hook"), _item("k02", "c01", 14, 16), _item("k03", "c02", 18, 22)]
    story = _story(one_take)
    lk = lambda after, **kw: Transition(id=f"t{after}", after_item=after, type=TransitionType.light_leak, frames=kw.get("frames", 12),  # noqa: E731
                                        intensity=kw.get("i", 0.7), color=kw.get("color", ""), reason="r")
    assert "fx_not_a_cut" in _codes(validate_finish(_finish(transitions=[lk("k01")]), story, WORDS, IDX))
    assert not [c for c in _codes(validate_finish(_finish(transitions=[lk("k02", frames=20)]), story, WORDS, IDX))
                if c in ("fx_not_a_cut", "out_of_range", "fx_frames")]  # a 20-frame leak: its own range, not the old 2–15
    bad = _codes(validate_finish(_finish(transitions=[lk("k02", frames=30, i=0.05, color="orange")]), story, WORDS, IDX))
    assert {"fx_frames", "fx_intensity", "bad_color"} <= set(bad)
    # an old whip at the same one-take boundary is not touched by the new rules (cached plans stay valid)
    assert not [c for c in _codes(validate_finish(_finish(transitions=[_t("t1", "k01", "whip")]), story, WORDS, IDX)) if c.startswith("fx_")]
    # under full-frame b-roll
    br = Broll(id="b1", asset="br_city", item="k02", from_word=14, to_word=16, mode="full", reason="r")
    assert "fx_under_broll" in _codes(validate_finish(_finish(transitions=[lk("k02")], broll=[br]), story, WORDS, IDX))


def test_validator_rules_for_backdrops_and_cutouts():
    from reel.validate import validate_finish

    story = _story(STORY5)
    v = lambda **kw: _codes(validate_finish(_finish(**kw), story, WORDS, IDX))  # noqa: E731
    assert "backdrop_kind" in v(graphics=[_card("g1", "k02", 19, 21, kind="callout", style="circle")])
    assert "clear_needs_backdrop" in v(graphics=[_card("g1", "k02", 19, 21, backdrop="none")])
    assert "backdrop_hidden" in v(graphics=[_card("g1", "k02", 19, 21, style="dark")])
    assert not [c for c in v(graphics=[_card("g1", "k02", 19, 21)]) if "backdrop" in c]
    assert "cutout_in_hook" in v(cutouts=[_cut("c1", "k01", 7, 10)])
    assert "cutout_in_hook" not in v(cutouts=[_cut("c1", "k03", 1, 4)])
    assert "cutout_length" in v(cutouts=[_cut("c1", "k03", 1, 1)])
    assert "cutout_overlap" in v(cutouts=[_cut("c1", "k03", 1, 4)], effects=[_e("e1", "shake", "k03", 2, 3)])
    assert "cutout_does_nothing" in v(cutouts=[_cut("c1", "k03", 1, 4, bg="original")])
    assert "unknown_broll" in v(cutouts=[_cut("c1", "k03", 1, 4, bg="broll", asset="nope")])
    assert "cutout_text_too_long" in v(cutouts=[_cut("c1", "k03", 1, 4, text="far too many words behind his head")])
    assert "too_many_fx" in v(cutouts=[_cut(f"c{k}", it, a, b) for k, (it, a, b) in enumerate([("k02", 18, 21), ("k03", 1, 4), ("k04", 23, 26), ("k05", 14, 16)])])


def test_cutouts_need_one_face_in_perception(tmp_path):
    from reel.validate import cutout_face_issues
    from reel.workspace import Workspace

    ws = Workspace.create(tmp_path / "p")
    by = WORDS.by_index()
    samples = [{"t_us": t, "faces": [{"x": 0.4}] if t < by[2].start_us else [{"x": 0.2}, {"x": 0.7}]} for t in range(0, 3_000_000, 200_000)]
    ws.path("perception", "faces.json").write_text(json.dumps({"c01": {"samples": samples}}))
    fin = _finish(cutouts=[_cut("c1", "k03", 1, 4)])
    assert _codes(cutout_face_issues(ws, fin, _story(STORY5), WORDS)) == ["cutout_needs_one_person"]
    samples = [{"t_us": t, "faces": [{"x": 0.4}]} for t in range(0, 3_000_000, 200_000)]
    ws.path("perception", "faces.json").write_text(json.dumps({"c01": {"samples": samples}}))
    assert cutout_face_issues(ws, fin, _story(STORY5), WORDS) == []
    assert cutout_face_issues(ws, _finish(), _story(STORY5), WORDS) == []  # nothing to read without cut-outs


def test_style_caps_and_the_finish_context_lines():
    from reel import fx, styles
    from reel.validate import fx_style_issues

    lt = styles.load("list-tips")
    assert lt.fx_max and set(lt.fx_max) <= set(fx.FX_KEYS)
    two_leaks = _finish(transitions=[Transition(id=f"t{k}", after_item=a, type=TransitionType.light_leak, frames=12, intensity=0.7, reason="r")
                                     for k, a in enumerate(("k01", "k03"))])
    assert _codes(fx_style_issues(two_leaks, lt)) == ["style_fx_max"]  # list-tips: one light leak per reel
    assert fx_style_issues(two_leaks, None) == [] and fx_style_issues(two_leaks, styles.Style(name="plain")) == []
    no_style = fx.context_lines(None)
    assert len(no_style) == 1 and "intensity` 0" in no_style[0]
    lines = "\n".join(fx.context_lines(lt.fx_max))
    assert "light_leak" in lines and "zoom_blur" in lines and "backdrop" in lines and "cutouts" in lines
    assert styles.Style(name="x").fx_max == {} and "fx_max" not in styles.pack_md(styles.Style(name="x", look="clean"))
    with pytest.raises(ValueError):
        styles.Style(name="x", fx_max={"lens_flare": 1})


def test_preview_and_story_edits_carry_cutouts():
    from reel import preview, story_edit

    fin = _finish(cutouts=[_cut("c1", "k03", 1, 4)], graphics=[_card("g1", "k02", 19, 22)], punch_ins=[])
    tl = compile_timeline(_story(STORY5), fin, WORDS, CLIPS, FPS, IDX)
    short = preview.trim(tl, tl.cutouts[0].start_f + 2) if hasattr(preview, "trim") else None
    if short is not None:
        assert short.cutouts[0].end_f == tl.cutouts[0].start_f + 2
    _s, f2, rep = story_edit.reorder(_story(STORY5), fin, ["k01", "k02", "k04", "k05"])
    assert f2.cutouts == [] and rep["removed"]["cutouts"] == 1
    _s, f3, _r = story_edit.cut_words(_story(STORY5), fin, "k03", [[0, 0]], WORDS)
    assert f3.cutouts[0].item == "k03"


# ------------------------------------------------------------------ real renders (short synthetic fixture)

from test_finishing import FPS as RFPS, READY, _decode, _two_cuts  # noqa: E402

CUT = 30  # 0–1.2 s, then 1.0–3.0 s of the source; the beep at 2.0 s source lands at 2.2 s out


@pytest.fixture(scope="module")
def mezz_root(tmp_path_factory):
    from reel.conformance import corpus
    from reel.mezzanine import make_mezzanine
    from reel.probe import probe

    root = tmp_path_factory.mktemp("fxr")
    src = corpus.build(root / "src", ["cfr25_portrait"])[0]
    (root / "mezz").mkdir()
    make_mezzanine(probe(src), root / "mezz" / "c01.mov", RFPS)
    return root


def _tl(**kw):
    from reel.schemas.timeline import Asset, AssetKind, Timeline

    video, audio, total = _two_cuts(CUT, 50, 25)
    return Timeline(fps="25/1", width=1080, height=1920, duration_f=total, assets={"c01": Asset(id="c01", kind=AssetKind.video, uri="mezz/c01.mov")},
                    video=video, audio=audio, **kw)


def _render(root, name, **kw):
    out = root / f"{name}.mov"
    if not out.exists():
        meta = render.render_base(_tl(**kw), root, out, finish_audio=False)
        assert meta["frames"] == _tl().duration_f
    return out


def _frames(path, fr):
    from reel import qa

    return {f: a.astype(np.float64) for f, a in qa.frames_at(path, fr, width=270).items()}


def _lap(rgb) -> float:
    from reel.cover import laplacian_var

    return laplacian_var(rgb.mean(axis=2))


def _tev(kind, frames, intensity=0.8, color=""):
    from reel.schemas.timeline import TransitionEvent

    return TransitionEvent(id="t1", at_f=CUT, type=TransitionType(kind), frames=frames, intensity=intensity, color=color)


import numpy as np  # noqa: E402

integration = [pytest.mark.integration, pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")]


@pytest.mark.parametrize("kind,frames", [("light_leak", 12), ("zoom_blur", 8), ("whip", 8)])
@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")
def test_designed_transitions_keep_frames_sound_and_untouched_frames(mezz_root, kind, frames):
    """Frame count exact, the sound byte-identical to a hard cut's, and every frame outside the window untouched."""
    from reel.conformance import checks

    plain = _render(mezz_root, "plain")
    out = _render(mezz_root, f"t_{kind}", transitions=[_tev(kind, frames)])
    assert np.array_equal(_decode(out), _decode(plain))  # audio is never touched
    assert checks.beep_time(out) == pytest.approx(2.2, abs=0.01)
    lo, hi = CUT - frames // 2, CUT + frames - frames // 2
    outside = [0, 5, lo - 2, hi + 1, 60, 79]
    a, b = _frames(out, outside), _frames(plain, outside)
    for f in outside:
        assert np.abs(a[f] - b[f]).max() <= 2, f"frame {f} changed"  # same pixels (scaling rounding only)
    inside = _frames(out, [CUT - 1, CUT]), _frames(plain, [CUT - 1, CUT])
    assert any(np.abs(inside[0][f] - inside[1][f]).mean() > 8 for f in (CUT - 1, CUT))


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")
def test_light_leak_brightens_and_softens_the_cut(mezz_root):
    plain = _render(mezz_root, "plain")
    out = _render(mezz_root, "t_light_leak", transitions=[_tev("light_leak", 12)])
    fr = [CUT - 1, CUT]
    a, b = _frames(out, fr), _frames(plain, fr)
    for f in fr:
        assert a[f].mean() > b[f].mean() + 25  # a wash, not a tint
        assert _lap(a[f]) < 0.5 * _lap(b[f])  # defocused at the peak
    warm = a[CUT]
    assert warm[..., 0].mean() > warm[..., 2].mean() + 10  # warm by default (red over blue)


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")
def test_zoom_blur_and_whip_blur_the_frames_at_the_cut(mezz_root):
    plain = _render(mezz_root, "plain")
    zb = _render(mezz_root, "t_zoom_blur", transitions=[_tev("zoom_blur", 8)])
    wh = _render(mezz_root, "t_whip", transitions=[_tev("whip", 8)])
    fr = [CUT - 1, CUT]
    p, z, w = _frames(plain, fr), _frames(zb, fr), _frames(wh, fr)
    for f in fr:
        assert _lap(z[f]) < 0.6 * _lap(p[f])
        gx = np.abs(np.diff(w[f].mean(axis=2), axis=1)).mean()
        gy = np.abs(np.diff(w[f].mean(axis=2), axis=0)).mean()
        px = np.abs(np.diff(p[f].mean(axis=2), axis=1)).mean()
        py = np.abs(np.diff(p[f].mean(axis=2), axis=0)).mean()
        assert gx < 0.6 * px and gx / px < gy / py  # smeared along the motion (horizontal) more than across it


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")
def test_backdrop_blurs_and_dims_only_while_the_card_is_on(mezz_root):
    from reel.schemas.timeline import BackdropEvent

    plain = _render(mezz_root, "plain")
    out = _render(mezz_root, "bd_blur_dim", backdrops=[BackdropEvent(id="g1", start_f=40, end_f=70, mode="blur_dim", ramp_f=6)])
    fr = [38, 41, 50, 68, 72]  # (frame 55 is the fixture's white flash frame)
    a, b = _frames(out, fr), _frames(plain, fr)
    for f in (38, 72):
        assert np.abs(a[f] - b[f]).max() <= 2
    assert _lap(a[50]) < 0.05 * _lap(b[50]) and a[50].mean() < 0.7 * b[50].mean()
    # eased: the first and last frames of the window are only partly blurred
    assert _lap(b[41]) * 0.25 < _lap(a[41]) < _lap(b[41]) and _lap(b[68]) * 0.25 < _lap(a[68]) < _lap(b[68])
    assert np.array_equal(_decode(out), _decode(plain))


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")
def test_audio_only_rerender_with_fx_needs_no_extra_inputs(mezz_root, tmp_path):
    """The partial (audio-only) path builds the same audio with every P2 fx present (no unconnected input)."""
    from reel.schemas.timeline import BackdropEvent

    tl = _tl(transitions=[_tev("light_leak", 12)], backdrops=[BackdropEvent(id="g1", start_f=40, end_f=70, mode="blur", ramp_f=6)])
    base = tmp_path / "b.mov"
    render.render_base(tl, mezz_root, base, finish_audio=False)
    meta = render.render_base_audio(tl, mezz_root, base, finish_audio=False)
    assert meta["audio_only"] and meta["frames"] == tl.duration_f


def _ellipse_segmenter(empty: bool = False):
    """A stand-in matte model: a centred ellipse (or nothing), so the pass is tested without model weights."""
    def seg(frames):
        h, w = frames[0].shape[:2]
        yy, xx = np.mgrid[0:h, 0:w]
        m = (((xx - w / 2) / (w * 0.3)) ** 2 + ((yy - h * 0.45) / (h * 0.3)) ** 2 <= 1).astype(np.float32)
        return [m * 0 if empty else m for _ in frames]
    seg.name = "ellipse"
    return seg


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")
@pytest.mark.parametrize("bg", ["color", "gradient", "blur", "dark", "broll", "original"])
def test_cutout_pass_replaces_the_background_only_inside_its_window(mezz_root, tmp_path, bg):
    import shutil

    from reel import cutout, tools
    from reel.schemas.timeline import Asset, AssetKind, CutoutEvent

    plain = _render(mezz_root, "plain")
    base = tmp_path / "render" / "base.mov"
    base.parent.mkdir()
    shutil.copyfile(plain, base)
    assets = {}
    if bg == "broll":  # a 2 s 16:9 clip from the menu, cover-scaled behind the speaker
        clip = tmp_path / "br.mp4"
        tools.ffmpeg(["-y", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=25:duration=2", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clip)])
        assets = {"br": Asset(id="br", kind=AssetKind.video, uri=str(clip))}
    tl = _tl(cutouts=[CutoutEvent(id="c1", start_f=40, end_f=64, background=bg, color="#2040C0", color2="#101830",
                                  asset="br" if bg == "broll" else "")])
    tl.assets.update(assets)
    meta = cutout.apply(tl, base, mezz_root, face_spans=[{"start_f": 0, "end_f": 80, "box": {"x": 0.4, "y": 0.3, "w": 0.2, "h": 0.2}}],
                        segment=_ellipse_segmenter())
    (w,) = meta["windows"]
    assert w["applied"] and w["face_inside"] == 1.0 and (base.parent / "mattes" / "c1.mkv").exists(), w
    assert len(tools.ffprobe_frame_times(base)) == tl.duration_f
    assert np.array_equal(_decode(base), _decode(plain))  # the audio is remuxed untouched
    a, b = _frames(base, [30, 39, 52, 64, 70]), _frames(plain, [30, 39, 52, 64, 70])
    for f in (30, 39, 64, 70):
        assert np.abs(a[f] - b[f]).max() <= 2, f
    corner, centre = a[52][10:40, 10:40], a[52][200:280, 120:150]
    assert np.abs(centre - b[52][200:280, 120:150]).mean() < 6  # the person (inside the matte) untouched
    if bg == "color":
        assert abs(corner[..., 2].mean() - 0xC0 * 0.95) < 30 and corner[..., 0].mean() < 60  # the new background
    elif bg != "original":
        assert np.abs(corner - b[52][10:40, 10:40]).mean() > 8  # the background changed
    assert cutout.gate_result(base.parent).ok


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")
def test_a_failing_cutout_leaves_the_render_as_shot(mezz_root, tmp_path):
    import shutil

    from reel import cutout
    from reel.schemas.timeline import CutoutEvent

    plain = _render(mezz_root, "plain")
    base = tmp_path / "render" / "base.mov"
    base.parent.mkdir()
    shutil.copyfile(plain, base)
    before = base.read_bytes()

    def broken(frames):
        raise RuntimeError("model crashed")

    meta = cutout.apply(_tl(cutouts=[CutoutEvent(id="c1", start_f=40, end_f=64, background="gradient")]), base, mezz_root, segment=broken)
    assert not meta["windows"][0]["applied"] and "model crashed" in meta["windows"][0]["why"] and base.read_bytes() == before
    assert not cutout.gate_result(base.parent).ok


def test_cutout_never_stacks_on_a_behind_hook_title():
    from reel.schemas.plan import HookTitle
    from reel.validate import validate_finish

    fin = _finish(cutouts=[_cut("c1", "k01", 10, 13)], hook_title=HookTitle(text="One money trick", style="behind", reason="r"))
    assert "cutout_under_behind_title" in _codes(validate_finish(fin, _story(STORY5), WORDS, IDX))
    fin = fin.model_copy(update={"hook_title": HookTitle(text="One money trick", style="card", reason="r")})
    assert "cutout_under_behind_title" not in _codes(validate_finish(fin, _story(STORY5), WORDS, IDX))


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")
def test_composite_lays_several_behind_windows(mezz_root, tmp_path, monkeypatch):
    """Two behind-the-speaker windows: words show where the matte says background, the person stays where it says person."""
    from reel import mix

    monkeypatch.setattr(mix, "check_delivery", lambda m: [])  # synthetic beeps: loudness is not what this tests
    from reel import overlay, tools

    plain = _render(mezz_root, "plain")
    tl = _tl()
    n = tl.duration_f

    def mov(name, src, frames, pix="yuva444p10le", codec=("-c:v", "prores_ks", "-profile:v", "4444")):
        out = tmp_path / name
        tools.ffmpeg(["-y", "-f", "lavfi", "-i", f"{src}:s=1080x1920:r=25:d={frames / 25}", "-frames:v", str(frames), "-vf", f"format={pix}", *codec, str(out)])
        return out

    ov = tmp_path / "ov.mov"  # a fully transparent overlay (the alpha must be chosen at the source)
    tools.ffmpeg(["-y", "-f", "lavfi", "-i", f"color=c=black@0.0:s=1080x1920:r=25:d={n / 25},format=rgba", "-frames:v", str(n),
                  "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le", str(ov)])
    layer = mov("layer.mov", "color=c=red", 20)  # each window is 20 frames, like its rendered behind layer
    black = mov("m_black.mkv", "color=c=black", 20, pix="gray", codec=("-c:v", "ffv1"))
    white = mov("m_white.mkv", "color=c=white", 20, pix="gray", codec=("-c:v", "ffv1"))
    out = tmp_path / "final.mp4"
    overlay.composite(tl, plain, ov, out, behind=[{"layer": layer, "matte": black, "start_f": 5, "end_f": 25},
                                                   {"layer": layer, "matte": white, "start_f": 45, "end_f": 65}])
    a, b = _frames(out, [2, 15, 50, 70]), _frames(plain, [2, 15, 50, 70])
    assert a[15][..., 0].mean() > 200 and a[15][..., 1].mean() < 60  # window 1: no person anywhere → the words (red) show
    for f in (2, 50, 70):  # outside the windows, and window 2 (all person): the base
        assert np.abs(a[f] - b[f]).mean() < 4, f


@pytest.mark.integration
@pytest.mark.skipif(not READY, reason="needs pinned ffmpeg")
def test_a_bad_matte_is_refused_and_the_line_stays_as_shot(mezz_root, tmp_path):
    import shutil

    from reel import cutout
    from reel.schemas.timeline import CutoutEvent

    plain = _render(mezz_root, "plain")
    base = tmp_path / "render" / "base.mov"
    base.parent.mkdir()
    shutil.copyfile(plain, base)
    before = base.read_bytes()
    meta = cutout.apply(_tl(cutouts=[CutoutEvent(id="c1", start_f=40, end_f=64, background="gradient")]), base, mezz_root,
                        segment=_ellipse_segmenter(empty=True))
    assert not meta["windows"][0]["applied"] and "fills 0%" in meta["windows"][0]["why"]
    assert base.read_bytes() == before
    g = cutout.gate_result(base.parent)
    assert not g.ok and g.gate == "cutout_matte" and "c1" in g.detail
