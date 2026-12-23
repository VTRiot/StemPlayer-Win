"""Acceptance tests for playlist selection without opening a real window."""
import json
import re

import pytest

from app import main
from test_main import FakeWindow, FakeWv, _app, kit


@pytest.mark.parametrize("directory", [False, True])
def test_pick_many_uses_single_picker_options_and_preserves_order(
    kit, tmp_path, monkeypatch, directory
):
    app, manager = _app(kit, tmp_path)
    start = str(tmp_path) if directory else None
    monkeypatch.setattr(app, "song_start_dir", lambda: start)
    translation_keys = []

    def translate(key):
        translation_keys.append(key)
        return "Songs: MP3!"

    monkeypatch.setattr(main, "t", translate)
    paths = [tmp_path / "z-private.mp3", tmp_path / "a-private.wav"]
    app.window.dialog_result = tuple(paths)
    assert app.pick_mp3() == str(paths[0])
    kind, single = app.window.dialog_calls.pop()
    assert kind == "open"
    assert single["allow_multiple"] is False
    assert single["file_types"] == ("Songs  MP3 (*.mp3;*.m4a;*.wav)",)
    assert single.get("directory") == start

    first_log = len(manager.log.entries)
    assert app.pick_many() == list(map(str, paths))
    assert app.window.dialog_calls == [(kind, {**single, "allow_multiple": True})]
    assert translation_keys == ["dialog.pick_song", "dialog.pick_song"]
    entries = manager.log.entries[first_log:]
    assert len(entries) == 1
    assert any(
        (type(value) is int and value == len(paths))
        or (isinstance(value, str) and re.search(rf"(?<!\d){len(paths)}(?!\d)", value))
        for value in entries[0].values()
    )
    log = json.dumps(entries, ensure_ascii=False)
    for path in paths:
        assert path.name not in log
    assert str(tmp_path) not in log
    assert json.dumps(str(tmp_path))[1:-1] not in log
    assert tmp_path.as_posix() not in log


@pytest.mark.parametrize("result", [None, (), []], ids=["none", "empty-tuple", "empty-list"])
def test_pick_many_cancel_returns_empty_list(kit, tmp_path, result):
    app, _ = _app(kit, tmp_path)
    app.window.dialog_result = result
    assert app.pick_many() == []
    assert len(app.window.dialog_calls) == 1


def test_pick_many_without_window_returns_empty_list(kit, tmp_path):
    app, _ = _app(kit, tmp_path)
    app.window = None
    assert app.pick_many() == []


def test_app_registers_pick_many_using_existing_server_factory_signature(kit):
    manager = kit.manager()
    registrations = []
    folder_registrations = []
    factory_calls = []

    class Server:
        def set_saver(self, saver):
            pass

        def set_multi_picker(self, picker):
            registrations.append(picker)

        def set_folder_picker(self, picker):
            folder_registrations.append(picker)

        def set_list_dialogs(self, save, open):  # noqa: A002  一覧のファイルの窓（ここでは見ない）
            pass

    def server_factory(manager, *, picker):
        factory_calls.append((manager, picker))
        return Server()

    app = main.App(manager, FakeWv([]), server_factory=server_factory)
    assert factory_calls == [(manager, app.pick_mp3)]
    assert registrations == [app.pick_many]
    assert folder_registrations == [app.pick_folder]
