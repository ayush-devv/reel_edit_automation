"""The gold downloader keeps the episode's original audio (P0 trial reel 3 came down with an Indonesian auto-dub)."""

import sys

import pytest

from reel import config

sys.path.insert(0, str(config.REPO_ROOT / "tools" / "goldset"))
yt_dlp = pytest.importorskip("yt_dlp")
import build  # noqa: E402


def _fmt(fid, **kw):
    base = {"format_id": fid, "url": f"https://example.invalid/{fid}", "protocol": "https", "ext": "webm"}
    return base | kw


FORMATS = [
    _fmt("v4k", vcodec="vp9", acodec="none", height=2160, width=3840, tbr=15000),
    _fmt("v1080", vcodec="vp9", acodec="none", height=1080, width=1920, tbr=4000),
    _fmt("a-id", vcodec="none", acodec="opus", abr=160, tbr=160, language="id", language_preference=-1, format_note="Indonesian"),
    _fmt("a-en", vcodec="none", acodec="opus", abr=128, tbr=128, language="en", language_preference=10, format_note="English original"),
    _fmt("a-es", vcodec="none", acodec="opus", abr=140, tbr=140, language="es", language_preference=-1, format_note="Spanish"),
]


def _pick(opts) -> str:
    with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "simulate": True, **opts}) as y:
        info = y.process_ie_result({"id": "x", "title": "x", "extractor": "youtube", "extractor_key": "Youtube",
                                    "webpage_url": "https://example.invalid/x", "formats": [dict(f) for f in FORMATS]}, download=False)
    return info["format_id"]


def test_the_original_audio_wins_over_a_louder_dub():
    assert _pick({"format": "bv*[height<=2160]+ba/b", "format_sort": ["res:2160", "tbr"]}) == "v4k+a-id"  # the old choice: the dub
    assert _pick(build.format_opts()) == "v4k+a-en"
    assert _pick(build.format_opts("en")) == "v4k+a-en"


def test_a_named_language_is_asked_for_and_missing_falls_back():
    assert _pick(build.format_opts("es")) == "v4k+a-es"
    assert _pick(build.format_opts("hi")) == "v4k+a-en"  # no Hindi track: the original
