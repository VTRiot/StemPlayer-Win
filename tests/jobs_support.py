"""親の側（app/jobs.py）の試験の道具: 偽物の子・偽物の束・本物の偽物の子を起こす関数・後始末つきの入れ物。

偽物の子（FakeChild）は、出力の行と終了を試験が好きな順に出せる（時間に頼らない）。
待ち時間などの数は config/default.toml の [tests] から読む。
"""
from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import psutil
import pytest

import support
from app.jobs import JobManager, RealChild, child_python, spawn_command
from stemcore import config
from stemcore.progress import STAGE_DONE, STAGE_FAILED, STAGE_READY

FAKE_CHILD = Path(__file__).resolve().parent / "fake_child.py"


def notice_line(job: int, seq: int, stage: str, **fields) -> str:  # noqa: ANN003
    return json.dumps({"job": job, "seq": seq, "stage": stage, **fields}, ensure_ascii=False)


def ready_line(job: int) -> str:
    return notice_line(job, 1, STAGE_READY)


def done_line(job: int, seq: int = 2) -> str:
    return notice_line(job, seq, STAGE_DONE)


def failed_line(job: int, message: str, seq: int = 2) -> str:
    return notice_line(job, seq, STAGE_FAILED, message=message)


class FakeStdout:
    """出力の管の偽物。feed で 1 行出し、end で閉じる（readline が "" を返す）。"""

    def __init__(self) -> None:
        self._q: queue.Queue[str] = queue.Queue()

    def readline(self) -> str:
        return self._q.get()

    def feed(self, text: str) -> None:
        self._q.put(text if text.endswith("\n") else text + "\n")

    def end(self) -> None:
        self._q.put("")

    def close(self) -> None:
        pass


class FakeStdin:
    def __init__(self, owner: "FakeChild") -> None:
        self.owner = owner
        self.written: list[str] = []
        self.closed = False

    def write(self, text: str) -> int:
        if self.owner.fail_write:
            raise BrokenPipeError("子が先に消えた（偽物）")
        self.written.append(text)
        return len(text)

    def flush(self) -> None:
        if self.owner.fail_write:
            raise BrokenPipeError("子が先に消えた（偽物）")

    def close(self) -> None:
        self.closed = True
        if self.owner.exit_on_stdin_close:
            self.owner.exit(self.owner.stdin_close_code)


class FakeChild:
    """子の偽物。親が使う入口（stdin・stdout・pid・handle・poll・wait・kill）だけを持つ。"""

    def __init__(self, job: int, *, ready: bool = True, fail_write: bool = False,
                 exit_on_stdin_close: bool = True, stdin_close_code: int = 3) -> None:
        self.job = job
        self.fail_write = fail_write
        self.exit_on_stdin_close = exit_on_stdin_close
        self.stdin_close_code = stdin_close_code
        self.stdout = FakeStdout()
        self.stdin = FakeStdin(self)
        self.pid = 0
        self.handle = 0
        self.returncode: int | None = None
        self.killed = False
        self._exited = threading.Event()
        if ready:
            self.stdout.feed(ready_line(job))

    def exit(self, code: int) -> None:
        if self.returncode is None:
            self.returncode = code
        self._exited.set()

    def finish(self, code: int, lines: list[str] | None = None, *, close_output: bool = True) -> None:
        """行を出し、出力を閉じ、終了する（この順）。"""
        for ln in lines or []:
            self.stdout.feed(ln)
        if close_output:
            self.stdout.end()
        self.exit(code)

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float | None = None) -> int:
        if not self._exited.wait(timeout):
            raise subprocess.TimeoutExpired("fake", timeout)
        return int(self.returncode)  # type: ignore[arg-type]

    def kill(self) -> None:
        self.killed = True

    def release(self) -> None:
        """試験の後始末: 出力を閉じて終わらせ、親の読む役・待つ役を終わらせる。"""
        self.stdout.end()
        self.exit(-9)


class FakeJob:
    """束の偽物。動いている本数を試験が決める。`zero_on_terminate` が真なら、強制終了で 0 本になる。"""

    def __init__(self, *, assign_error: bool = False, zero_on_terminate: bool = True, active: int = 1,
                 outside: list[int] | None = None, outside_error: bool = False) -> None:
        self.assign_error = assign_error
        self.outside = list(outside or [])        # 「束に入っていない」と答える番号（問われた中のもの）
        self.outside_error = outside_error        # 真なら、入っているかの問い合わせが失敗する
        self.outside_asked: list[list[int]] = []
        self.zero_on_terminate = zero_on_terminate
        self.active = active
        self.terminated = 0
        self.closed = False
        self.assigned: list = []

    def assign(self, child) -> None:  # noqa: ANN001
        if self.assign_error:
            raise OSError("束へ入れられません（偽物）")
        self.assigned.append(child)

    def terminate(self, exit_code: int = 1) -> None:
        self.terminated += 1
        if self.zero_on_terminate:
            self.active = 0

    def active_count(self) -> int:
        return self.active

    def outside_pids(self, pids: list[int]) -> list[int]:
        self.outside_asked.append(list(pids))
        if self.outside_error:
            raise OSError("束に入っているか調べられません（偽物）")
        return [p for p in pids if p in self.outside]

    def close(self) -> None:
        self.closed = True


def script_spawn(mode: str, pidfile: Path | None = None, life: float | None = None, *, relay: bool = False):  # noqa: ANN201
    """本物の偽物の子（tests/fake_child.py）を起こす spawn。製品の起こし方（`spawn_command`）を通す。
    `relay` は、`.venv` の中継の python で起こす（子が、起きてすぐ子孫を生む場面を作る）。"""

    def spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
        cmd = [sys.executable if relay else child_python()[0], str(FAKE_CHILD), "--job", str(job), "--mode", mode]
        if pidfile:
            cmd += ["--pidfile", str(pidfile)]
        if life is not None:
            cmd += ["--life", str(life)]
        if not relay:
            return spawn_command(cmd)
        p = subprocess.Popen(cmd, cwd=config.REPO_ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, text=True, encoding="utf-8",
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return RealChild(p, config.load()["process"]["stderr_tail_lines"])

    return spawn


class Kit:
    """JobManager を作り、偽物の子・束を覚えておき、試験の後に全部を片付ける。"""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.stems = tmp_path / "stems"
        self.children: list[FakeChild] = []
        self.jobs: list[FakeJob] = []
        self.managers: list[JobManager] = []
        self.kill_pidfiles: list[Path] = []

    def fake_spawn(self, **child_kw):  # noqa: ANN003, ANN201
        """起こすたびに FakeChild を作る spawn（結果のフォルダも作る＝子が作った物の代わり）。"""

        def spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
            Path(out_dir).mkdir(parents=True, exist_ok=True)
            (Path(out_dir) / "marker.txt").write_text("result", encoding="utf-8")
            c = FakeChild(job, **child_kw)
            self.children.append(c)
            return c

        return spawn

    def fake_job_factory(self, **job_kw):  # noqa: ANN003, ANN201
        def factory() -> FakeJob:
            j = FakeJob(**job_kw)
            self.jobs.append(j)
            return j

        return factory

    def manager(self, *, fast: bool = True, **kw) -> JobManager:  # noqa: ANN003
        """fast なら、待ちの上限を [tests] fake_exit_wait_sec にする（偽物の試験用。実物の試験は fast=False）。"""
        if fast:
            w = support.tcfg()["fake_exit_wait_sec"]
            kw.setdefault("exit_wait_sec", w)
            kw.setdefault("ready_wait_sec", w)
            # 偽物の子は pid が本物でないので、子孫は調べない（偽物の子の番号だけ）。実物の子の試験は fast=False
            kw.setdefault("tree_pids", lambda child: [child.pid])
        kw.setdefault("stems_root", self.stems)
        # 結果の検査（meta.json と WAV）は、試験が頼んだときだけ使う。偽物の子は meta.json を作らない
        kw.setdefault("validate", lambda rec: None)
        m = JobManager(**kw)
        self.managers.append(m)
        return m

    def select(self, m: JobManager, name: str = "song.mp3") -> None:
        m._enter_selected(self.tmp_path / name)

    def cleanup(self) -> None:
        for c in self.children:
            c.release()
        for m in self.managers:
            rec = m.current
            if rec is not None and rec.wjob is not None and not isinstance(rec.wjob, FakeJob):
                try:
                    rec.wjob.terminate()
                except OSError:
                    pass
                rec.wjob.close()
        for pf in self.kill_pidfiles:
            if pf.is_file():
                try:
                    psutil.Process(int(pf.read_text())).kill()
                except (psutil.NoSuchProcess, ValueError):
                    pass


@pytest.fixture
def kit(tmp_path):
    k = Kit(tmp_path)
    yield k
    k.cleanup()


def wait_pid_file(path: Path, what: str = "") -> int:
    """偽物の子が pid を書くのを待つ（決まらなければ失敗）。書きかけを読まないよう、数字として読めるまで待つ。"""
    limit = support.tcfg()["ffmpeg_ready_wait_sec"]
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        try:
            return int(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            time.sleep(support.tcfg()["listener_poll_sec"])
    pytest.fail(f"{limit} 秒たっても pid が書かれなかった {what}", pytrace=False)


def wait_pids_gone(pids: list[int], limit: float) -> tuple[bool, float, list[int]]:
    """pid が全部なくなるのを limit 秒まで待つ。(なくなった・かかった秒・残った pid)。"""
    t0 = time.monotonic()
    while True:
        left = [p for p in pids if psutil.pid_exists(p)]
        if not left:
            return True, time.monotonic() - t0, left
        if time.monotonic() - t0 >= limit:
            return False, time.monotonic() - t0, left
        time.sleep(config.load()["process"]["poll_sec"])


def tree_pids(pid: int) -> list[int]:
    """pid と、その子孫の pid（中継を含む）。"""
    try:
        p = psutil.Process(pid)
        return [pid] + [c.pid for c in p.children(recursive=True)]
    except psutil.NoSuchProcess:
        return []


def wait_decided(rec, what: str = "") -> None:  # noqa: ANN001
    """終わり方が決まるのを待つ。決まらなければ失敗（待ち続けない）。"""
    limit = support.tcfg()["outcome_wait_sec"]
    assert rec.done.wait(limit), f"{limit} 秒たっても終わり方が決まらなかった {what}"
