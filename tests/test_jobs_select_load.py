"""親の側（app/jobs.py）の M2-B3a: 選曲の受け付け・読み込みの返事（と読み込みを待つ時計）・起動のときの前の結果の片付け
（計画 §1-3 の出来事 1・2・10・11・17、§4-1）。

子・束は偽物（出力の行・終了を試験が決める）。時計は偽物（実物の 60 秒を待たない）。
片付けの試験は、pytest の一時フォルダの中だけで行う（本物の _work/stems/ には触らない）。
"""
from __future__ import annotations

from pathlib import Path

import pytest

import support
from app import jobs
from app.jobs import (MSG_LOAD_FAILED, MSG_LOAD_TIMEOUT, MSG_NOT_MP3, STATE_A, STATE_B, STATE_C, STATE_D, STATE_G,
                      STATE_R, STATE_S, JobManager)
from jobs_support import done_line, kit, wait_decided  # noqa: F401  (kit は試験の道具)
from stemcore import config


class Clock:
    """偽の時計。試験が値を進める。"""

    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t


def _mp3(tmp_path: Path, name: str = "a.mp3") -> Path:
    p = tmp_path / name
    p.write_bytes(b"ID3 fake")
    return p


def _manager(kit, **kw):  # noqa: F811, ANN001, ANN003
    kw.setdefault("spawn", kit.fake_spawn())
    kw.setdefault("job_factory", kit.fake_job_factory())
    kw.setdefault("clock", Clock())
    return kit.manager(**kw)


def _to_b(kit, m):  # noqa: F811, ANN001
    kit.select(m)
    assert m.start(), (m.snapshot(), m.log.entries)
    return m.current, kit.children[-1]


def _to_d(kit, m):  # noqa: F811, ANN001
    rec, child = _to_b(kit, m)
    child.finish(0, [done_line(rec.job)])
    wait_decided(rec)
    assert m.state == STATE_D, (m.state, m.log.entries)
    return rec


def _to_g(kit, m):  # noqa: F811, ANN001
    rec, _child = _to_b(kit, m)
    assert m.cancel(rec.job)
    wait_decided(rec)
    assert m.state == STATE_G, (m.state, m.log.entries)
    return rec


def _in_state(kit, state: str):  # noqa: F811, ANN001, ANN202
    """7 つの状態のそれぞれへ進めた manager。(manager, 今のジョブの記録か None)。"""
    if state == STATE_G:
        m = _manager(kit, job_factory=kit.fake_job_factory(zero_on_terminate=False),
                     cancel_clock_sec=support.tcfg()["fake_exit_wait_sec"])
        return m, _to_g(kit, m)
    # C は、係が決める前に止める（時計を長くして C のまま置く）
    m = _manager(kit, cancel_clock_sec=support.tcfg()["outcome_wait_sec"])
    if state == STATE_A:
        return m, None
    if state == STATE_S:
        kit.select(m)
        return m, None
    if state == STATE_B:
        return m, _to_b(kit, m)[0]
    if state == STATE_C:
        rec, _ = _to_b(kit, m)
        assert m.cancel(rec.job) and m.state == STATE_C
        return m, rec
    rec = _to_d(kit, m)
    if state == STATE_R:
        assert m.report_load(rec.job, True) and m.state == STATE_R
    return m, rec


# ---------------------------------------------------------------- 出来事 1・2（選曲）
@pytest.mark.parametrize("state", [STATE_A, STATE_S, STATE_B, STATE_C, STATE_D, STATE_R, STATE_G])
def test_select_accept_reject(kit, state):  # noqa: F811
    """出来事 1・2 を、親の 7 つの状態のそれぞれで起こす。A・S・R は表のとおり移り、B・C・D・G は断って何も変わらない。"""
    m, rec = _in_state(kit, state)
    assert m.state == state
    good = _mp3(kit.tmp_path, "pick.mp3")
    bad_kinds = {
        "txt": _mp3(kit.tmp_path, "note.txt"),
        "missing": kit.tmp_path / "none.mp3",
        "dir": (kit.tmp_path / "dir.mp3"),
    }
    bad_kinds["dir"].mkdir()
    before = (m.state, m.select_id, m.selected_path, m.error_text, m.notice_text)

    if state in (jobs.STATE_B, STATE_C, STATE_D, STATE_G):
        # 断る: 有効な MP3 も、無効な物も、何も変えない
        for target in (good, *bad_kinds.values()):
            res = m.select(target)
            assert res["accepted"] is False and res["reason"] == "state", res
            assert (m.state, m.select_id, m.selected_path, m.error_text, m.notice_text) == before
        assert len(m.log.find("select_rejected")) == 4
        return

    # A・S・R: 無効な物は状態も選曲の番号も変えず、原因文だけを出す（曲は残る）
    for name, target in bad_kinds.items():
        res = m.select(target)
        assert res["accepted"] is False and res["reason"] == "not_mp3", (name, res)
        assert m.state == state and m.select_id == before[1] and m.selected_path == before[2], name
        assert m.error_text == MSG_NOT_MP3, name
    # 有効な物: →S。選曲の番号が 1 つ進み、原因文が消える
    res = m.select(good)
    assert res == {"accepted": True, "reason": None, "select_id": before[1] + 1}
    assert (m.state, m.selected_path, m.error_text) == (STATE_S, good, None)
    # 拡張子の大文字小文字は区別しない
    up = _mp3(kit.tmp_path, "LOUD.MP3")
    assert m.select(up)["accepted"] and m.selected_path == up and m.select_id == before[1] + 2
    if state == STATE_R:
        # R で選び直すと、前の結果のフォルダを捨てる
        assert not rec.out_dir.exists(), "R で選び直したのに、前の結果が残っている"


def test_select_in_r_with_bad_file_keeps_result(kit):  # noqa: F811
    """R で対応していない形式（M7-formats で wav が対応になったので flac にした）を選んでも、結果は捨てない（再生は続く）。"""
    m, rec = _in_state(kit, STATE_R)
    assert rec.out_dir.exists()
    assert m.select(_mp3(kit.tmp_path, "x.flac"))["accepted"] is False
    assert m.state == STATE_R and rec.out_dir.exists()


@pytest.mark.parametrize("name", ["a.mp3", "a.m4a", "a.wav", "A.MP3", "B.M4A", "C.WAV", "d.Wav"])
def test_select_accepts_mp3_m4a_wav(kit, name):  # noqa: F811
    """M7-formats 条件 1: .mp3・.m4a・.wav（大文字小文字は区別しない）を受け付ける。"""
    m, _ = _in_state(kit, STATE_A)
    p = _mp3(kit.tmp_path, name)
    assert m.select(p)["accepted"] is True and m.state == STATE_S and m.selected_path == p


@pytest.mark.parametrize("name", ["a.flac", "a.txt", "noext", "a.mp3.bak", "a.m4a.txt"])
def test_select_rejects_other_suffix_and_names_three_formats(kit, name):  # noqa: F811
    """条件 1: それ以外は断る。断る文に 3 つの形式が出る。"""
    m, _ = _in_state(kit, STATE_A)
    res = m.select(_mp3(kit.tmp_path, name))
    assert res["accepted"] is False and m.state == STATE_A
    assert all(w in m.error_text for w in ("MP3", "m4a", "WAV")), m.error_text


def test_start_carries_select_id(kit):  # noqa: F811
    """H3: 「分離」には画面が見ていた選曲の番号が付き、違えば何もしない。"""
    m = _manager(kit)
    first = m.select(_mp3(kit.tmp_path, "one.mp3"))["select_id"]
    second = m.select(_mp3(kit.tmp_path, "two.mp3"))["select_id"]
    assert second == first + 1
    assert m.snapshot()["select_id"] == second
    assert m.start(first) is False and m.state == STATE_S and m.job_counter == 0
    assert m.log.find("start_rejected")[-1]["reason"] == "select_id"
    assert m.start(second) is True and m.state == STATE_B
    assert m.current.in_path.name == "two.mp3"


# ---------------------------------------------------------------- 出来事 10・11・17（読み込みの返事・時計）
def test_load_report_rules(kit):  # noqa: F811
    """D で今の番号 → 表のとおり／違う番号 → 捨てる／D 以外の 6 状態 → 捨てる／2 度目 → 捨てる／60 秒を超えた後 →A
    （時計は差し替え）／失敗の返事の後に別の曲を分離しても、前の返事が新しいジョブに触れない。"""
    # --- D で今の番号 → 成功は →R
    m = _manager(kit)
    rec = _to_d(kit, m)
    assert m.report_load(rec.job, True) is True
    assert m.state == STATE_R and rec.out_dir.exists() and m.error_text is None
    assert m.log.find("load_report")[-1] == {"event": "load_report", "job": rec.job, "ok": True, "to": STATE_R}

    # --- 2 度目の返事（成功の後の成功・失敗）は捨てる
    for again in (True, False):
        n = len(m.log.find("load_report_dropped"))
        assert m.report_load(rec.job, again) is False
        assert m.state == STATE_R and rec.out_dir.exists()
        assert m.log.find("load_report_dropped")[n]["reason"] == "duplicate"

    # --- D で今の番号 → 失敗は →A。原因文（無ければ既定の文）。結果は消す
    for given, shown in (("音が読めなかった", "音が読めなかった"), (None, MSG_LOAD_FAILED)):
        m2 = _manager(kit)
        rec2 = _to_d(kit, m2)
        assert m2.report_load(rec2.job, False, given) is True
        assert (m2.state, m2.error_text, m2.selected_path) == (STATE_A, shown, None)
        assert not rec2.out_dir.exists()
        assert m2.report_load(rec2.job, True) is False and m2.state == STATE_A  # 失敗の後の 2 度目
        assert m2.log.find("load_report_dropped")[-1]["reason"] == "duplicate"

    # --- D で違う番号・番号でない物 → 捨てる（D のまま）
    m3 = _manager(kit)
    rec3 = _to_d(kit, m3)
    for wrong in (rec3.job + 1, rec3.job - 1, 0, True, "1", None, 1.0 if rec3.job != 1 else 2.5):
        assert m3.report_load(wrong, True) is False, wrong
        assert m3.report_load(wrong, False, "x") is False, wrong
        assert m3.state == STATE_D and m3.error_text is None, wrong
    assert {e["reason"] for e in m3.log.find("load_report_dropped")} == {"job_mismatch"}
    # ok が真偽でない返事も捨てる
    assert m3.report_load(rec3.job, "yes") is False and m3.state == STATE_D
    assert m3.log.find("load_report_dropped")[-1]["reason"] == "bad_report"

    # --- D 以外の 6 状態: 番号が今のジョブと同じでも、捨てる（出来事 10・11 の「捨てる」の列）
    for state in (STATE_A, STATE_S, STATE_B, STATE_C, STATE_R, STATE_G):
        ms, recs = _in_state(kit, state)
        job = recs.job if recs is not None else 1
        snap = (ms.state, ms.error_text, ms.selected_path, ms.select_id)
        採った数 = len(ms.log.find("load_report"))
        for ok in (True, False):
            assert ms.report_load(job, ok, "x") is False, (state, ok)
            assert (ms.state, ms.error_text, ms.selected_path, ms.select_id) == snap, (state, ok)
        assert len(ms.log.find("load_report_dropped")) == 2, state
        assert len(ms.log.find("load_report")) == 採った数, state  # 新しく採っていない

    # --- 失敗の返事の後に、別の曲を選んで分離を始めても、前の返事が新しいジョブに触れない
    m4 = _manager(kit)
    old = _to_d(kit, m4)
    assert m4.report_load(old.job, False, "失敗")
    kit.select(m4, "again.mp3")
    assert m4.start()
    new = m4.current
    assert new.job == old.job + 1 and m4.state == STATE_B
    for ok in (True, False):
        assert m4.report_load(old.job, ok, "遅れた返事") is False
    assert (m4.state, m4.current) == (STATE_B, new) and new.out_dir.exists() and m4.error_text is None
    # 新しいジョブが D になった後も、古い番号の返事は捨てる
    kit.children[-1].finish(0, [done_line(new.job)])
    wait_decided(new)
    assert m4.state == STATE_D
    assert m4.report_load(old.job, False, "遅れた返事") is False and m4.state == STATE_D and new.out_dir.exists()
    assert m4.report_load(new.job, True) is True and m4.state == STATE_R


def test_load_wait_clock(kit):
    """出来事 17: D が load_wait_sec を超えた後の問い合わせ →A（「読み込みが終わりませんでした」）。時計は差し替え。"""
    assert JobManager().load_wait_sec == config.load()["app"]["load_wait_sec"]  # 製品の既定は設定の値
    clock = Clock()
    m = _manager(kit, clock=clock)
    rec = _to_d(kit, m)
    wait = m.load_wait_sec
    clock.t += wait - 0.001
    assert m.snapshot()["state"] == STATE_D           # 時間の手前では D のまま
    assert rec.out_dir.exists() and not m.log.find("load_timeout")
    clock.t += 0.001
    snap = m.snapshot()                                # ちょうど上限に達したら →A
    assert (snap["state"], snap["error"]) == (STATE_A, MSG_LOAD_TIMEOUT)
    assert m.selected_path is None and not rec.out_dir.exists()
    assert len(m.log.find("load_timeout")) == 1
    # 時間切れの後に届いた返事は、状態が D でないので捨てる
    assert m.report_load(rec.job, True) is False and m.state == STATE_A
    assert m.log.find("load_report_dropped")[-1]["reason"] == "state"
    m.snapshot()
    assert len(m.log.find("load_timeout")) == 1        # 2 度は起きない
    # 時間切れの後でも、選び直して分離できる。古い返事は新しいジョブに触れない
    kit.select(m, "next.mp3")
    assert m.start() and m.current.job == rec.job + 1
    assert m.report_load(rec.job, True) is False and m.state == STATE_B


def test_load_clock_checked_before_report_and_select(kit):  # noqa: F811
    """問い合わせが来る前でも、時間を超えた後の返事・選曲は、先に時間切れを見てから採否を決める。"""
    clock = Clock()
    m = _manager(kit, clock=clock)
    rec = _to_d(kit, m)
    clock.t += m.load_wait_sec
    assert m.report_load(rec.job, True) is False        # 超えた後の「済んだ」は採らない
    assert m.state == STATE_A and m.error_text == MSG_LOAD_TIMEOUT
    m2 = _manager(kit, clock=clock)
    rec2 = _to_d(kit, m2)
    clock.t += m2.load_wait_sec
    assert m2.select(_mp3(kit.tmp_path, "late.mp3"))["accepted"] is True   # D が A になった後の選曲は受け付ける
    assert m2.state == STATE_S and m2.error_text is None and not rec2.out_dir.exists()


# ---------------------------------------------------------------- 起動のときの片付け
def test_startup_cleans_old_results(tmp_path):
    """起動で前の結果のフォルダが消える。消せなくても起動が止まらない。"""
    stems = tmp_path / "stems"
    (stems / "job1").mkdir(parents=True)
    (stems / "job1" / "vocals.wav").write_bytes(b"x")
    (stems / "job2" / "deep" / "er").mkdir(parents=True)
    (stems / "job2" / "deep" / "er" / "meta.json").write_text("{}")
    (stems / "stray.txt").write_text("x")
    (stems / "emptydir").mkdir()

    m = JobManager.for_app(stems_root=stems)
    assert stems.is_dir() and list(stems.iterdir()) == []   # 下は全部消え、stems_root 自身は残る
    assert m.log.find("startup_clean")[-1] == {"event": "startup_clean", "removed": 4, "failed": 0}
    assert not m.log.find("startup_clean_failed")

    # stems_root が無くても起動できる
    m2 = JobManager.for_app(stems_root=tmp_path / "nothing_here")
    assert m2.log.find("startup_clean")[-1]["removed"] == 0

    # 既定の JobManager() は消さない（既定の置き場を持つ manager を試験が作っても、本物の結果を消さないため）
    (stems / "job9").mkdir()
    JobManager(stems_root=stems)
    assert (stems / "job9").is_dir()


def test_startup_clean_survives_unremovable(tmp_path):
    """消せない物（Windows で、開いたままのファイルがあるフォルダ）があっても、起動は止まらず、ほかは消え、記録に残る。"""
    stems = tmp_path / "stems"
    (stems / "job1").mkdir(parents=True)
    (stems / "job2").mkdir()
    (stems / "job3").mkdir()
    (stems / "job2" / "locked.wav").write_bytes(b"x")
    (stems / "job3" / "a.wav").write_bytes(b"x")
    with open(stems / "job2" / "locked.wav", "rb"):         # 開いている間は、Windows では消せない
        m = JobManager.for_app(stems_root=stems)
        left = sorted(p.name for p in stems.iterdir())
        assert left == ["job2"], left
        info = m.log.find("startup_clean")[-1]
        assert (info["removed"], info["failed"]) == (2, 1)
        failed = m.log.find("startup_clean_failed")
        assert len(failed) == 1 and failed[0]["path"].endswith("job2")
    # 起動は止まらず、manager は使える。閉じた後の次の起動で消える
    assert m.state == STATE_A
    JobManager.for_app(stems_root=stems)
    assert list(stems.iterdir()) == []
