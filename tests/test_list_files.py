"""HTTP acceptance tests for named song lists and automatic appends (032)."""
import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from threading import Event
from time import monotonic
import tomllib

import pytest

from app import main, playlist, server
from stemcore import config, stemset
from test_jobs_open_cached import _make_cache
from test_main import FakeWindow, FakeWv
from test_server import Client
from test_server_playlist import PlaylistEnv, _tree
from test_playlist import key_n


WAIT = 4  # Seconds, an upper bound for local HTTP/worker synchronization.
SAVE = {"as": True}


def post(e, route, body):
    status, _, raw = e.c.post(route, body)
    assert status == 200, (route, status, raw)
    return json.loads(raw)


def result(e, op, body, *, name=None, reason=None):
    if op == "open" and body == {}:
        # 保存していない並びを捨ててよい、と答えた形で開く（答えない時の動きは test_list_files_discard.py が見る）
        body = {"discard_keys": e.listing()[1]}
    reply = post(e, f"playlist_{op}", body)
    assert set(reply) == {"accepted", "reason", "name"}
    assert reply["accepted"] is (reason is None)
    assert reply["reason"] == reason
    if reason is None:
        assert reply["name"] == name
    else:
        assert reply["name"] is None or isinstance(reply["name"], str)


def info(e):
    return e.c.state()["playlist"]["file"]


def unchanged(e):
    state = info(e)
    return e.listing(), state["name"], state["dirty"]


def last(e, n, op, reason=None):
    assert info(e)["last"] == {
        "n": n, "op": op, "accepted": reason is None, "reason": reason,
    }


def row(path, key=None):
    return {"key": key or hashlib.sha256(path.read_bytes()).hexdigest(),
            "path": str(path), "title": path.stem}


def document(items, name="fixture"):
    return {"version": 1, "playlists": [{"name": name, "items": items}]}


def write_list(path, items):
    path.write_text(json.dumps(document(items)), encoding="utf-8")
    return path


def wait_keys(e, *orders):
    deadline = monotonic() + WAIT
    while True:
        keys = e.listing()[1]
        if keys in orders:
            return keys
        assert monotonic() < deadline, (keys, orders)
        Event().wait(0.01)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    e = PlaylistEnv(tmp_path, 3)
    (tmp_path / "mem").mkdir(exist_ok=True)
    (tmp_path / "mem" / "memory.json").write_bytes(b'{}\n')
    servers = [e.srv]
    starts = []

    def start(*args, **kwargs):
        starts.append((args, kwargs))
        pytest.fail("list operation called separation start")

    monkeypatch.setattr(e.m, "start", start)
    e.starts = starts

    def new_server(*, app=False, **kwargs):
        def factory(manager, **options):
            srv = server.AppServer(manager, web_dir=tmp_path / "web",
                                   memory=e.memory, library=e.library, **options)
            servers.append(srv)
            return srv

        if app:
            window_app = main.App(e.m, FakeWv([]), server_factory=factory, **kwargs)
            e.srv = window_app.server
        else:
            e.srv = factory(e.m, **kwargs)
        e.srv.start()
        e.c = Client(e.srv)
        if app:
            return window_app

    e.new_server = new_server
    yield e
    for srv in reversed(servers):
        srv.stop()
    assert starts == e.spawn_calls == e.ffmpeg_calls == []


def test_session_edit_rules_without_writes(env):
    store = playlist.PlaylistStore.session(2)
    a, b, c = [row(env.song(label), key_n(i)) for i, label in enumerate("abc", 1)]
    before = _tree(env.base)
    assert store.items() == []
    assert store.add(**a) == {"ok": True, "reason": None}
    assert store.add(**a)["reason"] == "duplicate"
    assert store.add(**b)["ok"]
    assert store.add(**c)["reason"] == "full"
    assert store.move(a["key"], 1)["ok"]
    assert store.items() == [b, a]
    assert store.remove(b["key"])["ok"]
    assert store.items() == [a]
    assert _tree(env.base) == before


@pytest.mark.parametrize("legacy", ["absent", "valid", "collisions", "empty", "invalid", "denied"])
def test_start_empty_and_migrate(env, monkeypatch, legacy):
    source = env.base / "playlist.json"
    folder = env.base / "playlists"
    target = folder / "Previous list.stemlist"
    logs = []
    monkeypatch.setattr(env.m.log, "write", lambda event, **fields: logs.append((event, fields)))
    if legacy in {"valid", "collisions", "denied"}:
        write_list(source, [row(env.song("old"))])
    elif legacy == "empty":
        write_list(source, [])
    elif legacy == "invalid":
        source.write_bytes(b"{broken")
    original = source.read_bytes() if source.exists() else None
    if legacy == "collisions":
        folder.mkdir()
        target.write_bytes(b"first")
        (folder / "Previous list (2).stemlist").write_bytes(b"second")
    if legacy == "denied":
        folder.write_bytes(b"blocks creation of a directory")
    env.new_server()
    assert env.listing() == (0, [])
    assert info(env) == {"name": None, "dirty": False, "last": None}
    if legacy in {"valid", "collisions"}:
        assert not source.exists()
        if legacy == "collisions":
            assert target.read_bytes() == b"first"
            assert (folder / "Previous list (2).stemlist").read_bytes() == b"second"
            target = folder / "Previous list (3).stemlist"
        assert target.read_bytes() == original
    elif original is not None:
        assert source.read_bytes() == original
    assert sum(event == "playlist_migrate_failed" for event, _ in logs) == (legacy == "denied")


def test_session_restart_and_explicit_store(env):
    a = env.cached("cached")
    env.new_server()
    assert post(env, "playlist_add", a)["accepted"]
    assert env.listing() == (1, [a["key"]])
    assert not (env.base / "playlist.json").exists()
    env.new_server()
    assert env.listing() == (0, [])
    env.seed(a["key"], env.songs / "cached.mp3")
    assert playlist.PlaylistStore.from_config().items() == env.store.items()
    env.new_server(playlist=env.store)
    assert env.listing() == (0, [a["key"]])
    assert (env.base / "playlist.json").is_file()


def test_settings_and_catalogs():
    root = Path(__file__).resolve().parents[1] / "config"
    raw = (root / "default.toml").read_text(encoding="utf-8")
    app = tomllib.loads(raw)["app"]
    for setting, expected in (("playlist_dir", "playlists"), ("playlist_suffix", ".stemlist")):
        assert app[setting] == expected
        line = next(line for line in raw.splitlines() if line.startswith(setting))
        assert "【根拠】" in line or "【仮置き】" in line
    for lang, label in (("ja", "曲の一覧"), ("en", "Song list")):
        raw = (root / "lang" / f"{lang}.toml").read_text(encoding="utf-8")
        assert tomllib.loads(raw)["dialog"]["song_list"] == label


def test_save_as_overwrite_and_open(env, monkeypatch):
    e = env
    e.new_server()
    a, b = [e.cached(label) for label in ("one", "two")]
    assert post(e, "playlist_add", a)["accepted"]
    target = e.base / "playlists" / "take.mp3.stemlist"
    other = e.base / "elsewhere"
    other.mkdir()
    opened = write_list(other / "other.stemlist", [row(e.songs / "two.mp3", b["key"])])
    seen = []
    replaces = []
    real_replace = os.replace

    def replace(src, dst, *args, **kwargs):
        if Path(dst) == target:
            assert Path(src) != target
            assert Path(src).parent == target.parent
            replaces.append(json.loads(Path(src).read_bytes()))
        return real_replace(src, dst, *args, **kwargs)

    def save(suggested, start_dir):
        seen.append((suggested, Path(start_dir)))
        assert Path(start_dir).is_dir()
        assert e.c.state()["playlist"]["picking"] is True
        e.playlist()
        return str(target.with_suffix("")) if len(seen) == 1 else str(other / "copy.stemlist")

    def open_list(start_dir):
        assert Path(start_dir) == target.parent
        assert e.c.state()["playlist"]["picking"] is True
        e.playlist()
        return str(opened)

    monkeypatch.setattr(os, "replace", replace)
    e.srv.set_list_dialogs(save, open_list)
    before = e.protected()
    assert info(e) == {"name": None, "dirty": True, "last": None}
    today = date.today()
    result(e, "save", {"as": False}, name="take.mp3")
    assert seen[0][0] in {f"Song list {today}", f"Song list {date.today()}"}
    assert seen[0][1] == target.parent
    last(e, 1, "save")
    assert e.listing() == (2, [a["key"]])
    assert info(e)["dirty"] is False
    assert post(e, "playlist_add", b)["accepted"]
    assert info(e)["dirty"] is True
    result(e, "save", {"as": False}, name="take.mp3")
    assert len(seen) == 1
    last(e, 2, "save")
    expected = document([row(e.songs / f"{label}.mp3", item["key"])
                         for label, item in (("one", a), ("two", b))], "take.mp3")
    assert json.loads(target.read_bytes()) == expected == replaces[-1]
    assert len(replaces) == 2
    result(e, "open", {}, name="other")
    last(e, 3, "open")
    assert e.listing() == (5, [b["key"]])
    assert (info(e)["name"], info(e)["dirty"]) == ("other", False)
    result(e, "save", SAVE, name="copy")
    assert seen[-1] == ("other", other)
    assert e.listing() == (6, [b["key"]])
    assert e.c.state()["playlist"]["picking"] is False
    e.assert_protected(before)


@pytest.mark.parametrize("op,body,reason,mode", [
    ("save", [], "bad_request", "missing"),
    ("save", {}, "bad_request", "missing"),
    ("save", {"as": 1}, "bad_request", "missing"),
    ("open", [], "bad_request", "missing"),
    ("save", SAVE, "empty", "missing"),
    ("save", SAVE, "no_dialog", "missing"),
    ("open", {}, "no_dialog", "missing"),
    ("save", SAVE, "dialog_cancelled", "cancel"),
    ("open", {}, "dialog_cancelled", "cancel"),
    ("save", SAVE, "write_failed", "failed"),
    ("save", {"as": False}, "write_failed", "overwrite"),
    ("open", {}, "bad_file", "absent"),
    ("open", {}, "bad_file", "syntax"),
    ("open", {}, "bad_file", "version"),
    ("open", {}, "bad_file", "shape"),
    ("open", {}, "bad_file", "invalid_items"),
])
def test_refusal_keeps_list_binding_and_dirty(env, monkeypatch, op, body, reason, mode):
    e = env
    e.new_server()
    target = e.base / "bound.stemlist"
    n = 0
    if reason != "empty":
        assert post(e, "playlist_add", e.cached("bound"))["accepted"]
        if mode != "missing":
            e.srv.set_list_dialogs(lambda *_: str(target), lambda _: None)
            result(e, "save", SAVE, name="bound")
            n = 1
            assert post(e, "playlist_add", e.cached("dirty"))["accepted"]
    candidate = e.base / "candidate.stemlist"
    bad_bytes = {
        "syntax": b"{", "version": b'{"version":2,"playlists":[{"items":[]}]}',
        "shape": b'{"version":1,"playlists":{}}',
        "invalid_items": b'{"version":1,"playlists":[{"items":[{}]}]}',
    }
    if mode in bad_bytes:
        candidate.write_bytes(bad_bytes[mode])
    calls = []

    def choose(*args):
        calls.append(args)
        if mode == "cancel":
            return None
        return str(target if mode == "failed" else candidate)

    if mode != "missing":
        e.srv.set_list_dialogs(choose, choose)
    if reason == "write_failed":
        real = os.replace

        def reject(src, dst, *args, **kwargs):
            if Path(dst) == target:
                raise PermissionError("test destination is unwritable")
            return real(src, dst, *args, **kwargs)

        monkeypatch.setattr(os, "replace", reject)
    previous_bytes = target.read_bytes() if target.exists() else None
    before, protected, previous_last = unchanged(e), e.protected(), info(e)["last"]
    result(e, op, body, reason=reason)
    assert unchanged(e) == before
    assert (target.read_bytes() if target.exists() else None) == previous_bytes
    e.assert_protected(protected)
    if mode == "missing":
        assert info(e)["last"] == previous_last
    else:
        last(e, n + 1, op, reason)
    assert len(calls) == int(mode not in {"missing", "overwrite"})


def test_open_filters_and_clears_history(env, monkeypatch):
    e = env
    real_load = config.load

    def load(*args, **kwargs):
        cfg = real_load(*args, **kwargs)
        return {**cfg, "app": {**cfg["app"], "playlist_max_items": 2}}

    monkeypatch.setattr(config, "load", load)
    e.new_server()
    a, b, c = [row(e.song(label)) for label in ("a", "b", "c")]
    existing = e.cached("old")
    assert post(e, "playlist_add", existing)["accepted"]
    assert e.m.open_cached(existing["id"])["accepted"]
    assert post(e, "load_report", {"job": e.c.state()["job"], "ok": True})["accepted"]
    keys = [a["key"], b["key"]]
    history = e.srv.play_order
    history.decide(keys, a["key"], "next", "button", "shuffle")
    assert history.peek(keys, existing["key"], "prev", "shuffle")
    source = write_list(e.base / "mixed.stemlist", [None, a, {**a, "title": "duplicate"},
                                                   {**b, "path": ""}, b, c])
    before = e.protected()
    e.srv.set_list_dialogs(lambda *_: None, lambda _: str(source))
    result(e, "open", {}, name="mixed")
    assert e.listing() == (2, keys)
    assert [item["title"] for item in e.playlist()[0]["items"]] == ["a", "b"]
    status, _, raw = e.c.get("api/playlist_nav")
    assert status == 200
    assert json.loads(raw)["nav"]["shuffle"]["prev"] is False
    e.assert_protected(before)


@pytest.mark.parametrize("empty_during_dialog", [False, True])
def test_save_dialog_overlap(env, empty_during_dialog):
    e = env
    e.new_server()
    a = e.cached("seed")
    auto, batch = e.song("auto"), e.song("batch")
    assert post(e, "playlist_add", a)["accepted"]
    target = e.base / "overlap.stemlist"
    entered, release = Event(), Event()
    e.srv.set_multi_picker(lambda: [str(batch)])

    def save(*_):
        assert e.c.state()["playlist"]["picking"] is True
        e.playlist()
        entered.set()
        assert release.wait(WAIT)
        return str(target)

    e.srv.set_list_dialogs(save, lambda _: pytest.fail("busy open displayed a dialog"))
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(post, e, "playlist_save", SAVE)
        try:
            assert entered.wait(WAIT)
            before = unchanged(e)
            assert post(e, "playlist_pick", {})["reason"] == "busy"
            result(e, "open", {}, reason="busy")
            result(e, "save", SAVE, reason="busy")
            assert unchanged(e) == before
            assert info(e)["last"] is None
            if empty_during_dialog:
                assert post(e, "playlist_remove", {"key": a["key"]})["accepted"]
                expected = unchanged(e)
            else:
                e.srv.note_song(auto)
                wait_keys(e, [a["key"], row(auto)["key"]])
        finally:
            release.set()
        response = pending.result(timeout=WAIT)
    if empty_during_dialog:
        assert response["accepted"] is False
        assert response["reason"] == "empty"
        assert unchanged(e) == expected
        assert not target.exists()
        last(e, 1, "save", "empty")
    else:
        assert response == {"accepted": True, "reason": None, "name": "overlap"}
        assert json.loads(target.read_bytes()) == document(
            [row(e.songs / "seed.mp3", a["key"]), row(auto)], "overlap")
        last(e, 1, "save")


@pytest.mark.parametrize("auto_first", [False, True])
def test_open_orders_around_auto_append(env, monkeypatch, auto_first):
    e = env
    e.new_server()
    old, a, b = [row(e.song(label)) for label in ("old", "a", "b")]
    auto = e.song("auto")
    auto_key = row(auto)["key"]
    source = write_list(e.base / "replace.stemlist", [a, b])
    e.srv.note_song(old["path"])
    wait_keys(e, [old["key"]])
    in_open, close_open, in_hash, finish_hash = [Event() for _ in range(4)]
    describe = stemset.describe_source

    def fingerprint(path):
        if Path(path) == auto:
            e.c.state()
            e.playlist()
            in_hash.set()
            assert finish_hash.wait(WAIT)
        return describe(path)

    def pick(_):
        e.c.state()
        e.playlist()
        in_open.set()
        assert close_open.wait(WAIT)
        return str(source)

    monkeypatch.setattr(stemset, "describe_source", fingerprint)
    e.srv.set_list_dialogs(lambda *_: None, pick)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(post, e, "playlist_open", {"discard_keys": e.listing()[1]})
        try:
            assert in_open.wait(WAIT)
            e.srv.note_song(str(auto))
            assert in_hash.wait(WAIT)
            if auto_first:
                finish_hash.set()
                wait_keys(e, [old["key"], auto_key])
            close_open.set()
            reply = pending.result(timeout=WAIT)
            # 窓が出ている間に曲が足されたら、答えた時の並びではないので、置き換えない
            assert reply["reason"] == ("unsaved" if auto_first else None)
            if not auto_first:
                finish_hash.set()
        finally:
            close_open.set()
            finish_hash.set()
    wait_keys(e, [old["key"], auto_key] if auto_first else [a["key"], b["key"], auto_key])
    assert info(e)["dirty"] is True


def test_app_dialogs_use_filter_and_paths(env, monkeypatch):
    app = env.new_server(app=True)
    window = FakeWindow()
    app.window = window
    monkeypatch.setattr(app.wv.FileDialog, "SAVE", "save", raising=False)
    translate = main.t
    monkeypatch.setattr(main, "t", lambda key, *args, **kw:
                        "Song: list" if key == "dialog.song_list" else translate(key, *args, **kw))
    target = env.base / "playlists" / "named.stemlist"
    a = env.cached("seed")
    assert post(env, "playlist_add", a)["accepted"]
    window.dialog_result = (str(target),)
    today = date.today()
    result(env, "save", SAVE, name="named")
    result(env, "open", {}, name="named")
    assert [kind for kind, _ in window.dialog_calls] == ["save", "open"]
    save, opened = [kw for _, kw in window.dialog_calls]
    assert save["save_filename"] in {f"Song list {today}", f"Song list {date.today()}"}
    for kw in (save, opened):
        assert Path(kw["directory"]) == target.parent
        assert kw["file_types"] == ("Song  list (*.stemlist)",)


@pytest.mark.parametrize("entry", ["pick", "drop", "open", "library_open"])
def test_auto_add_from_entry(env, entry):
    e = env
    song = e.song("selected")
    first = e.cached("initial")
    selected = e.cached("selected", song=song) if entry == "library_open" else None
    if entry in {"drop", "open"}:
        app = e.new_server(app=True)
    else:
        e.new_server(picker=lambda: str(song))
    assert post(e, "playlist_add", first)["accepted"]
    # Opening cached audio creates a playback directory under stems; the
    # original separation results are in cache and must be preserved.
    protected = ("songs", "cache", "mem") if selected else ("songs", "cache", "stems", "mem")
    before = [_tree(e.base / name) for name in protected]
    if entry in {"drop", "open"}:
        assert app.select(song, entry)["accepted"]
    elif entry == "library_open":
        assert post(e, entry, {"name": selected["id"]})["accepted"]
    else:
        assert post(e, entry, {})["accepted"]
    expected = selected["key"] if selected else row(song)["key"]
    wait_keys(e, [first["key"], expected])
    assert e.playlist()[0]["items"][-1]["title"] == song.stem
    target = e.base / "auto.stemlist"
    e.srv.set_list_dialogs(lambda *_: str(target), lambda _: None)
    result(e, "save", SAVE, name="auto")
    assert json.loads(target.read_bytes())["playlists"][0]["items"][-1] == row(song, expected)
    assert [_tree(e.base / name) for name in protected] == before


def test_fingerprints_are_deferred_ordered_and_unlocked(env, monkeypatch):
    a, b, c = [env.song(label) for label in ("first", "second", "third")]
    choices = iter([str(p) for p in (a, b, c)])
    env.new_server(picker=lambda: next(choices))
    started, release = Event(), Event()
    calls = []
    describe = stemset.describe_source

    def fingerprint(path):
        calls.append(Path(path))
        env.c.state()
        env.playlist()
        if Path(path) == a:
            started.set()
            assert release.wait(WAIT)
        return describe(path)

    monkeypatch.setattr(stemset, "describe_source", fingerprint)
    try:
        assert post(env, "pick", {})["accepted"]
        assert started.wait(WAIT)
        assert post(env, "pick", {})["accepted"]
        assert post(env, "pick", {})["accepted"]
        assert calls == [a]
    finally:
        release.set()
    wait_keys(env, [row(path)["key"] for path in (a, b, c)])
    assert calls == [a, b, c]
    # 画面は版の番号が進んだ時だけ列を取り直す。番号は列に足した後に進むので、少し待つ
    deadline = monotonic() + WAIT
    while env.listing()[0] != 3:
        assert monotonic() < deadline, env.listing()
        Event().wait(0.01)


@pytest.mark.parametrize("case", ["duplicate", "unreadable", "full", "rejected"])
def test_auto_skip_without_losing_later_song(env, monkeypatch, case):
    e = env
    a, b, rejected, fence = [e.song(label) for label in ("a", "b", "skip", "fence")]
    choices = iter([str(a), str(b), str(a if case == "duplicate" else rejected), str(fence)])
    if case == "full":
        # 既定の列の上限は設定の値（200）なので、この場合だけ 3 にする
        real_load = config.load

        def load(*args, **kwargs):
            cfg = real_load(*args, **kwargs)
            return {**cfg, "app": {**cfg["app"], "playlist_max_items": 3}}

        monkeypatch.setattr(config, "load", load)
    e.new_server(picker=lambda: next(choices))
    ka, kb, kf = [row(path)["key"] for path in (a, b, fence)]
    events = []
    log = e.m.log.write
    describe = stemset.describe_source

    def trace(event, **fields):
        events.append((event, fields))
        log(event, **fields)

    def fingerprint(path):
        if case == "unreadable" and Path(path) == rejected:
            raise PermissionError("fingerprint unavailable")
        return describe(path)

    monkeypatch.setattr(e.m.log, "write", trace)
    monkeypatch.setattr(stemset, "describe_source", fingerprint)
    if case == "rejected":
        select = e.m.select

        def reject(path):
            if Path(path) == rejected:
                return {"accepted": False, "reason": "state"}
            return select(path)

        monkeypatch.setattr(e.m, "select", reject)
    assert post(e, "pick", {})["accepted"]
    assert post(e, "pick", {})["accepted"]
    wait_keys(e, [ka, kb])
    if case == "full":
        e.srv.note_song(fence)
        wait_keys(e, [ka, kb, kf])
    assert post(e, "pick", {})["accepted"] is (case != "rejected")
    if case == "full":
        deadline = monotonic() + WAIT
        while not any(event == "playlist_auto_add_skipped" for event, _ in events):
            assert monotonic() < deadline
            Event().wait(0.01)
        assert e.listing()[1] == [ka, kb, kf]
        assert post(e, "playlist_remove", {"key": kf})["accepted"]
    assert post(e, "pick", {})["accepted"]
    wait_keys(e, [ka, kb, kf])
    skips = [fields for event, fields in events if event == "playlist_auto_add_skipped"]
    assert len(skips) == int(case in {"unreadable", "full"})
    assert all(isinstance(fields["reason"], str) and fields["reason"] for fields in skips)


@pytest.mark.parametrize("entry", ["playlist_select", "playlist_go", "reselect", "restore", "stopped"])
def test_entries_that_do_not_auto_add(env, monkeypatch, entry):
    e = env
    a, b, fence = [e.song(label) for label in ("a", "b", "fence")]
    ka, kb, kf = [row(path)["key"] for path in (a, b, fence)]
    calls = []
    describe = stemset.describe_source

    def fingerprint(path):
        calls.append(Path(path))
        return describe(path)

    if entry == "restore":
        _make_cache(e.m.stems_root, a, "restore", name="job7")
        app = e.new_server(app=True, restore_path=str(e.m.stems_root / "job7"))
        assert app.apply_restore() is True
        assert e.c.state()["state"] == "D"
    else:
        e.new_server()
    if entry in {"playlist_select", "playlist_go"}:
        e.srv.note_song(a)
        e.srv.note_song(b)
        wait_keys(e, [ka, kb])
        if entry == "playlist_go":
            assert post(e, "playlist_select", {"key": ka})["accepted"]
            assert post(e, "load_report", {"job": e.c.state()["job"], "ok": True})["accepted"]
        monkeypatch.setattr(stemset, "describe_source", fingerprint)
        if entry == "playlist_select":
            assert post(e, entry, {"key": ka})["accepted"]
            removed = ka
        else:
            assert post(e, entry, {"job": e.c.state()["job"], "dir": "next",
                                   "from": "button", "mode": "all"})["accepted"]
            removed = kb
        assert post(e, "playlist_remove", {"key": removed})["accepted"]
        remaining = [kb if removed == ka else ka]
    else:
        remaining = []
        if entry == "reselect":
            assert e.m.open_original(a)["accepted"]
            job = e.c.state()["job"]
            assert e.m.report_load(job, True)
            assert post(e, "reselect", {"job": job})["accepted"]
        if entry == "stopped":
            srv = e.srv
            srv.stop()
            monkeypatch.setattr(stemset, "describe_source", fingerprint)
            srv.note_song(str(a))
            # Starting HTTP again permits observing the same session through GET.
            srv.start()
    e.srv.note_song(fence)
    wait_keys(e, [*remaining, kf])
    if entry in {"playlist_select", "playlist_go", "stopped"}:
        assert calls == [fence]
