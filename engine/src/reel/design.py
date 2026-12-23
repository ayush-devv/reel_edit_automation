"""Directed scenes: design each cutaway for the line it shows (docs/architecture/directed-edit.md).

The kit scenes (reel.scene_kit: five layouts) made every reel look like the kit. A directed reel's scenes are
`custom_scene`s: the Editor writes a visual idea per line (`Scene.concept`), and this stage turns each idea into its own
picture, in three roles:

  Art Director   one call per reel: the reel's look (one colour system, three faces, grain), its visual motif and motion
                 language, and a shot script per scene (what is on screen, what moves on which word, how it hands over).
  Scene Designer one session per scene: writes the scene as a React/Remotion component against the studio kit
                 (renderer/src/studio). The engine checks the code (imports, banned calls), bundles it, renders stills and
                 feeds build errors back (≤ BUILD_FIXES rounds).
  Design Critic  one call per round on the rendered stills: per scene pass / fix with reasons against a fixed rubric; a
                 "fix" goes back to that scene's designer with its own stills (visually grounded repair, ≤ CRITIC_ROUNDS).

Output: design/<scene id>.tsx, design/manifest.json (look, per scene: status, code hash, sound cues, icons, score). Compile
reads the manifest: a scene that is "ok" renders from its code; any other falls back to the kit's type_scene of its key
words, so a reel never fails on design.

Claude writes code here, which no other stage allows. It is contained: the code may import only react, remotion, a few
@remotion packages and the studio kit; no network, filesystem, timers, randomness without a seed or DOM access (checked
before bundling); it runs only inside Remotion's headless browser, and what leaves is pixels.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from reel import claude_call, config, scene_kit
from reel.workspace import Workspace, atomic_write_bytes, atomic_write_json, tmp_path_for

log = logging.getLogger(__name__)

DIR = "design"
COMPOSITION = "Directed"
PERSONAS = Path(__file__).parent / "personas"
AD_PERSONA, DESIGNER_PERSONA, CRITIC_PERSONA = PERSONAS / "art_director.md", PERSONAS / "scene_designer.md", PERSONAS / "design_critic.md"
KIT_API = config.KNOWLEDGE_DIR / "studio_kit_api.md"
EXAMPLES = config.KNOWLEDGE_DIR / "studio_examples"
MODEL = os.environ.get("REEL_DESIGN_MODEL") or "claude-fable-5-2"  # the design roles; plans stay on claude_call.DEFAULT_MODEL
AD_EFFORT, DESIGNER_EFFORT, CRITIC_EFFORT = "high", "high", "high"
BUILD_FIXES = 2  # rounds a designer gets to make its code pass the checks, bundle and render
CRITIC_ROUNDS = 2  # critique → repair rounds on the rendered stills
PASS_SCORE = 8  # the critic's bar (1–10) for a scene to stand without a fix
WORKERS = 3  # scenes designed at once
CODE_MAX = 40_000
STILLS_MAX = 6
STUDIO_IMPORT = "@studio"
ALLOWED_IMPORTS = {"react", "remotion", STUDIO_IMPORT, "@remotion/paths", "@remotion/shapes", "@remotion/noise", "@remotion/layout-utils"}
BANNED = [
    (r"\bfetch\s*\(|XMLHttpRequest|WebSocket|EventSource|navigator\.", "no network"),
    (r"\brequire\s*\(|\bimport\s*\(|\beval\s*\(|new\s+Function\b", "no dynamic code"),
    (r"\bprocess\.|\bglobalThis\b|\bwindow\.|\bdocument\.|localStorage|sessionStorage|indexedDB", "no globals or DOM access"),
    (r"Math\.random|Date\.now|new\s+Date\b|performance\.now", "no clock or unseeded randomness: use the frame, rnd(seed) or drift(seed, frame)"),
    (r"setTimeout|setInterval|requestAnimationFrame|useEffect|useLayoutEffect|useState|delayRender", "no timers, effects or state: a frame is a pure function of useCurrentFrame()"),
    (r"https?://|staticFile|<\s*(Video|OffthreadVideo|Audio|IFrame|Html5Video|Html5Audio)\b|dangerouslySetInnerHTML|<\s*script", "no external media, files or raw HTML"),
    (r"@keyframes|\banimation\s*:|\btransition\s*:", "no CSS animation or transition: the renderer captures single frames; drive everything from the frame"),
]
CUE_ROLES = ("land", "turn", "note", "scratch", "whoosh", "rise", "tick", "sparkle")
DISPLAY_FACES = ("Anton", "Bebas Neue", "Inter", "Plus Jakarta Sans", "Playfair Display", "Instrument Serif")
BODY_FACES = ("Inter", "Plus Jakarta Sans")
SERIF_FACES = ("Instrument Serif", "Playfair Display", "Caveat")
HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class DesignError(RuntimeError):
    pass


# ------------------------------------------------------------------ what Claude returns


class _S(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Look(_S):
    bg: str  # "#RRGGBB": the base background
    bg2: str  # a second background tone
    ink: str  # main text colour on bg
    muted: str  # secondary text colour ("#RRGGBB")
    accent: str  # the one accent
    accent2: str  # the counter-accent (problem / contrast), used sparingly
    display: str  # one of DISPLAY_FACES
    body: str  # one of BODY_FACES
    serif: str  # one of SERIF_FACES
    grain: float  # 0–1


class SceneDirection(_S):
    id: str
    shot: str  # the shot script: what is on screen, what moves on which word, how it arrives and leaves
    icons: list[str]  # icon ids (lucide:… / ph:…) the scene may draw, or []
    continuity: str  # how it picks up from the picture before it and hands over to the one after


class ArtDirection(_S):
    concept: str  # the reel's visual idea in one or two sentences
    motif: str  # the recurring element that makes the scenes one film
    motion: str  # the motion language: how things arrive, move and leave
    look: Look
    scenes: list[SceneDirection]


class Cue(_S):
    role: str  # one of CUE_ROLES
    at: str  # "start" or a word said in the scene
    nth: int  # which occurrence of that word (0 = first)
    offset_ms: int  # after the anchor (0 = on it)


class SceneCode(_S):
    code: str  # the whole scene file (TSX)
    cues: list[Cue]  # one per visible move that should be heard
    notes: str  # what the scene shows, in a sentence


class SceneVerdict(_S):
    id: str
    verdict: Literal["pass", "fix"]
    score: int  # 1–10
    issues: list[str]  # each names the still it rests on
    fix: str  # what to change, concretely ("" for a pass)


class Critique(_S):
    summary: str
    scenes: list[SceneVerdict]


# ------------------------------------------------------------------ checks (code, not taste)


def _lum(hex_: str) -> float:
    h = hex_.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    lin = lambda c: c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4  # noqa: E731
    return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def look_issues(look: Look) -> list[str]:
    out = []
    for k in ("bg", "bg2", "ink", "muted", "accent", "accent2"):
        if not HEX.match(getattr(look, k)):
            out.append(f"look.{k} = {getattr(look, k)!r} is not a #RRGGBB colour.")
    if out:
        return out
    if look.display not in DISPLAY_FACES:
        out.append(f"look.display {look.display!r} is not bundled: use one of {list(DISPLAY_FACES)}.")
    if look.body not in BODY_FACES:
        out.append(f"look.body {look.body!r} is not bundled: use one of {list(BODY_FACES)}.")
    if look.serif not in SERIF_FACES:
        out.append(f"look.serif {look.serif!r} is not bundled: use one of {list(SERIF_FACES)}.")
    if contrast(look.ink, look.bg) < 7:
        out.append(f"look.ink on look.bg has contrast {contrast(look.ink, look.bg):.1f}: text must read on a phone outdoors (≥ 7).")
    if contrast(look.accent, look.bg) < 3:
        out.append(f"look.accent on look.bg has contrast {contrast(look.accent, look.bg):.1f} (≥ 3 needed: it carries key words).")
    if not 0 <= look.grain <= 1:
        out.append("look.grain must be 0–1.")
    return out


def code_issues(code: str) -> list[str]:
    """What a scene file may not do, checked before anything is bundled."""
    out = []
    if len(code) > CODE_MAX:
        out.append(f"The file is {len(code)} characters (limit {CODE_MAX}): simplify.")
    mods = re.findall(r"""^\s*import\s+(?:[^'"]*?\s+from\s+)?['"]([^'"]+)['"]""", code, flags=re.M)
    for m in mods:
        if m not in ALLOWED_IMPORTS:
            out.append(f"import from {m!r} is not allowed: only {sorted(ALLOWED_IMPORTS)}.")
    if STUDIO_IMPORT not in mods:
        out.append(f'The scene must build on the studio kit: import from "{STUDIO_IMPORT}" (Shot at least).')
    if not re.search(r"export\s+default\s+function\s+\w+\s*\(\s*\)", code):
        out.append("The file must `export default function Scene() { … }` (no props: everything comes from useScene()).")
    if "<Shot" not in code:
        out.append("The scene must return exactly one <Shot> as its root (background, camera push, vignette, grain).")
    for pat, why in BANNED:
        hit = re.search(pat, code)
        if hit:
            out.append(f"`{hit.group(0)}` is not allowed ({why}).")
    return out


def cue_issues(cues: list[Cue], words: list[dict]) -> list[str]:
    said = {_bare(w["text"]) for w in words}
    out = []
    for n, c in enumerate(cues):
        if c.role not in CUE_ROLES:
            out.append(f"cues[{n}].role {c.role!r} is not one of {list(CUE_ROLES)}.")
        if c.at != "start" and _bare(c.at) not in said:
            out.append(f"cues[{n}].at {c.at!r} is not 'start' or a word said in this scene.")
    if len(cues) > 8:
        out.append(f"{len(cues)} cues in one scene is noise: keep the ≤ 8 moves that matter.")
    return out


def _bare(t: str) -> str:
    return re.sub(r"[^\w%$€£₹']+", "", t.lower())


# ------------------------------------------------------------------ rendering (the scene's own bundle)


def _work_root() -> Path:
    from reel import overlay

    return overlay.RENDERER_DIR / ".directed"


def _remotion(args: list[str], timeout_s: int = 900) -> subprocess.CompletedProcess:
    from reel import overlay

    if not overlay.available():
        raise DesignError(f"Remotion renderer not installed: run `npm ci` in {overlay.RENDERER_DIR}")
    return subprocess.run([str(overlay.REMOTION_BIN), *args], cwd=overlay.RENDERER_DIR, capture_output=True, text=True, timeout=timeout_s,
                          env=overlay.render_env())


def _err(proc: subprocess.CompletedProcess) -> str:
    text = (proc.stderr or "") + "\n" + (proc.stdout or "")
    text = re.sub(r"\x1b\[[0-9;]*m", "", text)
    lines = [ln for ln in text.splitlines() if ln.strip() and "node_modules" not in ln]
    return "\n".join(lines)[-1800:]


def code_sha(code: str) -> str:
    return hashlib.sha256(code.encode()).hexdigest()[:16]


def materialise(key: str, sid: str, code: str) -> Path:
    """The scene's entry folder inside the renderer (so its imports resolve against the renderer's node_modules): the
    scene file with the kit import pointed at renderer/src/studio, and a three-line entry that registers it."""
    d = _work_root() / key / f"{re.sub(r'[^A-Za-z0-9_-]', '_', sid)}_{code_sha(code)}"
    d.mkdir(parents=True, exist_ok=True)
    (d / "scene.tsx").write_text(re.sub(r"""(['"])@studio\1""", '"../../../src/studio"', code))
    (d / "index.tsx").write_text('import { registerRoot } from "remotion";\nimport "../../../src/fonts";\n'
                                 'import { directedRoot } from "../../../src/studio/root";\nimport Scene from "./scene";\n\n'
                                 "registerRoot(directedRoot(Scene));\n")
    return d


def bundle(entry_dir: Path) -> Path:
    out = entry_dir / "bundle"
    if (out / "index.html").exists():
        return out
    from reel import overlay

    proc = _remotion(["bundle", str((entry_dir / "index.tsx").relative_to(overlay.RENDERER_DIR)), f"--out-dir={out}", "--log=error"])
    if proc.returncode != 0 or not (out / "index.html").exists():
        shutil.rmtree(out, ignore_errors=True)
        raise DesignError(f"the scene does not compile:\n{_err(proc)}")
    return out


def still(bundle_dir: Path, props_file: Path, frame: int, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    proc = _remotion(["still", str(bundle_dir), COMPOSITION, str(out), f"--frame={frame}", f"--props={props_file}", "--gl=angle", "--log=error",
                      "--image-format=jpeg", "--jpeg-quality=88", "--overwrite"], timeout_s=300)
    if proc.returncode != 0 or not out.exists():
        raise DesignError(f"frame {frame} does not render:\n{_err(proc)}")


def directed_props(scene: dict, fps: float, width: int, height: int, look: dict, icons: list[str]) -> dict:
    """What a directed scene's component reads (renderer/src/studio DirectedProps). Icons arrive as data: URIs, drawn once
    in the look's ink and once in its accent (no network at render)."""
    from reel.motion import icon_uri

    uris = {i: {"ink": icon_uri(i, look.get("ink") or "#FFFFFF") or "", "accent": icon_uri(i, look.get("accent") or "#FFD400") or ""} for i in icons}
    dur = int(scene["duration_f"])
    return {"fps": fps, "width": width, "height": height, "duration_f": dur, "look": look,
            "scene": {k: scene[k] for k in ("id", "text", "items", "reveal_f", "value", "words", "index")}, "icons": uris}


def render_final(root: Path, ev, p: dict, out: Path, timeout_s: int = 1200) -> float:
    """Render a custom scene event to the opaque ProRes clip the base lays on the picture track (reel.scene_kit.ensure).
    The code is the workspace's design/<id>.tsx and must be the code the timeline names (its hash)."""
    src = root / DIR / f"{ev.id}.tsx"
    if not src.exists():
        raise DesignError(f"scene {ev.id}: {src} is missing (re-run the design stage)")
    code = src.read_text()
    if code_sha(code) != ev.code:
        raise DesignError(f"scene {ev.id}: design/{ev.id}.tsx is not the code the timeline was compiled with (re-run compile)")
    issues = code_issues(code)
    if issues:
        raise DesignError(f"scene {ev.id}: the code fails the checks: {issues[0]}")
    entry = materialise(_key(root), ev.id, code)
    b = bundle(entry)
    sc = {**p["scene"], "duration_f": p["duration_f"]}
    props = directed_props(sc, p["fps"], p["width"], p["height"], sc.get("look") or {}, sc.get("icons") or [])
    out.parent.mkdir(parents=True, exist_ok=True)
    props_file = out.with_suffix(".props.json")
    atomic_write_json(props_file, props)
    tmp = tmp_path_for(out)
    t0 = time.time()
    proc = _remotion(["render", str(b), COMPOSITION, str(tmp), f"--props={props_file}", "--codec=prores", "--prores-profile=hq",
                      "--pixel-format=yuv422p10le", "--image-format=jpeg", "--jpeg-quality=95", "--gl=angle", "--log=error", "--overwrite"], timeout_s)
    props_file.unlink(missing_ok=True)
    if proc.returncode != 0:
        tmp.unlink(missing_ok=True)
        raise DesignError(f"scene {ev.id} render failed ({proc.returncode}):\n{_err(proc)}")
    tmp.replace(out)
    shutil.rmtree(entry, ignore_errors=True)
    return round(time.time() - t0, 1)


def _key(root: Path) -> str:
    return hashlib.sha1(str(Path(root).resolve()).encode()).hexdigest()[:12]


def still_frames(scene: dict) -> list[int]:
    """Frames worth judging: the arrival, each key word / beat a few frames after it lands, the middle, the last look."""
    dur = int(scene["duration_f"])
    want = [3, dur // 2, dur - 3]
    want += [w["f"] + 6 for w in scene["words"] if w.get("key")]
    want += [f + 6 for f in scene.get("reveal_f") or []]
    frames = sorted({min(max(0, f), dur - 1) for f in want})
    while len(frames) > STILLS_MAX:  # drop the frame closest to a neighbour
        gaps = [(frames[i + 1] - frames[i - 1], i) for i in range(1, len(frames) - 1)]
        frames.pop(min(gaps)[1])
    return frames


def render_stills(root: Path, scene: dict, code: str, props: dict, round_n: int) -> tuple[list[str], str]:
    """Bundle the scene and render its judging frames into design/stills/. Returns (still paths, contact sheet path),
    relative to the workspace."""
    from reel import tools

    entry = materialise(_key(root), scene["id"], code)
    b = bundle(entry)
    d = root / DIR / "stills"
    d.mkdir(parents=True, exist_ok=True)
    props_file = entry / "props.json"
    props_file.write_text(json.dumps(props))
    paths = []
    for f in still_frames(scene):
        out = d / f"{scene['id']}_r{round_n}_f{f:04d}.jpg"
        still(b, props_file, f, out)
        paths.append(out)
    sheet = d / f"{scene['id']}_r{round_n}_sheet.jpg"
    args = ["-y"]
    for p in paths:
        args += ["-i", str(p)]
    n = len(paths)
    graph = "".join(f"[{i}:v]scale=432:-2,pad=iw+8:ih:4:0:black[s{i}];" for i in range(n)) + "".join(f"[s{i}]" for i in range(n)) + f"hstack=inputs={n}"
    tools.ffmpeg([*args, "-filter_complex", graph, "-frames:v", "1", "-q:v", "3", str(sheet)] if n > 1 else [*args, "-vf", "scale=432:-2", "-frames:v", "1", str(sheet)])
    rel = lambda p: str(p.relative_to(root))  # noqa: E731
    return [rel(p) for p in paths], rel(sheet)


# ------------------------------------------------------------------ context (what each role reads)


def _secs(f: int, fps: float) -> str:
    return f"{f / fps:.2f}s"


def scene_table(tl, fin, story, words_by) -> list[dict]:
    """One record per custom scene of the provisional timeline: frames, words (relative), the Editor's concept, neighbours."""
    fps = float(tl.fps.split("/")[0]) / float(tl.fps.split("/")[1])
    plan = {s.id: s for s in fin.scenes}
    out = []
    evs = sorted(tl.designed, key=lambda e: e.start_f)
    cutaways = sorted([(c.at_f, c.at_f + c.dur_f, c.id) for c in tl.video if c.id.startswith(("sc_", "br_"))])
    for ev in evs:
        if ev.kind != scene_kit.CUSTOM:
            continue
        s = plan[ev.id]
        before = next((cid for a, b, cid in reversed(cutaways) if b == ev.start_f), None)
        after = next((cid for a, b, cid in cutaways if a == ev.end_f), None)
        out.append({"id": ev.id, "start_f": ev.start_f, "end_f": ev.end_f, "duration_f": ev.end_f - ev.start_f, "fps": fps,
                    "text": ev.text, "items": ev.items, "reveal_f": ev.reveal_f, "value": ev.value, "index": ev.index,
                    "words": [w.model_dump(mode="json") for w in ev.words], "concept": s.concept.strip(), "reason": s.reason.strip(),
                    "before": "the speaker on camera" if before is None else ("b-roll" if before.startswith("br_") else f"scene {before[3:]}"),
                    "after": "the speaker on camera" if after is None else ("b-roll" if after.startswith("br_") else f"scene {after[3:]}")})
    return out


def _words_line(sc: dict) -> str:
    return " ".join(f"{w['text']}" for w in sc["words"])


def write_brief(ws, inp, tl, story, scenes: list[dict]) -> None:
    """design/brief.md: the reel and its scenes, for the Art Director and the Critic."""
    fps = scenes[0]["fps"] if scenes else 30.0
    style = inp.style
    L = ["# Design brief: this reel's directed scenes", "",
         f"Reel: {tl.width}×{tl.height}, {tl.duration_f / fps:.1f} s at {fps:.2f} fps. House style: `{getattr(style, 'name', '—')}`.",
         "The cut as the viewer will see it is in `plan/story_readback.txt`; what the footage looks like (palette, setting) is in "
         "`tables/summary.md` and the contact sheets listed in `tables/sheets.json`. Read them first.", "",
         "Platform safe zone (text must stay inside; backgrounds bleed): top 220 px, bottom 420 px, left 60 px, right 130 px. "
         "The reading column is x 130–950.", "",
         f"## The scenes ({len(scenes)}), in reel order", "",
         "Each replaces the speaker's camera full-screen while the voice carries on. The overlay captions are hidden over a scene, so the "
         "scene itself must carry the words that matter. Times are from the reel's start.", ""]
    for sc in scenes:
        L += [f"### {sc['id']}  ·  {_secs(sc['start_f'], fps)} → {_secs(sc['end_f'], fps)}  ({sc['duration_f'] / fps:.1f} s, {sc['duration_f']} frames)",
              f"- comes after: {sc['before']} · followed by: {sc['after']}",
              f"- said: “{_words_line(sc)}”",
              f"- key words (said): {sc['text'] or '—'}",
              f"- the Editor's visual idea: {sc['concept'] or '—'}",
              f"- why this line gets a scene: {sc['reason'] or '—'}", ""]
    atomic_write_bytes(ws.path(DIR, "brief.md"), "\n".join(L).encode())


def write_scene_brief(ws, sc: dict, art: ArtDirection, direction: SceneDirection) -> None:
    fps = sc["fps"]
    L = [f"# Scene {sc['id']}: your brief", "",
         f"Length: **{sc['duration_f']} frames** ({sc['duration_f'] / fps:.2f} s) at {fps:.2f} fps, 1080×1920. Frame 0 is the hard cut in; "
         f"the last frame cuts to: {sc['after']}. Before you: {sc['before']}.", "",
         "## The reel's design system (every scene of the reel shares it)",
         f"- concept: {art.concept}", f"- motif: {art.motif}", f"- motion language: {art.motion}",
         f"- look (also in `useScene().look`): `{json.dumps(art.look.model_dump())}`", "",
         "## Your shot (from the Art Director)", direction.shot, "", f"Continuity: {direction.continuity}", "",
         "## The words said over it, with the frame each is said on (relative to your frame 0)",
         "| # | word | frame | until | key |", "|---|---|---|---|---|"]
    L += [f"| {i} | {w['text']} | {w['f']} | {w['end_f']} | {'key' if w['key'] else ''} |" for i, w in enumerate(sc["words"])]
    L += ["", "Never hard-code these frames: read them with `at(\"word\")` / `at(index)` so a re-cut re-times the scene. They are here so you can "
          "plan the pacing.",
          f"Beats the Editor named (`beat(i)`): {sc['reveal_f'] or 'none'}.",
          f"Icons you may draw with `<Icon id=…>`: {direction.icons or 'none'}.", "",
          "## Read before writing", "- `design/kit_api.md`: the studio kit (everything you may import)",
          "- `design/examples/`: two finished scenes (how the kit is used; not layouts to copy)", ""]
    atomic_write_bytes(ws.path(DIR, f"{sc['id']}.brief.md"), "\n".join(L).encode())


def copy_kit_docs(ws) -> None:
    atomic_write_bytes(ws.path(DIR, "kit_api.md"), KIT_API.read_bytes())
    if EXAMPLES.is_dir():
        for f in sorted(EXAMPLES.glob("*.tsx")):
            atomic_write_bytes(ws.path(DIR, "examples", f.name), f.read_bytes())


# ------------------------------------------------------------------ the three roles


def _schema(model) -> dict:
    from reel.decide import schema

    return schema(model)


class _Budget:
    def __init__(self) -> None:
        self.calls, self.cost = 0, 0.0

    def add(self, res) -> None:
        self.calls += 1
        self.cost += res.cost_usd or 0.0


def art_direction(ws, caller, scenes: list[dict], budget: _Budget) -> ArtDirection:
    ids = [s["id"] for s in scenes]
    prompt = ("Art-direct this reel's directed scenes. Read design/brief.md, then the files it names. Return the reel's look, its visual "
              f"concept, motif and motion language, and one shot script per scene, for exactly these ids in this order: {ids}.")
    session, feedback = None, None
    for _ in range(3):
        res = caller(feedback or prompt, _schema(ArtDirection), cwd=ws.root, persona_file=AD_PERSONA, model=MODEL, effort=AD_EFFORT, resume=session,
                     log_file=ws.path("log", "runs.jsonl"), label="design.art_direction")
        budget.add(res)
        session = res.session_id
        art = ArtDirection.model_validate(res.data)
        issues = look_issues(art.look)
        if [s.id for s in art.scenes] != ids:
            issues.append(f"scenes must be exactly {ids} in that order (got {[s.id for s in art.scenes]}).")
        from reel.motion import icon_uri

        for s in art.scenes:
            bad = [i for i in s.icons if icon_uri(i) is None]
            if bad:
                issues.append(f"scene {s.id}: icons {bad} are not real ids (lucide:<name> or ph:<name>); use real ones or drop them.")
            if len(s.shot.strip()) < 120:
                issues.append(f"scene {s.id}: the shot script is too thin to build from. Say what is on screen, what moves on which word, how it enters and leaves.")
        if not issues:
            return art
        feedback = "Fix these and return the whole result again:\n- " + "\n- ".join(issues)
    raise DesignError("art direction did not pass its checks: " + "; ".join(issues))


class _SceneJob:
    """One scene's designer session: code, cues, stills, and the last version that built."""

    def __init__(self, sc: dict, direction: SceneDirection, look: dict) -> None:
        self.sc, self.direction, self.look = sc, direction, look
        self.session: str | None = None
        self.good: dict | None = None  # {"code", "cues", "notes", "stills", "sheet", "round"}
        self.round = 0
        self.error: str | None = None
        self.score: int | None = None
        self.verdict: str | None = None
        self.history: list[dict] = []

    @property
    def id(self) -> str:
        return self.sc["id"]

    def props(self) -> dict:
        return directed_props(self.sc, self.sc["fps"], 1080, 1920, self.look, self.direction.icons)


def _build(ws, job: _SceneJob, caller, prompt: str, budget: _Budget) -> bool:
    """Ask the designer (first brief, or a repair), then check → bundle → stills, feeding failures back ≤ BUILD_FIXES times.
    True when a new version built; the job's `good` is then that version. A version that fails leaves `good` as it was."""
    feedback = prompt
    job.round += 1
    for attempt in range(BUILD_FIXES + 1):
        try:
            res = caller(feedback, _schema(SceneCode), cwd=ws.root, persona_file=DESIGNER_PERSONA, model=MODEL, effort=DESIGNER_EFFORT, resume=job.session,
                         log_file=ws.path("log", "runs.jsonl"), label=f"design.scene.{job.id}", timeout_s=3600)
        except claude_call.ClaudeCallError as exc:
            job.error = str(exc)
            log.warning("design %s: %s", job.id, exc)
            return False
        budget.add(res)
        job.session = res.session_id
        out = SceneCode.model_validate(res.data)
        issues = code_issues(out.code) + cue_issues(out.cues, job.sc["words"])
        stills, sheet = [], ""
        if not issues:
            try:
                stills, sheet = render_stills(ws.root, job.sc, out.code, job.props(), job.round)
            except (DesignError, subprocess.TimeoutExpired) as exc:
                issues = [str(exc)]
        job.history.append({"round": job.round, "attempt": attempt, "issues": issues, "cost_usd": res.cost_usd})
        if not issues:
            job.good = {"code": out.code, "cues": [c.model_dump() for c in out.cues], "notes": out.notes, "stills": stills, "sheet": sheet, "round": job.round}
            job.error = None
            return True
        job.error = issues[0]
        feedback = ("Your scene did not pass. Fix it and return the whole file again (and its cues).\n- " + "\n- ".join(issues[:8]))
    return False


def _first_prompt(job: _SceneJob) -> str:
    return (f"Design and code scene {job.id}. Read design/{job.id}.brief.md, then design/kit_api.md and the examples it names. "
            "Return the whole scene file, its sound cues and a one-sentence note.")


def critique(ws, caller, jobs: list[_SceneJob], art: ArtDirection, round_n: int, budget: _Budget) -> dict[str, SceneVerdict]:
    L = [f"# Design review, round {round_n}", "", f"The reel's concept: {art.concept}", f"Motif: {art.motif}", f"Motion language: {art.motion}",
         f"Look: `{json.dumps(art.look.model_dump())}`", "", "Each scene: what it should show, then its rendered frames in time order "
         "(one contact sheet, plus the single frames at full size). Read every sheet; open single frames where you need to check readability.", ""]
    for j in jobs:
        g = j.good
        L += [f"## {j.id}  ({j.sc['duration_f'] / j.sc['fps']:.1f} s)", f"- said: “{_words_line(j.sc)}”", f"- key words: {j.sc['text'] or '—'}",
              f"- the shot asked for: {j.direction.shot}", f"- the designer's note: {g['notes']}",
              f"- contact sheet: `{g['sheet']}`", f"- frames: {', '.join('`' + s + '`' for s in g['stills'])}", ""]
    atomic_write_bytes(ws.path(DIR, f"review_r{round_n}.md"), "\n".join(L).encode())
    ids = [j.id for j in jobs]
    res = caller(f"Review the rendered scenes in design/review_r{round_n}.md against your rubric. Look at every contact sheet. Return a verdict for "
                 f"exactly these ids: {ids}.", _schema(Critique), cwd=ws.root, persona_file=CRITIC_PERSONA, model=MODEL, effort=CRITIC_EFFORT,
                 log_file=ws.path("log", "runs.jsonl"), label=f"design.critic.r{round_n}", timeout_s=2400)
    budget.add(res)
    crit = Critique.model_validate(res.data)
    atomic_write_json(ws.path(DIR, f"review_r{round_n}.json"), crit.model_dump())
    return {v.id: v for v in crit.scenes if v.id in ids}


def run(inp, tl, fin, story, caller=claude_call.call) -> dict:
    """Design every custom scene of the provisional timeline `tl`. Writes design/*.tsx and design/manifest.json; returns
    the manifest."""
    ws = inp.ws
    scenes = scene_table(tl, fin, story, inp.words.by_index())
    if not scenes:
        manifest = {"scenes": {}, "look": {}}
        atomic_write_json(ws.path(DIR, "manifest.json"), manifest)
        return manifest
    t0 = time.time()
    budget = _Budget()
    write_brief(ws, inp, tl, story, scenes)
    copy_kit_docs(ws)
    art, kept = _resume(ws, scenes)  # an interrupted or partly failed design: keep the look and the scenes that were made
    attempts = _attempts(ws) + 1 if art is not None else 1
    if art is None:
        shutil.rmtree(ws.path(DIR, "stills"), ignore_errors=True)
        art = art_direction(ws, caller, scenes, budget)
        atomic_write_json(ws.path(DIR, "art_direction.json"), art.model_dump())
    look = art.look.model_dump()
    by_id = {d.id: d for d in art.scenes}
    jobs = [_SceneJob(sc, by_id[sc["id"]], look) for sc in scenes]
    for j in jobs:
        write_scene_brief(ws, j.sc, art, j.direction)
        if j.id in kept:
            j.good, j.score, j.verdict, j.round = kept[j.id]["good"], kept[j.id]["score"], kept[j.id]["verdict"], kept[j.id]["good"]["round"]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        list(pool.map(lambda j: _build(ws, j, caller, _first_prompt(j), budget), [j for j in jobs if not j.good]))
        for rnd in range(1, CRITIC_ROUNDS + 1):
            live = [j for j in jobs if j.good and ((rnd == 1 and j.verdict != "pass") or j.verdict == "fix")]
            if not live:
                break
            try:
                verdicts = critique(ws, caller, live, art, rnd, budget)
            except (claude_call.ClaudeCallError, ValueError) as exc:
                log.warning("design critic round %d failed (%s): scenes stand as built", rnd, exc)
                break
            todo = []
            for j in live:
                v = verdicts.get(j.id)
                if v is None:
                    j.verdict = "pass"
                    continue
                j.score, j.verdict = v.score, ("fix" if v.verdict == "fix" or v.score < PASS_SCORE else "pass")
                j.history.append({"round": j.round, "critic": v.model_dump()})
                if j.verdict == "fix":
                    todo.append((j, v))
            if not todo:
                break

            def repair(pair) -> bool:
                j, v = pair
                msg = (f"The Design Critic looked at your rendered scene and asks for changes (score {v.score}/10).\n"
                       f"Look at your own render first: contact sheet `{j.good['sheet']}`, frames {j.good['stills']}.\n"
                       "Issues:\n- " + "\n- ".join(v.issues or ["(none listed)"]) + f"\nWhat to change: {v.fix}\n"
                       "Return the whole improved file again (and its cues). Keep what works; fix what the frames show is wrong.")
                return _build(ws, j, caller, msg, budget)

            list(pool.map(repair, todo))

    manifest = {"look": look, "concept": art.concept, "motif": art.motif, "motion": art.motion, "model": MODEL, "scenes": {},
                "frames": {s["id"]: s["duration_f"] for s in scenes}, "attempts": attempts, "calls": budget.calls, "cost_usd": round(budget.cost, 4), "seconds": round(time.time() - t0, 1)}
    for j in jobs:
        if j.good:
            atomic_write_bytes(ws.path(DIR, f"{j.id}.tsx"), j.good["code"].encode())
            manifest["scenes"][j.id] = {"status": "ok", "sha": code_sha(j.good["code"]), "cues": j.good["cues"], "icons": j.direction.icons,
                                        "notes": j.good["notes"], "rounds": j.round, "score": j.score, "verdict": j.verdict,
                                        "stills": j.good["stills"], "sheet": j.good["sheet"]}
        else:
            manifest["scenes"][j.id] = {"status": "failed", "error": j.error, "rounds": j.round}
        atomic_write_json(ws.path(DIR, "log", f"{j.id}.json"), j.history)
    atomic_write_json(ws.path(DIR, "manifest.json"), manifest)
    shutil.rmtree(_work_root() / _key(ws.root), ignore_errors=True)  # the per-round bundles; the final render re-bundles the kept code
    return manifest


def _attempts(ws) -> int:
    try:
        return int(json.loads(ws.path(DIR, "manifest.json").read_text()).get("attempts") or 0)
    except (OSError, ValueError):
        return 0


def _resume(ws, scenes: list[dict]):
    """(art direction, {scene id: what was made}) from an earlier run of this stage on the same scenes, or (None, {}).
    Scenes are 'the same' when their ids and lengths match what the earlier run designed for."""
    try:
        prev = json.loads(ws.path(DIR, "manifest.json").read_text())
        art = ArtDirection.model_validate_json(ws.path(DIR, "art_direction.json").read_text())
    except (OSError, ValueError):
        return None, {}
    if prev.get("frames") != {s["id"]: s["duration_f"] for s in scenes} or [d.id for d in art.scenes] != [s["id"] for s in scenes]:
        return None, {}
    kept = {}
    for sid, s in (prev.get("scenes") or {}).items():
        f = ws.path(DIR, f"{sid}.tsx")
        if s.get("status") == "ok" and f.exists() and code_sha(f.read_text()) == s.get("sha"):
            kept[sid] = {"good": {"code": f.read_text(), "cues": s.get("cues") or [], "notes": s.get("notes") or "", "stills": s.get("stills") or [],
                                  "sheet": s.get("sheet") or "", "round": int(s.get("rounds") or 1)},
                         "score": s.get("score"), "verdict": s.get("verdict")}
    return art, kept


def needs_retry(root: Path) -> bool:
    """A design with failed scenes (or scenes no Critic saw) is retried once on the next run: a usage limit or a timeout
    should not leave a reel on its fallback scenes for good."""
    try:
        m = json.loads((Path(root) / DIR / "manifest.json").read_text())
    except (OSError, ValueError):
        return False
    sc = (m.get("scenes") or {}).values()
    return int(m.get("attempts") or 1) < 2 and any(s.get("status") != "ok" or s.get("verdict") is None for s in sc)


def retry_token(root: Path) -> str:
    """Part of the design stage's input hash: changes once when a design needs its retry, and stays changed after it (so
    the retry runs exactly once and its result is then up to date)."""
    return "retried" if needs_retry(root) or _attempts(Workspace(Path(root))) >= 2 else ""


def load_manifest(root: Path) -> dict | None:
    p = Path(root) / DIR / "manifest.json"
    if not p.exists():
        return None
    try:
        m = json.loads(p.read_text())
    except ValueError:
        return None
    for sid, s in (m.get("scenes") or {}).items():  # a hand-edited or missing scene file is no longer the one that was judged
        f = Path(root) / DIR / f"{sid}.tsx"
        if s.get("status") == "ok" and (not f.exists() or code_sha(f.read_text()) != s.get("sha")):
            if f.exists() and not code_issues(f.read_text()):
                s["sha"] = code_sha(f.read_text())  # the owner edited the scene by hand: their version is the scene
            else:
                s["status"] = "failed"
                s["error"] = "design file missing or failing the code checks"
    return m


def preview(scene_file: Path, props_file: Path, out_dir: Path, frames: list[int] | None = None) -> list[Path]:
    """`reel scene-preview`: render stills of one scene file with given props (kit development, hand-written scenes)."""
    code = Path(scene_file).read_text()
    issues = code_issues(code)
    if issues:
        raise DesignError("; ".join(issues))
    props = json.loads(Path(props_file).read_text())
    sc = {**props["scene"], "duration_f": props["duration_f"]}
    entry = materialise("_preview", sc["id"], code)
    b = bundle(entry)
    pf = entry / "props.json"
    pf.write_text(json.dumps(props))
    outs = []
    for f in frames or still_frames(sc):
        out = Path(out_dir) / f"{sc['id']}_f{f:04d}.jpg"
        still(b, pf, f, out)
        outs.append(out)
    shutil.rmtree(entry, ignore_errors=True)
    return outs
