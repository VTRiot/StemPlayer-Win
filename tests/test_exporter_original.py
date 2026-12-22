"""書き出し（app/exporter.py）の、元の曲のままの結果での断り `no_stems`（P2-6b-0 段 1b）の試験。

書き出しは 4 パートの音量を混ぜて 1 本にする道具で、分けていない曲には 4 本の WAV が無い。`pick`・`start` は、頼まれたジョブの結果の種類が
"original" の時、理由 `no_stems` で断る。断る時は、保存の窓を出さない・係を起こさない・ファイルを作らない・`snapshot()` を変えない。
見る順: 今の断り（口が閉じている・bad_request・閉じている最中・busy・no_result・job_mismatch）が先で、頼まれたジョブが今の結果だと分かった所で種類を見る。
4 パートに分けた結果での動きは今のまま（既存の試験に任せ、ここでは 1 場面）。

親は本物の `JobManager`（元の曲のままの結果は、偽の `prepare_original` の `open_original` と `report_load` で作る）。置き場は pytest の一時フォルダだけ。
見ていない物（約束しない物）: 画面（次の段）／`reveal`・`cancel` の動き（変えない約束で、既存の試験が見る）。
"""
from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest

import mixdown_support as ms
from app import exporter, jobs, server
from app.exporter import ExportManager
from app.features import FeatureGate
from app.memory import MemoryStore
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import mixdown
from test_exporter import CLOSED, JOB, Ready, Spy, make, mix_obj, ready_to_start, wait_status
from test_jobs_open_original import _mgr, _song, _song_key
from test_server import Client

FORMATS = sorted(mixdown.FORMATS)


class Orig:
    """元の曲のままの結果（状態 R）の親と、書き出しの管理（保存の窓・芯・ffmpeg は、呼ばれたら数える偽物）。"""

    def __init__(self, tmp: Path, *, report: bool = True, gate: FeatureGate | None = None, saver="spy") -> None:  # noqa: ANN001
        self.tmp = tmp
        self.dest_dir = tmp / "saved"
        self.dest_dir.mkdir()
        self.m = _mgr(tmp, [], [], "ok")
        self.song = _song(tmp)
        assert self.m.select(self.song)["accepted"]
        assert self.m.open_original(self.song)["accepted"]
        self.job = self.m.current.job
        if report:
            assert self.m.report_load(self.job, True)
            assert self.m.state == jobs.STATE_R
        self.spy = Spy()
        em_saver = self.spy.saver if saver == "spy" else saver
        self.em = ExportManager(self.m, gate or FeatureGate(), config=ms.export_cfg(), saver=em_saver,
                                run=self.spy.run, popen=self.spy.popen)

    def tree(self) -> dict[str, str]:
        out = {}
        for p in sorted(self.tmp.rglob("*")):
            if p.is_file():
                out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
        return out

    def threads(self) -> set:
        return set(threading.enumerate())

    def untouched(self, before: tuple) -> None:
        tree, snap, threads = before
        assert self.spy.saver_calls == 0 and self.spy.run_calls == 0 and self.spy.popen_calls == 0
        assert self.em.snapshot() == snap
        assert self.threads() == threads                    # 係を起こしていない
        assert self.tree() == tree and list(self.dest_dir.iterdir()) == []   # ファイルが増えず、曲は変わらない

    def before(self) -> tuple:
        return self.tree(), self.em.snapshot(), self.threads()


def _call(em: ExportManager, api: str, job, fmt):  # noqa: ANN001, ANN202
    return em.pick(job, fmt) if api == "pick" else em.start(job, fmt, mix_obj())


def test_the_reason_name():
    assert exporter.REASON_NO_STEMS == "no_stems"


@pytest.mark.parametrize("fmt", FORMATS)
@pytest.mark.parametrize("api", ["pick", "start"])
def test_original_result_is_refused_with_no_stems_and_nothing_moves(tmp_path, api, fmt):  # noqa: ANN001
    o = Orig(tmp_path)
    before = o.before()
    assert _call(o.em, api, o.job, fmt) == (False, "no_stems")
    o.untouched(before)
    assert _call(o.em, api, o.job, fmt) == (False, "no_stems")   # 何度でも同じ（状態が残らない）
    o.untouched(before)
    assert o.m.state == jobs.STATE_R


def test_start_without_any_pick_is_no_stems_not_no_destination(tmp_path):  # noqa: ANN001
    """pick を通っていなくても（保存先が無くても）no_destination でなく no_stems（種類は、頼まれたジョブが今の結果だと分かった所で見る）。"""
    o = Orig(tmp_path)
    assert o.em.snapshot()["destination"] is None
    assert o.em.start(o.job, "wav", mix_obj()) == (False, "no_stems")
    assert o.em.snapshot()["destination"] is None


def test_pick_without_a_saver_is_no_stems_for_an_original_result(tmp_path):  # noqa: ANN001
    o = Orig(tmp_path, saver=None)
    before = o.before()
    assert o.em.pick(o.job, "wav") == (False, "no_stems")
    o.untouched(before)


# ---------------------------------------------------------------- 今の断りが、no_stems より先
@pytest.mark.parametrize("api", ["pick", "start"])
def test_a_closed_gate_is_asked_first(tmp_path, api):  # noqa: ANN001
    o = Orig(tmp_path, gate=CLOSED)
    res = _call(o.em, api, o.job, "wav")
    assert res[0] is False and res != (False, "no_stems")


@pytest.mark.parametrize("api", ["pick", "start"])
@pytest.mark.parametrize("bad_job", ["1", True, None, 1.0])
def test_bad_job_is_bad_request_before_no_stems(tmp_path, api, bad_job):  # noqa: ANN001
    o = Orig(tmp_path)
    assert _call(o.em, api, bad_job, "wav") == (False, "bad_request")


@pytest.mark.parametrize("api", ["pick", "start"])
@pytest.mark.parametrize("bad_fmt", ["no-such-format", None, 5])
def test_bad_format_is_bad_request_before_no_stems(tmp_path, api, bad_fmt):  # noqa: ANN001
    o = Orig(tmp_path)
    assert _call(o.em, api, o.job, bad_fmt) == (False, "bad_request")


def test_start_with_a_bad_mix_or_range_is_bad_request_before_no_stems(tmp_path):  # noqa: ANN001
    o = Orig(tmp_path)
    assert o.em.start(o.job, "wav", {"bad": 1}) == (False, "bad_request")
    assert o.em.start(o.job, "wav", mix_obj(), {"bad": 1}) == (False, "bad_request")


@pytest.mark.parametrize("api", ["pick", "start"])
def test_job_mismatch_comes_before_no_stems(tmp_path, api):  # noqa: ANN001
    o = Orig(tmp_path)
    for other in (o.job + 1, o.job + 9, 0):
        assert _call(o.em, api, other, "wav") == (False, "job_mismatch")


@pytest.mark.parametrize("api", ["pick", "start"])
def test_no_result_comes_before_no_stems(tmp_path, api):  # noqa: ANN001
    # 読み込み中（D）は、まだ結果として使えない
    o = Orig(tmp_path, report=False)
    assert o.m.state == jobs.STATE_D
    assert _call(o.em, api, o.job, "wav") == (False, "no_result")
    # 結果を捨てた後
    (tmp_path / "second").mkdir()
    o2 = Orig(tmp_path / "second")
    o2.m.current.result_dropped = True
    assert _call(o2.em, api, o2.job, "wav") == (False, "no_result")


@pytest.mark.parametrize("api", ["pick", "start"])
def test_closing_comes_before_no_stems(tmp_path, api):  # noqa: ANN001
    o = Orig(tmp_path)
    o.em.stop()
    assert _call(o.em, api, o.job, "wav") == (False, "no_result")


def test_busy_comes_before_no_stems(kit, tmp_path):  # noqa: ANN001, F811
    """保存の窓が開いている間（picking）に、今の結果が元の曲のままの物に替わっていても、断りは busy。"""
    r = Ready(kit, tmp_path)
    inside, release = threading.Event(), threading.Event()

    def saver(name, fmt, start_dir):  # noqa: ANN001, ANN202
        inside.set()
        release.wait(10)
        return None

    em = make(r, saver=saver)
    th = threading.Thread(target=lambda: em.pick(JOB, "wav"), daemon=True)
    th.start()
    try:
        assert inside.wait(10)
        with r.m.lock:
            r.m.current = jobs.JobRecord(job=JOB + 1, in_path=r.song, out_dir=r.out, kind="original")
        assert em.pick(JOB + 1, "wav") == (False, "busy")
        assert em.start(JOB + 1, "wav", mix_obj()) == (False, "busy")
    finally:
        release.set()
        th.join(10)


# ---------------------------------------------------------------- 4 パートに分けた結果は、今のまま（1 場面）
def test_stems_result_still_exports(kit, tmp_path):  # noqa: ANN001, F811
    r, em = ready_to_start(kit, tmp_path)
    assert r.m.current.kind == "stems"
    assert em.start(JOB, "wav", mix_obj()) == (True, None)
    done = wait_status(em, "done", "failed", "cancelled")
    assert done["status"] == "done" and r.listing() == ["out.wav"]


# ---------------------------------------------------------------- 配信口の経路から
def test_the_export_routes_answer_no_stems(tmp_path):  # noqa: ANN001
    o = Orig(tmp_path)
    web = tmp_path / "web"
    web.mkdir()
    (web / "index.html").write_text("<html>idx</html>", encoding="utf-8")
    srv = server.AppServer(o.m, web_dir=web, export=o.em, memory=MemoryStore.from_config(root=tmp_path / "mem"))
    srv.start()
    try:
        c = Client(srv)
        before = o.before()
        st, _h, data = c.post("export_pick", {"job": o.job, "format": "wav"})
        assert st == 200 and _json(data) == {"accepted": False, "reason": "no_stems"}
        st, _h, data = c.post("export_start", {"job": o.job, "format": "wav", "mix": mix_obj()})
        assert st == 200 and _json(data) == {"accepted": False, "reason": "no_stems"}
        # 配信口の係が増えるので、係の数は見ない（保存の窓・芯・書き出しの状態・ファイルだけ見る）
        assert o.spy.saver_calls == 0 and o.spy.run_calls == 0 and o.em.snapshot() == before[1]
        assert list(o.dest_dir.iterdir()) == [] and o.tree() == before[0]
    finally:
        srv.stop()


def _json(data: bytes):  # noqa: ANN202
    import json
    return json.loads(data.decode("utf-8"))
