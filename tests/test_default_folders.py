"""既定のフォルダ（app/settings.py と、それを使う 2 つの窓の始めの場所）の試験。窓も本物の分離も出さない。

見る物:
- 設定のファイルの読み方: 無い・壊れた・辞書でない・BOM 付き・項目が欠けた・文字列でない・相対パス・フォルダが無い・日本語と空白のパス・読むたびに取り直す事
- 曲を選ぶ窓へ渡す始めの場所の順: 設定の曲のフォルダ → ミュージックのフォルダ → 渡さない
- 保存の窓の始めの場所の順: 設定の書き出し先（在るとき）→ 前に書き出した場所 → 曲の場所。設定が無いときは今までと同じ
見ていない物: OS の本物の窓での表示（実機の項目）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from app import exporter, main, settings
from app.exporter import ExportManager
from app.features import FeatureGate
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import config
import mixdown_support as ms
from test_exporter import JOB, Ready
from test_main import FakeWindow, FakeWv
from test_server_export import _SaveWindow, _Wv


def _write(path: Path, data, *, bom: bool = False) -> Path:
    text = data if isinstance(data, str) else json.dumps(data, ensure_ascii=False)
    path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + text.encode("utf-8"))
    return path


# ---------------------------------------------------------------------- 設定のファイルの読み方
def test_no_file_means_not_decided(tmp_path):
    missing = tmp_path / "settings.json"
    assert settings.music_dir(missing) is None and settings.export_dir(missing) is None


@pytest.mark.parametrize("text", ["", "{", "not json", "[1, 2]", "null", '"text"', "12", '{"music_dir": '])
def test_broken_or_non_object_file_means_not_decided(tmp_path, text):
    f = _write(tmp_path / "settings.json", text)
    assert settings.music_dir(f) is None and settings.export_dir(f) is None


def test_invalid_bytes_mean_not_decided(tmp_path):
    f = tmp_path / "settings.json"
    f.write_bytes(b"\xff\xfe\x00\x80 not utf-8")
    assert settings.music_dir(f) is None and settings.export_dir(f) is None


def test_folder_given_as_the_file_means_not_decided(tmp_path):
    assert settings.music_dir(tmp_path) is None   # ファイルでなくフォルダを指しても、例外を出さない


def test_both_values_are_read(tmp_path):
    songs, outs = tmp_path / "songs", tmp_path / "out"
    songs.mkdir()
    outs.mkdir()
    f = _write(tmp_path / "settings.json", {"music_dir": str(songs), "export_dir": str(outs)})
    assert settings.music_dir(f) == str(songs) and settings.export_dir(f) == str(outs)


def test_utf8_bom_is_accepted(tmp_path):
    songs = tmp_path / "songs"
    songs.mkdir()
    f = _write(tmp_path / "settings.json", {"music_dir": str(songs)}, bom=True)
    assert settings.music_dir(f) == str(songs)


def test_missing_key_is_not_decided_but_the_other_still_works(tmp_path):
    outs = tmp_path / "out"
    outs.mkdir()
    f = _write(tmp_path / "settings.json", {"export_dir": str(outs)})
    assert settings.music_dir(f) is None and settings.export_dir(f) == str(outs)


@pytest.mark.parametrize("value", [None, 5, True, [], {}, "", "   ", "relative\\folder", "folder"])
def test_value_that_is_not_an_absolute_path_string_is_not_decided(tmp_path, value):
    f = _write(tmp_path / "settings.json", {"music_dir": value, "export_dir": value})
    assert settings.music_dir(f) is None and settings.export_dir(f) is None


def test_folder_that_is_gone_or_is_a_file_is_not_decided(tmp_path):
    a_file = tmp_path / "file.txt"
    a_file.write_text("x")
    f = _write(tmp_path / "settings.json", {"music_dir": str(tmp_path / "gone"), "export_dir": str(a_file)})
    assert settings.music_dir(f) is None and settings.export_dir(f) is None


def test_japanese_and_spaced_paths_round_trip(tmp_path):
    songs = tmp_path / "私の 曲 フォルダ"
    songs.mkdir()
    f = _write(tmp_path / "settings.json", {"music_dir": str(songs)})
    assert settings.music_dir(f) == str(songs)


def test_values_are_read_again_every_time(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    f = _write(tmp_path / "settings.json", {"music_dir": str(a)})
    assert settings.music_dir(f) == str(a)
    _write(f, {"music_dir": str(b)})
    assert settings.music_dir(f) == str(b)
    a_gone = tmp_path / "b"
    a_gone.rmdir()
    assert settings.music_dir(f) is None   # 後からフォルダが消えても、次の読みで気付く


def test_settings_file_lives_directly_under_the_write_root(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    assert settings.settings_path() == tmp_path / "settings.json"


# ---------------------------------------------------------------------- 曲を選ぶ窓の始めの場所の順
def test_user_music_dir_only_when_the_folder_exists(tmp_path):
    assert settings.user_music_dir(tmp_path) is None
    (tmp_path / "Music").mkdir()
    assert settings.user_music_dir(tmp_path) == str(tmp_path / "Music")


def test_song_start_dir_order(tmp_path):
    home = tmp_path / "home"
    (home / "Music").mkdir(parents=True)
    songs = tmp_path / "songs"
    songs.mkdir()
    f = tmp_path / "settings.json"
    assert settings.song_start_dir(f, home) == str(home / "Music")          # 設定が無い → ミュージック
    _write(f, {"music_dir": str(songs)})
    assert settings.song_start_dir(f, home) == str(songs)                   # 設定が在る → 設定
    _write(f, {"music_dir": str(tmp_path / "gone")})
    assert settings.song_start_dir(f, home) == str(home / "Music")          # 設定のフォルダが消えた → ミュージック
    assert settings.song_start_dir(f, tmp_path / "no_home") is None         # どちらも無い → 渡さない


def _app(kit, **kw):  # noqa: ANN001, ANN202, F811
    app = main.App(kit.manager(), FakeWv([]), **kw)
    app.window = FakeWindow()
    return app


def test_pick_mp3_passes_the_start_folder(kit, tmp_path):  # noqa: F811
    app = _app(kit, song_start_dir=lambda: str(tmp_path))
    app.pick_mp3()
    kind, kw = app.window.dialog_calls[0]
    assert kind == "open" and kw["directory"] == str(tmp_path) and kw["allow_multiple"] is False


def test_pick_mp3_without_a_start_folder_does_not_pass_one(kit):  # noqa: F811
    app = _app(kit, song_start_dir=lambda: None)
    app.pick_mp3()
    assert "directory" not in app.window.dialog_calls[0][1]


def test_pick_mp3_default_reads_the_settings_file_each_time(kit, tmp_path, monkeypatch):  # noqa: F811
    """既定の口（設定のファイル）で、書き出しの後でも、設定の曲のフォルダから始まる。書き換えた物は、次の窓から効く。"""
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    monkeypatch.setattr(settings, "user_music_dir", lambda home=None: None)
    app = _app(kit)
    _write(tmp_path / "settings.json", {"music_dir": str(a), "export_dir": str(b)})
    app.pick_mp3()
    assert app.window.dialog_calls[0][1]["directory"] == str(a)    # 書き出し先ではなく、曲のフォルダ
    _write(tmp_path / "settings.json", {"music_dir": str(b)})
    app.pick_mp3()
    assert app.window.dialog_calls[1][1]["directory"] == str(b)
    (tmp_path / "settings.json").unlink()
    app.pick_mp3()
    assert "directory" not in app.window.dialog_calls[2][1]        # 設定も、ミュージックも無い → 今までどおり


# ---------------------------------------------------------------------- 保存の窓の始めの場所の順
def _exporter(r: Ready, seen: list, export_dir) -> ExportManager:  # noqa: ANN001
    em = ExportManager(r.m, FeatureGate(), config=ms.export_cfg(), export_dir=export_dir)
    em.set_saver(lambda name, fmt, start_dir: seen.append(start_dir) or str(r.dest_dir / f"out.{fmt}"))
    return em


def test_save_dialog_starts_at_the_configured_folder(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    outs = tmp_path / "configured"
    outs.mkdir()
    seen: list = []
    em = _exporter(r, seen, lambda: str(outs))
    assert em.pick(JOB, "wav") == (True, None)
    assert seen == [str(outs)]
    assert em.pick(JOB, "wav") == (True, None)       # 前に書き出した場所（saved）が在っても、設定が先
    assert seen == [str(outs), str(outs)]


def test_save_dialog_without_a_configured_folder_is_as_before(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    seen: list = []
    em = _exporter(r, seen, lambda: None)
    em.pick(JOB, "wav")
    em.pick(JOB, "wav")
    assert seen == [str(tmp_path), str(r.dest_dir)]   # 1 回目は曲の場所・2 回目は前に書き出した場所
    seen2: list = []
    em2 = _exporter(r, seen2, None)                   # 口そのものが無い
    em2.pick(JOB, "wav")
    assert seen2 == [str(tmp_path)]


def test_save_dialog_ignores_a_configured_folder_that_is_gone(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    seen: list = []
    em = _exporter(r, seen, lambda: str(tmp_path / "gone"))
    em.pick(JOB, "wav")
    em.pick(JOB, "wav")
    assert seen == [str(tmp_path), str(r.dest_dir)]   # 曲の場所 → 前に書き出した場所（今までと同じ）


@pytest.mark.parametrize("bad", [5, "", None, ["x"]])
def test_save_dialog_ignores_a_bad_value_from_the_source(kit, tmp_path, bad):  # noqa: F811
    r = Ready(kit, tmp_path)
    seen: list = []
    em = _exporter(r, seen, lambda: bad)
    assert em.pick(JOB, "wav") == (True, None) and seen == [str(tmp_path)]


def test_save_dialog_survives_a_source_that_raises(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    seen: list = []

    def boom():  # noqa: ANN202
        raise RuntimeError("settings source failed")

    em = _exporter(r, seen, boom)
    assert em.pick(JOB, "wav") == (True, None) and seen == [str(tmp_path)]   # 窓は今までどおり開く（pick_failed にしない）


def test_configured_folder_does_not_change_the_destination_guards(kit, tmp_path):  # noqa: F811
    """設定の書き出し先が始めの場所になっても、選ばれた保存先の守り（元の曲と同じ・管理するフォルダの中）は同じ。"""
    r = Ready(kit, tmp_path)
    seen: list = []
    em = ExportManager(r.m, FeatureGate(), config=ms.export_cfg(), export_dir=lambda: str(tmp_path))
    em.set_saver(lambda name, fmt, start_dir: seen.append(start_dir) or str(r.out / f"out.{fmt}"))   # 結果のフォルダの中を選んだ
    assert em.pick(JOB, "wav") == (False, exporter.REASON_DEST_IN_MANAGED_DIR)


def test_app_save_dialog_default_reads_the_settings_file(kit, tmp_path, monkeypatch):  # noqa: F811
    """既定の口（設定のファイル）が、窓の側の保存の窓まで届く。"""
    r = Ready(kit, tmp_path)
    outs = tmp_path / "configured"
    outs.mkdir()
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    _write(tmp_path / "settings.json", {"export_dir": str(outs)})
    app = main.App(r.m, _Wv)
    app.window = _SaveWindow((str(r.dest_dir / "picked.wav"),))
    assert app.server.export.pick(JOB, "wav") == (True, None)
    assert app.window.calls[0][1]["directory"] == str(outs)
    (tmp_path / "settings.json").unlink()
    app.window = _SaveWindow((str(r.dest_dir / "picked2.wav"),))
    assert app.server.export.pick(JOB, "wav") == (True, None)
    assert app.window.calls[0][1]["directory"] == str(r.dest_dir)   # 設定が消えた → 前に書き出した場所
