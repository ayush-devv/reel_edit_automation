"""§1c cut-check page: blind listing, votes (a re-vote replaces), media path safety, token rules, empty state."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient
from test_studio import env  # noqa: F401  (the shared Studio fixture)


def _prepare(env, n=3):  # noqa: F811
    root = env["s"].eval_manifest.parent / "cutcheck"
    snippets = []
    for k in range(1, n + 1):
        f = root / "gold-a" / f"{k:02d}.mp4"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(bytes(range(256)) * 8)
        snippets.append({"id": f"gold-a:{k:02d}", "project": "gold-a", "file": f"gold-a/{k:02d}.mp4", "t_s": 1.5 * k,
                         "cut": f"cut {k} — IN WORD “ends”", "old_gate": k % 2 == 1, "new_rule": {"clean": k % 2 == 0, "rel_db": -30}})
    (root / "manifest.json").write_text(json.dumps({"created": 1795000000.0, "snippets": snippets}))
    (root / "secret.mp4").write_bytes(b"not listed")
    return root


def test_empty_state(env):  # noqa: F811
    assert env["c"].get("/api/cutcheck").json() == {"ready": False, "created": None, "snippets": [], "answered": 0, "total": 0}
    r = env["c"].post("/api/cutcheck/vote", json={"id": "x:01", "answer": "fine"})
    assert r.status_code == 400 and "reel cutcheck prepare" in r.json()["error"]


def test_listing_is_blind(env):  # noqa: F811
    _prepare(env)
    d = env["c"].get("/api/cutcheck").json()
    assert d["ready"] and d["total"] == 3 and d["answered"] == 0 and d["created"] == 1795000000.0
    assert all(set(s) == {"id", "project", "file", "answer"} for s in d["snippets"])  # whitelist: no old_gate / new_rule / cut label
    assert "old_gate" not in json.dumps(d) and "IN WORD" not in json.dumps(d) and "rel_db" not in json.dumps(d)
    assert sorted(s["id"] for s in d["snippets"]) == ["gold-a:01", "gold-a:02", "gold-a:03"]
    assert [s["id"] for s in d["snippets"]] == [s["id"] for s in env["c"].get("/api/cutcheck").json()["snippets"]]  # stable order


def test_vote_writes_and_replaces(env):  # noqa: F811
    root = _prepare(env)
    c = env["c"]
    assert c.post("/api/cutcheck/vote", json={"id": "gold-a:02", "answer": "click"}).status_code == 204
    assert c.post("/api/cutcheck/vote", json={"id": "gold-a:01", "answer": "fine"}).status_code == 204
    assert c.post("/api/cutcheck/vote", json={"id": "gold-a:02", "answer": "clipped"}).status_code == 204
    votes = json.loads((root / "results.json").read_text())["votes"]
    assert [(v["id"], v["answer"]) for v in votes] == [("gold-a:01", "fine"), ("gold-a:02", "clipped")] and all(v["at"] > 0 for v in votes)
    d = c.get("/api/cutcheck").json()
    assert d["answered"] == 2 and {s["id"]: s["answer"] for s in d["snippets"]}["gold-a:02"] == "clipped"
    assert c.post("/api/cutcheck/vote", json={"id": "gold-a:99", "answer": "fine"}).status_code == 400
    assert c.post("/api/cutcheck/vote", json={"id": "gold-a:01", "answer": "meh"}).status_code == 400
    assert len(json.loads((root / "results.json").read_text())["votes"]) == 2


def test_media_path_safety_and_token(env):  # noqa: F811
    _prepare(env)
    c, tok = env["c"], env["token"]
    assert c.get("/api/cutcheck/media/gold-a/01.mp4").status_code == 200
    bare = TestClient(env["app"])
    assert bare.get("/api/cutcheck/media/gold-a/01.mp4").status_code == 401
    assert bare.get(f"/api/cutcheck/media/gold-a/01.mp4?token={'0' * 64}").status_code == 401
    r = bare.get(f"/api/cutcheck/media/gold-a/01.mp4?token={tok}", headers={"Range": "bytes=0-99"})
    assert r.status_code == 206 and len(r.content) == 100  # Safari plays MP4 only with range requests
    assert bare.get(f"/api/cutcheck?token={tok}").status_code == 401  # query token only for media
    for bad in ("secret.mp4", "gold-a/../secret.mp4", "..%2fmanifest.json", "manifest.json", "gold-a/04.mp4", "%2fetc%2fpasswd"):
        assert c.get(f"/api/cutcheck/media/{bad}").status_code == 404, bad


def test_eval_root_override(env, tmp_path, monkeypatch):  # noqa: F811
    _prepare(env)
    monkeypatch.setenv("REEL_EVAL_ROOT", str(tmp_path / "other"))
    assert env["c"].get("/api/cutcheck").json()["ready"] is False
