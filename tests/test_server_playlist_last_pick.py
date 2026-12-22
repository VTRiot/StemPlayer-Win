"""D1 acceptance tests for the most recent completed playlist import."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from stemcore import config
from test_playlist import FILE_NAME
from test_server_playlist import make_env
from test_server_playlist_pick import assert_private, install, key, trace_sources


def result(accepted, reason=None, *, added=0, duplicate=0, unsupported=0,
           unreadable=0, full=0, over_batch=0):
    return dict(accepted=accepted, reason=reason, added=added, duplicate=duplicate,
                unsupported=unsupported, unreadable=unreadable, full=full, over_batch=over_batch)


def post_pick(env, body, expected, status=200):
    actual_status, _, raw = env.c.post("playlist_pick", body)
    assert actual_status == status
    assert json.loads(raw) == expected
    assert_private(env, raw)


def assert_state(env, number, change, expected, *, picking=False):
    state = env.c.state()["playlist"]
    assert state["seq"] == change
    assert state["picking"] is picking
    actual = state["last_pick"]
    if expected is None:
        assert actual is None
    else:
        assert actual == {"n": number, **expected}
        assert actual["accepted"] is expected["accepted"]
        for name in ("n", "added", "duplicate", "unsupported", "unreadable",
                     "full", "over_batch"):
            assert type(actual[name]) is int


def test_D1_01_initial_last_pick_is_null(make_env):
    assert_state(make_env(), 0, 0, None)


def test_D1_02_completed_picks_increment_n_and_seq_only_for_additions(make_env):
    env = make_env()
    first, second = (env.song(name) for name in ("private-first", "private-second"))
    unsupported = env.songs / "private-text.txt"
    unsupported.write_text("not audio", encoding="utf-8")
    for number, paths, expected, change in [
        (1, [first, second, first, unsupported], result(True, added=2, duplicate=1, unsupported=1), 1),
        (2, [first, second], result(True, duplicate=2), 1),
        (3, [], result(False, "dialog_cancelled"), 1),
    ]:
        install(env, paths)
        post_pick(env, {}, expected)
        assert_state(env, number, change, expected)


@pytest.mark.parametrize("added", [0, 2])
@pytest.mark.parametrize("failure", ["write_failed", "exception"])
def test_D1_03_interrupted_additions_publish_partial_counts(make_env, monkeypatch, added, failure):
    env = make_env()
    existing = env.song("private-existing")
    env.seed(key(existing), existing)
    paths = [env.song(f"private-track-{i}") for i in range(3)]
    install(env, [existing, *paths])
    if failure == "write_failed":
        replace = os.replace
        writes = 0

        def fail_playlist_write(src, dst, *args, **kwargs):
            nonlocal writes
            if Path(dst) == env.base / FILE_NAME:
                writes += 1
                if writes == added + 1:
                    raise OSError(str(paths[added]))
            return replace(src, dst, *args, **kwargs)

        monkeypatch.setattr(os, "replace", fail_playlist_write)
    else:
        add = env.store.add
        failed_key = key(paths[added])

        def fail_track(track_key, *args, **kwargs):
            if track_key == failed_key:
                raise RuntimeError(str(paths[added]))
            return add(track_key, *args, **kwargs)

        monkeypatch.setattr(env.store, "add", fail_track)
    expected = result(False, "write_failed" if failure == "write_failed" else None,
                      added=added, duplicate=1)
    if failure == "write_failed":
        post_pick(env, {}, expected)
    else:
        post_pick(env, {}, {"accepted": False}, status=500)
    assert env.listing() == (int(added > 0), [key(existing), *map(key, paths[:added])])
    assert_state(env, 1, int(added > 0), expected)
    install(env, [])
    post_pick(env, {}, result(False, "dialog_cancelled"))
    assert_state(env, 2, int(added > 0), result(False, "dialog_cancelled"))


def test_D1_04_dialog_exception_publishes_result_and_unlocks(make_env):
    env = make_env()
    song = env.song("private-dialog-track")

    def raise_in_dialog():
        raise RuntimeError(str(song))

    env.srv.set_multi_picker(raise_in_dialog)
    post_pick(env, {}, {"accepted": False}, status=500)
    assert_state(env, 1, 0, result(False))
    install(env, [song])
    post_pick(env, {}, result(True, added=1))
    assert_state(env, 2, 1, result(True, added=1))


def test_D1_05_early_refusals_keep_number_and_previous_result(make_env):
    env = make_env()
    song = env.song("private-busy-track")
    previous = result(False, "dialog_cancelled")
    install(env, [])
    post_pick(env, {}, previous)
    env.srv.set_multi_picker(None)
    for body, reason in [([], "bad_request"), ({}, "no_dialog")]:
        post_pick(env, body, result(False, reason))
        assert_state(env, 1, 0, previous)

    entered, release = Event(), Event()

    def picker():
        entered.set()
        assert release.wait(5), "test did not release the picker"
        return [str(song)]

    env.srv.set_multi_picker(picker)
    with ThreadPoolExecutor(max_workers=1) as pool:
        operation = pool.submit(post_pick, env, {}, result(True, added=1))
        try:
            assert entered.wait(5), "picker did not open"
            post_pick(env, {}, result(False, "busy"))
            assert_state(env, 1, 0, previous, picking=True)
        finally:
            release.set()
        operation.result(timeout=5)
    assert_state(env, 2, 1, result(True, added=1))


def test_D1_06_state_preserves_all_six_POST_counts(make_env, monkeypatch):
    monkeypatch.setitem(config.load()["app"], "playlist_add_batch_max", 6)
    env = make_env(max_items=2)
    first, second, unreadable, full, over = [
        env.song(f"private-{name}") for name in ("first", "second", "unreadable", "full", "over")
    ]
    unsupported = env.songs / "private-unsupported.xyz"
    trace_sources(monkeypatch, unreadable)
    install(env, [first, second, first, unsupported, unreadable, full, over])
    expected = result(True, added=2, duplicate=1, unsupported=1, unreadable=1, full=1, over_batch=1)
    post_pick(env, {}, expected)
    assert_state(env, 1, 1, expected)
