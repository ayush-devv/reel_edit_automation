"""Caption-free gold discovery (priorities-design §2b, §3): audio fingerprints instead of YouTube captions.

For each channel (with a language tag en | hi | hinglish):
  1. list its Shorts and its latest long episodes (`--flat-playlist`: metadata only);
  2. download AUDIO ONLY (bestaudio m4a) for the Shorts and the last N episodes (> 10 min);
  3. fingerprint-match every Short against every episode (audiomatch: 2 s chunks, z ≥ 7);
  4. keep a Short when ≥ 70 % of it is found in ONE episode within a ≤ 4-minute stretch;
  5. only for kept pairs: download the Short (video) and the matched episode stretch (`--download-sections`,
     padded to a ~2.5-minute client clip), re-check the pair by audio, and write samples/gold/<id>/ like the
     existing pairs (brief.json, source.json with language, channel, URLs, match share and spans).

Rate-limited (a pause between every YouTube request), resumable (samples/_goldsrc/discover_state.json: every
listing, download and Short×episode score is kept), and it stops at the first HTTP 429 (state saved; re-run
later to continue). Never uses browser cookies. `--dry-run` stops after the listing.

Internal evaluation only: everything stays in the gitignored samples/ folder, never redistributed.

usage (engine venv, from the repo root):
  SSL_CERT_FILE=~/.mac-ca-bundle.pem engine/.venv/bin/python tools/goldset/discover.py \
      --channel @TheDiaryOfACEO=en --channel @SomeHindiPodcast=hinglish [--channels list.yaml] \
      [--shorts 20] [--episodes 8] [--max-pairs 4] [--sleep 8] [--dry-run]
  list.yaml: [{handle: "@x", language: hinglish, genre: genre.podcast_clip}, ...]
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import sys
import time
from pathlib import Path
from typing import Callable

import numpy as np

sys.path.insert(0, str(Path(__file__).parent))
import audiomatch  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
LANGS = ("en", "hi", "hinglish")
MIN_SHARE = 0.70  # share of the Short's 2 s chunks found in one episode (the existing rejection rule)
VERIFY_MIN = 0.60  # after download: share of the final found in the raw window (catches a wrong window)
MAX_SPAN_S = 240.0  # a Short cut from more than 4 minutes of an episode is not one clip
MIN_EPISODE_S = 600.0
MIN_SHORT_S = 8.0
RAW_TARGET_S = 150.0  # simulated client clip around the matched span
DEFAULT_GENRE = "genre.podcast_clip"


class RateLimited(RuntimeError):
    pass


# YouTube throttles yt-dlp with HTTP 429, or with a "confirm you're not a bot" / "session has been rate-limited" page
THROTTLED = re.compile(r"HTTP Error 429|status(?: code)? 429|too many requests|rate.?limit|not a bot", re.I)
# errors that will not go away on a retry: the video is skipped for good (anything else is retried next run)
PERMANENT = re.compile(r"private video|members.only|join this channel|video unavailable|has been removed|no longer available|"
                       r"account .* terminated|age.restricted|confirm your age|copyright", re.I)


def is_throttled(message: str) -> bool:
    return bool(THROTTLED.search(message.replace("’", "'")))


def is_permanent(message: str) -> bool:
    return bool(PERMANENT.search(message)) and not is_throttled(message)


def _stop_if_throttled(exc: Exception) -> None:
    if isinstance(exc, RateLimited):
        raise exc
    if is_throttled(str(exc)):
        raise RateLimited(f"YouTube is throttling us ({_first_line(exc)}): stopped; state is saved, re-run later") from exc


# ------------------------------------------------------------------ state (resumable)


class State:
    """Everything already done, in one JSON file written atomically after each step."""

    def __init__(self, path: Path):
        self.path = path
        self.data = json.loads(path.read_text()) if path.exists() else {}
        self.data.setdefault("version", 1)
        for k in ("channels", "audio", "scores", "pairs", "unavailable"):
            self.data.setdefault(k, {})

    @property
    def channels(self) -> dict:
        return self.data["channels"]

    @property
    def audio(self) -> dict:
        return self.data["audio"]

    @property
    def scores(self) -> dict:  # short id → {episode id: [share, span start s, span end s]}
        return self.data["scores"]

    @property
    def pairs(self) -> dict:  # gold id → {status: built | rejected | overlap | failed, ...}
        return self.data["pairs"]

    @property
    def unavailable(self) -> dict:  # video id → why it could not be downloaded (members-only, removed …): skipped
        return self.data["unavailable"]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=1, ensure_ascii=False))
        os.replace(tmp, self.path)


# ------------------------------------------------------------------ pure selection logic


def select_pair(scores: dict[str, list[float]], *, min_share: float = MIN_SHARE, max_span_s: float = MAX_SPAN_S):
    """The episode a Short was cut from: (episode id, share, start s, end s), or None.
    Best share wins; it must reach `min_share` in that one episode, within a `max_span_s` stretch."""
    if not scores:
        return None
    eid, (share, s, e) = max(scores.items(), key=lambda kv: (kv[1][0], kv[0]))
    if share < min_share or e <= s or e - s > max_span_s:
        return None
    return eid, share, s, e


def raw_window(s: float, e: float, episode_s: float | None = None, target_s: float = RAW_TARGET_S) -> tuple[float, float]:
    """The matched span padded on both sides to about `target_s` (a client's raw clip), inside the episode."""
    pad = max(0.0, (target_s - (e - s)) / 2)
    lo, hi = max(0.0, s - pad), e + pad
    if episode_s:
        hi = min(hi, episode_s)
    return round(lo, 1), round(hi, 1)


def overlaps(a: tuple[float, float], b: tuple[float, float]) -> bool:
    return a[0] < b[1] and b[0] < a[1]


def gold_id(handle: str, short_id: str) -> str:
    return f"{handle.lstrip('@').lower()}_{short_id}"


def parse_channels(specs: list[str], file: Path | None) -> list[dict]:
    out = []
    if file:
        import yaml

        for c in yaml.safe_load(file.read_text()) or []:
            out.append({"handle": c["handle"], "language": c["language"], "genre": c.get("genre", DEFAULT_GENRE)})
    for s in specs:
        handle, _, lang = s.partition("=")
        out.append({"handle": handle, "language": lang, "genre": DEFAULT_GENRE})
    for c in out:
        if not c["handle"].startswith("@"):
            raise SystemExit(f"channel {c['handle']!r}: use the @handle")
        if c["language"] not in LANGS:
            raise SystemExit(f"channel {c['handle']}: language {c['language']!r} must be one of {', '.join(LANGS)}")
    return out


# ------------------------------------------------------------------ YouTube (the only network part)


class YouTube:
    """yt-dlp with a pause before every request, no cookies, and HTTP 429 turned into RateLimited."""

    def __init__(self, sleep_s: float = 8.0):
        self.sleep_s, self._last = sleep_s, 0.0

    def _pause(self) -> None:
        wait = self.sleep_s * random.uniform(0.8, 1.3) - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()

    def _ydl(self, **kw):
        import yt_dlp

        opts = {"compat_opts": {"no-certifi"}, "js_runtimes": {"node": {}}, "quiet": True, "no_warnings": True, "noprogress": True,
                "retries": 2, "sleep_interval_requests": 1.0, **kw}
        assert "cookiesfrombrowser" not in opts and "cookiefile" not in opts  # never browser cookies (owner's rule)
        return yt_dlp.YoutubeDL(opts)

    def _call(self, fn):
        import yt_dlp

        self._pause()
        try:
            return fn()
        except yt_dlp.utils.DownloadError as exc:
            _stop_if_throttled(exc)
            raise

    def list_tab(self, handle: str, tab: str, n: int) -> list[dict]:
        def go():
            with self._ydl(extract_flat=True, playlistend=n, skip_download=True) as y:
                return y.extract_info(f"https://www.youtube.com/{handle}/{tab}", download=False)
        info = self._call(go) or {}
        return [{"id": e["id"], "title": e.get("title"), "duration": e.get("duration")} for e in (info.get("entries") or [])[:n] if e.get("id")]

    def audio(self, video_id: str, out_dir: Path) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)

        def go():
            with self._ydl(format="bestaudio[ext=m4a]/bestaudio", outtmpl=str(out_dir / "%(id)s.%(ext)s")) as y:
                y.download([f"https://www.youtube.com/watch?v={video_id}"])
        self._call(go)
        return next(p for p in out_dir.glob(f"{video_id}.*") if not p.name.endswith(".part"))

    def video(self, url: str, out: Path, section: tuple[float, float] | None = None) -> Path:
        out.parent.mkdir(parents=True, exist_ok=True)
        opts = {"format": "bv*[height<=1920][ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b", "merge_output_format": "mp4", "outtmpl": str(out.with_suffix(".%(ext)s"))}
        if section:
            import yt_dlp

            opts["download_ranges"] = yt_dlp.utils.download_range_func(None, [section])
            opts["force_keyframes_at_cuts"] = True

        def go():
            with self._ydl(**opts) as y:
                y.download([url])
        self._call(go)
        return out


def decode_audio(path: Path) -> np.ndarray:
    sys.path.insert(0, str(ROOT / "engine" / "src"))
    from reel import config

    return audiomatch.decode(path, str(config.ffmpeg_path()))


# ------------------------------------------------------------------ the pipeline


def discover(channels: list[dict], *, yt, state: State, root: Path = ROOT, shorts_n: int = 20, episodes_n: int = 8, max_pairs: int = 4,
             dry_run: bool = False, relist: bool = False, load_audio: Callable[[Path], np.ndarray] = decode_audio,
             log: Callable[[str], None] = print) -> dict:
    """Run every step that is not already in `state`. Returns {handle: {"shorts", "episodes", "pairs"}}."""
    src, gold = root / "samples" / "_goldsrc", root / "samples" / "gold"
    summary = {}
    for c in channels:  # 1. listing (metadata only)
        h = c["handle"]
        ch = state.channels.get(h)
        if ch is None or relist:
            try:
                shorts = yt.list_tab(h, "shorts", shorts_n)
                vids = yt.list_tab(h, "videos", episodes_n * 3)  # the videos tab mixes in short uploads: list more, keep long ones
            except Exception as exc:  # noqa: BLE001 — a wrong handle or a channel without a Shorts tab: skip that channel
                _stop_if_throttled(exc)
                log(f"{h}: listing failed — {_first_line(exc)}")
                summary[h] = {"shorts": 0, "episodes": 0, "pairs": [], "error": _first_line(exc)}
                continue
            eps = [v for v in vids if v.get("duration") is None or v["duration"] > MIN_EPISODE_S][:episodes_n]
            ch = state.channels[h] = {"language": c["language"], "genre": c["genre"], "listed": time.time(), "shorts": shorts, "episodes": eps}
            state.save()
        log(f"{h} [{c['language']}]: {len(ch['shorts'])} shorts, {len(ch['episodes'])} episodes"
            + ("" if ch["episodes"] else " — no long episodes: this channel cannot give pairs"))
        summary[h] = {"shorts": len(ch["shorts"]), "episodes": len(ch["episodes"]), "pairs": []}
    if dry_run:
        return summary
    for c in channels:
        h = c["handle"]
        ch = state.channels.get(h)
        if not ch or not ch["episodes"]:  # listing failed, or nothing long to cut from
            continue
        _download_audio(ch, state, yt, root, src / h.lstrip("@") / "audio", log)  # 2. audio only
        _score(ch, state, root, load_audio, log)  # 3. fingerprints
        summary[h]["pairs"] = _keep_pairs(h, ch, state, yt, gold, max_pairs, load_audio, log)  # 4 + 5
        log(f"{h}: {len(summary[h]['pairs'])} gold pair(s)")
    return summary


FINAL_STATES = ("built", "rejected", "overlap")  # a "failed" pair (a download error) is retried on the next run


def _first_line(exc: Exception) -> str:
    return (str(exc).splitlines() or [type(exc).__name__])[0][:200]


def _download_audio(ch: dict, state: State, yt, root: Path, cache: Path, log) -> None:
    for vid in [s["id"] for s in ch["shorts"]] + [e["id"] for e in ch["episodes"]]:
        p = state.audio.get(vid)
        if (p and (root / p).exists()) or vid in state.unavailable:
            continue
        try:
            state.audio[vid] = str(yt.audio(vid, cache).relative_to(root))
        except Exception as exc:  # noqa: BLE001 — one unreadable video never stops the batch
            _stop_if_throttled(exc)
            if is_permanent(str(exc)):  # members-only, private, removed: skipped for good
                state.unavailable[vid] = _first_line(exc)
            log(f"  skip {vid}: {_first_line(exc)}" + ("" if vid in state.unavailable else " (retried next run)"))
        state.save()


def _keep_pairs(h: str, ch: dict, state: State, yt, gold: Path, max_pairs: int, load_audio, log) -> list[str]:
    """Select the Shorts that were cut from one episode; download video only for those."""
    made = [g for g, p in state.pairs.items() if p.get("channel") == h and p.get("status") == "built"]
    for sh in ch["shorts"]:
        if len(made) >= max_pairs:
            break
        gid = gold_id(h, sh["id"])
        if state.pairs.get(gid, {}).get("status") in FINAL_STATES:
            continue
        pick = select_pair(state.scores.get(sh["id"], {}))
        if pick is None:
            continue
        eid, share, s, e = pick
        clash = next((g for g, p in state.pairs.items() if p.get("episode_id") == eid and p.get("status") == "built"
                      and overlaps(tuple(p["matched_span_s"]), (s, e))), None)
        if clash:  # the same stretch twice would leak between tuning and holdout
            rec = {"status": "overlap", "channel": h, "with": clash}
        else:
            try:
                rec = _build(gid, h, ch, sh, eid, share, s, e, yt=yt, gold=gold, load_audio=load_audio, log=log)
            except Exception as exc:  # noqa: BLE001 — one failed download must not stop the batch
                _stop_if_throttled(exc)
                rec = {"status": "failed", "channel": h, "error": _first_line(exc)}
                log(f"  ✗ {gid}: {rec['error']}")
        state.pairs[gid] = rec
        state.save()
        if rec["status"] == "built":
            made.append(gid)
    return made


def _score(ch: dict, state: State, root: Path, load_audio, log) -> None:
    """Short × episode match shares, episode-outer so each episode's spectrum is computed once."""
    feats: dict[str, np.ndarray] = {}
    for ep in ch["episodes"]:
        todo = [s for s in ch["shorts"] if ep["id"] not in state.scores.get(s["id"], {}) and s["id"] in state.audio]
        if not todo or ep["id"] not in state.audio:
            continue
        y = load_audio(root / state.audio[ep["id"]])
        ep_s = len(y) / audiomatch.SR
        ep["audio_s"] = round(ep_s, 1)
        prepared = audiomatch.prepare(audiomatch.features(y)) if ep_s > MIN_EPISODE_S else None
        for sh in todo:
            if prepared is None:  # too short to be an episode: never a source
                state.scores.setdefault(sh["id"], {})[ep["id"]] = [0.0, 0.0, 0.0]
                continue
            if sh["id"] not in feats:
                ys = load_audio(root / state.audio[sh["id"]])
                sh["audio_s"] = round(len(ys) / audiomatch.SR, 1)
                feats[sh["id"]] = audiomatch.features(ys) if sh["audio_s"] >= MIN_SHORT_S else None
            if feats[sh["id"]] is None:
                state.scores.setdefault(sh["id"], {})[ep["id"]] = [0.0, 0.0, 0.0]
                continue
            share, s, e, _ = audiomatch.match_features(feats[sh["id"]], prepared)
            state.scores.setdefault(sh["id"], {})[ep["id"]] = [round(share, 3), round(s, 1), round(e, 1)]
        state.save()
        best = max((state.scores[s["id"]][ep["id"]][0] for s in todo), default=0.0)
        log(f"  episode {ep['id']} ({ep_s / 60:.0f} min): {len(todo)} shorts scored, best {best:.0%}")


def _build(gid, handle, ch, sh, eid, share, s, e, *, yt, gold: Path, load_audio, log) -> dict:
    ep = next(x for x in ch["episodes"] if x["id"] == eid)
    lo, hi = raw_window(s, e, ep.get("audio_s") or ep.get("duration"))
    d = gold / gid
    final, raw = d / "final.mp4", d / "raw" / "raw.mp4"
    short_url, ep_url = f"https://www.youtube.com/shorts/{sh['id']}", f"https://www.youtube.com/watch?v={eid}"
    if not final.exists():
        yt.video(short_url, final)
    if not raw.exists():
        yt.video(ep_url, raw, (lo, hi))
    verified = audiomatch.match(load_audio(final), load_audio(raw))[0]
    rec = {"status": "built", "channel": handle, "short_id": sh["id"], "episode_id": eid, "match_share": round(share, 3),
           "matched_span_s": [round(s, 1), round(e, 1)], "episode_span_s": [lo, hi], "verified_share": round(verified, 3)}
    if verified < VERIFY_MIN:  # the window is wrong (e.g. a section cut off by keyframes): never keep an unverified pair
        dest = gold.parent / "_rejected" / gid
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            shutil.rmtree(dest)
        shutil.move(str(d), str(dest))
        log(f"  ✗ {gid}: only {verified:.0%} of the final is in the downloaded window — moved to _rejected")
        return rec | {"status": "rejected"}
    dur = float(sh.get("audio_s") or sh.get("duration") or (e - s))
    (d / "brief.json").write_text(json.dumps({
        "project": gid, "language": ch["language"], "genre_hint": ch["genre"],
        "target_length_s": [round(max(10, dur * 0.8), 1), round(dur * 1.25, 1)],
        "notes": "Cut a vertical short-form reel from this podcast/talking-head footage."}, indent=1))
    (d / "source.json").write_text(json.dumps({
        "final": short_url, "episode": ep_url, "language": ch["language"], "channel": handle,
        "episode_span_s": [lo, hi], "matched_span_s": rec["matched_span_s"], "match_share": rec["match_share"],
        "verified_share": rec["verified_share"], "matched_by": "audio fingerprint (tools/goldset/audiomatch.py)",
        "licence": "YouTube Standard License — internal evaluation only, not redistributed"}, indent=1, ensure_ascii=False))
    log(f"  → gold pair {gid}: {share:.0%} of the Short in {eid} {s:.0f}–{e:.0f} s, raw {hi - lo:.0f} s, verified {verified:.0%}")
    return rec


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--channel", action="append", default=[], help="@handle=en|hi|hinglish (repeatable)")
    ap.add_argument("--channels", type=Path, help="YAML list of {handle, language, genre}")
    ap.add_argument("--shorts", type=int, default=20, help="latest Shorts per channel")
    ap.add_argument("--episodes", type=int, default=8, help="latest long episodes per channel (audio downloaded for each)")
    ap.add_argument("--max-pairs", type=int, default=4, help="gold pairs per channel")
    ap.add_argument("--sleep", type=float, default=8.0, help="seconds between YouTube requests")
    ap.add_argument("--state", type=Path, default=ROOT / "samples" / "_goldsrc" / "discover_state.json")
    ap.add_argument("--dry-run", action="store_true", help="list the channels only (metadata), download nothing")
    ap.add_argument("--relist", action="store_true", help="list channels again even if the state has them")
    a = ap.parse_args(argv)
    channels = parse_channels(a.channel, a.channels)
    if not channels:
        ap.error("give at least one --channel or --channels")
    state = State(a.state)
    try:
        discover(channels, yt=YouTube(a.sleep), state=state, shorts_n=a.shorts, episodes_n=a.episodes, max_pairs=a.max_pairs,
                 dry_run=a.dry_run, relist=a.relist)
    except RateLimited as exc:
        state.save()
        print(f"STOPPED: {exc}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
