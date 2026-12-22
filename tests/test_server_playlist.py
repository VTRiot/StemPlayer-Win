"""P2-6b 段 2a の受け入れ試験。実際の HTTP、JobManager、Library と PlaylistStore を使う。

曲・控え・保存先は tmp_path に置く。分離、タグ読み取り、選択窓は実行しない。
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pytest

from app import jobs, server
from app.library import Library
from app.memory import MemoryStore
from stemcore import config
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path
from test_jobs_open_cached import _make_cache
from test_jobs_open_original import FakeClock, _mgr, _prep, _song
from test_playlist import FILE_NAME, key_n, loaded, read_doc
from test_server import STATE_KEYS, Client
from test_server_library import _no_ffmpeg

OK = {"accepted": True, "reason": None}
EDIT_ROUTES = ("add", "remove", "move")
PARENT_FIELDS = ("state", "select_id", "job", "source_kind")


def _tree(root):
    snapshot = {}
    for path in root.rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            snapshot[path.relative_to(root)] = (len(data), hashlib.sha256(data).hexdigest())
        else:
            snapshot[path.relative_to(root)] = None
    return snapshot


class PlaylistEnv:
    def __init__(self, base, max_items):
        self.base = base
        self.max_items = max_items
        self.songs = base / "songs"
        self.songs.mkdir(exist_ok=True)
        self.cache = base / "cache"
        self.spawn_calls = []
        self.prep_calls = []
        self.picker_calls = []
        self.ffmpeg_calls = []
        self.open_calls = []
        fake_prepare = _prep(self.prep_calls)

        def prepare(song, out_dir, job):
            fake_prepare(song, out_dir, job)
            meta = out_dir / META_NAME
            body = json.loads(meta.read_bytes())
            body["source"] = {"path": str(song), "sha256": hashlib.sha256(song.read_bytes()).hexdigest()}
            meta.write_text(json.dumps(body), encoding="utf-8")

        self.m = _mgr(base, self.spawn_calls, self.prep_calls, cache=True, clock=FakeClock(), prepare=prepare)
        self.store = loaded(base, max_items)
        self.library = Library(self.cache, run_ffmpeg=self.ffmpeg, log=self.m.log.write)
        self.memory = MemoryStore.from_config(root=base / "mem")
        self.srv = server.AppServer(
            self.m, web_dir=base / "web", picker=self.picker,
            memory=self.memory, library=self.library,
            playlist=self.store,
        )
        self.srv.start()
        self.c = Client(self.srv)

    def picker(self):
        self.picker_calls.append(True)
        return None

    def ffmpeg(self, *args, **kwargs):
        self.ffmpeg_calls.append(True)
        return _no_ffmpeg(*args, **kwargs)

    def prohibit_opening(self, monkeypatch):
        def record(name):
            def unexpected(*args, **kwargs):
                self.open_calls.append(name)
                raise AssertionError(f"playlist called {name}")
            return unexpected

        for name in ("start", "open_cached", "open_original", "select"):
            monkeypatch.setattr(self.m, name, record(name))

    def song(self, name):
        return _song(self.songs, f"{name}.mp3", body=name.encode() * 10)

    def cached(self, name, *, song=None, broken=False, key_tag=None):
        if song is None:
            song = self.song(name)
        ident, key = _make_cache(self.cache, song, name, key_tag=key_tag)
        if broken:
            stem_path(self.cache / ident, STEM_NAMES[0]).write_bytes(b"")
        return {"id": ident, "key": key}

    def seed(self, key, path, title="練習曲"):
        assert self.store.add(key, str(path), title) == {"ok": True, "reason": None}

    def protected(self):
        state = self.c.state()
        return (
            tuple(state[field] for field in PARENT_FIELDS), self.m.selected_path,
            self.m.current, state["memory"], len(self.prep_calls),
            tuple(_tree(self.base / name) for name in ("songs", "cache", "stems", "mem")),
        )

    def assert_protected(self, before):
        assert self.protected() == before
        assert self.open_calls == self.spawn_calls == self.picker_calls == []

    def playlist(self):
        status, _, raw = self.c.get("api/playlist")
        assert status == 200
        return json.loads(raw), raw

    def listing(self):
        reply, _ = self.playlist()
        assert reply["failed"] is False
        return reply["rev"], [item["key"] for item in reply["items"]]

    def edit(self, route, body):
        status, _, raw = self.c.post(f"playlist_{route}", body)
        reply = json.loads(raw)
        assert type(reply["accepted"]) is bool
        return status, reply

    def saved(self):
        return read_doc(self.base)["playlists"][0]["items"]


@pytest.fixture
def make_env(tmp_path):
    servers = []

    def make(max_items=None):
        if max_items is None:
            max_items = config.load()["app"]["playlist_max_items"]
        env = PlaylistEnv(tmp_path, max_items)
        servers.append(env.srv)
        return env

    yield make
    for srv in reversed(servers):
        srv.stop()


def test_d1_revision_order_and_restart(make_env):
    e = make_env()
    assert e.srv.playlist is e.store
    assert e.listing() == (0, [])
    a, b, c = (e.cached(name) for name in ("a", "b", "c"))
    ka, kb, kc = (body["key"] for body in (a, b, c))
    for rev, body, order in ((1, a, [ka]), (2, b, [ka, kb]), (3, c, [ka, kb, kc])):
        assert e.edit("add", body) == (200, OK)
        assert e.listing() == (rev, order)
    assert e.edit("move", {"key": ka, "to": 0}) == (200, OK)
    assert e.listing() == (3, [ka, kb, kc])
    assert e.edit("move", {"key": ka, "to": 2}) == (200, OK)
    assert e.listing() == (4, [kb, kc, ka])
    assert [item["key"] for item in e.saved()] == [kb, kc, ka]
    assert e.edit("remove", {"key": kc}) == (200, OK)
    assert e.listing() == (5, [kb, ka])
    e.srv.stop()
    restarted = make_env()
    assert restarted.store is not e.store
    assert restarted.listing() == (0, [kb, ka])


@pytest.mark.parametrize(
    "scene, expected",
    [
        ("valid", "ready"),
        ("valid_no_song", "ready"),
        ("none", "needs_split"),
        ("broken", "needs_split"),
        ("neither", "missing"),
        ("broken_no_song", "missing"),
        ("directory", "missing"),
        ("stat_error", "missing"),
        ("broken_newer", "ready"),
        ("valid_newer", "ready"),
    ],
)
def test_d2_status_order_privacy_and_single_scan(make_env, monkeypatch, scene, expected):
    e = make_env()
    song = e.songs / "target.mp3"
    if scene in {"valid", "none", "broken", "stat_error", "broken_newer", "valid_newer"}:
        song = e.song("target")
    elif scene == "directory":
        song.mkdir()

    key = key_n(1)
    if scene in {"valid", "valid_no_song", "broken", "broken_no_song", "broken_newer", "valid_newer"}:
        first = e.cached("first", song=song, broken=scene in {"broken", "broken_no_song", "valid_newer"},
                         key_tag="same")
        key = first["key"]
        if scene in {"broken_newer", "valid_newer"}:
            second = e.cached("second", song=song, broken=scene == "broken_newer", key_tag="same")
            os.utime(e.cache / first["id"], (1_700_000_000, 1_700_000_000))
            os.utime(e.cache / second["id"], (1_700_000_002, 1_700_000_002))
    e.seed(key, song, "保存した題")
    other = e.song("other")
    e.seed(key_n(2), other, "別の題")

    scans = []
    real_list = e.library.list_songs

    def list_songs(*, read_tags=False):
        scans.append(read_tags)
        return real_list(read_tags=read_tags)

    monkeypatch.setattr(e.library, "list_songs", list_songs)
    e.prohibit_opening(monkeypatch)
    before = e.protected()
    saved = (e.base / FILE_NAME).read_bytes()
    with monkeypatch.context() as patch:
        if scene == "stat_error":
            real_stat = os.stat

            def stat(path, *args, **kwargs):
                if not isinstance(path, int) and os.fsdecode(path) == str(song):
                    raise PermissionError("曲の存在を確かめられない")
                return real_stat(path, *args, **kwargs)

            patch.setattr(os, "stat", stat)
        reply, raw = e.playlist()

    assert reply == {
        "rev": 0, "max": e.max_items, "failed": False,
        "items": [
            {"key": key, "title": "保存した題", "status": expected, "current": False},
            {"key": key_n(2), "title": "別の題", "status": "needs_split", "current": False},
        ],
    }
    assert type(reply["rev"]) is int and type(reply["max"]) is int
    assert reply["failed"] is False
    assert all(item["current"] is False for item in reply["items"])
    for spelling in (str(e.songs), json.dumps(str(e.songs))[1:-1], e.songs.as_posix()):
        assert spelling not in raw.decode("utf-8")
    assert scans == [False] and scans[0] is False
    assert e.ffmpeg_calls == []
    assert (e.base / FILE_NAME).read_bytes() == saved
    e.assert_protected(before)


def test_d2_failed_list_then_next_request(make_env, monkeypatch):
    e = make_env()
    a = e.cached("a")
    assert e.edit("add", a) == (200, OK)
    e.prohibit_opening(monkeypatch)
    before = e.protected()
    saved = (e.base / FILE_NAME).read_bytes()
    log_count = len(e.m.log.entries)

    def boom(**kwargs):
        raise OSError("一覧の読み取りができない")

    with monkeypatch.context() as patch:
        patch.setattr(e.library, "list_songs", boom)
        reply, _ = e.playlist()
        assert reply == {"rev": 1, "max": e.max_items, "failed": True, "items": []}
        assert reply["failed"] is True
    assert len(e.m.log.entries) > log_count
    assert (e.base / FILE_NAME).read_bytes() == saved
    e.assert_protected(before)
    assert e.listing() == (1, [a["key"]])


@pytest.mark.parametrize(
    "body_kind, reason",
    [
        ("non_object", "bad_request"),
        ("no_id", "bad_request"),
        ("no_key", "bad_request"),
        ("absent_id_and_wrong_key", "not_found"),
        ("non_string_id_and_wrong_key", "not_found"),
        ("broken_and_wrong_key", "key_mismatch"),
        ("non_string_key", "key_mismatch"),
        ("malformed_key", "key_mismatch"),
        ("broken", "invalid"),
    ],
)
def test_d3_add_validation_order(make_env, body_kind, reason):
    e = make_env(max_items=1)
    good = e.cached("good")
    broken = e.cached("broken", broken=True)
    assert e.edit("add", good) == (200, OK)
    bodies = {
        "non_object": [good],
        "no_id": {"key": "wrong"},
        "no_key": {"id": key_n(7)},
        "absent_id_and_wrong_key": {"id": key_n(7), "key": "wrong"},
        "non_string_id_and_wrong_key": {"id": 7, "key": "wrong"},
        "broken_and_wrong_key": {**broken, "key": good["key"]},
        "non_string_key": {**good, "key": 7},
        "malformed_key": {**good, "key": "wrong"},
        "broken": broken,
    }
    assert e.edit("add", bodies[body_kind]) == (200, {"accepted": False, "reason": reason})
    assert e.listing() == (1, [good["key"]])


@pytest.mark.parametrize("source", [{}, {"path": ""}, {"path": 7}, None])
def test_d3_unusable_meta_path_is_invalid(make_env, monkeypatch, source):
    e = make_env(max_items=1)
    a = e.cached("a")
    assert e.edit("add", a) == (200, OK)
    # 一覧を取った後、meta のパスが読めなくなる場合を再現する。
    listing = e.library.list_songs(read_tags=False)
    assert listing["items"][0]["valid"] is True
    meta = e.cache / a["id"] / META_NAME
    body = json.loads(meta.read_bytes())
    body["source"] = source
    meta.write_text(json.dumps(body), encoding="utf-8")
    monkeypatch.setattr(e.library, "list_songs", lambda **kwargs: listing)
    assert e.edit("add", a) == (200, {"accepted": False, "reason": "invalid"})
    assert e.listing() == (1, [a["key"]])


@pytest.mark.parametrize("title", ["一覧にある題", None])
def test_d3_add_uses_meta_path_and_list_title_even_without_source(make_env, monkeypatch, title):
    e = make_env()
    first = e.cached("first")
    assert e.edit("add", first) == (200, OK)
    target = e.cached("target", song=e.songs / "absent.mp3")
    meta = json.loads((e.cache / target["id"] / META_NAME).read_bytes())
    scans = []
    real_list = e.library.list_songs

    def list_songs(*, read_tags=False):
        scans.append(read_tags)
        reply = real_list(read_tags=read_tags)
        for row in reply["items"]:
            if row["id"] == target["id"]:
                row["title"] = title
        return reply

    monkeypatch.setattr(e.library, "list_songs", list_songs)
    assert e.edit("add", {**target, "path": str(e.songs / "decoy.mp3"), "title": "本文の題"}) == (200, OK)
    assert scans and all(value is False for value in scans)
    assert e.ffmpeg_calls == []
    assert e.saved()[-1] == {"key": target["key"], "path": meta["source"]["path"], "title": title or ""}
    assert e.listing() == (2, [first["key"], target["key"]])


@pytest.mark.parametrize("which, reason", [("same", "duplicate"), ("other", "full")])
def test_d3_duplicate_and_full(make_env, which, reason):
    e = make_env(max_items=1)
    a, b = e.cached("a"), e.cached("b")
    assert e.edit("add", a) == (200, OK)
    assert e.edit("add", {"same": a, "other": b}[which]) == (200, {"accepted": False, "reason": reason})
    assert e.listing() == (1, [a["key"]])


@pytest.mark.parametrize("reason", ["bad_key", "bad_item"])
def test_d3_propagates_store_rejection(make_env, monkeypatch, reason):
    e = make_env()
    a = e.cached("a")
    monkeypatch.setattr(e.store, "add", lambda *args, **kwargs: {"ok": False, "reason": reason})
    assert e.edit("add", a) == (200, {"accepted": False, "reason": reason})
    assert e.listing() == (0, [])


@pytest.mark.parametrize(
    "body, reason",
    [([], "bad_request"), ({}, "bad_request"), ({"key": "wrong"}, "bad_key"),
     ({"key": key_n(9)}, "not_found")],
)
def test_d4_remove_rejections(make_env, body, reason):
    e = make_env()
    e.seed(key_n(1), e.song("a"))
    assert e.edit("remove", body) == (200, {"accepted": False, "reason": reason})
    assert e.listing() == (0, [key_n(1)])


@pytest.mark.parametrize(
    "body, reason",
    [
        ([], "bad_request"),
        ({"to": -1}, "bad_request"),
        ({"key": "wrong"}, "bad_request"),
        ({"key": "wrong", "to": 0}, "bad_key"),
        ({"key": key_n(9), "to": 0}, "not_found"),
    ],
)
def test_d5_move_rejections(make_env, body, reason):
    e = make_env()
    e.seed(key_n(1), e.song("a"))
    assert e.edit("move", body) == (200, {"accepted": False, "reason": reason})
    assert e.listing() == (0, [key_n(1)])


@pytest.mark.parametrize("to", [True, False, 0.0, 1.5, "0", -1, 2, 3, None])
def test_d5_move_rejects_invalid_positions(make_env, to):
    e = make_env()
    for n in (1, 2):
        e.seed(key_n(n), e.song(str(n)))
    assert e.edit("move", {"key": key_n(2), "to": to}) == (200, {"accepted": False, "reason": "out_of_range"})
    assert e.listing() == (0, [key_n(1), key_n(2)])


@pytest.fixture
def edits(make_env, monkeypatch):
    e = make_env()
    a, b, c = (e.cached(name) for name in ("a", "b", "c"))
    for row in (a, b):
        assert e.edit("add", row) == (200, OK)
    e.prohibit_opening(monkeypatch)
    return e, [a["key"], b["key"]], {"add": c, "remove": a, "move": {**b, "to": 0}}


@pytest.mark.parametrize("route", EDIT_ROUTES)
def test_d1_write_failed_keeps_revision_and_order(edits, monkeypatch, route):
    e, keys, bodies = edits
    before = e.protected()
    saved = (e.base / FILE_NAME).read_bytes()
    real_replace = os.replace

    def replace(src, dst, *args, **kwargs):
        if Path(dst) == e.base / FILE_NAME:
            raise OSError("列を書けない")
        return real_replace(src, dst, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", replace)
        assert e.edit(route, bodies[route]) == (200, {"accepted": False, "reason": "write_failed"})
    assert (e.base / FILE_NAME).read_bytes() == saved
    assert e.listing() == (2, keys)
    e.assert_protected(before)


@pytest.mark.parametrize("route", EDIT_ROUTES)
def test_common_exception_is_logged_and_next_edit_works(edits, monkeypatch, route):
    e, keys, bodies = edits
    before = e.protected()
    saved = (e.base / FILE_NAME).read_bytes()
    errors = len(e.m.log.find("server_error"))

    def boom(*args, **kwargs):
        raise RuntimeError("列の操作中の予期しない例外")

    with monkeypatch.context() as patch:
        patch.setattr(e.store, route, boom)
        assert e.edit(route, bodies[route]) == (500, {"accepted": False})
    assert len(e.m.log.find("server_error")) > errors
    assert e.listing() == (2, keys)
    assert (e.base / FILE_NAME).read_bytes() == saved
    e.assert_protected(before)
    assert e.edit(route, bodies[route]) == (200, OK)
    e.assert_protected(before)


def test_common_wrong_token_is_404_without_changes(edits):
    e, keys, bodies = edits
    before = e.protected()
    saved = (e.base / FILE_NAME).read_bytes()
    for token in ("wrong", ""):
        assert e.c.get("api/playlist", token=token)[0] == 404
        for route, body in bodies.items():
            assert e.c.post(f"playlist_{route}", body, token=token)[0] == 404
            assert e.listing() == (2, keys)
            assert (e.base / FILE_NAME).read_bytes() == saved
            e.assert_protected(before)


@pytest.mark.parametrize(
    "state, kind, matching_current",
    [
        ("A", None, False), ("S", None, False),
        ("B", "stems", False), ("C", "stems", False), ("G", "stems", False),
        ("D", "stems", True), ("R", "stems", True),
        ("D", "original", True), ("R", "original", True),
    ],
)
def test_common_edits_preserve_parent_files_and_current(make_env, monkeypatch, state, kind, matching_current):
    e = make_env()
    song = e.song("current")
    a = e.cached("a", song=song)
    b, c = e.cached("b"), e.cached("c")
    open_key = a["key"]
    if state == "S":
        assert e.m.select(song)["accepted"]
    elif kind == "original":
        assert e.m.select(song)["accepted"]
        assert e.m.open_original(song)["accepted"]
        meta = json.loads((Path(e.m.current.out_dir) / META_NAME).read_bytes())
        open_key = meta["source"]["sha256"]
    elif kind == "stems":
        assert e.m.open_cached(a["id"])["accepted"]

    if state == "R":
        assert e.m.report_load(e.m.current.job, True)
    if state in {"B", "C", "G"}:
        # 実際の子を起こさず、鍵のあるジョブを残した状態で D・R との違いを見る。
        e.m.state = state

    e.seed(open_key, song)
    e.seed(b["key"], e.songs / "b.mp3")
    assert e.c.state()["state"] == state
    if state in {"D", "R"}:
        assert e.c.state()["source_kind"] == kind
        assert e.memory.save(key=open_key, song={"position_frame": 125})
    e.prohibit_opening(monkeypatch)
    before = e.protected()
    saved = (e.base / FILE_NAME).read_bytes()
    reply, _ = e.playlist()
    assert [item["key"] for item in reply["items"]] == [open_key, b["key"]]
    assert reply["items"][0]["current"] is matching_current
    assert reply["items"][1]["current"] is False
    assert (e.base / FILE_NAME).read_bytes() == saved
    e.assert_protected(before)

    kb, kc = b["key"], c["key"]
    for rev, route, body, order in (
        (1, "add", c, [open_key, kb, kc]),
        (2, "move", {"key": kc, "to": 0}, [kc, open_key, kb]),
        (3, "remove", {"key": open_key}, [kc, kb]),
    ):
        assert e.edit(route, body) == (200, OK)
        e.assert_protected(before)
        assert e.listing() == (rev, order)
        e.assert_protected(before)


def test_common_state_reply_has_only_existing_keys(make_env):
    e = make_env()
    assert set(e.c.state()) == STATE_KEYS
