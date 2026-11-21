"""Local asset libraries (build step 7): index an SFX folder and a music folder (ADR-0022). Files
stay where the owner keeps them; the index stores their path (relative to assets/ for files fetched
into it by `reel assets fetch`, so the committed index works in any checkout; absolute otherwise),
measured timing (SFX peak, music beats) and the licence of each source.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

import numpy as np

from reel import assets as assets_mod
from reel.workspace import atomic_write_json

SKIPPED: list[tuple[str, str]] = []  # (file, reason) of files the last index calls could not read

AUDIO_EXT = {".wav", ".aif", ".aiff", ".flac"}
MUSIC_EXT = AUDIO_EXT | {".mp3", ".m4a"}

# first match wins; matched against "folder file" lower-cased, camelCase split ("impactPunch" → "impact punch")
SFX_CATEGORIES: list[tuple[str, tuple[str, ...]]] = [
    ("riser", ("riser", "uplifter", "rise", "build up", "buildup", "swell", "sweep up")),
    ("whoosh", ("whoosh", "woosh", "swoosh", "swish", "pass by", "passby", "fly by", "flyby")),
    ("swipe", ("swipe", "slide", "page turn")),
    ("boom", ("boom", "sub drop", "subdrop", "bass drop", "downer")),
    ("hit", ("hit", "impact", "punch", "slam", "thud", "stinger", "smash")),
    ("glitch", ("glitch", "digital", "data", "error", "static", "zap")),
    ("pop", ("pop", "bubble", "pluck", "blip", "drop")),
    ("camera", ("shutter", "camera", "photo")),
    ("click", ("click", "tick", "tap", "button", "ui ", "interface", "switch", "toggle", "select", "mouse")),
    ("cash", ("cash", "coin", "register", "money", "kaching", "ka-ching")),
    ("ding", ("ding", "chime", "bell", "notification", "ping", "success", "confirmation", "bong", "two tone", "three tone")),
    ("typing", ("typing", "keyboard", "typewriter")),
]
SFX_MAX_S = 6.0
# typical length per category in short-form edits (craft playbook: whoosh ≈ transition, riser into a reveal)
TYPICAL_MS = {"riser": 2500, "whoosh": 700, "swipe": 400, "boom": 1500, "hit": 700, "glitch": 500, "pop": 200,
              "click": 120, "ding": 800, "cash": 900, "camera": 400, "typing": 1500,  # longer files are ambiences/music beds, not edit SFX
              # Indian cues (generated, filed by explicit category — never by file-name keywords, so a re-index can't move pack files)
              "whistle": 2000, "horn": 900, "crowd": 2000, "drum": 600}
# Categories that only ever hold real (or adopted generated) recordings: no procedural fallback is synthesised for them
RECORDING_ONLY = frozenset({"whistle", "horn", "crowd", "drum"})


def _id(prefix: str, path: Path | str) -> str:
    return f"{prefix}_{hashlib.sha1(str(path).encode()).hexdigest()[:8]}"


def _stored_path(f: Path, rel_to: Path | None) -> str:
    """Path written to the index: relative (posix) under `rel_to` — portable across checkouts — else absolute."""
    f = f.resolve()
    if rel_to is not None and f.is_relative_to(rel_to.resolve()):
        return f.relative_to(rel_to.resolve()).as_posix()
    return str(f)


def sfx_category(path: Path) -> str | None:
    raw = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", f"{path.parent.name} {path.stem}")
    key = raw.lower().replace("_", " ").replace("-", " ")
    for cat, words in SFX_CATEGORIES:
        if any(re.search(rf"\b{re.escape(w.strip())}", key) for w in words):
            return cat
    return None


def _mono(path: Path) -> tuple[np.ndarray, int]:
    import soundfile as sf

    data, rate = sf.read(str(path), dtype="float32", always_2d=True)
    return data.mean(axis=1), rate


def peak_ms(y: np.ndarray, rate: int, win_ms: int = 10) -> int:
    """Start of the loudest 10 ms window — the frame an SFX is aligned to (hit, pop, whoosh centre)."""
    n = max(1, int(rate * win_ms / 1000))
    usable = y[: (y.size // n) * n].reshape(-1, n) if y.size >= n else y.reshape(1, -1)
    return int(np.argmax(np.sqrt((usable.astype(np.float64) ** 2).mean(axis=1))) * win_ms)


def _peak_db(y: np.ndarray) -> float:
    return round(20 * np.log10(max(float(np.abs(y).max()) if y.size else 0.0, 1e-9)), 1)


def index_sfx(folder: Path, *, source: str, license_: str, rel_to: Path | None = None) -> list[dict]:
    check_licence(license_)
    out = []
    for f in sorted(p for p in folder.rglob("*") if p.suffix.lower() in AUDIO_EXT and not p.name.startswith(".")):
        cat = sfx_category(f.relative_to(folder))
        if cat is None:
            continue
        try:
            y, rate = _mono(f)
        except Exception as exc:  # noqa: BLE001 — unreadable files are skipped, not fatal (and reported)
            SKIPPED.append((str(f), f"{type(exc).__name__}: {str(exc).splitlines()[0][:120] if str(exc) else ''}"))
            continue
        dur = y.size / rate
        if dur <= 0.02 or dur > SFX_MAX_S:
            continue
        stored = _stored_path(f, rel_to)
        out.append({"id": _id(cat, stored if rel_to is not None else f), "file": stored, "name": f.stem, "category": cat,
                    "duration_ms": int(round(dur * 1000)), "peak_ms": peak_ms(y, rate), "peak_dbfs": _peak_db(y),
                    "source": source, "license": license_})
    return out


def beats(y: np.ndarray, rate: int) -> tuple[float, list[int], list[int]]:
    """(bpm, beat times ms, downbeat times ms): Beat This! when installed (real downbeats), else librosa."""
    from reel import music_structure

    bpm, beat_ms, down_ms, _tracker = music_structure.beats(y, rate)
    return bpm, beat_ms, down_ms


def librosa_beats(y: np.ndarray, rate: int) -> tuple[float, list[int], list[int]]:
    """(bpm, beat times ms, downbeat times ms). Downbeats: every 4th beat, phase with the strongest onsets."""
    import librosa

    tempo, frames = librosa.beat.beat_track(y=y, sr=rate, units="frames")
    onset = librosa.onset.onset_strength(y=y, sr=rate)
    times = librosa.frames_to_time(frames, sr=rate)
    beat_ms = [int(round(t * 1000)) for t in times]
    if len(frames) >= 4:
        strength = [float(np.sum(onset[frames[k::4][frames[k::4] < onset.size]])) for k in range(4)]
        phase = int(np.argmax(strength))
    else:
        phase = 0
    return round(float(np.atleast_1d(tempo)[0]), 1), beat_ms, beat_ms[phase::4]


def index_music(folder: Path, *, source: str, license_: str, rel_to: Path | None = None) -> list[dict]:
    import librosa

    check_licence(license_)
    out = []
    for f in sorted(p for p in folder.rglob("*") if p.suffix.lower() in MUSIC_EXT and not p.name.startswith(".")):
        try:
            y, rate = librosa.load(str(f), sr=22050, mono=True)
        except Exception as exc:  # noqa: BLE001 — skipped and reported
            SKIPPED.append((str(f), f"{type(exc).__name__}: {str(exc).splitlines()[0][:120] if str(exc) else ''}"))
            continue
        from reel import music_structure

        bpm, beat_ms, down_ms, tracker = music_structure.beats(y, rate)
        drop = music_structure.find_drop(y, rate, down_ms) or {}
        side = f.with_suffix(".json")
        meta = json.loads(side.read_text()) if side.exists() else {}
        if FORBIDDEN_LICENCE.search(str(meta.get("license", ""))):
            continue  # a per-track sidecar may not smuggle in a ShareAlike / NonCommercial track
        stored = _stored_path(f, rel_to)
        out.append({"id": _id("music", stored if rel_to is not None else f), "file": stored, "title": meta.get("title", f.stem),
                    "duration_ms": int(round(y.size / rate * 1000)), "bpm": bpm, "beats_ms": beat_ms, "downbeats_ms": down_ms,
                    "beats_by": tracker, **drop,
                    "mood": meta.get("mood") or f.parent.name.replace("_", " "), "energy": meta.get("energy"),
                    "source": meta.get("source", source), "license": meta.get("license", license_)})
    return out


def add_file(path: Path, *, kind: str, licence_id: str, source: str, source_url: str = "", attribution: str = "", credit: str = "",
             category: str | None = None, mood: str | None = None, root: Path = assets_mod.ASSETS_DIR, extra: dict | None = None) -> dict:
    """Add ONE hand-picked file to a library with its provenance (asset-library phase C). The licence must be a row in
    assets/licenses/registry.yaml and not blocked; a licence that needs attribution needs the attribution text. The file
    is copied under assets/<kind>/added/<source>/ and measured like an indexed one. Never a bulk download.
    `extra`: more provenance (a generated file's prompt, seed, model commit…); it can't override the licence fields."""
    import datetime as dt
    import shutil

    from reel import licences

    reg = licences.load_registry()
    lic = reg.licences.get(licence_id)
    if lic is None:
        raise ValueError(f"licence {licence_id!r} is not in assets/licenses/registry.yaml (known: {', '.join(sorted(reg.licences))})")
    if lic.blocked:
        raise ValueError(f"licence {licence_id!r} is blocked: {lic.blocked}")
    if lic.attribution_required and not attribution.strip():
        raise ValueError(f"{lic.title} needs the exact attribution text (--attribution)")
    if not path.is_file():
        raise ValueError(f"no file {path}")
    slug = re.sub(r"[^a-z0-9]+", "-", source.lower()).strip("-") or "added"
    dest = root / kind / "added" / slug / path.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(path, dest)
    stored = _stored_path(dest, root)
    prov = {**(extra or {}), "source": source, "license": lic.title, "licence_id": lic.id, "source_url": source_url, "attribution": attribution,
            **({"credit": credit} if credit else {}), "sha256": hashlib.sha256(dest.read_bytes()).hexdigest(),
            "downloaded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if kind == "sfx":
        cat = category or sfx_category(Path(path.name))
        if cat is None:
            raise ValueError(f"can't tell the SFX category from the name {path.name!r}: pass --category ({', '.join(c for c, _ in SFX_CATEGORIES)})")
        y, rate = _mono(dest)
        entry = {"id": _id(cat, stored), "file": stored, "name": dest.stem, "category": cat, "duration_ms": int(round(y.size / rate * 1000)),
                 "peak_ms": peak_ms(y, rate), "peak_dbfs": _peak_db(y), **prov}
    elif kind == "music":
        import librosa

        from reel import music_structure

        y, rate = librosa.load(str(dest), sr=22050, mono=True)
        bpm, beat_ms, down_ms, tracker = music_structure.beats(y, rate)
        entry = {"id": _id("music", stored), "file": stored, "title": dest.stem.replace("_", " "), "duration_ms": int(round(y.size / rate * 1000)),
                 "bpm": bpm, "beats_ms": beat_ms, "downbeats_ms": down_ms, "beats_by": tracker, "mood": mood or "", **prov,
                 **(music_structure.find_drop(y, rate, down_ms) or {})}
    elif kind == "lottie":
        from reel import lottie

        lottie.SKIPPED.clear()
        entry = lottie.entry_for(dest, source=source, license_=lic.title, rel_to=root, credit=credit)
        if entry is None:
            dest.unlink()
            raise ValueError(f"refused: {lottie.SKIPPED[-1][1] if lottie.SKIPPED else 'failed the Lottie checks'}")
        entry.update({k: v for k, v in prov.items() if k not in ("source", "license")})
        lottie.write_index([entry], root=root)
        return entry
    else:
        raise ValueError("kind must be sfx, music or lottie")
    write_index(kind, [entry], root=root)
    return entry


# ------------------------------------------------------------------ sound packs (zip archives made for bulk download)

PACK_SKIP = ("loop", "atmos", "ambient", "music", "drone", "texture", "kontakt", "tension", "alarm", "chord", "noise", "__macosx")
PACK_FOLDERS = {"hits": "hit", "impacts": "hit", "punches": "hit", "metal hits": "hit", "brams": "boom", "braams": "boom",
                "booms": "boom", "subs": "boom", "downers": "boom", "risers": "riser", "whooshes": "whoosh", "swishes": "whoosh",
                "transitions": "whoosh", "flybys": "whoosh"}
PACK_WORDS = (("braam", "boom"), ("accent", "hit"), ("transition", "whoosh"), ("transit", "whoosh"))  # after sfx_category
RISER_KEEP_S = 5.0


def pack_category(rel: Path) -> tuple[str | None, str]:
    """(category, why) for one file inside a pack: skipped beds first, then the file name, then the pack's own folder."""
    low = rel.as_posix().lower()
    skip = next((w for w in PACK_SKIP if w in low), None)
    if skip:
        return None, f"a {skip} bed, not a cut effect"
    stem = rel.stem.lower()
    cat = "boom" if "braam" in stem else sfx_category(Path(rel.name))  # a braam is a boom even when its name says "impact"
    if cat is None:
        cat = next((c for w, c in PACK_WORDS if w in stem), None)
    if cat is None:
        cat = next((PACK_FOLDERS[p.lower()] for p in reversed(rel.parts[:-1]) if p.lower() in PACK_FOLDERS), None)
    return cat, "" if cat else "no category from its name or folder"


def fit_sfx(src: Path, dst: Path, category: str | None = None, *, floor_db: float = -50.0, tail_ms: int = 60, fade_ms: int = 15,
            max_s: float = SFX_MAX_S) -> float:
    """Make a file a cut effect: cut near-silence at both ends; a long riser keeps the RISER_KEEP_S seconds that lead into its
    peak (it builds to the end), anything else longer than max_s keeps its start and fades out. Returns the length in s."""
    import soundfile as sf

    data, rate = sf.read(str(src), dtype="float32", always_2d=True)
    loud = np.flatnonzero(np.abs(data).max(axis=1) > 10 ** (floor_db / 20))
    if loud.size == 0:
        raise ValueError(f"{src.name} is silent")
    data = data[max(0, int(loud[0]) - int(rate * 0.005)): int(loud[-1]) + int(rate * tail_ms / 1000)]
    fade_in = 0
    if len(data) > rate * max_s:
        if category == "riser":
            peak = int(peak_ms(data.mean(axis=1), rate) * rate / 1000)
            end = min(len(data), peak + int(rate * 0.3))
            data, fade_in = data[max(0, end - int(rate * RISER_KEEP_S)): end], int(rate * 0.4)
        else:
            data, fade_ms = data[: int(rate * max_s)], 400
    data = data.copy()
    if fade_in:
        data[:fade_in] *= np.linspace(0.0, 1.0, fade_in, dtype=np.float32)[:, None]
    n = min(len(data), int(rate * fade_ms / 1000))
    if n:
        data[-n:] *= np.linspace(1.0, 0.0, n, dtype=np.float32)[:, None]
    sf.write(str(dst), data, rate, subtype="PCM_24")
    return len(data) / rate


def add_pack(archive: Path, *, source: str, licence_id: str, pack: str, root: Path | None = None, dry_run: bool = False) -> dict:
    """Add the cut effects from a sound pack's zip (e.g. 99Sounds): extracted to a temporary folder (never run, only read as
    audio), each file sorted by `pack_category`, fitted by `fit_sfx` and added through `add_file` with the pack name, its path
    inside the zip and its sha256. Duplicates (same audio bytes) are added once. `dry_run` only reports the sorting."""
    import shutil
    import tempfile
    import zipfile

    root = root or assets_mod.ASSETS_DIR
    added, skipped, plan = [], [], []
    seen: set[str] = set()
    with zipfile.ZipFile(archive) as z, tempfile.TemporaryDirectory() as tmp:
        for info in z.infolist():
            rel = Path(info.filename)
            if info.is_dir() or rel.suffix.lower() not in AUDIO_EXT or rel.name.startswith("._") or ".." in rel.parts or rel.is_absolute():
                continue
            cat, why = pack_category(rel)
            if cat is None:
                skipped.append((info.filename, why))
                continue
            plan.append((info.filename, cat))
            if dry_run:
                continue
            raw = Path(tmp) / f"in{rel.suffix.lower()}"
            with z.open(info) as fsrc, raw.open("wb") as fdst:
                shutil.copyfileobj(fsrc, fdst)
            sha = hashlib.sha256(raw.read_bytes()).hexdigest()
            if sha in seen:
                skipped.append((info.filename, "duplicate of another file in the pack"))
                continue
            seen.add(sha)
            slug = re.sub(r"[^a-z0-9]+", "-", f"{pack} {rel.stem}".lower()).strip("-")[:80]
            fitted = Path(tmp) / f"{slug}.wav"
            try:
                fit_sfx(raw, fitted, cat)
            except Exception as exc:  # noqa: BLE001 — unreadable or silent: reported, never fatal
                skipped.append((info.filename, f"{type(exc).__name__}: {str(exc)[:100]}"))
                continue
            added.append(add_file(fitted, kind="sfx", licence_id=licence_id, source=source, category=cat, root=root,
                                  extra={"name": rel.stem.replace("_", " "), "pack": pack, "pack_file": info.filename, "original_sha256": sha}))
    return {"added": added, "skipped": skipped, "plan": plan}


PICKED_SOURCES = {"pixabay": ("Pixabay", "pixabay-content"), "mixkit": ("Mixkit", "mixkit-sfx-free")}
PICKED_EXT = AUDIO_EXT | {".mp3", ".m4a", ".ogg"}


def add_picked(folder: Path, *, root: Path | None = None) -> dict:
    """Add the SFX the owner downloaded BY HAND, sorted as <folder>/<pixabay|mixkit>/<category>/<file> (docs/product/
    sfx-grab-list.md). Each file is converted to 48 kHz WAV (one format in the library) and added through `add_file` with
    the site's licence and its original file name (which carries the site's item id). Re-running is harmless: the same
    file gets the same id. Never downloads anything."""
    import subprocess
    import tempfile

    from reel import config

    root = root or assets_mod.ASSETS_DIR
    added, skipped = [], []
    for site_dir in sorted(p for p in folder.iterdir() if p.is_dir()):
        site = PICKED_SOURCES.get(site_dir.name.lower())
        if site is None:
            skipped.append((str(site_dir), f"unknown site folder: use one of {', '.join(PICKED_SOURCES)}"))
            continue
        for cat_dir in sorted(p for p in site_dir.iterdir() if p.is_dir()):
            cat = cat_dir.name.lower()
            if cat not in TYPICAL_MS:
                skipped.append((str(cat_dir), f"unknown category: use one of {', '.join(sorted(TYPICAL_MS))}"))
                continue
            for f in sorted(p for p in cat_dir.iterdir() if p.suffix.lower() in PICKED_EXT and not p.name.startswith(".")):
                with tempfile.TemporaryDirectory() as tmp:
                    wav = Path(tmp) / f"{f.stem}.wav"
                    r = subprocess.run([str(config.ffmpeg_path()), "-v", "error", "-y", "-i", str(f), "-ar", "48000", "-c:a", "pcm_s24le", str(wav)],
                                       capture_output=True, text=True, timeout=120)
                    if r.returncode != 0:
                        skipped.append((str(f), f"ffmpeg could not read it: {r.stderr.strip()[:120]}"))
                        continue
                    y, rate = _mono(wav)
                    if y.size / rate > SFX_MAX_S:
                        skipped.append((str(f), f"longer than {SFX_MAX_S:g} s: trim it to the sound you want first"))
                        continue
                    e = add_file(wav, kind="sfx", licence_id=site[1], source=site[0], category=cat, root=root,
                                 extra={"original_file": f.name, "original_sha256": hashlib.sha256(f.read_bytes()).hexdigest()})
                added.append(e)
    return {"added": added, "skipped": skipped}


def remeasure_music(root: Path = assets_mod.ASSETS_DIR) -> dict:
    """Re-measure beats, downbeats and the drop of every indexed track that is on this machine (the music
    index is committed; the audio is fetched). Other fields — title, mood, licence — are kept."""
    import librosa

    from reel import music_structure

    path = root / "music" / "music_index.json"
    data = json.loads(path.read_text())
    done, missing, drops = 0, [], 0
    for e in data.get("tracks", []):
        f = Path(e["file"]) if Path(e["file"]).is_absolute() else root / e["file"]
        if not f.is_file():
            missing.append(e["id"])
            continue
        y, rate = librosa.load(str(f), sr=22050, mono=True)
        bpm, beat_ms, down_ms, tracker = music_structure.beats(y, rate)
        drop = music_structure.find_drop(y, rate, down_ms)
        e.update(bpm=bpm, beats_ms=beat_ms, downbeats_ms=down_ms, beats_by=tracker)
        e.pop("drop_ms", None)
        e.pop("rise_db", None)
        if drop:
            e.update(drop)
            drops += 1
        done += 1
    atomic_write_json(path, data)
    return {"remeasured": done, "missing": missing, "with_drop": drops, "tracker": music_structure.tracker_name()}


def write_index(kind: str, entries: list[dict], *, replace: bool = False, root: Path = assets_mod.ASSETS_DIR) -> Path:
    """Merge into assets/<kind>/…index.json (by id); `replace` drops entries from the same source first."""
    from reel import licences

    path, key = {"sfx": (root / "sfx" / "sfx_index.json", "sfx"), "music": (root / "music" / "music_index.json", "tracks")}[kind]
    licences.stamp(entries)  # link each file to its licence row (assets/licenses/registry.yaml)
    data = json.loads(path.read_text()) if path.exists() else {key: []}
    sources = {e["source"] for e in entries}
    items = [e for e in data.get(key, []) if not (replace and e.get("source") in sources)]
    by = {e["id"]: e for e in items}
    by.update({e["id"]: e for e in entries})
    atomic_write_json(path, {**{k: v for k, v in data.items() if k != key}, key: sorted(by.values(), key=lambda e: e["id"])})
    return path


def sfx_menu(sfx: dict[str, dict], per_category: int = 6) -> dict[str, list[dict]]:
    """What the Editor sees: a few short, clean options per category (not thousands of files).
    Closest to the category's typical length first, alternating sources so one pack never fills a category."""
    by_cat: dict[str, dict[str, list[dict]]] = {}
    for e in sorted(sfx.values(), key=lambda e: (abs(e["duration_ms"] - TYPICAL_MS.get(e.get("category"), 700)), e["id"])):
        by_cat.setdefault(e.get("category", "other"), {}).setdefault(e.get("source", ""), []).append(e)
    menu: dict[str, list[dict]] = {}
    for cat in sorted(by_cat):
        queues = [by_cat[cat][s] for s in sorted(by_cat[cat])]
        picked: list[dict] = []
        while len(picked) < per_category and any(queues):
            for q in queues:
                if q and len(picked) < per_category:
                    picked.append(q.pop(0))
        menu[cat] = picked
    return menu


def sfx_palettes(sfx: dict[str, dict]) -> dict[str, dict[str, list[dict]]]:
    """Mood-tagged sounds (reel.sfx_synth) as mood → role → entries, roles in motion order, notes rising in pitch."""
    from reel.sfx_synth import ROLES

    out: dict[str, dict[str, list[dict]]] = {}
    for e in sorted(sfx.values(), key=lambda e: (e.get("pitch_hz") or 0, e.get("name", ""), e["id"])):
        if e.get("mood") and e.get("role") in ROLES:
            out.setdefault(e["mood"], {}).setdefault(e["role"], []).append(e)
    return {m: {r: out[m][r] for r in ROLES if r in out[m]} for m in sorted(out)}


def credit_lines(tl, idx=None) -> list[str]:
    """Attribution the post must carry for the music/SFX a timeline uses (CC BY tracks); [] when all
    assets are owned, CC0 or royalty-free without attribution. One block per asset, in timeline order."""
    from reel.licences import used_assets

    if idx is None:
        idx = assets_mod.load()
    out: list[str] = []
    # every library asset the reel uses, pips and Lottie included (reel.licences.used_assets)
    for u in used_assets(tl, idx):
        snap = tl.assets.get(u["id"])
        meta = u["meta"]
        # the compile-time snapshot wins: a library moved or not yet fetched must never drop a required credit
        for text in ((snap.attribution if snap else "") or meta.get("attribution") or "", (snap.credit if snap else "") or meta.get("credit") or ""):
            text = str(text).strip()
            if text and text not in out:
                out.append(text)
    return out


def unknown_licences(tl, idx=None) -> list[str]:
    """Library assets the timeline uses whose licence is unknown (neither snapshotted nor in the index)."""
    if idx is None:
        idx = assets_mod.load()
    bad = []
    for a in tl.audio:
        if a.role not in ("music", "sfx"):
            continue
        snap = tl.assets.get(a.asset)
        meta = idx.music.get(a.asset) or idx.sfx.get(a.asset) or {}
        if not ((snap and snap.license) or meta.get("license")):
            bad.append(a.asset)
    return sorted(set(bad))


FORBIDDEN_LICENCE = re.compile(r"(^|[-_\s])(SA|NC|ND)([-_\s.]|$)|share.?alike|non.?commercial|no.?deriv", re.I)


def check_licence(licence: str) -> None:
    """Never index ShareAlike, NonCommercial or NoDerivatives material: it cannot go into a paid client's reel."""
    if FORBIDDEN_LICENCE.search(licence or ""):
        raise ValueError(f"licence {licence!r} is ShareAlike / NonCommercial / NoDerivatives — not usable in client reels")
