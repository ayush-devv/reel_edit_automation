"""Edit stages: story pass → finish pass → compile → base render → overlay → composite.

Decision-stage input hashes cover everything that changes Claude's answer (tables, brief,
brand, persona, knowledge, libraries, schema, model, effort) so a re-run never spends on
unchanged inputs and never keeps a stale plan. The Claude caller is injectable through
`options["claude_call"]` (tests pass a fake).
"""

from __future__ import annotations

import json
import logging
import shutil
from fractions import Fraction
from pathlib import Path

from reel import boundaries
from reel import brief as brief_mod
from reel import claude_call, decide, mix, overlay, project, render, tools
from reel import timebase as tb
from reel.compile import compile_timeline, proof_list
from reel.runner import Stage, StageContext
from reel.schemas.plan import FinishPlan, StoryPlan
from reel.schemas.timeline import FFMPEG_FIELDS, REMOTION_FIELDS, Timeline, part
from reel.validate import errors, validate_finish
from reel.workspace import atomic_write_json, file_fingerprint, hash_inputs

VERSION = 2
log = logging.getLogger(__name__)
TABLE_FILES = ("tables/script.md", "tables/segments.json", "tables/takes.json", "tables/words.tsv", "tables/summary.md",
               "tables/sheets.json", "perception/words.json", "perception/edges.json")


def _fp(ctx: StageContext, rel: str) -> str | None:
    p = ctx.ws.root / rel
    return file_fingerprint(p) if p.exists() else None


def _opt_file(path: str | None) -> str | None:
    return file_fingerprint(Path(path)) if path else None


def _knowledge_fp() -> str:
    from reel import config

    files = (sorted((config.KNOWLEDGE_DIR / "graph").glob("*.yaml")) + sorted((config.KNOWLEDGE_DIR / "learned").glob("*.yaml"))
             + [config.KNOWLEDGE_DIR / "capabilities.yaml"])
    return hash_inputs([file_fingerprint(f) for f in files] + [_code_fp("knowledge", "capability_status")])


def _assets_fp() -> str:
    from reel import assets

    # assets/licenses/ is left out: a registry edit is checked by the stages' validate hooks (finish re-runs only when
    # its plan uses an asset the gate now refuses), so it never re-buys every project's finish pass
    lic = assets.ASSETS_DIR / "licenses"
    return hash_inputs([file_fingerprint(f) for f in sorted(assets.ASSETS_DIR.rglob("*"))
                        if f.is_file() and f.suffix in (".json", ".yaml") and not f.is_relative_to(lic)])


def _caller(ctx: StageContext):
    return ctx.options.get("claude_call") or claude_call.call


def _inputs(ctx: StageContext) -> decide.Inputs:
    return decide.load_inputs(ctx.ws, ctx.options.get("brief"), ctx.options.get("brand"))


def _model_key(ctx: StageContext) -> dict:
    return {"model": claude_call.DEFAULT_MODEL, "v": VERSION}


# ------------------------------------------------------------------ client b-roll pool (optional)


# ------------------------------------------------------------------ stock b-roll at edit time (optional, Pexels)


def _stock_dir(ctx: StageContext) -> Path:
    return ctx.ws.path("stock", "clips")


def _stock_wanted(ctx: StageContext) -> bool:
    """Stock b-roll is on unless the run switches it off (`--no-stock`, Studio's unticked box): without it the Editor's
    b-roll menu was empty in every gold reel. With no key saved the stage records `skipped: no stock key`."""
    return ctx.options.get("stock") is not False


def _stock_hash(ctx: StageContext) -> str:
    """Hash the inputs that produce the searches, never the search results (Pexels changes over time):
    a rerun with the same talk and brief keeps the clips it already has."""
    from reel import stock

    if not _stock_wanted(ctx):
        return "off"
    return hash_inputs({"summary": _fp(ctx, "tables/summary.md"), "brief": _opt_file(ctx.options.get("brief")),
                        "keys": sorted(stock.available_keys()), "caps": [stock.MAX_PER_QUERY, stock.MAX_CLIPS],
                        "persona": file_fingerprint(stock.SCOUT), "v": VERSION})


def _stock(ctx: StageContext) -> dict:
    from reel import stock

    if not _stock_wanted(ctx):
        return {"status": "off"}
    brief = ctx.options.get("brief")
    if brief and Path(brief).exists() and not ctx.ws.path("brief.json").exists():
        shutil.copyfile(brief, ctx.ws.path("brief.json"))  # the scout reads it from the workspace
    status = stock.fetch_for_project(ctx.ws.root, _stock_dir(ctx), _caller(ctx), log_file=ctx.ws.path("log", "runs.jsonl"))
    atomic_write_json(ctx.ws.path("stock", "status.json"), status)
    if status["status"] != "ok":
        log.warning("stock b-roll %s: %s", status["status"], status.get("reason") or "; ".join(status.get("errors", [])))
    return {k: status[k] for k in ("status",)} | {"clips": len(status["clips"])}


STOCK = Stage(name="stock", input_hash=_stock_hash, run=_stock,
              outputs=lambda ctx: [ctx.ws.path("stock", "status.json")] if _stock_wanted(ctx) else [])


# ------------------------------------------------------------------ b-roll pool: the client's folder + this project's stock clips


def _broll_folders(ctx: StageContext) -> list[Path]:
    folders = [Path(ctx.options["broll"])] if ctx.options.get("broll") else []
    if _stock_wanted(ctx) and _stock_dir(ctx).is_dir():
        folders.append(_stock_dir(ctx))
    return folders


def _broll_hash(ctx: StageContext) -> str:
    from reel import broll

    folders = _broll_folders(ctx)
    if not folders:
        return "none"
    files = sorted((f.name, f.stat().st_size, int(f.stat().st_mtime)) for d in folders for f in d.iterdir() if f.suffix.lower() in broll.VIDEO_EXT)
    return hash_inputs({"files": files, "fps": project.project_fps(ctx.ws).__str__(), "persona": file_fingerprint(broll.PERSONA), "v": VERSION,
                        "schema": broll.BrollDescriptions.model_json_schema(), "sheet": [broll.REEL_CROP, broll.SHEET_TILE_W]})


def _broll(ctx: StageContext) -> dict:
    from reel import broll

    folders = _broll_folders(ctx)
    if not folders:
        return {"clips": 0}
    return broll.index(ctx.ws, folders, project.project_fps(ctx.ws), _caller(ctx))


BROLL = Stage(name="broll", input_hash=_broll_hash, run=_broll,
              outputs=lambda ctx: [ctx.ws.path("broll", "index.json")] if _broll_folders(ctx) else [])


# ------------------------------------------------------------------ reference style (optional)


def _reference_hash(ctx: StageContext) -> str:
    from reel import reference

    ref = ctx.options.get("reference")
    return hash_inputs({"ref": file_fingerprint(Path(ref)), "code": file_fingerprint(Path(reference.__file__)), "v": VERSION}) if ref else "none"


def _reference(ctx: StageContext) -> dict:
    from reel import bakeoff, config, reference

    ref = ctx.options.get("reference")
    if not ref:
        return {}
    eng = config.ASR_ENGINES["en"]
    return reference.analyse(ctx.ws, Path(ref), asr_backend=bakeoff.engines([eng])[eng])


REFERENCE = Stage(name="reference", input_hash=_reference_hash, run=_reference,
                  outputs=lambda ctx: [ctx.ws.path("context", "reference_style.md")] if ctx.options.get("reference") else [])


# ------------------------------------------------------------------ rubric fixed before the edit (roadmap 3b.1)


def _rubric_hash(ctx: StageContext) -> str:
    from reel import rubric

    return hash_inputs({"brief": _opt_file(ctx.options.get("brief")), **_client_key(ctx), "code": file_fingerprint(Path(rubric.__file__)),
                        "v": VERSION})


def _rubric(ctx: StageContext) -> dict:
    from reel import client_memory, rubric

    items = rubric.write(ctx.ws, _inputs(ctx).brief, client_memory.profile(ctx.ws))
    return {"criteria": len(items), "required": sum(c["required"] for c in items)}


RUBRIC = Stage(name="rubric", input_hash=_rubric_hash, outputs=lambda ctx: [ctx.ws.path("plan", "rubric.json")], run=_rubric)


# ------------------------------------------------------------------ story


def _client_key(ctx: StageContext) -> dict:
    """3a.2: the client's style profile, only when one exists (no profile: old hashes unchanged)."""
    from reel import client_memory

    fp = client_memory.fingerprint(ctx.ws)
    return {"client_style": fp} if fp else {}


def _story_hash(ctx: StageContext) -> str:
    window = {"window": _fp(ctx, "window.json")} if ctx.ws.path("window.json").exists() else {}  # absent: old hashes unchanged
    return hash_inputs({**window, **_client_key(ctx), "tables": [_fp(ctx, f) for f in TABLE_FILES], "reference": _fp(ctx, "context/reference_style.md"), "brief": _opt_file(ctx.options.get("brief")),
                        "brand": _opt_file(ctx.options.get("brand")), "persona": file_fingerprint(decide.STORY_PERSONA),
                        "knowledge": _knowledge_fp(), "schema": decide.schema(StoryPlan), "effort": decide.STORY_EFFORT,
                        "prompts": [decide.STORY_PROMPT, decide.READBACK_PROMPT], **_model_key(ctx)})


def _story_valid(ctx: StageContext) -> bool:
    inp = _inputs(ctx)
    story = project.load_json_model(StoryPlan, ctx.ws.path("plan", "story.json"))
    return not errors(inp.story_issues(story))


STORY = Stage(name="story", input_hash=_story_hash,
              outputs=lambda ctx: [ctx.ws.path("plan", "story.json"), ctx.ws.path("plan", "story_readback.txt")],
              run=lambda ctx: decide.story_pass(_inputs(ctx), _caller(ctx)), validate=_story_valid)


# ------------------------------------------------------------------ finish


def _finish_hash(ctx: StageContext) -> str:
    from reel.clipfactory import batch_style

    # Clip Factory siblings only (old hashes unchanged). Sibling b-roll use is a menu hint, deliberately not hashed:
    # a reel that finished first must not re-run because a later sibling picked clips.
    style = batch_style(ctx.ws)
    batch = {"batch_style": style} if style else {}
    house = _house_style_fp(ctx)
    return hash_inputs({**batch, **({"house_style": house} if house else {}), **_client_key(ctx), "story": _fp(ctx, "plan/story.json"), "brand": _opt_file(ctx.options.get("brand")), "broll": _fp(ctx, "broll/index.json"),
                        "reference": _fp(ctx, "context/reference_style.md"), "persona": file_fingerprint(decide.FINISH_PERSONA), "knowledge": _knowledge_fp(), "assets": _assets_fp(),
                        "schema": decide.schema(FinishPlan), "effort": decide.FINISH_EFFORT, "prompt": decide.FINISH_PROMPT,
                        **_model_key(ctx)})


def _house_style_fp(ctx: StageContext) -> str | None:
    """The content of the house style the brief names (reel.styles), so editing the style re-runs the finish pass.
    None when the brief names no style (old hashes unchanged)."""
    from reel import styles

    brief = brief_mod.load_brief(ctx.options.get("brief")) or brief_mod.load_brief(project.brief_path(ctx.ws))
    name = getattr(brief, "style", None) if brief else None
    if not name:
        return None
    path = styles.find(name)
    return file_fingerprint(path) if path else f"missing:{name}"


def _finish_valid(ctx: StageContext) -> bool:
    from reel.validate import perception_issues, story_seconds, validate_style

    inp = _inputs(ctx)
    story = project.load_json_model(StoryPlan, ctx.ws.path("plan", "story.json"))
    fin = project.load_json_model(FinishPlan, ctx.ws.path("plan", "finish.json"))
    issues = validate_finish(fin, story, inp.words, inp.idx, inp.kids)
    issues += perception_issues(ctx.ws, fin, story, inp.words)
    if inp.style is not None:  # a cached plan must also meet locks added to the house style since it was made
        issues += validate_style(fin, inp.style, brand=inp.brand, idx=inp.idx, reel_s=story_seconds(story, inp.words))
    # coverage misses the finish pass already accepted on its last round (decide.SOFT_LAST) never re-buy it on a later run
    return not [i for i in errors(issues) if i.code not in decide.SOFT_LAST]


def _finish(ctx: StageContext) -> dict:
    from reel.clipfactory import record_batch_style

    meta = decide.finish_pass(_inputs(ctx), _caller(ctx))
    record_batch_style(ctx.ws)  # Clip Factory: the first reel of a set fixes its look for the siblings
    return meta


FINISH = Stage(name="finish", input_hash=_finish_hash, outputs=lambda ctx: [ctx.ws.path("plan", "finish.json")],
               run=_finish, validate=_finish_valid)


# ------------------------------------------------------------------ compile


def _compile_hash(ctx: StageContext) -> str:
    # the sound-level envelopes (reel.boundaries) are built here, before hashing, so the first compile and every
    # later check hash the same levels.json; no perception audio yet: no key, old hashes unchanged
    lv = boundaries.ensure_cache(ctx.ws.root)
    return hash_inputs({f: _fp(ctx, f) for f in ("plan/story.json", "plan/finish.json", "perception/words.json",
                                                 "perception/edges.json", "source/manifest.json", "perception/palette.json",
                                                 "broll/index.json", "perception/vad.json", "perception/scenes.json",
                                                 "perception/faces.json", "perception/speakers.json")}
                       | {"assets": _assets_fp(), "brand": _opt_file(ctx.options.get("brand")), "proof": _fp(ctx, "qa/proof_confirmed.json"),
                          "logo": _logo_source_fp(ctx), "code": _code_fp("compile", "adapt", "script", "boundaries", "motion", "fx"), "v": VERSION}
                       | ({"levels": lv} if lv else {}) | _sound_mood_key(ctx) | _design_key(ctx))


def _design_key(ctx: StageContext) -> dict:
    """Directed scenes (reel.design): the manifest and every scene file join the compile hash only when a design exists
    (old hashes unchanged)."""
    d = ctx.ws.path("design")
    if not (d / "manifest.json").exists():
        return {}
    return {"design": [file_fingerprint(d / "manifest.json"), *(file_fingerprint(f) for f in sorted(d.glob("*.tsx")))]}


# ------------------------------------------------------------------ design (directed styles: a scene coded per line)


def _custom_scenes(ctx: StageContext) -> list:
    f = ctx.ws.path("plan", "finish.json")
    if not f.exists():
        return []
    return [s for s in project.load_json_model(FinishPlan, f).scenes if s.kind.value == "custom_scene"]


def _design_hash(ctx: StageContext) -> str:
    from reel import design

    if not _custom_scenes(ctx):  # nothing to design: the stage is a no-op whose hash never changes with the kit
        return hash_inputs({"design": "none", "finish": _fp(ctx, "plan/finish.json")})
    kit = sorted(p for p in (overlay.RENDERER_DIR / "src" / "studio").rglob("*") if p.is_file())
    docs = [design.KIT_API, *sorted(design.EXAMPLES.glob("*.tsx"))] if design.EXAMPLES.is_dir() else [design.KIT_API]
    return hash_inputs({"finish": _fp(ctx, "plan/finish.json"), "story": _fp(ctx, "plan/story.json"), "compile": _compile_hash_without_design(ctx),
                        "personas": [file_fingerprint(p) for p in (design.AD_PERSONA, design.DESIGNER_PERSONA, design.CRITIC_PERSONA)],
                        "kit": [file_fingerprint(p) for p in kit], "docs": [file_fingerprint(p) for p in docs if p.exists()],
                        "code": _code_fp("design"), "retry": design.retry_token(ctx.ws.root), "model": design.MODEL, "rounds": [design.BUILD_FIXES, design.CRITIC_ROUNDS, design.PASS_SCORE]})


def _compile_hash_without_design(ctx: StageContext) -> str:
    """What the provisional timeline the designers work from depends on: the compile stage's inputs, minus the design."""
    lv = boundaries.ensure_cache(ctx.ws.root)
    return hash_inputs({f: _fp(ctx, f) for f in ("plan/story.json", "plan/finish.json", "perception/words.json", "perception/edges.json",
                                                 "source/manifest.json", "perception/vad.json", "perception/scenes.json")}
                       | {"brand": _opt_file(ctx.options.get("brand")), "proof": _fp(ctx, "qa/proof_confirmed.json")} | ({"levels": lv} if lv else {}))


def _design(ctx: StageContext) -> dict:
    from reel import design

    inp = _inputs(ctx)
    story = project.load_json_model(StoryPlan, ctx.ws.path("plan", "story.json"))
    fin = project.load_json_model(FinishPlan, ctx.ws.path("plan", "finish.json"))
    if not _custom_scenes(ctx):
        atomic_write_json(ctx.ws.path("design", "manifest.json"), {"scenes": {}, "look": {}})
        return {"scenes": 0}
    tl, _adapted = compile_for(ctx, inp, story, fin, design=None)  # provisional: the frames the scenes are designed for
    m = design.run(inp, tl, fin, story, _caller(ctx))
    ok = [k for k, v in m["scenes"].items() if v.get("status") == "ok"]
    failed = {k: v.get("error") for k, v in m["scenes"].items() if v.get("status") != "ok"}
    return {"scenes": len(m["scenes"]), "designed": ok, "fell_back": failed, "calls": m.get("calls"), "cost_usd": m.get("cost_usd"),
            "seconds": m.get("seconds"), "scores": {k: v.get("score") for k, v in m["scenes"].items()}}


def _design_valid(ctx: StageContext) -> bool:
    from reel import design

    return design.load_manifest(ctx.ws.root) is not None


DESIGN = Stage(name="design", input_hash=_design_hash, outputs=lambda ctx: [ctx.ws.path("design", "manifest.json")], run=_design, validate=_design_valid)


def _sound_mood_key(ctx: StageContext) -> dict:
    """The house style's sound mood (the motion cues' palette): changing it must re-compile. No style, or one that sets no
    mood: no key, old hashes unchanged."""
    from reel import styles

    try:  # the brief the finish pass reads (_house_style_fp)
        st = styles.for_brief(brief_mod.load_brief(ctx.options.get("brief")) or brief_mod.load_brief(project.brief_path(ctx.ws)))
    except Exception:  # noqa: BLE001 — an unreadable brief or style fails in the finish pass with a clear error
        return {}
    return {"sound_mood": st.sound_mood} if st is not None and st.sound_mood else {}


def _logo_source_fp(ctx: StageContext) -> str | None:
    """The brand logo's contents (not just its path): replacing the image must re-compile and re-render."""
    bp = ctx.options.get("brand")
    if not bp:
        return None
    try:
        logo = brief_mod.load_brand(bp).logo
    except Exception:  # noqa: BLE001 — an unreadable brand kit fails in compile with a clear error
        return None
    if not logo:
        return None
    src = Path(logo) if Path(logo).is_absolute() else Path(bp).parent / logo
    return file_fingerprint(src) if src.is_file() else None


def _brand_logo(ctx: StageContext, brand) -> str | None:
    """Copy the brand logo into the workspace (the overlay's public dir); returns its workspace path."""
    if not brand or not brand.logo:
        return None
    src = Path(brand.logo)
    if not src.is_absolute() and ctx.options.get("brand"):
        src = Path(ctx.options["brand"]).parent / src
    if not src.is_file():
        raise FileNotFoundError(f"brand logo not found: {src}")
    rel = f"brand/logo{src.suffix.lower()}"
    dst = ctx.ws.path(*rel.split("/"))
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(src.read_bytes())
    return rel


def _compile(ctx: StageContext) -> dict:
    inp = _inputs(ctx)
    story = project.load_json_model(StoryPlan, ctx.ws.path("plan", "story.json"))
    fin = project.load_json_model(FinishPlan, ctx.ws.path("plan", "finish.json"))
    placed: list[str] = []
    tl, adapted = compile_for(ctx, inp, story, fin, placed)
    atomic_write_json(ctx.ws.path("timeline", "timeline.json"), tl.model_dump(mode="json"))
    proof = proof_list(tl, story, inp.words)
    atomic_write_json(ctx.ws.path("qa", "proof_list.json"), proof)
    return {"adapted_tokens": adapted, "proof_words": len(proof), **({"motion_moved": placed} if placed else {}), "caption_timing": tl.captions.timing if tl.captions else None, "frames": tl.duration_f, "fps": tl.fps, "clips": len(tl.video), "caption_pages": len(tl.captions.pages if tl.captions else [])}


_FROM_WORKSPACE = object()


def compile_for(ctx: StageContext, inp, story: StoryPlan, fin: FinishPlan, placed: list[str] | None = None, design=_FROM_WORKSPACE) -> tuple[Timeline, list]:
    """A finish plan → the timeline the renderers read (brand overrides, proof fixes, caption adaptation). The compile
    stage and the hook preview's alternative look both use it, so a preview is exactly what the full render would be.
    `design`: the design stage's manifest (reel.design); by default the workspace's (a custom scene without a finished
    design falls back to a kit scene). The design stage itself passes None: the provisional timeline it designs for."""
    if design is _FROM_WORKSPACE:
        from reel import design as design_mod

        design = (design_mod.load_manifest(ctx.ws.root) or {}) if any(s.kind.value == "custom_scene" for s in fin.scenes) else None
    family, tokens = brief_mod.brand_caption_overrides(inp.brand)
    from reel.compile import expand_name_fixes

    fixes = expand_name_fixes({int(k): v["text"] for k, v in (_read_json(ctx, "qa", "proof_confirmed.json") or {}).items() if v.get("text")}, inp.words)
    logo = _brand_logo(ctx, inp.brand)
    accent = (inp.brand.colors.accent or inp.brand.colors.primary) if inp.brand else None
    tl = compile_timeline(story, fin, inp.words, inp.clips, inp.fps, inp.idx, edges=inp.edges, brand_family=family, brand_tokens=tokens,
                          brand_look=inp.brand.look if inp.brand else None, word_fixes=fixes, brand_accent=accent, brand_logo=logo,
                          vad=inp.vad, scene_cuts=inp.scenes, levels=boundaries.load_all(ctx.ws.root, inp.clips) or None,
                          sound_mood=inp.style.sound_mood if inp.style is not None else None, design=design)
    from reel import adapt

    pal = _read_json(ctx, "perception", "palette.json") or {}
    palette = [c["hex"] for v in pal.values() for c in (v.get("colors") or [])]
    before = (tl.captions.tokens.get("emph_color") if tl.captions else None) or "#FFD400"
    tl, adapted = adapt.adapt(tl, ctx.ws.root, palette, locked=set(tokens))
    if tl.captions and not accent:  # graphics and motion follow the caption emphasis colour that survived adaptation
        emph = tl.captions.tokens.get("emph_color")
        if emph:
            tl = tl.model_copy(update={"graphics": [g.model_copy(update={"accent": emph}) for g in tl.graphics]})
            if emph != before:
                from reel.compile import recolor_accent

                tl = recolor_accent(tl, before, emph)
    tl, notes = keep_motion_off_heads(ctx, tl)
    if placed is not None:
        placed += notes  # what the keep-out moved (the compile stage's meta)
    return tl, adapted


def keep_motion_off_heads(ctx: StageContext, tl: Timeline) -> tuple[Timeline, list[str]]:
    """Motion boxes off the speaker's head (reel.motion.keep_out), from the face spans the overlay will see. Without
    faces or source media (tests, analyse-only) the boxes stay as compiled."""
    faces = _faces(ctx)
    if not tl.motion or not faces:
        return tl, []
    try:
        spans, _shots = overlay.face_spans(tl, ctx.ws.root, faces, None, _read_json(ctx, "perception", "scenes.json"), _speakers(ctx))
    except FileNotFoundError:
        return tl, []
    from reel import motion as mo

    events, notes = mo.keep_out(tl.motion, spans, tl.width, tl.height)
    return tl.model_copy(update={"motion": events}), notes


COMPILE = Stage(name="compile", input_hash=_compile_hash,
                outputs=lambda ctx: [ctx.ws.path("timeline", "timeline.json"), ctx.ws.path("qa", "proof_list.json")], run=_compile)


# ------------------------------------------------------------------ render (base), overlay, composite


def _timeline(ctx: StageContext) -> Timeline:
    return Timeline.model_validate_json(ctx.ws.path("timeline", "timeline.json").read_text())


def _read_json(ctx: StageContext, *parts: str) -> dict | None:
    p = ctx.ws.path(*parts)
    return json.loads(p.read_text()) if p.exists() else None


def _faces(ctx: StageContext) -> dict | None:
    return _read_json(ctx, "perception", "faces.json")


def _speakers(ctx: StageContext) -> dict | None:
    return _read_json(ctx, "perception", "speakers.json")


def _mezz_fps(ctx: StageContext) -> list:
    manifest = json.loads(ctx.ws.path("source", "manifest.json").read_text())
    return [_fp(ctx, f"mezz/{c['id']}.mov") for c in manifest["clips"]]


def _code_fp(*modules: str) -> str:
    """Fingerprint of engine modules a stage's output depends on (code changes re-run the stage)."""
    import importlib

    return hash_inputs([file_fingerprint(Path(importlib.import_module(f"reel.{m}").__file__)) for m in modules])


def _render_code_fp() -> str:
    """The base render's own code: a change to the renderer, mix or colour re-renders."""
    from reel import color, framing, fx, fxgraph

    return hash_inputs([file_fingerprint(Path(m.__file__)) for m in (render, mix, color, framing, fxgraph, fx)])


def _render_hash(ctx: StageContext) -> str:
    # only the ffmpeg-owned slice: a caption-only change never re-renders the base
    return hash_inputs({"timeline": part(_timeline(ctx), FFMPEG_FIELDS), "faces": _fp(ctx, "perception/faces.json"),
                        "vad": _fp(ctx, "perception/vad.json"), "scenes": _fp(ctx, "perception/scenes.json"), "assets": _assets_fp(),
                        "speakers": _fp(ctx, "perception/speakers.json"),
                        "code": _render_code_fp(),
                        "broll": _fp(ctx, "broll/index.json"),
                        "voice": [_fp(ctx, "perception/voice_enhance.json"), *(_fp(ctx, str(p.relative_to(ctx.ws.root))) for p, _g in enhanced_voice(ctx).values())],
                        "mezz": _mezz_fps(ctx), "v": VERSION, "crf": render.CRF, **_deblock_key(ctx), **_cutout_key(_timeline(ctx)),
                        **_scene_key(_timeline(ctx)),
                        **({"beauty": _beauty_code()} if _beauty_mode(ctx) != "off" else {})})  # 3c.1; off: old hashes unchanged


def _scene_key(tl: Timeline) -> dict:
    """Designed scenes (reel.scene_kit): the scene renderer's code joins the base hashes only when the reel has one (old
    hashes unchanged). Each scene's content is already in the slice: its file is named by the hash of its props."""
    from reel import scene_kit

    return scene_kit.code_key(tl)


def _cutout_key(tl: Timeline) -> dict:
    """P2 speaker cut-outs: their pass's code and matte model join the hashes only when the reel has one (old hashes unchanged)."""
    if not tl.cutouts:
        return {}
    from reel import cutout, matte, matte_models

    return {"cutout": hash_inputs([file_fingerprint(Path(m.__file__)) for m in (cutout, matte_models, matte)] + [matte_models.fingerprint()])}


def enhanced_voice(ctx: StageContext) -> dict[str, tuple[Path, float]]:
    """Per clip: (enhanced voice wav, room-tone gain dB) from the voice stage, for clips it enhanced."""
    clips = (_read_json(ctx, "perception", "voice_enhance.json") or {}).get("clips", {})
    return {cid: (ctx.ws.root / c["voice"], float(c.get("room_tone_gain_db", 0.0))) for cid, c in clips.items() if c.get("applied")}


def room_tones(ctx: StageContext) -> dict[str, tuple[int, int, float]]:
    from reel.perception.audio import ANALYSIS_RATE, read_pcm

    vad = _read_json(ctx, "perception", "vad.json") or {}
    out = {}
    for clip_id, v in vad.items():
        mezz = ctx.ws.path("mezz", f"{clip_id}.mov")
        if mezz.exists():
            region = mix.room_tone_region(read_pcm(mezz), ANALYSIS_RATE, v.get("speech", []))
            if region:
                out[clip_id] = region
    return out


def clip_luts(ctx: StageContext, tl: Timeline) -> tuple[dict, dict]:
    """Per-clip LUT = correction toward neutral (measured) + the reel's look at its strength."""
    from reel import color
    from reel.perception.audio import read_frames

    luts, measured = {}, {}
    from reel import scene_kit

    # base clips and full-frame b-roll get the same treatment; designed scenes keep their own palette (never corrected)
    for asset in sorted({c.asset for c in tl.video if not scene_kit.is_scene_clip(c.id)}):
        m = color.measure(read_frames(ctx.ws.root / tl.assets[asset].uri, fps=1.0, width=160)[0])
        gains, exposure = (m["gains"], m["exposure"]) if tl.grade.correct else ([1.0, 1.0, 1.0], 1.0)
        measured[asset] = m
        if color.needs_lut(gains, exposure, tl.grade.look, tl.grade.strength):
            luts[asset] = color.write_lut(ctx.ws.path("render", "luts", f"{asset}.cube"), gains, exposure, tl.grade.look, tl.grade.strength)
    return luts, measured


def licence_gate(ctx: StageContext, tl: Timeline | None = None):
    """The licence gate on the compiled timeline (reel.licences): raises LicenceRefused with every reason."""
    from reel import licences

    use = licences.UseContext.from_brief(brief_mod.load_brief(project.brief_path(ctx.ws, ctx.options)), ctx.ws.root.name,
                                         project.studio_client(ctx.ws))
    res = licences.gate(tl or _timeline(ctx), project.indexes(ctx.ws), use)
    if not res.ok:
        raise licences.LicenceRefused(res)
    return res


def _video_fp(ctx: StageContext, tl: Timeline) -> str:
    """Everything the base PICTURE depends on (partial re-render, roadmap G1.5): when only this is unchanged, a
    re-render needs the audio only. Audio fields, music/SFX assets, room tone and voice enhancement are left out."""
    d = part(tl, FFMPEG_FIELDS)
    d.pop("audio", None)
    d.pop("ducking", None)
    d["assets"] = {k: v for k, v in d["assets"].items() if v.get("kind") in ("video", "image", "matte")}
    beauty = {"beauty": _beauty_code()} if _beauty_mode(ctx) != "off" else {}  # off: old fingerprints unchanged
    return hash_inputs({**beauty, "timeline": d, "faces": _fp(ctx, "perception/faces.json"), "scenes": _fp(ctx, "perception/scenes.json"),
                        "speakers": _fp(ctx, "perception/speakers.json"), "broll": _fp(ctx, "broll/index.json"), "mezz": _mezz_fps(ctx),
                        "code": _render_code_fp(), "v": VERSION, "crf": render.CRF, **_deblock_key(ctx), **_cutout_key(tl), **_scene_key(tl)})


def _beauty_code() -> str:
    from reel import beauty

    return file_fingerprint(Path(beauty.__file__))


def _beauty_mode(ctx: StageContext) -> str:
    from reel import beauty
    from reel import brief as brief_mod

    return beauty.mode(brief_mod.load_brief(ctx.options.get("brief")), brief_mod.load_brand(ctx.options.get("brand")),
                       beauty.project_override(ctx.ws.root))


def deblock_clips(ctx: StageContext) -> set[str]:
    """Source clips so compressed that their blocks show once cropped and scaled (render.needs_deblock)."""
    try:
        return {cid for cid, c in project.clip_infos(ctx.ws).items() if render.needs_deblock(c.bpp)}
    except (OSError, KeyError, ValueError):
        return set()


def _deblock_key(ctx: StageContext) -> dict:
    d = deblock_clips(ctx)
    return {"deblock": sorted(d)} if d else {}  # none: the hash keys are as before


def _render(ctx: StageContext) -> dict:
    licence_gate(ctx)  # never spend a render on a reel that can't be delivered
    ev = enhanced_voice(ctx)
    # an enhanced clip's floor is its enhanced floor (room tone is lowered to it; the voice chain denoises against it)
    rt = {k: (s, e, round(db + ev[k][1], 1) if k in ev else db) for k, (s, e, db) in room_tones(ctx).items()}
    tl = _timeline(ctx)
    from reel import scene_kit

    scenes_meta = scene_kit.ensure(tl, ctx.ws.root)  # designed scenes: render the missing ones (cached by their props' hash)
    base, meta_file = ctx.ws.path("render", "base.mov"), ctx.ws.path("render", "base.meta.json")
    video_fp = _video_fp(ctx, tl)
    prev = (_read_json(ctx, "render", "base.meta.json") or {}).get("video_fp")
    meta_file.unlink(missing_ok=True)  # written again only after a successful render: never describes a half-written base
    common = dict(room_tone=rt, stems_dir=ctx.ws.path("render", "stems"), enhanced_voice=ev, faces=_faces(ctx), deblock=deblock_clips(ctx),
                  scenes=_read_json(ctx, "perception", "scenes.json"), speakers=_speakers(ctx))
    meta = None
    if prev == video_fp and base.exists():  # only the sound changed (music, SFX, gains, ducking): keep the picture
        try:
            meta = render.render_base_audio(tl, ctx.ws.root, base, **common)
            measured = (_read_json(ctx, "render", "base.grade.json") or {})
        except Exception as exc:  # noqa: BLE001 — the audio-only path is an optimisation; the full render is the truth
            log.warning("audio-only re-render failed (%s); rendering in full", exc)
            meta = None
    if meta is None:
        luts, measured = clip_luts(ctx, tl)
        meta = render.render_base(tl, ctx.ws.root, base, luts=luts, **common) | {"audio_only": False}
        atomic_write_json(ctx.ws.path("render", "base.grade.json"), measured)
        if tl.cutouts:  # P2: speaker cut-outs, a pass on the rendered picture (the matte needs its frames)
            from reel import cutout

            spans = overlay.build_props(tl, ctx.ws.root, _faces(ctx), None, _read_json(ctx, "perception", "scenes.json"), _speakers(ctx))["faces"]
            meta["cutouts"] = cutout.apply(tl, base, ctx.ws.root, face_spans=spans)
        else:
            ctx.ws.path("render", "cutout.json").unlink(missing_ok=True)
        if _beauty_mode(ctx) == "light":  # 3c.1: on the rendered picture, so it follows every cut and crop
            from reel import beauty

            meta["beauty"] = beauty.apply(base, tl.duration_f, tb.parse_rate(tl.fps))
        else:
            ctx.ws.path("render", "beauty.json").unlink(missing_ok=True)
    atomic_write_json(meta_file, {"video_fp": video_fp})
    if scenes_meta:
        meta["scenes"] = scenes_meta
    return meta | {"voice_enhanced": sorted(ev), "grade": {"look": tl.grade.look, "strength": tl.grade.strength, "clips": measured}, "room_tone": {k: {"s": round(v[0] / 1e6, 2), "e": round(v[1] / 1e6, 2), "dbfs": v[2]} for k, v in rt.items()}}


RENDER = Stage(name="render", input_hash=_render_hash,
               outputs=lambda ctx: [ctx.ws.path("render", "base.mov"), *(ctx.ws.path("render", "stems", f"{b}.wav") for b in ("dialogue", "music", "sfx"))],
               run=_render)


def _overlay_hash(ctx: StageContext) -> str:
    # split screens move the face spans and the caption line: their clips join the hash (absent when nothing is stacked)
    stacked = {c.id: c.layout for c in _timeline(ctx).video if c.layout}
    return hash_inputs({**({"layouts": stacked} if stacked else {}),
                        "timeline": part(_timeline(ctx), REMOTION_FIELDS),
                        "base": _fp(ctx, "render/base.mov") if _behind(_timeline(ctx)) or _cutout_titles(_timeline(ctx)) else None,
                        "scenes": _fp(ctx, "perception/scenes.json"), "code": _code_fp("overlay", "framing", "render"), "faces": _fp(ctx, "perception/faces.json"),
                        "ocr": _fp(ctx, "perception/ocr.json"), "speakers": _fp(ctx, "perception/speakers.json"),
                        "renderer": overlay.renderer_fingerprint(), "v": VERSION})


def _behind(tl: Timeline):
    """The hook title behind the speaker (the single legacy window: behind.mov + matte.mkv)."""
    return next((t for t in tl.titles if t.layer == "behind" and t.role != "cutout"), None)


def _cutout_titles(tl: Timeline) -> list:
    """P2: words behind the speaker in a cut-out window (behind_<id>.mov over the cut-out's own matte)."""
    return [t for t in tl.titles if t.layer == "behind" and t.role == "cutout"]


def behind_windows(path, tl: Timeline) -> list[dict] | dict | None:
    """What overlay.composite lays behind the speaker: the hook title alone (a dict, the legacy path) or a list of windows
    with the cut-out texts. A cut-out text whose cut-out was refused (no matte) is left out. `path(*parts)` → a file."""
    t = _behind(tl)
    hook = {"layer": path("render", "behind.mov"), "matte": path("render", "matte.mkv"), "start_f": t.start_f, "end_f": t.end_f} if t else None
    extra = [{"layer": path("render", f"behind_{c.id}.mov"), "matte": path("render", "mattes", f"{c.id.removeprefix('cutout_')}.mkv"),
              "start_f": c.start_f, "end_f": c.end_f} for c in _cutout_titles(tl)]
    extra = [w for w in extra if w["matte"].exists() and w["layer"].exists()]
    if not extra:
        return hook
    return ([hook] if hook else []) + extra


def _overlay(ctx: StageContext) -> dict:
    tl = _timeline(ctx)
    t = _behind(tl)
    behind_meta = {}
    if t or _cutout_titles(tl):
        props = overlay.build_props(tl, ctx.ws.root, _faces(ctx), _read_json(ctx, "perception", "ocr.json"), _read_json(ctx, "perception", "scenes.json"),
                                    _speakers(ctx)) | {"layer": "behind"}
    if t:  # text behind the subject: its own layer for the title window + a person matte from the base render
        from reel import matte

        overlay.render_overlay(props, ctx.ws.path("render", "behind.mov"), public_dir=ctx.ws.root, frames=(t.start_f, t.end_f - 1))
        behind_meta = matte.make_matte(ctx.ws.path("render", "base.mov"), t.start_f, t.end_f, ctx.ws.path("render", "matte.mkv"),
                                       (tl.width, tl.height), tl.fps)
    for c in _cutout_titles(tl):  # P2: one behind layer per cut-out text; the cut-out pass made its matte
        if ctx.ws.path("render", "mattes", f"{c.id.removeprefix('cutout_')}.mkv").exists():
            overlay.render_overlay(props, ctx.ws.path("render", f"behind_{c.id}.mov"), public_dir=ctx.ws.root, frames=(c.start_f, c.end_f - 1))
            behind_meta = behind_meta | {c.id: "rendered"}
        else:
            ctx.ws.path("render", f"behind_{c.id}.mov").unlink(missing_ok=True)
            behind_meta = behind_meta | {c.id: "skipped: the cut-out's matte was refused"}
    props = overlay.build_props(tl, ctx.ws.root, _faces(ctx), _read_json(ctx, "perception", "ocr.json"), _read_json(ctx, "perception", "scenes.json"),
                                _speakers(ctx))
    meta = render_overlay_partial(ctx, tl, props)
    return meta | {"caption_family": tl.captions.family if tl.captions else None, "titles": len(tl.titles), "flashes": len(tl.flashes),
                   "behind": behind_meta}


def _public_fps(ctx: StageContext, props: dict) -> dict:
    """Files the overlay reads from the workspace (pip clips, logo): a replaced file must re-render, same props or not."""
    uris = {e.get("uri") for e in props.get("pips", []) + props.get("graphics", []) if e.get("uri") and "/" in str(e.get("uri"))}
    return {u: _fp(ctx, u) for u in sorted(uris)}


def render_overlay_partial(ctx: StageContext, tl: Timeline, props: dict) -> dict:
    """Re-render only the overlay frames the timeline changed and splice them in (roadmap G1.5); otherwise in full.

    Baseline = render/overlay.rendered.props.json, written only after a successful render or splice. Any failure in
    the partial path falls back to a full render, so this optimisation can never fail an edit."""
    import time

    from reel import rediff, splice

    out = ctx.ws.path("render", "overlay.mov")
    base = ctx.ws.path("render", "overlay.rendered.props.json")
    stamp = {"renderer": overlay.renderer_fingerprint(), "public": _public_fps(ctx, props)}
    saved = json.loads(base.read_text()) if base.exists() and out.exists() else {}
    old = saved.get("props") if all(saved.get(k) == v for k, v in stamp.items()) else None
    ranges = rediff.changed_ranges(old, props)
    base.unlink(missing_ok=True)
    meta = None
    t0 = time.time()
    if ranges == []:  # nothing the overlay draws changed: the current overlay.mov is already right
        meta = {"overlay_s": 0.0, "partial": {"ranges": [], "frames": 0}}
    elif ranges:
        chunks = []
        try:
            for k, (a, b) in enumerate(ranges):
                c = ctx.ws.path("render", f".overlay_chunk{k}.mov")
                overlay.render_overlay(props, c, public_dir=ctx.ws.root, frames=(a, b))
                chunks.append((a, b, c))
            splice.splice(out, chunks, out, total_f=int(props["duration_f"]), fps=tb.parse_rate(tl.fps))
            meta = {"overlay_s": round(time.time() - t0, 1),
                    "partial": {"ranges": [list(r) for r in ranges], "frames": sum(b - a + 1 for a, b in ranges)}}
        except Exception as exc:  # noqa: BLE001 — fall back to the full render
            log.warning("partial overlay render failed (%s); rendering in full", exc)
        finally:
            for _a, _b, c in chunks:
                c.unlink(missing_ok=True)
                c.with_suffix(".props.json").unlink(missing_ok=True)
    if meta is None:
        meta = overlay.render_overlay(props, out, public_dir=ctx.ws.root) | {"partial": None}
    else:
        atomic_write_json(out.with_suffix(".props.json"), props)  # variants re-render from the current props
    atomic_write_json(base, {**stamp, "props": props})
    return meta


OVERLAY = Stage(name="overlay", input_hash=_overlay_hash, outputs=lambda ctx: [ctx.ws.path("render", "overlay.mov")], run=_overlay)


def _composite_hash(ctx: StageContext) -> str:
    extra = {c.id: [_fp(ctx, f"render/behind_{c.id}.mov"), _fp(ctx, f"render/mattes/{c.id.removeprefix('cutout_')}.mkv")]
             for c in _cutout_titles(_timeline(ctx))}
    return hash_inputs({"base": _fp(ctx, "render/base.mov"), "overlay": _fp(ctx, "render/overlay.mov"), "behind": _fp(ctx, "render/behind.mov"),
                        "matte": _fp(ctx, "render/matte.mkv"), "code": _code_fp("overlay", "mix"), "v": VERSION, "crf": render.CRF,
                        "vbv": [render.MAXRATE, render.BUFSIZE],
                        **({"behind_cutouts": extra} if extra else {})})


def _composite(ctx: StageContext) -> dict:
    out = ctx.ws.path("render", "final.mp4")
    tl = _timeline(ctx)
    behind = behind_windows(ctx.ws.path, tl)
    meta = overlay.composite(tl, ctx.ws.path("render", "base.mov"), ctx.ws.path("render", "overlay.mov"), out, behind=behind)
    export = ctx.ws.path("export", "reel.mp4")
    export.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(out, export)
    # designed-scene renders (~35–80 MB each) the timeline no longer names: gone once the reel is made; the ones it names
    # stay (the cache keeps re-runs fast). Housekeeping only: it never fails a good composite.
    try:
        from reel import scene_kit

        gone = scene_kit.clean(ctx.ws.root, apply=True, tl=tl)
        if gone["files"]:
            meta = meta | {"scenes_cleaned": {"files": len(gone["files"]), "mb": round(gone["bytes"] / 1e6, 1)}}
    except Exception as exc:  # noqa: BLE001
        log.warning("scene cleanup after composite failed (%s); nothing else is affected", exc)
    return meta


COMPOSITE = Stage(name="composite", input_hash=_composite_hash,
                  outputs=lambda ctx: [ctx.ws.path("render", "final.mp4"), ctx.ws.path("export", "reel.mp4")], run=_composite)

# ------------------------------------------------------------------ QA + verdict


def _qa_hash(ctx: StageContext) -> str:
    from reel import config, cuts, verdict
    from reel import qa as qa_mod
    from reel.schemas.review import Review

    return hash_inputs({"final": _fp(ctx, "render/final.mp4"), "proof": _fp(ctx, "qa/proof_confirmed.json"), "rubric": _fp(ctx, "plan/rubric.json"),
                        "brief": _opt_file(ctx.options.get("brief")), "reference": _opt_file(ctx.options.get("reference")),
                        "persona": file_fingerprint(verdict.REVIEWER_PERSONA),
                        "schema": decide.schema(Review), "gates": config.QA_GATES, "trusted": config.REVIEWER_TRUSTED,
                        "code": hash_inputs([file_fingerprint(Path(m.__file__)) for m in (verdict, qa_mod, cuts)]),
                        "cut_inputs": [_fp(ctx, f) for f in ("timeline/timeline.json", "perception/words.json", "perception/edges.json")],
                        "skip_review": bool(ctx.options.get("skip_review")), **_model_key(ctx), **_qa_style_key(ctx)})


def _qa_style_key(ctx: StageContext) -> dict:
    """Coverage-first: a style with coverage targets or the creative critic adds its own content and that code to the QA
    hash (the gate and the critic read them). Other reels: no key, old hashes unchanged."""
    from reel import styles

    try:
        st = styles.for_brief(brief_mod.load_brief(ctx.options.get("brief")) or brief_mod.load_brief(project.brief_path(ctx.ws)))
    except Exception:  # noqa: BLE001
        return {}
    from reel import coverage, creative_critic

    if st is None or not (coverage.targets(st) or creative_critic.enabled(st)):
        return {}
    from reel.schemas.review import CreativeReview

    return {"coverage_style": [_house_style_fp(ctx), file_fingerprint(Path(coverage.__file__)), file_fingerprint(Path(creative_critic.__file__)),
                               decide.schema(CreativeReview) if creative_critic.enabled(st) else None]}


def _qa(ctx: StageContext) -> dict:
    from reel import verdict

    return verdict.run(ctx.ws, ctx.options, _caller(ctx))


QA = Stage(name="qa", input_hash=_qa_hash, outputs=lambda ctx: [ctx.ws.path("qa", "verdict.json"), ctx.ws.path("qa", "verdict.md"),
                                                                ctx.ws.path("qa", "cuts.json")], run=_qa)

# ------------------------------------------------------------------ cover frame (cap.export.cover_frame)


def _cover_hash(ctx: StageContext) -> str:
    from reel import cover

    return hash_inputs({f: _fp(ctx, f) for f in ("render/base.mov", "timeline/timeline.json", "plan/story.json", "plan/finish.json",
                                                 "perception/words.json")}
                       | {"code": _code_fp("cover", "cuts"), "model": cover.LANDMARKER_SHA256, "font": cover.INTER_SHA256, "v": VERSION})


def _cover(ctx: StageContext) -> dict:
    from reel import cover

    story = project.load_json_model(StoryPlan, ctx.ws.path("plan", "story.json"))
    fin = project.load_json_model(FinishPlan, ctx.ws.path("plan", "finish.json"))
    try:
        return cover.build(ctx.ws, _timeline(ctx), story, fin, project.word_table(ctx.ws))
    except Exception as exc:  # noqa: BLE001 — a thumbnail must never stop packaging and delivery
        log.exception("cover failed; falling back to a plain frame")
        out = ctx.ws.path("render", "cover")
        out.mkdir(parents=True, exist_ok=True)
        tl = _timeline(ctx)
        fps = tb.parse_rate(tl.fps)
        at = float(Fraction(min(tl.duration_f - 1, max(0, tl.duration_f // 10))) / fps)  # early, past the first cut usually
        for name in ("cover_clean.jpg", "cover.jpg"):
            tools.ffmpeg(["-y", "-ss", f"{at:.3f}", "-i", str(ctx.ws.path("render", "base.mov")), "-frames:v", "1", "-vf", "scale=1080:1920",
                          "-q:v", "2", str(out / name)])
        f = round(at * fps)
        atomic_write_json(out / "cover.json", {"error": f"{type(exc).__name__}: {exc}", "frame": f, "tc": f"{int(at // 60)}:{at % 60:05.2f}",
                                               "title": "", "fallback": "plain frame at 10 % of the reel; rerun with --force cover"})
        return {"error": f"{type(exc).__name__}: {exc}", "fallback_frame": f}


COVER = Stage(name="cover", input_hash=_cover_hash, run=_cover,
              outputs=lambda ctx: [ctx.ws.path("render", "cover", f) for f in ("cover.jpg", "cover_clean.jpg", "cover.json")])

# ------------------------------------------------------------------ hook preview in two looks (roadmap G1.6)


def _preview_hash(ctx: StageContext) -> str:
    return hash_inputs({"timeline": _fp(ctx, "timeline/timeline.json"), "finish": _fp(ctx, "plan/finish.json"), "brand": _opt_file(ctx.options.get("brand")),
                        "code": _code_fp("preview", "render", "overlay"), "renderer": overlay.renderer_fingerprint(), "v": VERSION})


def _preview(ctx: StageContext) -> dict:
    """export/preview/hook_A.mp4 (the Editor's look) and hook_B.mp4 (another caption style + a contrasting colour look,
    where the brand kit doesn't lock them), the opening seconds only, plus preview.json for the A/B choice."""
    from reel import preview
    from reel.validate import errors, validate_finish

    inp = _inputs(ctx)
    story = project.load_json_model(StoryPlan, ctx.ws.path("plan", "story.json"))
    fin = project.load_json_model(FinishPlan, ctx.ws.path("plan", "finish.json"))
    options = {"A": fin}
    fam_b, look_b = preview.alternative(fin, story, inp.idx.caption_families, inp.brand)
    if fam_b or look_b:
        fin_b = preview.variant(fin, fam_b, look_b)
        if not errors(validate_finish(fin_b, story, inp.words, inp.idx, inp.kids)):
            options["B"] = fin_b
    out = ctx.ws.path("export", "preview")
    out.mkdir(parents=True, exist_ok=True)
    fps = tb.parse_rate(_timeline(ctx).fps)
    n = None
    looks = {}
    for name, f in options.items():
        tl, _adapted = compile_for(ctx, inp, story, f)
        n = n or min(tl.duration_f, preview.hook_end_f(tl, story) + round(preview.TAIL_S * fps))
        short = preview.trim(tl, n)
        from reel import scene_kit

        scene_kit.ensure(short, ctx.ws.root)  # designed scenes in the opening (cached: the full render reuses them)
        base, ov = out / f".base_{name}.mov", out / f".overlay_{name}.mov"
        luts, _m = clip_luts(ctx, short)
        render.render_base(short, ctx.ws.root, base, faces=_faces(ctx), luts=luts, scenes=_read_json(ctx, "perception", "scenes.json"),
                           speakers=_speakers(ctx))
        props = overlay.build_props(short, ctx.ws.root, _faces(ctx), _read_json(ctx, "perception", "ocr.json"),
                                    _read_json(ctx, "perception", "scenes.json"), _speakers(ctx))
        overlay.render_overlay(props, ov, public_dir=ctx.ws.root)
        preview.quick_composite(base, ov, out / f"hook_{name}.mp4")
        for tmp in (base, ov, ov.with_suffix(".props.json")):
            tmp.unlink(missing_ok=True)
        looks[name] = {"caption_family": tl.captions.family if tl.captions else None, "look": tl.grade.look, "file": f"export/preview/hook_{name}.mp4",
                       "plan": {"caption_family": fam_b, "look": look_b} if name == "B" else {}}
    atomic_write_json(out / "preview.json", {"frames": n, "seconds": round(float(n / fps), 2), "options": looks, "chosen": None})
    return {"options": sorted(looks), "frames": n}


PREVIEW = Stage(name="preview", input_hash=_preview_hash, outputs=lambda ctx: [ctx.ws.path("export", "preview", "preview.json")], run=_preview)


# ------------------------------------------------------------------ story check-in (roadmap 3a.1)


def _checkin_hash(ctx: StageContext) -> str:
    from reel import checkin

    return hash_inputs({"story": _fp(ctx, "plan/story.json"), "takes": _fp(ctx, "tables/takes.json"), "brief": _opt_file(ctx.options.get("brief")),
                        "code": file_fingerprint(Path(checkin.__file__)), "v": VERSION})


def _checkin(ctx: StageContext) -> dict:
    from reel import checkin

    return checkin.build(ctx.ws, _inputs(ctx))


CHECKIN = Stage(name="checkin", input_hash=_checkin_hash, outputs=lambda ctx: [ctx.ws.path("plan", "checkin.json")], run=_checkin)


def checkin_pipeline(base: list[Stage]) -> list[Stage]:
    """`run --story-checkin`: the given pipeline up to the story pass, then the check-in; the run ends there."""
    names = [s.name for s in base]
    return [*base[:names.index("story") + 1], CHECKIN]


def preview_pipeline() -> list[Stage]:
    """`run --preview-first`: everything up to the compiled timeline, then the two hook previews; the run ends there."""
    return [*STAGES[:STAGES.index(COMPILE) + 1], PREVIEW]


# ------------------------------------------------------------------ post copy pack (roadmap G1.1)


def _kept_text(ctx: StageContext) -> str:
    story = project.load_json_model(StoryPlan, ctx.ws.path("plan", "story.json"))
    by = project.word_table(ctx.ws).by_index()
    return "\n".join(" ".join(by[i].text for i in range(it.word_start, it.word_end + 1) if i in by) for it in story.items)


def _copy_hash(ctx: StageContext) -> str:
    from reel import postcopy

    return hash_inputs({"story": _fp(ctx, "plan/story.json"), "summary": _fp(ctx, "tables/summary.md"), "words": _fp(ctx, "perception/words.json"),
                        "timeline": _fp(ctx, "timeline/timeline.json"),  # the credits it must leave room for
                        "brief": _opt_file(project.brief_path(ctx.ws, ctx.options)), "brand": _opt_file(ctx.options.get("brand")),
                        "persona": file_fingerprint(postcopy.PERSONA), "schema": postcopy.schema(), "code": _code_fp("postcopy"),
                        **_model_key(ctx)})


def _copy(ctx: StageContext) -> dict:
    from reel import library, postcopy

    summary = ctx.ws.path("tables", "summary.md")
    credits = library.credit_lines(_timeline(ctx), project.indexes(ctx.ws))
    out = postcopy.write(ctx.ws.root, _caller(ctx), kept_text=_kept_text(ctx), summary=summary.read_text() if summary.exists() else "",
                         brief=brief_mod.load_brief(project.brief_path(ctx.ws, ctx.options)), brand=brief_mod.load_brand(ctx.options.get("brand")),
                         credits=credits, log_file=ctx.ws.path("log", "runs.jsonl"))
    atomic_write_json(ctx.ws.path("plan", "copy.json"), out)
    if out["status"] != "ok":
        log.warning("post copy %s: %s", out["status"], out.get("reason") or "; ".join(out.get("problems", [])))
    return {"status": out["status"], "problems": len(out.get("problems", []))}


COPY = Stage(name="copy", input_hash=_copy_hash, outputs=lambda ctx: [ctx.ws.path("plan", "copy.json")], run=_copy)


# ------------------------------------------------------------------ NLE package (every run, ADR-0018)


def _package_hash(ctx: StageContext) -> str:
    from reel import package

    files = ["render/final.mp4", "render/overlay.mov", "timeline/timeline.json", "plan/story.json", "plan/finish.json", "qa/verdict.json",
             "render/cover/cover.json", "render/cover/cover.jpg", "plan/copy.json", *(f"render/stems/{b}.wav" for b in package.STEMS)]
    from reel import licences

    # the brief, licence registry and subscriptions decide the licence gate: a change re-checks and re-writes the manifest
    return hash_inputs({f: _fp(ctx, f) for f in files} | {"code": _code_fp("package", "licences"), "v": VERSION,
                                                          "licences": licences.fingerprint(project.brief_path(ctx.ws, ctx.options))})


def _package(ctx: StageContext) -> dict:
    from reel import package
    from reel.runner import load_state

    tl = _timeline(ctx)
    gate = licence_gate(ctx, tl)
    story = project.load_json_model(StoryPlan, ctx.ws.path("plan", "story.json"))
    fin = project.load_json_model(FinishPlan, ctx.ws.path("plan", "finish.json"))
    comp = load_state(ctx.ws)["stages"].get("composite", {}).get("meta", {})
    v = _read_json(ctx, "qa", "verdict.json") or {}
    return package.build(ctx.ws, tl, story, fin, project.word_table(ctx.ws), project.indexes(ctx.ws), lufs_in=comp.get("lufs_in"), verdict=v.get("status"),
                         gate=gate)


def _package_valid(ctx: StageContext) -> bool:
    """A delivered package stays valid only while its licences do (a lapsed subscription, a ledger entry from another client)."""
    licence_gate(ctx)
    return True


PACKAGE = Stage(name="package", input_hash=_package_hash,
                outputs=lambda ctx: [ctx.ws.path("export", "package", f) for f in ("reel.mp4", "overlay.mov", "timeline.fcpxml", "timeline.otio",
                                                                                     "captions.srt", "edit_list.md", "README.md",
                                                                                     "licences/manifest.json")],
                run=_package, validate=_package_valid)

# ------------------------------------------------------------------ delivery variants + review copy


def _deliverables(ctx: StageContext) -> list[str]:
    from reel import brief as b, variants

    brief = b.load_brief(ctx.options.get("brief"))
    # brief deliverables + extra ones asked for at delivery time (Reel Studio "Deliver"; kept in run_options.json
    # so a delivery never edits the brief, whose fingerprint would re-ask the Editor)
    wanted = [*(brief.deliverables if brief else []), *(ctx.options.get("deliverables") or [])]
    return [d for d in dict.fromkeys(wanted) if d in variants.PROFILES]


def _variants_hash(ctx: StageContext) -> str:
    from reel import variants

    return hash_inputs({f: _fp(ctx, f) for f in ("render/final.mp4", "render/base.mov", "timeline/timeline.json", "render/overlay.props.json")}
                       | {"deliverables": _deliverables(ctx), "renderer": overlay.renderer_fingerprint(),
                          "code": file_fingerprint(Path(variants.__file__)), "v": VERSION})


def _variants(ctx: StageContext) -> dict:
    from reel import variants

    tl = _timeline(ctx)
    out = {"review": variants.review_copy(ctx.ws, tl, (_read_json(ctx, "qa", "verdict.json") or {}).get("status"))}
    for name in _deliverables(ctx):
        out[name] = variants.make_variant(ctx.ws, tl, name)
    from fractions import Fraction

    from reel import timebase as tb

    out["platform_notes"] = variants.platform_notes(float(Fraction(tl.duration_f) / tb.parse_rate(tl.fps)))
    return out


VARIANTS = Stage(name="variants", input_hash=_variants_hash,
                 outputs=lambda ctx: [ctx.ws.path("export", "review", "review.mp4"),
                                      *(ctx.ws.path("export", "variants", f"reel_{n}.mp4") for n in _deliverables(ctx))],
                 run=_variants)

STAGES = [STOCK, BROLL, REFERENCE, RUBRIC, STORY, FINISH, DESIGN, COMPILE, RENDER, OVERLAY, COMPOSITE, QA, COVER, COPY, PACKAGE, VARIANTS]
