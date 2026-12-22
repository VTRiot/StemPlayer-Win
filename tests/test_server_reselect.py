"""P2-6b-0 段 1c D1: POST api/reselect の受け入れ試験。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from jobs_support import kit  # noqa: F401 (pytest fixture)
from test_jobs_open_original import _song
from test_server_original import Env


@pytest.fixture
def env(tmp_path):
    e = Env(tmp_path)
    try:
        yield e
    finally:
        e.stop()


def _fingerprint(path):
    return path.stat().st_size, hashlib.sha256(path.read_bytes()).hexdigest()


def _preserved_state(env, result):
    state = env.state()
    files = {p.relative_to(result): _fingerprint(p) for p in result.rglob("*") if p.is_file()}
    return state["state"], state["select_id"], state["job"], result.is_dir(), files


@pytest.fixture
def reselect(env, monkeypatch):
    """結果を用意した後、選び直しだけの副作用を見張る。"""
    def request(song, body=None, *, token=None):
        before = _fingerprint(song)
        opened = []

        def open_original(*args, **kwargs):
            opened.append((args, kwargs))
            return {"accepted": False, "reason": "state"}

        with monkeypatch.context() as patch:
            patch.setattr(env.m, "open_original", open_original)
            status, _, data = env.c.post("reselect", body, token=token)
        env.nothing_started()
        assert opened == []
        assert _fingerprint(song) == before
        return status, data

    return request


def _assert_refused(env, reselect, song, rec, body, reason):
    result = Path(rec.out_dir)
    before = _preserved_state(env, result)
    status, data = reselect(song, body)
    assert status == 200
    assert json.loads(data) == {"accepted": False, "reason": reason}
    assert _preserved_state(env, result) == before


@pytest.mark.parametrize("body", [
    None, [], "job", 1, True, {}, {"job": None}, {"job": "1"},
    {"job": 1.0}, {"job": True}, {"job": False}, {"job": []}, {"job": {}},
])
def test_bad_request_precedes_state(env, reselect, body):
    song, rec = env.to_d_original()
    _assert_refused(env, reselect, song, rec, body, "bad_request")


@pytest.mark.parametrize(("state", "kind", "offset", "has_path", "reason"), [
    pytest.param("D", "original", 0, True, "state", id="state"),
    pytest.param("D", "original", 1, True, "state", id="state-before-stale"),
    pytest.param("R", "original", 1, True, "stale", id="stale"),
    pytest.param("R", "stems", 1, True, "stale", id="stale-before-kind"),
    pytest.param("R", "stems", 0, True, "not_original", id="kind"),
    pytest.param("R", "stems", 0, False, "not_original", id="kind-before-path"),
    pytest.param("R", "original", 0, False, "state", id="missing-path"),
])
def test_refusal_order(env, reselect, state, kind, offset, has_path, reason):
    if kind == "stems":
        song, rec = env.to_stems(state)
    elif state == "D":
        song, rec = env.to_d_original()
    else:
        song, rec = env.to_r_original()
    if not has_path:
        with env.m.lock:
            env.m.selected_path = None
    _assert_refused(env, reselect, song, rec, {"job": rec.job + offset}, reason)


def test_body_with_only_a_path_is_bad_request(env, reselect):
    song, rec = env.to_r_original()
    other = _song(env.base, "other.mp3", b"other song")
    before = _fingerprint(other)
    _assert_refused(env, reselect, song, rec, {"path": str(other)}, "bad_request")
    assert _fingerprint(other) == before


def test_select_refusal_passes_through_outside_parent_lock(env, reselect, monkeypatch):
    song, rec = env.to_r_original()
    seen = []

    def refuse(path):
        seen.append((Path(path), env.m.lock._is_owned()))
        return {"accepted": False, "reason": "not_mp3", "select_id": env.m.select_id}

    monkeypatch.setattr(env.m, "select", refuse)
    _assert_refused(env, reselect, song, rec, {"job": rec.job}, "not_mp3")
    assert seen == [(song, False)]


def test_reselect_same_song_then_start(env, reselect, kit, monkeypatch):
    song, rec = env.to_r_original()
    result = Path(rec.out_dir)
    assert (result / "original.wav").is_file()
    old_id = env.state()["select_id"]
    other = _song(env.base, "other.mp3", b"other song")
    other_before = _fingerprint(other)
    status, data = reselect(song, {"job": rec.job, "path": str(other), "select_id": -1})
    assert status == 200
    assert json.loads(data) == {"accepted": True, "reason": None}
    state = env.state()
    assert state["state"] == "S"
    assert state["select_id"] == old_id + 1
    assert state["source_kind"] is None
    assert env.m.selected_path == song
    assert not result.exists()
    assert _fingerprint(other) == other_before

    # ここからは利用者が別に頼む start。本物の子の代わりに既存の模型を使う。
    monkeypatch.delattr(env.m, "start")
    monkeypatch.setattr(env.m, "_spawn", kit.fake_spawn())
    monkeypatch.setattr(env.m, "_job_factory", kit.fake_job_factory())
    monkeypatch.setattr(env.m, "_tree_pids", lambda child: [child.pid])
    status, _, data = env.c.post("start", {"select_id": state["select_id"]})
    assert status == 200
    assert json.loads(data) == {"accepted": True}
    assert len(kit.children) == 1
    assert env.m.current.in_path == song


def test_select_exception_returns_500_and_the_next_reselect_works(env, reselect, monkeypatch):
    song, rec = env.to_r_original()
    before = _preserved_state(env, Path(rec.out_dir))
    body = {"job": rec.job}

    def boom(path):
        raise RuntimeError("select failed in test")

    with monkeypatch.context() as patch:
        patch.setattr(env.m, "select", boom)
        status, data = reselect(song, body)
    assert status == 500
    assert json.loads(data) == {"accepted": False}
    assert any(entry.get("event") == "server_error" for entry in env.m.log.entries)
    assert _preserved_state(env, Path(rec.out_dir)) == before
    status, data = reselect(song, body)
    assert status == 200
    assert json.loads(data) == {"accepted": True, "reason": None}


def test_wrong_token_returns_404(env, reselect):
    song, rec = env.to_r_original()
    result = Path(rec.out_dir)
    before = _preserved_state(env, result)
    status, _ = reselect(song, {"job": rec.job}, token=env.srv.token + "x")
    assert status == 404
    assert _preserved_state(env, result) == before
