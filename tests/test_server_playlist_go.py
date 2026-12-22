"""Acceptance tests for playlist navigation (P2-6b, stage 2c)."""

import hashlib
import json
import os
from pathlib import Path
from random import Random
from threading import Thread

import pytest

from app import server
from app.play_order import PlayOrder
from test_playlist import FILE_NAME, key_n
from test_server import STATE_KEYS
from test_server_playlist import PlaylistEnv, _tree, make_env

MODES = ("off", "all", "one", "shuffle")
DIRECTIONS = ("next", "prev")
STATES = "ASRBCDG"
ALLOWED = "ASR"
KINDS = ("ready", "needs_split", "missing")


class RecordingOrder(PlayOrder):
    def __init__(self):
        super().__init__(rng=Random(42))
        self.decisions = []
        self.peeks = []
        self.target = None
        self.lock = None

    def decide(self, keys, now_key, direction, source, mode):
        assert self.lock.locked()
        self.decisions.append((list(keys), now_key, direction, source, mode))
        if self.target is not None:
            return {"action": "open", "key": self.target}
        return super().decide(keys, now_key, direction, source, mode)

    def peek(self, keys, now_key, direction, mode):
        assert self.lock.locked()
        self.peeks.append((list(keys), now_key, direction, mode))
        return super().peek(keys, now_key, direction, mode)


@pytest.fixture
def env(tmp_path, monkeypatch):
    order = RecordingOrder()
    app_server = server.AppServer
    with monkeypatch.context() as patch:
        patch.setattr(server, "AppServer", lambda *args, **kw: app_server(*args, play_order=order, **kw))
        e = PlaylistEnv(tmp_path, 5)
    e.order = order
    order.lock = e.srv._playlist_lock
    forbidden = []

    def prohibit(name):
        def call(*args, **kwargs):
            forbidden.append(name)
            raise AssertionError(f"unexpected {name}")
        return call

    monkeypatch.setattr(e.m, "start", prohibit("start"))
    e.srv.set_multi_picker(prohibit("multi_picker"))
    yield e
    e.srv.stop()
    assert forbidden == e.spawn_calls == e.picker_calls == []


def seed(e, kind, name):
    if kind == "missing":
        path = e.songs / f"{name}.mp3"
        key = hashlib.sha256(name.encode()).hexdigest()
        argument = None
    else:
        path = e.song(name)
        key = hashlib.sha256(path.read_bytes()).hexdigest()
        argument = path
        if kind == "ready":
            cached = e.cached(name, song=path)
            key, argument = cached["key"], cached["id"]
    e.seed(key, path, name)
    return key, argument


def load(e):
    status, _, raw = e.c.post("load_report", {"job": e.m.current.job, "ok": True})
    assert status == 200 and json.loads(raw) == {"accepted": True}
    assert e.c.state()["state"] == "R"


def parent(e, state, path=None):
    if state in "DR":
        path = e.song("current") if path is None else path
        assert e.m.open_original(path)["accepted"]
        if state == "R":
            load(e)
        return hashlib.sha256(path.read_bytes()).hexdigest()
    if state == "S":
        assert e.m.select(e.song("selected"))["accepted"]
    elif state != "A":
        e.m.state = state
    assert e.c.state()["state"] == state
    return None


def watch_opens(e, monkeypatch, *, answer=None, error=False):
    calls = []
    for name in ("open_original", "open_cached", "select"):
        original = getattr(e.m, name)

        def record(*args, method=name, original=original, **kwargs):
            arg = args[0] if args else next(iter(kwargs.values()))
            calls.append((method, Path(arg) if method == "open_original" else arg))
            assert method != "select"
            assert e.srv._playlist_lock.acquire(blocking=False)
            e.srv._playlist_lock.release()
            # RLock permits acquisition by its owner. Check from another thread.
            available = []

            def check_parent_lock():
                acquired = e.m.lock.acquire(blocking=False)
                available.append(acquired)
                if acquired:
                    e.m.lock.release()

            thread = Thread(target=check_parent_lock)
            thread.start()
            thread.join()
            assert available == [True]
            if error:
                raise RuntimeError("playlist test failure")
            return original(*args, **kwargs) if answer is None else answer

        monkeypatch.setattr(e.m, name, record)
    return calls


def go_body(e, direction="next", source="button", mode="off"):
    job = e.m.current.job if e.m.state == "R" else None
    return {"job": job, "dir": direction, "from": source, "mode": mode}


def private(e, raw):
    body = raw.decode()
    for spelling in (str(e.songs), json.dumps(str(e.songs))[1:-1], e.songs.as_posix()):
        assert spelling not in body


def post(e, route, body, accepted, reason=None, action=None, key=None):
    status, _, raw = e.c.post(f"playlist_{route}", body)
    assert status == 200
    private(e, raw)
    expected = {"accepted": accepted, "reason": reason}
    if route == "go":
        expected.update(action=action, key=key)
    reply = json.loads(raw)
    assert reply == expected
    assert reply["accepted"] is accepted


def persisted(e):
    doc = e.base / FILE_NAME
    return (doc.read_bytes() if doc.exists() else None, e.listing(), _tree(e.songs), _tree(e.cache))


def assert_opened(e, calls, kind, argument):
    name, source = {
        "ready": ("open_cached", "stems"),
        "needs_split": ("open_original", "original"),
    }[kind]
    assert calls == [(name, argument)]
    state = e.c.state()
    assert state["state"] == "D" and state["source_kind"] == source
    load(e)
    assert e.c.state()["source_kind"] == source


def test_d1_injected_order(env):
    assert env.srv.play_order is env.order


def test_d1_default_order_and_history_limit(make_env):
    e = make_env(max_items=2)
    order = e.srv.play_order
    assert isinstance(order, PlayOrder)
    keys = [key_n(i) for i in range(1, 6)]
    now = keys[0]
    for _ in range(4):
        now = order.decide(keys, now, "next", "button", "shuffle")["key"]
    for _ in range(2):
        result = order.decide(keys, now, "prev", "button", "shuffle")
        assert result["action"] == "open"
        now = result["key"]
    assert order.decide(keys, now, "prev", "button", "shuffle")["action"] == "stop"


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("direction", DIRECTIONS)
@pytest.mark.parametrize("source", ("button", "ended"))
@pytest.mark.parametrize("mode", (*MODES, "unknown", 29, None))
def test_d2_open_table_and_forwarding(env, monkeypatch, state, kind, direction, source, mode):
    e = env
    now = parent(e, state)
    key, argument = seed(e, kind, "target")
    other, _ = seed(e, "needs_split", "other")
    e.order.target = key  # Exercise the open branch independently of the order rules.
    calls = watch_opens(e, monkeypatch)
    before = persisted(e)
    protected = e.protected()
    body = go_body(e, direction, source, mode)
    if state not in ALLOWED:
        post(e, "go", body, False, "state")
        assert e.order.decisions == []
    else:
        if kind == "missing":
            post(e, "go", body, False, "missing", "stop", key)
        else:
            post(e, "go", body, True, action="open", key=key)
            assert_opened(e, calls, kind, argument)
        assert e.order.decisions == [([key, other], now, direction, source, mode)]
    if state not in ALLOWED or kind == "missing":
        assert calls == []
        assert e.protected() == protected
    assert persisted(e) == before


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("kind", KINDS)
def test_d3_open_table_including_current(env, monkeypatch, state, kind):
    e = env
    key, argument = seed(e, kind, "target")
    if state == "R" and kind == "ready":
        assert e.m.open_cached(argument)["accepted"]
        load(e)
    else:
        parent(e, state, argument if state == "R" and kind == "needs_split" else None)
    if state == "R" and kind != "missing":
        assert e.playlist()[0]["items"][0]["current"] is True
    calls = watch_opens(e, monkeypatch)
    before, protected = persisted(e), e.protected()
    reason = "state" if state not in ALLOWED else "missing" if kind == "missing" else None
    post(e, "select", {"key": key}, reason is None, reason)
    if reason is None:
        assert_opened(e, calls, kind, argument)
    else:
        assert calls == []
        assert e.protected() == protected
    assert e.order.decisions == e.order.peeks == []
    assert persisted(e) == before


GOOD = {"job": None, "dir": "next", "from": "button", "mode": "off"}
BAD_GO = [
    None, [], 1, True, "text",
    *[{**GOOD, "dir": value} for value in ("left", None, 3, [])],
    *[{**GOOD, "from": value} for value in ("other", None, 3, [])],
    *[{**GOOD, "job": value} for value in (True, False, 1.0, "1")],
    *[{k: v for k, v in GOOD.items() if k != field} for field in GOOD],
]


@pytest.mark.parametrize("body", BAD_GO)
def test_d2_bad_request_precedes_state(env, monkeypatch, body):
    parent(env, "D")
    calls = watch_opens(env, monkeypatch)
    before = env.protected()
    post(env, "go", body, False, "bad_request")
    assert calls == env.order.decisions == []
    assert env.protected() == before


@pytest.mark.parametrize("state,offset", [("A", 1), ("S", 1), ("R", None), ("R", 1), ("D", 1)])
def test_d2_job_check_after_state(env, monkeypatch, state, offset):
    parent(env, state)
    calls = watch_opens(env, monkeypatch)
    before = env.protected()
    body = go_body(env)
    body["job"] = None if offset is None else (body["job"] or 0) + offset
    post(env, "go", body, False, "state" if state == "D" else "job_mismatch")
    assert calls == env.order.decisions == []
    assert env.protected() == before


@pytest.mark.parametrize("state,body,reason", [
    ("D", None, "bad_request"), ("D", [], "bad_request"), ("D", {}, "bad_request"),
    ("D", {"key": "unknown"}, "state"), ("B", {"key": None}, "state"),
    ("A", {"key": key_n(91)}, "not_found"), ("S", {"key": "bad"}, "not_found"),
    ("R", {"key": 4}, "not_found"), ("R", {"key": []}, "not_found"),
])
def test_d3_validation_order(env, monkeypatch, state, body, reason):
    parent(env, state)
    calls = watch_opens(env, monkeypatch)
    before = env.protected()
    post(env, "select", body, False, reason)
    assert calls == env.order.decisions == env.order.peeks == []
    assert env.protected() == before


@pytest.mark.parametrize("scene,direction,mode,action", [
    ("empty", "next", "off", "stop"),
    ("last", "next", "off", "stop"),
    ("first", "prev", "off", "stop"),
    ("single", "next", "all", "same"),
])
def test_d2_stop_and_same(env, monkeypatch, scene, direction, mode, action):
    e = env
    path = e.song("current")
    if scene == "last":
        seed(e, "needs_split", "other")
    now = parent(e, "R", path)
    if scene != "empty":
        e.seed(now, path)
    if scene == "first":
        seed(e, "needs_split", "other")
    calls = watch_opens(e, monkeypatch)
    before = e.protected(), persisted(e)
    if action == "same":
        post(e, "go", go_body(e, direction, mode=mode), True, action="same", key=now)
    else:
        post(e, "go", go_body(e, direction, mode=mode), False, "end", "stop")
    assert calls == []
    assert (e.protected(), persisted(e)) == before


@pytest.mark.parametrize("state", ("A", "S"))
def test_d2_idle_first_open_and_duplicate(env, monkeypatch, state):
    e = env
    parent(e, state)
    key, argument = seed(e, "needs_split", "first")
    other, _ = seed(e, "ready", "second")
    calls = watch_opens(e, monkeypatch)
    body = go_body(e)
    post(e, "go", body, True, action="open", key=key)
    assert e.c.state()["state"] == "D"
    post(e, "go", body, False, "state")
    assert e.order.decisions == [([key, other], None, "next", "button", "off")]
    assert_opened(e, calls, "needs_split", argument)
    post(e, "go", body, False, "job_mismatch")
    assert len(calls) == len(e.order.decisions) == 1


@pytest.mark.parametrize("route", ("go", "select"))
@pytest.mark.parametrize("kind,name,reason", [
    ("ready", "open_cached", "invalid"),
    ("needs_split", "open_original", "decode_failed"),
])
def test_open_refusal_is_propagated(env, monkeypatch, route, kind, name, reason):
    key, argument = seed(env, kind, "target")
    calls = watch_opens(env, monkeypatch, answer={"accepted": False, "reason": reason})
    before = env.protected(), persisted(env)
    if route == "go":
        post(env, route, go_body(env), False, reason, "stop", key)
    else:
        post(env, route, {"key": key}, False, reason)
        assert env.order.decisions == env.order.peeks == []
    assert calls == [(name, argument)]
    assert (env.protected(), persisted(env)) == before


def test_d2_shuffle_cycle(env, monkeypatch):
    e = env
    keys = {seed(e, "needs_split", name)[0] for name in ("one", "two", "three", "four")}
    calls = watch_opens(e, monkeypatch)
    seen = set()
    for _ in keys:
        status, _, raw = e.c.post("playlist_go", go_body(e, mode="shuffle"))
        assert status == 200
        private(e, raw)
        reply = json.loads(raw)
        key = reply["key"]
        assert reply == {"accepted": True, "reason": None, "action": "open", "key": key}
        assert key in keys - seen
        seen.add(key)
        assert e.c.state()["state"] == "D"
        load(e)
    assert seen == keys
    assert [name for name, _ in calls] == ["open_original"] * len(keys)


def nav(e, rev, expected, failed=False):
    status, _, raw = e.c.get("api/playlist_nav")
    assert status == 200
    private(e, raw)
    reply = json.loads(raw)
    assert reply == {"rev": rev, "failed": failed, "nav": expected}
    assert reply["failed"] is failed
    assert all(type(value) is bool for pair in reply["nav"].values() for value in pair.values())


@pytest.mark.parametrize("scene", ("empty", "single", "first", "middle", "last", "unlisted", "A", "S", "B", "C", "D", "G"))
def test_d4_nav_peek_and_read_only(env, monkeypatch, scene):
    e = env
    keys = []
    for name in (() if scene == "empty" else ("first",) if scene == "single" else ("first", "middle", "last")):
        keys.append(seed(e, "needs_split", name)[0])
    if len(scene) == 1:
        now = parent(e, scene)
        allowed = scene in ALLOWED
    else:
        name = "first" if scene == "single" else scene
        path = e.songs / f"{name}.mp3"
        now = parent(e, "R", path if path.exists() else None)
        allowed = True
    reference = PlayOrder(rng=Random(42))
    if len(keys) > 1:
        # Give both orders a nonempty bag and history before the read.
        for order in (e.order, reference):
            PlayOrder.decide(order, keys, keys[0], "next", "button", "shuffle")
    expected = {
        mode: {direction: PlayOrder.peek(e.order, keys, now, direction, mode) if allowed else False
               for direction in DIRECTIONS}
        for mode in MODES
    }
    before = e.protected(), persisted(e), e.playlist()[0]
    calls = watch_opens(e, monkeypatch)
    scans = []

    def no_scan(*args, **kwargs):
        scans.append(True)
        raise AssertionError("nav scanned cached songs")

    with monkeypatch.context() as patch:
        patch.setattr(e.library, "list_songs", no_scan)
        nav(e, before[1][1][0], expected)
    assert (e.protected(), persisted(e), e.playlist()[0]) == before
    assert calls == e.order.decisions == scans == []
    if allowed:
        assert sorted(e.order.peeks) == sorted(
            (keys, now, direction, mode) for direction in DIRECTIONS for mode in MODES
        )
    playback_key = now
    for direction in ("prev", "prev", "next", "next", "next"):
        want = reference.decide(keys, playback_key, direction, "button", "shuffle")
        assert PlayOrder.decide(e.order, keys, playback_key, direction, "button", "shuffle") == want
        if want["action"] == "open":
            playback_key = want["key"]


def fail(*args, **kwargs):
    raise RuntimeError("playlist test failure")


def test_d4_peek_exception_and_recovery(env, monkeypatch):
    key, _ = seed(env, "needs_split", "target")
    seed(env, "needs_split", "other")
    assert env.edit("move", {"key": key, "to": 1}) == (200, {"accepted": True, "reason": None})
    rev, _ = env.listing()
    assert rev > 0
    records = []
    write = env.m.log.write

    def record(*args, **kwargs):
        records.append((args, kwargs))
        return write(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(env.order, "peek", fail)
        patch.setattr(env.m.log, "write", record)
        nav(env, rev, {m: dict.fromkeys(DIRECTIONS, False) for m in MODES}, failed=True)
    assert records
    status, _, raw = env.c.get("api/playlist_nav")
    assert status == 200 and json.loads(raw)["failed"] is False


@pytest.mark.parametrize("route,entry", [("go", "decide"), ("go", "open_cached"), ("go", "open_original"),
                                         ("select", "open_cached"), ("select", "open_original")])
def test_common_post_exception_and_recovery(env, monkeypatch, route, entry):
    e = env
    kind = "ready" if entry == "open_cached" else "needs_split"
    key, _ = seed(e, kind, "target")
    body = go_body(e) if route == "go" else {"key": key}
    before = e.protected(), persisted(e)
    with monkeypatch.context() as patch:
        if entry == "decide":
            patch.setattr(e.order, "decide", fail)
        else:
            watch_opens(e, patch, error=True)
        status, _, raw = e.c.post(f"playlist_{route}", body)
        assert status == 500 and json.loads(raw) == {"accepted": False}
        private(e, raw)
    assert e.m.log.find("server_error")
    assert (e.protected(), persisted(e)) == before
    if route == "go":
        post(e, route, body, True, action="open", key=key)
    else:
        post(e, route, body, True)


def test_common_wrong_token_does_nothing(env, monkeypatch):
    key, _ = seed(env, "ready", "target")
    calls = watch_opens(env, monkeypatch)
    before = env.protected(), persisted(env)
    for route, body in (("go", go_body(env)), ("select", {"key": key})):
        assert env.c.post(f"playlist_{route}", body, token="wrong")[0] == 404
    assert env.c.get("api/playlist_nav", token="wrong")[0] == 404
    assert calls == env.order.decisions == env.order.peeks == []
    assert (env.protected(), persisted(env)) == before


def test_common_existing_get_shapes(make_env):
    env = make_env()
    key, _ = seed(env, "needs_split", "target")
    assert set(env.c.state()) == STATE_KEYS
    reply, raw = env.playlist()
    private(env, raw)
    assert reply == {
        "rev": 0, "max": env.store.max_items, "failed": False,
        "items": [{"key": key, "title": "target", "status": "needs_split", "current": False}],
    }

@pytest.mark.parametrize("route", ("go", "select"))
def test_open_first_valid_matching_cache(env, monkeypatch, route):
    e = env
    path = e.song("target")
    old = e.cached("old", song=path, key_tag="shared")
    new = e.cached("new", song=path, key_tag="shared")
    broken = e.cached("broken", song=path, key_tag="shared", broken=True)
    other = e.cached("unrelated")
    for index, row in enumerate((old, new, broken, other)):
        directory = e.cache / row["id"]
        for file in directory.iterdir():
            os.utime(file, (1_700_000_000 + index, 1_700_000_000 + index))
        os.utime(directory, (1_700_000_000 + index, 1_700_000_000 + index))
    key = new["key"]
    e.seed(key, path)
    listing = e.library.list_songs()["items"]
    assert [row["id"] for row in listing if row["valid"] and row["key"] == key] == [new["id"], old["id"]]
    before = persisted(e)
    calls = watch_opens(e, monkeypatch)
    if route == "go":
        post(e, route, go_body(e), True, action="open", key=key)
    else:
        post(e, route, {"key": key}, True)
    assert_opened(e, calls, "ready", new["id"])
    assert persisted(e) == before


def test_d2_duplicate_ended_from_r_is_opened_once(env, monkeypatch):
    e = env
    current, path = seed(e, "needs_split", "current")
    target, argument = seed(e, "needs_split", "target")
    assert parent(e, "R", path) == current
    calls = watch_opens(e, monkeypatch)
    body = go_body(e, source="ended")
    post(e, "go", body, True, action="open", key=target)
    post(e, "go", body, False, "state")
    assert_opened(e, calls, "needs_split", argument)
    post(e, "go", body, False, "job_mismatch")
    assert len(calls) == len(e.order.decisions) == 1


@pytest.mark.parametrize("mode", ("off", "all", "shuffle"))
def test_d2_overlapping_duplicate_is_opened_once(env, monkeypatch, mode):
    """同じ「次へ」が、1 つ目が曲を開いている最中に、もう 1 つ届く（指摘を受けて足した）。

    1 つ目を、親の開く口の入口で止めておく。直す前は、2 つ目も古いジョブで確かめを通り、次の曲を決めて開いた
    （開く口が 2 回・決めが 2 回。ランダムでは別の曲）。直した後は、2 つ目は 1 つ目の終わりを待ち、状態で断られる。
    """
    from threading import Event

    e = env
    current, path = seed(e, "needs_split", "current")
    for name in ("second", "third"):
        seed(e, "needs_split", name)
    assert parent(e, "R", path) == current
    body = go_body(e, source="ended", mode=mode)
    original = e.m.open_original
    entered, release, opened = Event(), Event(), []

    def gated(song):
        opened.append(Path(song))
        if len(opened) == 1:
            entered.set()
            assert release.wait(10)
        return original(song)

    monkeypatch.setattr(e.m, "open_original", gated)
    replies = []

    def send():
        status, _, raw = e.c.post("playlist_go", body)
        replies.append((status, json.loads(raw)))

    first, second = Thread(target=send), Thread(target=send)
    first.start()
    assert entered.wait(10)
    second.start()
    second.join(1.0)   # 直す前は、ここで 2 つ目が開き終わる。直した後は、1 つ目を待って止まっている
    release.set()
    first.join(10)
    second.join(10)
    assert not first.is_alive() and not second.is_alive()
    assert len(opened) == 1 and len(e.order.decisions) == 1
    assert sorted(status for status, _ in replies) == [200, 200]
    accepted = [reply for _, reply in replies if reply["accepted"]]
    refused = [reply for _, reply in replies if not reply["accepted"]]
    assert len(accepted) == len(refused) == 1
    assert accepted[0]["action"] == "open" and refused[0] == {
        "accepted": False, "reason": "state", "action": None, "key": None}
    assert e.c.state()["state"] == "D"
