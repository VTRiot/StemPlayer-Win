"""出来たファイルのフォルダを開く入口（`ExportManager.reveal`）の試験。窓もエクスプローラーも出さない（起こす道具は偽物に差し替える）。

決まり: 開く相手は書き出しの管理が覚えている「出来たファイルのパス」だけ（画面からパスは受け取らない）・口が閉じていれば断る・
出来た回が無い／番号が違う／ファイルがもう無い時は開かずに断る・起こす時はシェルを通さず、引数の配列で起こす。
"""
from __future__ import annotations

import inspect
import os
import subprocess

from app import exporter, features
from app.exporter import ExportManager
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from test_exporter import CLOSED, JOB, Ready, make, mix_obj, ready_to_start, wait_status


class FakeReveal:
    """起こす道具の偽物。呼ばれた時のパスを控える（本物のエクスプローラーは起こさない）。"""

    def __init__(self, error: Exception | None = None) -> None:
        self.calls: list[str] = []
        self.error = error

    def __call__(self, path: str) -> None:
        self.calls.append(path)
        if self.error is not None:
            raise self.error


def _done(kit, tmp_path, reveal):  # noqa: ANN001, ANN201
    r, em = ready_to_start(kit, tmp_path, reveal=reveal)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    snap = wait_status(em, exporter.STATUS_DONE, exporter.STATUS_FAILED)
    assert snap["status"] == exporter.STATUS_DONE, snap
    return r, em, snap["result"]["path"]


def test_reveal_opens_only_the_remembered_path(kit, tmp_path):  # noqa: F811
    fake = FakeReveal()
    r, em, path = _done(kit, tmp_path, fake)
    assert em.reveal(JOB) == (True, None)
    assert fake.calls == [path] and path == str(r.dest_dir / "out.wav")
    assert any(e["event"] == "export_reveal" and e["name"] == "out.wav" for e in r.m.log.entries)


def test_reveal_takes_no_path_from_the_caller(kit, tmp_path):  # noqa: F811
    """入口の引数は曲の番号だけ。画面から文字を渡してパスを指させる口は無い。"""
    assert list(inspect.signature(ExportManager.reveal).parameters) == ["self", "job"]


def test_reveal_refuses_when_nothing_was_exported(kit, tmp_path):  # noqa: F811
    fake = FakeReveal()
    r, em = ready_to_start(kit, tmp_path, reveal=fake)   # 保存先は選んだが、書き出していない（idle）
    assert em.reveal(JOB) == (False, exporter.REASON_NO_RESULT)
    assert fake.calls == []


def test_reveal_refuses_a_different_job_and_bad_values(kit, tmp_path):  # noqa: F811
    fake = FakeReveal()
    r, em, _ = _done(kit, tmp_path, fake)
    assert em.reveal(JOB + 1) == (False, exporter.REASON_JOB_MISMATCH)
    for bad in ("1", None, True, 1.0, [1], {"job": 1}):
        assert em.reveal(bad) == (False, exporter.REASON_BAD_REQUEST), bad
    assert fake.calls == []


def test_reveal_refuses_when_the_gate_is_closed(kit, tmp_path):  # noqa: F811
    fake = FakeReveal()
    r = Ready(kit, tmp_path)
    em = make(r, gate=CLOSED, reveal=fake)
    assert em.reveal(JOB) == (False, features.REASON_LOCKED)
    assert em.reveal("x") == (False, features.REASON_LOCKED)   # 値が壊れていても、口が先
    assert fake.calls == []


def test_reveal_refuses_when_the_file_is_gone(kit, tmp_path):  # noqa: F811
    fake = FakeReveal()
    r, em, path = _done(kit, tmp_path, fake)
    os.remove(path)
    assert em.reveal(JOB) == (False, exporter.REASON_FILE_MISSING)
    assert fake.calls == []


def test_reveal_reports_a_launch_failure_as_a_name(kit, tmp_path):  # noqa: F811
    fake = FakeReveal(error=OSError("no explorer"))
    r, em, _ = _done(kit, tmp_path, fake)
    assert em.reveal(JOB) == (False, exporter.REASON_OPEN_FAILED)
    assert len(fake.calls) == 1
    assert any(e["event"] == "export_reveal_error" for e in r.m.log.entries)


def test_reveal_refuses_after_the_song_is_released(kit, tmp_path):  # noqa: F811
    fake = FakeReveal()
    r, em, _ = _done(kit, tmp_path, fake)
    em.release(JOB)
    assert em.reveal(JOB) == (False, exporter.REASON_NO_RESULT)
    assert fake.calls == []


def test_reveal_refuses_after_the_window_closes(kit, tmp_path):  # noqa: F811
    fake = FakeReveal()
    r, em, _ = _done(kit, tmp_path, fake)
    em.stop()
    assert em.reveal(JOB) == (False, exporter.REASON_NO_RESULT)
    assert fake.calls == []


def test_default_launcher_quotes_only_the_path_and_uses_no_shell(monkeypatch, tmp_path):
    """既定の起こし方: シェルを通さない 1 本の命令の行。`"explorer.exe" /select,"<パス>"` の形で、引用符で囲むのはパスだけ
    （`/select,` ごと囲むと、エクスプローラーは既定のフォルダを開く）。本物は起こさない。"""
    seen: dict = {}

    def fake_popen(args, **kw):  # noqa: ANN001, ANN003, ANN202
        seen["args"], seen["kw"] = args, kw
        return object()

    monkeypatch.setattr(exporter.subprocess, "Popen", fake_popen)
    target = str(tmp_path / "a b" / "song, one.mp3")
    exporter._launch_explorer(target)
    line = seen["args"]
    assert isinstance(line, str)
    assert line.lower().startswith('"') and 'explorer.exe" /select,"' in line.lower()
    assert line.endswith('/select,"' + os.path.normpath(target) + '"')
    assert not seen["kw"].get("shell")
    assert seen["kw"]["stdin"] == subprocess.DEVNULL


def test_default_launcher_lets_a_launch_error_through(monkeypatch):
    def boom(args, **kw):  # noqa: ANN001, ANN003, ANN202
        raise FileNotFoundError("explorer")

    monkeypatch.setattr(exporter.subprocess, "Popen", boom)
    try:
        exporter._launch_explorer("C:\\x\\y.mp3")
    except OSError:
        return
    raise AssertionError("起こせない時は OSError（入口が open_failed にする）")
