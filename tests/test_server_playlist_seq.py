"""R3-1 sequence publication through the HTTP state route."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from test_server_playlist import make_env


def post(env, route, body):
    status, _, raw = env.c.post(route, body)
    assert status == 200
    return json.loads(raw)


def seq(env):
    playlist = env.c.state()["playlist"]
    assert type(playlist["seq"]) is int
    return playlist["seq"]


@pytest.mark.parametrize("action,accepted", [
    ("stop", False), ("same", True), ("open", True), ("open", False),
], ids=["R3-1-stop", "R3-1-same", "R3-1-open", "R3-1-open-refused"])
def test_go_seq(make_env, monkeypatch, action, accepted):
    env = make_env()
    key = "a" * 64
    env.seed(key, env.song("source"))
    monkeypatch.setattr(env.srv.play_order, "decide", lambda *args: {"action": action, "key": key})
    during_open = []

    def open_item(item):
        during_open.append(seq(env))
        return {"accepted": accepted, "reason": None if accepted else "missing"}

    monkeypatch.setattr(env.srv, "_open_playlist_item", open_item)
    body = {"dir": "next", "from": "button", "job": None, "mode": "off"}
    assert post(env, "playlist_go", {})["accepted"] is False
    assert post(env, "playlist_go", {**body, "job": 123})["reason"] == "job_mismatch"
    assert seq(env) == 0
    assert post(env, "playlist_go", body)["accepted"] is accepted
    assert during_open == ([0] if action == "open" else [])
    assert seq(env) == 1


@pytest.mark.parametrize("result", [
    {"ok": True, "bytes": 10, "files": 2},
    {"ok": False, "reason": "busy"},
    {"ok": False, "reason": "partial", "deleted": 1, "left": ["remaining"]},
], ids=["R3-1-delete-success", "R3-1-delete-refused", "R3-1-delete-partial"])
def test_delete_seq(make_env, monkeypatch, result):
    env = make_env()
    for body in ({}, {"id": "invalid", "key": None}, {"id": "b" * 64, "key": 3}):
        assert post(env, "library_delete", body)["accepted"] is False
    initial = env.c.state()["playlist"]
    assert {name: initial[name] for name in ("rev", "seq", "picking")} == {"rev": 0, "seq": 0, "picking": False}  # last_pick は別の段で足す（ここでは見ない）
    entered, release = Event(), Event()

    def delete(*args, **kwargs):
        entered.set()
        assert release.wait(5)
        return result

    monkeypatch.setattr(env.library, "delete", delete)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(post, env, "library_delete", {"id": "b" * 64, "key": "a" * 64})
        try:
            assert entered.wait(5)
            # The HTTP state route already waits for the manager lock held by delete.
            assert env.srv._playlist_seq == 0
        finally:
            release.set()
        assert pending.result(timeout=5)["accepted"] is result["ok"]
    assert env.c.state()["playlist"] == {**initial, "seq": 1}


@pytest.mark.parametrize("direction", ["next"], ids=["R4-4a"])
def test_decide_error_advances_seq(make_env, monkeypatch, direction):
    env = make_env()
    order = env.srv.play_order
    key = "a" * 64
    env.seed(key, env.song("source"))
    order._history.append(key)
    decide = order.decide

    def decide_then_raise(*args):
        decide(*args)
        raise RuntimeError("decision failed after clearing history")

    monkeypatch.setattr(order, "decide", decide_then_raise)
    body = {"dir": direction, "from": "button", "job": None, "mode": "off"}
    before = seq(env)
    assert env.c.post("playlist_go", body)[0] == 500
    assert not order._history
    assert seq(env) == before + 1


@pytest.mark.parametrize("key", [None], ids=["R4-4b"])
def test_delete_error_advances_seq(make_env, monkeypatch, key):
    env = make_env()

    def fail_delete(*args, **kwargs):
        raise RuntimeError("deletion failed")

    monkeypatch.setattr(env.library, "delete", fail_delete)
    before = seq(env)
    assert env.c.post("library_delete", {"id": "b" * 64, "key": key})[0] == 500
    assert seq(env) == before + 1


@pytest.mark.parametrize("direction", ["prev"], ids=["R4-4c"])
def test_overlapping_go_and_delete_advance_seq_twice(make_env, monkeypatch, direction):
    env = make_env()
    deciding, deleted = Event(), Event()

    def fail_decide(*args):
        deciding.set()
        assert deleted.wait(5)
        raise RuntimeError("decision failed while delete was in progress")

    monkeypatch.setattr(env.srv.play_order, "decide", fail_decide)
    monkeypatch.setattr(env.library, "delete", lambda *args, **kwargs: {"ok": True})
    go = {"dir": direction, "from": "button", "job": None, "mode": "off"}
    before = seq(env)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(env.c.post, "playlist_go", go)
        try:
            assert deciding.wait(5)
            assert post(env, "library_delete", {"id": "b" * 64, "key": None})["accepted"]
        finally:
            deleted.set()
        assert pending.result(timeout=5)[0] == 500
    assert seq(env) == before + 2
