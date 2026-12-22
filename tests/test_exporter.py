"""書き出しの管理 app/exporter.py の試験（P2-2 B2a）。窓も本物の分離も出さない。
受け入れ条件 5（途中でやめる・曲が替わる・窓を閉じる、のどれでも書きかけと ffmpeg が残らない）・6（口が閉じていれば入口が断る）・
状態の表（計画 6 節）の全部の組。ffmpeg は偽物（python の短い台本）で、実物の束（WinJob）へ入れて止める。"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest

import mixdown_support as ms
import support
from app import exporter, features, jobs
from app.exporter import ExportManager
from app.features import Answer, FeatureGate
from jobs_support import FakeJob, kit  # noqa: F401  (kit は試験の道具)
from stemcore import config, mixdown
from stemcore.i18n import t
from stemcore.mixdown import ExportError

JOB = 1
NEVER_READ = "import time; time.sleep(600)"          # 標準入力を読まない偽物の ffmpeg（標準入力が詰まる）
CLOSED = FeatureGate(lambda name: Answer(False))


@pytest.fixture(autouse=True)
def _reap_fake_ffmpeg():
    """試験が失敗して偽物の ffmpeg（python の子）が残っても、次の試験・機械に持ち越さない。"""
    yield
    for p in ms.python_children():
        try:
            p.kill()
        except Exception:  # noqa: BLE001 - 既に終わっていた
            pass


def _waits() -> tuple[float, float]:
    """別の曲・窓を閉じるが待つ上限（どちらも、後始末の最長から式で出した 1 つの値）。"""
    w = mixdown.cleanup_wait_sec(config.load()["export"])
    return w, w


class Ready:
    """状態 R の JobManager と、結果のフォルダ（見せかけの 4 本）・元の曲・保存先のフォルダ。"""

    def __init__(self, kit, tmp_path: Path, job: int = JOB) -> None:  # noqa: ANN001
        self.m = kit.manager()
        self.tmp = tmp_path
        self.out = tmp_path / "stems" / f"job{job}"
        self.stems = ms.make_stems(self.out)
        self.song = tmp_path / "song.mp3"
        self.song.write_bytes(b"not really audio")
        self.dest_dir = tmp_path / "saved"
        self.dest_dir.mkdir()
        self.job = job
        with self.m.lock:
            self.m.current = jobs.JobRecord(job=job, in_path=self.song, out_dir=self.out)
            self.m.state = jobs.STATE_R

    def listing(self) -> list[str]:
        return sorted(p.name for p in self.dest_dir.iterdir())


def make(ready: Ready, *, gate=None, run=None, saver="auto", popen=None, job_factory=None, reveal=None) -> ExportManager:
    kw = {}
    if reveal is not None:
        kw["reveal"] = reveal
    if run is not None:
        kw["run"] = run
    if popen is not None:
        kw["popen"] = popen
    if job_factory is not None:
        kw["job_factory"] = job_factory
    em = ExportManager(ready.m, gate or FeatureGate(), config=ms.export_cfg(), **kw)
    if saver == "auto":
        em.set_saver(lambda name, fmt, start_dir: str(ready.dest_dir / f"out.{fmt}"))
    elif saver is not None:
        em.set_saver(saver)
    return em


def wait_for(cond, what: str) -> None:
    limit = support.tcfg()["outcome_wait_sec"]
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        if cond():
            return
        time.sleep(support.tcfg()["listener_poll_sec"] / 10)
    pytest.fail(f"{limit} 秒たっても {what} にならなかった", pytrace=False)


def wait_status(em: ExportManager, *want: str) -> dict:
    wait_for(lambda: em.snapshot()["status"] in want, f"状態が {want}")
    return em.snapshot()


class Pausing:
    """本物の書き出し（芯）を、最初の区切りの後で、やめる合図が来るまで止める run（途中で何かを起こすための道具）。"""

    def __init__(self) -> None:
        self.reached = threading.Event()
        self.calls = 0

    def __call__(self, stems_dir, dest, fmt, spec, *, cancel, on_progress=None, **kw):  # noqa: ANN001, ANN003, ANN201
        self.calls += 1

        def progress(done: int, total: int) -> None:
            if on_progress is not None:
                on_progress(done, total)
            self.reached.set()
            deadline = time.monotonic() + support.tcfg()["outcome_wait_sec"]
            while not cancel.is_set() and time.monotonic() < deadline:
                time.sleep(config.load()["process"]["poll_sec"])

        return mixdown.export_mix(stems_dir, dest, fmt, spec, cancel=cancel, on_progress=progress, **kw)


def mix_obj(**over) -> dict:
    obj = {"gains": {n: 1.0 for n in ms.ALL}, "muted": {n: False for n in ms.ALL}, "master": 1.0}
    obj.update(over)
    return obj


def ready_to_start(kit, tmp_path, fmt="wav", **kw):  # noqa: ANN001, ANN003
    r = Ready(kit, tmp_path)
    em = make(r, **kw)
    assert em.pick(JOB, fmt) == (True, None)
    return r, em


class Spy:
    """呼ばれた事を数える偽物（口が閉じている時に、保存の窓・芯・ffmpeg が動かない事を見る）。"""

    def __init__(self) -> None:
        self.saver_calls = 0
        self.run_calls = 0
        self.popen_calls = 0

    def saver(self, name, fmt, start_dir):  # noqa: ANN001, ANN201
        self.saver_calls += 1
        return None

    def run(self, *a, **kw):  # noqa: ANN002, ANN003, ANN201
        self.run_calls += 1
        raise AssertionError("書き出しの芯が呼ばれた")

    def popen(self, *a, **kw):  # noqa: ANN002, ANN003, ANN201
        self.popen_calls += 1
        raise AssertionError("ffmpeg が起こされた")


# ---------------------------------------------------------------- 設定
def test_waits_come_from_the_cleanup_formula_and_are_below_the_server_stop_wait(kit, tmp_path):  # noqa: F811
    """別の曲・窓を閉じるが待つ上限は、設定の値を別々に持たず、後始末の最長（猶予＋ ffmpeg を止める待ち＋書きかけを消す待ち＋余白）の式
    から出した 1 つの値で、後始末のどの部分より長く、配信口を止める待ちより短い（待ちが後始末より短いと、残したまま先へ進む。指摘 4）。"""
    cfg = config.load()
    ex = cfg["export"]
    assert "release_wait_sec" not in ex and "stop_wait_sec" not in ex
    formula = ex["cancel_grace_sec"] + ex["ffmpeg_stop_wait_sec"] + ex["part_remove_wait_sec"] + ex["cleanup_margin_sec"]
    assert mixdown.cleanup_wait_sec(ex) == formula
    assert formula > ex["part_remove_wait_sec"] and formula > ex["cancel_grace_sec"] + ex["ffmpeg_stop_wait_sec"]
    assert formula < cfg["window"]["server_stop_wait_sec"]
    r = Ready(kit, tmp_path)
    em = make(r)
    assert em._release_wait == formula and em._stop_wait == formula   # 管理が使う値は、この式の値そのもの


# ---------------------------------------------------------------- 条件 6: 口が閉じていれば入口が断る
def test_locked_export_refuses(kit, tmp_path):  # noqa: F811
    """口を閉じる: pick・start とも (False, "locked")。保存の窓・芯・ffmpeg は動かず、ファイルも作らず、状態も変えない。"""
    r = Ready(kit, tmp_path)
    spy = Spy()
    em = make(r, gate=CLOSED, run=spy.run, saver=spy.saver, popen=spy.popen)
    before = em.snapshot()
    assert em.pick(JOB, "wav") == (False, features.REASON_LOCKED)
    assert em.start(JOB, "wav", mix_obj()) == (False, features.REASON_LOCKED)
    assert em.start(JOB, "mp3", mix_obj()) == (False, features.REASON_LOCKED)
    assert (spy.saver_calls, spy.run_calls, spy.popen_calls) == (0, 0, 0)
    assert r.listing() == []
    assert ms.ffmpeg_children() == [] and ms.python_children() == []
    assert em.snapshot() == before and before["status"] == exporter.STATUS_IDLE


def test_locked_after_choosing_refuses_start_and_makes_no_file(kit, tmp_path):  # noqa: F811
    """開いている間に保存先を選び、その後に口が閉じたら、start も断る（口に聞くのは入口ごと。画面の記憶に頼らない）。"""
    state = {"open": True}
    gate = FeatureGate(lambda name: Answer(state["open"]))
    spy = Spy()
    r, em = ready_to_start(kit, tmp_path, gate=gate, run=spy.run, popen=spy.popen)
    state["open"] = False
    assert em.start(JOB, "wav", mix_obj()) == (False, features.REASON_LOCKED)
    assert spy.run_calls == 0 and r.listing() == []


def test_cancel_does_not_ask_the_gate(kit, tmp_path):  # noqa: F811
    """止めるだけの入口 cancel は口を通さない（閉じていても、走っている回はやめられる）。走っていなければ False。"""
    r = Ready(kit, tmp_path)
    em = make(r, gate=CLOSED)
    assert em.cancel() is False


def test_unknown_feature_name_is_refused_by_the_gate_not_the_entry():
    assert FeatureGate().ask("other").reason == features.REASON_UNKNOWN


# ---------------------------------------------------------------- 状態の表（計画 6 節）
def test_idle_pick_then_start_writes_the_file_and_reports_done(kit, tmp_path):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)
    snap = em.snapshot()
    assert snap["destination"] == {"name": "out.wav", "format": "wav"} and snap["status"] == "idle" and snap["job"] == JOB
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    done = wait_status(em, "done", "failed", "cancelled")
    assert done["status"] == "done" and done["seq"] == 1 and done["progress"] == 1.0 and done["error"] is None
    assert Path(done["result"]["path"]) == r.dest_dir / "out.wav" and done["result"]["clipped"] is False
    assert r.listing() == ["out.wav"] and ms.ffmpeg_children() == []


def test_done_status_allows_a_new_pick_and_start_with_seq_counting_up(kit, tmp_path):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    wait_status(em, "done")
    assert em.pick(JOB, "wav") == (True, None)
    assert em.snapshot()["status"] == "idle" and em.snapshot()["result"] is None   # 新しい選びは、前の結果を見せない
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    assert wait_status(em, "done")["seq"] == 2


def test_clipping_is_reported_in_the_result(kit, tmp_path):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)
    obj = mix_obj(master=2.0)
    assert em.start(JOB, "wav", obj) == (True, None)
    done = wait_status(em, "done")
    assert done["result"]["clipped"] is True


def test_start_refuses_no_destination_wrong_format_wrong_job_and_bad_values(kit, tmp_path):  # noqa: F811
    """保存先なし・形式違い・番号違い・番号と形式と混ぜ方の不正な値、の断りと理由の名前。元の曲と同じ保存先は
    test_start_refuses_to_overwrite_the_source_song、結果なしは test_start_refuses_when_there_is_no_result、管理のフォルダ・
    既存の名前は tests/test_exporter_states.py が見る。"""
    r = Ready(kit, tmp_path)
    em = make(r)
    assert em.start(JOB, "wav", mix_obj()) == (False, exporter.REASON_NO_DESTINATION)
    assert em.pick(JOB, "wav") == (True, None)
    assert em.start(JOB, "mp3", mix_obj()) == (False, exporter.REASON_FORMAT_MISMATCH)
    assert em.start(JOB + 1, "wav", mix_obj()) == (False, exporter.REASON_JOB_MISMATCH)
    for bad_job in (True, "1", None, 1.0):
        assert em.start(bad_job, "wav", mix_obj()) == (False, exporter.REASON_BAD_REQUEST)
    assert em.start(JOB, "flac", mix_obj()) == (False, exporter.REASON_BAD_REQUEST)
    assert em.start(JOB, None, mix_obj()) == (False, exporter.REASON_BAD_REQUEST)
    for bad_mix in (None, {}, mix_obj(master=float("nan")), mix_obj(master=3), mix_obj(gains={"vocals": 1.0})):
        assert em.start(JOB, "wav", bad_mix) == (False, exporter.REASON_BAD_REQUEST)
    assert r.listing() == [] and em.snapshot()["status"] == "idle" and em.snapshot()["seq"] == 0


def test_pick_refuses_a_job_number_that_is_not_the_current_result(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    spy = Spy()
    em = make(r, saver=spy.saver)
    assert em.pick(JOB + 1, "wav") == (False, exporter.REASON_JOB_MISMATCH)
    assert spy.saver_calls == 0 and em.snapshot()["job"] is None   # 保存の窓も出さず、結び付けもしない


def test_start_refuses_when_there_is_no_result(kit, tmp_path):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)
    with r.m.lock:
        r.m.state = jobs.STATE_S
    assert em.start(JOB, "wav", mix_obj()) == (False, exporter.REASON_NO_RESULT)
    assert em.pick(JOB, "wav") == (False, exporter.REASON_NO_RESULT)
    with r.m.lock:
        r.m.state = jobs.STATE_R
        r.m.current.result_dropped = True
    assert em.start(JOB, "wav", mix_obj()) == (False, exporter.REASON_NO_RESULT)


def test_start_refuses_to_overwrite_the_source_song(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    em = make(r, saver=lambda name, fmt, start_dir: str(r.song))   # 元の曲 song.mp3 を保存先に選んだ
    assert em.pick(JOB, "mp3") == (True, None)
    assert em.start(JOB, "mp3", mix_obj()) == (False, exporter.REASON_DEST_IS_SOURCE)
    assert r.song.read_bytes() == b"not really audio"
    assert ms.ffmpeg_children() == []


def test_busy_wins_over_other_refusals_while_running(kit, tmp_path):  # noqa: F811
    pausing = Pausing()
    r, em = ready_to_start(kit, tmp_path, run=pausing)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    assert pausing.reached.wait(support.tcfg()["outcome_wait_sec"])
    assert em.pick(JOB, "wav") == (False, exporter.REASON_BUSY)
    assert em.start(JOB, "wav", mix_obj()) == (False, exporter.REASON_BUSY)
    assert em.start(JOB, "mp3", mix_obj()) == (False, exporter.REASON_BUSY)   # 形式違いでも、先に busy
    assert pausing.calls == 1
    assert em.cancel() is True
    assert wait_status(em, "cancelled")["reason"] == "user"


def test_cancel_when_not_running_is_false(kit, tmp_path):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)
    assert em.cancel() is False and em.snapshot()["status"] == "idle"


def test_pick_dialog_cancelled_keeps_the_previous_choice(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    answers = iter([str(r.dest_dir / "first.wav"), None])
    em = make(r, saver=lambda name, fmt, start_dir: next(answers))
    assert em.pick(JOB, "wav") == (True, None)
    assert em.pick(JOB, "wav") == (False, exporter.REASON_DIALOG_CANCELLED)
    assert em.snapshot()["destination"] == {"name": "first.wav", "format": "wav"}


def test_pick_without_a_saver_is_refused(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    em = make(r, saver=None)
    assert em.pick(JOB, "wav") == (False, exporter.REASON_NO_DESTINATION)


def test_pick_fixes_the_extension_to_the_format(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    cases = {"a": "a.mp3", "a.wav": "a.mp3", "a.MP3": "a.MP3", "a.b": "a.b.mp3"}
    for given, want in cases.items():
        em = make(r, saver=lambda name, fmt, start_dir, g=given: str(r.dest_dir / g))
        assert em.pick(JOB, "mp3") == (True, None)
        assert em.snapshot()["destination"] == {"name": want, "format": "mp3"}, given


def test_pick_suggests_a_name_from_the_song_and_starts_where_the_song_is(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    seen = []
    with r.m.lock:
        r.m.current.in_path = tmp_path / 'a<b>:"c"|d?*. .mp3'   # 実在しない名前（Windows は作れない字）。保存の窓の案だけを見る
    em = make(r, saver=lambda name, fmt, start_dir: seen.append((name, fmt, start_dir)))
    assert em.pick(JOB, "wav") == (False, exporter.REASON_DIALOG_CANCELLED)
    assert seen == [("abcd.wav", "wav", str(tmp_path))]
    with r.m.lock:
        r.m.current.in_path = tmp_path / '<>?.mp3'
    seen.clear()
    em.pick(JOB, "mp3")
    assert seen[0][0] == f"{t('export.default_name')}.mp3"   # 空になったら辞書の名前（「.mp3」だけにならない）


def test_pick_after_another_song_was_opened_during_the_dialog_is_refused(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    holder = {}

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        holder["em"].release(JOB)   # 保存の窓が開いている間に、結び付いた結果が捨てられた
        return str(r.dest_dir / "out.wav")

    em = holder["em"] = make(r, saver=saver)
    assert em.pick(JOB, "wav") == (False, exporter.REASON_JOB_MISMATCH)
    assert em.snapshot()["destination"] is None


def test_release_when_idle_drops_the_choice_and_the_result(kit, tmp_path):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    wait_status(em, "done")
    em.release(JOB)
    snap = em.snapshot()
    assert (snap["status"], snap["destination"], snap["result"], snap["job"]) == ("idle", None, None, None)
    em.release(JOB + 5)   # 結び付いていない番号は何もしない
    assert em.snapshot() == snap


def test_stop_when_idle_does_nothing_but_later_entries_are_refused(kit, tmp_path):  # noqa: F811
    r, em = ready_to_start(kit, tmp_path)
    em.stop()
    assert em.snapshot()["status"] == "idle"
    assert em.pick(JOB, "wav")[0] is False and em.start(JOB, "wav", mix_obj())[0] is False


# ---------------------------------------------------------------- 失敗（running のまま残さない）
def test_core_error_becomes_failed_with_the_dictionary_text_and_leaves_nothing(kit, tmp_path):  # noqa: F811
    def run(*a, **kw):  # noqa: ANN002, ANN003, ANN202
        raise ExportError(mixdown.CODE_WRITE_FAILED, "write failed text")

    r, em = ready_to_start(kit, tmp_path, run=run)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    snap = wait_status(em, "failed", "done", "cancelled")
    assert snap["status"] == "failed" and snap["error"] == "write failed text" and snap["result"] is None
    assert r.listing() == []


def test_unexpected_exception_becomes_failed_not_a_stuck_running(kit, tmp_path):  # noqa: F811
    def run(*a, **kw):  # noqa: ANN002, ANN003, ANN202
        raise RuntimeError("boom")

    r, em = ready_to_start(kit, tmp_path, run=run)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    snap = wait_status(em, "failed", "done", "cancelled")
    assert snap["status"] == "failed" and snap["error"]
    assert em.pick(JOB, "wav") == (True, None)   # 次の回を始められる


def test_destination_folder_missing_is_a_failure_with_no_leftover(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    em = make(r, saver=lambda name, fmt, start_dir: str(tmp_path / "no_such_folder" / "out.wav"))
    assert em.pick(JOB, "wav") == (True, None)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    assert wait_status(em, "failed", "done")["status"] == "failed"
    assert not (tmp_path / "no_such_folder").exists()


# ---------------------------------------------------------------- 条件 5: やめる・曲が替わる・窓を閉じる・ffmpeg の詰まり
def assert_clean(r: Ready, em: ExportManager, *, reason: str, started: float, limit: float) -> None:
    snap = em.snapshot()
    assert snap["status"] == "cancelled" and snap["reason"] == reason and snap["result"] is None and snap["error"] is None
    assert r.listing() == [], "保存先に書きかけ（または出来た物）が残った"
    assert ms.ffmpeg_children() == [] and ms.python_children() == [], "ffmpeg（偽物の子）が残った"
    assert time.monotonic() - started < limit, "やめる合図から終わりまでが、待ちの上限を超えた"


def test_user_cancel_leaves_nothing(kit, tmp_path):  # noqa: F811
    pausing = Pausing()
    r, em = ready_to_start(kit, tmp_path, run=pausing)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    assert pausing.reached.wait(support.tcfg()["outcome_wait_sec"])
    t0 = time.monotonic()
    assert em.cancel() is True
    wait_status(em, "cancelled")
    assert_clean(r, em, reason="user", started=t0, limit=_waits()[1])


def test_song_changed_cancels_waits_for_the_files_and_the_result_folder_can_be_removed(kit, tmp_path):  # noqa: F811
    """別の曲を開く（select。R から S）。書き出しが 4 本を閉じてから結果のフォルダが消える（消せなければ記録に残る）。"""
    pausing = Pausing()
    r, em = ready_to_start(kit, tmp_path, run=pausing)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    assert pausing.reached.wait(support.tcfg()["outcome_wait_sec"])
    other = tmp_path / "other.mp3"
    other.write_bytes(b"x")
    t0 = time.monotonic()
    assert r.m.select(other)["accepted"] is True
    assert em.snapshot()["status"] == "cancelled"   # select が返った時には、もう止まっている
    assert_clean(r, em, reason="song_changed", started=t0, limit=_waits()[0] + 1)
    assert not r.out.exists() and r.m.log.find("result_dir_remove_failed") == []
    assert r.m.log.find("release_listener_failed") == []


def test_closing_cancels_and_stop_returns_after_it_stopped(kit, tmp_path):  # noqa: F811
    pausing = Pausing()
    r, em = ready_to_start(kit, tmp_path, run=pausing)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    assert pausing.reached.wait(support.tcfg()["outcome_wait_sec"])
    t0 = time.monotonic()
    em.stop()
    assert_clean(r, em, reason="closing", started=t0, limit=_waits()[1] + 1)
    assert em.start(JOB, "wav", mix_obj())[0] is False   # 閉じた後は始められない


def test_select_while_idle_after_done_is_harmless_and_the_finished_file_stays(kit, tmp_path):  # noqa: F811
    """書き出しが済んだ後に別の曲を開いても、出来たファイルは消さない（結果の選びだけを捨てる）。"""
    r, em = ready_to_start(kit, tmp_path)
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    wait_status(em, "done")
    other = tmp_path / "other.mp3"
    other.write_bytes(b"x")
    assert r.m.select(other)["accepted"] is True
    assert r.listing() == ["out.wav"] and em.snapshot()["status"] == "idle"


def _mp3_manager(kit, tmp_path, script, **kw):  # noqa: ANN001, ANN003
    r = Ready(kit, tmp_path)
    em = make(r, popen=ms.fake_popen(script), **kw)
    assert em.pick(JOB, "mp3") == (True, None)
    return r, em


def test_blocked_ffmpeg_is_stopped_by_the_job_so_cancel_still_finishes(kit, tmp_path):  # noqa: F811
    """ffmpeg が標準入力を読まず、書き込みで詰まって、やめる合図を見られない。管理が束ごと止めて、書きかけも ffmpeg も残らない。"""
    r, em = _mp3_manager(kit, tmp_path, NEVER_READ)
    assert em.start(JOB, "mp3", mix_obj()) == (True, None)
    wait_for(lambda: len(ms.python_children()) >= 1, "偽物の ffmpeg が起こされる")   # venv の起動役を挟むと 2 本になる
    time.sleep(config.load()["export"]["cancel_grace_sec"] / 5)   # 書き込みで詰まるまでの短い間
    assert em.snapshot()["status"] == "running"
    t0 = time.monotonic()
    assert em.cancel() is True
    wait_status(em, "cancelled", "failed")
    assert_clean(r, em, reason="user", started=t0, limit=_waits()[1])
    assert any(e["event"] == "export_force_stop" for e in r.m.log.entries)


def test_blocked_ffmpeg_with_window_closing_and_song_changed(kit, tmp_path):  # noqa: F811
    for how in ("closing", "song_changed"):
        sub = tmp_path / how
        sub.mkdir()
        r, em = _mp3_manager(kit, sub, NEVER_READ)
        assert em.start(JOB, "mp3", mix_obj()) == (True, None)
        wait_for(lambda: len(ms.python_children()) >= 1, "偽物の ffmpeg が起こされる")
        t0 = time.monotonic()
        if how == "closing":
            em.stop()
        else:
            other = sub / "other.mp3"
            other.write_bytes(b"x")
            r.m.select(other)
        wait_status(em, "cancelled", "failed")
        assert_clean(r, em, reason=how, started=t0, limit=max(_waits()) + 1)
        assert not (how == "song_changed" and r.out.exists())


def test_ffmpeg_that_cannot_join_the_job_fails_and_is_not_left_running(kit, tmp_path):  # noqa: F811
    r, em = _mp3_manager(kit, tmp_path, NEVER_READ, job_factory=lambda: FakeJob(assign_error=True))
    assert em.start(JOB, "mp3", mix_obj()) == (True, None)
    snap = wait_status(em, "failed", "done", "cancelled")
    assert snap["status"] == "failed" and snap["error"]
    assert r.listing() == [] and ms.python_children() == []


def test_ffmpeg_dying_midway_fails_and_leaves_nothing(kit, tmp_path):  # noqa: F811
    r, em = _mp3_manager(kit, tmp_path, "import sys; sys.stdin.buffer.read(1); sys.exit(3)")
    assert em.start(JOB, "mp3", mix_obj()) == (True, None)
    snap = wait_status(em, "failed", "done", "cancelled")
    assert snap["status"] == "failed" and snap["error"]
    assert r.listing() == [] and ms.python_children() == []


def test_mp3_finishes_through_the_job_with_a_real_ffmpeg_and_leaves_no_process(kit, tmp_path):  # noqa: F811
    """実物の ffmpeg（窓なし）を束へ入れて MP3 を書き、終わったら ffmpeg が残らない。"""
    r = Ready(kit, tmp_path)
    em = make(r)
    assert em.pick(JOB, "mp3") == (True, None)
    assert em.start(JOB, "mp3", mix_obj()) == (True, None)
    snap = wait_status(em, "done", "failed", "cancelled")
    assert snap["status"] == "done", snap
    assert r.listing() == ["out.mp3"] and ms.ffmpeg_children() == []


# ---------------------------------------------------------------- 状態の返事の形（約束 2-2）
def test_snapshot_has_the_contract_keys(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    em = make(r)
    assert set(em.snapshot()) == {"seq", "status", "job", "destination", "picking", "last_pick", "progress", "result", "error",
                                  "reason"}
    assert em.snapshot() == {"seq": 0, "status": "idle", "job": None, "destination": None, "picking": False, "last_pick": None,
                             "progress": None, "result": None, "error": None, "reason": None}


def test_release_listener_is_registered_with_the_manager_and_called_before_the_folder_goes(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)
    order = []
    r.m.add_release_listener(lambda job: order.append(("listener", job, r.out.exists())))
    other = tmp_path / "other.mp3"
    other.write_bytes(b"x")
    assert r.m.select(other)["accepted"] is True
    assert order == [("listener", JOB, True)] and not r.out.exists()


def test_failing_release_listener_is_logged_and_the_folder_still_goes(kit, tmp_path):  # noqa: F811
    r = Ready(kit, tmp_path)

    def bad(job):  # noqa: ANN001, ANN202
        raise RuntimeError("listener broke")

    r.m.add_release_listener(bad)
    other = tmp_path / "other.mp3"
    other.write_bytes(b"x")
    assert r.m.select(other)["accepted"] is True
    assert not r.out.exists()
    assert [e["job"] for e in r.m.log.find("release_listener_failed")] == [JOB]


# ---------------------------------------------------------------- P2-4 B1: 範囲つきの書き出し
def range_obj(**over) -> dict:
    obj = {"start": 20000, "end": 20000 + 30000, "rate": config.load()["audio"]["sample_rate"]}
    obj.update(over)
    return obj


class RecordingRun:
    """渡された引数を記録して、本物の芯へ渡す run（呼び方が今のまま・span を持つ時だけ増える事を見る）。"""

    def __init__(self) -> None:
        self.calls: list[tuple[tuple, dict]] = []

    def __call__(self, *a, **kw):  # noqa: ANN002, ANN003, ANN201
        self.calls.append((a, kw))
        return mixdown.export_mix(*a, **kw)


@pytest.mark.parametrize("mode", ["omitted", "none"])
def test_start_without_a_range_calls_the_run_with_exactly_todays_arguments(kit, tmp_path, mode):  # noqa: F811
    """b-3。range なし（省く・None）の呼び方は今のまま: run の引数に span が無い。試験が差し替える口（span を受けない run）が壊れない。"""
    rec = RecordingRun()
    r, em = ready_to_start(kit, tmp_path, run=rec)
    ok = em.start(JOB, "wav", mix_obj()) if mode == "omitted" else em.start(JOB, "wav", mix_obj(), None)
    assert ok == (True, None)
    assert wait_status(em, "done")["status"] == "done"
    (args, kw), = rec.calls
    assert "span" not in kw and set(kw) == {"cancel", "on_progress", "on_spawn", "on_leftover", "overwrite_ok", "popen", "config"}
    assert len(args) == 4
    assert ms.read_wav(r.dest_dir / "out.wav").shape[0] == r.stems["vocals"].shape[0]   # 全部を書き出す


def test_start_with_a_range_passes_span_and_writes_only_the_range(kit, tmp_path):  # noqa: F811
    """範囲つきの start は、run へ span（RangeSpec）を渡し、出来たファイルの長さは範囲の長さ。進みは範囲の中だけで 1.0 まで行く。"""
    rec = RecordingRun()
    r, em = ready_to_start(kit, tmp_path, run=rec)
    assert em.start(JOB, "wav", mix_obj(), range_obj()) == (True, None)
    done = wait_status(em, "done", "failed")
    assert done["status"] == "done" and done["progress"] == 1.0
    (args, kw), = rec.calls
    assert kw["span"] == mixdown.RangeSpec(20000, 50000, config.load()["audio"]["sample_rate"])
    assert ms.read_wav(r.dest_dir / "out.wav").shape[0] == 30000
    assert r.listing() == ["out.wav"]


@pytest.mark.parametrize("bad", [
    {}, [], 5, "x", {"start": 0, "end": 30000}, range_obj(extra=1), range_obj(start=0.0), range_obj(end="30000"),
    range_obj(start=True), range_obj(rate=0), range_obj(rate=-1), range_obj(rate=False), range_obj(end=None),
])
def test_start_refuses_a_malformed_range_as_bad_request_without_changing_state(kit, tmp_path, bad):  # noqa: F811
    """b-4（形）。形が悪い range は bad_request で断り、状態（seq・status）も保存先も変えず、ファイルも作らない。"""
    r, em = ready_to_start(kit, tmp_path)
    assert em.start(JOB, "wav", mix_obj(), bad) == (False, exporter.REASON_BAD_REQUEST)
    snap = em.snapshot()
    assert snap["status"] == "idle" and snap["seq"] == 0 and snap["destination"] == {"name": "out.wav", "format": "wav"}
    assert r.listing() == []
    assert em.start(JOB, "wav", mix_obj(), range_obj()) == (True, None)   # 対: 直せば通る
    wait_status(em, "done")


@pytest.mark.parametrize("fmt", ["wav", "mp3"])
@pytest.mark.parametrize("bad", [
    {"start": -1, "end": 30000}, {"start": 0, "end": 10_000_000}, {"start": 5000, "end": 5000},
    {"start": 9000, "end": 1000}, {"start": 0, "end": 100},
])
def test_start_with_a_range_outside_the_song_fails_with_the_dictionary_sentence_and_leaves_no_file(kit, tmp_path, bad, fmt):  # noqa: F811
    """b-4（中身）。曲の外・最小の長さより短い範囲は、係が 4 本を開いた後に断る: 状態は失敗、理由の文は辞書の export.bad_range、
    保存先のフォルダには何も残らない（書きかけも）。ffmpeg は起こさない。"""
    rec = ms.RecordingPopen()
    r, em = ready_to_start(kit, tmp_path, fmt=fmt, popen=rec)
    obj = range_obj(**bad)
    assert em.start(JOB, fmt, mix_obj(), obj) == (True, None)
    done = wait_status(em, "failed", "done", "cancelled")
    assert done["status"] == "failed" and done["error"] == t("export.bad_range")
    assert r.listing() == [] and rec.args is None and ms.ffmpeg_children() == []
