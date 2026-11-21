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
LEGACY = (
    ("a", "da783fc546a33488", "f89b840dc2b972f8", "e9c2159c6bc3989d", "6c1e66e65a9f118d", "01ec943e86c6091c"),
    ("b", "7d44a13b27315db2", "f5fe6a271d35ea9c", "bd40da98e9e1d766", "f821b5ba9ec43234", "a303849cfe59d45b"),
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
