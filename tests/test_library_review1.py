"""P2-6a の、壊れた結果・差し替わったフォルダ・一覧の返事の試験。窓も ffmpeg も分離も起こさない（作り物の小さい WAV と一時フォルダ）。

- 元の曲のパスが無い結果は「壊れた結果」（一覧で開けると見せて、開く口が断る食い違いを無くす）
- 元の曲のパスに、OS が受けない字（NUL）が入った結果が 1 つ在っても、一覧の全部が落ちない
- meta.json がリンクの結果は、読まずに「知らない物」として断る（消す道・一覧・開く口が共有する読み方）
- 消している途中で、結果のフォルダが別の場所を指す物に差し替わったら、そこで止まる（差し替わった先のファイルを消さない）
- 途中で止まった時の「消せた数」が、配信口の返事に載る
- 曲名を読む係が、一覧を作っている間に終わっても、「曲名がこの後に替わりうる」を落とさない
"""
from __future__ import annotations

import json
import os
import threading
import types
from pathlib import Path

import pytest

from app import library, server
from stemcore.stemset import META_NAME
from tests.test_library import WAVS, make_cache, make_link, snapshot


def _rewrite_meta(folder: Path, change) -> None:  # noqa: ANN001
    meta = json.loads((folder / META_NAME).read_text(encoding="utf-8"))
    change(meta)
    (folder / META_NAME).write_text(json.dumps(meta), encoding="utf-8")


def test_result_without_source_path_is_broken(tmp_path):
    """見る物: source.path が無い・空・文字でない結果は valid が偽（開く口は invalid で断るので、一覧も開けないと言う）。"""
    for i, bad in enumerate((None, "", 5)):
        c = make_cache(tmp_path, f"p{i}")
        _rewrite_meta(c.folder, lambda m, bad=bad: m["source"].__setitem__("path", bad))
    good = make_cache(tmp_path, "good")
    rows = {r["id"]: r for r in library.Library(good.root).list_songs()["items"]}
    assert rows[good.id]["valid"] is True
    assert [r["valid"] for cid, r in rows.items() if cid != good.id] == [False, False, False]


def test_bad_source_path_does_not_break_the_whole_list(tmp_path):
    """見る物: source.path に NUL が入った結果が在っても、一覧も曲名の読みも例外を出さず、ほかの行が残る。"""
    bad = make_cache(tmp_path, "bad")
    _rewrite_meta(bad.folder, lambda m: m["source"].__setitem__("path", "C:\\x\u0000y.mp3"))
    good = make_cache(tmp_path, "good")
    lib = library.Library(good.root, run_ffmpeg=lambda a, t: types.SimpleNamespace(returncode=1, stdout=b""))
    lib.refresh_tags()
    rows = {r["id"]: r for r in lib.list_songs()["items"]}
    assert set(rows) == {bad.id, good.id}
    assert rows[bad.id]["song_exists"] is False and rows[good.id]["song_exists"] is True


def test_huge_samples_does_not_break_the_whole_list(tmp_path):
    """見る物: samples が、長さを計算できないほど大きい整数の結果が在っても、一覧が例外を出さず、
    その行は「壊れた結果」（長さなし）として残り、ほかの行も残る。"""
    bad = make_cache(tmp_path, "bad")
    _rewrite_meta(bad.folder, lambda m: m.__setitem__("samples", 10 ** 400))
    good = make_cache(tmp_path, "good")
    lib = library.Library(good.root, run_ffmpeg=lambda a, t: types.SimpleNamespace(returncode=1, stdout=b""))
    lib.refresh_tags()
    rows = {r["id"]: r for r in lib.list_songs()["items"]}
    assert set(rows) == {bad.id, good.id}
    assert rows[bad.id]["valid"] is False and rows[bad.id]["seconds"] is None
    assert rows[good.id]["valid"] is True


def _link_file(link: Path, target: Path) -> None:
    try:
        os.symlink(target, link)
    except (OSError, NotImplementedError):
        pytest.skip("未実施（この環境ではファイルのリンクを作れなかった）")


def test_linked_meta_is_not_read(tmp_path):
    """見る物: meta.json がリンクなら、読み方の口は None を返し（リンクの先を読まない）、消す道は指紋に依らず unexpected_content。"""
    a = make_cache(tmp_path, "a")
    outside = tmp_path / "outside"
    outside.mkdir()
    real = outside / "meta.json"
    real.write_bytes((a.folder / META_NAME).read_bytes())
    os.unlink(a.folder / META_NAME)
    _link_file(a.folder / META_NAME, real)
    before = snapshot(tmp_path)
    assert library._read_meta(a.folder) is None
    lib = library.Library(a.root)
    for key in (a.key, None, "0" * 64):
        assert lib.delete(a.id, key) == {"ok": False, "reason": "unexpected_content"}
    assert snapshot(tmp_path) == before
    row = lib.list_songs()["items"][0]
    assert row["valid"] is False and row["key"] is None


def test_delete_stops_when_the_folder_is_swapped_midway(tmp_path, monkeypatch):
    """見る物: meta.json を消した直後に、結果のフォルダが別の場所を指す物（リンク・ジャンクション）へ差し替わったら、
    そこで止まり（partial）、差し替わった先の同じ名前のファイルを消さない。"""
    a = make_cache(tmp_path, "a")
    outside = tmp_path / "outside"
    outside.mkdir()
    for n in WAVS:
        (outside / n).write_bytes(b"not ours")
    moved = tmp_path / "moved"
    real_unlink = os.unlink
    state = {"n": 0}

    def unlink(path, *args, **kw):  # noqa: ANN001, ANN002, ANN003, ANN202
        real_unlink(path, *args, **kw)
        state["n"] += 1
        if state["n"] == 1:   # 最初の 1 つ（meta.json）を消した直後に差し替える
            os.rename(a.folder, moved)
            make_link(a.folder, outside)

    monkeypatch.setattr(library.os, "unlink", unlink)
    res = library.Library(a.root).delete(a.id, a.key)
    monkeypatch.undo()
    assert res["ok"] is False and res["reason"] == "partial" and res["deleted"] == 1, res
    assert sorted(p.name for p in outside.iterdir()) == sorted(WAVS)
    assert all((outside / n).read_bytes() == b"not ours" for n in WAVS)
    assert sorted(p.name for p in moved.iterdir()) == sorted(WAVS)


def _fake_app(lib, thread=None):  # noqa: ANN001, ANN202
    app = types.SimpleNamespace(library=lib, _tags_lock=threading.Lock(), _tags_tried=set(), _tags_thread=thread,
                                manager=types.SimpleNamespace(log=types.SimpleNamespace(write=lambda *a, **k: None),
                                                              lock=threading.RLock(),
                                                              delete_guard=lambda: {"busy": False, "open_key": None}))
    for name in ("_library_reply", "_kick_tag_read", "_read_tags", "_library_delete", "_library_delete_locked"):
        setattr(app, name, types.MethodType(getattr(server.AppServer, name), app))
    return app


def test_tags_pending_survives_a_reader_that_ends_during_the_listing():
    """見る物: 一覧を作り始めた時に曲名の係が動いていたら、作っている間に係が終わっても tags_pending は真
    （この返事の曲名は古いかもしれないので、画面にもう 1 回取りに来させる）。"""
    gate = threading.Event()
    reader = threading.Thread(target=gate.wait, daemon=True)
    reader.start()

    def list_songs(read_tags=False):  # noqa: ANN001, ANN202
        gate.set()
        reader.join()
        return {"items": [], "count": 0, "total_bytes": 0, "warn_bytes": 0, "warn": False, "unread_tags": []}

    app = _fake_app(types.SimpleNamespace(list_songs=list_songs, refresh_tags=lambda: 0), reader)
    assert app._library_reply()["tags_pending"] is True
    assert app._library_reply()["tags_pending"] is False   # 次の取得では、もう読み終えている


def test_partial_delete_reply_carries_the_deleted_count():
    """見る物: 途中で止まった時、配信口の返事に、消せた数（deleted）と残った名前（left）の両方が載る。"""
    lib = types.SimpleNamespace(delete=lambda i, k, **g: {"ok": False, "reason": "partial", "deleted": 2, "left": ["bass.wav"]})
    reply = _fake_app(lib)._library_delete({"id": "x", "key": None})
    assert reply == {"accepted": False, "reason": "partial", "deleted": 2, "left": ["bass.wav"]}
