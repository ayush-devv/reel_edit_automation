"""Cut check: calibrate the clean-cut rule against the owner's ears (design: priorities-design.md §1, step 1c).

  reel cutcheck prepare --projects <id> …   1.5 s snippets of the final reels, centred on every base cut the old
                                            `cut_in_word` gate flagged plus a seeded random sample of the others,
                                            into eval/cutcheck/<project>/<NN>.mp4 + eval/cutcheck/manifest.json
  (Studio "Cut check" page)                 the owner answers clipped / click / fine per snippet →
                                            eval/cutcheck/results.json {"votes": [{id, answer, at}]}
  reel cutcheck summary                     agreement of the old gate and of the new rule with the answers, and the
                                            QUIET_DB (15–35 dB) that agrees best → eval/cutcheck/summary.json

The summary recommends; it never changes boundaries.QUIET_DB.
"""

from __future__ import annotations

import json
import random
import time
from fractions import Fraction
from pathlib import Path

from reel import boundaries, config, cuts, project, tools
from reel import timebase as tb
from reel.schemas.timeline import Timeline
from reel.workspace import Workspace, atomic_write_json

OUT_DIR = config.EVAL_DIR / "cutcheck"
TOTAL = 40  # snippets across all the reels
SEED = 7
SNIPPET_S = 1.5
WIDTH = 540
ANSWERS = ("clipped", "click", "fine")
BAD = {"clipped", "click"}
GRID = range(15, 36)  # QUIET_DB candidates, dB


def final_video(ws: Workspace) -> Path | None:
    """The reel as delivered: render/final.mp4, else the first export/*.mp4."""
    f = ws.path("render", "final.mp4")
    if f.exists():
        return f
    return next(iter(sorted(ws.path("export").glob("*.mp4"))), None) if ws.path("export").exists() else None


def _side(lv: boundaries.Levels | None, t_us: int) -> tuple[float | None, float | None]:
    """(loudest level within ±20 ms, the floor term of `quiet`), both relative to the clip's speech level."""
    if lv is None:
        return None, None
    return (round(lv.window_max(t_us) - lv.speech_db, 3), round(lv.floor_db + boundaries.FLOOR_MARGIN_DB - lv.speech_db, 3))


def rule_clean(new_rule: dict, quiet_db: float) -> bool:
    """The new rule re-evaluated at another QUIET_DB from the stored relative levels (an unmeasured side counts as
    clean, as in the gate)."""
    for side in ("out", "in"):
        rel, floor = new_rule.get(f"rel_db_{side}"), new_rule.get(f"floor_rel_{side}")
        if rel is not None and rel > max(floor, -quiet_db):
            return False
    return True


def project_cuts(ws: Workspace, *, cache: bool = True) -> list[dict]:
    """Every base cut of the project's reel: where it is, what the old gate said, what the new rule says."""
    tl = Timeline.model_validate_json(ws.path("timeline", "timeline.json").read_text())
    fps = tb.parse_rate(tl.fps)
    words = project.word_table(ws)
    edges = project.edges(ws) or {}
    by_clip: dict[str, list] = {}
    for w in words.words:
        by_clip.setdefault(w.clip, []).append(w)
    base = sorted((c for c in tl.video if c.id.startswith("v_")), key=lambda c: c.at_f)
    levels = boundaries.load_all(ws.root, sorted({c.asset for c in base}), cache=cache)
    out = []
    for a, b in zip(base, base[1:]):
        old = cuts.words_cut(a, "out", by_clip, edges, fps) + cuts.words_cut(b, "in", by_clip, edges, fps)
        ro, fo = _side(levels.get(a.asset), a.src_out_us)
        ri, fi = _side(levels.get(b.asset), b.src_in_us)
        nr = {"rel_db_out": ro, "rel_db_in": ri, "floor_rel_out": fo, "floor_rel_in": fi}
        cont = cuts.continuous(a, b)
        nr = {"clean": True if cont else rule_clean(nr, boundaries.QUIET_DB), **nr}
        out.append({"project": ws.root.name, "f": b.at_f, "t_s": round(float(Fraction(b.at_f) / fps), 3), "cut": f"{a.id[2:]}→{b.id[2:]}",
                    "old_gate": bool(old), "old_words": [w["text"] for w in old], "continuous": cont, "new_rule": nr})
    return out


def _snippet(final: Path, t_s: float, out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    t0 = max(0.0, t_s - SNIPPET_S / 2)
    tools.ffmpeg(["-y", "-ss", f"{t0:.3f}", "-i", str(final), "-t", f"{SNIPPET_S:.3f}", "-map", "0:v:0", "-map", "0:a:0?",
                  "-vf", f"scale={WIDTH}:-2", "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p",
                  "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", str(out)])


def _resolve(root: Path, pid: str) -> Path:
    p = Path(pid).expanduser()
    return p.resolve() if p.is_dir() else (root / pid).resolve()


def prepare(projects_root: Path, ids: list[str], out_dir: Path = OUT_DIR, *, total: int = TOTAL, seed: int = SEED,
            cache: bool = True, force: bool = False) -> dict:
    """Snippets + manifest. Refuses to replace a cut set that already has votes (the ids would point at other cuts)."""
    out_dir = Path(out_dir)
    res = out_dir / "results.json"
    if res.exists() and not force:
        try:
            votes = json.loads(res.read_text()).get("votes", [])
        except (OSError, ValueError):
            votes = []
        if votes:
            raise RuntimeError(f"{res} already holds {len(votes)} vote(s) for the current snippets; "
                               "run `reel cutcheck summary` first, or pass --force to start a new check")
    found = []
    for order, pid in enumerate(ids):
        ws = Workspace(_resolve(Path(projects_root), pid))
        final = final_video(ws)
        if final is None:
            raise FileNotFoundError(f"{ws.root}: no render/final.mp4 or export/*.mp4")
        found += [(order, ws, final, c) for c in project_cuts(ws, cache=cache)]
    flagged = [x for x in found if x[3]["old_gate"]]
    pool = [x for x in found if not x[3]["old_gate"] and not x[3]["continuous"]]
    picked = flagged + random.Random(seed).sample(pool, min(len(pool), max(0, total - len(flagged))))
    snippets = []
    for _order, ws, final, c in sorted(picked, key=lambda x: (x[0], x[3]["f"])):
        name = ws.root.name
        n = sum(1 for s in snippets if s["project"] == name) + 1
        if n == 1:
            for old in (out_dir / name).glob("*.mp4") if (out_dir / name).exists() else []:
                old.unlink()
        rel = f"{name}/{n:02d}.mp4"
        _snippet(final, c["t_s"], out_dir / rel)
        snippets.append({"id": f"{name}:{n:02d}", "project": name, "file": rel, "t_s": c["t_s"], "cut": c["cut"],
                         "old_gate": c["old_gate"], "old_words": c["old_words"], "new_rule": c["new_rule"]})
    manifest = {"created": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "quiet_db": boundaries.QUIET_DB, "seed": seed, "total": total,
                "answers": list(ANSWERS), "snippets": snippets}
    atomic_write_json(out_dir / "manifest.json", manifest)
    if force and res.exists():
        res.rename(res.with_name(f"results.{time.strftime('%Y%m%d-%H%M%S')}.json"))  # keep the old answers, out of the way
    return manifest


def _score(rows: list[tuple[bool, bool]]) -> dict:
    """rows = (predicted bad, voted bad)."""
    tp = sum(p and v for p, v in rows)
    tn = sum(not p and not v for p, v in rows)
    fp = sum(p and not v for p, v in rows)
    fn = sum(v and not p for p, v in rows)
    return {"agreement": round((tp + tn) / len(rows), 3) if rows else None, "caught": tp, "missed": fn, "false_alarms": fp, "agreed_fine": tn}


def summary(out_dir: Path = OUT_DIR) -> dict:
    out_dir = Path(out_dir)
    manifest = json.loads((out_dir / "manifest.json").read_text())
    res = out_dir / "results.json"
    votes = json.loads(res.read_text()).get("votes", []) if res.exists() else []
    last: dict[str, dict] = {}
    for v in sorted((v for v in votes if v.get("answer") in ANSWERS), key=lambda v: v.get("at") or 0):
        last[v["id"]] = v  # a changed answer: the latest counts
    voted = [(s, last[s["id"]]["answer"] in BAD) for s in manifest["snippets"] if s["id"] in last]
    grid = [{"quiet_db": q, **_score([(not rule_clean(s["new_rule"], q), bad) for s, bad in voted])} for q in GRID]
    best = max(grid, key=lambda g: (g["agreement"] or 0, -abs(g["quiet_db"] - boundaries.QUIET_DB))) if voted else None
    out = {"created": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "snippets": len(manifest["snippets"]), "votes": len(voted),
           "bad": sum(bad for _s, bad in voted),
           "answers": {a: sum(1 for s in manifest["snippets"] if last.get(s["id"], {}).get("answer") == a) for a in ANSWERS},
           "old_gate": _score([(s["old_gate"], bad) for s, bad in voted]),
           "new_rule": {"quiet_db": boundaries.QUIET_DB, **_score([(not s["new_rule"]["clean"], bad) for s, bad in voted])},
           "grid": grid,
           "recommendation": ({"quiet_db": best["quiet_db"], "agreement": best["agreement"], "current_quiet_db": boundaries.QUIET_DB,
                               "note": "not applied: set boundaries.QUIET_DB by hand if you accept it"} if best else None),
           "disagreements": [{"id": s["id"], "cut": s["cut"], "answer": last[s["id"]]["answer"], "old_gate": s["old_gate"],
                              "new_rule_clean": s["new_rule"]["clean"]} for s, bad in voted
                             if s["old_gate"] != bad or s["new_rule"]["clean"] == bad]}
    atomic_write_json(out_dir / "summary.json", out)
    return out


def _print_summary(s: dict) -> None:
    print(f"{s['votes']} of {s['snippets']} snippet(s) answered; {s['bad']} heard as clipped or click ({s['answers']})")
    if not s["votes"]:
        print("no answers yet — answer the snippets on Studio's Cut check page first")
        return
    for name, key in (("old gate (ASR ∩ heard edges)", "old_gate"), (f"new rule (QUIET_DB {s['new_rule']['quiet_db']:.0f})", "new_rule")):
        g = s[key]
        print(f"  {name:34} agreement {g['agreement']:.0%}  caught {g['caught']}, missed {g['missed']}, false alarms {g['false_alarms']}")
    r = s["recommendation"]
    print(f"  best QUIET_DB in {GRID.start}–{GRID.stop - 1} dB: {r['quiet_db']} (agreement {r['agreement']:.0%}; now {r['current_quiet_db']:.0f}) — {r['note']}")


def _cmd(args) -> int:
    out = Path(args.out).expanduser().resolve() if args.out else OUT_DIR
    if args.cutcheck_cmd == "prepare":
        if args.root:
            root = Path(args.root).expanduser().resolve()
        else:
            from reel.studio.settings import Settings

            root = Settings().projects_root
        m = prepare(root, args.projects, out, total=args.total, seed=args.seed, cache=not args.no_level_cache, force=args.force)
        flagged = sum(s["old_gate"] for s in m["snippets"])
        print(f"{len(m['snippets'])} snippet(s) ({flagged} the old gate flagged) → {out / 'manifest.json'}")
        return 0
    s = summary(out)
    _print_summary(s)
    print(f"→ {out / 'summary.json'}")
    return 0


def add_cli(sub) -> None:
    p = sub.add_parser("cutcheck", help="calibrate the clean-cut rule by ear: snippets at cuts, then agreement + the best QUIET_DB")
    csub = p.add_subparsers(dest="cutcheck_cmd", required=True)
    q = csub.add_parser("prepare", help="1.5 s snippets at every cut the old gate flagged + a random sample → eval/cutcheck/")
    q.add_argument("--projects", nargs="+", required=True, help="project ids (folders in the projects folder) or paths")
    q.add_argument("--root", help="projects folder (default: the Studio's)")
    q.add_argument("--total", type=int, default=TOTAL, help=f"snippets across all reels (default {TOTAL}; every flagged cut is kept)")
    q.add_argument("--seed", type=int, default=SEED)
    q.add_argument("--out", help="output folder (default eval/cutcheck)")
    q.add_argument("--no-level-cache", action="store_true", help="don't write perception/levels into the projects (read-only use)")
    q.add_argument("--force", action="store_true", help="start a new check even though results.json has votes (they are kept aside)")
    q = csub.add_parser("summary", help="agreement of the old gate and the new rule with your answers; the best QUIET_DB")
    q.add_argument("--out", help="folder with manifest.json and results.json (default eval/cutcheck)")
    p.set_defaults(func=_cmd)
