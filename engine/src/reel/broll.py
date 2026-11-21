"""Client b-roll pool (build step 10e).

`reel run … --broll <folder>`: every clip is conformed like the main footage (mezzanine at the
project fps, rotation baked, bt709), gets a 3-frame contact sheet, and one Claude call describes
all of them (subject, shot, motion, mood, best moment). The project pool lives in
<workspace>/broll/index.json and is merged with the owned library (assets/broll_owned) for the
Editor's finish pass.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from reel import claude_call, sheets
from reel.mezzanine import make_mezzanine
from reel.probe import probe
from reel.workspace import Workspace, atomic_write_bytes, atomic_write_json

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm"}
PERSONA = Path(__file__).parent / "personas" / "broll_describer.md"
PROMPT = "Describe every b-roll clip listed in broll/describe.md. Look at each contact sheet. Return the descriptions."


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BrollDescription(_Strict):
    id: str
    description: str  # one line: what is visible
    subjects: list[str]
    shot: str  # wide | medium | close | detail | screen | text
    motion: str  # static | pan | handheld | tracking | timelapse
    mood: str
    best_at: str  # "start" | "middle" | "end" — where the strongest moment is
    # a stock clip: do the frames clearly show what it was searched for? (False keeps it out of the Editor's menu;
    # the default only loads indexes written before the field existed)
    fits_search: bool = True
    # engine/polish (stricter relevance, `fits`): how the searched-for subject shows in the frames as the reel crops them
    # (clear | small | cut_off | blurred | absent; "clear" for a clip with no search), and whether the frames read mostly
    # as a surface, pattern, texture or blur. Defaults only load indexes written before the fields existed.
    subject_seen: str = "clear"
    texture: bool = False


class BrollDescriptions(_Strict):
    clips: list[BrollDescription]


REEL_W, REEL_H = 1080, 1920  # the reel's frame (compile_timeline's default): full-frame b-roll is centre-cropped to it
SHEET_TILE_W = 360  # b-roll sheet tiles: big enough to judge focus and how much of the frame the subject fills
# the reel's centre window of any clip (render: cover crop at (0.5, 0.5)); a no-op on a clip already that shape
REEL_CROP = f"crop=min(iw\\,ih*{REEL_W}/{REEL_H}):min(ih\\,iw*{REEL_H}/{REEL_W})"


def _id(path: Path) -> str:
    return "b_" + hashlib.sha1(path.name.encode() + str(path.stat().st_size).encode()).hexdigest()[:8]


def conform(ws: Workspace, folder: Path | list[Path], fps) -> list[dict]:
    folders = folder if isinstance(folder, list) else [folder]
    out = []
    for f in sorted((p for d in folders for p in d.iterdir() if p.suffix.lower() in VIDEO_EXT and not p.name.startswith(".")), key=lambda p: p.name):
        cid = _id(f)
        p = probe(f)
        mezz = ws.path("broll", "mezz", f"{cid}.mov")
        if not mezz.exists():
            mezz.parent.mkdir(parents=True, exist_ok=True)
            make_mezzanine(p, mezz, fps)
        dur = p.duration_s
        stamps = [(dur * k, f"{cid} {dur * k:.1f}s") for k in (0.1, 0.5, 0.9)]
        # the describer sees what the viewer will: the reel's 9:16 window (coverage trial reel 2: the full 16:9 frame showed
        # a yo-yo, the centre crop on screen only grey paving with a blue blur at its edge)
        sheet = sheets.make_sheets(mezz, stamps, ws.path("broll", "sheets", cid), crop=REEL_CROP, tile_w=SHEET_TILE_W,
                                   grid=(len(stamps), 1))[0]
        side = f.with_suffix(".json")
        lic = json.loads(side.read_text()) if side.exists() else {}
        out.append({"id": cid, "name": f.name, "file": str(mezz.relative_to(ws.root)), "duration_ms": int(dur * 1000),
                    "width": p.video.display_width, "height": p.video.display_height, "sheet": str(sheet.relative_to(ws.root)),
                    "source": lic.get("source", "client"), "license": lic.get("license", "client-supplied"),
                    **{k: lic[k] for k in ("licence_id", "source_url", "sha256", "downloaded_at") if lic.get(k)},  # provenance (reel.licences)
                    **({"searched_for": lic["query"], "moment": lic.get("moment", "")} if lic.get("query") else {}),  # a stock clip's search
                    **({"credit": f"{lic['author']} ({lic['page']})"} if lic.get("author") else {})})
    return out


def describe(ws: Workspace, clips: list[dict], caller=claude_call.call) -> dict[str, BrollDescription]:
    if not clips:
        return {}
    lines = ["# B-roll to describe", "", "| id | file | duration | contact sheet | searched for |", "|---|---|---|---|---|"]
    lines += [f"| {c['id']} | {c['name']} | {c['duration_ms'] / 1000:.1f} s | {c['sheet']} | "
              + (f"\"{c['searched_for']}\" for the line \"{c.get('moment', '')}\"" if c.get("searched_for") else "—") + " |" for c in clips]
    atomic_write_bytes(ws.path("broll", "describe.md"), ("\n".join(lines) + "\n").encode())
    from reel.decide import all_required

    res = caller(PROMPT, all_required(BrollDescriptions.model_json_schema()), cwd=ws.root, persona_file=PERSONA, effort="low",
                 log_file=ws.path("log", "runs.jsonl"), label="broll_describe")
    got = BrollDescriptions.model_validate(res.data)
    return {d.id: d for d in got.clips}


def index(ws: Workspace, folder: Path | list[Path], fps, caller=claude_call.call) -> dict:
    clips = conform(ws, folder, fps)
    desc = describe(ws, clips, caller)
    for c in clips:
        d = desc.get(c["id"])
        if d:
            c.update(d.model_dump(exclude={"id"}))
    atomic_write_json(ws.path("broll", "index.json"), {"clips": clips})
    return {"clips": len(clips), "described": len(desc)}


def usable(pool: dict[str, dict]) -> dict[str, dict]:
    """The clips the Editor may choose from: every client clip, and the stock clips that pass `fits` (their frames, as the
    reel crops them, show what they were searched for). The rest stay in broll/index.json, for the record."""
    return {k: v for k, v in pool.items() if fits(v)}


# ---- stricter relevance for stock clips (engine/polish, after the coverage trial's reel 2)

# a search that asks for a surface, pattern or blur may be answered by one
TEXTURE_SEARCH = {"texture", "pattern", "surface", "abstract", "background", "backdrop", "bokeh", "blur", "grain", "fabric", "marble",
                  "concrete", "paper", "gradient", "smoke", "fog", "mist", "noise", "wallpaper"}
# the whole frame is soft or abstract (a sharp subject against a "blurred background" or with "shallow focus" is fine)
WHOLE_BLUR = re.compile(r"^(?:\S+\s+){0,2}?(?:blurry|blurred|out[- ]of[- ]focus|defocused|abstract)\b"
                        r"|\b(?:out[- ]of[- ]focus|defocused)\b(?!\s+(?:background|backdrop|behind))", re.I)
# a person in the search is shown by any person; a group by any group
PEOPLE = {"person", "people", "man", "men", "woman", "women", "guy", "girl", "boy", "child", "children", "kid", "toddler", "baby",
          "adult", "teen", "teenager", "someone", "figure", "silhouette", "silhouetted", "worker", "student"}
GROUPS = {"friend", "family", "couple", "group", "crowd", "team", "people", "men", "women", "children", "kids", "two", "three"}


def _stems(text: str) -> set[str]:
    from reel.stock import _stem

    return {_stem(w) for w in re.split(r"[\s,;:/]+", text) if w} - {""}


def search_subject(query: str) -> list[str]:
    """The search's subject: its words before the action ("yo-yo" of "yo-yo bouncing up and down", "insulin syringe" of
    "insulin syringe drawing from vial"): the content words before the first -ing word or small word, at least one."""
    from reel.stock import STOP

    out = []
    for w in query.lower().replace(",", " ").split():
        w = w.strip(".;:!?\"'()")
        if not w:
            continue
        if w in STOP or (w.endswith("ing") and len(w) > 4):
            if out:
                break
            continue
        out.append(w)
    return out


def shows_subject(query: str, description: str, subjects: list[str] | None = None) -> bool:
    """Does the description (and subjects list) name the search's subject, every word of it, not just share a word with
    the search (a beach with "sand" for "hourglass sand running out")? A person is any person; a group, any group."""
    from reel.stock import _stem

    have = _stems(description + " " + " ".join(subjects or []))
    for w in search_subject(query):
        if w in TEXTURE_SEARCH:  # "concrete texture background": the texture is judged by `fits`, not named
            continue
        s = _stem(w)
        if s in have:
            continue
        if w in PEOPLE and have & {_stem(p) for p in PEOPLE}:
            continue
        if _stem(w) in {_stem(g) for g in GROUPS} and have & {_stem(g) for g in GROUPS}:
            continue
        return False
    return True


def fits(meta: dict) -> bool:
    """May the Editor cut to this clip? Client footage (no search) always. A stock clip only when the describer judged
    its frames to show the search (`fits_search`), with the searched-for subject clear in the reel's crop (`subject_seen`),
    the frames not mostly a surface, pattern or blur (`texture`, a whole-frame blur in the description) unless the search
    asked for one, and the description naming the search's subject (shows_subject)."""
    query = (meta.get("searched_for") or "").strip()
    if not query:
        return True
    if not meta.get("fits_search", True) or meta.get("subject_seen", "clear") != "clear":
        return False
    desc = meta.get("description") or ""
    asks_texture = bool(_stems(query) & _stems(" ".join(TEXTURE_SEARCH)))
    if not asks_texture and (meta.get("texture") or WHOLE_BLUR.search(desc)):
        return False
    return shows_subject(query, desc, meta.get("subjects"))


def best_src_in_us(meta: dict, need_us: int) -> int:
    """Where to start inside a b-roll clip so the needed span sits on its best moment."""
    dur = int(meta.get("duration_ms", 0)) * 1000
    spare = max(0, dur - need_us)
    return {"start": 0, "end": spare}.get(meta.get("best_at", "middle"), spare // 2)
