"""M6-F3: 実装レビュー 2 回目の指摘 4 件を塞いだ試験。

1. 束の外の物が「消えたと確かめられていない」間は、窓を閉じる記録を zero にしない
2. 起動失敗の後始末は、束と外の物の両方に先に停止を掛け、確かめは 1 つの期限の内に収める
3. 外の物を止めるとき、数えた時点と同じ物だけを止める（番号の再利用で別の物を止めない）
4. outside_pids は、終わった物を数えない（待ちに要る権利で開く）
待ち時間などの数は JobManager の引数（偽物の試験は fake_exit_wait_sec）から読む。
"""
from __future__ import annotations

import subprocess
import sys
import threading

import psutil
import pytest

import support
from app import jobs
from app.jobs import (STATE_A, STATE_G, _ref, default_kill_pids, default_tree_pids, default_wait_gone)
from jobs_support import FakeJob, kit, wait_pids_gone  # noqa: F401

PIDS = [100, 101, 102]   # 偽物の「子と子孫」の番号
FLOAT_ROUNDING_SLACK_SEC = 1e-6   # 浮動小数の丸めの分（合否の閾値ではない）。時計の値が約 1 年分（3e7 秒）でも、丸めは 1e-8 秒より小さい


def _tree(pids):  # noqa: ANN001, ANN202
    return lambda child: list(pids)


def _start(kit, job_kw=None, *, gone=True, tree=None, kill=None, on_wait=None):  # noqa: ANN001, ANN202, F811
    """偽物の子・束で起こす。kill は止める関数の差し替え、gone は「消えたか」の答え、on_wait は待つ関数に渡された待ちの記録先。"""
    log: list = []

    def kill_pids(pids):  # noqa: ANN001, ANN202
        log.append(("kill", list(pids)))
        if kill is not None:
            kill(pids)

    def wait_gone(pids, wait):  # noqa: ANN001, ANN202
        log.append(("wait_gone", wait))
        return gone

    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(**(job_kw or {})),
                    tree_pids=tree or _tree(PIDS), kill_pids=kill_pids, wait_gone=wait_gone)
    kit.select(m)
    return m, m.start(), log


# ---------------------------------------------------------------- 指摘 1（受け入れ条件 1〜3）
def test_shutdown_after_outside_not_gone_is_not_confirmed(kit):  # noqa: F811
    """条件 1: 外の物が消えたと確かめられず →G の後に閉じると、束が 0 本でも not_confirmed。結果のフォルダは消さない。"""
    m, ok, _ = _start(kit, {"outside": [101]}, gone=False)
    assert not ok and m.state == STATE_G
    assert kit.jobs[-1].active == 0                                  # 束は 0 本
    exits: list = []
    r = m.shutdown(exit_fn=lambda: exits.append(1))
    assert exits == [1] and r["checked"] == "not_confirmed" and r["outside_unconfirmed"] is True
    assert (m.stems_root / "job1").exists()
    assert m.log.find("shutdown")[-1]["checked"] == "not_confirmed"


def test_shutdown_after_tree_query_failure_is_not_confirmed(kit):  # noqa: F811
    """条件 2: 子孫を数えられなかった（→G）後に閉じても、束が 0 本でも not_confirmed。"""
    def broken(child):  # noqa: ANN001, ANN202
        raise psutil.AccessDenied(pid=1)

    m, ok, _ = _start(kit, tree=broken)
    assert not ok and m.state == STATE_G
    r = m.shutdown(exit_fn=lambda: None)
    assert r["checked"] == "not_confirmed" and (m.stems_root / "job1").exists()


def test_shutdown_while_stopping_outside_does_not_write_zero(kit):  # noqa: F811
    """条件 3: 外の物を止めている最中（止める関数の中）に別スレッドで閉じても、束だけ 0 本を理由に zero を書かない。"""
    results: list = []

    def kill(pids):  # noqa: ANN001, ANN202
        mgr = kit.managers[-1]   # 起こす途中なので、_start はまだ m を返していない
        t = threading.Thread(target=lambda: results.append(mgr.shutdown(exit_fn=lambda: None)), daemon=True)
        t.start()
        t.join(support.tcfg()["m6f1_poll_wait_sec"])
        assert not t.is_alive()

    m, ok, _ = _start(kit, {"outside": [101]}, kill=kill)
    assert len(results) == 1
    assert results[0]["checked"] == "not_confirmed" and results[0]["job"] == 1
    assert results[0].get("dir_removed") is None and (m.stems_root / "job1").exists()


# ---------------------------------------------------------------- 指摘 2（条件 5）
def test_stop_both_before_any_wait(kit):  # noqa: F811
    """条件 5: 停止は束と外の物の両方とも、どちらの待ちよりも前に掛かる。"""
    order: list = []
    jobs_made: list = []

    class Spy(FakeJob):
        def terminate(self, exit_code: int = 1) -> None:
            order.append("job_stop")
            super().terminate(exit_code)

        def active_count(self) -> int:
            order.append("job_wait")
            return super().active_count()

    def factory():  # noqa: ANN202
        j = Spy(outside=[101])
        jobs_made.append(j)
        return j

    def kill_pids(pids):  # noqa: ANN001, ANN202
        order.append("kill_stop")

    def wait_gone(pids, wait):  # noqa: ANN001, ANN202
        order.append("gone_wait")
        return True

    m = kit.manager(spawn=kit.fake_spawn(), job_factory=factory, tree_pids=_tree(PIDS),
                    kill_pids=kill_pids, wait_gone=wait_gone)
    kit.select(m)
    assert not m.start()
    stops = [i for i, e in enumerate(order) if e.endswith("_stop")]
    waits = [i for i, e in enumerate(order) if e.endswith("_wait")]
    assert len(stops) == 2 and min(waits) > max(stops), order


def test_waits_share_one_deadline(kit):  # noqa: F811
    """条件 5: 束の 0 本の待ちで期限を使い切ったら、外の物の待ちは残り 0（確かめるだけ）。
    束がすぐ 0 本なら、外の物の待ちは正で、exit_wait を超えない。"""
    m, ok, log = _start(kit, {"outside": [101], "zero_on_terminate": False}, gone=False)
    assert not ok and m.state == STATE_G
    waits = [v for k, v in log if k == "wait_gone"]
    assert waits == [0.0], log

    m, ok, log = _start(kit, {"outside": [101]})
    assert not ok and m.state == STATE_A
    (w,) = [v for k, v in log if k == "wait_gone"]
    # 「期限 − 今」は（今 + exit_wait）− 今 の引き算で、今（機械が起きてからの秒数）が大きいと、丸めで exit_wait を
    # ごくわずかに超える（実測: 0.3 に対して 0.3000000000029104）。機械の起動からの時間で合否が変わらないよう、丸めの分だけ許す。
    assert 0.0 < w <= m.exit_wait_sec + FLOAT_ROUNDING_SLACK_SEC, w


# ---------------------------------------------------------------- 指摘 3（条件 6）
def test_membership_keeps_counted_process(kit):  # noqa: F811
    """数えた時点のプロセスを持つ物が、束の外の答えの後も、止める関数まで同じ物のまま届く。"""
    me = _ref(psutil.Process())
    killed: list = []

    class PlainInts(FakeJob):
        def outside_pids(self, pids):  # noqa: ANN001, ANN202
            return [int(p) for p in super().outside_pids(pids)]   # 実物の束と同じに、返すのは素の番号だけ

    m = kit.manager(spawn=kit.fake_spawn(), job_factory=lambda: PlainInts(outside=[int(me)]), tree_pids=_tree([me]),
                    kill_pids=killed.extend, wait_gone=lambda pids, wait: True)
    kit.select(m)
    assert not m.start()
    assert len(killed) == 1 and killed[0] is me and killed[0].proc is me.proc


def test_default_tree_pids_carry_process():
    """default_tree_pids の番号は、数えた時点のプロセスを持つ。"""
    child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
    try:
        refs = default_tree_pids(child)
        assert refs and refs[0] == child.pid and refs[0].proc.pid == child.pid
    finally:
        child.kill()
        child.wait()


def _sleeper():  # noqa: ANN202
    """自分で起こした、標準入力が閉じるまで居る小さなプロセス。"""
    return subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)


def test_reused_pid_is_not_killed():
    """条件 6: 数えた後に元の物が終わり、同じ番号で別の物が居る形（開始時刻が違う）では、止めず「消えた」と返す。"""
    other = _sleeper()   # 「同じ番号を振られた別の物」の役。自分が起こした物だけを使う
    try:
        ref = _ref(psutil.Process(other.pid))
        pid0, started0 = ref.proc._ident
        ref.proc._ident = (pid0, started0 + 5)   # 数えた時の物は、別の開始時刻だった（番号だけが同じ）、という形（psutil の内部値を試験だけで動かす）
        default_kill_pids([ref])
        assert other.poll() is None, "別の物を止めてしまった"
        assert default_wait_gone([ref], 0) is True
    finally:
        other.kill()
        other.wait()


def test_same_process_is_killed_and_confirmed_gone():
    """対照: 数えた時点と同じ物なら止め、消えたと確かめられる。"""
    p = _sleeper()
    try:
        ref = _ref(psutil.Process(p.pid))
        assert default_wait_gone([ref], 0) is False   # 動いている間は「消えていない」
        default_kill_pids([ref])
        assert default_wait_gone([ref], support.tcfg()["m6f1_poll_wait_sec"]) is True
        assert p.wait(support.tcfg()["m6f1_poll_wait_sec"]) is not None
    finally:
        p.kill()
        p.wait()


def test_vanished_original_counts_as_gone():
    """元の物がもう無ければ「消えた」。"""
    p = _sleeper()
    ref = _ref(psutil.Process(p.pid))
    p.kill()
    p.wait()
    default_kill_pids([ref])
    assert default_wait_gone([ref], support.tcfg()["m6f1_poll_wait_sec"]) is True


# ---------------------------------------------------------------- 指摘 4（条件 7）
@pytest.mark.skipif(sys.platform != "win32", reason="Windows のジョブは Windows だけ")
def test_outside_pids_skips_finished_and_counts_running():
    """条件 7: 束の外で終わった物（ハンドルは開ける状態）は数えず、動いている物は数える。"""
    from app import winjob
    from app.winjob import WinJob

    done = subprocess.Popen([sys.executable, "-c", "pass"])
    running = _sleeper()
    wj = WinJob()
    try:
        psutil.Process(done.pid).wait(support.tcfg()["m6f1_poll_wait_sec"])   # 終わるのを待つ（Popen は持ったまま）
        h = winjob._K32.OpenProcess(winjob.PROCESS_QUERY_LIMITED_INFORMATION | winjob.SYNCHRONIZE, False, done.pid)
        assert h, "前提: 終わった後も、ハンドルは開ける状態でなければ試験にならない"
        winjob._K32.CloseHandle(h)
        assert wj.outside_pids([done.pid]) == []
        assert wj.outside_pids([done.pid, running.pid]) == [running.pid]
    finally:
        wj.close()
        running.kill()
        running.wait()
        done.wait()


# ---------------------------------------------------------------- M6-F5: 旗は「確かめ終わったら下ろす」
def test_flag_down_after_membership_confirmed(kit):  # noqa: F811
    """M6-F5 条件 2: 全部束の中と確かめ終わって始めた後（状態 B）の閉窓は zero で、結果のフォルダを消す。"""
    m, ok, _ = _start(kit)
    assert ok and m.current.outside_unconfirmed is False
    r = m.shutdown(exit_fn=lambda: None)
    assert r["checked"] == "zero" and r["dir_removed"] is True and not (m.stems_root / "job1").exists()


def test_flag_down_after_outside_confirmed_gone(kit):  # noqa: F811
    """M6-F5 条件 3: 外の物の消失まで確かめて失敗 →A にした後は、旗が下りている（outcome の順序に頼らない）。"""
    m, ok, _ = _start(kit, {"outside": [101]})
    assert not ok and m.state == STATE_A
    assert m.current.outside_unconfirmed is False


def test_flag_stays_up_when_stuck(kit):  # noqa: F811
    """M6-F5 条件 4: →G（消えたと確かめられない）では旗が立ったまま。"""
    m, ok, _ = _start(kit, {"outside": [101]}, gone=False)
    assert not ok and m.state == STATE_G and m.current.outside_unconfirmed is True
