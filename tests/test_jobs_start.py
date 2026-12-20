"""親の側（app/jobs.py）: 子を起こす（計画 §1-4「起こすとき」の表）。"""
from __future__ import annotations

import threading
import time

import psutil

import support
from app.jobs import (GO_LINE, MSG_START_FAILED, MSG_STUCK, OUTCOME_FAILED, OUTCOME_STUCK, STATE_A, STATE_B,
                      STATE_G, default_spawn)
from jobs_support import FakeChild, kit, ready_line  # noqa: F401  (kit は試験の道具)


def _start(kit, spawn, job_factory, fast=True):  # noqa: F811
    m = kit.manager(fast=fast, spawn=spawn, job_factory=job_factory)
    kit.select(m)
    return m, m.start()


def test_start_failure_paths(kit):  # noqa: F811
    """§1-4 の「起こすとき」の表の全部の行。"""
    # 段 1: 起こせない → 失敗 →A（止める物が無い）
    def boom(in_path, out_dir, job):  # noqa: ANN001, ANN202
        raise OSError("起こせない（偽物）")
    m, ok = _start(kit, boom, kit.fake_job_factory())
    assert not ok and (m.state, m.error_text) == (STATE_A, MSG_START_FAILED)
    assert m.current.outcome == OUTCOME_FAILED and not kit.jobs

    # 段 2: 束へ入れられず、本物の子が標準入力の閉鎖で終了コード 3 → 失敗 →A（本物の子。束へ入れる所だけ差し替え）
    m, ok = _start(kit, default_spawn, kit.fake_job_factory(assign_error=True), fast=False)
    assert not ok and (m.state, m.error_text) == (STATE_A, MSG_START_FAILED)
    pid = m.current.child.pid
    assert not psutil.pid_exists(pid), "本物の子が残っている"
    assert m.log.find("start_failed")[0]["step"] == 2

    # 段 2: 束へ入れられず、標準入力が閉じても終わらない子 → 強制終了して →G
    m, ok = _start(kit, kit.fake_spawn(exit_on_stdin_close=False), kit.fake_job_factory(assign_error=True))
    assert not ok and (m.state, m.error_text) == (STATE_G, MSG_STUCK)
    assert kit.children[-1].killed and m.current.outcome == OUTCOME_STUCK

    # 段 2: 束へ入れられず、3 以外の値で終わる子 → →G
    m, ok = _start(kit, kit.fake_spawn(stdin_close_code=7), kit.fake_job_factory(assign_error=True))
    assert not ok and m.state == STATE_G and kit.children[-1].killed

    # 段 3: 「始めてよい」を送れず（子が先に消えた）、0 本になる → 失敗 →A
    m, ok = _start(kit, kit.fake_spawn(fail_write=True), kit.fake_job_factory(zero_on_terminate=True))
    assert not ok and (m.state, m.error_text) == (STATE_A, MSG_START_FAILED)
    assert kit.jobs[-1].terminated == 1 and kit.jobs[-1].closed

    # 段 3: 送れず、0 本にならない → →G（束は手放さない）
    m, ok = _start(kit, kit.fake_spawn(fail_write=True), kit.fake_job_factory(zero_on_terminate=False))
    assert not ok and (m.state, m.error_text) == (STATE_G, MSG_STUCK)
    assert not kit.jobs[-1].closed

    # 段 3: 「用意できた」が来ない（時間切れ）→ 束を強制終了して 0 本 → 失敗 →A
    m, ok = _start(kit, kit.fake_spawn(ready=False), kit.fake_job_factory())
    assert not ok and (m.state, m.error_text) == (STATE_A, MSG_START_FAILED)
    assert kit.children[-1].stdin.written == []          # 用意できたが来ないので、始めてよいは送っていない

    # 段 3: 「用意できた」の前に子が終わった（出力が閉じた）→ 失敗 →A
    def dies_early(in_path, out_dir, job):  # noqa: ANN001, ANN202
        c = FakeChild(job, ready=False)
        c.finish(1)
        kit.children.append(c)
        return c
    m, ok = _start(kit, dies_early, kit.fake_job_factory())
    assert not ok and m.state == STATE_A

    # 段 4: 送れた → B。係が 1 本動く。「始めてよい」の 1 行が送られている
    m, ok = _start(kit, kit.fake_spawn(), kit.fake_job_factory())
    assert ok and m.state == STATE_B and m.current.job == 1
    assert kit.children[-1].stdin.written == [GO_LINE + "\n"]
    assert m.current.thread.is_alive() and m.current.last_stage == "用意できた"


def test_go_sent_only_after_ready(kit):  # noqa: F811
    """H7: 親は「用意できた」を受けてから「始めてよい」を送る。用意できたが遅れても、その前には送らない。"""
    seen_before_ready: list = []

    def late_ready(in_path, out_dir, job):  # noqa: ANN001, ANN202
        c = FakeChild(job, ready=False)
        kit.children.append(c)

        def feed() -> None:
            time.sleep(support.tcfg()["fake_exit_wait_sec"] / 3)
            seen_before_ready.extend(c.stdin.written)
            c.stdout.feed(ready_line(job))

        threading.Thread(target=feed, daemon=True).start()
        return c

    m, ok = _start(kit, late_ready, kit.fake_job_factory())
    assert ok and seen_before_ready == [] and kit.children[-1].stdin.written == [GO_LINE + "\n"]
