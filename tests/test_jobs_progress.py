"""親の側（app/jobs.py）の M2-B3b: 進み具合の通知の採否・表示の中身・記録のファイル（計画 §1-5・§3-3・§4-1）。
あわせて、状態の表の全部のマス（M2-B1〜B3a で当たっていなかった物）を、7 つの状態のそれぞれで当てる。

子・束・時計は偽物。記録のファイルは pytest の一時フォルダの中だけに書く（本物の _work/logs/ には書かない）。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import support
from app import jobs
from app.jobs import (MSG_PROGRESS_CANCEL, MSG_PROGRESS_COMPUTE, MSG_PROGRESS_LOAD, MSG_PROGRESS_PREPARE,
                      MSG_PROGRESS_WRITE, STATE_A, STATE_B, STATE_C, STATE_D, STATE_G, STATE_R, STATE_S,
                      EventLog, FileSink, JobManager, JobRecord)
from jobs_support import FakeChild, done_line, failed_line, kit, notice_line, wait_decided  # noqa: F401  (kit は試験の道具)
from stemcore import config
from stemcore.progress import STAGE_COMPUTE, STAGE_PREPARE, STAGE_READY, STAGE_WRITE
from test_jobs_select_load import Clock, _in_state, _manager, _mp3, _to_b, _to_d

ALL_STATES = [STATE_A, STATE_S, STATE_B, STATE_C, STATE_D, STATE_R, STATE_G]


def compute_line(job: int, seq: int, done: int, total: int) -> str:
    return notice_line(job, seq, STAGE_COMPUTE, done=done, total=total)


def _b(kit, **kw):  # noqa: F811, ANN001, ANN003
    """B にした manager（ready は seq 1 で採り済み）。(manager, 今のジョブ, 偽の子)。"""
    m = _manager(kit, **kw)
    rec, child = _to_b(kit, m)
    assert rec.last_seq == 1
    return m, rec, child


def _dropped(m: JobManager) -> list[str]:
    return [e["reason"] for e in m.log.find("notice_dropped")]


# ---------------------------------------------------------------- 進み具合の採否（出来事 5・計画 §1-5 の 3 条件）
def test_progress_rules(kit):  # noqa: F811
    """3 つの条件（番号が同じ・状態が B・通し番号が大きい）のそれぞれが欠けた通知は、捨てられて記録に残る。"""
    m, rec, _child = _b(kit)

    def feed(line: str) -> None:
        m._handle_notice(rec, line)

    # 採る: prepare（seq 2）→ compute 0/4（seq 3）→ compute 1/4（seq 4）
    feed(notice_line(rec.job, 2, STAGE_PREPARE))
    assert (rec.view_stage, rec.last_seq) == (STAGE_PREPARE, 2)
    feed(compute_line(rec.job, 3, 0, 4))
    feed(compute_line(rec.job, 4, 1, 4))
    assert (rec.view_stage, rec.last_seq, rec.compute_done, rec.compute_total) == (STAGE_COMPUTE, 4, 1, 4)
    assert _dropped(m) == []

    def assert_unchanged(reason: str, line: str) -> None:
        keep = (rec.last_stage, rec.last_seq, rec.view_stage, rec.compute_done, rec.compute_total, m.state)
        n = len(m.log.find("notice_dropped"))
        feed(line)
        assert (rec.last_stage, rec.last_seq, rec.view_stage, rec.compute_done, rec.compute_total, m.state) == keep, line
        got = m.log.find("notice_dropped")
        assert len(got) == n + 1 and got[-1]["reason"] == reason, (reason, line, got[-1])

    # 通し番号が同じ・小さい物は捨てる（同じ行を 2 度読んだ）
    assert_unchanged("seq", compute_line(rec.job, 4, 2, 4))
    assert_unchanged("seq", compute_line(rec.job, 3, 3, 4))
    # prepare の後に、通し番号の小さい compute が来ても、段は戻らない／compute の後の古い prepare も戻さない
    assert_unchanged("seq", notice_line(rec.job, 2, STAGE_PREPARE))
    assert_unchanged("seq", notice_line(rec.job, 0, STAGE_WRITE))
    # ジョブの番号が違う行（前のジョブの遅れた行）
    assert_unchanged("job_mismatch", compute_line(rec.job + 1, 99, 3, 4))
    assert_unchanged("job_mismatch", compute_line(rec.job - 1, 99, 3, 4))
    # 形の合わない行
    assert_unchanged("not_json", "これは JSON ではない")
    assert_unchanged("not_json", "")
    assert_unchanged("no_keys", json.dumps({"job": rec.job, "stage": STAGE_WRITE}))
    assert_unchanged("no_keys", json.dumps([1, 2, 3]))
    assert_unchanged("bad_seq", json.dumps({"job": rec.job, "seq": "9", "stage": STAGE_WRITE}))
    assert_unchanged("bad_seq", json.dumps({"job": rec.job, "seq": True, "stage": STAGE_WRITE}))
    assert_unchanged("bad_seq", json.dumps({"job": rec.job, "seq": 9.5, "stage": STAGE_WRITE}))
    assert_unchanged("bad_stage", notice_line(rec.job, 9, "知らない段"))
    assert_unchanged("bad_stage", json.dumps({"job": rec.job, "seq": 9, "stage": None}))
    assert_unchanged("job_mismatch", json.dumps({"job": True, "seq": 9, "stage": STAGE_WRITE}))
    for bad in ({"done": 5, "total": 4}, {"done": -1, "total": 4}, {"done": 1, "total": 0},
                {"done": "1", "total": 4}, {"done": 1}, {"done": True, "total": 4}, {}):
        assert_unchanged("bad_fields", notice_line(rec.job, 9, STAGE_COMPUTE, **bad))

    # 通し番号が大きければ採る（飛んでもよい）
    feed(compute_line(rec.job, 10, 3, 4))
    assert (rec.last_seq, rec.compute_done) == (10, 3)
    feed(notice_line(rec.job, 11, STAGE_WRITE))
    assert (rec.view_stage, rec.last_seq) == (STAGE_WRITE, 11)
    # 計画 §4-1 の場合そのまま: prepare（seq 20）を採った後に、通し番号の小さい compute が来ても、段が戻らない
    feed(notice_line(rec.job, 20, STAGE_PREPARE))
    assert (rec.view_stage, rec.last_seq) == (STAGE_PREPARE, 20)
    assert_unchanged("seq", compute_line(rec.job, 15, 3, 4))
    assert rec.view_stage == STAGE_PREPARE


def test_progress_after_cancel_is_dropped(kit):  # noqa: F811
    """中止を頼んだ後（C）に読んだ通知は、大きい通し番号でも採らず、表示を替えない。捨てたことが記録に残る。"""
    m, rec, _child = _b(kit, cancel_clock_sec=support.tcfg()["outcome_wait_sec"])
    m._handle_notice(rec, compute_line(rec.job, 2, 0, 4))
    m._handle_notice(rec, compute_line(rec.job, 3, 1, 4))
    assert m.cancel(rec.job) and m.state == STATE_C
    before = (rec.last_seq, rec.compute_done, rec.view_stage)
    m._handle_notice(rec, compute_line(rec.job, 50, 4, 4))
    m._handle_notice(rec, notice_line(rec.job, 51, STAGE_WRITE))
    assert (rec.last_seq, rec.compute_done, rec.view_stage) == before
    assert _dropped(m) == ["state", "state"]
    snap = m.snapshot()
    assert snap["progress"]["text"] == MSG_PROGRESS_CANCEL and snap["progress"]["bar"] is None


@pytest.mark.parametrize("state", ALL_STATES)
def test_progress_rules_in_every_state(kit, state):  # noqa: F811
    """出来事 5 を、親の 7 つの状態のそれぞれで起こす。採るのは B だけ。B 以外（C は「捨てる」・他は「無し」）は、
    通し番号が大きく番号の合う通知でも、何も変えず、捨てたことを記録に残す。"""
    m, rec = _in_state(kit, state)
    if rec is None:  # A・S: 前のジョブの遅れた通知を想定する
        rec = JobRecord(job=7, in_path=Path("x.mp3"), out_dir=kit.stems / "job7")
    before = (rec.last_stage, rec.last_seq, rec.view_stage, rec.compute_done, m.state)
    m._handle_notice(rec, compute_line(rec.job, 500, 2, 4))
    if state == STATE_B:
        assert (rec.last_seq, rec.view_stage, rec.compute_done) == (500, STAGE_COMPUTE, 2)
        assert _dropped(m) == []
    else:
        assert (rec.last_stage, rec.last_seq, rec.view_stage, rec.compute_done, m.state) == before
        assert _dropped(m) == ["not_current" if state in (STATE_A, STATE_S) else "state"], (state, m.log.entries)


def test_progress_through_the_pipe(kit):  # noqa: F811
    """通知が子の出力の管から係を通って表示に届く（採否の規則を、本番の経路で 1 回通す）。遅れた古い行は表示を戻さない。"""
    m, rec, child = _b(kit)
    clock: Clock = m._clock  # type: ignore[assignment]
    child.stdout.feed(notice_line(rec.job, 2, STAGE_PREPARE))
    child.stdout.feed(compute_line(rec.job, 3, 0, 4))
    clock.t += 10
    child.stdout.feed(compute_line(rec.job, 4, 2, 4))
    child.stdout.feed(compute_line(rec.job, 3, 0, 4))   # 古い行（前の行の読み直し）
    child.stdout.feed(compute_line(rec.job + 1, 9, 3, 4))  # 別のジョブの行
    deadline = support.tcfg()["outcome_wait_sec"]
    assert _wait_until(lambda: len(m.log.find("notice_dropped")) == 2, deadline), m.log.entries
    snap = m.snapshot()
    assert snap["progress"]["bar"] == 0.5 and snap["progress"]["text"] == MSG_PROGRESS_COMPUTE
    assert _dropped(m) == ["seq", "job_mismatch"]
    child.finish(0, [done_line(rec.job, seq=5)])
    wait_decided(rec)
    assert m.state == STATE_D


def _wait_until(pred, limit: float) -> bool:  # noqa: ANN001
    import time
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(config.load()["tests"]["listener_poll_sec"])
    return pred()


# ---------------------------------------------------------------- 表示の中身（計画 §1-5 の表の 6 行）
def test_progress_view(kit):  # noqa: F811
    """表の B の行（prepare 前・prepare・compute 0/N・compute k/N・write）を、偽の時計で 1 行ずつ。
    C・D の行は test_progress_view_c_d_and_others。
    棒・文・経過・残りの目安が表のとおり。残りは「compute 0/N を採ってからの秒 ×（N − k）÷ k」。"""
    m, rec, _child = _b(kit)
    clock: Clock = m._clock  # type: ignore[assignment]
    t0 = clock.t

    def view() -> dict:
        snap = m.snapshot()
        assert snap["state"] == STATE_B
        return snap["progress"]

    # B・まだ prepare が来ない: 棒 0・「曲を読み取っています」・経過あり・残り出さない
    v = view()
    assert (v["bar"], v["text"], v["elapsed_sec"], v["remaining_sec"], v["remaining_text"]) == (
        0.0, MSG_PROGRESS_PREPARE, 0.0, None, None)
    clock.t = t0 + 7                      # 通知が無い間も経過は進む
    v = view()
    assert v["elapsed_sec"] == 7 and v["elapsed_text"] == "経過 0 分 7 秒" and v["bar"] == 0.0

    # B・prepare
    m._handle_notice(rec, notice_line(rec.job, 2, STAGE_PREPARE))
    clock.t = t0 + 20
    v = view()
    assert (v["bar"], v["text"], v["elapsed_sec"], v["remaining_text"]) == (0.0, MSG_PROGRESS_PREPARE, 20, None)

    # B・compute 0/N（t0 + 20 に採る）: 棒 0・「分離しています」・残り出さない
    m._handle_notice(rec, compute_line(rec.job, 3, 0, 10))
    clock.t = t0 + 25
    v = view()
    assert (v["bar"], v["text"], v["elapsed_sec"], v["remaining_sec"], v["remaining_text"]) == (
        0.0, MSG_PROGRESS_COMPUTE, 25, None, None)

    # B・compute 1/10（compute 0 から 10 秒後）: 残り = 10 × 9 ÷ 1 = 90 秒 = 1 分 30 秒
    clock.t = t0 + 30
    m._handle_notice(rec, compute_line(rec.job, 4, 1, 10))
    v = view()
    assert v["bar"] == pytest.approx(0.1) and v["text"] == MSG_PROGRESS_COMPUTE
    assert v["remaining_sec"] == pytest.approx(90) and v["remaining_text"] == "残り およそ 1 分 30 秒"
    assert v["elapsed_sec"] == 30

    # B・compute 5/10（compute 0 から 50 秒後）: 残り = 50 × 5 ÷ 5 = 50 秒。問い合わせの間にも残りは時計で動く
    clock.t = t0 + 70
    m._handle_notice(rec, compute_line(rec.job, 5, 5, 10))
    v = view()
    assert v["bar"] == 0.5 and v["remaining_sec"] == pytest.approx(50) and v["remaining_text"] == "残り およそ 0 分 50 秒"
    clock.t = t0 + 80                     # 通知が来ないまま 10 秒たつ → 残りの見積もりは時計から作り直す
    assert view()["remaining_sec"] == pytest.approx(60)

    # B・write: 棒 100%・「書き出しています」・残り出さない
    m._handle_notice(rec, notice_line(rec.job, 6, STAGE_WRITE))
    v = view()
    assert (v["bar"], v["text"], v["remaining_sec"], v["remaining_text"]) == (1.0, MSG_PROGRESS_WRITE, None, None)
    assert v["elapsed_sec"] == 80 and v["elapsed_text"] == "経過 1 分 20 秒"


def test_progress_view_without_compute_zero(kit):  # noqa: F811
    """`compute 0/N` を採っていない（捨てた・来なかった）まま k ≥ 1 が来たら、残りは出さない（元の時刻が無い）。"""
    m, rec, _child = _b(kit)
    m._handle_notice(rec, compute_line(rec.job, 2, 3, 10))
    v = m.snapshot()["progress"]
    assert v["bar"] == pytest.approx(0.3) and v["remaining_sec"] is None and v["remaining_text"] is None


def test_progress_view_c_d_and_others(kit):  # noqa: F811
    """C は「中止しています」だけ（棒・経過・残りを出さない）、D は「読み込んでいます」だけ。A・S・R・G は表示なし。"""
    for state, text in ((STATE_C, MSG_PROGRESS_CANCEL), (STATE_D, MSG_PROGRESS_LOAD)):
        m, _rec = _in_state(kit, state)
        p = m.snapshot()["progress"]
        assert p == {"bar": None, "text": text, "elapsed_sec": None, "elapsed_text": None,
                     "remaining_sec": None, "remaining_text": None}, (state, p)
    for state in (STATE_A, STATE_S, STATE_R, STATE_G):
        m, _rec = _in_state(kit, state)
        assert m.snapshot()["progress"] is None, state


# ---------------------------------------------------------------- 問い合わせの返事の job（B3a の穴 2）
@pytest.mark.parametrize("state", ALL_STATES)
def test_snapshot_job_by_state(kit, state):  # noqa: F811
    """job は、ジョブがある状態（B・C・D・R・G）で今のジョブの番号。A・S では None（前のジョブの番号を返さない）。"""
    m, rec = _in_state(kit, state)
    snap = m.snapshot()
    assert snap["state"] == state
    if state in (STATE_B, STATE_C, STATE_D, STATE_R, STATE_G):
        assert snap["job"] == rec.job
    else:
        assert snap["job"] is None
    assert set(snap) == {"state", "job", "error", "notice", "select_id", "progress"}


def test_snapshot_job_after_reselect_and_failure(kit, tmp_path):  # noqa: F811
    """R から選び直して S になったとき・失敗で A に戻ったときも、前のジョブの番号を返さない。"""
    m, rec = _in_state(kit, STATE_R)
    assert m.snapshot()["job"] == rec.job
    assert m.select(_mp3(tmp_path, "again.mp3"))["accepted"]
    snap = m.snapshot()
    assert snap["state"] == STATE_S and snap["job"] is None
    assert m.current is rec  # 内部は覚えている（画面へ返さないだけ）
    # 起こすのに失敗して A に戻る
    m2 = _manager(kit, spawn=_failing_spawn)
    kit.select(m2)
    assert m2.start() is False
    snap = m2.snapshot()
    assert snap["state"] == STATE_A and snap["job"] is None and snap["error"]


def _failing_spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
    raise OSError("起こせない（偽物）")


# ---------------------------------------------------------------- 記録のファイル（受け入れ条件 7）
def _read_log(path: Path) -> list[dict]:
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines()]


def test_log_file_keeps_dropped_notices_and_reports(kit, tmp_path):  # noqa: F811
    """捨てた通知・捨てた返事が、記録のファイルに 1 行 1 件の JSON で残る（時刻つき）。メモリーの記録と同じ中身。"""
    logs = tmp_path / "logs"
    m = _manager(kit, log=EventLog(sink=FileSink(logs)))
    kit.select(m)
    assert m.start()
    rec, child = m.current, kit.children[-1]
    # 通知の捨て 3 種（通し番号が戻る・別のジョブの番号・壊れた行）
    m._handle_notice(rec, compute_line(rec.job, 2, 1, 4))
    m._handle_notice(rec, compute_line(rec.job, 2, 2, 4))
    m._handle_notice(rec, compute_line(rec.job + 9, 30, 2, 4))
    m._handle_notice(rec, "壊れた行 {")
    child.finish(0, [done_line(rec.job, seq=3)])
    wait_decided(rec)
    assert m.state == STATE_D
    # 返事の捨て 3 種（別のジョブの番号・形が違う・2 度目）と、採る 1 回
    assert m.report_load(rec.job + 5, True) is False
    assert m.report_load(rec.job, "yes") is False
    assert m.report_load(rec.job, True) is True
    assert m.report_load(rec.job, True) is False
    # 中止の後の通知（2 つ目のジョブ）
    assert m.select(_mp3(tmp_path, "second.mp3"))["accepted"]
    assert m.start()
    rec2 = m.current
    assert m.cancel(rec2.job)
    m._handle_notice(rec2, compute_line(rec2.job, 40, 4, 4))

    lines = _read_log(logs / config.load()["app"]["log_file"])
    assert all("t" in e and "event" in e for e in lines)
    assert [e["event"] for e in lines] == [e["event"] for e in m.log.entries]  # 書き出しに欠けが無い
    ndrop = [(e["job"], e["reason"]) for e in lines if e["event"] == "notice_dropped"]
    assert ndrop == [(rec.job, "seq"), (rec.job, "job_mismatch"), (rec.job, "not_json"), (rec2.job, "state")], ndrop
    ldrop = [(e["reason"], e["job"]) for e in lines if e["event"] == "load_report_dropped"]
    assert ldrop == [("job_mismatch", rec.job + 5), ("bad_report", rec.job), ("duplicate", rec.job)], ldrop
    # 状態の移り・採った返事・結果も残る
    names = [e["event"] for e in lines]
    for want in ("job_start", "state", "outcome", "load_report", "select_accepted", "progress_stage"):
        assert want in names, want
    print("記録のファイルの該当の行:")
    for e in lines:
        if e["event"] in ("notice_dropped", "load_report_dropped"):
            print(json.dumps(e, ensure_ascii=False))


def test_log_file_failed_job_keeps_child_stderr(kit, tmp_path):  # noqa: F811
    """失敗の終わり方と、原因の文・子の標準エラーの末尾が、ファイルに残る（後から原因を追える）。"""
    logs = tmp_path / "logs"

    class ErrChild(FakeChild):
        def stderr_tail(self) -> list[str]:
            return ["Traceback (偽物)", "ValueError: 偽物の失敗"]

    def spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
        c = ErrChild(job)
        kit.children.append(c)
        return c

    m = _manager(kit, spawn=spawn, log=EventLog(sink=FileSink(logs)))
    kit.select(m)
    assert m.start()
    rec, child = m.current, kit.children[-1]
    child.finish(1, [failed_line(rec.job, "原因の文（偽物）")])
    wait_decided(rec)
    lines = _read_log(logs / config.load()["app"]["log_file"])
    out = [e for e in lines if e["event"] == "outcome"][-1]
    assert out["outcome"] == "failed" and out["message"] == "原因の文（偽物）"
    tail = [e for e in lines if e["event"] == "child_stderr_tail"]
    assert tail and tail[-1]["lines"][-1] == "ValueError: 偽物の失敗"


def test_log_file_stays_small(tmp_path):
    """大きさの上限を超えたら 1 つ前の世代へ回し、古い世代は 1 つだけ残す。主のファイルは上限に近い大きさで止まる。"""
    cap = support.tcfg()["log_rotate_cap_bytes"]
    sink = FileSink(tmp_path / "logs", name="x.jsonl", max_bytes=cap)
    for i in range(support.tcfg()["log_rotate_writes"]):
        sink({"event": "e", "i": i, "pad": "あ" * 10})
    main, old = tmp_path / "logs" / "x.jsonl", tmp_path / "logs" / "x.jsonl.1"
    assert main.is_file() and old.is_file()
    assert sorted(p.name for p in (tmp_path / "logs").iterdir()) == ["x.jsonl", "x.jsonl.1"]
    one_line = len(json.dumps({"t": "2026-12-15T00:00:00.000", "event": "e", "i": 199, "pad": "あ" * 10},
                              ensure_ascii=False).encode("utf-8")) + 1
    assert main.stat().st_size <= cap + one_line and old.stat().st_size <= cap + one_line
    assert _read_log(main)[-1]["i"] == support.tcfg()["log_rotate_writes"] - 1  # 新しい行は残る
    assert all(e["i"] != 0 for e in _read_log(main) + _read_log(old))  # 古い行は消える


def test_log_failure_does_not_stop_parent(kit, tmp_path):  # noqa: F811
    """書き出しが失敗しても（置き場が作れない・書く関数が例外）、親の処理は止まらない。窓を閉じる処理は親の終了まで進む（H5）。"""
    blocker = tmp_path / "afile"
    blocker.write_text("ファイルがあって、その下にフォルダを作れない", encoding="utf-8")

    def boom(entry: dict) -> None:
        raise RuntimeError("書けない（偽物）")

    for sink in (FileSink(blocker / "logs"), boom):
        m = _manager(kit, log=EventLog(sink=sink))
        kit.select(m)
        assert m.start()
        rec, child = m.current, kit.children[-1]
        m._handle_notice(rec, "壊れた行")                 # 記録を書く（失敗する）が、通知の処理は進む
        child.finish(0, [done_line(rec.job, seq=2)])
        wait_decided(rec)
        assert m.state == STATE_D
        called: list[int] = []
        res = m.shutdown(exit_fn=lambda: called.append(1))
        assert called == [1] and res["checked"] == "none"
        assert m.log.find("shutdown")                   # メモリーには残る


# ---------------------------------------------------------------- 入口 for_app の記録の置き場
def test_for_app_writes_log_file(kit, tmp_path):  # noqa: F811
    """製品の入口は、起動の記録（app_start・startup_clean）をファイルへ書く。置き場は引数で替えられる。"""
    stems = tmp_path / "stems"
    (stems / "job9").mkdir(parents=True)
    m = JobManager.for_app(stems_root=stems, logs_dir=tmp_path / "logs")
    lines = _read_log(tmp_path / "logs" / config.load()["app"]["log_file"])
    assert [e["event"] for e in lines] == ["app_start", "startup_clean"]
    assert lines[1]["removed"] == 1 and isinstance(lines[0]["pid"], int)
    assert isinstance(m.log, EventLog)


def test_for_app_default_dir_and_plain_manager_is_memory_only(monkeypatch, tmp_path):
    """既定の置き場は設定の logs_dir（本物の _work/logs）。引数なしの JobManager() はファイルへ書かない。
    `log` を渡した for_app も、ファイルを作らない。"""
    assert jobs.configured_logs_dir() == config.REPO_ROOT / "_work" / "logs"
    assert JobManager().log._sink is None
    seen: list[Path] = []
    monkeypatch.setattr(jobs, "_app_logs_dir", lambda: seen.append(tmp_path / "d") or tmp_path / "d")
    m = JobManager.for_app(stems_root=tmp_path / "s")
    assert seen == [tmp_path / "d"] and m.log._sink is not None
    assert (tmp_path / "d" / config.load()["app"]["log_file"]).is_file()
    own = EventLog()
    seen.clear()
    assert JobManager.for_app(stems_root=tmp_path / "s", log=own).log is own and seen == []


# ---------------------------------------------------------------- 状態の表の、まだ当たっていなかったマス（受け入れ条件 8）
@pytest.mark.parametrize("state", ALL_STATES)
def test_grid_start_cancel_load_clock_every_state(kit, state):  # noqa: F811
    """出来事 3（分離）・4（中止）・17（60 秒）を 7 つの状態のそれぞれで起こす。表で「不可」「無し」のマスは、何も変えない
    （3 は S だけ受ける・4 は B だけ受ける・17 は D だけ。B の 4 は test_outcome_four_orders）。
    出来事 8（中止が済む）は、終わり方が決まった後の D・R・G で、遅れて来た中止の時計が何も変えないことだけをここで当てる
    （A・S・B には時計が無い。C は test_cancel_paths）。"""
    m, rec = _in_state(kit, state)
    kids = len(kit.children)
    before = (m.state, m.error_text, m.notice_text, m.job_counter, m.select_id)
    # 出来事 3: S 以外は断る（B・C を含む）
    if state != STATE_S:
        assert m.start() is False
        assert len(kit.children) == kids
    # 出来事 4: B だけ受ける。今のジョブの番号を付けても、B 以外は断る（C を含む）
    if state != STATE_B:
        assert m.cancel(rec.job if rec else 1) is False
    # 出来事 17: 時間が大きく進んでも、D 以外は動かない
    m._clock.t += 10 * config.load()["app"]["load_wait_sec"]
    snap = m.snapshot()
    if state == STATE_D:
        assert snap["state"] == STATE_A and snap["error"] == jobs.MSG_LOAD_TIMEOUT
        return
    if state != STATE_B:
        assert (m.state, m.error_text, m.notice_text, m.job_counter, m.select_id) == before
    else:
        assert m.state == STATE_B  # 出来事 17 は B を動かさない（B の中止は test_outcome_four_orders）
    # 出来事 8: 中止の時計は `cancel()` が B→C にした後にしか起こされない（A・S・B には時計が無い。構造による。
    # 成功が先に決まった後の中止が時計を起こさないことは test_cancel_ignored_after_success_keeps_no_clock）。
    # D・R・G は終わり方が決まった後なので、遅れて時計が来ても何も変えない。
    if rec is not None and state not in (STATE_B, STATE_C):
        # D・R・G は、終わり方が決まった後。遅れて時計が来ても、何も変えない
        assert rec.done.is_set()
        m._cancel_clock(rec)
        assert (m.state, m.error_text, m.notice_text) == before[:3]


@pytest.mark.parametrize("state", ALL_STATES)
def test_grid_shutdown_every_state(kit, state):  # noqa: F811
    """出来事 16（窓を閉じる）を、7 つの状態のそれぞれで。どの状態でも、最後に親を終わらせる関数が 1 回呼ばれる。
    束がある B・C は 0 本を確かめ、止まらない G は確かめられないと記録し、束が無い A・S・D・R は何もしない。"""
    m, _rec = _in_state(kit, state)
    called: list[int] = []
    res = m.shutdown(exit_fn=lambda: called.append(1))
    assert called == [1]
    want = {STATE_B: "zero", STATE_C: "zero", STATE_G: "not_confirmed"}.get(state, "none")
    assert res["checked"] == want, (state, res)


def test_only_ready_is_taken_while_starting(kit):  # noqa: F811
    """起こしている途中（状態はまだ S）は「用意できた」だけを採る。その前に別の段の通知が来ても採らず、
    表示の元（view_stage）に入らず、捨てたことが記録に残る。「用意できた」が来れば、始められる。"""
    def spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
        c = FakeChild(job, ready=False)
        c.stdout.feed(compute_line(job, 1, 2, 4))          # 順番を破った通知（用意できたの前）
        c.stdout.feed(notice_line(job, 2, STAGE_READY))
        kit.children.append(c)
        return c

    m = _manager(kit, spawn=spawn)
    kit.select(m)
    assert m.start(), m.log.entries
    rec = m.current
    assert _dropped(m) == ["state"] and (rec.view_stage, rec.compute_done) == (None, 0)
    assert rec.last_seq == 2
