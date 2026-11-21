"""Split-screen layout (finish.layouts: "stack"): the validator's two-face rule, the two crops, a rendered frame, overlay
face spans and the seam caption line, the 4:5 / 1:1 variants, the schema, compile and partial re-render."""

from __future__ import annotations

import json
from fractions import Fraction

import numpy as np
import pytest

from reel import assets, framing, overlay, render, tools, variants
from reel.compile import ClipInfo, compile_timeline
from reel.schemas.perception import Word, WordTable
from reel.schemas.plan import (CaptionPlan, Ease, FinishPlan, GradePlan, HookOption, HookTitle, KeepItem, Layout, MusicPlan, PunchIn,
                               StoryPlan, Transition, TransitionType)
from reel.schemas.timeline import FFMPEG_FIELDS, Asset, AssetKind, AudioClip, Keyframe, Provenance, Timeline, VideoClip, part
from reel.validate import errors, validate_finish, validate_layout_faces, validate_layouts

LEFT = {"x": 0.18, "y": 0.30, "w": 0.12, "h": 0.25}  # host, left of a 16:9 wide two-shot
RIGHT = {"x": 0.70, "y": 0.32, "w": 0.12, "h": 0.24}  # guest, right
FPS = Fraction(25)


def _words() -> WordTable:
    """c01: one word every 600 ms (300 ms long) from 0.5 s; a 1.2 s pause after word 9 (a jump cut inside k02)."""
    out = []
    for i in range(14):
        s = 500_000 + 600_000 * i + (1_200_000 if i >= 10 else 0)
        out.append(Word(i=i, clip="c01", text=f"w{i}", start_us=s, end_us=s + 300_000))
    return WordTable(words=out)


def _story(items=(("k01", 0, 3), ("k02", 4, 13))) -> StoryPlan:
    by = _words().by_index()
    its = [KeepItem(id=k, clip="c01", word_start=a, word_end=b, first_word=by[a].text, last_word=by[b].text, beat="point", reason="r")
           for k, a, b in items]
    return StoryPlan(genre="genre.talking_head", summary="s", hook_options=[HookOption(id="h1", item=its[0].id, rank=1, reason="r")],
                     hook="h1", items=its, knowledge_used=[])


def _finish(**kw) -> FinishPlan:
    base = dict(hook_title=HookTitle(text="", style="card", reason="r"), grade=GradePlan(look="none", strength=0.0, reason="r"),
                punch_ins=[], speeds=[], transitions=[],
                captions=CaptionPlan(family="bold_pop", tokens=[], emphasis_words=[], script="latin", reason="r"),
                sfx=[], music=MusicPlan(track="none", gain_db=-18, duck_db=12, reason="r"), broll=[], knowledge_used=[])
    return FinishPlan(**(base | kw))


def _stack(item="k02") -> list[Layout]:
    return [Layout(item=item, layout="stack", reason="host–guest exchange")]


def _faces(make) -> dict:
    """faces.json for c01: one sample every 250 ms over 10 s, faces from make(k)."""
    return {"c01": {"samples": [{"t_us": k * 250_000, "faces": make(k)} for k in range(40)], "median_box": LEFT}}


# ------------------------------------------------------------------ validator


def test_validator_accepts_a_true_two_shot():
    fin = _finish(layouts=_stack())
    assert validate_layout_faces(fin, _story(), _words(), _faces(lambda k: [LEFT, RIGHT])) == []
    assert not errors(validate_finish(fin, _story(), _words(), assets.load()))


@pytest.mark.parametrize("make, why", [
    (lambda k: [LEFT], "one face"),
    (lambda k: [LEFT, {**LEFT, "x": 0.24}], "overlap"),  # the second box overlaps the first: one person detected twice
    (lambda k: [LEFT, RIGHT] if k % 3 else [LEFT], "comes and goes"),  # the guest drops out of a third of the samples
    (lambda k: [LEFT, {"x": 0.70, "y": 0.1, "w": 0.04, "h": 0.07}], "background"),  # a small face far behind
])
def test_validator_rejects_what_is_not_two_people(make, why):
    issues = validate_layout_faces(_finish(layouts=_stack()), _story(), _words(), _faces(make))
    assert [i.code for i in issues] == ["stack_needs_two_faces"] and why in issues[0].message
    assert issues[0].path == "layouts[0]" and "Remove this layout" in issues[0].fix


def test_validator_rejects_over_the_shoulder_and_missing_face_data():
    sp = {"c01": {"pieces": [[0, 10_000_000]], "tracks": [{"id": 0, "box": RIGHT, "start_us": 0, "end_us": 10_000_000}], "segments": []}}
    issues = validate_layout_faces(_finish(layouts=_stack()), _story(), _words(), _faces(lambda k: [LEFT, RIGHT]), sp)
    assert [i.code for i in issues] == ["stack_back_of_head"]
    assert [i.code for i in validate_layout_faces(_finish(layouts=_stack()), _story(), _words(), None)] == ["stack_no_face_data"]


def test_finish_context_names_the_items_that_qualify(tmp_path):
    from reel.validate import stackable_items
    from reel.workspace import Workspace, atomic_write_json

    ws = Workspace.create(tmp_path / "ws")
    assert stackable_items(ws, _story(), _words()) == []  # no face data: nothing qualifies
    atomic_write_json(ws.path("perception", "faces.json"), _faces(lambda k: [LEFT, RIGHT] if k * 250_000 >= 2_800_000 else [LEFT]))
    assert stackable_items(ws, _story(), _words()) == ["k02"]  # k01 (0.5–2.6 s) is a single; k02 a two-shot


def test_structural_rules_no_zoom_on_a_stack():
    fin = _finish(layouts=_stack() + [Layout(item="k09", layout="stack", reason="r")],
                  punch_ins=[PunchIn(id="p1", item="k02", at_word=6, scale=1.2, ramp_frames=0, ease=Ease.hold, reason="r")],
                  transitions=[Transition(id="t1", after_item="k01", type=TransitionType.zoom, frames=6, reason="r")])
    codes = sorted(i.code for i in validate_layouts(fin, _story()))
    assert codes == ["stack_punch_in", "stack_zoom_transition", "unknown_item"]
    assert {i.code for i in errors(validate_finish(fin, _story(), _words(), assets.load()))} >= set(codes)
    assert validate_layouts(_finish(), _story()) == []


# ------------------------------------------------------------------ geometry


def _clip(dur_us=8_000_000, layout="stack") -> VideoClip:
    return VideoClip(id="v_k0", asset="c01", at_f=0, dur_f=dur_us * 25 // 1_000_000, src_in_us=0, src_out_us=dur_us,
                     src=Provenance(item="k0", words=[0, 0]), layout=layout)


def test_stack_shots_put_the_left_face_on_top_and_fall_back_without_a_pair():
    faces = _faces(lambda k: [RIGHT, LEFT])  # detector order does not matter
    shots = render.clip_shots(_clip(), FPS, faces, None, (1920, 1080), (1080, 1920))
    assert [(s.layout, s.boxes) for s in shots] == [("stack", (LEFT, RIGHT))]
    # a camera cut to a single close-up: that segment keeps a normal crop
    scenes = {"c01": {"cuts_us": [4_000_000]}}
    mixed = _faces(lambda k: [LEFT, RIGHT] if k < 16 else [LEFT])
    assert [s.layout for s in render.clip_shots(_clip(), FPS, mixed, scenes, (1920, 1080), (1080, 1920))] == ["stack", "crop"]
    # no segment shows the pair: the normal framing, as if no layout were set
    single = _faces(lambda k: [LEFT])
    assert render.clip_shots(_clip(), FPS, single, None, (1920, 1080), (1080, 1920)) == \
        render.clip_shots(_clip(layout=""), FPS, single, None, (1920, 1080), (1080, 1920))


def test_geometry_centres_each_crop_on_its_own_face():
    a, b = {"x": 0.33, "y": 0.3, "w": 0.1, "h": 0.2}, {"x": 0.57, "y": 0.3, "w": 0.1, "h": 0.2}  # close together: needs zoom
    shot = framing.Shot(0, (0.38, 0.4), a, "stack", boxes=(a, b))
    geo = framing.stack_geometry([shot], 1920, 1080, 1080, 1920)
    assert geo["half"] == 960 and 1.0 < geo["zoom"] <= framing.STACK_MAX_ZOOM
    (xa, ya), (xb, yb) = geo["crops"][0]
    sw, sh = geo["sw"], geo["sh"]
    for (x, y), box in (((xa, ya), a), ((xb, yb), b)):
        cx, cy = (box["x"] + box["w"] / 2) * sw, (box["y"] + box["h"] / 2) * sh
        assert abs((cx - x) - 540) <= 1  # face centred across the half
        assert abs((cy - y) - framing.STACK_FACE_Y * 960) <= 1  # face a little above the half's middle
    # the other face's centre is outside each window
    assert not xa <= (b["x"] + b["w"] / 2) * sw <= xa + 1080 and not xb <= (a["x"] + a["w"] / 2) * sw <= xb + 1080
    chain = render._geometry(_clip(), 1920, 1080, 1080, 1920, FPS, [shot], tag="0")
    assert "vstack" in chain and chain.count("crop=1080:960") == 2 and f"scale={sw}:{sh}" in chain and "zoompan" not in chain
    zoomed = _clip().model_copy(update={"scale": [Keyframe(f=0, v=1.3)]})
    assert "zoompan" not in render._geometry(zoomed, 1920, 1080, 1080, 1920, FPS, [shot], tag="0")  # a stack never zooms


def _two_colour_source(tmp_path, seconds=4):
    """1920×1080: the left half red, the right half blue (the 'two people'), with a tone."""
    src = tmp_path / "mezz" / "c01.mov"
    src.parent.mkdir(parents=True, exist_ok=True)
    tools.ffmpeg(["-y", "-f", "lavfi", "-i", f"color=c=red:s=960x1080:r=25:d={seconds}", "-f", "lavfi", "-i", f"color=c=blue:s=960x1080:r=25:d={seconds}",
                  "-f", "lavfi", "-i", f"sine=f=440:d={seconds}:r=48000", "-filter_complex", "[0:v][1:v]hstack[v]", "-map", "[v]", "-map", "2:a",
                  "-c:v", "prores_ks", "-profile:v", "2", "-c:a", "pcm_s16le", "-ac", "2", str(src)])
    return src


def _rgb(path, t, w, h):
    raw = tools.run([str(render.ffmpeg_path()), "-v", "error", "-ss", str(t), "-i", str(path), "-frames:v", "1",
                     "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]).stdout
    return np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 3).astype(float)


@pytest.mark.integration
def test_rendered_frame_shows_each_half_from_its_own_side(tmp_path):
    _two_colour_source(tmp_path)
    prov = Provenance(item="k0", words=[0, 0])
    tl = Timeline(fps="25/1", width=1080, height=1920, duration_f=100, assets={"c01": Asset(id="c01", kind=AssetKind.video, uri="mezz/c01.mov")},
                  video=[VideoClip(id="v_k0", asset="c01", at_f=0, dur_f=100, src_in_us=0, src_out_us=4_000_000, src=prov, layout="stack")],
                  audio=[AudioClip(id="a_k0", asset="c01", at_f=0, dur_f=100, role="voice", src=prov)])
    faces = {"c01": {"samples": [{"t_us": t, "faces": [LEFT, RIGHT]} for t in range(0, 4_000_000, 250_000)], "median_box": LEFT}}
    out = tmp_path / "base.mp4"
    meta = render.render_base(tl, tmp_path, out, faces=faces, finish_audio=False)
    assert meta["frames"] == 100 and meta["size"] == "1080x1920"
    f = _rgb(out, 2, 1080, 1920)
    top, bottom = f[40:900].reshape(-1, 3), f[1020:1880].reshape(-1, 3)
    red = lambda px: float(((px[:, 0] > 150) & (px[:, 2] < 100)).mean())  # noqa: E731
    blue = lambda px: float(((px[:, 2] > 150) & (px[:, 0] < 100)).mean())  # noqa: E731
    assert red(top) > 0.7 and blue(top) < 0.3  # the left person, mostly
    assert blue(bottom) > 0.7 and red(bottom) < 0.3  # the right person, mostly
    assert f[958:962].mean() < 40  # the divider on the seam


@pytest.mark.integration
def test_a_camera_cut_to_one_face_inside_a_stacked_clip_renders_its_normal_crop(tmp_path):
    _two_colour_source(tmp_path)
    prov = Provenance(item="k0", words=[0, 0])
    tl = Timeline(fps="25/1", width=1080, height=1920, duration_f=100, assets={"c01": Asset(id="c01", kind=AssetKind.video, uri="mezz/c01.mov")},
                  video=[VideoClip(id="v_k0", asset="c01", at_f=0, dur_f=100, src_in_us=0, src_out_us=4_000_000, src=prov, layout="stack")],
                  audio=[AudioClip(id="a_k0", asset="c01", at_f=0, dur_f=100, role="voice", src=prov)])
    faces = {"c01": {"samples": [{"t_us": t, "faces": [LEFT, RIGHT] if t < 2_000_000 else [RIGHT]} for t in range(0, 4_000_000, 250_000)],
                     "median_box": LEFT}}
    out = tmp_path / "base.mp4"
    assert render.render_base(tl, tmp_path, out, faces=faces, scenes={"c01": {"cuts_us": [2_000_000]}}, finish_audio=False)["frames"] == 100
    stacked, single = _rgb(out, 1, 1080, 1920), _rgb(out, 3, 1080, 1920)
    assert stacked[200:800, :, 0].mean() > 150 and stacked[1100:1700, :, 2].mean() > 150  # red over blue
    assert single[200:1700, :, 2].mean() > 150 and single[955:965].mean() > 40  # the guest's crop, whole frame, no divider


# ------------------------------------------------------------------ overlay


def _tl(layout="stack", dur_f=200) -> Timeline:
    prov = Provenance(item="k0", words=[0, 0])
    return Timeline(fps="25/1", width=1080, height=1920, duration_f=dur_f, assets={"c01": Asset(id="c01", kind=AssetKind.video, uri="mezz/c01.mov")},
                    video=[VideoClip(id="v_k0", asset="c01", at_f=0, dur_f=dur_f, src_in_us=0, src_out_us=dur_f * 40_000, src=prov, layout=layout)],
                    audio=[AudioClip(id="a_k0", asset="c01", at_f=0, dur_f=dur_f, role="voice", src=prov)])


def test_overlay_spans_carry_both_faces_and_the_seam(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "source_size", lambda p: (1920, 1080))
    faces = _faces(lambda k: [LEFT, RIGHT])
    spans = overlay.build_props(_tl(), tmp_path, faces)["faces"]
    assert len(spans) == 1
    s = spans[0]
    assert s["layout"] == "stack" and s["seam_y"] == 0.5 and s["box"] == s["boxes"][0]
    top, bottom = s["boxes"]
    assert 0 <= top["y"] and top["y"] + top["h"] <= 0.5 and 0.5 <= bottom["y"] and bottom["y"] + bottom["h"] <= 1  # each in its half
    for b in (top, bottom):
        assert b["x"] >= 0 and b["x"] + b["w"] <= 1
    # the face-cut gate passes both crops; a face pushed across the seam fails it
    from reel import qa

    assert qa.face_cut(_tl(), spans).ok
    bad = [{**s, "boxes": [{**top, "y": 0.42, "h": 0.2}, bottom]}]
    assert not qa.face_cut(_tl(), bad).ok
    # caption seam placement: only stack spans carry it; other spans keep their exact old shape (one fixed caption line)
    plain = overlay.build_props(_tl(layout=""), tmp_path, faces)["faces"]
    assert all(set(p) == {"start_f", "end_f", "box", "text"} for p in plain)


@pytest.mark.integration
@pytest.mark.skipif(not overlay.available(), reason="needs pinned ffmpeg + renderer/node_modules")
def test_overlay_caption_sits_on_the_seam_only_in_stack_spans(tmp_path):
    def page(i, f):
        return {"start_f": f, "end_f": f + 40, "words": [{"i": i, "text": "HELLO", "start_f": f, "end_f": f + 20, "emph": False},
                                                          {"i": i + 1, "text": "THERE", "start_f": f + 20, "end_f": f + 40, "emph": False}]}

    top, bottom = {"x": 0.3, "y": 0.13, "w": 0.4, "h": 0.2}, {"x": 0.3, "y": 0.63, "w": 0.4, "h": 0.2}
    props = {"fps": 25.0, "width": 1080, "height": 1920, "duration_f": 80, "titles": [], "flashes": [], "pips": [], "graphics": [],
             "captions": {"family": "bold_pop", "tokens": {}, "script": "latin", "timing": "word", "pages": [page(0, 0), page(2, 40)]},
             "faces": [{"start_f": 0, "end_f": 40, "box": top, "text": [], "layout": "stack", "boxes": [top, bottom], "seam_y": 0.5},
                       {"start_f": 40, "end_f": 80, "box": {"x": 0.35, "y": 0.2, "w": 0.3, "h": 0.25}, "text": []}],
             "safe": overlay.SAFE}
    mov = tmp_path / "ov.mov"
    overlay.render_overlay(props, mov)

    def centre(t):
        raw = tools.run([str(render.ffmpeg_path()), "-v", "error", "-ss", str(t), "-i", str(mov), "-frames:v", "1", "-f", "rawvideo",
                         "-pix_fmt", "rgba", "-"]).stdout
        ys = np.nonzero(np.frombuffer(raw, dtype=np.uint8).reshape(1920, 1080, 4)[..., 3] > 128)[0]
        return (ys.min() + ys.max()) / 2

    assert abs(centre(0.8) - 960) < 20  # on the seam
    assert abs(centre(2.4) - 0.64 * 1920) < 40  # the reel's one fixed line elsewhere


SEAM_FACES = [{"start_f": 0, "end_f": 80, "box": {"x": 0.3, "y": 0.13, "w": 0.4, "h": 0.15}, "text": [], "layout": "stack",
               "boxes": [{"x": 0.3, "y": 0.13, "w": 0.4, "h": 0.15}, {"x": 0.3, "y": 0.63, "w": 0.4, "h": 0.15}], "seam_y": 0.5}]


def _graphic(kind, position):
    return {"id": "g1", "kind": kind, "start_f": 0, "end_f": 80, "text": "Big idea" if kind == "keyword_card" else "{n}%", "emoji": "",
            "value": 42, "style": "", "position": position, "x": -1, "y": -1, "accent": "#FFD400", "uri": ""}


def test_qa_mirror_keeps_graphics_above_the_seam_captions():
    from reel import qa

    tl = _tl(dur_f=80)
    for kind in ("keyword_card", "counter"):
        g = type("G", (), _graphic(kind, "center"))
        stacked = qa._graphic_rects(g, tl, SEAM_FACES, overlay.SAFE)
        plain = qa._graphic_rects(g, tl, [{k: v for k, v in SEAM_FACES[0].items() if k not in ("layout", "boxes", "seam_y")}], overlay.SAFE)
        # the mask follows Graphics.tsx: the block is placed above the seam captions (the rect adds animation padding)
        assert stacked[0][1] < plain[0][1] and stacked[0][1] <= 0.5 * 1920 - qa.SEAM_CAPTION_CLEAR - 16 - 40


@pytest.mark.integration
@pytest.mark.skipif(not overlay.available(), reason="needs pinned ffmpeg + renderer/node_modules")
def test_graphics_on_a_split_screen_stay_above_the_seam_captions(tmp_path):
    base = {"fps": 25.0, "width": 1080, "height": 1920, "duration_f": 80, "titles": [], "flashes": [], "pips": [], "faces": SEAM_FACES,
            "safe": overlay.SAFE}
    words = [{"i": 0, "text": "HELLO", "start_f": 0, "end_f": 40, "emph": False}, {"i": 1, "text": "THERE", "start_f": 40, "end_f": 80, "emph": False}]
    caps = {"family": "bold_pop", "tokens": {}, "script": "latin", "timing": "word", "pages": [{"start_f": 0, "end_f": 80, "words": words}]}

    def rows(props, name):
        mov = tmp_path / f"{name}.mov"
        overlay.render_overlay(props, mov, frames=(40, 40))
        raw = tools.run([str(render.ffmpeg_path()), "-v", "error", "-i", str(mov), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgba", "-"]).stdout
        return np.nonzero(np.frombuffer(raw, dtype=np.uint8).reshape(1920, 1080, 4)[..., 3] > 64)[0]

    cap = rows({**base, "captions": caps, "graphics": []}, "cap")
    for kind in ("keyword_card", "counter"):
        gr = rows({**base, "captions": None, "graphics": [_graphic(kind, "center")]}, kind)
        assert gr.size and gr.max() < cap.min(), kind  # the graphic ends above the caption on the seam


def test_hook_title_avoids_both_faces_and_ends_above_the_seam_captions(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "source_size", lambda p: (1920, 1080))
    spans = overlay.build_props(_tl(), tmp_path, _faces(lambda k: [LEFT, RIGHT]))["faces"]
    W, H = 1080, 1920
    title = {"text": "Why your morning routine fails", "start_f": 0, "end_f": 60}
    lay = overlay.title_layout(title, spans, W, H)
    assert lay["face_overlap"] is False
    lines = -(-len(title["text"]) * lay["size"] * overlay.TITLE_CHAR_EM // (W - overlay.SAFE["left"] - overlay.SAFE["right"] - 60))
    h = lines * lay["size"] * 1.12 + 36
    for b in spans[0]["boxes"]:
        e0, e1 = (b["y"] + overlay.EYE_BAND[0] * b["h"]) * H, (b["y"] + overlay.EYE_BAND[1] * b["h"]) * H
        assert lay["top"] + h <= e0 or lay["top"] >= e1  # clear of both people's eyes
    assert lay["top"] + h <= spans[0]["seam_y"] * H - overlay.SEAM_CAPTION_CLEAR


# ------------------------------------------------------------------ variants


def _master_props(tmp_path, monkeypatch):
    monkeypatch.setattr(render, "source_size", lambda p: (1920, 1080))
    return overlay.build_props(_tl(), tmp_path, _faces(lambda k: [LEFT, RIGHT]))


@pytest.mark.parametrize("name", ["feed_4x5", "square"])
def test_variants_keep_the_stack_and_each_face_in_its_half(tmp_path, monkeypatch, name):
    props = _master_props(tmp_path, monkeypatch)
    w, h = variants.PROFILES[name]["size"]
    wins = variants.stack_windows(props, 1920, h)
    assert len(wins) == 1 and wins[0]["ht"] + wins[0]["hb"] == h
    vp = json.loads(json.dumps(props))
    variants.shift_props(vp, 1920, h, variants.crop_y(props, 1920, h), wins)
    s = vp["faces"][0]
    seam = s["seam_y"]
    assert seam == pytest.approx(wins[0]["ht"] / h, abs=1e-3)
    top, bottom = s["boxes"]
    assert 0 <= top["y"] and top["y"] + top["h"] <= seam and seam <= bottom["y"] and bottom["y"] + bottom["h"] <= 1
    assert s["box"] == top
    args = variants._variant_vf(w, h, 0, wins)
    assert "-filter_complex" in args and "vstack" in args[args.index("-filter_complex") + 1]
    assert variants._variant_vf(w, h, 100, []) == ["-vf", f"crop={w}:{h}:0:100"]  # no stack: the old single crop


@pytest.mark.integration
def test_variant_crop_restacks_the_halves(tmp_path, monkeypatch):
    props = _master_props(tmp_path, monkeypatch)
    master = tmp_path / "master.mov"  # a stacked master: red top half, blue bottom half
    tools.ffmpeg(["-y", "-f", "lavfi", "-i", "color=c=red:s=1080x960:r=25:d=1", "-f", "lavfi", "-i", "color=c=blue:s=1080x960:r=25:d=1",
                  "-filter_complex", "[0:v][1:v]vstack[v]", "-map", "[v]", "-c:v", "prores_ks", "-profile:v", "2", str(master)])
    props["faces"][0]["end_f"] = 25
    w, h = variants.PROFILES["square"]["size"]
    out = tmp_path / "sq.mov"
    tools.ffmpeg(["-y", "-i", str(master), *variants._variant_vf(w, h, 400, variants.stack_windows(props, 1920, h)), "-c:v", "prores_ks", str(out)])
    f = _rgb(out, 0.5, w, h)
    assert f[20:520, :, 0].mean() > 200 and f[20:520, :, 2].mean() < 60  # top half: the top face's half
    assert f[560:1060, :, 2].mean() > 200 and f[560:1060, :, 0].mean() < 60  # bottom half: the bottom face's half


# ------------------------------------------------------------------ schema, compile, partial re-render


def test_schema_round_trip_with_and_without_layouts():
    from reel import decide

    old = _finish().model_dump(mode="json")
    old.pop("layouts")
    assert FinishPlan.model_validate(old).layouts == []  # plans written before the field existed
    fin = _finish(layouts=_stack())
    assert FinishPlan.model_validate_json(fin.model_dump_json()) == fin
    sch = decide.schema(FinishPlan)
    assert "layouts" in sch["required"] and sch["$defs"]["Layout"]["required"] == ["item", "layout", "reason"]
    v = _clip()
    assert VideoClip.model_validate_json(v.model_dump_json()).layout == "stack" and _clip(layout="").layout == ""


def test_story_edits_carry_the_layout():
    from reel import story_edit

    fin = _finish(layouts=_stack())
    _s, dropped, _m = story_edit.reorder(_story(), fin, ["k01"])
    assert dropped.layouts == []  # its line is gone
    _s, kept, _m = story_edit.reorder(_story(), fin, ["k02", "k01"])
    assert kept.layouts == fin.layouts
    s2, cut, _m = story_edit.cut_words(_story(), fin, "k02", [[7, 8]], _words())
    assert [lay.item for lay in cut.layouts] == [it.id for it in s2.items if it.id.startswith("k02")] and len(cut.layouts) == 2


def test_compile_marks_every_shot_of_the_item_and_never_zooms_it():
    clips = {"c01": ClipInfo("c01", "mezz/c01.mov", 10_000_000)}
    plain = compile_timeline(_story(), _finish(), _words(), clips, FPS, assets.load())
    tl = compile_timeline(_story(), _finish(layouts=_stack()), _words(), clips, FPS, assets.load())
    k02 = [c for c in tl.video if c.src.item == "k02"]
    assert len(k02) == 2 and all(c.layout == "stack" and not c.scale for c in k02)  # the jump cut's zoom is skipped
    assert any(c.scale for c in plain.video if c.src.item == "k02")  # … which the plain reel has
    assert all(c.layout == "" for c in tl.video if c.src.item == "k01")


def test_a_layout_change_is_a_picture_change(tmp_path):
    from reel import rediff
    from reel.evalh.revisions import _video_changes
    from reel.runner import StageContext
    from reel.stages import edit
    from reel.workspace import Workspace, atomic_write_json

    clips = {"c01": ClipInfo("c01", "mezz/c01.mov", 10_000_000)}
    a = compile_timeline(_story(), _finish(), _words(), clips, FPS, assets.load())
    b = compile_timeline(_story(), _finish(layouts=_stack()), _words(), clips, FPS, assets.load())
    assert part(a, FFMPEG_FIELDS) != part(b, FFMPEG_FIELDS)  # the base picture re-renders (never the audio-only path)
    k02 = [c for c in b.video if c.src.item == "k02"]
    assert _video_changes(a, b) == [(k02[0].at_f, k02[-1].at_f + k02[-1].dur_f)]  # exactly the stacked item's frames
    ws = Workspace.create(tmp_path / "ws")
    ctx = StageContext(ws=ws, options={})
    hashes = []
    for tl in (a, b):
        atomic_write_json(ws.path("timeline", "timeline.json"), tl.model_dump(mode="json"))
        hashes.append(edit._overlay_hash(ctx))
    assert hashes[0] != hashes[1]  # the overlay re-renders too: face spans and the caption line move
    old = {"duration_f": 100, "faces": [{"start_f": 0, "end_f": 100, "box": LEFT, "text": []}], "captions": {}}
    new = {**old, "faces": [{**old["faces"][0], "layout": "stack", "boxes": [LEFT, RIGHT], "seam_y": 0.5}]}
    assert rediff.changed_ranges(old, new) is None  # face spans are global to the overlay (the reel-wide caption line)
