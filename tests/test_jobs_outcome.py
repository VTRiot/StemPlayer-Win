"""親の側（app/jobs.py）: 子が自分で終わったときの終わり方（計画 §1-4・§4-1）。

H10 の試験（子が終わったのに出力の管が閉じない）が最初。実物の子と実物の束を使う。
"""
from __future__ import annotations

import time
from pathlib import Path

import psutil

import support
from app.jobs import OUTCOME_SUCCESS, STATE_D
from app.winjob import WinJob
from jobs_support import kit, script_spawn, wait_decided  # noqa: F401  (kit は試験の道具)


def test_pipe_held_open_after_exit(kit):  # noqa: F811
    """H10: 子は「完了」を出して終わるが、孫が出力の管を握り続ける。親は待ち続けず、決めた時間で成功と判定し、孫も残さない。"""
    pidfile = kit.tmp_path / "grandchild.pid"
    kit.kill_pidfiles.append(pidfile)
    m = kit.manager(fast=False, spawn=script_spawn("hold_pipe", pidfile, support.tcfg()["grandchild_life_sec"]),
                    job_factory=WinJob)
    kit.select(m)
    assert m.start(), m.snapshot()
    rec = m.current
    t0 = time.monotonic()
    limit = m.exit_wait_sec + support.tcfg()["h10_margin_sec"]
    decided = rec.done.wait(limit)
    elapsed = time.monotonic() - t0
    assert decided, f"子が終わったのに、{limit} 秒たっても終わり方が決まらなかった（出力の管が閉じないのを待ち続けている）"
    assert rec.outcome == OUTCOME_SUCCESS, (rec.outcome, m.snapshot(), m.log.entries)
    assert m.state == STATE_D
    gc = int(Path(pidfile).read_text())
    assert not psutil.pid_exists(gc), "孫のプロセスが残っている"
    assert elapsed <= limit


# ---------------------------------------------------------------- 子は偽物（出力の行と終了を試験が決めた順に出す）
import pytest  # noqa: E402

from app.jobs import (ALL_STATES, MSG_CANCELLED, MSG_NOT_EXITED, MSG_STUCK, OUTCOME_CANCELLED,  # noqa: E402
                      OUTCOME_FAILED, OUTCOME_STUCK, STATE_A, STATE_B, STATE_C, STATE_G, STATE_R,
                      STATE_S, JobRecord)
from jobs_support import done_line, failed_line  # noqa: E402
from stemcore import errors  # noqa: E402


def _started(kit, **child_kw):  # noqa: F811
    m = kit.manager(spawn=kit.fake_spawn(**child_kw), job_factory=kit.fake_job_factory())
    kit.select(m)
    assert m.start(), (m.snapshot(), m.log.entries)
    return m, m.current, kit.children[-1], kit.jobs[-1]


def test_outcome_four_orders(kit):  # noqa: F811
    """§1-4 の 4 通りの順番（子は偽物。時間に頼らない）。"""
    # 1. 中止（→C）→ 係が終了コード 0 の終了を見る → 中止。フォルダを消す
    m, rec, child, job = _started(kit)
    assert m.cancel(rec.job) and m.state == STATE_C
    child.finish(0, [done_line(rec.job)])
    wait_decided(rec)
    assert (rec.outcome, m.state, m.notice_text) == (OUTCOME_CANCELLED, STATE_A, MSG_CANCELLED)
    assert not rec.out_dir.exists()
    # 2. 中止（→C）→ 係が 0 以外の終了を見る（止められた）→ 中止。フォルダを消す
    m, rec, child, job = _started(kit)
    assert m.cancel(rec.job)
    child.finish(1)
    wait_decided(rec)
    assert (rec.outcome, m.state, m.notice_text) == (OUTCOME_CANCELLED, STATE_A, MSG_CANCELLED)
    assert not rec.out_dir.exists()
    # 3. 係が成功を決めた → 中止ボタン → 成功のまま。フォルダを残す
    m, rec, child, job = _started(kit)
    child.finish(0, [done_line(rec.job)])
    wait_decided(rec)
    assert (rec.outcome, m.state) == (OUTCOME_SUCCESS, STATE_D)
    assert m.cancel(rec.job) is False
    assert (rec.outcome, m.state, m.notice_text) == (OUTCOME_SUCCESS, STATE_D, None)
    assert rec.out_dir.exists()
    # 4. 係が失敗を決めた → 中止ボタン → 失敗のまま
    m, rec, child, job = _started(kit)
    child.finish(1, [failed_line(rec.job, "原因の文です")])
    wait_decided(rec)
    assert (rec.outcome, m.state, m.error_text) == (OUTCOME_FAILED, STATE_A, "原因の文です")
    assert m.cancel(rec.job) is False
    assert (rec.outcome, m.state, m.error_text, m.notice_text) == (OUTCOME_FAILED, STATE_A, "原因の文です", None)
    assert not rec.out_dir.exists()


@pytest.mark.parametrize("exit_first", [False, True])
def test_done_then_exit_is_success(kit, exit_first):  # noqa: F811
    """「完了」を出してすぐ終了コード 0 で終わる子が、必ず成功になる。終了が行より先に列へ届いても同じ。"""
    m, rec, child, job = _started(kit)
    if exit_first:
        child.exit(0)                      # 終了が先に届く
        child.stdout.feed(done_line(rec.job))
        child.stdout.end()
    else:
        child.finish(0, [done_line(rec.job)])
    wait_decided(rec)
    assert (rec.outcome, m.state, rec.last_stage) == (OUTCOME_SUCCESS, STATE_D, "完了")


def test_done_then_exit_is_success_real_child(kit):  # noqa: F811
    """本物の（偽物の）子で、「完了」を出してすぐ終わる。繰り返しても毎回成功。"""
    for i in range(support.tcfg()["done_exit_real_runs"]):
        m = kit.manager(fast=False, spawn=script_spawn("done_exit"), job_factory=WinJob)
        kit.select(m)
        assert m.start(), (i, m.snapshot())
        wait_decided(m.current)
        assert (m.current.outcome, m.state) == (OUTCOME_SUCCESS, STATE_D), (i, m.log.entries)


def test_eof_without_exit(kit):  # noqa: F811
    """出力を閉じたのに終わらない子: exit_wait 待って束を強制終了。0 本なら失敗、0 本でないなら G。G の後に子が終わっても変わらない。"""
    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(zero_on_terminate=True))
    kit.select(m)
    assert m.start()
    rec, child, job = m.current, kit.children[-1], kit.jobs[-1]
    child.stdout.end()                      # 閉じたが、終わらない
    wait_decided(rec)
    assert (rec.outcome, m.state, m.error_text) == (OUTCOME_FAILED, STATE_A, MSG_NOT_EXITED)
    assert job.terminated >= 1 and not rec.out_dir.exists()

    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(zero_on_terminate=False))
    kit.select(m)
    assert m.start()
    rec, child, job = m.current, kit.children[-1], kit.jobs[-1]
    child.stdout.end()
    wait_decided(rec)
    assert (rec.outcome, m.state, m.error_text) == (OUTCOME_STUCK, STATE_G, MSG_STUCK)
    assert rec.out_dir.exists() and not job.closed       # 触らない・手放さない
    child.finish(0, [done_line(rec.job)], close_output=False)   # その後に子が終わっても
    child.exit(0)
    time.sleep(support.tcfg()["fake_exit_wait_sec"])
    assert (rec.outcome, m.state) == (OUTCOME_STUCK, STATE_G)


def test_leftover_after_exit(kit):  # noqa: F811
    """子は終了コード 0 と「完了」で終わったが束が 0 本にならない: 成功にせず G。0 本なら成功。"""
    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(zero_on_terminate=False))
    kit.select(m)
    assert m.start()
    rec, child = m.current, kit.children[-1]
    child.finish(0, [done_line(rec.job)])
    wait_decided(rec)
    assert (rec.outcome, m.state, m.error_text) == (OUTCOME_STUCK, STATE_G, MSG_STUCK)
    assert rec.out_dir.exists()
    m, rec, child, job = _started(kit)
    child.finish(0, [done_line(rec.job)])
    wait_decided(rec)
    assert (rec.outcome, m.state) == (OUTCOME_SUCCESS, STATE_D)
    assert job.terminated >= 1 and job.closed


def test_child_failure_message_passthrough(kit):  # noqa: F811
    """子が原因の文を通知した失敗は、その文がそのまま出る。通知が無ければ「失敗＋終了コード」。完了が無い終了コード 0 も失敗。"""
    m, rec, child, _ = _started(kit)
    child.finish(1, [failed_line(rec.job, errors.MSG_DECODE_FAILED)])
    wait_decided(rec)
    assert (m.state, m.error_text) == (STATE_A, errors.MSG_DECODE_FAILED)
    m, rec, child, _ = _started(kit)
    child.finish(7)
    wait_decided(rec)
    assert m.state == STATE_A and errors.MSG_UNEXPECTED in m.error_text and "終了コード 7" in m.error_text
    m, rec, child, _ = _started(kit)
    child.finish(0)                                   # 完了の通知が無い
    wait_decided(rec)
    assert m.state == STATE_A and "完了の通知なし" in m.error_text and not rec.out_dir.exists()


def test_validate_hook(kit):  # noqa: F811
    """終了コード 0・完了の後の検査の差し込み口（M2-B2 が中身を入れる）。文を返せば失敗、例外でも失敗、None なら成功。"""
    seen = []
    for verdict, ok in (("結果が足りません", False), (None, True), (RuntimeError("壊れた"), False)):
        def validate(rec, verdict=verdict):  # noqa: ANN001, ANN202
            seen.append(rec.job)
            if isinstance(verdict, Exception):
                raise verdict
            return verdict
        m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(), validate=validate)
        kit.select(m)
        assert m.start()
        rec, child = m.current, kit.children[-1]
        child.finish(0, [done_line(rec.job)])
        wait_decided(rec)
        assert (rec.outcome == OUTCOME_SUCCESS) is ok, (verdict, m.snapshot())
        if verdict == "結果が足りません":
            assert m.error_text == verdict
    assert len(seen) == 3


@pytest.mark.parametrize("state", [STATE_A, STATE_S, STATE_R, STATE_G, "D"])
def test_end_events_ignored_outside_b_c(kit, state):  # noqa: F811
    """出来事 6・7・9（成功・失敗・止められなかった）と 3（分離）・4（中止）が、B・C 以外の状態を変えない。
    出来事 8（中止が済む）は B2 の時計の側なので、ここでは扱わない。"""
    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory())
    old = JobRecord(job=5, in_path=Path("x.mp3"), out_dir=kit.stems / "job5")
    old.outcome = OUTCOME_SUCCESS if state in ("D", STATE_R) else OUTCOME_FAILED
    m.current = old
    m.job_counter = 5
    m.state = state
    m.error_text = "前の原因文"
    before = (m.state, m.error_text, m.notice_text, m.job_counter)
    for kw in (dict(exit_code=0, exited=True, eof=True, zero=True),     # 6
               dict(exit_code=1, exited=True, eof=True, zero=True),     # 7
               dict(exit_code=0, exited=True, eof=True, zero=False)):   # 9
        m._decide(old, **kw)
    assert m.cancel(5) is False                                          # 4
    if state != STATE_S:
        assert m.start() is False                                        # 3
    assert (m.state, m.error_text, m.notice_text, m.job_counter) == before
    assert not kit.children                                              # 子は起こされていない
    # 今のジョブでない係（前のジョブの係）が遅れて決めようとしても、何も変えない
    stale = JobRecord(job=4, in_path=Path("y.mp3"), out_dir=kit.stems / "job4")
    m._decide(stale, exit_code=0, exited=True, eof=True, zero=True)
    assert (m.state, m.error_text, m.notice_text) == before[:3]
