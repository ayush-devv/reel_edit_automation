"""What the Reviewer returns (ADR-0021, ADR-0030): a fresh-context check of the finished reel."""

from __future__ import annotations

from enum import Enum

from pydantic import BaseModel, ConfigDict


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Severity(str, Enum):
    blocker = "blocker"  # a client would reject the reel
    major = "major"  # clearly below a pro edit; should be fixed before sending
    minor = "minor"  # polish


class Category(str, Enum):
    hook = "hook"
    story = "story"
    pacing = "pacing"
    captions = "captions"
    visual = "visual"
    audio = "audio"
    brand = "brand"


class FixTarget(str, Enum):
    story = "story"  # which lines are kept / their order
    finish = "finish"  # captions, punch-ins, title, look, transitions, SFX, music
    owner = "owner"  # cannot be fixed by re-editing (footage, missing info)


class Confidence(str, Enum):
    """How the Reviewer knows (priorities-design §4). Only `seen` / `measured` blockers and majors put a reel on Hold."""
    seen = "seen"  # visible or audible in a contact sheet, cut strip or the read-back
    measured = "measured"  # rests on a number in qa/review_input.md (sound level, pixel box, count, timing)
    inferred = "inferred"  # reasoned, with nothing in the frames, strips or numbers showing it


class ReviewIssue(_Strict):
    id: str
    severity: Severity
    category: Category
    at: str  # timecode "m:ss.ss" from the contact sheets / read-back, or "" for the whole reel
    problem: str
    fix_target: FixTarget
    fix: str  # concrete instruction for the Editor (or the owner)
    # Defaults only load reviews written before these fields existed (decide.schema makes them required for Claude);
    # a missing confidence counts as "seen", so those reviews keep today's verdict.
    evidence: str = ""  # which strip, frame or measurement it rests on, e.g. "qa/cuts/cut_004.png, out level −22 dB"
    confidence: Confidence = Confidence.seen


class RubricCheck(_Strict):
    id: str  # a criterion id from plan/rubric.json, exactly as given
    met: bool
    evidence: str  # what in the reel shows it (timecode + what is seen/heard), or why not


class Review(_Strict):
    sendable: bool  # would a demanding client accept this reel as is?
    summary: str
    issues: list[ReviewIssue]
    strengths: list[str]
    rubric: list[RubricCheck] = []  # 3b.1: one answer per fixed criterion (older reviews have none)


# ---- the creative critic (coverage-first): taste notes for styles with `creative_review` on. They never hold a reel and
# never drive an automatic revision (quality-harness v2: taste is evidence for the owner and for engine changes, not a
# self-revision trigger). Stored apart from review.json (qa/creative.json), so Review itself is unchanged for every reel.


class CreativeAspect(str, Enum):
    show_dont_tell = "show_dont_tell"  # is each line shown (a scene, b-roll, the right moment on the speaker), not just captioned?
    hook_visual = "hook_visual"  # does the opening picture land within 1 s?
    rhythm_variety = "rhythm_variety"  # visual rhythm; no three identical scenes or treatments in a row
    design_system = "design_system"  # one consistent system: type, colour, motion language
    motion_quality = "motion_quality"  # easing, entrances, no static frame held longer than the style allows
    scene_fit = "scene_fit"  # does each scene fit what the line means?
    clutter = "clutter"  # too much at once, competing focal points


class CreativeNote(_Strict):
    id: str
    aspect: CreativeAspect
    at: str  # "m:ss.ss" (or a range "m:ss.ss–m:ss.ss"), "" for the whole reel
    note: str  # what a pro editor would say, concretely
    evidence: str  # the contact sheet / strip and timecode it rests on
    suggestion: str  # what would make it better (for the owner and the engine; never applied automatically)
    good: bool  # true = this works and should be kept; false = a weakness


class CreativeReview(Review):
    """The Reviewer's answer when the style asks for the creative critic: the usual review plus taste notes."""

    creative_summary: str  # two or three sentences: how close is this to the style's references, and the biggest gap
    creative: list[CreativeNote]
