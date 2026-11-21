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
