"""tools/goldset/discover.py offline: selection, state/resume, rate-limit stop, verification — synthetic audio, no network."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "goldset"))
import audiomatch  # noqa: E402
import discover as dv  # noqa: E402

SR = audiomatch.SR


def _speechy(seconds: float, seed: int) -> np.ndarray:
    """Speech-like test audio: every 40 ms a new random chord (3 tones, 100–3500 Hz) over faint noise, so the
    log-mel bands vary independently like formants do. Distinct per seed; identical wherever it is copied."""
    rng = np.random.default_rng(seed)
    block = int(0.04 * SR)
    t = np.arange(block) / SR
    blocks = []
    for _ in range(int(seconds * SR) // block):
        f, a = rng.uniform(100, 3500, 3), rng.uniform(0.05, 0.3, 3)
        blocks.append((a[:, None] * np.sin(2 * np.pi * f[:, None] * t)).sum(axis=0))
    y = np.concatenate(blocks)
    return (y + rng.standard_normal(len(y)) * 0.005).astype(np.float32)


def _cut(y: np.ndarray, a: float, b: float) -> np.ndarray:
    return y[int(a * SR):int(b * SR)].copy()


E1, E2 = _speechy(200, 1), _speechy(200, 2)
MEDIA = {
    "e1": E1, "e2": E2, "e3": _speechy(30, 3),
    "sA": _cut(E1, 60, 90) * 0.8 + _speechy(30, 10) * 0.02,  # cut from e1 (quieter, a little added noise)
    "sB": _speechy(25, 11),  # a standalone recording: in no episode
    "sC": np.concatenate([_cut(E2, 100, 110), _speechy(12, 12)]),  # only half from an episode
    "sD": _cut(E1, 70, 95),  # the same stretch of e1 as sA
}
TABS = {("@pod", "shorts"): [{"id": s, "title": s, "duration": None} for s in ("sA", "sB", "sC", "sD")],
        ("@pod", "videos"): [{"id": "e1", "title": "ep1", "duration": 200}, {"id": "e3", "title": "trailer", "duration": 30},
                             {"id": "e2", "title": "ep2", "duration": 200}]}
CHANNELS = [{"handle": "@pod", "language": "hinglish", "genre": "genre.podcast_clip"}]


def _save(path: Path, y: np.ndarray) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:  # a file handle: np.save would append .npy to a path
        np.save(f, y)
    return path


def _load(path: Path) -> np.ndarray:
    return np.load(path)


class FakeYT:
    def __init__(self, *, limit_after: int | None = None, unavailable=(), wrong_window=False, errors: dict[str, str] | None = None):
        self.calls: list[tuple] = []
        self.limit_after, self.unavailable, self.wrong_window = limit_after, set(unavailable), wrong_window
        self.errors = errors or {}  # video id → the error message its download raises

    def list_tab(self, handle, tab, n):
        self.calls.append(("list", handle, tab))
        return TABS[(handle, tab)][:n]

    def audio(self, vid, out_dir):
        if self.limit_after is not None and sum(c[0] == "audio" for c in self.calls) >= self.limit_after:
            raise dv.RateLimited("HTTP 429")
        self.calls.append(("audio", vid))
        if vid in self.unavailable:
            raise RuntimeError("ERROR: [youtube] members-only content")
        if vid in self.errors:
            raise RuntimeError(self.errors[vid])
        return _save(out_dir / f"{vid}.m4a", MEDIA[vid])

    def video(self, url, out, section=None):
        self.calls.append(("video", url, section))
        vid = url.rstrip("/").rsplit("/", 1)[-1].rsplit("=", 1)[-1]
        y = MEDIA[vid]
        if section:
            y = _cut(MEDIA["e2"] if self.wrong_window else y, *section)
        return _save(out, y)


@pytest.fixture(autouse=True)
def _short_episodes(monkeypatch):
    monkeypatch.setattr(dv, "MIN_EPISODE_S", 60.0)  # synthetic "episodes" are 200 s


def _run(tmp_path, yt, **kw):
    state = dv.State(tmp_path / "samples" / "_goldsrc" / "discover_state.json")
    out = dv.discover(CHANNELS, yt=yt, state=state, root=tmp_path, load_audio=_load, log=lambda s: None, **kw)
    return out, dv.State(state.path)  # re-read from disk: what a later run would see


def test_select_pair_rules():
    assert dv.select_pair({}) is None
    assert dv.select_pair({"e1": [0.69, 10, 40]}) is None  # below 70 %
    assert dv.select_pair({"e1": [0.95, 10, 300]}) is None  # spread over > 4 minutes: not one clip
    assert dv.select_pair({"e1": [0.72, 10, 40], "e2": [0.9, 100, 130]}) == ("e2", 0.9, 100, 130)  # the best single episode
    assert dv.select_pair({"e1": [0.5, 10, 40], "e2": [0.5, 100, 130]}) is None  # 50 % + 50 % is not 70 % in one episode
    assert dv.raw_window(60, 90) == (0.0, 150.0) and dv.raw_window(100, 130, episode_s=180) == (40.0, 180.0)


def test_parse_channels_needs_handle_and_language(tmp_path):
    f = tmp_path / "c.yaml"
    f.write_text("- {handle: '@a', language: hi}\n")
    assert dv.parse_channels(["@b=en"], f) == [{"handle": "@a", "language": "hi", "genre": dv.DEFAULT_GENRE},
                                                {"handle": "@b", "language": "en", "genre": dv.DEFAULT_GENRE}]
    with pytest.raises(SystemExit, match="language 'fr'"):
        dv.parse_channels(["@b=fr"], None)
    with pytest.raises(SystemExit, match="@handle"):
        dv.parse_channels(["b=en"], None)


def test_dry_run_lists_only(tmp_path):
    yt = FakeYT()
    out, state = _run(tmp_path, yt, dry_run=True)
    assert out == {"@pod": {"shorts": 4, "episodes": 2, "pairs": []}}  # the 30 s "trailer" is not an episode
    assert [c[0] for c in yt.calls] == ["list", "list"] and not state.audio
    assert [e["id"] for e in state.channels["@pod"]["episodes"]] == ["e1", "e2"]


def test_full_run_keeps_only_the_cut_short_and_writes_the_pair(tmp_path):
    yt = FakeYT()
    out, state = _run(tmp_path, yt)
    assert out["@pod"]["pairs"] == ["pod_sA"]
    assert {c[1] for c in yt.calls if c[0] == "audio"} == {"sA", "sB", "sC", "sD", "e1", "e2"}  # audio only, no trailer
    videos = [c for c in yt.calls if c[0] == "video"]
    assert [v[1] for v in videos] == ["https://www.youtube.com/shorts/sA", "https://www.youtube.com/watch?v=e1"]  # video only for the kept pair
    assert videos[0][2] is None and videos[1][2] == (0.0, 150.0)
    sc = state.scores
    assert sc["sA"]["e1"][0] >= 0.9 and 58 <= sc["sA"]["e1"][1] <= 62 and sc["sA"]["e2"][0] < 0.2
    assert max(v[0] for v in sc["sB"].values()) < 0.2 and 0.2 < sc["sC"]["e2"][0] < 0.7
    assert state.pairs["pod_sD"]["status"] == "overlap" and state.pairs["pod_sD"]["with"] == "pod_sA"
    d = tmp_path / "samples" / "gold" / "pod_sA"
    src, brief = json.loads((d / "source.json").read_text()), json.loads((d / "brief.json").read_text())
    assert src["language"] == "hinglish" and src["channel"] == "@pod" and src["final"].endswith("/shorts/sA")
    assert src["episode"].endswith("v=e1") and src["match_share"] >= 0.9 and src["verified_share"] >= 0.9
    assert src["episode_span_s"] == [0.0, 150.0] and src["matched_span_s"][0] == pytest.approx(60, abs=2)
    assert brief["language"] == "hinglish" and brief["project"] == "pod_sA" and (d / "raw" / "raw.mp4").exists()


def test_second_run_resumes_without_downloads_or_rescoring(tmp_path, monkeypatch):
    _run(tmp_path, FakeYT())
    yt = FakeYT()
    scored = []
    real = audiomatch.match_features
    monkeypatch.setattr(audiomatch, "match_features", lambda *a: scored.append(1) or real(*a))
    out, _ = _run(tmp_path, yt)
    assert yt.calls == [] and scored == [] and out["@pod"]["pairs"] == ["pod_sA"]


def test_rate_limit_stops_saves_state_and_resumes(tmp_path):
    with pytest.raises(dv.RateLimited):
        _run(tmp_path, FakeYT(limit_after=2))
    state = dv.State(tmp_path / "samples" / "_goldsrc" / "discover_state.json")
    assert set(state.audio) == {"sA", "sB"} and "@pod" in state.channels and not state.pairs
    yt = FakeYT()
    out, _ = _run(tmp_path, yt)
    assert [c[0] for c in yt.calls if c[0] == "list"] == []  # the listing is not repeated
    assert [c[1] for c in yt.calls if c[0] == "audio"] == ["sC", "sD", "e1", "e2"] and out["@pod"]["pairs"] == ["pod_sA"]


def test_unavailable_videos_are_skipped(tmp_path):
    out, state = _run(tmp_path, FakeYT(unavailable={"sB", "e2"}))
    assert set(state.unavailable) == {"sB", "e2"} and "members-only" in state.unavailable["sB"]
    assert out["@pod"]["pairs"] == ["pod_sA"]


def test_a_wrong_downloaded_window_is_rejected_not_kept(tmp_path):
    out, state = _run(tmp_path, FakeYT(wrong_window=True))
    assert out["@pod"]["pairs"] == [] and state.pairs["pod_sA"]["status"] == "rejected"
    assert not (tmp_path / "samples" / "gold" / "pod_sA").exists() and (tmp_path / "samples" / "_rejected" / "pod_sA").exists()


def test_throttle_and_permanent_messages():
    for m in ("ERROR: Unable to download webpage: HTTP Error 429: Too Many Requests",
              "ERROR: [youtube] abc: Sign in to confirm you’re not a bot. Use --cookies-from-browser",
              "The current session has been rate-limited by YouTube for up to an hour"):
        assert dv.is_throttled(m) and not dv.is_permanent(m), m
    assert not dv.is_throttled("ERROR: [youtube] x429abc: Private video") and dv.is_permanent("ERROR: [youtube] x429abc: Private video")
    assert dv.is_permanent("Join this channel to get access to members-only content")
    assert not dv.is_permanent("Connection reset by peer") and not dv.is_throttled("Connection reset by peer")


def test_a_bot_check_stops_the_run_and_marks_nothing_unavailable(tmp_path):
    with pytest.raises(dv.RateLimited, match="throttling"):
        _run(tmp_path, FakeYT(errors={"sB": "ERROR: [youtube] sB: Sign in to confirm you're not a bot"}))
    state = dv.State(tmp_path / "samples" / "_goldsrc" / "discover_state.json")
    assert set(state.audio) == {"sA"} and not state.unavailable


def test_a_transient_error_is_retried_on_the_next_run(tmp_path):
    _, state = _run(tmp_path, FakeYT(errors={"sB": "ERROR: Connection reset by peer"}))
    assert "sB" not in state.audio and not state.unavailable
    yt = FakeYT()
    _run(tmp_path, yt)
    assert [c[1] for c in yt.calls if c[0] == "audio"] == ["sB"]


def test_a_channel_that_cannot_be_listed_is_skipped(tmp_path):
    state = dv.State(tmp_path / "state.json")
    chans = [{"handle": "@nope", "language": "hi", "genre": dv.DEFAULT_GENRE}, *CHANNELS]
    out = dv.discover(chans, yt=FakeYT(), state=state, root=tmp_path, load_audio=_load, log=lambda s: None)
    assert "error" in out["@nope"] and "@nope" not in state.channels and out["@pod"]["pairs"] == ["pod_sA"]


def test_max_pairs_per_channel(tmp_path):
    out, state = _run(tmp_path, FakeYT(), max_pairs=0)
    assert out["@pod"]["pairs"] == [] and not state.pairs


def test_http_429_from_yt_dlp_becomes_rate_limited():
    yt_dlp = pytest.importorskip("yt_dlp")
    yt = dv.YouTube(sleep_s=0)

    def boom():
        raise yt_dlp.utils.DownloadError("ERROR: Unable to download webpage: HTTP Error 429: Too Many Requests")
    with pytest.raises(dv.RateLimited, match="throttling"):
        yt._call(boom)
    with pytest.raises(yt_dlp.utils.DownloadError):
        yt._call(lambda: (_ for _ in ()).throw(yt_dlp.utils.DownloadError("Private video")))
