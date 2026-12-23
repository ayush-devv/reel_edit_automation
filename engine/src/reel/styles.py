"""Reusable house styles (priorities-design §7): a named JSON file the owner picks for a reel.

- Personal styles live in ~/.config/reel/styles/<name>.json ($REEL_CONFIG_DIR respected); shared ones in
  knowledge/styles/<name>.json (committed). A personal style shadows a shared one of the same name.
- `reel style save --from <project> --name <n>` makes one from a reel the owner liked; or write it by hand.
- A brief picks one with `"style": "<name>"`. The finish context gains a "House style (follow this)" section.
- `locked` names fields the validator enforces (errors the Editor must fix, like brand-kit locks); every other
  field set here is a soft default (a warning when the plan departs from it).
- Precedence: brand-kit locks (caption family, look, brand caption tokens) > style locks > client memory.
  Fields the brand kit fixes are never checked against the style.

Every field except `name` is optional: unset = no opinion.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
HOOK_TITLE_STYLES = ("card", "behind", "none")
PUNCH_IN_STYLES = ("none", "instant", "ramped")


class StyleError(ValueError):
    pass


def _kind_names() -> set[str]:
    """What `graphic_kinds` / `graphic_styles` may name: graphic kinds and motion-track kinds."""
    from reel.schemas.plan import GraphicKind, MotionKind

    return {x.value for x in GraphicKind} | {x.value for x in MotionKind}


class Style(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    description: str = ""
    # captions
    caption_family: str | None = None
    caption_tokens: dict[str, str] = Field(default_factory=dict)  # family token overrides (font, colours, zone …)
    # look
    look: str | None = None  # reel.color.LOOKS id, or "none"
    look_strength: float | None = None  # 0–1
    grain: float | None = None  # 0–0.6
    vignette: float | None = None  # 0–0.7
    # motion and sound
    transitions: list[str] | None = None  # allowed transition types besides the hard cut ([] = hard cuts only)
    sfx_categories: list[str] | None = None  # allowed SFX categories ([] = no SFX)
    sfx_per_min: float | None = None  # target density (±50 %)
    music_mood: str | None = None  # music index mood, or "none" (no music bed)
    music_energy: str | None = None  # music index energy
    # the synthesised palette (reel.sfx_synth.MOODS) the motion track's sound cues come from; unset = reflective.
    # The engine places those cues itself, so nothing in a finish plan can depart from it: never lockable
    sound_mood: str | None = None
    graphic_kinds: list[str] | None = None  # allowed graphic and motion-track kinds ([] = none)
    graphic_styles: dict[str, str] = Field(default_factory=dict)  # kind (graphic or motion) → the style it always uses
    hook_title: str | None = None  # card | behind | none
    punch_in: str | None = None  # none | instant | ramped
    punch_in_max_scale: float | None = None  # 1.0–2.0
    # P2 footage fx (docs/product/fx-footage.md) the style allows, with the most per reel: light_leak, zoom_blur, whip
    # (designed), flash, backdrop, cutout. A new kind absent here is not allowed; {} (the default) = none offered
    fx_max: dict[str, int] = Field(default_factory=dict)
    # pacing (story pass: guidance in the finish context, a warning at most — the finish plan cannot change the cut)
    max_pause_ms: int | None = None
    cuts_per_min: float | None = None
    # coverage-first (reel.coverage, docs/product/coverage-first.md): how little of the reel may show the speaker. Set =
    # the finish context asks for a picture decision per line, and the validator rejects a plan whose compiled picture
    # shows the speaker more than `max_speaker_share` of the time or longer than `max_talking_head_s` in one stretch, or
    # cuts less than `min_cuts_per_min`. Unset (the default) = no coverage rules, no scenes offered
    max_speaker_share: float | None = None  # 0–1
    # directed (reel.design, docs/architecture/directed-edit.md): the Editor may ask for `custom_scene`s, each designed and
    # coded for its one line by the Scene Designer; kit scenes stay available as the plain alternative
    directed: bool = False
    max_talking_head_s: float | None = None  # seconds
    min_cuts_per_min: float | None = None
    # the Reviewer also writes creative taste notes against this style and the decoded references (never auto-fixed)
    creative_review: bool = False
    # editing rules the finish pass follows for this style (a register such as creator-energetic): short imperative
    # lines, shown in the finish context where they replace the default restraint; guidance, never a lockable field
    editor_rules: list[str] = Field(default_factory=list)
    locked: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        if not NAME_RE.match(v):
            raise ValueError("style name: lowercase letters, digits, - and _ only (max 64), e.g. finance-explainer")
        return v

    @field_validator("look")
    @classmethod
    def _look(cls, v: str | None) -> str | None:
        from reel.color import LOOKS

        if v is not None and v not in LOOKS:
            raise ValueError(f"look {v!r} must be one of {', '.join(LOOKS)}")
        return v

    @field_validator("transitions")
    @classmethod
    def _transitions(cls, v: list[str] | None) -> list[str] | None:
        from reel.schemas.plan import TransitionType

        bad = [t for t in v or [] if t not in {x.value for x in TransitionType}]
        if bad:
            raise ValueError(f"unknown transitions {bad}")
        return v

    @field_validator("graphic_kinds")
    @classmethod
    def _kinds(cls, v: list[str] | None) -> list[str] | None:
        bad = [k for k in v or [] if k not in _kind_names()]
        if bad:
            raise ValueError(f"unknown graphic kinds {bad}")
        return v

    @model_validator(mode="after")
    def _checks(self) -> "Style":
        for f, lo, hi in (("look_strength", 0, 1), ("grain", 0, 0.6), ("vignette", 0, 0.7), ("punch_in_max_scale", 1, 2),
                          ("sfx_per_min", 0, 120), ("cuts_per_min", 0, 200), ("max_pause_ms", 0, 5000),
                          ("max_speaker_share", 0, 1), ("max_talking_head_s", 1, 60), ("min_cuts_per_min", 0, 120)):
            x = getattr(self, f)
            if x is not None and not lo <= x <= hi:
                raise ValueError(f"{f} {x} must be within {lo}–{hi}")
        if self.hook_title is not None and self.hook_title not in HOOK_TITLE_STYLES:
            raise ValueError(f"hook_title must be one of {', '.join(HOOK_TITLE_STYLES)}")
        if self.punch_in is not None and self.punch_in not in PUNCH_IN_STYLES:
            raise ValueError(f"punch_in must be one of {', '.join(PUNCH_IN_STYLES)}")
        from reel.sfx_synth import MOODS

        if self.sound_mood is not None and self.sound_mood not in MOODS:
            raise ValueError(f"sound_mood must be one of {', '.join(MOODS)}")
        bad = [k for k in self.graphic_styles if k not in _kind_names()]
        if bad:
            raise ValueError(f"graphic_styles: unknown kinds {bad}")
        from reel.fx import FX_KEYS

        bad = [k for k, v in self.fx_max.items() if k not in FX_KEYS or not 0 <= v <= 6]
        if bad:
            raise ValueError(f"fx_max: unknown fx or a maximum outside 0–6: {bad}; fx: {', '.join(FX_KEYS)}")
        bad = [f for f in self.locked if f not in LOCKABLE]
        if bad:
            raise ValueError(f"locked: unknown fields {bad}; lockable: {', '.join(LOCKABLE)}")
        unset = [f for f in self.locked if getattr(self, f) in (None, {}, "")]
        if unset:
            raise ValueError(f"locked fields with no value: {unset}")
        return self

    def is_locked(self, field: str) -> bool:
        return field in self.locked


PACING = ("max_pause_ms", "cuts_per_min")  # the story pass's: guidance only, nothing a finish plan can break
COVERAGE = ("max_speaker_share", "max_talking_head_s", "min_cuts_per_min", "creative_review")  # always enforced / on: not lockable
LOCKABLE = tuple(f for f in Style.model_fields if f not in ("name", "description", "locked", "editor_rules", "sound_mood", *PACING, *COVERAGE))


# ------------------------------------------------------------------ storage


def user_dir() -> Path:
    return Path(os.environ.get("REEL_CONFIG_DIR") or Path.home() / ".config" / "reel") / "styles"


def shared_dir() -> Path:
    from reel import config

    return config.KNOWLEDGE_DIR / "styles"


def _check_name(name: str) -> str:
    if not NAME_RE.match(name or ""):
        raise StyleError(f"style name {name!r}: lowercase letters, digits, - and _ only")
    return name


def find(name: str) -> Path | None:
    _check_name(name)
    for d in (user_dir(), shared_dir()):
        if (d / f"{name}.json").exists():
            return d / f"{name}.json"
    return None


def load(name: str) -> Style:
    p = find(name)
    if p is None:
        raise StyleError(f"style {name!r} not found in {user_dir()} or {shared_dir()} (see `reel style list`)")
    try:
        st = Style.model_validate_json(p.read_text())
    except ValueError as exc:
        raise StyleError(f"{p}: {exc}") from exc
    if st.name != name:
        raise StyleError(f"{p}: its name is {st.name!r}, not {name!r}")
    return st


def save(style: Style, *, shared: bool = False, overwrite: bool = False) -> Path:
    from reel.workspace import atomic_write_bytes

    d = shared_dir() if shared else user_dir()
    p = d / f"{_check_name(style.name)}.json"
    if p.exists() and not overwrite:
        raise StyleError(f"{p} exists; pass --force to replace it")
    d.mkdir(parents=True, exist_ok=True)
    atomic_write_bytes(p, (json.dumps(style.model_dump(exclude_none=True), indent=1, ensure_ascii=False) + "\n").encode())
    return p


def list_styles() -> list[dict]:
    out, seen = [], set()
    for scope, d in (("personal", user_dir()), ("shared", shared_dir())):
        for p in sorted(d.glob("*.json")) if d.exists() else []:
            try:
                st = Style.model_validate_json(p.read_text())
                row = {"name": st.name, "scope": scope, "path": str(p), "description": st.description, "locked": st.locked}
            except ValueError as exc:
                row = {"name": p.stem, "scope": scope, "path": str(p), "description": f"INVALID: {str(exc).splitlines()[0]}", "locked": []}
            row["shadowed"] = row["name"] in seen
            seen.add(row["name"])
            out.append(row)
    return out


def for_brief(brief) -> Style | None:
    """The style a brief names (StyleError when it names one that does not exist), else None."""
    name = getattr(brief, "style", None) if brief else None
    return load(name) if name else None


# ------------------------------------------------------------------ make one from a reel


def from_project(ws, name: str, *, description: str = "", locked: list[str] | None = None) -> Style:
    """A style from a reel the owner liked: what its finish plan chose (plus its measured pace)."""
    from reel import assets, client_memory

    fp = ws.path("plan", "finish.json")
    if not fp.exists():
        raise StyleError(f"{ws.root.name} has no finish plan (plan/finish.json): finish the reel first")
    fin = json.loads(fp.read_text())
    e = client_memory.entry(ws) or {}
    idx = assets.load()
    cap, grade, music = fin.get("captions") or {}, fin.get("grade") or {}, fin.get("music") or {}
    track = idx.music.get(music.get("track") or "") or {}
    has_music = music.get("track") not in (None, "", "none")
    sfx_cats = sorted({(idx.sfx.get(c.get("sfx")) or {}).get("category") or "other" for c in fin.get("sfx") or []})
    gstyles: dict[str, str] = {}
    for g in (fin.get("graphics") or []) + (fin.get("motion") or []):
        if g.get("style"):
            gstyles.setdefault(g["kind"], g["style"])
    pis = fin.get("punch_ins") or []
    ht = fin.get("hook_title") or {}
    return Style(
        name=name, description=description or f"from {ws.root.name}",
        caption_family=cap.get("family") or None, caption_tokens={t["key"]: t["value"] for t in cap.get("tokens") or []},
        look=grade.get("look") or None, look_strength=grade.get("strength"), grain=grade.get("grain", 0.0), vignette=grade.get("vignette", 0.0),
        transitions=sorted({t["type"] for t in fin.get("transitions") or [] if t.get("type") != "cut"}),
        sfx_categories=sfx_cats, sfx_per_min=e.get("sfx_per_min"),
        music_mood=(track.get("mood") if has_music else "none") or None, music_energy=(track.get("energy") if has_music else None) or None,
        graphic_kinds=sorted({g["kind"] for g in (fin.get("graphics") or []) + (fin.get("motion") or [])}), graphic_styles=gstyles,
        hook_title=(ht.get("style") or "card") if (ht.get("text") or "").strip() else "none",
        punch_in="none" if not pis else ("ramped" if sum(p.get("ramp_frames", 0) > 0 for p in pis) * 2 >= len(pis) else "instant"),
        punch_in_max_scale=round(max(p["scale"] for p in pis), 2) if pis else None,
        cuts_per_min=e.get("cuts_per_min"), locked=list(locked or []))


# ------------------------------------------------------------------ the Editor's context


def pack_md(style: Style | None, brand=None) -> str:
    """The finish-context section. Fields a brand kit fixes are left out (the brand wins)."""
    if style is None:
        return ""
    skip = brand_fixed(brand)
    data = {k: v for k, v in style.model_dump(exclude_none=True).items()
            if k not in ("name", "description", "locked", "editor_rules", *COVERAGE) and k not in skip and not (k == "fx_max" and not v)}
    if "caption_tokens" in data:
        data["caption_tokens"] = {k: v for k, v in data["caption_tokens"].items() if k not in skip_tokens(brand)}
    locked = [f for f in style.locked if f not in skip]
    lines = [f"# House style (follow this): `{style.name}`", ""]
    if style.description:
        lines += [style.description, ""]
    lines += ["The owner chose this style for the reel. Follow every field below. "
              + (f"LOCKED (the engine rejects a plan that departs from them): {', '.join(f'`{f}`' for f in locked)}. " if locked else "")
              + "Other fields are strong defaults: depart only for a clear reason in your plan's reasons. "
              "It overrides the client's learned style where they differ; a brand kit still overrides it.",
              "Meanings: `transitions` / `sfx_categories` / `graphic_kinds` = the only ones allowed (graphics and motion kinds; [] = none); `sfx_per_min` = SFX cues "
              "per minute of reel; `graphic_styles` = the style each graphic kind uses; `sound_mood` = the palette of the sound cues the engine "
              "adds to your motion elements (don't add SFX for them); `punch_in` none | instant (ramp 0) | ramped; "
              "`max_pause_ms` / `cuts_per_min` = the pace the cut was made for (already set by the story pass).", "",
              "```json", json.dumps(data, indent=1, ensure_ascii=False), "```", ""]
    if style.editor_rules:
        lines += ["## Editing rules for this style (they replace the persona's default restraint)", "",
                  *[f"- {r}" for r in style.editor_rules], ""]
    return "\n".join(lines)


def brand_fixed(brand) -> set[str]:
    """Style fields a brand kit decides (brand-kit locks take precedence over the style)."""
    out = set()
    if brand is not None and getattr(brand, "caption_family", None):
        out.add("caption_family")
    if brand is not None and getattr(brand, "look", None):
        out.add("look")
    return out


def skip_tokens(brand) -> set[str]:
    from reel import brief as brief_mod

    return set(brief_mod.brand_caption_overrides(brand)[1]) if brand is not None else set()
