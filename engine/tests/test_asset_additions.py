"""useAnimations pack, recolouring dark icons, the Editor's Lottie menu and `reel add-asset` (roadmap G1.8)."""

from __future__ import annotations

import json

import numpy as np
import pytest

from reel import assets, library, licences, lottie


def _anim(colour):
    shape = {"ty": "gr", "it": [{"ty": "st", "c": {"a": 0, "k": [*colour, 1]}}, {"ty": "fl", "c": {"a": 0, "k": [0.5, 0.5, 0.5, 1]}}]}
    return {"v": "5.6", "fr": 30, "ip": 0, "op": 30, "w": 32, "h": 32, "layers": [{"ty": 4, "shapes": [shape]}]}


def _colours(data) -> list[list[float]]:
    out = []

    def walk(n):
        if isinstance(n, dict):
            if n.get("ty") in ("st", "fl"):
                out.append([round(x, 3) for x in n["c"]["k"][:3]])
            for v in n.values():
                walk(v)
        elif isinstance(n, list):
            for v in n:
                walk(v)

    walk(data["layers"])
    return out


def test_dark_icons_recolour_to_the_accent_or_white(tmp_path):
    f = tmp_path / "icon.json"
    f.write_text(json.dumps(_anim([0, 0, 0])))
    meta = {"file": str(f), "recolour": True, "recolour_from": "#000000"}
    assert _colours(lottie.load_for_render(meta, "#FF0066")) == [[1.0, 0.0, 0.4], [0.5, 0.5, 0.5]]  # only the drawing colour
    assert _colours(lottie.load_for_render(meta, None))[0] == [1.0, 1.0, 1.0]  # never black on video
    white = tmp_path / "w.json"
    white.write_text(json.dumps(_anim([1, 1, 1])))
    assert _colours(lottie.load_for_render({"file": str(white), "recolour": True}, None))[0] == [1.0, 1.0, 1.0]


def test_vendored_pack_is_indexed_safe_licensed_and_hashed():
    raw = json.loads((assets.ASSETS_DIR / "lottie" / "index.json").read_text())["animations"]
    ua = [e for e in raw if e["source"] == "useAnimations"]
    assert len(ua) == 298  # 300 in the pack; error.json and twitter.json use expressions and were refused
    reg = licences.load_registry()
    for e in ua:
        f = assets.ASSETS_DIR / e["file"]
        assert e["licence_id"] == "mit" and len(e["sha256"]) == 64 and e["recolour_from"] == "#000000"
        assert lottie.problems(json.loads(f.read_text())) == []
    assert reg.notice(ua[0]) == "useanimations-LICENSE.txt"
    marks = {e["name"] for e in ua if e.get("trademark")}
    assert {"instagram", "youtube", "facebook", "linkedin"} <= marks and len(marks) == 21


def test_menu_offers_our_pack_plus_matching_icons_and_never_logos():
    lib = assets.load().lottie
    m = lottie.menu(lib, "Follow for more. Like and share this video, then check the link in the bell icon. Instagram and YouTube.")
    own = [i for i, a in lib.items() if a["source"] == "reel procedural"]
    assert set(own) <= set(m) and len(m) <= len(own) + 14
    names = {lib[i]["name"] for i in m}
    assert not any(lib[i].get("trademark") for i in m)
    assert {"notification", "like", "share"} & names or any("bell" in lib[i].get("tags", []) for i in m)
    assert lottie.menu(lib, "") == {i: lib[i] for i in own}  # nothing matches: only our pack


def _wav(path, seconds=0.3):
    import soundfile as sf

    y = np.zeros(int(48000 * seconds), dtype=np.float32)
    y[2000:2400] = 0.8
    sf.write(str(path), y, 48000)
    return path


def test_add_asset_needs_a_registered_unblocked_licence_and_attribution(tmp_path):
    root = tmp_path / "assets"
    (root / "sfx").mkdir(parents=True)
    src = _wav(tmp_path / "click_soft.wav")
    e = library.add_file(src, kind="sfx", licence_id="cc0-1.0", source="Freesound", source_url="https://freesound.org/s/1/", root=root)
    assert e["category"] == "click" and e["licence_id"] == "cc0-1.0" and e["source_url"].startswith("https://freesound")
    assert (root / e["file"]).is_file() and len(e["sha256"]) == 64 and e["downloaded_at"]
    saved = json.loads((root / "sfx" / "sfx_index.json").read_text())["sfx"]
    assert [x["id"] for x in saved] == [e["id"]]
    for kw, msg in ((dict(licence_id="nope"), "not in"), (dict(licence_id="sonniss-gdc-2.0"), "blocked"),
                    (dict(licence_id="cc-by-4.0"), "attribution")):
        with pytest.raises(ValueError, match=msg):
            library.add_file(src, kind="sfx", source="X", root=root, **kw)
    with pytest.raises(ValueError, match="category"):
        library.add_file(_wav(tmp_path / "mystery.wav"), kind="sfx", licence_id="cc0-1.0", source="X", root=root)


def test_add_picked_files_take_the_site_licence_and_folder_category(tmp_path):
    import subprocess

    from reel import config

    root = tmp_path / "assets"
    (root / "sfx").mkdir(parents=True)
    picked = tmp_path / "reel-sfx"
    (picked / "pixabay" / "riser").mkdir(parents=True)
    (picked / "mixkit" / "whoosh").mkdir(parents=True)
    (picked / "mixkit" / "nonsense").mkdir(parents=True)
    (picked / "freesound" / "hit").mkdir(parents=True)
    _wav(picked / "mixkit" / "whoosh" / "mixkit-fast-whoosh-1234.wav")
    subprocess.run([str(config.ffmpeg_path()), "-v", "error", "-f", "lavfi", "-i", "sine=f=440:d=0.5", str(picked / "pixabay" / "riser" / "rise-161928.mp3")], check=True)
    _wav(picked / "pixabay" / "riser" / "too-long.wav", seconds=7)
    res = library.add_picked(picked, root=root)
    by_src = {e["source"]: e for e in res["added"]}
    assert set(by_src) == {"Pixabay", "Mixkit"} and len(res["added"]) == 2
    assert by_src["Mixkit"]["licence_id"] == "mixkit-sfx-free" and by_src["Mixkit"]["category"] == "whoosh"
    assert by_src["Pixabay"]["licence_id"] == "pixabay-content" and by_src["Pixabay"]["category"] == "riser"
    assert by_src["Pixabay"]["original_file"] == "rise-161928.mp3" and by_src["Pixabay"]["file"].endswith(".wav")
    assert 450 <= by_src["Pixabay"]["duration_ms"] <= 560
    why = " ".join(w for _, w in res["skipped"])
    assert "unknown site" in why and "unknown category" in why and "longer than" in why
    assert len(library.add_picked(picked, root=root)["added"]) == 2  # re-running: same ids, nothing duplicated
    assert len(json.loads((root / "sfx" / "sfx_index.json").read_text())["sfx"]) == 2
    reg = licences.load_registry()
    assert not reg.licences["mixkit-sfx-free"].deliver_source_files and not reg.licences["mixkit-sfx-free"].ml_indexing_ok


def test_pack_category_skips_beds_and_reads_names_then_folders():
    from pathlib import Path as P

    assert library.pack_category(P("Pack/Loops/Vatra_Loop_21.wav"))[0] is None
    assert library.pack_category(P("Pack/Atmos/Generdyn - ATMOS 01.wav"))[0] is None
    assert library.pack_category(P("Pack/SFX/Braam_NoImpact_Flatline.wav"))[0] == "boom"  # braam wins over "impact"
    assert library.pack_category(P("Pack/SFX/Riser_Short_02.wav"))[0] == "riser"
    assert library.pack_category(P("Pack/SFX/Transition - Flyby 03.wav"))[0] == "whoosh"
    assert library.pack_category(P("Pack/SFX/Accent_01.wav"))[0] == "hit"
    assert library.pack_category(P("Pack/Hits/Generdyn - HITS - 01.wav"))[0] == "hit"  # the pack's folder
    assert library.pack_category(P("Pack/GUI/Generdyn - GUI - 01.wav"))[0] is None


def test_fit_sfx_keeps_a_risers_build_and_a_hits_start(tmp_path):
    import soundfile as sf

    rate = 48000
    ramp = np.linspace(0.01, 0.9, rate * 12, dtype=np.float32)  # a 12 s riser peaking at its end
    sf.write(str(tmp_path / "riser.wav"), ramp, rate)
    assert abs(library.fit_sfx(tmp_path / "riser.wav", tmp_path / "r.wav", "riser") - library.RISER_KEEP_S) < 0.35
    kept, _ = sf.read(str(tmp_path / "r.wav"))
    assert np.abs(kept).max() > 0.8  # the loud end survived, not the quiet start
    hit = np.zeros(rate * 9, dtype=np.float32)
    hit[: rate * 8] = np.linspace(0.9, 0.02, rate * 8)  # a hit with an 8 s tail
    sf.write(str(tmp_path / "hit.wav"), hit, rate)
    assert library.fit_sfx(tmp_path / "hit.wav", tmp_path / "h.wav", "hit") <= library.SFX_MAX_S + 0.01
    start, _ = sf.read(str(tmp_path / "h.wav"))
    assert np.abs(start[:100]).max() > 0.8 and abs(start[-1]) < 1e-3  # starts on the hit, fades out


def test_add_pack_imports_cut_effects_once_and_ignores_unsafe_paths(tmp_path):
    import zipfile

    root = tmp_path / "assets"
    (root / "sfx").mkdir(parents=True)
    hit = _wav(tmp_path / "hit.wav")
    archive = tmp_path / "pack.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.write(hit, "Pack/SFX/Impact_01.wav")
        z.write(hit, "Pack/SFX/Impact_01_copy_hit.wav")  # same bytes: added once
        z.write(hit, "Pack/Loops/Loop_01.wav")
        z.write(hit, "__MACOSX/Pack/SFX/._Impact_01.wav")
        z.writestr("../evil_hit.wav", hit.read_bytes())
    dry = library.add_pack(archive, source="99Sounds", licence_id="99sounds-free", pack="Test", root=root, dry_run=True)
    assert dry["added"] == [] and not (root / "sfx" / "sfx_index.json").exists()
    res = library.add_pack(archive, source="99Sounds", licence_id="99sounds-free", pack="Test", root=root)
    assert len(res["added"]) == 1 and res["added"][0]["category"] == "hit" and res["added"][0]["licence_id"] == "99sounds-free"
    assert res["added"][0]["pack"] == "Test" and res["added"][0]["pack_file"] == "Pack/SFX/Impact_01.wav"
    assert any("duplicate" in w for _, w in res["skipped"]) and any("loop" in w for _, w in res["skipped"])
    assert not (tmp_path / "evil_hit.wav").exists()
    assert not licences.load_registry().licences["99sounds-free"].deliver_source_files


def test_add_asset_lottie_runs_the_safety_checks(tmp_path):
    root = tmp_path / "assets"
    (root / "lottie").mkdir(parents=True)
    good = tmp_path / "check.json"
    good.write_text(json.dumps(_anim([1, 1, 1])))
    e = library.add_file(good, kind="lottie", licence_id="mit", source="SomePack", root=root)
    assert e["licence_id"] == "mit" and (root / "lottie" / "index.json").exists()
    evil = tmp_path / "evil.json"
    evil.write_text(json.dumps({**_anim([1, 1, 1]), "layers": [{"ks": {"x": "eval(1)"}}]}))
    with pytest.raises(ValueError, match="expressions"):
        library.add_file(evil, kind="lottie", licence_id="mit", source="SomePack", root=root)
