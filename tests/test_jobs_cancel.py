"""親の側（app/jobs.py）の M2-B2: 中止の時計・窓を閉じるとき・成功の前の結果の検査（計画 §1-4・§3-3・§4-1）。

子・束は偽物（出力の行・終了・本数を試験が決める。時間に頼らない）。本物の子と ffmpeg は test_jobs_real.py。
待ち時間などの数は config/default.toml の [tests] から読む。
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

import support
from app import jobs
from app.jobs import (MSG_CANCELLED, MSG_RESULT_INVALID, MSG_STUCK, OUTCOME_CANCELLED, OUTCOME_FAILED,
                      OUTCOME_STUCK, OUTCOME_SUCCESS, STATE_A, STATE_B, STATE_C, STATE_D, STATE_G,
                      validate_result)
from jobs_support import FakeJob, done_line, failed_line, kit, wait_decided  # noqa: F401  (kit は試験の道具)
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path


def _started(kit, *, clock: float, zero_on_terminate: bool = True, **kw):  # noqa: F811, ANN001, ANN003
    """B まで進めたジョブ。clock は中止の時計の時間。"""
    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(zero_on_terminate=zero_on_terminate),
                    cancel_clock_sec=clock, **kw)
    kit.select(m)
    assert m.start(), (m.snapshot(), m.log.entries)
    return m, m.current, kit.children[-1], kit.jobs[-1]


def _long_clock() -> float:
    """時計を、係が先に決める場面では鳴らさないための長い時間（係が決めれば時計は止まる）。"""
    return support.tcfg()["outcome_wait_sec"]


def _wait_log(m, event: str) -> None:  # noqa: ANN001
    """記録に出来事が書かれるのを待つ（決まらなければ失敗）。"""
    import time
    limit = support.tcfg()["outcome_wait_sec"]
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if m.log.find(event):
            return
        time.sleep(support.tcfg()["listener_poll_sec"])
    pytest.fail(f"{limit} 秒たっても記録に {event} が書かれなかった: {m.log.entries}", pytrace=False)


# ---------------------------------------------------------------- 中止（§1-4 の C の 4 行）
def test_cancel_paths(kit):  # noqa: F811
    """C の 4 行: 係が先に 0 本を見る→中止／係が見たが 0 本でない→決めない／時計で 0 本→中止／時計で 0 本でない→G。"""
    # 1. 係が先に 0 本を見る → 中止（時計は鳴らさない）。フォルダを消す
    m, rec, child, job = _started(kit, clock=_long_clock())
    assert m.cancel(rec.job) and m.state == STATE_C and job.terminated == 1
    child.finish(1)
    wait_decided(rec)
    assert (rec.outcome, m.state, m.notice_text) == (OUTCOME_CANCELLED, STATE_A, MSG_CANCELLED)
    assert not rec.out_dir.exists()
    assert not m.log.find("cancel_clock_fired")

    # 2. 係が子の終了を見たが、束が 0 本でない → 決めない（C のまま）。時計が決める（G）
    m, rec, child, job = _started(kit, clock=_long_clock(), zero_on_terminate=False)
    assert m.cancel(rec.job)
    child.finish(1)
    _wait_log(m, "decide_deferred")
    assert (rec.outcome, m.state) == (None, STATE_C) and rec.out_dir.exists() and not rec.done.is_set()
    m._decide(rec, exit_code=None, exited=False, eof=False, zero=m._zero_now(rec), from_clock=True)  # 時計の側の入口
    assert (rec.outcome, m.state, m.error_text) == (OUTCOME_STUCK, STATE_G, MSG_STUCK)
    wait_decided(rec)

    # 3. 時計で 0 本 → 中止（子は終わらない。時計だけが決める）。フォルダを消す。後から子が終わっても変わらない
    m, rec, child, job = _started(kit, clock=support.tcfg()["fake_exit_wait_sec"])
    assert m.cancel(rec.job)
    wait_decided(rec)
    assert (rec.outcome, m.state, m.notice_text) == (OUTCOME_CANCELLED, STATE_A, MSG_CANCELLED)
    assert m.log.find("cancel_clock_fired")[0]["zero"] is True
    assert not rec.out_dir.exists()
    child.finish(0, [done_line(rec.job)])
    _wait_log(m, "outcome_ignored")
    assert (rec.outcome, m.state, m.notice_text) == (OUTCOME_CANCELLED, STATE_A, MSG_CANCELLED)

    # 4. 時計で 0 本でない → G（成功・中止・失敗のどれにもしない）。触らない。後から子が正常に終わっても変わらない
    m, rec, child, job = _started(kit, clock=support.tcfg()["fake_exit_wait_sec"], zero_on_terminate=False)
    assert m.cancel(rec.job)
    wait_decided(rec)
    assert (rec.outcome, m.state, m.error_text) == (OUTCOME_STUCK, STATE_G, MSG_STUCK)
    assert m.log.find("cancel_clock_fired")[0]["zero"] is False
    assert rec.out_dir.exists() and job.closed is False  # 触らない・束も手放さない
    child.finish(0, [done_line(rec.job)])
    _wait_log(m, "outcome_ignored")
    assert (rec.outcome, m.state, m.error_text) == (OUTCOME_STUCK, STATE_G, MSG_STUCK)
    assert rec.out_dir.exists() and job.closed is False


def test_cancel_clock_stops_when_decided_first(kit):  # noqa: F811
    """係が先に決めたら、時計は何もせずに終わる（時計の係が残らない）。"""
    m, rec, child, job = _started(kit, clock=_long_clock())
    assert m.cancel(rec.job)
    clock = [t for t in threading.enumerate() if t.name == f"job{rec.job}-cancel-clock"]
    assert len(clock) == 1
    child.finish(1)
    wait_decided(rec)
    clock[0].join(support.tcfg()["listener_join_sec"])
    assert not clock[0].is_alive()


def test_cancel_ignored_after_success_keeps_no_clock(kit):  # noqa: F811
    """成功が先に決まった後の中止は何もしない。時計も起こさない。"""
    m, rec, child, job = _started(kit, clock=_long_clock())
    child.finish(0, [done_line(rec.job)])
    wait_decided(rec)
    assert m.cancel(rec.job) is False
    assert not [t for t in threading.enumerate() if t.name == f"job{rec.job}-cancel-clock"]


# ---------------------------------------------------------------- 窓を閉じるとき（H5）
class _RaisingJob(FakeJob):
    """束の偽物: 強制終了や問い合わせが、OSError でない例外で失敗する。"""

    def terminate(self, exit_code: int = 1) -> None:
        self.terminated += 1
        raise RuntimeError("束が壊れている（偽物）")


class _QueryFailJob(FakeJob):
    def active_count(self) -> int:
        raise OSError("問い合わせに失敗（偽物）")


def _shutdown(m, **kw):  # noqa: ANN001, ANN003
    called: list[int] = []
    result = m.shutdown(exit_fn=lambda: called.append(1), **kw)
    return result, called


def test_shutdown_sequence(kit):  # noqa: F811
    """窓を閉じるとき: 束が無い／5 秒以内に 0 本／5 秒で確かめられない／起こしている途中。それぞれ、錠を待たずに親を終わらせる
    所まで進み、記録に確かめの結果が書かれる。片付け・記録が失敗しても同じ（H5）。"""
    # a. 束が無い（A）
    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory())
    result, called = _shutdown(m)
    assert called == [1] and result["checked"] == "none"
    assert m.log.find("shutdown")[0]["checked"] == "none"

    # b. 束があり、0 本（B）: 済んでいないジョブの結果のフォルダを消す
    m, rec, child, job = _started(kit, clock=_long_clock())
    result, called = _shutdown(m)
    assert called == [1] and (result["checked"], result["dir_removed"]) == ("zero", True)
    assert job.terminated >= 1 and not rec.out_dir.exists()
    assert m.log.find("shutdown")[0]["checked"] == "zero" and m.log.find("shutdown")[0]["job"] == rec.job

    # c. 束があり、0 本を確かめられない（B。G も同じ）: フォルダには触らない
    m, rec, child, job = _started(kit, clock=_long_clock(), zero_on_terminate=False)
    result, called = _shutdown(m)
    assert called == [1] and result["checked"] == "not_confirmed"
    assert rec.out_dir.exists()
    assert m.log.find("shutdown")[0]["checked"] == "not_confirmed"

    # c2. 止められなかった（G）の後に閉じる: もう一度止めて、確かめられればフォルダを消す
    m, rec, child, job = _started(kit, clock=support.tcfg()["fake_exit_wait_sec"], zero_on_terminate=False)
    assert m.cancel(rec.job)
    wait_decided(rec)
    assert m.state == STATE_G
    job.active = 0  # 後から止まった
    result, called = _shutdown(m)
    assert called == [1] and result["checked"] == "zero" and not rec.out_dir.exists()

    # d. 起こしている途中（子を起こす所で止まっている。錠は start が持っている）: 錠を待たずに進む
    gate = threading.Event()
    inner = kit.fake_spawn()

    def slow_spawn(in_path, out_dir, job_no):  # noqa: ANN001, ANN202
        assert gate.wait(support.tcfg()["outcome_wait_sec"])
        return inner(in_path, out_dir, job_no)

    m = kit.manager(spawn=slow_spawn, job_factory=kit.fake_job_factory())
    kit.select(m)
    starter = threading.Thread(target=m.start, daemon=True)
    starter.start()
    try:
        deadline_ok = _wait_starting(m)
        assert deadline_ok, "start が起こす所まで進まなかった"
        done: list[dict] = []
        worker = threading.Thread(target=lambda: done.append(_shutdown(m)[0]), daemon=True)
        worker.start()
        worker.join(support.tcfg()["shutdown_lock_wait_sec"])
        assert not worker.is_alive(), "起こしている途中で、窓を閉じる処理が錠を待った"
        assert done[0]["checked"] == "none" and done[0]["starting"] is True
        assert m.log.find("shutdown")[0]["starting"] is True
    finally:
        gate.set()
        starter.join(support.tcfg()["outcome_wait_sec"])

    # e. 前のジョブが成功で終わっている（D）: 束は手放し済み。結果は残す
    m, rec, child, job = _started(kit, clock=_long_clock())
    child.finish(0, [done_line(rec.job)])
    wait_decided(rec)
    assert m.state == STATE_D
    result, called = _shutdown(m)
    assert called == [1] and result["checked"] == "none" and rec.out_dir.exists()


def _wait_starting(m) -> bool:  # noqa: ANN001
    import time
    deadline = time.monotonic() + support.tcfg()["outcome_wait_sec"]
    while time.monotonic() < deadline:
        if m._starting:
            return True
        time.sleep(support.tcfg()["listener_poll_sec"])
    return False


def test_shutdown_does_not_wait_for_lock(kit):  # noqa: F811
    """別の係が錠を持ったままでも（B）、窓を閉じる処理は錠を待たずに、親を終わらせる所まで進む。"""
    m, rec, child, job = _started(kit, clock=_long_clock())
    held, release = threading.Event(), threading.Event()

    def hold() -> None:
        with m.lock:
            held.set()
            release.wait(support.tcfg()["outcome_wait_sec"])

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert held.wait(support.tcfg()["outcome_wait_sec"])
    try:
        out: list[dict] = []
        worker = threading.Thread(target=lambda: out.append(_shutdown(m)[0]), daemon=True)
        worker.start()
        worker.join(support.tcfg()["shutdown_lock_wait_sec"])
        assert not worker.is_alive(), "錠を持った係がいる間、窓を閉じる処理が待たされた"
        assert out[0]["checked"] == "zero"
    finally:
        release.set()
        holder.join(support.tcfg()["listener_join_sec"])


def test_shutdown_always_reaches_exit(kit, monkeypatch):  # noqa: F811
    """H5: 束の強制終了が OSError 以外で落ちる・問い合わせが失敗し続ける・フォルダを消せない・記録の書き出しが落ちる、
    のどれでも、親を終わらせる関数は 1 回だけ呼ばれる。"""
    # 束の強制終了が例外で落ちる
    m = kit.manager(spawn=kit.fake_spawn(), job_factory=lambda: _RaisingJob(), cancel_clock_sec=_long_clock())
    kit.select(m)
    assert m.start()
    result, called = _shutdown(m)
    assert called == [1] and result["checked"] == "not_confirmed"
    assert m.log.find("terminate_failed")

    # 束の問い合わせが失敗し続ける
    m = kit.manager(spawn=kit.fake_spawn(), job_factory=lambda: _QueryFailJob(), cancel_clock_sec=_long_clock())
    kit.select(m)
    assert m.start()
    result, called = _shutdown(m)
    assert called == [1] and result["checked"] == "not_confirmed"
    assert m.log.find("active_query_failed")

    # 0 本を確かめたが、フォルダを消せない
    m, rec, child, job = _started(kit, clock=_long_clock())

    def boom(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise PermissionError("消せない（偽物）")

    monkeypatch.setattr(jobs.shutil, "rmtree", boom)
    result, called = _shutdown(m)
    assert called == [1] and result["checked"] == "zero" and result["dir_removed"] is False
    assert m.log.find("result_dir_remove_failed")
    monkeypatch.undo()

    # 記録の書き出し先が落ちる（記録の失敗で止まらない）
    def bad_sink(entry: dict) -> None:
        raise OSError("記録を書けない（偽物）")

    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(), cancel_clock_sec=_long_clock(),
                    log=jobs.EventLog(sink=bad_sink))
    kit.select(m)
    assert m.start()
    result, called = _shutdown(m)
    assert called == [1] and result["checked"] == "zero"

    # 記録の係そのものが例外で落ちても（write が投げる）、親を終わらせる
    class _BrokenLog:
        def write(self, event: str, **fields) -> None:  # noqa: ANN003
            raise RuntimeError("記録の係が壊れている（偽物）")

        def find(self, event: str) -> list:
            return []

    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory())
    m.log = _BrokenLog()  # type: ignore[assignment]
    result, called = _shutdown(m)
    assert called == [1]

    # 片付けの全体が想定外の例外で落ちても、親を終わらせる
    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory())

    def broken_steps() -> dict:
        raise ValueError("想定外（偽物）")

    m._shutdown_steps = broken_steps  # type: ignore[method-assign]
    result, called = _shutdown(m)
    assert called == [1] and "error" in result


# ---------------------------------------------------------------- 成功の前の結果の検査（§3-3）
def _write_result(out_dir: Path, job: int, samples: int, *, meta: dict | str | None = None,
                  wav_bytes: dict[str, int] | None = None) -> None:
    """結果のフォルダの偽物。WAV は、検査が見る「大きさ」だけを満たす中身の無いファイル。"""
    from stemcore import config
    out_dir.mkdir(parents=True, exist_ok=True)
    need = samples * config.load()["audio"]["channels"] * jobs._BYTES_PER_SAMPLE
    for name in STEM_NAMES:
        size = (wav_bytes or {}).get(name, need)
        stem_path(out_dir, name).write_bytes(b"\0" * size)
    if meta is None:
        meta = {"job": job, "samples": samples}
    (out_dir / META_NAME).write_text(meta if isinstance(meta, str) else json.dumps(meta), encoding="utf-8")


def _finish_with(kit, *, prepare, lines=None, code: int = 0):  # noqa: F811, ANN001, ANN201
    """検査つきの管理役で 1 ジョブを流す。prepare(rec) が結果のフォルダを整え、子が終わる。"""
    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(), validate=validate_result)
    kit.select(m)
    assert m.start(), (m.snapshot(), m.log.entries)
    rec, child = m.current, kit.children[-1]
    prepare(rec)
    child.finish(code, lines(rec) if lines else [done_line(rec.job)])
    wait_decided(rec)
    return m, rec


def _samples() -> int:
    return support.tcfg()["validate_samples"]


def test_finish_validation(kit):  # noqa: F811
    """終了コード 0 でも失敗になる場合を 1 つずつ。成功の場合と、子の原因文つきの失敗の場合も。"""
    # 合格: 成功 →D。フォルダを残す
    m, rec = _finish_with(kit, prepare=lambda r: _write_result(r.out_dir, r.job, _samples()))
    assert (rec.outcome, m.state, m.error_text) == (OUTCOME_SUCCESS, STATE_D, None) and rec.out_dir.exists()

    def meta_job(v):  # noqa: ANN001, ANN202
        return lambda r: _write_result(r.out_dir, r.job, _samples(), meta={"job": v, "samples": _samples()})

    def wav_small(r):  # noqa: ANN001, ANN202
        need = _samples() * 2 * jobs._BYTES_PER_SAMPLE
        _write_result(r.out_dir, r.job, _samples(), wav_bytes={"bass": need - 1})

    def wav_missing(r):  # noqa: ANN001, ANN202
        _write_result(r.out_dir, r.job, _samples())
        stem_path(r.out_dir, "drums").unlink()

    def no_meta(r):  # noqa: ANN001, ANN202
        _write_result(r.out_dir, r.job, _samples())
        (r.out_dir / META_NAME).unlink()

    cases = {
        "meta.json が無い": (no_meta, "meta.json がありません"),
        "meta.json が読めない": (lambda r: _write_result(r.out_dir, r.job, _samples(), meta="{壊れた"),
                              "meta.json を読めません"),
        "ジョブの番号が無い": (lambda r: _write_result(r.out_dir, r.job, _samples(), meta={"samples": _samples()}),
                          "ジョブの番号がありません"),
        "ジョブの番号が違う": (lambda r: meta_job(r.job + 1)(r), "ジョブの番号が違います"),
        "ジョブの番号が真偽値": (lambda r: meta_job(True)(r), "ジョブの番号が違います"),
        "サンプルが 0": (lambda r: _write_result(r.out_dir, r.job, _samples(), meta={"job": r.job, "samples": 0}),
                      "サンプルの数が不正です"),
        "サンプルが無い": (lambda r: _write_result(r.out_dir, r.job, _samples(), meta={"job": r.job}),
                       "サンプルの数が不正です"),
        "WAV が小さい": (wav_small, "bass.wav が小さすぎます"),
        "WAV が無い": (wav_missing, "drums.wav がありません"),
    }
    for label, (prepare, expect) in cases.items():
        m, rec = _finish_with(kit, prepare=prepare)
        assert (rec.outcome, m.state) == (OUTCOME_FAILED, STATE_A), (label, m.log.entries)
        assert m.error_text.startswith(MSG_RESULT_INVALID) and expect in m.error_text, (label, m.error_text)
        assert not rec.out_dir.exists(), label  # 失敗は結果のフォルダを消す

    # 「完了」の通知が無い（meta.json は合格）
    m, rec = _finish_with(kit, prepare=lambda r: _write_result(r.out_dir, r.job, _samples()), lines=lambda r: [])
    assert (rec.outcome, m.state) == (OUTCOME_FAILED, STATE_A) and "完了の通知なし" in m.error_text
    assert not rec.out_dir.exists()

    # 子が原因の文つきで失敗: その文がそのまま出る（meta.json が合格の形でも）
    cause = "子が通知した原因の文です"
    m, rec = _finish_with(kit, prepare=lambda r: _write_result(r.out_dir, r.job, _samples()),
                          lines=lambda r: [failed_line(r.job, cause)], code=1)
    assert (rec.outcome, m.state, m.error_text) == (OUTCOME_FAILED, STATE_A, cause)

    # 検査そのものが例外で落ちたら、成功にしない
    def raising(rec):  # noqa: ANN001, ANN202
        raise RuntimeError("検査が落ちた（偽物）")

    m = kit.manager(spawn=kit.fake_spawn(), job_factory=kit.fake_job_factory(), validate=raising)
    kit.select(m)
    assert m.start()
    kit.children[-1].finish(0, [done_line(m.current.job)])
    wait_decided(m.current)
    assert (m.current.outcome, m.state) == (OUTCOME_FAILED, STATE_A) and m.log.find("validate_error")


def test_validate_result_is_default(kit):  # noqa: F811
    """製品の既定の検査は validate_result（試験の道具が差し替えない限り、成功の前に検査が走る）。"""
    assert jobs.JobManager().__dict__["_validate"] is validate_result
