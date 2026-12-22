"""Acceptance tests for playlist intake D1 on the HTTP state route."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from stemcore import stemset
from test_server_playlist import OK, make_env
from test_server_playlist_pick import reply


STATE_KEYS = {
    "state", "job", "error", "notice", "select_id", "progress", "name",
    "source_kind", "features", "export", "memory",
}
WAIT_SECONDS = 5


def assert_revision(env, expected):
    state = env.c.state()
    listing, _ = env.playlist()
    status, _, raw = env.c.get("api/playlist_nav")
    assert status == 200
    assert type(state["playlist"]["rev"]) is int
    assert state["playlist"]["rev"] == expected and state["playlist"]["picking"] is False  # seq を足したので、鍵の完全一致は見ない（seq は test_server_playlist_seq.py が見る）
    assert state["playlist"]["picking"] is False
    assert listing["rev"] == json.loads(raw)["rev"] == expected


def test_D1_revision_tracks_edits_and_batch_pick(make_env):
    env = make_env()
    first, second = (env.cached(name) for name in ("first", "second"))
    assert_revision(env, 0)
    assert env.edit("add", first) == (200, OK)
    assert_revision(env, 1)
    assert env.edit("add", second) == (200, OK)
    assert_revision(env, 2)
    assert env.edit("move", {"key": first["key"], "to": 1}) == (200, OK)
    assert_revision(env, 3)
    assert env.edit("remove", {"key": second["key"]}) == (200, OK)
    assert_revision(env, 4)
    paths = [str(env.song(name)) for name in ("batch-one", "batch-two")]
    env.srv.set_multi_picker(lambda: paths)
    reply(env, added=2)
    assert_revision(env, 5)


def test_D1_existing_state_keys_remain(make_env):
    assert STATE_KEYS <= make_env().c.state().keys()


@pytest.mark.parametrize("pause_at", ["dialog", "fingerprint"])
def test_D1_picking_is_true_during_batch_pick(make_env, monkeypatch, pause_at):
    env = make_env()
    incoming = env.song("picked-track")
    entered, release = Event(), Event()

    def pause():
        entered.set()
        assert release.wait(WAIT_SECONDS * 2)

    def pick():
        if pause_at == "dialog":
            pause()
        return [str(incoming)]

    if pause_at == "fingerprint":
        describe_source = stemset.describe_source

        def describe_after_pause(source):
            pause()
            return describe_source(source)

        monkeypatch.setattr(stemset, "describe_source", describe_after_pause)

    env.srv.set_multi_picker(pick)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(reply, env, added=1)
        try:
            assert entered.wait(WAIT_SECONDS), f"batch pick did not reach {pause_at}"
            state = env.c.state()
            assert state["playlist"]["picking"] is True
            assert state["playlist"]["rev"] == 0
        finally:
            release.set()
        pending.result(timeout=WAIT_SECONDS)
    assert_revision(env, 1)


def test_D1_state_returns_while_playlist_lock_is_held(make_env):
    env = make_env()
    locked, release = Event(), Event()

    def hold_playlist_lock():
        with env.srv._playlist_lock:
            locked.set()
            assert release.wait(WAIT_SECONDS * 2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(hold_playlist_lock)
        try:
            assert locked.wait(WAIT_SECONDS), "playlist lock was not held"
            state = pool.submit(env.c.state).result(timeout=WAIT_SECONDS)
            assert STATE_KEYS <= state.keys()
        finally:
            release.set()
        holder.result(timeout=WAIT_SECONDS)
