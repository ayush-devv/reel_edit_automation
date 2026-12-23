"""The canonical timeline — single source of truth for rendering (ADR-0003, ADR-0004).

Every field carries its owning renderer in `json_schema_extra={"owner": ...}`:
ffmpeg = base layer (pixels + sound), remotion = transparent overlay, engine = precomputed
by the Python engine. Placement is in integer output frames; source points are integer µs
on the mezzanine clock; keyframes are clip-relative.
"""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict, Field

from reel.schemas.plan import Ease, TransitionType


def owned(owner: str, **kw):
    return Field(json_schema_extra={"owner": owner}, **kw)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Keyframe(_Strict):
    f: int  # frame relative to the clip start
    v: float
    ease: Ease = Ease.linear


class Provenance(_Strict):
    item: str  # plan item id
    words: list[int]  # [first, last] global word indices


class AssetKind(str, Enum):
    video = "video"
    audio = "audio"
    image = "image"
    sfx = "sfx"
    music = "music"
    matte = "matte"


class Asset(_Strict):
    id: str
    kind: AssetKind
    uri: str  # path relative to the workspace or repo
    duration_us: int | None = None
    # licence snapshot taken at compile time: credits never depend on the library still being on disk
    license: str = ""
    attribution: str = ""  # text the post must carry (CC BY), "" when none
    credit: str = ""  # a credit the asset's owner asked for (client / stock b-roll)
    restrictions: str = ""  # e.g. "renders only, never deliver the source files"


class VideoClip(_Strict):
    id: str
    asset: str = owned("ffmpeg")
    at_f: int = owned("ffmpeg")
    dur_f: int = owned("ffmpeg")
    src_in_us: int = owned("ffmpeg")
    src_out_us: int = owned("ffmpeg")
    speed: float = owned("ffmpeg", default=1.0)
    speed_to: float = owned("ffmpeg", default=0.0)  # ramp: speed eases linearly (in source time) from `speed` to this; 0 = constant
    hold_f: int = owned("ffmpeg", default=0)  # last frame frozen for this many frames (included in dur_f)
    scale: list[Keyframe] = owned("ffmpeg", default_factory=list)  # punch-ins / push-ins
    x: list[Keyframe] = owned("ffmpeg", default_factory=list)  # pan (normalised offset)
    y: list[Keyframe] = owned("ffmpeg", default_factory=list)
    src: Provenance
    layout: str = owned("ffmpeg", default="")  # "" = automatic framing (crop / tracked / fill / speaker); "stack" = split screen


class AudioClip(_Strict):
    id: str
    asset: str = owned("ffmpeg")
    at_f: int = owned("ffmpeg")
    dur_f: int = owned("ffmpeg")
    src_in_us: int = owned("ffmpeg", default=0)
    speed: float = owned("ffmpeg", default=1.0)  # retime (non-speech only, ADR-0015)
    gain_db: float = owned("ffmpeg", default=0.0)
    role: str = owned("ffmpeg")  # voice | music | sfx
    src: Provenance | None = None


class Ducking(_Strict):
    target_role: str = owned("ffmpeg", default="music")
    under_role: str = owned("ffmpeg", default="voice")
    depth_db: float = owned("ffmpeg")
    attack_ms: int = owned("ffmpeg", default=200)
    release_ms: int = owned("ffmpeg", default=500)
    regions_f: list[list[int]] = owned("ffmpeg", default_factory=list)  # speech spans [start, end) in output frames


def _empty(v) -> bool:
    return not v


class TransitionEvent(_Strict):
    id: str
    at_f: int = owned("ffmpeg")  # output frame of the cut
    type: TransitionType = owned("ffmpeg")
    frames: int = owned("ffmpeg")
    # P2 designed transitions (left out at their defaults: timelines without them stay byte-identical)
    intensity: float = owned("ffmpeg", default=0.0, exclude_if=_empty)  # 0 = the classic look of the type
    color: str = owned("ffmpeg", default="", exclude_if=_empty)  # "#RRGGBB": light-leak tint / zoom-blur bloom


class CaptionWord(_Strict):
    i: int
    text: str = owned("remotion")
    start_f: int = owned("remotion")
    end_f: int = owned("remotion")
    emph: bool = owned("remotion", default=False)
    # motion keyword_swap: this word in another face (script | serif | condensed | display) and colour; left out of the
    # JSON when unset, so timelines and overlay props without motion stay byte-identical
    face: str = owned("remotion", default="", exclude_if=_empty)
    color: str = owned("remotion", default="", exclude_if=_empty)


class CaptionPage(_Strict):
    start_f: int = owned("remotion")
    end_f: int = owned("remotion")
    words: list[CaptionWord] = owned("remotion")


class CaptionTrack(_Strict):
    family: str = owned("remotion")
    tokens: dict[str, str] = owned("remotion", default_factory=dict)
    script: str = owned("remotion", default="latin")
    timing: str = owned("remotion", default="word")  # word = word-by-word highlight; phrase = page-level (fallback)
    pages: list[CaptionPage] = owned("remotion", default_factory=list)
    hidden: list[list[int]] = owned("remotion", default_factory=list, exclude_if=_empty)  # [start_f, end_f) a motion element shows the line instead


class Grade(_Strict):
    look: str = owned("ffmpeg", default="none")
    strength: float = owned("ffmpeg", default=0.0)
    correct: bool = owned("ffmpeg", default=True)  # per-clip white balance + exposure toward neutral
    grain: float = owned("ffmpeg", default=0.0)
    vignette: float = owned("ffmpeg", default=0.0)


class EffectEvent(_Strict):
    id: str
    type: str = owned("ffmpeg")  # shake | rgb_split | light_leak | exposure_pulse
    start_f: int = owned("ffmpeg")
    end_f: int = owned("ffmpeg")
    intensity: float = owned("ffmpeg")


class TitleEvent(_Strict):
    id: str
    text: str = owned("remotion")
    start_f: int = owned("remotion")
    end_f: int = owned("remotion")
    role: str = owned("remotion", default="hook")
    layer: str = owned("remotion", default="front")  # front = over everything; behind = under the person (matte)


class FlashEvent(_Strict):
    id: str
    at_f: int = owned("remotion")  # output frame of the cut; the flash peaks here
    frames: int = owned("remotion")
    color: str = owned("remotion", default="", exclude_if=_empty)  # "" = white (P2: a colour flash)


class BackdropEvent(_Strict):
    """The base picture under a card or motion element, blurred and/or dimmed while it is on (P2)."""

    id: str  # the graphic's or motion element's id
    start_f: int = owned("ffmpeg")
    end_f: int = owned("ffmpeg")
    mode: str = owned("ffmpeg")  # blur | dim | blur_dim
    ramp_f: int = owned("ffmpeg")  # eased in over the first ramp_f frames, out over the last


class CutoutEvent(_Strict):
    """A speaker cut-out window (P2, reel.cutout): the person matte from the rendered base over a new background."""

    id: str
    start_f: int = owned("ffmpeg")
    end_f: int = owned("ffmpeg")
    background: str = owned("ffmpeg")  # color | gradient | blur | dark | broll | original
    color: str = owned("ffmpeg", default="")  # colour / gradient: first colour
    color2: str = owned("ffmpeg", default="")  # gradient: second colour
    asset: str = owned("ffmpeg", default="")  # broll: timeline asset id
    src_in_us: int = owned("ffmpeg", default=0)  # broll: start in the clip


class PipEvent(_Strict):
    id: str
    uri: str = owned("remotion")  # b-roll mezzanine, relative to the workspace (served as the public dir)
    start_f: int = owned("remotion")
    end_f: int = owned("remotion")
    src_in_us: int = owned("remotion", default=0)
    corner: str = owned("remotion", default="top_right")


class GraphicEvent(_Strict):
    id: str
    kind: str = owned("remotion")
    start_f: int = owned("remotion")
    end_f: int = owned("remotion")
    text: str = owned("remotion", default="")
    emoji: str = owned("remotion", default="")
    value: float = owned("remotion", default=0.0)
    style: str = owned("remotion", default="")
    position: str = owned("remotion", default="")
    x: float = owned("remotion", default=-1.0)
    y: float = owned("remotion", default=-1.0)
    accent: str = owned("remotion", default="#FFD400")  # brand accent, else the caption emphasis colour
    uri: str = owned("remotion", default="")  # logo file, relative to the workspace
    count_end_f: int = owned("remotion", default=0)  # counter: frame where it reaches its value (the number is spoken); 0 = default pace


class MotionBox(_Strict):
    """Where a motion element can paint during [start_f, end_f), normalised to the output frame (the QA masks use it; the
    kit draws inside it)."""

    start_f: int = owned("remotion")
    end_f: int = owned("remotion")
    x: float = owned("remotion")
    y: float = owned("remotion")
    w: float = owned("remotion")
    h: float = owned("remotion")


class StackMark(_Strict):
    """A `mark` drawn on one word of a kinetic_stack (lowered into the stack's event, like keyword_swap into a caption word)."""

    id: str  # the plan's mark id (the stroke's seed)
    word: int = owned("remotion")  # index into the stack's words
    at_f: int = owned("remotion")  # the stroke starts here (its word is said)
    mark: str = owned("remotion")  # highlight | strike | underline | circle | box
    color: str = owned("remotion")


class MotionEvent(_Strict):
    """A motion-track element (FinishPlan.motion) on output frames, drawn by renderer/src/kit/<kind>.tsx.

    number_tiles: tile i pops in the band on reveal_f[i] and docks into the tracker (upper band) on dock_f[i]; tracker segment
    i fills from reveal_f[i] to reveal_f[i + 1] (the last to end_f). kinetic_stack: word k lands on reveal_f[k] (empty: a
    fixed stagger from start_f)."""

    id: str
    kind: str = owned("remotion")
    start_f: int = owned("remotion")
    end_f: int = owned("remotion")
    band: str = owned("remotion")
    style: str = owned("remotion", default="")
    text: str = owned("remotion", default="")
    items: list[str] = owned("remotion", default_factory=list)
    reveal_f: list[int] = owned("remotion", default_factory=list)
    dock_f: list[int] = owned("remotion", default_factory=list)
    icon: str = owned("remotion", default="")
    mark: str = owned("remotion", default="")
    color: str = owned("remotion", default="")  # the colour of its colour role (hex)
    accent: str = owned("remotion", default="#FFD400")  # brand accent, else the caption emphasis colour
    count: int = owned("remotion", default=0)
    boxes: list[MotionBox] = owned("remotion", default_factory=list)
    hero: bool = owned("remotion", default=False)  # kinetic_stack on the hook or payoff line: the reel's biggest type
    marks: list[StackMark] = owned("remotion", default_factory=list, exclude_if=_empty)  # kinetic_stack: marks on its words


class SceneWord(_Strict):
    """A spoken word inside a designed scene: its frames relative to the scene's first frame."""

    text: str = owned("ffmpeg")
    f: int = owned("ffmpeg")  # said from this frame …
    end_f: int = owned("ffmpeg")  # … to this one
    key: bool = owned("ffmpeg", default=False)  # one of the scene's key words (drawn huge / marked)


class SceneEvent(_Strict):
    """A full-screen designed scene (FinishPlan.scenes, coverage-first): an opaque picture clip rendered by the scene kit
    (renderer/src/scenes) from these fields, cached by their hash as `asset`'s file, and laid on the picture track as the
    video clip `sc_<id>` over [start_f, end_f). Owned by ffmpeg: it is part of the BASE picture (the voice carries on)."""

    id: str
    kind: str = owned("ffmpeg")
    start_f: int = owned("ffmpeg")
    end_f: int = owned("ffmpeg")
    asset: str = owned("ffmpeg")  # the timeline asset holding its rendered file
    text: str = owned("ffmpeg", default="")
    items: list[str] = owned("ffmpeg", default_factory=list)
    reveal_f: list[int] = owned("ffmpeg", default_factory=list)  # relative to start_f
    value: float = owned("ffmpeg", default=0.0)
    count_f: int = owned("ffmpeg", default=0)  # stat_scene: where the count lands (relative), the word that says the number
    style: str = owned("ffmpeg", default="dark")
    color: str = owned("ffmpeg", default="")  # the key words' colour
    accent: str = owned("ffmpeg", default="#FFD400")
    words: list[SceneWord] = owned("ffmpeg", default_factory=list)
    index: int = owned("ffmpeg", default=0)  # its place among the reel's scenes (layout variety: alternating sides, drift)
    # custom_scene (reel.design): the hash of the scene's own code (design/<id>.tsx), the reel's look and the icons it was
    # given. All three are part of the pixels, so they are part of the file's name. Left out for kit scenes
    code: str = owned("ffmpeg", default="", exclude_if=_empty)
    look: dict = owned("ffmpeg", default_factory=dict, exclude_if=_empty)
    icons: list[str] = owned("ffmpeg", default_factory=list, exclude_if=_empty)


class Timeline(_Strict):
    schema_version: int = 1
    fps: str  # "num/den"
    width: int
    height: int
    duration_f: int
    assets: dict[str, Asset]
    video: list[VideoClip]
    audio: list[AudioClip]
    transitions: list[TransitionEvent] = Field(default_factory=list)
    ducking: list[Ducking] = Field(default_factory=list)
    grade: Grade = Field(default_factory=Grade)
    captions: CaptionTrack | None = None
    titles: list[TitleEvent] = Field(default_factory=list)
    flashes: list[FlashEvent] = Field(default_factory=list)
    pips: list[PipEvent] = Field(default_factory=list)
    effects: list[EffectEvent] = Field(default_factory=list)
    graphics: list[GraphicEvent] = Field(default_factory=list)
    motion: list[MotionEvent] = Field(default_factory=list, exclude_if=_empty)  # left out of the JSON when empty
    backdrops: list[BackdropEvent] = Field(default_factory=list, exclude_if=_empty)  # P2; left out when empty
    cutouts: list[CutoutEvent] = Field(default_factory=list, exclude_if=_empty)  # P2; left out when empty
    # coverage-first: designed full-screen scenes on the picture track (reel.scene_kit); left out when empty. Not called
    # `scenes`: that name is the perception scene-cut dict everywhere in the renderers
    designed: list[SceneEvent] = Field(default_factory=list, exclude_if=_empty)
    plan_ref: dict[str, str] = Field(default_factory=dict)  # file hashes of the plans compiled


def field_owners(model: type[BaseModel] = Timeline, prefix: str = "") -> dict[str, str]:
    """Flatten owner tags: {'video[].at_f': 'ffmpeg', 'captions.pages': 'remotion', ...}."""
    out: dict[str, str] = {}
    for name, f in model.model_fields.items():
        extra = f.json_schema_extra if isinstance(f.json_schema_extra, dict) else {}
        if "owner" in extra:
            out[f"{prefix}{name}"] = extra["owner"]
        ann = f.annotation
        for sub in (VideoClip, AudioClip, Ducking, Grade, TransitionEvent, CaptionTrack, CaptionPage, CaptionWord, TitleEvent, FlashEvent, PipEvent,
                    EffectEvent, GraphicEvent, MotionEvent, MotionBox, StackMark, BackdropEvent, CutoutEvent, SceneEvent, SceneWord):
            if ann is sub or (getattr(ann, "__args__", None) and sub in ann.__args__):
                out.update(field_owners(sub, f"{prefix}{name}[]."))
    return out


REMOTION_FIELDS = ("captions", "titles", "flashes", "pips", "graphics", "motion")
FFMPEG_FIELDS = ("assets", "video", "audio", "transitions", "ducking", "grade", "effects", "backdrops", "cutouts", "designed")


def part(tl: Timeline, fields: tuple[str, ...]) -> dict:
    """The slice of the timeline one renderer reads (for input hashes: a caption-only change
    must not re-render the base). Fields left out of the JSON when empty (motion) stay out: old hashes unchanged."""
    d = tl.model_dump(mode="json")
    return {k: d[k] for k in ("fps", "width", "height", "duration_f", *fields) if k in d}
