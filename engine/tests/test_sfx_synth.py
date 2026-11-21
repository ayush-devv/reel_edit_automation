"""Mood-tagged synthesised SFX (reel.sfx_synth): names → categories, determinism, timing and level per role,
index entries the licence gate accepts, and the Editor's finish context showing mood/role tags."""

import json
from collections import defaultdict
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from reel import assets, decide, fetch_assets, library, licences, sfx_synth
from reel.schemas.timeline import Asset, AssetKind, AudioClip, Timeline
from reel.workspace import Workspace, atomic_write_json

from test_plan_compile import WORDS, _story

SOUNDS = sfx_synth.sounds()


@pytest.fixture(scope="module")
def pack(tmp_path_factory):
    root = tmp_path_factory.mktemp("assets")
    return root, fetch_assets.fetch_synth(root)


def _mono(root: Path, e: dict) -> tuple[np.ndarray, int]:
    y, rate = sf.read(str(root / e["file"]), always_2d=True)
    return y.mean(axis=1), rate


def _active_rms_db(y: np.ndarray) -> float:
    """RMS over the part of the sound within 30 dB of its peak (short one-shots have no integrated LUFS)."""
    on = np.flatnonzero(np.abs(y) > np.abs(y).max() * 10 ** (-30 / 20))
    return float(20 * np.log10(np.sqrt(np.mean(y[on[0]: on[-1] + 1] ** 2))))


def _centroid(y: np.ndarray, rate: int) -> float:
    p = np.abs(np.fft.rfft(y)) ** 2
    return float((p * np.fft.rfftfreq(y.size, 1 / rate)).sum() / p.sum())


# ------------------------------------------------------------------ the palettes (no audio)


def test_every_mood_has_every_role_with_variants_and_names_file_into_the_right_category():
    assert len({s.rel for s in SOUNDS}) == len(SOUNDS) and len({s.seed for s in SOUNDS}) == len(SOUNDS)
    by = defaultdict(list)
    for s in SOUNDS:
        by[(s.mood, s.role)].append(s)
        assert library.sfx_category(Path(s.rel)) == sfx_synth.ROLE_CATEGORY[s.role], s.rel  # folder + stem, first match wins
    assert set(sfx_synth.MOODS) >= {"reflective", "energetic"}
    for mood in sfx_synth.MOODS:
        for role in sfx_synth.ROLES:
            got = by[(mood, role)]
            if role == "note":
                hz = [s.pitch[1] for s in got]
                assert 3 <= len(got) <= 6 and hz == sorted(hz) and len(set(hz)) == len(hz), mood  # a small rising set
            else:
                assert 2 <= len(got) <= 3, (mood, role)


def test_render_is_deterministic_and_independent_of_order(tmp_path):
    full = sfx_synth.render_all(tmp_path / "a")
    pick = ["energetic/riser_rise_mid.wav", "reflective/pop_note_b5.wav", "energetic/ding_sparkle_bright.wav", "reflective/whoosh_whoosh_airy.wav"]
    alone = sfx_synth.render_all(tmp_path / "b", only=pick)
    assert len(full) == len(SOUNDS) and len(alone) == len(pick)
    for p in alone:
        assert p.read_bytes() == (tmp_path / "a" / p.relative_to(tmp_path / "b")).read_bytes(), p.name
    again = sfx_synth.render_all(tmp_path / "a")  # a full re-run rewrites the same bytes and keeps every file
    assert sorted(again) == sorted(full)
    stale = tmp_path / "a" / "reflective" / "old_sound.wav"
    stale.write_bytes(b"x")
    sfx_synth.render_all(tmp_path / "a")
    assert not stale.exists()


# ------------------------------------------------------------------ the rendered pack


def test_format_duration_and_peak_timing_per_role(pack):
    root, entries = pack
    assert len(entries) == len(SOUNDS)
    for e in entries:
        info = sf.info(str(root / e["file"]))
        assert info.samplerate == 48000 and info.channels == 2 and info.subtype == "PCM_24"
        y, _ = sf.read(str(root / e["file"]), always_2d=True)
        assert abs(20 * np.log10(np.abs(y).max()) - (-1.0)) < 0.05, e["name"]  # the stereo peak (peak_dbfs is of the mono mix)
        assert 30 <= e["duration_ms"] <= 2500, e["name"]
        frac = e["peak_ms"] / e["duration_ms"]
        role = e["role"]
        if role == "rise":
            assert frac > 0.9, e["name"]  # builds into the payoff: aligned by its end
        elif role in ("land", "tick", "note"):
            assert e["peak_ms"] <= 40, e["name"]  # the hit is at the start
        elif role in ("turn", "sparkle"):
            assert e["peak_ms"] <= 60, e["name"]
        elif role in ("whoosh", "scratch"):
            assert 0.15 <= frac <= 0.8, e["name"]  # swells through the middle


# active-part RMS (dBFS) bands per role, files peak-normalised to −1 dBFS
RMS_BANDS = {"land": (-16, -4), "scratch": (-20, -12), "tick": (-18, -9), "note": (-16, -9), "whoosh": (-21, -12),
             "turn": (-15, -5), "rise": (-23, -11), "sparkle": (-22, -13)}


def test_level_within_a_band_per_role_and_energetic_is_heavier_and_brighter(pack):
    root, entries = pack
    rms, cen = defaultdict(list), defaultdict(list)
    for e in entries:
        y, rate = _mono(root, e)
        r = _active_rms_db(y)
        lo, hi = RMS_BANDS[e["role"]]
        assert lo <= r <= hi, (e["name"], e["mood"], round(r, 1))
        rms[(e["mood"], e["role"])].append(r)
        cen[(e["mood"], e["role"])].append(_centroid(y, rate) / (e.get("pitch_hz") or 1))  # notes: overtones above their pitch
    for role in ("land", "turn", "rise"):  # more weight
        assert np.mean(rms[("energetic", role)]) > np.mean(rms[("reflective", role)]) + 2, role
    for role in ("scratch", "tick", "note", "whoosh", "sparkle"):  # brighter
        assert np.mean(cen[("energetic", role)]) > np.mean(cen[("reflective", role)]), role


def test_index_entries_are_valid_tagged_and_pass_the_licence_gate(pack):
    root, entries = pack
    path = library.write_index("sfx", entries, replace=True, root=root)
    data = json.loads(path.read_text())["sfx"]
    reg = licences.load_registry()
    use = licences.UseContext(client="Acme", project="p1")
    for e in data:
        assert e["file"].startswith("sfx/synth/") and e["id"] == library._id(e["category"], e["file"])
        assert e["source"] == sfx_synth.SOURCE and e["license"] == "owned" and e["licence_id"] == "owned" and e["attribution"] == ""
        assert f"mood:{e['mood']}" in e["tags"] and f"role:{e['role']}" in e["tags"] and len(e["sha256"]) == 64
        assert ("pitch" in e) == (e["role"] == "note")
        assert licences.refusals(e["id"], e, reg, use, subs={}, ledger={}) == []
    assert reg.resolve({"source": sfx_synth.SOURCE}).id == "owned"
    idx = assets.load(root)
    assert len(idx.sfx) == len(entries)  # relative paths resolve under the root
    land = next(e for e in idx.sfx.values() if e["role"] == "land")
    tl = Timeline(fps="25/1", width=1080, height=1920, duration_f=50,
                  assets={land["id"]: Asset(id=land["id"], kind=AssetKind.sfx, uri=land["file"], license="owned")},
                  video=[], audio=[AudioClip(id="sfx1", asset=land["id"], at_f=5, dur_f=5, role="sfx")])
    res = licences.gate(tl, idx, use, reg)
    assert res.ok and [i["licence_id"] for i in res.items] == ["owned"]


def test_committed_index_matches_the_generator(pack):
    """assets/sfx/sfx_index.json carries this pack: regenerate it with `reel assets synth` when a recipe changes."""
    _root, entries = pack
    committed = {e["id"]: e for e in json.loads((assets.ASSETS_DIR / "sfx" / "sfx_index.json").read_text())["sfx"]
                 if e.get("source") == sfx_synth.SOURCE}
    volatile = ("fetched", "sha256", "generator", "licence_id")  # dates, and bytes that may differ on another numpy build
    assert {e["id"]: {k: v for k, v in e.items() if k not in volatile} for e in entries} == \
           {k: {f: v for f, v in e.items() if f not in volatile} for k, e in committed.items()}


# ------------------------------------------------------------------ the Editor sees moods and roles


def test_finish_context_shows_mood_and_role_tags(tmp_path):
    ws = Workspace.create(tmp_path / "proj")
    atomic_write_json(ws.path("source", "manifest.json"), {"project_fps": "30/1", "clips": [
        {"id": "c01", "probe": {"duration_s": 10.0}}, {"id": "c02", "probe": {"duration_s": 10.0}}]})
    atomic_write_json(ws.path("perception", "words.json"), WORDS.model_dump(mode="json"))
    inp = decide.load_inputs(ws)
    # the whole committed library (every source, files or not), so the synth pack competes for menu slots as in real use
    inp.idx.sfx = {e["id"]: e for e in json.loads((assets.ASSETS_DIR / "sfx" / "sfx_index.json").read_text())["sfx"]}
    inp.idx.refused = {}
    ctx = decide.finish_pack(inp, _story())
    assert "SFX library" in ctx and "Sound palettes by mood" in ctx
    for mood in ("reflective", "energetic"):
        line = next(ln for ln in ctx.splitlines() if ln.startswith(f"- **{mood}**:"))
        for role in sfx_synth.ROLES:
            assert f"; {role} `" in f"; {line.split(':', 1)[1].strip()}", (mood, role)
    pal = library.sfx_palettes(inp.idx.sfx)
    notes = [e["pitch_hz"] for e in pal["reflective"]["note"]]
    assert notes == sorted(notes)  # listed in rising order
    tagged = [ln for ln in ctx.splitlines() if ln.startswith("- **") and "mood:" in ln and "role:" in ln]
    assert tagged  # the category menu carries the tags too
