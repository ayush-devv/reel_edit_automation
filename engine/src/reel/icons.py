"""Line and fill icons as SVG data: URIs, from the Iconify sets pinned in renderer/package.json.

`lucide` (ISC, 24-unit stroke icons) and `ph` (Phosphor, MIT, 256-unit fill icons); licences in
assets/licenses/registry.yaml. Like reel.emoji, the overlay receives a data: URI (no network at
render); `currentColor` is replaced by the requested colour, since an <img> has no CSS colour.
"""

from __future__ import annotations

import base64
import json
import re
from functools import lru_cache

from reel import config

ICON_DIR = config.REPO_ROOT / "renderer" / "node_modules" / "@iconify-json"
SETS = ("lucide", "ph")
_HEX = re.compile(r"^#[0-9a-fA-F]{6}([0-9a-fA-F]{2})?$")


@lru_cache(maxsize=None)
def _set(prefix: str) -> dict:
    if prefix not in SETS:
        raise ValueError(f"unknown icon set {prefix!r} (one of {', '.join(SETS)})")
    return json.loads((ICON_DIR / prefix / "icons.json").read_text())


def available(prefix: str) -> bool:
    return prefix in SETS and (ICON_DIR / prefix / "icons.json").is_file()


def name(prefix: str, icon: str) -> str | None:
    """The icon's own name in the set (an alias resolves to its parent), or None."""
    if not available(prefix):
        return None
    d = _set(prefix)
    icon = (d.get("aliases") or {}).get(icon, {}).get("parent", icon)
    return icon if icon in d["icons"] else None


PH_WEIGHTS = ("-bold", "-duotone", "-fill", "-light", "-thin")  # Phosphor weights: the menu offers the regular name
# a few icons a list reel reaches for whatever the talk (offered when the talk alone gives too few)
STAPLES = ("lucide:check", "lucide:x", "lucide:clock", "lucide:brain", "lucide:heart", "lucide:zap", "lucide:star", "lucide:sun", "lucide:moon",
           "lucide:trending-up", "lucide:trending-down", "lucide:target", "lucide:lightbulb", "lucide:triangle-alert", "lucide:flame",
           "lucide:trophy", "lucide:rocket", "lucide:sparkles", "lucide:dumbbell", "lucide:coffee", "lucide:droplet", "lucide:bed",
           "lucide:apple", "lucide:smartphone", "lucide:book-open", "lucide:users", "lucide:dollar-sign", "lucide:calendar",
           "lucide:activity", "lucide:shield-check", "lucide:thumbs-up", "lucide:thumbs-down", "ph:rocket-launch", "ph:person-simple-run")


@lru_cache(maxsize=None)
def ids(prefix: str) -> tuple[str, ...]:
    """Every id the Editor may name in this set ('lucide:clock'), aliases included, Phosphor weights left out."""
    if not available(prefix):
        return ()
    d = _set(prefix)
    names = [*d["icons"], *(d.get("aliases") or {})]
    if prefix == "ph":
        names = [n for n in names if not n.endswith(PH_WEIGHTS)]
    return tuple(sorted(f"{prefix}:{n}" for n in set(names)))


def _stem(w: str) -> str:
    w = w.lower()
    if len(w) > 5 and w.endswith("ing"):  # sleeping → sleep, running → run
        w = w[:-3]
        return w[:-1] if len(w) > 3 and w[-1] == w[-2] else w
    for suf in ("ies", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


# talk words → icon name words (the sets name things, not ideas); kept small, the talk's own nouns do most of the work
SYNONYMS = {"exercise": ("dumbbell", "activity"), "workout": ("dumbbell",), "gym": ("dumbbell",), "train": ("dumbbell",),
            "sleep": ("bed", "moon"), "night": ("moon",), "dark": ("moon",), "darkness": ("moon",), "sunlight": ("sun", "sunrise"),
            "morning": ("sunrise", "sun"), "light": ("sun", "lightbulb"), "water": ("droplet", "glass-water"), "cold": ("snowflake", "thermometer"),
            "hot": ("flame", "thermometer"), "heat": ("flame", "thermometer"), "temperature": ("thermometer",), "caffeine": ("coffee",),
            "money": ("dollar-sign", "wallet"), "rich": ("dollar-sign",), "wealth": ("dollar-sign", "gem"), "time": ("clock", "hourglass"),
            "minute": ("clock", "timer"), "hour": ("clock", "hourglass"), "focus": ("target", "eye"), "goal": ("target",), "idea": ("lightbulb",),
            "think": ("brain",), "mind": ("brain",), "dopamine": ("brain", "zap"), "energy": ("zap", "battery-charging"), "food": ("apple", "utensils"),
            "eat": ("utensils", "apple"), "diet": ("apple", "salad"), "walk": ("footprints",), "run": ("footprints",), "running": ("footprints",),
            "phone": ("smartphone",), "screen": ("smartphone", "monitor"), "social": ("users",), "friend": ("users",), "people": ("users",),
            "love": ("heart",), "health": ("heart-pulse",), "heart": ("heart-pulse",), "stress": ("triangle-alert", "activity"), "win": ("trophy",),
            "success": ("trophy", "trending-up"), "grow": ("trending-up", "sprout"), "growth": ("trending-up", "sprout"), "fail": ("x",),
            "mistake": ("x", "triangle-alert"), "danger": ("triangle-alert",), "learn": ("book-open", "graduation-cap"), "read": ("book-open",),
            "book": ("book-open",), "work": ("briefcase",), "job": ("briefcase",), "business": ("briefcase", "chart-line"), "breath": ("wind",),
            "breathe": ("wind",), "breathing": ("wind",), "happy": ("smile",), "sad": ("frown",), "angry": ("angry",), "fear": ("ghost",)}
STOP = frozenset({"the", "and", "for", "you", "that", "this", "with", "are", "but", "not", "have", "was", "what", "your", "all", "can", "one",
                  "out", "off", "get", "like", "just", "about", "they", "there", "then", "when", "from", "more", "into", "some", "very",
                  "set", "type", "view", "file", "list", "line", "case", "box", "add", "plus", "minus", "check", "left", "right", "down"})


def _name_words(icon_id: str) -> list[str]:
    return [_stem(p) for p in icon_id.partition(":")[2].split("-") if not p.isdigit()]


def menu(text: str, k: int = 90, per_word: int = 3) -> list[str]:
    """The icons offered for this reel: real ids (Lucide, then Phosphor where Lucide has none) whose name words are
    the talk's words or their SYNONYMS, most-said first, at most `per_word` ids per word (not clock-1 … clock-12),
    topped up with STAPLES. Never more than k."""
    from collections import Counter

    said: Counter = Counter()
    for w in re.findall(r"[a-zA-Z]{3,}", text or ""):
        w = _stem(w)
        if w in STOP:
            continue
        said[w] += 1
        for s in SYNONYMS.get(w, ()):  # a synonym is weaker than the talk's own word
            said[s] += 0.5
    by_word: dict[str, list[tuple]] = {}
    for prefix_rank, prefix in enumerate(SETS):
        for i in ids(prefix):
            parts = _name_words(i)
            whole = i.partition(":")[2]
            hits = [p for p in parts if p in said and p not in STOP and len(p) >= 3]
            if whole in said:  # a synonym that names the whole icon ('glass-water')
                hits = [whole]
            if hits and parts:
                head = max(hits, key=lambda p: said[p])
                by_word.setdefault(head, []).append((len(parts) - len(hits), prefix_rank, whole.count("-"), i))
    order = sorted(by_word, key=lambda w: (-said[w], w))
    picked, seen_names = [], set()
    for rnd in range(per_word):  # round-robin: every said word gets its best icon before any word gets its second
        for w in order:
            cands = [c for c in sorted(by_word[w]) if c[3].partition(":")[2] not in seen_names and c[3] not in picked]
            if cands:
                picked.append(cands[0][3])
                seen_names.add(cands[0][3].partition(":")[2])  # ph:brain next to lucide:brain is noise
    picked = picked[: max(k - 15, k * 3 // 4)]
    for s in STAPLES:
        if len(picked) >= k:
            break
        if s not in picked and name(*s.split(":", 1)) is not None:
            picked.append(s)
    return picked[:k]


def nearest(icon: str, n: int = 3) -> list[str]:
    """The n real ids closest to an unknown one ('lucide:running' → 'ph:person-simple-run', …): same set first."""
    import difflib

    prefix, _, want = (icon or "").strip().lower().partition(":")
    if not want:
        prefix, want = "", prefix
    pool = {p: [i.partition(":")[2] for i in ids(p)] for p in SETS}
    order = [prefix] + [p for p in SETS if p != prefix] if prefix in SETS else list(SETS)
    found: list[str] = []
    words = {_stem(w) for w in re.split(r"[-_ ]", want) if len(w) >= 3}
    words |= {s for w in list(words) for s in SYNONYMS.get(w, ())}

    def shares(x: str) -> bool:  # 'running' ~ 'run', 'sleeping' ~ 'sleep', 'sunlight' → sun (a synonym)
        return x in words or any(a.startswith(b) or b.startswith(a) for a in words for b in _name_words("_:" + x) if len(b) >= 3)

    for p in order:  # names sharing a word, shortest and closest in spelling first; then spelling alone ('alarm-clok')
        shared = sorted((x for x in pool[p] if shares(x)),
                        key=lambda x: (x not in words, len(x.split("-")), -difflib.SequenceMatcher(None, want, x).ratio(), x))
        close = difflib.get_close_matches(want, pool[p], n=n, cutoff=0.75)
        for x in [*close, *shared]:
            if f"{p}:{x}" not in found:
                found.append(f"{p}:{x}")
        if len(found) >= n:
            break
    if len(found) < n:  # nothing shares a word: the closest spellings anywhere
        for p in order:
            for x in difflib.get_close_matches(want, pool[p], n=n, cutoff=0.0):
                if len(found) < n and f"{p}:{x}" not in found:
                    found.append(f"{p}:{x}")
    return found[:n]


def svg_uri(prefix: str, icon: str, colour: str = "#FFFFFF") -> str | None:
    if not _HEX.match(colour):
        raise ValueError(f"icon colour must be a hex colour like #FFFFFF, not {colour!r}")
    n = name(prefix, icon)
    if n is None:
        return None
    d = _set(prefix)
    ic = d["icons"][n]
    w, h = ic.get("width", d.get("width", 16)), ic.get("height", d.get("height", 16))
    body = ic["body"].replace("currentColor", colour)
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{ic.get("left", 0)} {ic.get("top", 0)} {w} {h}">{body}</svg>'
    return "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
