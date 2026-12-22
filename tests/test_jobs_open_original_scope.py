"""未分離の曲を開く口（JobManager.open_original）が、結果の置き場の中に在るファイルを曲として受けない事の試験
（open_original の手順 1 に後から足した決まり）。窓も分離も ffmpeg も起こさない。

なぜ: この口は、結果のフォルダを消す（古い同名のフォルダ・前の結果）。その中のファイルを曲として受けると、曲そのものを消す。
"""
from __future__ import annotations

import pytest

from tests.test_jobs_open_original import _mgr, _song, _view
from tests.test_library import make_link


@pytest.mark.parametrize("where", ["direct", "job1", "deep"])
def test_song_under_the_result_root_is_refused_and_survives(tmp_path, where):
    """見る物: 曲が結果の置き場の下（直下・これから使う job1 の中・もっと深い所）に在る時は not_audio で断り、
    曲のファイルは残り、状態は動かず、音を読む係も分離の子も呼ばれない。"""
    spawn_calls: list = []
    prep_calls: list = []
    m = _mgr(tmp_path, spawn_calls, prep_calls)
    folder = {"direct": tmp_path / "stems", "job1": tmp_path / "stems" / "job1",
              "deep": tmp_path / "stems" / "x" / "y"}[where]
    folder.mkdir(parents=True)
    song = _song(folder, "inside.wav")
    before = _view(m)
    res = m.open_original(song)
    assert res["accepted"] is False and res["reason"] == "not_audio" and res["job"] is None, res
    assert song.is_file() and song.read_bytes() == b"song-bytes-" * 5
    assert _view(m) == before
    assert prep_calls == [] and spawn_calls == []


def test_song_reached_through_a_link_into_the_result_root_is_refused(tmp_path):
    """見る物: 置き場の外のリンク（ジャンクション）をたどると置き場の中に着くパスも、解決した場所で比べて断る。"""
    spawn_calls: list = []
    prep_calls: list = []
    m = _mgr(tmp_path, spawn_calls, prep_calls)
    real = tmp_path / "stems" / "job1"
    real.mkdir(parents=True)
    song = _song(real, "inside.wav")
    link = tmp_path / "shortcut"
    make_link(link, real)
    res = m.open_original(link / "inside.wav")
    assert res["accepted"] is False and res["reason"] == "not_audio", res
    assert song.is_file() and prep_calls == []


def test_song_outside_the_result_root_is_still_accepted(tmp_path):
    """見る物: 置き場の外の曲は、今までどおり受ける（足した守りが、ふつうの曲を断らない）。置き場と名前の頭が同じ別のフォルダも、外。"""
    spawn_calls: list = []
    prep_calls: list = []
    m = _mgr(tmp_path, spawn_calls, prep_calls)
    sibling = tmp_path / "stems_songs"   # 名前の頭が置き場と同じだが、置き場の下ではない
    sibling.mkdir()
    res = m.open_original(_song(sibling, "a.mp3"))
    assert res["accepted"] is True and res["reason"] is None, res
