"""使う人が目にする Python 側の文を、本物の関数を呼んで集める（M7-dict の条件 1 の物差し）。

直す前（基準のコミット 16eadb6）の版で集めた結果が `tests/data/before_texts.json` の "py_scenarios"。
直した後の版で同じ場面を呼び、同じ字が出ることを `tests/test_i18n.py` が突き合わせる。
この道具は、直す前の版でも動くように、文を持つ名前（`errors.MSG_*`・`jobs.MSG_*`）と本物の関数だけを使う。
窓・分離・外への接続は使わない（偽物の ffmpeg の結果・一時フォルダの小さい WAV だけ）。
"""
from __future__ import annotations

import contextlib
import io
import json
import socket
import subprocess
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import soundfile as sf

ERROR_NAMES = ("MSG_FFMPEG_MISSING", "MSG_DECODE_FAILED", "MSG_TOO_SHORT", "MSG_NET_BLOCKED", "MSG_NO_WEIGHTS",
               "MSG_CHECK_FAILED", "MSG_UNEXPECTED")
JOB_NAMES = ("MSG_START_FAILED", "MSG_CANCELLED", "MSG_NOT_EXITED", "MSG_OUTPUT_NOT_CLOSED", "MSG_STUCK",
             "MSG_RESULT_INVALID", "MSG_NOT_AUDIO", "MSG_NOT_MP3", "MSG_LOAD_TIMEOUT", "MSG_LOAD_FAILED",
             "MSG_PROGRESS_PREPARE", "MSG_PROGRESS_COMPUTE", "MSG_PROGRESS_WRITE", "MSG_PROGRESS_CANCEL",
             "MSG_PROGRESS_LOAD")

# 試験の素材の大きさ（値に意味は無い。小さければよい）
_FRAMES = 1000
_CHANNELS = 2
_TAMPER = 0.5


def _error_message(fn) -> str:  # noqa: ANN001
    from stemcore.errors import StemError

    try:
        fn()
    except StemError as e:
        return e.message
    raise AssertionError("StemError が出なかった")


def _decode_cases(out: dict) -> None:
    from stemcore import decode

    out["decode.bad_suffix"] = _error_message(lambda: decode.build_args("ffmpeg", "song.xyz"))
    with mock.patch.object(decode.shutil, "which", return_value=None):
        out["decode.no_ffmpeg"] = _error_message(lambda: decode.decode_audio("song.mp3"))
    done = subprocess.CompletedProcess
    with mock.patch.object(decode.shutil, "which", return_value="ffmpeg"):
        with mock.patch.object(decode, "_run_ffmpeg", side_effect=subprocess.TimeoutExpired("ffmpeg", 1)):
            out["decode.timeout"] = _error_message(lambda: decode.decode_audio("song.mp3"))
        with mock.patch.object(decode, "_run_ffmpeg", side_effect=FileNotFoundError()):
            out["decode.ffmpeg_vanished"] = _error_message(lambda: decode.decode_audio("song.mp3"))
        with mock.patch.object(decode, "_run_ffmpeg", return_value=done([], 1, b"", b"first\nlast words\n")):
            out["decode.failed_with_tail"] = _error_message(lambda: decode.decode_audio("song.mp3"))
        with mock.patch.object(decode, "_run_ffmpeg", return_value=done([], 1, b"", b"")):
            out["decode.failed_no_tail"] = _error_message(lambda: decode.decode_audio("song.mp3"))
        with mock.patch.object(decode, "_run_ffmpeg", return_value=done([], 0, b"", b"")):
            out["decode.too_short"] = _error_message(lambda: decode.decode_audio("song.mp3"))


def _write_stems(d: Path, **override) -> None:  # noqa: ANN003
    for name in ("vocals", "drums", "bass", "other"):
        data = np.zeros((_FRAMES, _CHANNELS), dtype="float32")
        subtype = "FLOAT"
        if name in override:
            data, subtype = override[name]
        sf.write(d / f"{name}.wav", data, 44100, subtype=subtype)


def _check_cases(out: dict) -> None:
    from stemcore import stemset

    mix = np.zeros((_FRAMES, _CHANNELS), dtype="float32")
    with tempfile.TemporaryDirectory(prefix="m7dict_check_") as tmp:
        root = Path(tmp)
        cases = {
            "check.bad_format": {"vocals": (np.zeros((_FRAMES, _CHANNELS), dtype="float32"), "PCM_16")},
            "check.bad_length": {"vocals": (np.zeros((_FRAMES - 1, _CHANNELS), dtype="float32"), "FLOAT")},
            "check.non_finite": {"vocals": (np.full((_FRAMES, _CHANNELS), np.nan, dtype="float32"), "FLOAT")},
            "check.max_diff": {"vocals": (np.full((_FRAMES, _CHANNELS), _TAMPER, dtype="float32"), "FLOAT")},
        }
        for label, override in cases.items():
            d = root / label
            d.mkdir()
            _write_stems(d, **override)
            out[label] = _error_message(lambda d=d: stemset.verify_saved(d, mix))
        d = root / "check.unreadable"
        d.mkdir()
        _write_stems(d)
        (d / "vocals.wav").write_bytes(b"not a wav file")
        out["check.unreadable"] = _error_message(lambda: stemset.verify_saved(d, mix))


def _netguard_case(out: dict) -> None:
    from stemcore.netguard import NetGuard

    g = NetGuard()
    g.install()

    def attempt() -> None:
        with g.stage("separate"):
            s = socket.socket()
            try:
                s.connect(("127.0.0.1", 9))
            except OSError:
                pass
            finally:
                s.close()

    try:
        out["netguard.blocked"] = _error_message(attempt)
    finally:
        g.uninstall()


def _read_last_notice(buf: io.StringIO) -> dict:
    lines = [x for x in buf.getvalue().splitlines() if x.strip()]
    return json.loads(lines[-1])


def _cli_cases(out: dict) -> None:
    from stemcore import cli, separate

    fake_torch = types.ModuleType("torch")
    buf = io.StringIO()
    with mock.patch.dict(sys.modules, {"torch": fake_torch}):
        with mock.patch.object(separate, "load_model", side_effect=RuntimeError("no route\nlast line here")):
            cli._cmd_fetch_model(SimpleNamespace(), io.StringIO(""), buf)
    out["cli.fetch_failed"] = _read_last_notice(buf)["message"]
    with mock.patch.object(separate, "load_model", side_effect=RuntimeError("")):
        buf = io.StringIO()
        with mock.patch.dict(sys.modules, {"torch": fake_torch}):
            cli._cmd_fetch_model(SimpleNamespace(), io.StringIO(""), buf)
    out["cli.fetch_failed_no_text"] = _read_last_notice(buf)["message"]
    for label, log in (("with_log", Path("X:/logs/separate_job1.log")), ("no_log", None)):
        buf = io.StringIO()
        args = SimpleNamespace(job=1, in_path="x.mp3", out="x")
        with mock.patch.object(separate, "run", side_effect=RuntimeError("boom")):
            with mock.patch.object(cli, "_log_unexpected", return_value=log):
                cli._cmd_separate(args, io.StringIO(cli.GO_LINE + "\n"), buf)
        out[f"cli.unexpected_{label}"] = _read_last_notice(buf)["message"]


def _jobs_cases(out: dict) -> None:
    from app import jobs
    from stemcore.progress import STAGE_COMPUTE, STAGE_DONE, STAGE_WRITE

    with tempfile.TemporaryDirectory(prefix="m7dict_jobs_") as tmp:
        root = Path(tmp)
        # --- validate_result
        def rec_for(name: str, job: int = 5) -> SimpleNamespace:
            d = root / name
            d.mkdir()
            return SimpleNamespace(out_dir=d, job=job)

        r = rec_for("no_meta")
        out["jobs.validate.no_meta"] = jobs.validate_result(r)
        r = rec_for("meta_is_dir")
        (r.out_dir / "meta.json").mkdir()
        out["jobs.validate.meta_unreadable"] = jobs.validate_result(r)
        r = rec_for("meta_broken")
        (r.out_dir / "meta.json").write_text("{", encoding="utf-8")
        out["jobs.validate.meta_broken"] = jobs.validate_result(r)
        r = rec_for("meta_list")
        (r.out_dir / "meta.json").write_text("[]", encoding="utf-8")
        out["jobs.validate.meta_shape"] = jobs.validate_result(r)
        for label, meta in (("no_job", {}), ("wrong_job", {"job": 6, "samples": 10}),
                            ("bad_samples", {"job": 5, "samples": 0}), ("no_wav", {"job": 5, "samples": 10}),
                            ("small_wav", {"job": 5, "samples": 10})):
            r = rec_for(label)
            (r.out_dir / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
            if label == "small_wav":
                for n in ("vocals", "drums", "bass", "other"):
                    (r.out_dir / f"{n}.wav").write_bytes(b"x")
            out[f"jobs.validate.{label}"] = jobs.validate_result(r)
        # --- 分と秒
        for sec in (0, 59.6, 61, 3599.5):
            out[f"jobs.min_sec.{sec}"] = jobs._min_sec(sec)
        # --- 進み具合の表示
        clock = [0.0]

        def manager() -> jobs.JobManager:
            return jobs.JobManager(stems_root=root / "stems", validate=lambda rec: None, exit_fn=lambda: None,
                                   clock=lambda: clock[0], job_factory=lambda: None)

        def record() -> jobs.JobRecord:
            return jobs.JobRecord(job=1, in_path=root / "s.mp3", out_dir=root / "out1")

        m = manager()
        for state in (jobs.STATE_C, jobs.STATE_D):
            m.state = state
            m.current = record()
            with m.lock:
                out[f"jobs.progress.{state}"] = m._progress_locked()
        m.state = jobs.STATE_B
        clock[0] = 75.0
        rec = record()
        rec.b_started = 0.0
        m.current = rec
        with m.lock:
            out["jobs.progress.prepare"] = m._progress_locked()
        rec.view_stage, rec.compute_total, rec.compute_done, rec.compute0_at = STAGE_COMPUTE, 4, 2, 15.0
        with m.lock:
            out["jobs.progress.compute"] = m._progress_locked()
        rec.view_stage = STAGE_WRITE
        with m.lock:
            out["jobs.progress.write"] = m._progress_locked()
        # --- 終わり方の文
        def decide(**kw) -> jobs.JobManager:  # noqa: ANN003
            mm = manager()
            mm._after_outcome = lambda rec, outcome: None
            rec = record()
            rec.last_stage = kw.pop("last_stage", None)
            rec.failure_message = kw.pop("failure_message", None)
            state = kw.pop("state", jobs.STATE_B)
            with mm.lock:
                mm.state, mm.current = state, rec
            mm._decide(rec, **kw)
            return mm

        base = dict(exit_code=7, exited=True, eof=True, zero=True)
        out["jobs.decide.exit_no_done"] = decide(**base).error_text
        out["jobs.decide.exit_after_done"] = decide(last_stage=STAGE_DONE, **base).error_text
        out["jobs.decide.child_message"] = decide(failure_message="子の文", **base).error_text
        out["jobs.decide.not_exited"] = decide(**{**base, "exited": False}).error_text
        out["jobs.decide.not_eof"] = decide(**{**base, "eof": False}).error_text
        out["jobs.decide.not_zero"] = decide(**{**base, "zero": False}).error_text
        mm = decide(state=jobs.STATE_C, **base)
        out["jobs.decide.cancelled_notice"] = mm.notice_text
        mm = manager()
        mm._validate = mock.Mock(side_effect=RuntimeError("検査が落ちた"))
        out["jobs.validate_crashed"] = mm._run_validate(record())
        # --- 選曲の断り
        mm = manager()
        bad = root / "note.txt"
        bad.write_text("x", encoding="utf-8")
        mm.select(bad)
        out["jobs.select.not_audio"] = mm.error_text


def pick_dialog_file_types() -> list:
    """`App.pick_mp3()` を窓の模型で呼び、ファイルを選ぶ窓へ渡った `file_types`（表示の名前と絞り込みの字）を返す。"""
    from app import main
    from stemcore import config

    calls = []

    class Window:
        def create_file_dialog(self, kind, **kw):  # noqa: ANN001, ANN003, ANN202
            calls.append(kw)
            return None

    app = object.__new__(main.App)
    app.window = Window()
    app.cfg = config.load()
    app.wv = SimpleNamespace(FileDialog=SimpleNamespace(OPEN="open"))
    app.manager = SimpleNamespace(log=SimpleNamespace(write=lambda *a, **k: None))
    app.song_start_dir = lambda: None   # 始めの場所は、この場面では見ない（絞り込みの字だけを見る）
    app.pick_mp3()
    return list(calls[0]["file_types"])


def _main_cases(out: dict) -> None:
    out["main.pick_dialog"] = pick_dialog_file_types()


def capture_called() -> dict:
    """`capture()` が、場面を呼ばずに旧名（`MSG_*`）で読んでいる 5 つの場面を、本物の関数・手順で呼んで集める。
    場面の名前 → その場面で窓・画面へ出る字。旧名で読む物差しは、辞書に旧文があるだけで通ってしまう
    （場面が別の鍵を引いていても気付かない）ため、`tests/test_i18n.py` がこの結果を、基準の版の字と比べる。

    5 つの場面（呼ぶ関数）: 起動の失敗（`JobManager._start_failed`）・起動のときに止められない（`_start_stuck`）・
    読み込みの失敗で画面が文を付けなかったとき（`report_load(…, False)`）・読み込みの時間切れ（`_expire_load_locked`）・
    モデルが無い（`separate.run` が、重みを取りに行こうとして止められたとき）。窓・分離・外への接続は使わない。"""
    from app import jobs
    from stemcore import separate
    from stemcore.errors import StemError

    out: dict = {}
    with tempfile.TemporaryDirectory(prefix="m7dict_called_") as tmp:
        root = Path(tmp)
        clock = [0.0]

        def manager() -> jobs.JobManager:
            return jobs.JobManager(stems_root=root / "stems", validate=lambda rec: None, exit_fn=lambda: None,
                                   clock=lambda: clock[0], job_factory=lambda: None)

        def record() -> jobs.JobRecord:
            return jobs.JobRecord(job=1, in_path=root / "s.mp3", out_dir=root / "out1")

        m = manager()
        with m.lock:
            m._start_failed(record())
        out["start_failed"] = m.error_text
        m = manager()
        with m.lock:
            m._start_stuck(record())
        out["start_stuck"] = m.error_text

        def waiting() -> tuple:
            mm = manager()
            rec = record()
            rec.load_started = clock[0]
            with mm.lock:
                mm.state, mm.current = jobs.STATE_D, rec
            return mm, rec

        m, rec = waiting()
        assert m.report_load(rec.job, False) is True  # 文を付けない失敗の返事
        out["load_failed_default"] = m.error_text
        m, rec = waiting()
        clock[0] = rec.load_started + m.load_wait_sec + 1
        with m.lock:
            m._expire_load_locked()
        out["load_timeout"] = m.error_text
        clock[0] = 0.0

    class _Guard:
        def stage(self, name):  # noqa: ANN001, ANN202
            return contextlib.nullcontext()  # with にそのまま使える（入っても出ても何もしない。例外は通す）

        def attempts_in(self, stage):  # noqa: ANN001, ANN202
            return ["取りに行こうとして止められた"]

    decoded = SimpleNamespace(samples=np.zeros((_FRAMES, _CHANNELS), dtype="float32"))
    with mock.patch.object(separate.decode, "decode_audio", return_value=decoded):
        with mock.patch.object(separate, "load_model", side_effect=RuntimeError("no weights")):
            try:
                separate.run("song.mp3", "out", 1, SimpleNamespace(emit=lambda *a, **k: None), _Guard())
            except StemError as e:
                out["no_weights"] = e.message
    return out


def capture() -> dict:
    """文の名前 → 文（または文の入れ物）。文字列でない値は JSON にできる形だけ。"""
    from app import jobs
    from stemcore import errors

    out: dict = {}
    for name in ERROR_NAMES:
        out[f"errors.{name}"] = getattr(errors, name)
    for name in JOB_NAMES:
        out[f"jobs.{name}"] = getattr(jobs, name)
    _decode_cases(out)
    _check_cases(out)
    _netguard_case(out)
    _cli_cases(out)
    _jobs_cases(out)
    _main_cases(out)
    return out
