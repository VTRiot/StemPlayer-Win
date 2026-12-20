"""済んだ結果の控え: 同じ曲をもう一度開くと、分離をやり直さずに開く（子を起こさない）。

どの試験も、一時フォルダの結果の置き場と控えの置き場だけを使う（本物の置き場には書かない）。子は起こさない
（`spawn` は、呼ばれた番号を控えて OSError を出す模型。「ふつうの分離へ進んだ」は、この模型が呼ばれた事で見る）。
分離が成功して読み込み中（D）に居る形は、試験が manager の持ち物を直に置いて作る（`_reach_r`）。本物の子が成功して D に入る道は見ていない。
見ていない物: 本物の画面が D を見て 4 本を読み込む所（実機の項目）・WAV の中身が正しい音である事。
"""
from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import pytest

from app import jobs
from stemcore import config
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path

SAMPLES = 8


def _spawn_marker(calls: list):
    def spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
        calls.append(job)
        raise OSError("spawn is not expected to succeed in this test")
    return spawn


def _make_result(out: Path, job: int, song: Path) -> None:
    out.mkdir(parents=True)
    size = SAMPLES * config.load()["audio"]["channels"] * 4
    for i, name in enumerate(STEM_NAMES):
        stem_path(out, name).write_bytes(bytes([i + 1]) * size)
    (out / META_NAME).write_text(json.dumps({"job": job, "samples": SAMPLES, "source": {"path": str(song)}, "extra": "kept"}),
                                 encoding="utf-8")


def _manager(tmp_path: Path, calls: list, cache: bool = True) -> jobs.JobManager:
    return jobs.JobManager(spawn=_spawn_marker(calls), stems_root=tmp_path / "stems",
                           cache_root=(tmp_path / "cache") if cache else None)


def _reach_r(m: jobs.JobManager, song: Path, job: int, measured: bool = True) -> jobs.JobRecord:
    """分離が成功して D に居る形を置き、読み込みの返事で R に入れる。`measured` は、分離を起こす直前に控えの置き場を決めた形
    （`_start_locked` がする事）にするか。False は、`--restore` で戻した結果と同じ「置き場を決めていない」形。"""
    assert m.select(song)["accepted"]
    out = m.stems_root / f"job{job}"
    _make_result(out, job, song)
    rec = jobs.JobRecord(job=job, in_path=song, out_dir=out)
    if measured:
        rec.cache_dir = m._cache_dir_for(song)
    with m.lock:
        m.job_counter = job
        m.current = rec
        m.state = jobs.STATE_D
        rec.load_started = m._clock()
    assert m.report_load(job, True) is True and m.state == jobs.STATE_R
    return rec


@pytest.fixture
def song(tmp_path: Path) -> Path:
    p = tmp_path / "a.mp3"
    p.write_bytes(b"x" * 10)
    return p


def _other(tmp_path: Path) -> Path:
    p = tmp_path / "b.mp3"
    p.write_bytes(b"y" * 10)
    return p


def _cached(tmp_path: Path) -> Path:
    dirs = list((tmp_path / "cache").iterdir())
    assert len(dirs) == 1
    return dirs[0]


def test_same_song_opens_from_cache_without_child(tmp_path, song):
    """見る物: R に入ると控えが 1 つ出来る（WAV は結果と同じファイルを指すリンク）。別の曲を選んで結果のフォルダが消えても控えは残る。
    元の曲を選び直して「分離」を押すと、子を起こさずに D・新しい番号・`meta.json` は番号だけ違う写し（ほかの項目は同じ）・WAV は控えと同じファイルを指すリンク。
    その起動の記録は `select_accepted` の後ろに `cache_hit` が出て、`job_start`・`state` は出ない。控えの側の `meta.json` は書き換わらない。
    読み込みの返事で R に入っても、控えは増えない。"""
    calls: list = []
    m = _manager(tmp_path, calls)
    rec1 = _reach_r(m, song, 1)
    cached = _cached(tmp_path)
    assert len(m.log.find("cache_saved")) == 1
    assert all(os.path.samefile(stem_path(cached, n), stem_path(rec1.out_dir, n)) for n in STEM_NAMES)
    cmeta0 = (cached / META_NAME).read_bytes()   # 控えの meta.json（使う前の中身）
    assert json.loads(cmeta0) == {"job": 1, "samples": SAMPLES, "source": {"path": str(song)}, "extra": "kept"}
    assert m.select(_other(tmp_path))["accepted"] and not (m.stems_root / "job1").exists()
    before = len(m.log.find("job_start")), len(m.log.find("state"))
    n0 = len(m.log.entries)
    assert m.select(song)["accepted"]
    assert m.start() is True and calls == []
    assert m.state == jobs.STATE_D and m.current.job == 2
    assert m.current.cache_dir is None   # 控えから始めた記録は、控えの置き場を持たない（残し直さない）
    out = m.stems_root / "job2"
    assert (cached / META_NAME).read_bytes() == cmeta0   # 控えの側は 1 バイトも書き換えない
    meta, cmeta = (json.loads((d / META_NAME).read_text(encoding="utf-8")) for d in (out, cached))
    assert meta == {**cmeta, "job": 2} and cmeta["job"] == 1
    assert m.report_load(2, True) is True and m.state == jobs.STATE_R
    order = [e["event"] for e in m.log.entries[n0:] if e["event"] in ("select_accepted", "cache_hit", "load_report", "job_start", "state")]
    assert order == ["select_accepted", "cache_hit", "load_report"]   # この起動の記録の順（入れ替えの命令の read_screen が読む形）
    assert all(os.path.samefile(stem_path(cached, n), stem_path(out, n)) for n in STEM_NAMES)
    assert jobs.validate_result(m.current) is None
    assert len(m.log.find("cache_hit")) == 1 and m.log.find("cache_hit")[0]["job"] == 2
    assert (len(m.log.find("job_start")), len(m.log.find("state"))) == before
    assert len(m.log.find("cache_saved")) == 1 and _cached(tmp_path) == cached   # 控えから始めた結果は、もう在るので残し直さない
    shutil.rmtree(out)
    assert all(stem_path(cached, n).stat().st_size > 0 for n in STEM_NAMES)


@pytest.mark.parametrize("change", ["size", "mtime", "place"])
def test_cache_is_not_used_for_a_different_song_file(tmp_path, song, change):
    """見る物: 控えを作った後、曲の大きさだけ・更新の時刻だけ・場所だけが違う曲では、控えを使わず、ふつうの分離へ進む（3 通りを 1 つずつ）。"""
    calls: list = []
    m = _manager(tmp_path, calls)
    _reach_r(m, song, 1)
    st = song.stat()
    target = song
    if change == "size":
        song.write_bytes(b"x" * 11)
        os.utime(song, ns=(st.st_atime_ns, st.st_mtime_ns))
    elif change == "mtime":
        os.utime(song, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
    else:
        target = tmp_path / "moved.mp3"
        shutil.copyfile(song, target)
        os.utime(target, ns=(st.st_atime_ns, st.st_mtime_ns))
        assert (target.stat().st_size, target.stat().st_mtime_ns) == (st.st_size, st.st_mtime_ns)
    assert m.select(target)["accepted"]
    assert m.start() is False and calls == [2]
    assert not m.log.find("cache_hit")


def test_result_is_not_cached_when_the_song_changed_during_the_job(tmp_path, song):
    """r5 [1]。見る物: 分離を起こす直前に決めた控えの置き場と、R に入った時に測り直した置き場が違う（その間に曲が差し替わった）ときは、
    控えに残さず、記録 `cache_skipped` を書く。差し替わった後の曲を選んでも、控えから開かない。"""
    calls: list = []
    m = _manager(tmp_path, calls)
    assert m.select(song)["accepted"]
    out = m.stems_root / "job1"
    _make_result(out, 1, song)
    rec = jobs.JobRecord(job=1, in_path=song, out_dir=out, cache_dir=m._cache_dir_for(song))
    song.write_bytes(b"new song!!!")   # 子が読んだ後に、同じ場所の曲が差し替わった
    with m.lock:
        m.job_counter, m.current, m.state = 1, rec, jobs.STATE_D
        rec.load_started = m._clock()
    assert m.report_load(1, True) is True and m.state == jobs.STATE_R
    assert m.log.find("cache_skipped") and not m.log.find("cache_saved")
    assert not (tmp_path / "cache").exists() or not list((tmp_path / "cache").iterdir())
    assert m.select(song)["accepted"] and m.start() is False and calls == [2]


def test_result_without_a_measured_place_is_not_cached(tmp_path, song):
    """r5 [1]。見る物: 控えの置き場を決めていない結果（`--restore` で戻した結果と同じ形）は、R に入っても控えに残さない。
    見ていない物: `restore_result` を通した本物の道（その記録が `cache_dir` を持たない事は、`tests/test_restore.py` の側でなく、この形で代えている）。"""
    calls: list = []
    m = _manager(tmp_path, calls)
    _reach_r(m, song, 1, measured=False)
    assert not m.log.find("cache_saved") and not (tmp_path / "cache").exists()


def test_restore_result_record_has_no_cache_place(tmp_path, song):
    """r5 [1]。見る物: 製品の `restore_result` が作る記録は控えの置き場を持たず、R に入っても控えが出来ない。"""
    calls: list = []
    m = _manager(tmp_path, calls)
    _make_result(m.stems_root / "job3", 3, song)
    assert m.restore_result(m.stems_root / "job3") is True and m.current.cache_dir is None
    assert m.report_load(3, True) is True and m.state == jobs.STATE_R
    assert not m.log.find("cache_saved") and not (tmp_path / "cache").exists()


def test_start_locked_measures_the_cache_place_before_spawn(tmp_path, song):
    """r5 [1]。見る物: ふつうの分離は、子を起こす前に、曲を 2 回測る（控えが在るかを見る時と、記録に持つ置き場を決める時）。子を起こした後には測らない。
    記録が持つ置き場は、その曲の置き場と同じ。測った順は、測る関数と子の模型が呼ばれた順で見る（測るのを、起こした後の失敗の処理へ移すと落ちる）。"""
    order: list = []
    kept: list = []
    m = jobs.JobManager(stems_root=tmp_path / "stems", cache_root=tmp_path / "cache", spawn=lambda *a: None)
    measure = m._cache_dir_for

    def measured(p):  # noqa: ANN001, ANN202
        order.append("measure")
        return measure(p)
    m._cache_dir_for = measured

    def spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
        order.append("spawn")
        raise OSError("x")
    m._spawn = spawn
    real = m._start_failed

    def failed(rec):  # noqa: ANN001, ANN202
        kept.append(rec.cache_dir)
        return real(rec)
    m._start_failed = failed
    assert m.select(song)["accepted"] and m.start() is False
    assert order == ["measure", "measure", "spawn"]
    assert kept == [measure(song)] and kept[0] is not None


@pytest.mark.parametrize("damage", ["wav_missing", "wav_short", "meta_broken", "meta_missing"])
def test_broken_cache_falls_back_to_normal_start(tmp_path, song, damage):
    """見る物: 控えが壊れている 4 通り（WAV が 1 本無い・WAV が短い・`meta.json` が JSON でない・`meta.json` が無い）で、状態を D にせず、
    記録 `cache_rejected` を書き、作りかけの結果のフォルダを残さず、同じ番号でふつうの分離へ進む。リンクを作れない場合と、作りかけを消せない場合は、下の 2 つの試験。"""
    calls: list = []
    m = _manager(tmp_path, calls)
    _reach_r(m, song, 1)
    cached = _cached(tmp_path)
    assert m.select(_other(tmp_path))["accepted"]   # 結果のフォルダを捨てる（控えだけが残る）
    wav = stem_path(cached, STEM_NAMES[0])
    if damage == "wav_missing":
        wav.unlink()
    elif damage == "wav_short":
        wav.unlink()
        wav.write_bytes(b"\x00")
    elif damage == "meta_broken":
        (cached / META_NAME).unlink()
        (cached / META_NAME).write_text("{not json", encoding="utf-8")
    else:
        (cached / META_NAME).unlink()
    assert m.select(song)["accepted"]
    assert m.start() is False and calls == [2]
    assert m.log.find("cache_rejected") and not m.log.find("cache_hit") and m.state != jobs.STATE_D
    assert not (m.stems_root / "job2").exists()


def test_link_failure_falls_back_and_does_not_stop_anything(tmp_path, song, monkeypatch):
    """見る物: リンクを作れない（`os.link` が OSError）とき。残す側: R はそのまま・控えは出来ず・記録 `cache_save_failed`・作りかけ（`.tmp`）を残さない。
    使う側: D にせず・記録 `cache_rejected`・作りかけの結果のフォルダを残さず・同じ番号でふつうの分離へ。"""
    calls: list = []
    m = _manager(tmp_path, calls)

    def no_link(src, dst):  # noqa: ANN001, ANN202
        raise OSError("cannot link")
    monkeypatch.setattr(jobs.os, "link", no_link)
    _reach_r(m, song, 1)
    assert m.state == jobs.STATE_R and m.log.find("cache_save_failed") and not m.log.find("cache_saved")
    assert not list((tmp_path / "cache").iterdir())
    monkeypatch.undo()
    m2 = _manager(tmp_path / "second", calls)
    song2 = tmp_path / "c.mp3"
    song2.write_bytes(b"c" * 10)
    _reach_r(m2, song2, 1)
    assert m2.select(_other(tmp_path))["accepted"] and m2.select(song2)["accepted"]
    monkeypatch.setattr(jobs.os, "link", no_link)
    assert m2.start() is False and calls == [2]
    assert m2.log.find("cache_rejected")[-1]["left"] is False and not (m2.stems_root / "job2").exists()


def test_leftover_half_made_folder_skips_the_job_number(tmp_path, song, monkeypatch):
    """r5 [5]。見る物: 控えが壊れていて、作りかけの結果のフォルダを消せなかったとき、ふつうの分離は次の番号を使う（控えを指すリンクが残るフォルダへ書かない）。
    消せない事は、`shutil.rmtree` を「何もしない」に替えて作る。"""
    calls: list = []
    m = _manager(tmp_path, calls)
    _reach_r(m, song, 1)
    cached = _cached(tmp_path)
    assert m.select(_other(tmp_path))["accepted"]
    stem_path(cached, STEM_NAMES[-1]).unlink()
    assert m.select(song)["accepted"]
    monkeypatch.setattr(jobs.shutil, "rmtree", lambda *a, **k: None)
    assert m.start() is False and calls == [3]
    assert (m.stems_root / "job2").exists() and m.log.find("cache_rejected")[-1]["left"] is True


def test_cache_lookup_error_falls_back_to_normal_start(tmp_path, song, monkeypatch):
    """r5 [5]。見る物: 控えが在るかの問い合わせが失敗（OSError）しても、例外を外へ出さず、ふつうの分離へ進む。R に入った後の控えの問い合わせの失敗も、
    `report_load` を止めない（記録 `cache_save_failed`）。"""
    calls: list = []
    m = _manager(tmp_path, calls)
    assert m.select(song)["accepted"]
    place = m._cache_dir_for(song)

    def boom(self):  # noqa: ANN001, ANN202
        raise PermissionError("denied")
    monkeypatch.setattr(type(place), "is_dir", boom)
    assert m.start() is False and calls == [1] and m.log.find("cache_rejected")
    monkeypatch.undo()
    m2 = _manager(tmp_path / "second", calls)
    song2 = tmp_path / "c.mp3"
    song2.write_bytes(b"c" * 10)
    assert m2.select(song2)["accepted"]
    out = m2.stems_root / "job1"
    _make_result(out, 1, song2)
    rec = jobs.JobRecord(job=1, in_path=song2, out_dir=out, cache_dir=m2._cache_dir_for(song2))
    with m2.lock:
        m2.job_counter, m2.current, m2.state = 1, rec, jobs.STATE_D
        rec.load_started = m2._clock()
    monkeypatch.setattr(type(place), "exists", boom)
    assert m2.report_load(1, True) is True and m2.state == jobs.STATE_R
    assert m2.log.find("cache_save_failed")


def test_no_cache_root_does_not_save_or_use_a_cache(tmp_path, song):
    """見る物: 控えの置き場を渡さない manager は、R に入っても控えを作らず、同じ曲でも子を起こそうとする。
    見ていない物: 控えの無い manager の、ほかの全部の動きが今までと同じ事（既存の試験の全部が、控えの置き場なしの manager で通る事で見ている）。"""
    calls: list = []
    m = _manager(tmp_path, calls, cache=False)
    _reach_r(m, song, 1)
    assert not m.log.find("cache_saved") and not (tmp_path / "cache").exists()
    assert m.select(song)["accepted"]
    assert m.start() is False and calls == [2]


def test_for_app_default_cache_place(tmp_path):
    """見る物: `for_app` の控えの置き場。結果の置き場を替えた呼び手は、その隣（設定 `cache_dir` の最後の名前）。明示で None を渡せば控えなし。
    既定（結果の置き場を渡さない）は、書く根の下の設定 `cache_dir`。既定の形は、起動の片付けを止めて（`clean_on_start=False`）、本物の置き場に触らずに見る。"""
    name = Path(config.load()["app"]["cache_dir"]).name
    log = jobs.EventLog()
    m = jobs.JobManager.for_app(stems_root=tmp_path / "stems", log=log)
    assert m.cache_root == tmp_path / name
    assert jobs.JobManager.for_app(stems_root=tmp_path / "stems", log=log, cache_root=None).cache_root is None
    d = jobs.JobManager.for_app(log=log, clean_on_start=False)
    assert d.cache_root == config.DATA_ROOT / config.load()["app"]["cache_dir"]
