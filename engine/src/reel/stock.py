"""Stock b-roll search: Pexels and Pixabay video APIs → this project's b-roll pool.

Licences (checked in the asset research, docs/product/asset-engine-plan.md):
- Pexels (pexels.com/license): free commercial use, no attribution required; no resale of unaltered clips, no
  competing stock library. New Pexels API keys were paused in Nov 2026, so Pixabay is the second source.
- Pixabay (Content License): free commercial use, no attribution required; no redistribution of unmodified files as
  stock, and watch for trademarks/identifiable people. The API asks for 24 h caching and no hotlinking: we download.
Either way clips are downloaded per project and never added to a shared library.
Keys: PEXELS_API_KEY and/or PIXABAY_API_KEY in the environment (Reel Studio passes the ones saved in Settings).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import urllib.parse
from pathlib import Path

API = "https://api.pexels.com/videos/search"
PIXABAY_API = "https://pixabay.com/api/videos/"
LICENCE = "Pexels License — free commercial use, no attribution required; no resale of unaltered clips"
PIXABAY_LICENCE = "Pixabay Content License — free commercial use, no attribution required; no redistribution of unmodified clips"
SOURCE = {"pexels": ("Pexels", LICENCE), "pixabay": ("Pixabay", PIXABAY_LICENCE)}
LICENCE_ID = {"pexels": "pexels", "pixabay": "pixabay-content"}  # rows in assets/licenses/registry.yaml
KEY_ENV = {"pexels": "PEXELS_API_KEY", "pixabay": "PIXABAY_API_KEY"}
ORDER = ("pexels", "pixabay")  # Pexels first when its key exists (portrait filter), else Pixabay


class StockError(RuntimeError):
    pass


MAX_CLIP_BYTES = 200 * 1024 * 1024


def _get(url: str, key: str) -> bytes:
    from reel import net

    return net.get(url, {"Authorization": key} if key else None, timeout=120, max_bytes=MAX_CLIP_BYTES)


def pick_file(video: dict, min_h: int = 1280) -> dict | None:
    """Best Pexels rendition: portrait first, at least `min_h` tall, smallest that qualifies."""
    files = [f for f in video.get("video_files", []) if f.get("link") and f.get("height")]
    tall = [f for f in files if f["height"] >= f.get("width", 0) and f["height"] >= min_h]
    pool = tall or [f for f in files if f["height"] >= 720]
    return min(pool, key=lambda f: f["height"] * f.get("width", 1)) if pool else None


def search(query: str, *, n: int = 3, key: str | None = None, fetch=_get) -> list[dict]:
    """Pexels video search (portrait first)."""
    key = key or os.environ.get("PEXELS_API_KEY")
    if not key:
        raise StockError("set PEXELS_API_KEY (pexels.com/api) to search Pexels")
    url = f"{API}?{urllib.parse.urlencode({'query': query, 'orientation': 'portrait', 'per_page': max(n * 2, 6), 'size': 'medium'})}"
    data = json.loads(fetch(url, key))
    out = []
    for v in data.get("videos", []):
        f = pick_file(v)
        if f and 2 <= v.get("duration", 0) <= 30:
            out.append({"provider": "pexels", "id": v["id"], "url": f["link"], "w": f.get("width"), "h": f["height"], "duration": v["duration"],
                        "page": v.get("url"), "author": (v.get("user") or {}).get("name"), "meta": pexels_slug(v.get("url") or "")})
        if len(out) >= n:
            break
    return out


def pick_pixabay(videos: dict) -> dict | None:
    """Best Pixabay rendition: portrait if any, else the sharpest of large/medium (cropping a vertical slice of a
    landscape clip needs resolution), never above 4K."""
    files = [f for f in (videos or {}).values() if isinstance(f, dict) and f.get("url") and f.get("width") and f.get("height")]
    tall = [f for f in files if f["height"] >= f["width"] and f["height"] >= 1280]
    if tall:
        return min(tall, key=lambda f: f["height"])
    wide = [f for f in files if 1080 <= f["height"] <= 2160]
    return max(wide, key=lambda f: f["height"]) if wide else None


def search_pixabay(query: str, *, n: int = 3, key: str | None = None, fetch=_get) -> list[dict]:
    key = key or os.environ.get("PIXABAY_API_KEY")
    if not key:
        raise StockError("set PIXABAY_API_KEY (free key at pixabay.com/api/docs) to search Pixabay")
    url = f"{PIXABAY_API}?{urllib.parse.urlencode({'key': key, 'q': query[:100], 'video_type': 'film', 'safesearch': 'true', 'per_page': max(n * 3, 3)})}"
    data = json.loads(fetch(url, ""))  # the key is in the query string; no auth header
    out = []
    for v in data.get("hits", []):
        f = pick_pixabay(v.get("videos"))
        if f and 2 <= v.get("duration", 0) <= 30:
            out.append({"provider": "pixabay", "id": v["id"], "url": f["url"], "w": f["width"], "h": f["height"], "duration": v["duration"],
                        "page": v.get("pageURL"), "author": v.get("user"), "meta": str(v.get("tags") or "")})
        if len(out) >= n:
            break
    return out


SEARCH = {"pexels": search, "pixabay": search_pixabay}


def pexels_slug(page_url: str) -> str:
    """The words in a Pexels page URL (…/video/woman-running-on-a-beach-123456/): Pexels' own description of the clip."""
    tail = page_url.rstrip("/").rsplit("/", 1)[-1]
    return " ".join(w for w in tail.split("-") if not w.isdigit())


STOP = {"a", "an", "the", "of", "on", "in", "at", "to", "and", "or", "with", "for", "by", "over", "under", "from", "into", "up", "down",
        "is", "are", "its", "it", "his", "her", "their", "some", "one", "two", "late", "night", "day", "alone", "close", "shot"}


def _stem(w: str) -> str:
    w = w.lower().strip(".,;:!?\"'()")
    for suf in ("ing", "es", "s"):
        if len(w) > len(suf) + 2 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def relevance(query: str, meta: str) -> int | None:
    """How many of the search's content words the provider's own metadata names (tags, URL slug); None = no
    metadata to judge by. A candidate that names none of them is not what was searched for. This is only the cheap
    first filter: a clip can name the words and still miss the idea (a campfire with nobody at it for "friends
    laughing around campfire"); the describer's `fits_search`, judged on the frames, is the second (reel.broll)."""
    words = {_stem(w) for w in query.replace(",", " ").split()} - {_stem(w) for w in STOP} - {""}
    have = {_stem(w) for w in meta.replace(",", " ").split()} - {""}
    if not have:
        return None
    return len(words & have)


def choose(query: str, found: list[dict], k: int) -> list[dict]:
    """The best k candidates for a search: those whose metadata names the most search words; unjudgeable ones (no
    metadata) after them; ones whose metadata names none of the search words never."""
    scored = [(relevance(query, r.get("meta", "")), n, r) for n, r in enumerate(found)]
    keep = [x for x in scored if x[0] is None or x[0] > 0]
    keep.sort(key=lambda x: (-(x[0] if x[0] is not None else 0.5), x[1]))
    return [r for _s, _n, r in keep[:k]]


PREF_KEY = {"pexels": "pexels_key", "pixabay": "pixabay_key"}  # fields in Studio's settings file


def _saved_keys() -> dict[str, str]:
    """Keys the owner saved in Studio settings (~/.config/reel/studio_settings.json, chmod 600). Runs started outside
    Studio (the CLI, the gold eval) used to see no key and silently skipped b-roll. Never logged."""
    config_dir = Path(os.environ.get("REEL_CONFIG_DIR") or Path.home() / ".config" / "reel")  # tests use a private dir
    path = Path(os.environ.get("REEL_STUDIO_SETTINGS_FILE") or config_dir / "studio_settings.json")
    try:
        prefs = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return {p: str(prefs.get(field) or "") for p, field in PREF_KEY.items()}


def available_keys(keys: dict[str, str | None] | None = None) -> dict[str, str]:
    if keys is None:
        saved = _saved_keys()
        keys = {p: os.environ.get(env) or saved.get(p) for p, env in KEY_ENV.items()}
    return {p: k for p in ORDER if (k := (keys.get(p) or "").strip())}


MAX_PER_QUERY = 2  # downloaded per search …
CANDIDATES = 10  # … out of this many results, judged by the provider's own tags first
MAX_QUERIES = 8
MAX_CLIPS = 10
SCOUT = Path(__file__).parent / "personas" / "stock_scout.md"
SCOUT_PROMPT = ("Read tables/script.md (the transcript), then tables/summary.md and brief.json (if it exists) in this folder. "
                "Write the stock b-roll searches that would give each beat of this talk a picture.")


def scout_schema() -> dict:
    return {"type": "object", "additionalProperties": False, "required": ["queries"],
            "properties": {"queries": {"type": "array", "minItems": 1, "maxItems": MAX_QUERIES, "items": {
                "type": "object", "additionalProperties": False, "required": ["query", "moment"],
                "properties": {"query": {"type": "string", "maxLength": 60}, "moment": {"type": "string", "maxLength": 160}}}}}}


def fetch_for_project(ws_root: Path, out: Path, caller, *, key: str | None = None, keys: dict[str, str | None] | None = None, fetch=_get,
                      log_file: Path | None = None) -> dict:
    """Edit-time stock b-roll: Claude writes searches from the talk; Pexels and/or Pixabay fill the project's own pool.

    `key` is a Pexels key (kept for callers that pass one); `keys` maps provider → key; default: the environment.
    Never raises: no key, a network error or no results is recorded in the returned status and the edit carries on
    without stock clips. Clips stay in this project (licences: no shared library).
    """
    have = available_keys({"pexels": key} if key else keys)
    status: dict = {"status": "ok", "providers": list(have), "queries": [], "clips": [], "errors": []}
    if not have:
        return {**status, "status": "skipped", "reason": "no stock key: add a Pixabay (or Pexels) API key in Studio → Settings"}
    try:
        res = caller(SCOUT_PROMPT, scout_schema(), cwd=ws_root, persona_file=SCOUT, effort="low", log_file=log_file, label="stock_scout")
        queries = [q for q in (res.data or {}).get("queries", []) if str(q.get("query", "")).strip()][:MAX_QUERIES]
    except Exception as exc:  # noqa: BLE001 — the scout is optional; the edit must not fail on it
        return {**status, "status": "failed", "reason": f"couldn't write searches: {str(exc)[:200]}"}
    seen: set = set()
    for q in queries:
        query = q["query"].strip()
        status["queries"].append({"query": query, "moment": q.get("moment", "")})
        if len(status["clips"]) >= MAX_CLIPS:
            break
        for provider, k in have.items():  # first provider with results wins for this query
            try:
                found = [r for r in SEARCH[provider](query, n=CANDIDATES, key=k, fetch=fetch) if (provider, r["id"]) not in seen]
                picked = choose(query, found, MAX_PER_QUERY)[: MAX_CLIPS - len(status["clips"])]
                status["rejected"] = status.get("rejected", 0) + sum(1 for r in found if relevance(query, r.get("meta", "")) == 0)
                for path in download(picked, out, query, key=k, fetch=fetch, moment=q.get("moment", "")):
                    status["clips"].append(path.name)
                seen.update((provider, r["id"]) for r in picked)
                if picked:
                    break
            except Exception as exc:  # noqa: BLE001 — one failed search never stops the others
                status["errors"].append(f"{provider} · {query}: {str(exc)[:160]}")
    if not status["clips"]:
        status.update(status="failed" if status["errors"] else "empty", reason="no usable clips found")
    return status


def download(results: list[dict], folder: Path, query: str, *, key: str | None = None, fetch=_get, moment: str = "") -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for r in results:
        provider = r.get("provider", "pexels")
        dst = folder / f"{provider}_{r['id']}.mp4"
        if not dst.exists():
            # Pexels file URLs are public CDN links; the key header is only sent to Pexels itself.
            dst.write_bytes(fetch(r["url"], (key or os.environ.get("PEXELS_API_KEY", "")) if provider == "pexels" else ""))
        source, licence = SOURCE[provider]
        # provenance for the licence manifest (reel.licences): which licence, where from, when, which bytes
        meta = {"source": source, "license": licence, "licence_id": LICENCE_ID[provider], "query": query, "moment": moment,
                "tags": r.get("meta", ""), "page": r["page"],
                "source_url": r["page"], "author": r["author"], "sha256": hashlib.sha256(dst.read_bytes()).hexdigest(),
                "downloaded_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
        dst.with_suffix(".json").write_text(json.dumps(meta, indent=1))
        paths.append(dst)
    return paths
