"""Phase 040 acceptance over tokenized loopback HTTP and fake native dialogs."""
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import support
from app import main, settings
from app.server import AppServer
from jobs_support import kit  # noqa: F401
from stemcore import config
from test_exporter import JOB, Ready
from test_server import Client
from test_server_export import _SaveWindow, post


def directory(path=None, found=False):
    return {"path": str(path) if path is not None else None, "found": found}


EMPTY = {"music_dir": directory(), "export_dir": directory()}


@pytest.fixture
def file(tmp_path, monkeypatch):
    path = tmp_path / "settings.json"
    music = tmp_path / "Music"
    music.mkdir()
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(settings, "settings_path", lambda: path)
    monkeypatch.setattr(settings, "user_music_dir", lambda home=None: str(music))
    return path


@pytest.fixture
def listen(file, kit):
    servers = []

    def start(server=None):
        if server is None:
            server = AppServer(kit.manager(cache_root=file.parent / "cache"))
        server.start()
        servers.append(server)
        return Client(server)

    yield start
    for server in reversed(servers):
        server.stop()


def read(client):
    status, _, body = client.get("api/settings")
    assert status == 200, "GET api/settings"
    return json.loads(body)


def pick(client, key, **extra):
    return post(client, "settings_pick", {"key": key, **extra})[1]


def reply(current, reason=None):
    return {"accepted": reason is None, "reason": reason, "settings": current}


@pytest.mark.parametrize("content", [None, b"{", b"[]", b"\xff", b'{"music_dir":7,"export_dir":"relative"}'])
def test_h1_unusable_settings(file, listen, content):
    if content is not None:
        file.write_bytes(content)
    assert read(listen()) == EMPTY


def test_h1_existing_and_disappeared_paths(file, listen):
    music = file.parent / "Music"
    gone = file.parent / "gone"
    file.write_text(json.dumps({"music_dir": str(music), "export_dir": str(gone)}), encoding="utf-8")
    assert read(listen()) == {"music_dir": directory(music, True), "export_dir": directory(gone)}


def test_h1_unreadable_settings(file, listen):
    file.mkdir()
    assert read(listen()) == EMPTY


@pytest.mark.parametrize("raw", [b"{", b"[]", b"{}", b'{"key":"other"}', b'{"key":42}'])
def test_h2_bad_request(file, listen, raw):
    client = listen()
    calls = []
    client.srv.set_folder_picker(calls.append)
    assert post(client, "settings_pick", raw=raw)[1] == reply(EMPTY, "bad_request")
    assert calls == [] and not file.exists()


def test_h2_request_path_cannot_choose_folder(file, listen):
    client = listen()
    chosen = file.parent / "曲 & 保存"
    chosen.mkdir()
    client.srv.set_folder_picker(lambda start: str(chosen))
    result = pick(client, "music_dir", path=str(file.parent / "Music"))
    if result["accepted"]:
        expected = dict(EMPTY, music_dir=directory(chosen, True))
        assert result == reply(expected)
        assert read(client) == expected
    else:
        assert result == reply(EMPTY, "bad_request")
        assert not file.exists()


def test_h2_second_pick_is_busy(file, listen):
    client = listen()
    entered, release = threading.Event(), threading.Event()
    calls = []
    timeout = support.tcfg()["server_http_timeout_sec"]

    def choose(start):
        calls.append(start)
        entered.set()
        assert release.wait(timeout * 3), "first picker was not released"
        return str(file.parent / "Music")

    client.srv.set_folder_picker(choose)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(pick, client, "music_dir")
        try:
            assert entered.wait(timeout), "first picker did not open"
            assert pick(client, "export_dir") == reply(EMPTY, "busy")
        finally:
            release.set()
        assert first.result(timeout=timeout) == reply(dict(EMPTY, music_dir=directory(file.parent / "Music", True)))
    assert calls == [str(file.parent / "Music")]


@pytest.mark.parametrize("reason", ["dialog_cancelled", "pick_failed", "write_failed"])
def test_h2_h4_failures_keep_previous_settings(file, listen, monkeypatch, reason):
    chosen = file.parent / "new"
    chosen.mkdir()
    old = file.parent / "Music"
    original = json.dumps({"music_dir": str(old), "extra": [42]}).encode()
    file.write_bytes(original)
    client = listen()
    calls = []

    def fail(*args):
        raise OSError("injected failure")

    def choose(start):
        calls.append(start)
        if reason == "pick_failed":
            fail()
        return None if reason == "dialog_cancelled" else str(chosen)

    client.srv.set_folder_picker(choose)
    if reason == "write_failed":
        monkeypatch.setattr(os, "replace", fail)
    before = set(file.parent.iterdir())
    assert pick(client, "music_dir") == reply(dict(EMPTY, music_dir=directory(old, True)), reason)
    assert calls == [str(old)]
    assert file.read_bytes() == original
    assert set(file.parent.iterdir()) == before


@pytest.mark.parametrize("root_name", ["stems_root", "cache_root"])
@pytest.mark.parametrize("nested", [False, True])
def test_h3_managed_folder_only_rejected_for_export(file, listen, kit, root_name, nested):
    manager = kit.manager(cache_root=file.parent / "cache")
    root = getattr(manager, root_name)
    chosen = root / "child" if nested else root
    chosen.mkdir(parents=True, exist_ok=True)
    client = listen(AppServer(manager))
    client.srv.set_folder_picker(lambda start: str(chosen))
    assert pick(client, "export_dir") == reply(EMPTY, "in_managed_dir")
    assert not file.exists()
    assert pick(client, "music_dir") == reply(dict(EMPTY, music_dir=directory(chosen, True)))


def test_h4_missing_configured_folder_starts_in_music(file, listen):
    gone = file.parent / "gone"
    file.write_text(json.dumps({"export_dir": str(gone)}), encoding="utf-8")
    client = listen()
    calls = []
    client.srv.set_folder_picker(calls.append)
    assert pick(client, "export_dir") == reply(dict(EMPTY, export_dir=directory(gone)), "dialog_cancelled")
    assert calls == [str(file.parent / "Music")]


@pytest.mark.parametrize("broken", [False, True])
def test_h5_utf8_save_and_preserve_other_keys(file, broken):
    old = {"extra": {"name": "未知"}, "export_dir": str(file.parent / "Music")}
    file.write_text("{" if broken else json.dumps(old), encoding="utf-8")
    value = str(file.parent / "新しい 曲 & 保存")
    assert settings.save_dir("music_dir", value, path=file) is None
    data = file.read_bytes()
    assert not data.startswith(b"\xef\xbb\xbf")
    assert "新しい 曲 & 保存".encode() in data
    assert json.loads(data) == dict({} if broken else old, music_dir=value)


def test_h5_replace_failure_keeps_bytes_and_removes_temporary_file(file, monkeypatch):
    original = b'{ "extra": true }\n'
    file.write_bytes(original)
    seen = []

    def fail(source, destination):
        source, destination = Path(source), Path(destination)
        assert source != destination == file
        assert source.parent == file.parent
        assert json.loads(source.read_bytes())["extra"] is True
        seen.append(source)
        raise OSError("injected replace failure")

    monkeypatch.setattr(os, "replace", fail)
    with pytest.raises(OSError):
        settings.save_dir("music_dir", str(file.parent / "Music"))
    assert len(seen) == 1 and not seen[0].exists()
    assert file.read_bytes() == original


class FakeWebview:
    class FileDialog:
        OPEN = "open"
        SAVE = "save"
        FOLDER = "folder"


def test_h4_h6_settings_http_to_next_dialogs_and_restart(file, listen, kit):
    ready = Ready(kit, file.parent)
    app = main.App(ready.m, FakeWebview)
    client = listen(app.server)
    assert read(client) == EMPTY
    expected = dict(EMPTY)
    music, exports = (file.parent / name for name in ("曲 & 選ぶ", "書き出し & 保存"))
    for key, chosen in [("music_dir", music), ("export_dir", exports)]:
        chosen.mkdir()
        app.window = _SaveWindow((str(chosen),))
        expected[key] = directory(chosen, True)
        assert pick(client, key) == reply(expected)
        assert [(kind, kw["directory"]) for kind, kw in app.window.calls] == [
            ("folder", str(file.parent / "Music"))
        ]
        app.window = _SaveWindow(None)
        assert pick(client, key) == reply(expected, "dialog_cancelled")
        assert [(kind, kw["directory"]) for kind, kw in app.window.calls] == [("folder", str(chosen))]

    def check_dialogs(app, client):
        app.window = _SaveWindow((str(ready.dest_dir / "song.wav"),))
        assert post(client, "export_pick", {"job": JOB, "format": "wav"})[1]["accepted"]
        app.window.result = None
        post(client, "pick", {})
        assert [(kind, kw["directory"]) for kind, kw in app.window.calls] == [
            ("save", str(exports)), ("open", str(music))
        ]

    check_dialogs(app, client)
    app.server.stop()
    restart_root = file.parent / "restart"
    restart_root.mkdir()
    restarted = main.App(Ready(kit, restart_root).m, FakeWebview)
    next_client = listen(restarted.server)
    assert read(next_client) == expected
    check_dialogs(restarted, next_client)


def test_h6_selftest_serving_does_not_use_folder_defaults(file, kit, listen, monkeypatch):
    calls = []

    def unexpected(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError("normal folder settings used in selftest")

    monkeypatch.setattr(settings, "settings_path", unexpected)
    monkeypatch.setattr(settings, "user_music_dir", unexpected)
    bench = object()  # The index route needs only the selftest mode flag.
    app = main.App(
        kit.manager(), FakeWebview,
        server_factory=lambda manager, picker: AppServer(manager, picker=picker, selftest=bench),
    )
    client = listen(app.server)
    assert client.get("app/selftest.html")[0] == 200
    assert calls == [] and not file.exists()


def test_k3_silent_install_preserves_existing_settings():
    source = (config.REPO_ROOT / "installer" / "StemPlayer.iss").read_text(encoding="utf-8-sig")
    writer = source.lower().split("procedure writesettings;", 1)[1].split("\nend;", 1)[0]
    guard = "if wizardsilent and fileexists(settingsfile) then"
    assert guard in writer
    guarded = writer.split(guard, 1)[1].lstrip()
    assert guarded.startswith("exit;")
    assert "savestringstoutf8filewithoutbom(" in guarded


@pytest.mark.parametrize("when", ["before", "while_choosing"])
def test_h2_closing_window_does_not_save(file, listen, when):
    """レビュー 2/3 の H2: 窓が閉じ始めたら、後始末を待たずに、設定の保存をやめる。"""
    client = listen()
    calls = []

    def choose(start):
        calls.append(start)
        client.srv.begin_close()
        return str(file.parent / "Music")

    client.srv.set_folder_picker(choose)
    if when == "before":
        client.srv.begin_close()
    assert pick(client, "music_dir") == reply(EMPTY, "closing")
    assert len(calls) == (0 if when == "before" else 1)
    assert not file.exists()


def test_h2_native_closing_event_reaches_the_server(kit, listen, file):
    from webview.event import Event

    class Events:
        def __init__(self):
            self.loaded, self.closing = Event(self), Event(self, True)

    class Window:
        def __init__(self):
            self.events = Events()

    app = main.App(kit.manager(), FakeWebview)
    client = listen(app.server)
    window = Window()
    app.set_window(window)
    window.events.closing.set()
    assert pick(client, "music_dir") == reply(EMPTY, "closing")
