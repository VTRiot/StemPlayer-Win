"""Acceptance tests for P2-6b playlist file selection."""
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest

from stemcore import config, stemset
from test_playlist import FILE_NAME, key_n
from test_server_playlist import make_env


COUNTERS = ("added", "duplicate", "unsupported", "unreadable", "full", "over_batch")


def key(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def reply(e, body=None, *, accepted=True, reason=None, **counts):
    status, _, raw = e.c.post("playlist_pick", {} if body is None else body)
    assert status == 200
    value = json.loads(raw)
    assert value == {"accepted": accepted, "reason": reason,
                     **{name: counts.get(name, 0) for name in COUNTERS}}
    assert value["accepted"] is accepted
    assert all(type(value[name]) is int for name in COUNTERS)
    assert_private(e, raw)


def assert_private(e, raw):
    body = raw.decode("utf-8")
    for path in (e.songs, *e.songs.iterdir()):
        for spelling in (str(path), path.as_posix(), path.name,
                         json.dumps(str(path))[1:-1], json.dumps(path.name)[1:-1]):
            assert spelling not in body


def install(e, paths):
    calls = []

    def picker():
        calls.append(True)
        return [str(path) for path in paths]

    e.srv.set_multi_picker(picker)
    return calls


def pin(e, monkeypatch):
    e.prohibit_opening(monkeypatch)
    return e.protected()


def trace_sources(monkeypatch, unreadable=None):
    calls = []
    real = stemset.describe_source

    def describe(src):
        path = Path(src).resolve()
        calls.append(path)
        if path == unreadable:
            raise PermissionError("source unreadable")
        return real(src)

    monkeypatch.setattr(stemset, "describe_source", describe)
    return calls


@pytest.mark.parametrize("stage,body,reason", [
    ("initial", [], "bad_request"),
    ("initial", {}, "no_dialog"),
    ("reset", {}, "no_dialog"),
    ("installed", [], "bad_request"),
    ("installed", {}, "dialog_cancelled"),
])
def test_picker_refusals(make_env, monkeypatch, stage, body, reason):
    e = make_env()
    e.seed(key_n(1), e.song("existing-track"))
    saved = (e.base / FILE_NAME).read_bytes()
    before = pin(e, monkeypatch)
    if stage != "initial":
        calls = install(e, [])
        if stage == "reset":
            e.srv.set_multi_picker(None)
    reply(e, body, accepted=False, reason=reason)
    if stage != "initial":
        assert len(calls) == int(reason == "dialog_cancelled")
    assert e.listing() == (0, [key_n(1)])
    assert (e.base / FILE_NAME).read_bytes() == saved
    e.assert_protected(before)


@pytest.mark.parametrize("state", ["A", "S", "B", "C", "D", "R", "G"])
def test_pick_appends_in_order_without_changing_parent(make_env, monkeypatch, state):
    e = make_env()
    current = e.song("current-track")
    if state == "S":
        assert e.m.select(current)["accepted"]
    elif state in {"D", "R"}:
        assert e.m.open_cached(e.cached("current", song=current)["id"])["accepted"]
        if state == "R":
            assert e.m.report_load(e.m.current.job, True)
    elif state in {"B", "C", "G"}:
        e.m.state = state
    assert e.c.state()["state"] == state
    e.seed(key(current), current, current.stem)
    first = e.songs / "z-mixed-case.MP3"
    first.write_bytes(b"first audio")
    second = e.song("a-second-track")
    copy = e.songs / "copy-of-first.mp3"
    copy.write_bytes(first.read_bytes())
    before = pin(e, monkeypatch)
    monkeypatch.chdir(e.base)
    calls = install(e, [first.relative_to(e.base), first, copy, second])
    reply(e, {"path": "ignored"}, added=2, duplicate=2)
    assert calls == [True]
    assert e.listing() == (1, [key(current), key(first), key(second)])
    assert e.saved()[1:] == [
        {"key": key(path), "path": str(path.resolve()), "title": path.stem}
        for path in (first, second)
    ]
    listing, _ = e.playlist()
    assert [(row["title"], row["status"]) for row in listing["items"][1:]] == [
        (first.stem, "needs_split"), (second.stem, "needs_split")
    ]
    assert e.ffmpeg_calls == []
    e.assert_protected(before)


def test_unsupported_and_unreadable_continue(make_env, monkeypatch):
    e = make_env()
    directory = e.songs / "directory.mp3"
    directory.mkdir()
    wrong_ext = e.songs / "present.xyz"
    wrong_ext.write_bytes(b"unsupported")
    unreadable = e.song("unreadable-track")
    good = e.song("readable-track")
    reads = trace_sources(monkeypatch, unreadable)
    install(e, [directory, wrong_ext, e.songs / "absent.mp3",
                e.songs / "absent.xyz", unreadable, good])
    before = pin(e, monkeypatch)
    reply(e, unsupported=4, unreadable=1, added=1)
    assert reads == [unreadable, good]
    assert e.listing() == (1, [key(good)])
    e.assert_protected(before)


def test_full_still_checks_for_duplicates(make_env, monkeypatch):
    e = make_env(max_items=1)
    existing, extra = (e.song(name) for name in ("existing-track", "extra-track"))
    e.seed(key(existing), existing)
    saved = (e.base / FILE_NAME).read_bytes()
    install(e, [extra, existing])
    before = pin(e, monkeypatch)
    reply(e, full=1, duplicate=1)
    assert e.listing() == (0, [key(existing)])
    assert (e.base / FILE_NAME).read_bytes() == saved
    e.assert_protected(before)


def test_supported_extensions_come_from_decode_config(make_env, monkeypatch):
    decode = config.load()["decode"]
    monkeypatch.setitem(decode, "formats", {".wav": decode["formats"][".wav"]})
    e = make_env()
    mp3 = e.song("excluded-track")
    wav = e.songs / "included-track.WAV"
    wav.write_bytes(b"configured audio format")
    install(e, [mp3, wav])
    before = pin(e, monkeypatch)
    reply(e, unsupported=1, added=1)
    assert e.listing() == (1, [key(wav)])
    e.assert_protected(before)


def test_configured_batch_counts_all_examined_paths(make_env, monkeypatch):
    monkeypatch.setitem(config.load()["app"], "playlist_add_batch_max", 5)
    e = make_env(max_items=1)
    good, unreadable, extra, over = (
        e.song(name) for name in ("good-track", "bad-track", "full-track", "over-track")
    )
    same = e.songs / "same-content.mp3"
    same.write_bytes(good.read_bytes())
    reads = trace_sources(monkeypatch, unreadable)
    install(e, [e.songs / "unsupported.xyz", unreadable, good, same, extra,
                over, e.songs / "over.xyz"])
    before = pin(e, monkeypatch)
    reply(e, unsupported=1, unreadable=1, added=1, duplicate=1, full=1, over_batch=2)
    assert reads == [unreadable, good, same, extra]
    assert e.listing() == (1, [key(good)])
    e.assert_protected(before)


@pytest.mark.parametrize("added", [0, 2])
@pytest.mark.parametrize("failure", ["write_failed", "bad_item"])
def test_store_rejection_stops_at_failed_path(make_env, monkeypatch, added, failure):
    e = make_env()
    existing = e.song("existing-track")
    e.seed(key(existing), existing)
    paths = [e.song(f"track-{i}") for i in range(4)]
    before = pin(e, monkeypatch)
    install(e, [existing, *paths])
    reads = trace_sources(monkeypatch)
    if failure == "write_failed":
        real_replace = os.replace
        writes = []

        def replace(src, dst, *args, **kwargs):
            if Path(dst) == e.base / FILE_NAME:
                writes.append(dst)
                if len(writes) == added + 1:
                    raise OSError("playlist write failed")
            return real_replace(src, dst, *args, **kwargs)

        monkeypatch.setattr(os, "replace", replace)
    else:
        real_add = e.store.add
        failed_key = key(paths[added])

        def add(key, *args, **kwargs):
            if key == failed_key:
                return {"ok": False, "reason": failure}
            return real_add(key, *args, **kwargs)

        monkeypatch.setattr(e.store, "add", add)
    reply(e, accepted=False, reason=failure, duplicate=1, added=added)
    assert paths[added] in reads
    assert not any(path in reads for path in paths[added + 1:])
    expected = [key(existing), *map(key, paths[:added])]
    assert e.listing() == (int(added > 0), expected)
    assert [item["key"] for item in e.saved()] == expected
    e.assert_protected(before)


@pytest.mark.parametrize("blocked_at", ["dialog", "fingerprint"])
def test_busy_and_dialog_leaves_other_routes_available(make_env, monkeypatch, blocked_at):
    e = make_env()
    existing, incoming = (e.song(name) for name in ("existing-track", "incoming-track"))
    e.seed(key(existing), existing)
    before = pin(e, monkeypatch)
    entered, release = Event(), Event()
    calls = []

    def pause():
        entered.set()
        assert release.wait(10), "test did not release the paused request"

    def picker():
        calls.append(True)
        if blocked_at == "dialog":
            pause()
        return [str(incoming)]

    if blocked_at == "fingerprint":
        real = stemset.describe_source

        def describe(src):
            pause()
            return real(src)

        monkeypatch.setattr(stemset, "describe_source", describe)
    e.srv.set_multi_picker(picker)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(reply, e, added=1)
        try:
            assert entered.wait(5), "first request did not reach its pause point"
            reply(e, [], accepted=False, reason="bad_request")
            reply(e, accepted=False, reason="busy")
            assert calls == [True]
            if blocked_at == "dialog":
                assert e.listing() == (0, [key(existing)])
                assert e.edit("remove", {"key": key(existing)}) == (
                    200, {"accepted": True, "reason": None}
                )
                assert e.listing() == (1, [])
        finally:
            release.set()
        pending.result()
    expected = (2, [key(incoming)]) if blocked_at == "dialog" else (
        1, [key(existing), key(incoming)]
    )
    assert e.listing() == expected
    e.assert_protected(before)


def test_picker_exception_is_logged_and_next_request_works(make_env, monkeypatch):
    e = make_env()
    song = e.song("recovery-track")
    e.seed(key_n(1), e.song("existing-track"))
    saved = (e.base / FILE_NAME).read_bytes()
    before = pin(e, monkeypatch)
    errors = len(e.m.log.find("server_error"))
    calls = []

    def picker():
        calls.append(True)
        if len(calls) == 1:
            raise RuntimeError(str(song))
        return [str(song)]

    e.srv.set_multi_picker(picker)
    status, _, raw = e.c.post("playlist_pick", {})
    assert status == 500
    assert json.loads(raw) == {"accepted": False}
    assert_private(e, raw)
    assert len(e.m.log.find("server_error")) > errors
    assert e.listing() == (0, [key_n(1)])
    assert (e.base / FILE_NAME).read_bytes() == saved
    e.assert_protected(before)
    reply(e, added=1)
    assert calls == [True, True]
    assert e.listing() == (1, [key_n(1), key(song)])
    e.assert_protected(before)


def test_wrong_token_does_not_invoke_picker(make_env, monkeypatch):
    e = make_env()
    calls = install(e, [e.song("private-track")])
    before = pin(e, monkeypatch)
    assert e.c.post("playlist_pick", {}, token="wrong")[0] == 404
    assert calls == []
    assert e.listing() == (0, [])
    e.assert_protected(before)


def test_batch_default_has_provisional_label_and_review_trigger():
    value = config.load()["app"]["playlist_add_batch_max"]
    assert type(value) is int and value == 50
    lines = config.DEFAULT_CONFIG_PATH.read_text(encoding="utf-8").splitlines()
    line = next(line for line in lines if line.strip().startswith("playlist_add_batch_max"))
    comment = line.partition("#")[2]
    assert "【仮置き】" in comment and "見直し" in comment
    assert "待" in comment and ("足り" in comment or "不足" in comment)
