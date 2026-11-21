"""Client brief and brand kit (ADR-0017, ADR-0021). JSON files the owner fills in."""

from __future__ import annotations

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, field_validator


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class BriefInputs(_Strict):
    """Extra footage some reference styles need, as the owner gave it. Recorded only (inputs.json, the finish
    context): nothing is ingested from these yet. Paths are as typed (files, folders or URLs), not checked."""

    product_screens: list[str] = Field(default_factory=list)  # screen recordings / screenshots of the product (tutorial reels)
    camera_angles: list[str] = Field(default_factory=list)  # every camera angle of the shoot (multicam)
    camera_originals: bool | None = None  # are these the camera originals, not compressed copies? (None = not said)
    notes: str | None = None

    @field_validator("product_screens", "camera_angles")
    @classmethod
    def _paths(cls, v: list[str]) -> list[str]:
        return [p.strip() for p in v if p and p.strip()]

    def given(self) -> bool:
        return bool(self.product_screens or self.camera_angles or self.camera_originals is not None or self.notes)


class Brief(_Strict):
    project: str
    client: str | None = None
    platform: str = "platform.instagram_reels"
    goal: str | None = None  # e.g. goal.watch_through, goal.cta_conversion
    audience: str | None = None
    genre_hint: str | None = None  # e.g. genre.testimonial
    target_length_s: tuple[float, float] = (15.0, 60.0)
    language: str | None = None  # en | hi | hinglish (None: `reel run --language` must say; never auto-detected)
    caption_script: str = "latin"  # latin | devanagari | mixed
    must_keep_lines: list[str] = Field(default_factory=list)
    cta: str | None = None
    product_names: list[str] = Field(default_factory=list)
    banned_claims: list[str] = Field(default_factory=list)
    tone: str | None = None
    vocabulary: list[str] = Field(default_factory=list)  # names/terms to spell correctly
    notes: str | None = None
    deliverables: list[str] = Field(default_factory=list)  # extra aspect ratios: feed_4x5 | square (9:16 master always)
    # licence gate (reel.licences): what the reel is for decides which assets it may use
    use_categories: list[str] = Field(default_factory=list)  # political | dating | drugs | alcohol | gambling | religious | adult
    purpose: str = "promo"  # editorial | organic | promo | paid_ad
    accept_credits: bool = True  # False: the client won't carry credits, so CC BY music/SFX are left out
    beauty: bool = False  # 3c.1: gentle skin smoothing on the speaker (opt-in; never for minors)
    style: str | None = None  # a named house style (reel.styles: ~/.config/reel/styles/ or knowledge/styles/)
    inputs: BriefInputs = Field(default_factory=BriefInputs)  # extra footage the reference styles need (recorded only)

    @field_validator("language")
    @classmethod
    def _language(cls, v: str | None) -> str | None:
        from reel.config import LANGUAGES

        if v is not None and v not in LANGUAGES:
            raise ValueError(f"language {v!r} must be one of {', '.join(LANGUAGES)}")
        return v

    @field_validator("style")
    @classmethod
    def _style(cls, v: str | None) -> str | None:
        from reel.styles import NAME_RE

        if v is not None and not NAME_RE.match(v):
            raise ValueError(f"style {v!r}: a style name (lowercase letters, digits, - and _), see `reel style list`")
        return v

    @field_validator("use_categories")
    @classmethod
    def _categories(cls, v: list[str]) -> list[str]:
        from reel.licences import CATEGORIES

        bad = [c for c in v if c not in CATEGORIES]
        if bad:
            raise ValueError(f"unknown client categories {bad}; use {', '.join(CATEGORIES)}")
        return v

    @field_validator("purpose")
    @classmethod
    def _purpose(cls, v: str) -> str:
        from reel.licences import PURPOSES

        if v not in PURPOSES:
            raise ValueError(f"purpose {v!r} must be one of {', '.join(PURPOSES)}")
        return v


class BrandColors(_Strict):
    """#RRGGBB only: the overlay computes contrast from these (a name or #FFF would give NaN luminance)."""

    primary: str | None = None
    secondary: str | None = None
    accent: str | None = None
    text: str | None = None

    @field_validator("primary", "secondary", "accent", "text")
    @classmethod
    def _hex(cls, v: str | None) -> str | None:
        import re

        if v is None:
            return v
        v = v.strip()
        if re.fullmatch(r"#[0-9a-fA-F]{3}", v):
            v = "#" + "".join(ch * 2 for ch in v[1:])
        if not re.fullmatch(r"#[0-9a-fA-F]{6}", v):
            raise ValueError(f"brand colour {v!r} must be #RRGGBB")
        return v.upper()


class BrandVoice(_Strict):
    """How the client's posts read (copy pack, reel.copy). Every field optional: old brand kits stay valid."""

    tone: str | None = None  # e.g. "warm, direct, no jargon"
    caption_language: str | None = None  # en | hinglish_latin | hi_deva (None = follow the brief / the talk)
    hashtags_always: list[str] = Field(default_factory=list)  # on every post (counts toward Instagram's cap)
    hashtags_pool: list[str] = Field(default_factory=list)  # pick from these first
    banned_words: list[str] = Field(default_factory=list)
    emoji: str = "light"  # none | light | heavy
    handles: list[str] = Field(default_factory=list)  # @mentions the client wants tagged
    cta_lines: list[str] = Field(default_factory=list)  # the client's own calls to action

    @field_validator("caption_language")
    @classmethod
    def _lang(cls, v: str | None) -> str | None:
        if v is not None and v not in ("en", "hinglish_latin", "hi_deva"):
            raise ValueError("caption_language must be en, hinglish_latin or hi_deva")
        return v

    @field_validator("emoji")
    @classmethod
    def _emoji(cls, v: str) -> str:
        if v not in ("none", "light", "heavy"):
            raise ValueError("emoji must be none, light or heavy")
        return v

    @field_validator("hashtags_always", "hashtags_pool")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        import re

        out = []
        for t in v:
            t = t.strip().lstrip("#")
            if not re.fullmatch(r"\w+", t):
                raise ValueError(f"hashtag {t!r} must be letters, digits or _ only")
            out.append(t)
        return out


class Brand(_Strict):
    client: str
    voice: BrandVoice = Field(default_factory=BrandVoice)
    fonts: dict[str, str] = Field(default_factory=dict)  # heading/body → font family or file
    colors: BrandColors = Field(default_factory=BrandColors)
    logo: str | None = None
    caption_family: str | None = None  # locks the family
    caption_tokens: dict[str, str] = Field(default_factory=dict)  # override palette-derived tokens
    look: str | None = None  # locks the colour look (reel.color.LOOKS)
    end_card: str | None = None
    cta_style: str | None = None
    beauty: str = "off"  # 3c.1: "off" | "light" for every reel of this client (opt-in; never for minors)
    story_checkin: bool = False  # 3a.1: new edits for this client stop after the story pass by default

    @field_validator("beauty")
    @classmethod
    def _beauty(cls, v: str) -> str:
        if v not in ("off", "light"):
            raise ValueError("beauty must be off or light")
        return v


def load_brief(path: str | Path | None) -> Brief | None:
    return Brief.model_validate_json(Path(path).read_text()) if path else None


def load_brand(path: str | Path | None) -> Brand | None:
    return Brand.model_validate_json(Path(path).read_text()) if path else None


def inputs_record(brief: Brief | None) -> dict:
    """What extra inputs the brief gave (written to the project's inputs.json): `given` names the ones present."""
    i = brief.inputs if brief else BriefInputs()
    given = [k for k, on in (("product_screens", i.product_screens), ("camera_angles", i.camera_angles),
                             ("camera_originals", i.camera_originals is not None), ("notes", i.notes)) if on]
    return {"given": given, **i.model_dump(mode="json")}


def inputs_line(brief: Brief | None) -> str:
    """One line for the Editor's finish context: which extra inputs exist (nothing uses them yet)."""
    i = brief.inputs if brief else BriefInputs()
    if not i.given():
        return "Extra inputs: none given (no product screens, no extra camera angles)."
    originals = {True: "camera originals", False: "compressed copies, not camera originals", None: "originals not said"}[i.camera_originals]
    parts = [f"product screens: {len(i.product_screens) or 'none'}", f"camera angles: {len(i.camera_angles) or 'none'} ({originals})"]
    return "Extra inputs the owner gave (recorded only — not in this edit's footage yet): " + "; ".join(parts) + (f"; notes: {i.notes}" if i.notes else "") + "."


def vocabulary_sources(brief: Brief | None, brand: Brand | None, ocr_texts: list[str] | None = None) -> tuple[list[str], list[str]]:
    """(trusted, seen) spelling terms for the ASR (ADR-0021).

    trusted = what the owner wrote (brief product names, vocabulary, client; brand client): the ASR may be corrected
    toward these. seen = name-like tokens from the footage's on-screen text: OCR is noisy ("HIUMAN") and burned-in
    subtitles are full of ordinary words ("THE", "YOU'D"), so these only confirm a word the ASR heard the same way —
    they never rewrite speech. Only tokens of ≥ 4 letters that are not ordinary English words count."""
    from reel import lexicon

    trusted: list[str] = []
    if brief:
        trusted += brief.product_names + brief.vocabulary + ([brief.client] if brief.client else [])
    if brand:
        trusted.append(brand.client)
    seen: list[str] = []
    for t in ocr_texts or []:
        toks = [tok.strip(".,!?:;\"'()") for tok in t.split()]
        seen += [tok for tok in toks if tok[:1].isupper() and sum(ch.isalpha() for ch in tok) >= 4 and not lexicon.is_common(tok)][:5]
    return [t for t in trusted if t], seen


def vocabulary(brief: Brief | None, brand: Brand | None, ocr_texts: list[str] | None = None) -> list[str]:
    """All spelling hints (trusted + seen), e.g. for the Whisper initial prompt."""
    trusted, seen = vocabulary_sources(brief, brand, ocr_texts)
    return trusted + seen


def brand_caption_overrides(brand: Brand | None) -> tuple[str | None, dict[str, str]]:
    """Brand kit → (locked caption family or None, caption tokens). Brand always wins (ADR-0017)."""
    if not brand:
        return None, {}
    tokens: dict[str, str] = {}
    if brand.colors.text:
        tokens["base_color"] = brand.colors.text
    if brand.colors.accent or brand.colors.primary:
        tokens["emph_color"] = brand.colors.accent or brand.colors.primary
    if brand.fonts.get("heading"):
        tokens["font"] = brand.fonts["heading"]
    tokens.update(brand.caption_tokens)
    return brand.caption_family, tokens
