"""What Claude writes (ADR-0016). Exported as JSON Schema for `claude -p --json-schema`.

Structured-output constraints (ADR-0030 / Claude docs): no recursion, no numeric bounds in
the schema (ranges are enforced by `reel validate`), `additionalProperties: false`, and as
few optional fields as possible. Every item has a stable `id` and a `reason`.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ------------------------------------------------------------------ pass 1: story


class HookOption(_Strict):
    id: str  # e.g. "h1"
    item: str  # story item id that would open the reel
    rank: int  # 1 = best
    reason: str


class KeepItem(_Strict):
    id: str  # stable, e.g. "k01"
    clip: str  # mezzanine clip id
    word_start: int  # global word index (inclusive)
    word_end: int  # global word index (inclusive)
    first_word: str  # quote of word_start — checked against the word table
    last_word: str  # quote of word_end — checked against the word table
    beat: str  # story beat name: hook, setup, point, proof, payoff, cta ...
    reason: str


class StoryPlan(_Strict):
    genre: str  # e.g. genre.testimonial
    summary: str  # one-line story of the reel
    hook_options: list[HookOption]
    hook: str  # id of the chosen hook option; its item must be items[0]
    items: list[KeepItem]  # in output order
    knowledge_used: list[str]  # knowledge node ids that drove decisions (failure attribution)
    # Pauses inside an item longer than this are cut out (jump cut). 0 keeps every pause (a deliberate
    # dramatic beat); 300–3000 otherwise (validated). Default 400 ms: dead air is the clearest amateur tell.
    max_pause_ms: int = 400


# ------------------------------------------------------------------ pass 2: finish


class Ease(str, Enum):
    hold = "hold"  # instant
    linear = "linear"
    ease_in = "ease_in"
    ease_out = "ease_out"
    ease_in_out = "ease_in_out"


class PunchIn(_Strict):
    id: str
    item: str  # story item id
    at_word: int  # word where the punch starts (inside the item)
    scale: float  # 1.0–2.0 (validated)
    ramp_frames: int  # 0 = instant punch
    ease: Ease
    reason: str


class Speed(_Strict):
    id: str
    item: str
    rate: float  # 0.25–4.0 (validated); never on speech (validated)
    reason: str
    ramp_to: float = 0.0  # speed ramp: the speed eases from `rate` to this by the item's end (0 = constant)


class Hold(_Strict):
    id: str
    item: str  # freeze this item's last frame …
    frames: int  # … for this many frames (6–45, validated); the sound carries on (music, room tone)
    reason: str


class TransitionType(str, Enum):
    cut = "cut"
    zoom = "zoom"
    whip = "whip"
    blur = "blur"
    flash = "flash"
    dip_to_black = "dip_to_black"
    dip_to_white = "dip_to_white"
    glitch = "glitch"
    light_leak = "light_leak"  # P2: a warm light-leak wash + blur peaking on the cut (base picture, both shots)
    zoom_blur = "zoom_blur"  # P2: radial zoom blur + colour fringes into the cut and out of it


def _zero(v) -> bool:
    return not v


def _none(v) -> bool:
    return v in (None, "", "none") or getattr(v, "value", None) == "none"


class Transition(_Strict):
    id: str
    after_item: str  # transition at the cut after this item
    type: TransitionType
    frames: int  # per type (validated): light_leak 8–24, zoom_blur 6–14, designed whip 6–12, else 2–15
    reason: str
    # P2 (docs/product/fx-footage.md). Left out of the JSON at their defaults: plans written before P2 dump unchanged.
    intensity: float = Field(default=0.0, exclude_if=_zero)  # 0 = the type's classic look; 0.2–1 = designed (light_leak, zoom_blur, whip)
    color: str = Field(default="", exclude_if=_zero)  # "#RRGGBB" or "": light_leak tint ("" warm), zoom_blur bloom ("" none), flash ("" white)


class Token(_Strict):
    key: str
    value: str


class CaptionPlan(_Strict):
    family: str  # caption style family id
    # Family token overrides (colour, font, zone …), validated against the family.
    # A list of key/value objects, not a dict: structured outputs allow additionalProperties=false only.
    tokens: list[Token]
    emphasis_words: list[int]  # global word indices to emphasise
    script: str  # "latin" | "devanagari" | "mixed"
    reason: str


class SfxAnchor(str, Enum):
    cut_after_item = "cut_after_item"
    word = "word"


class SfxCue(_Strict):
    id: str
    sfx: str  # id in assets/sfx/sfx_index.json
    anchor: SfxAnchor
    item: str  # story item (cut after it, or containing the word)
    word: int  # global word index when anchor == word, else -1
    gain_db: float  # -30 … 0 (validated)
    reason: str


class MusicPlan(_Strict):
    track: str  # id in assets/music/music_index.json, or "none"
    gain_db: float  # bed level before ducking, -30 … -6 (validated)
    duck_db: float  # extra attenuation under speech, 6 … 24 (validated)
    reason: str


class Broll(_Strict):
    id: str
    asset: str  # id in the owned b-roll library
    item: str
    from_word: int
    to_word: int
    mode: str  # "full" | "pip"
    reason: str


class HookTitle(_Strict):
    text: str  # on-screen title over the opening line; "" = none (≤ 42 chars, ≤ 7 words — validated)
    style: str  # "card" (boxed title, upper third) | "behind" (huge text behind the person's head; needs a visible person)
    reason: str


class GradePlan(_Strict):
    look: str  # id from the look list in context/finish_context.md, or "none"
    strength: float  # 0–1 (validated); 0.3–0.6 is typical
    reason: str
    grain: float = 0.0  # film grain over the whole reel, 0–0.6 (validated); 0.15–0.3 reads as texture, not noise
    vignette: float = 0.0  # darkened corners, 0–0.7 (validated); pulls the eye to the centre


class EffectType(str, Enum):
    shake = "shake"  # camera shake that decays over the window (impact, punchline)
    rgb_split = "rgb_split"  # chromatic RGB split (tech / glitchy energy), short
    light_leak = "light_leak"  # warm light leak washing over the frame (nostalgic, dreamy, a reveal)
    exposure_pulse = "exposure_pulse"  # a bright flash-pulse on the first word (a hit, a beat)


class Effect(_Strict):
    id: str
    type: EffectType
    item: str  # story item
    from_word: int  # window starts at this word …
    to_word: int  # … and ends with this word (same item)
    intensity: float  # 0–1 (validated)
    reason: str


class Backdrop(str, Enum):
    none = "none"
    blur = "blur"  # the footage under the element is defocused while it is on (eased in and out)
    dim = "dim"  # darkened
    blur_dim = "blur_dim"  # both: graphics over a blurred, darker copy of the speaker


class GraphicKind(str, Enum):
    emoji_pop = "emoji_pop"  # an emoji pops in on a word (emoji); position upper_left | upper_right | beside_face
    keyword_card = "keyword_card"  # 1–4 big words animate in (text); style pill | under | marker | box | plain; position upper | center
    lower_third = "lower_third"  # name tag (text "Name · Role"); style bar | tag
    callout = "callout"  # hand-drawn mark: style circle | box | underline | arrow ("" = circle); position face (around the speaker, "" = face) or point (x, y); text = optional label
    counter = "counter"  # a number counts up to `value`, landing on to_word (the word that says the number); text = format with {n}, e.g. "₹{n} crore"
    text_card = "text_card"  # full-screen card with kinetic text (≤ 8 words): a chapter / list beat; style dark | light | color
    cta_card = "cta_card"  # end card over the last line (text, e.g. "Follow for part 2"); style bar | card
    progress_bar = "progress_bar"  # thin bar filling across the top for the whole reel (words ignored)
    logo_watermark = "logo_watermark"  # the brand logo in a corner for the whole reel (needs a brand logo; words ignored); top_right | top_left
    lottie = "lottie"  # an animation from the Lottie library (asset = its id); style small | medium | large; position upper_left | upper_right | center | beside_face | lower


class Graphic(_Strict):
    id: str
    kind: GraphicKind
    item: str  # story item (for whole-reel kinds: the first item)
    from_word: int  # appears on this word …
    to_word: int  # … and leaves after this word (same item)
    text: str  # "" when the kind has no text
    emoji: str  # one emoji for emoji_pop, else ""
    value: float  # counter target, else 0
    style: str  # per kind (see GraphicKind); "" = the kind's default
    position: str  # per kind (see GraphicKind); "" = the kind's default
    x: float  # callout point target as read off the contact sheet: fraction (0–1) of the SOURCE frame shown there; -1 = not used
    y: float
    reason: str
    asset: str = ""  # lottie: the animation id from the Lottie library; else ""
    backdrop: Backdrop = Field(default=Backdrop.none, exclude_if=_none)  # the base picture under it while it is on (P2)


# ---- split-screen layouts (finish.layouts; rules in reel.validate.validate_layouts, geometry in reel.framing)


class LayoutKind(str, Enum):
    stack = "stack"  # split screen: the left person on top, the right one below, each crop centred on its own face


class Layout(_Strict):
    item: str  # story item id: every shot of it takes this layout
    layout: LayoutKind
    reason: str


# ---- J and L cuts (finish.jl_cuts; planner in reel.compile.jl_plan)


class JLKind(str, Enum):
    J = "J"  # the next line's sound starts `frames` before its picture (under the previous picture)
    L = "L"  # the previous line's sound runs on `frames` under the next line's picture


class JLCut(_Strict):
    """A split edit at the boundary between two lines (priorities-design §5). Each line's sound stays in sync with
    its own picture; only where the sound changes moves. Validated: never inside a line, only where the picture
    changes clip or framing, and only where the extra sound is quiet (reel.boundaries)."""

    item: str  # the story item AFTER the cut (never the first item)
    kind: JLKind
    frames: int  # 4–10 (validated)
    reason: str


# ---- motion track (finish.motion; docs/product/motion-track-spec.md; rules in reel.validate.validate_motion, lowering in
# reel.compile, constants in reel.motion). Word-anchored kit elements; Claude never writes frames.


class MotionKind(str, Enum):
    kinetic_stack = "kinetic_stack"  # 1–4 words (text) built word by word on the band, auto-fit; hide_caption true (it replaces the caption line)
    number_tiles = "number_tiles"  # items (≤ 5) as numbered tiles, one popping on each reveal_words word, docking into a tracker until to_word
    keyword_swap = "keyword_swap"  # not drawn by the kit: caption word from_word is set in `face`, coloured by `color_role`
    icon_pop = "icon_pop"  # an icon (iconify id like lucide:clock, or an emoji) with an optional ≤ 3-word label (text), popping on from_word
    mark = "mark"  # a rough-notation stroke (`mark`) as from_word is said: on a kinetic_stack's word (text = that word), else on its own text
    orbit_ring = "orbit_ring"  # icons (items) or dots orbiting a thin ring around a centre word (text), or the face (style "face")
    path_trail = "path_trail"  # a glowing dot leading text along a curve, the words fading up behind it
    burst = "burst"  # `count` shapes or emoji flying out and locking into a ring


class MotionBand(str, Enum):
    upper = "upper"  # under the platform UI, above the head
    center = "center"
    lower = "lower"  # below the caption line, above the bottom UI
    behind_head = "behind_head"  # the single matte window (the behind hook title) until P2


class Motion(_Strict):
    id: str
    kind: MotionKind
    item: str  # story item id; a group spanning several lines names its first item …
    to_item: str  # … and its last one here ("" = one item)
    from_word: int  # global word index inside `item` …
    to_word: int  # … and inside `to_item` (or `item`)
    band: MotionBand
    style: str  # per kind; "" = the house style's default
    reason: str
    # kind-specific (neutral defaults; all required in the schema Claude fills)
    text: str = ""  # kinetic_stack / path_trail words; icon_pop label; mark's word(s); orbit_ring / burst centre word
    items: list[str] = []  # number_tiles labels (≤ 5); orbit_ring icons (≤ 6, iconify ids or emoji)
    reveal_words: list[int] = []  # number_tiles: one word per item, where it is said; kinetic_stack / path_trail: [] or one per word
    icon: str = ""  # icon_pop / burst: iconify id (lucide:clock, ph:…, noto:…) or an emoji
    mark: str = ""  # mark: highlight | strike | underline | circle | box
    face: str = ""  # keyword_swap: script | serif | condensed | display
    color_role: str = ""  # keyword_swap / kinetic_stack / mark / …: problem | answer | neutral
    count: int = 0  # burst: number of particles; orbit_ring without icons: dots (0 = 3)
    hide_caption: bool = False  # hide the captions over this element's span (it shows the line itself)
    backdrop: Backdrop = Field(default=Backdrop.none, exclude_if=_none)  # the base picture under it while it is on (P2)


# ---- speaker cut-outs (finish.cutouts; docs/product/fx-footage.md; rules in reel.validate.validate_cutouts, pass in reel.cutout)


class CutoutBackground(str, Enum):
    color = "color"  # a flat colour (`color`, "" = the style accent, darkened for the captions)
    gradient = "gradient"  # a slow two-colour gradient from `color` ("" = the style accent)
    blur = "blur"  # the original background, defocused (portrait mode)
    dark = "dark"  # the original background, defocused and darkened
    broll = "broll"  # a b-roll clip from this reel's menu (`asset`) behind the speaker
    original = "original"  # the original background: only with `text` (words behind the speaker)


class Cutout(_Strict):
    id: str
    item: str  # story item id
    from_word: int  # global word index inside the item: the cut-out starts here …
    to_word: int  # … and ends after this word
    background: CutoutBackground
    asset: str  # broll: the b-roll id; else ""
    color: str  # "#RRGGBB" or "" (the style accent)
    text: str  # 1–4 words drawn between the background and the speaker, or ""
    reason: str


# ---- full-screen scenes and the picture decision per line (finish.scenes / finish.coverage; docs/product/coverage-first.md;
# rules in reel.validate.validate_scenes, lowering in reel.compile, rendering in reel.scene_kit + renderer/src/scenes)


class SceneKind(str, Enum):
    type_scene = "type_scene"  # kinetic big type: the spoken words built word by word, the key phrase (text) huge
    list_scene = "list_scene"  # a numbered list (items) that builds as each point is spoken (reveal_words); text = an optional title
    icon_scene = "icon_scene"  # 1–3 icons (items, Icon menu ids) popping on their nouns (reveal_words), with a label (text)
    stat_scene = "stat_scene"  # a spoken number (value, text = format with {n}) counting up on a ring, landing on to_word
    quote_scene = "quote_scene"  # the line set as a designed quote, its key words (text) marked as they are said
    # directed styles only (reel.design): a scene DESIGNED AND CODED for this one line by the Scene Designer from `concept`;
    # text = its 1–4 key words (said in the span: what the fallback type_scene shows if the design fails)
    custom_scene = "custom_scene"


class Scene(_Strict):
    """An opaque 1080×1920 designed scene on the PICTURE track over a word span: the voice carries on under it. Every scene
    shows the words being said (captions are hidden over it); `text` / `items` are what it adds."""

    id: str
    kind: SceneKind
    item: str  # story item id where it starts …
    to_item: str  # … and the item where it ends ("" = the same item)
    from_word: int  # global word index inside `item`: the scene starts on this word …
    to_word: int  # … and ends after this word (inside `to_item`, or `item`)
    text: str  # type_scene: the 1–4 key words (said in the span); list_scene: title or ""; icon_scene: 1–4-word label; stat_scene: format with {n}; quote_scene: the 1–4 key words to mark
    items: list[str]  # list_scene: 2–5 point labels; icon_scene: 1–3 icon ids; else []
    reveal_words: list[int]  # list_scene / icon_scene: the word where each item is said; else []
    value: float  # stat_scene: the spoken number; else 0
    style: str  # background: dark | light | accent ("" = dark)
    color_role: str  # the key words' colour: answer | problem | neutral ("" = answer)
    reason: str
    # custom_scene: the visual idea in 1–3 sentences: what the viewer SEES while the line is said (a thing, a metaphor, a
    # mock-up, a diagram in motion), and what happens on which word. "" for every other kind (left out of the JSON)
    concept: str = Field(default="", exclude_if=_zero)


class CoverageSource(str, Enum):
    speaker = "speaker"  # the line plays on the speaker (hook, an emotional beat, the payoff)
    scene = "scene"  # a full-screen scene shows it (finish.scenes)
    broll = "broll"  # full-frame b-roll shows it (finish.broll, mode full)
    backdrop_card = "backdrop_card"  # a card over the blurred speaker (a graphic or motion element with backdrop blur / blur_dim, or a text_card)
    pip = "pip"  # the speaker stays full frame with a picture-in-picture b-roll card


class Coverage(_Strict):
    item: str  # one entry per story item, in order
    source: CoverageSource  # what the viewer mostly sees while this line is said
    shown_by: list[str]  # ids of the scenes / b-roll / graphics / motion elements that show it ([] for speaker)
    reason: str


class FinishPlan(_Strict):
    hook_title: HookTitle
    grade: GradePlan
    punch_ins: list[PunchIn]
    speeds: list[Speed]
    transitions: list[Transition]
    captions: CaptionPlan
    sfx: list[SfxCue]
    music: MusicPlan
    broll: list[Broll]
    knowledge_used: list[str]
    layouts: list[Layout] = []  # per-item picture layout (validated: two distinct faces through the whole item); default automatic framing
    effects: list[Effect] = []  # footage effects on a word window (validated: limits per type)
    graphics: list[Graphic] = []  # motion graphics in the overlay (validated per kind)
    holds: list[Hold] = []  # freeze frames at the end of an item (a beat to land a punchline, or the final frame)
    beat_pulse: float = 0.0  # 0 = off; 0.02–0.06 = a short zoom pulse on every downbeat of the music bed
    jl_cuts: list[JLCut] = []  # J/L split edits at line boundaries; empty = every cut is a straight cut (the default)
    motion: list[Motion] = []  # the motion track: word-anchored kit elements in the overlay; empty = none (plans written before it)
    cutouts: list[Cutout] = Field(default_factory=list, exclude_if=_zero)  # P2 speaker cut-outs; empty = none (left out of the JSON)
    # coverage-first: full-screen scenes on the picture track and the picture decision per line; empty = none (left out of
    # the JSON, so plans without them dump, digest and compile exactly as before)
    scenes: list[Scene] = Field(default_factory=list, exclude_if=_zero)
    coverage: list[Coverage] = Field(default_factory=list, exclude_if=_zero)


# ------------------------------------------------------------------ revisions


class PatchOpKind(str, Enum):
    insert = "insert"
    replace = "replace"
    delete = "delete"


class StoryPatchOp(_Strict):
    op: PatchOpKind
    target: str  # item id to replace/delete, or "" for insert
    after: str  # insert after this item id ("^" = at the start); "" otherwise
    item: KeepItem | None  # required for insert/replace


class StoryPatch(_Strict):
    request: str  # the user's revision request, verbatim
    ops: list[StoryPatchOp]
    reason: str


class Revision(_Strict):
    """A chat revision: story ops (possibly none) + the complete new finish plan."""

    story_patch: StoryPatch
    finish: FinishPlan
    reply: str  # one line for the owner: what changed
