"""親の側（app/jobs.py）の M2-B2: 本物の子・本物の束・本物の ffmpeg で、止めた後に何も残らないこと（計画 §4-1・受け入れ条件 3）。

分離（Demucs）までは走らせない。子は tests/fake_child.py（本物の Python のプロセス）で、「始めてよい」の後に本物の ffmpeg を
起こした所で止まる。ffmpeg は無音を実時間で出し、放っておかれても ffmpeg_self_end_sec で自分で終わる。
親を突然終わらせる試験は、試験用の小さな親（tests/fake_parent.py）を別のプロセスで起こして終わらせる（pytest 自身は終わらせない）。
本数・かかった時間は print する（pytest -s で見える）。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time

import psutil
import pytest

import support
from app.jobs import OUTCOME_CANCELLED, OUTCOME_FAILED, STATE_A
from app.winjob import WinJob
from jobs_support import (FAKE_CHILD, kit, script_spawn, tree_pids, wait_decided,  # noqa: F401  (kit は試験の道具)
                          wait_pid_file, wait_pids_gone)
from stemcore import config

FAKE_PARENT = FAKE_CHILD.parent / "fake_parent.py"


def _exit_wait() -> float:
    return config.load()["process"]["exit_wait_sec"]


def _count_report(label: str, pids: list[int], elapsed: float, left: list[int]) -> None:
    print(f"[{label}] 数えた pid {len(pids)} 本 → 残り {len(left)} 本（{elapsed:.3f} 秒）pids={sorted(set(pids))}")


@pytest.mark.parametrize("how", ["cancel", "child_failed"])
def test_job_kills_child_and_ffmpeg(kit, how):  # noqa: F811
    """本物の子と ffmpeg を束に入れ、中止（または子の失敗）で全部が exit_wait 以内に 0 本になる（P5 と同じ形）。"""
    pidfile = kit.tmp_path / "ffmpeg.pid"
    kit.kill_pidfiles.append(pidfile)  # 試験が落ちても、ffmpeg を残さない
    mode = "ffmpeg" if how == "cancel" else "ffmpeg_fail"
    m = kit.manager(fast=False, spawn=script_spawn(mode, pidfile, support.tcfg()["ffmpeg_self_end_sec"]),
                    job_factory=WinJob)
    kit.select(m)
    assert m.start(), (m.snapshot(), m.log.entries)
    rec = m.current
    ff = wait_pid_file(pidfile, how)
    pids = sorted(set([rec.child.pid, ff] + tree_pids(rec.child.pid)))
    if how == "cancel":
        assert psutil.pid_exists(ff) and psutil.pid_exists(rec.child.pid), "止める前に動いていない"
        assert rec.wjob.active_count() >= 2, "束に子と ffmpeg が入っていない"
        t0 = time.monotonic()
        assert m.cancel(rec.job)
        wait_decided(rec, how)
        assert (rec.outcome, m.state, m.notice_text) == (OUTCOME_CANCELLED, STATE_A, "中止しました"), m.log.entries
    else:
        t0 = time.monotonic()  # ffmpeg の pid が書かれた時点から数える（子は、書いてすぐ「失敗」を出して終わる）
        wait_decided(rec, how)
        assert (rec.outcome, m.state, m.error_text) == (OUTCOME_FAILED, STATE_A, "偽物の子の失敗"), m.log.entries
    gone, _, left = wait_pids_gone(pids, _exit_wait())
    elapsed = time.monotonic() - t0
    _count_report(f"job_kills/{how}", pids, elapsed, left)
    assert gone, f"{_exit_wait()} 秒たっても {left} が残っている"
    assert elapsed <= _exit_wait()
    assert not rec.out_dir.exists()


@pytest.mark.parametrize("when", ["before_assign", "after_go"])
def test_parent_exit_leaves_nothing(kit, when):  # noqa: F811
    """製品の jobs.py を使う小さな親を別のプロセスで起こし、突然終わらせる。子・中継・ffmpeg が exit_wait 以内に 0 本になる。
      before_assign: 子を起こして束へ入れる前（子は「始めてよい」を受けていない。親が消えると標準入力が閉じて自分で終わる・P7）
      after_go     : 「始めてよい」を送った後（子は ffmpeg を起こしている。親が消えると束が手放され、束の指定で全部が終わる・P5）"""
    life = support.tcfg()["grandchild_life_sec"]  # 親が放っておかれても、自分で終わるまでの最長（残らないための終わり方）
    info_path = kit.tmp_path / "parent_info.json"
    pidfile = kit.tmp_path / "ffmpeg.pid"
    kit.kill_pidfiles.append(pidfile)
    cmd = [sys.executable, str(FAKE_PARENT), "--mode", when, "--info", str(info_path),
           "--workdir", str(kit.tmp_path), "--life", str(life)]
    parent = subprocess.Popen(cmd, cwd=config.REPO_ROOT, stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    pids: list[int] = []
    parents: list[int] = [parent.pid]
    try:
        info = _wait_info(info_path, parent)
        assert "start_failed" not in info, info
        parents.append(info["parent"])
        pids = sorted(set(info["tree"] + [info["child"]] + ([info["ffmpeg"]] if "ffmpeg" in info else [])))
        assert all(psutil.pid_exists(p) for p in pids), f"終わらせる前に、もう無い物がある: {pids}"
        if when == "after_go":
            assert "ffmpeg" in info, info
        t0 = time.monotonic()
        for pid in sorted(set(parents)):  # 起動の中継と、本物の親の両方（P5 の探りと同じ）
            try:
                psutil.Process(pid).kill()
            except psutil.NoSuchProcess:
                pass
        gone, _, left = wait_pids_gone(pids, _exit_wait())
        elapsed = time.monotonic() - t0
        _count_report(f"parent_exit/{when}", pids, elapsed, left)
        assert gone, f"親が消えて {_exit_wait()} 秒たっても {left} が残っている"
        assert elapsed <= _exit_wait()
    finally:
        for pid in set(pids + parents):  # 試験が落ちても残さない
            try:
                psutil.Process(pid).kill()
            except psutil.NoSuchProcess:
                pass


def _wait_info(info_path, parent: subprocess.Popen) -> dict:  # noqa: ANN001
    """小さな親が情報を書くのを待つ（決まらなければ失敗。親が先に終わったら、その時点で失敗）。"""
    limit = support.tcfg()["ffmpeg_ready_wait_sec"] + support.tcfg()["outcome_wait_sec"]
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if info_path.is_file():
            return json.loads(info_path.read_text(encoding="utf-8"))
        if parent.poll() is not None:
            pytest.fail(f"小さな親が情報を書く前に終わった（終了コード {parent.returncode}）", pytrace=False)
        time.sleep(support.tcfg()["listener_poll_sec"])
    pytest.fail(f"{limit} 秒たっても小さな親が情報を書かなかった", pytrace=False)
