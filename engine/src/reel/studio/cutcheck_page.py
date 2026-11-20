"""The Studio side of the cut check (docs/product/priorities-design.md §1c): the owner's blind Clipped / Click / Fine.

Track A's `reel cutcheck prepare` writes, under `<eval root>/cutcheck/`:
  manifest.json  {"created": ts, "snippets": [{"id": "<project>:<NN>", "project", "file": "<project>/<NN>.mp4", "t_s", "cut",
                                              "old_gate": bool, "new_rule": {...}}]}
and reads back results.json {"votes": [{"id", "answer": "clipped" | "click" | "fine", "at": ts}]} (a re-vote replaces the
earlier one). The page is blind: the listing is a whitelist (id, project, file, answer), so the old gate's call, the new
rule's measurement and the cut's label (which can name a finding) never reach the browser, and the order is a hash of
the id, so flagged cuts are not grouped together.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path

from reel.workspace import atomic_write_json

ANSWERS = ("clipped", "click", "fine")
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm")
_LOCK = threading.Lock()


class CutCheckError(ValueError):
    pass


def manifest(root: Path) -> dict | None:
    try:
        m = json.loads((root / "manifest.json").read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(m, dict) or not isinstance(m.get("snippets"), list):
        return None
    m["snippets"] = [s for s in m["snippets"] if isinstance(s, dict) and isinstance(s.get("id"), str) and isinstance(s.get("file"), str)]
    return m


def votes(root: Path) -> dict[str, dict]:
    """id → the latest vote (later entries win)."""
    try:
        raw = json.loads((root / "results.json").read_text()).get("votes", [])
    except (OSError, ValueError, AttributeError):
        return {}
    return {v["id"]: v for v in raw if isinstance(v, dict) and isinstance(v.get("id"), str) and v.get("answer") in ANSWERS}


def _blind_key(sid: str) -> str:
    return hashlib.sha256(sid.encode()).hexdigest()


def listing(root: Path) -> dict:
    m = manifest(root)
    if m is None:
        return {"ready": False, "created": None, "snippets": [], "answered": 0, "total": 0}
    got = votes(root)
    snippets = [{"id": s["id"], "project": str(s.get("project") or s["id"].split(":")[0]), "file": s["file"],
                 "answer": (got.get(s["id"]) or {}).get("answer")} for s in sorted(m["snippets"], key=lambda s: _blind_key(s["id"]))]
    return {"ready": True, "created": m.get("created"), "snippets": snippets, "answered": sum(s["answer"] is not None for s in snippets),
            "total": len(snippets)}


def vote(root: Path, sid: str, answer: str) -> None:
    if answer not in ANSWERS:
        raise CutCheckError(f"answer must be one of {', '.join(ANSWERS)}")
    m = manifest(root)
    if m is None:
        raise CutCheckError("no cut check prepared (run `reel cutcheck prepare` first)")
    if sid not in {s["id"] for s in m["snippets"]}:
        raise CutCheckError(f"no snippet {sid!r} in the cut check")
    with _LOCK:
        try:
            raw = json.loads((root / "results.json").read_text()).get("votes", [])
        except (OSError, ValueError, AttributeError):
            raw = []
        kept = [v for v in raw if isinstance(v, dict) and v.get("id") != sid]
        atomic_write_json(root / "results.json", {"votes": [*kept, {"id": sid, "answer": answer, "at": round(time.time(), 3)}]})


def media_file(root: Path, path: str) -> Path | None:
    """Only a file the manifest lists, inside the cut-check folder, with a video extension."""
    if "\x00" in path or ".." in Path(path).parts or path.startswith("/"):
        return None
    m = manifest(root)
    if m is None or path not in {s["file"] for s in m["snippets"]}:
        return None
    base = root.resolve()
    f = (root / path).resolve()
    if not f.is_relative_to(base) or not f.is_file() or f.suffix.lower() not in VIDEO_EXT:
        return None
    return f
