"""M6-F1: 起こすときの 2 つの穴を塞いだ試験。

1. 「始めてよい」の前に、分離をするプロセス（中継の子孫を含む）が束に入っていると確かめる（入っていなければ始めない）
2. 起こしている途中で窓を閉じても、その途中のジョブの束を止めて 0 本を確かめる
待ち時間などの数は config/default.toml の [tests] から読む。
"""
from __future__ import annotations

import sys
import threading
import time
from contextlib import closing, contextmanager
from pathlib import Path

import psutil
import pytest

import support
from app.jobs import (GO_LINE, MSG_START_FAILED, MSG_STUCK, OUTCOME_FAILED, OUTCOME_STUCK, OUTCOME_SUCCESS, STATE_A, STATE_B,
                      STATE_D, STATE_G, child_python, default_tree_pids, spawn_command)
from app.winjob import WinJob
from jobs_support import FakeChild, FakeJob, kit, ready_line, script_spawn, wait_decided, wait_pids_gone  # noqa: F401

PIDS = [100, 101, 102]   # 偽物の「子と子孫」の番号（中継・実 Python・その子、のつもり）


def _tree(pids):  # noqa: ANN001, ANN202
    return lambda child: list(pids)


def _start(kit, job_kw=None, *, kill=None, tree=None, child_kw=None):  # noqa: ANN001, ANN202, F811
    """偽物の子・偽物の束で起こす。kill は (番号の列, 待ち) を受けて、記録して返す関数の置き場。"""
    killed: list = []

    def kill_pids(pids):  # noqa: ANN001, ANN202  止める（M6-F3 で、止めると待つを分けた）
        killed.append(list(pids))

    def wait_gone(pids, wait):  # noqa: ANN001, ANN202
        return True if kill is None else kill

    m = kit.manager(spawn=kit.fake_spawn(**(child_kw or {})), job_factory=kit.fake_job_factory(**(job_kw or {})),
                    tree_pids=tree or _tree(PIDS), kill_pids=kill_pids, wait_gone=wait_gone)
    kit.select(m)
    return m, m.start(), killed


# ---------------------------------------------------------------- 直す事 1（受け入れ条件 1〜4）
def test_all_inside_goes(kit):  # noqa: F811
    """条件 1: 全部束に入っていれば「始めてよい」を送る。束には、子と子孫の全部の番号を問うている。"""
    m, ok, killed = _start(kit)
    assert ok and m.state == STATE_B
    assert kit.children[-1].stdin.written == [GO_LINE + "\n"]
    assert kit.jobs[-1].outside_asked == [PIDS] and killed == []


def test_outside_process_blocks_go(kit):  # noqa: F811
    """条件 1・2・3: 子孫が束の外に居たら「始めてよい」を送らず、束と外の物を止めて失敗 →A。記録に理由と番号が出る。"""
    m, ok, killed = _start(kit, {"outside": [101]})
    assert not ok and (m.state, m.error_text) == (STATE_A, MSG_START_FAILED)
    assert kit.children[-1].stdin.written == []                       # 始めてよいは送っていない
    assert kit.jobs[-1].terminated == 1 and kit.jobs[-1].closed        # 束は止めて手放した
    assert killed == [[101]]                                           # 外に居た物（だけ）を止めた
    assert m.current.outcome == OUTCOME_FAILED
    ev = m.log.find("start_failed")[-1]
    assert (ev["step"], ev["reason"], ev["pids"]) == (3, "outside_job", [101])


def test_outside_not_gone_is_stuck(kit):  # noqa: F811
    """条件 2: 外の物が消えたと確かめられなければ →G（束は手放さない）。"""
    m, ok, killed = _start(kit, {"outside": [101]}, kill=False)
    assert not ok and (m.state, m.error_text) == (STATE_G, MSG_STUCK)
    assert not kit.jobs[-1].closed and m.current.outcome == OUTCOME_STUCK
    assert kit.children[-1].stdin.written == []


def test_outside_zero_not_reached_is_stuck(kit):  # noqa: F811
    """条件 2: 外の物は止まっても、束が 0 本にならなければ →G。"""
    m, ok, killed = _start(kit, {"outside": [101], "zero_on_terminate": False})
    assert not ok and m.state == STATE_G and not kit.jobs[-1].closed
    assert killed == [[101]]


def test_membership_query_failure_is_treated_as_outside(kit):  # noqa: F811
    """条件 4: 束に入っているかの問い合わせが失敗したら、入っていないのと同じ。数えた全部を止めて、失敗 →A。"""
    m, ok, killed = _start(kit, {"outside_error": True})
    assert not ok and m.state == STATE_A
    assert kit.children[-1].stdin.written == []
    assert killed == [PIDS]
    ev = m.log.find("start_failed")[-1]
    assert (ev["step"], ev["reason"]) == (3, "membership_unknown")
    assert m.log.find("membership_query_failed")[-1]["step"] == "job"

    # 止まったと確かめられなければ →G
    m, ok, killed = _start(kit, {"outside_error": True}, kill=False)
    assert not ok and m.state == STATE_G


def test_tree_query_failure_is_treated_as_outside(kit):  # noqa: F811
    """条件 4: 子孫を数えられなかったら始めない。外の物が居ても居なくても分からないので、止められても →G。"""
    def broken(child):  # noqa: ANN001, ANN202
        raise psutil.AccessDenied(pid=1)

    m, ok, killed = _start(kit, tree=broken)
    assert not ok and (m.state, m.error_text) == (STATE_G, MSG_STUCK)
    assert kit.children[-1].stdin.written == []
    assert kit.jobs[-1].terminated == 1 and not kit.jobs[-1].closed
    assert m.log.find("membership_query_failed")[-1]["step"] == "tree"


def test_default_tree_pids_of_vanished_child_is_empty():
    """子がもう居なければ、子孫は空（確かめの失敗ではない。続く「始めてよい」の送信が失敗として扱う）。"""
    class Gone:
        pid = 2 ** 22 + 12345   # 実在しない番号

    assert default_tree_pids(Gone()) == []


# ---------------------------------------------------------------- 条件 5: 実物（Windows だけ）
class _SlowAssignJob(WinJob):
    """束へ入れるのを遅らせる（製品の「登録が遅れた」場合を、確実に作る）。"""

    def assign(self, child) -> None:  # noqa: ANN001
        time.sleep(support.tcfg()["m6f1_assign_delay_sec"])
        super().assign(child)


class _AssignAfterRelayJob(WinJob):
    """中継が本物の Python を起こした後で、束へ入れる（束の外の子孫を、確実に作る）。"""

    def assign(self, child) -> None:  # noqa: ANN001
        limit = time.monotonic() + support.tcfg()["m6f1_poll_wait_sec"]
        try:
            while not any(p.name().lower().startswith("python") for p in psutil.Process(child.pid).children()):
                if time.monotonic() >= limit:
                    raise OSError("中継が本物の Python を起こさない")
                time.sleep(0.01)
        except psutil.Error as e:   # OSError なら、製品の後始末（段 2）が子を片付ける
            raise OSError(repr(e)) from e
        super().assign(child)


@contextmanager
def _guarded(cmd):  # noqa: ANN001, ANN202
    """製品の起こし方で子を起こす。固まったら止める（出力を待つ所に期限が無いため）。終わりに必ず止めて、消えるのを待つ。"""
    limit = support.tcfg()["cli_wait_sec"]
    child = spawn_command(cmd)
    timer = threading.Timer(limit, child.kill)
    timer.start()
    try:
        yield child
    finally:
        timer.cancel()
        child.kill()
        child.wait(timeout=limit)


needs_relay = pytest.mark.skipif(sys.platform != "win32" or sys.prefix == sys.base_prefix, reason="Windows の仮想環境だけ")


@pytest.mark.skipif(sys.platform != "win32", reason="Windows のジョブは Windows だけ")
def test_real_grandchild_of_a_member_is_inside():
    """条件 5: 束に入れた子が後から起こした物は束の中に居る、と確かめが答える（子は、束に入ってから合図を受けて孫を起こす）。"""
    code = ("import subprocess, sys; sys.stdin.readline(); "
            "p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
            "print(p.pid, flush=True); sys.stdin.readline()")
    with _guarded([child_python()[0], "-c", code]) as child, closing(WinJob()) as job:   # 束を手放すと、中の物は終わる
        job.assign(child)
        child.stdin.write("go\n")
        child.stdin.flush()
        grandchild = int(child.stdout.readline())
        tree = list(default_tree_pids(child))
        assert {int(child.pid), grandchild} <= {int(p) for p in tree}
        assert job.outside_pids(tree) == []


@pytest.mark.skipif(sys.platform != "win32", reason="Windows の起こし方")
def test_product_child_sees_the_same_packages():
    """製品の起こし方で、中継を通らず（親と同じ仮想環境の）本物の Python が動き、同じ部品が見える。"""
    assert Path(child_python()[0]) == Path(sys._base_executable)
    code = "import sys, os, psutil; print(sys.prefix); print(psutil.__file__); print(os.environ.get('__PYVENV_LAUNCHER__'))"
    with _guarded([child_python()[0], "-c", code]) as child:
        lines = child.stdout.read().splitlines()
        assert lines == [sys.prefix, psutil.__file__, "None"], child.stderr_tail()   # 印は、子がさらに起こす物へ引き継がれない
        assert child.wait(timeout=support.tcfg()["cli_wait_sec"]) == 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows のジョブは Windows だけ")
def test_product_child_starts_even_when_the_assign_is_late(kit):  # noqa: F811
    """束へ入れるのが遅れても（混んだ機械）、製品の起こし方では「始めてよい」の前に中継も端末の係も生まれないので、分離が始まる（H76）。"""
    m = kit.manager(fast=False, spawn=script_spawn("done_exit"), job_factory=_SlowAssignJob)
    kit.select(m)
    seen: list = []
    real_check = m._check_membership

    def spy(rec):  # noqa: ANN001, ANN202
        seen.append(len(m._tree_pids(rec.child)))
        return real_check(rec)

    m._check_membership = spy
    assert m.start(), m.log.entries
    assert seen == [1]   # 子だけ。中継も端末の係も居ない
    wait_decided(m.current)
    assert (m.current.outcome, m.state) == (OUTCOME_SUCCESS, STATE_D), m.log.entries


@needs_relay
def test_real_relay_outside_job_is_stopped(kit):  # noqa: F811
    """束へ入れるのが遅れて実 Python が束の外になったら、始めずに、外の実 Python も止めて消えるまで確かめる。"""
    m = kit.manager(fast=False, spawn=script_spawn("done_exit", relay=True), job_factory=_AssignAfterRelayJob)
    kit.select(m)
    ok = m.start()
    assert not ok and m.state == STATE_A
    ev = m.log.find("start_failed")[-1]
    assert ev["reason"] == "outside_job" and ev["pids"], ev
    gone, _, left = wait_pids_gone(ev["pids"] + [m.current.child.pid], support.tcfg()["m6f1_poll_wait_sec"])
    assert gone, f"残っている: {left}"


# ---------------------------------------------------------------- 直す事 2（受け入れ条件 6〜8）
def _wait_starting(m) -> None:  # noqa: ANN001
    limit = support.tcfg()["m6f1_poll_wait_sec"]
    t0 = time.monotonic()
    while m._starting_rec is None:
        assert time.monotonic() - t0 < limit, "起こしている途中の状態にならなかった"
        time.sleep(0.005)


def _late_ready_spawn(kit, holder):  # noqa: ANN001, ANN202
    """「用意できた」が出ない偽物の子（試験が好きな時に出す）。結果のフォルダは作る。"""
    from pathlib import Path

    def spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "marker.txt").write_text("result", encoding="utf-8")
        c = FakeChild(job, ready=False)
        kit.children.append(c)
        holder.append(c)
        return c

    return spawn


def _run_start(m):  # noqa: ANN001, ANN202
    box: dict = {}

    def run() -> None:
        try:
            box["ok"] = m.start()
        except BaseException as e:  # noqa: BLE001
            box["error"] = e

    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t, box


def _slow_manager(kit, **job_kw):  # noqa: ANN001, ANN202
    holder: list = []
    w = support.tcfg()["m6f1_poll_wait_sec"]
    m = kit.manager(spawn=_late_ready_spawn(kit, holder), job_factory=kit.fake_job_factory(**job_kw),
                    ready_wait_sec=w, exit_wait_sec=support.tcfg()["fake_exit_wait_sec"])
    kit.select(m)
    return m, holder


def test_shutdown_during_start_stops_that_job(kit):  # noqa: F811
    """条件 6・7（M6-F5 で直した）: 束への登録の後、「用意できた」を待っている間に閉じると、その束を止めて 0 本を確かめても、
    束の外を確かめ終わっていないので checked: not_confirmed・outside_unconfirmed を記録し、結果のフォルダは消さない。錠は取らない（起こす側が錠を持って待っていても、閉じる側は待たされず exit_fn まで行く）。"""
    m, holder = _slow_manager(kit)
    t, box = _run_start(m)
    _wait_starting(m)
    exits: list = []
    r = m.shutdown(exit_fn=lambda: exits.append(1))          # 起こす側は錠を持ったまま待っている
    assert exits == [1]
    assert r["checked"] == "not_confirmed" and r["job"] == 1 and r["starting"] is True and r["outside_unconfirmed"] is True
    assert kit.jobs[-1].terminated == 1
    assert (m.stems_root / "job1").exists()
    assert m.log.find("shutdown")[-1]["checked"] == "not_confirmed"
    assert t.is_alive()                                       # 起こす側は、まだ「用意できた」を待っている

    # その後に「用意できた」が来ても、始めてよいは送らない。例外も漏れない
    holder[0].stdout.feed(ready_line(1))
    t.join(support.tcfg()["m6f1_poll_wait_sec"])
    assert not t.is_alive() and "error" not in box and box["ok"] is False
    assert holder[0].stdin.written == []
    assert m.state == STATE_A


def test_shutdown_during_start_not_confirmed(kit):  # noqa: F811
    """条件 6: 0 本を確かめられなければ not_confirmed（結果のフォルダは消さない）。最後には exit_fn まで行く。"""
    m, holder = _slow_manager(kit, zero_on_terminate=False)
    t, box = _run_start(m)
    _wait_starting(m)
    exits: list = []
    r = m.shutdown(exit_fn=lambda: exits.append(1))
    assert exits == [1] and r["checked"] == "not_confirmed" and r["job"] == 1
    assert (m.stems_root / "job1").exists()
    holder[0].exit(1)                                          # 後始末: 起こす側を終わらせる
    holder[0].stdout.end()
    t.join(support.tcfg()["m6f1_poll_wait_sec"])
    assert not t.is_alive() and "error" not in box


def test_shutdown_then_go_write_fails_is_quiet(kit):  # noqa: F811
    """条件 8: 「始めてよい」を書く瞬間に閉窓が束を止め、その書き込みが失敗しても、例外は漏れず、二重の片付けで壊れない。"""
    from pathlib import Path

    holder: list = []
    exits: list = []
    results: list = []

    def spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
        Path(out_dir).mkdir(parents=True, exist_ok=True)
        (Path(out_dir) / "marker.txt").write_text("result", encoding="utf-8")
        c = FakeChild(job)

        class Hooked:
            closed = False

            def write(self_, text):  # noqa: ANN001, ANN202, N805
                results.append(m.shutdown(exit_fn=lambda: exits.append(1)))   # 閉窓が先に束を止める
                raise BrokenPipeError("子はもう居ない（偽物）")

            def flush(self_):  # noqa: ANN001, ANN202, N805
                pass

            def close(self_):  # noqa: ANN001, ANN202, N805
                self_.closed = True

        c.stdin = Hooked()
        kit.children.append(c)
        holder.append(c)
        return c

    m = kit.manager(spawn=spawn, job_factory=kit.fake_job_factory(), tree_pids=_tree(PIDS))
    kit.select(m)
    ok = m.start()                                             # 例外が出ないこと
    assert ok is False and m.state == STATE_A
    assert exits == [1] and results[0]["checked"] == "zero"
    assert m.current.outcome == OUTCOME_FAILED
    assert not (m.stems_root / "job1").exists()
    # 二度目の閉窓（二重の片付け）も壊れない
    again = m.shutdown(exit_fn=lambda: exits.append(2))
    assert exits == [1, 2] and again["checked"] == "none"
