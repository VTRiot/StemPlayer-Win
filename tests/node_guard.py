"""試験が node を起こす入口（H96）。起こした node と、その子・孫の全部に、メモリ（確保の量）の上限を OS に掛けさせる。

なぜ: 上限が無いと、試験の node 1 つの誤りで、機械のメモリを使い尽くしうる（時間切れだけでは間に合わない）。
node の `--max-old-space-size` は JavaScript のヒープの上限で、ヒープの外の配列（Float32Array・ArrayBuffer）は止められない。
そこで Windows のジョブ（束）の上限を使う: 束の全体の確保が上限を超えようとすると、OS がその確保を断る。
この入口は、断られた通知を受けたら束の全部を止め、`NodeMemoryLimitExceeded` で「メモリの上限を超えた」と分かる形で落とす（時間切れ・普通の失敗とは別の例外）。

- 試験が node を起こすときは、`subprocess.run` でなく `run_node` を使う（引数の形は `subprocess.run` に合わせてある）
- 起こす時は、止めた状態で起こして束へ入れてから動かす（動き出した後に入れると、その間に起こされた子が束の外になる）
- 束へ入れられなかったら、上限なしで回さずに落とす
- Windows でない所では上限を掛けずに回す（このアプリは Windows だけ。上限の仕組みが Windows の物）
- 製品の `app/winjob.py` は変えない。ここは試験の側の小さい包み（構造体の定義だけ借りる）
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import sys
import threading

from stemcore import config

IS_WINDOWS = sys.platform == "win32"
LIMIT_ON_ENV = "STEMPLAYER_NODE_LIMIT_ON"   # 束の上限を掛けた node にだけ入る印。暴れる台本（tests/web_js/hog_alloc.cjs）は、これが無ければ動かない

# Windows API の定数（winnt.h・winbase.h）
CREATE_SUSPENDED = 0x00000004
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JobObjectAssociateCompletionPortInformation = 7
JobObjectExtendedLimitInformation = 9
JOB_OBJECT_MSG_PROCESS_MEMORY_LIMIT = 9
JOB_OBJECT_MSG_JOB_MEMORY_LIMIT = 10
INVALID_HANDLE_VALUE = -1
LIMIT_EXCEEDED_EXIT_CODE = 1     # 上限を超えて止めた束の終了コード（意味は無い）
WATCH_POLL_MS = 50               # 通知を待つ間隔（止める合図を見る間隔。合否には効かない）
WATCH_JOIN_SEC = 5               # 見張りの係を止めるのを待つ上限


class NodeMemoryLimitExceeded(Exception):
    """node（とその子・孫）が、メモリの上限を超えようとして止められた。時間切れ（subprocess.TimeoutExpired）とは別。"""


def limit_bytes() -> int:
    """上限の量（バイト）。値は config/default.toml の [tests] node_memory_limit_mb（1 か所）。"""
    return int(config.load()["tests"]["node_memory_limit_mb"]) * 1024 * 1024


class _CompletionPortInfo(ctypes.Structure):
    _fields_ = [("CompletionKey", ctypes.c_void_p), ("CompletionPort", wt.HANDLE)]


def _load_api():  # noqa: ANN202
    from app import winjob   # 構造体の定義だけ借りる（製品の側は変えない）

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    k32.CreateJobObjectW.restype = wt.HANDLE
    k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    k32.SetInformationJobObject.restype = wt.BOOL
    k32.QueryInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p]
    k32.QueryInformationJobObject.restype = wt.BOOL
    k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    k32.AssignProcessToJobObject.restype = wt.BOOL
    k32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
    k32.TerminateJobObject.restype = wt.BOOL
    k32.CreateIoCompletionPort.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.c_void_p, wt.DWORD]
    k32.CreateIoCompletionPort.restype = wt.HANDLE
    k32.GetQueuedCompletionStatus.argtypes = [wt.HANDLE, ctypes.POINTER(wt.DWORD), ctypes.POINTER(ctypes.c_void_p),
                                              ctypes.POINTER(ctypes.c_void_p), wt.DWORD]
    k32.GetQueuedCompletionStatus.restype = wt.BOOL
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL
    nt = ctypes.WinDLL("ntdll", use_last_error=True)
    nt.NtResumeProcess.argtypes = [wt.HANDLE]
    nt.NtResumeProcess.restype = ctypes.c_long
    return k32, nt, winjob._ExtLimit


def _check(ok: object, what: str) -> None:
    if not ok:
        raise OSError(f"{what} が失敗しました（winerror {ctypes.get_last_error()}）")


class _LimitedJob:
    """メモリの上限つきの束 1 つ。持ち主（この物）が閉じられたら、残っている物は終わらされる。"""

    def __init__(self, limit: int) -> None:
        self._k32, self._nt, self._ext = _load_api()
        self.limit = limit
        self.exceeded = False
        self._handle = None
        self._port = None
        self._lock = threading.Lock()
        self._handle = self._k32.CreateJobObjectW(None, None)
        _check(self._handle, "CreateJobObjectW")
        try:
            info = self._ext()
            info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | JOB_OBJECT_LIMIT_JOB_MEMORY
            info.JobMemoryLimit = limit
            _check(self._k32.SetInformationJobObject(self._handle, JobObjectExtendedLimitInformation,
                                                     ctypes.byref(info), ctypes.sizeof(info)), "SetInformationJobObject（上限）")
            self._port = self._k32.CreateIoCompletionPort(INVALID_HANDLE_VALUE, None, None, 1)
            _check(self._port, "CreateIoCompletionPort")
            port_info = _CompletionPortInfo(None, self._port)
            _check(self._k32.SetInformationJobObject(self._handle, JobObjectAssociateCompletionPortInformation,
                                                     ctypes.byref(port_info), ctypes.sizeof(port_info)),
                   "SetInformationJobObject（通知の受け口）")
        except BaseException:
            self.close()
            raise

    def assign_and_resume(self, proc: subprocess.Popen) -> None:
        handle = int(proc._handle)   # noqa: SLF001  Popen が持つ Windows のプロセスのハンドル（標準の道では、止めた状態から動かす手段が無い）
        _check(self._k32.AssignProcessToJobObject(self._handle, handle), "AssignProcessToJobObject")
        status = self._nt.NtResumeProcess(handle)
        if status != 0:
            raise OSError(f"NtResumeProcess が失敗しました（NTSTATUS {status & 0xFFFFFFFF:#x}）")

    def terminate(self) -> None:
        with self._lock:
            if self._handle:
                self._k32.TerminateJobObject(self._handle, LIMIT_EXCEEDED_EXIT_CODE)

    def poll(self, wait_ms: int) -> bool:
        """通知を 1 つ受ける。上限を超えた通知なら、印を立てて束を止め、True を返す。"""
        with self._lock:
            port = self._port
        if not port:
            return False
        msg, key, ov = wt.DWORD(0), ctypes.c_void_p(), ctypes.c_void_p()
        if not self._k32.GetQueuedCompletionStatus(port, ctypes.byref(msg), ctypes.byref(key), ctypes.byref(ov), wait_ms):
            return False
        if msg.value in (JOB_OBJECT_MSG_JOB_MEMORY_LIMIT, JOB_OBJECT_MSG_PROCESS_MEMORY_LIMIT):
            self.exceeded = True
            self.terminate()
            return True
        return False

    def peak_bytes(self) -> int:
        """この束の確保の最大（OS が数えた物）。測れなかったら -1。"""
        with self._lock:
            if not self._handle:
                return -1
            info = self._ext()
            ok = self._k32.QueryInformationJobObject(self._handle, JobObjectExtendedLimitInformation,
                                                     ctypes.byref(info), ctypes.sizeof(info), None)
            return int(info.PeakJobMemoryUsed) if ok else -1

    def close(self) -> None:
        with self._lock:
            handle, self._handle = self._handle, None
            port, self._port = self._port, None
        if handle:
            self._k32.CloseHandle(handle)   # 動いている物があれば、KILL_ON_JOB_CLOSE で終わらされる
        if port:
            self._k32.CloseHandle(port)


def _watch(job: _LimitedJob, stop: threading.Event) -> None:
    while not stop.is_set():
        if job.poll(WATCH_POLL_MS):
            return


def run_node(args: list[str], *, input: str | None = None, capture_output: bool = False, text: bool = False,  # noqa: A002
             encoding: str | None = None, env: dict | None = None, timeout: float | None = None,
             cwd: str | None = None, check: bool = False, limit: int | None = None) -> subprocess.CompletedProcess:
    """`subprocess.run` と同じ形で node を回す。上限（既定は limit_bytes()）を束に掛ける。

    - 上限を超えようとしたら束の全部を止め、NodeMemoryLimitExceeded を上げる（時間切れは subprocess.TimeoutExpired のまま）
    - 戻り値の CompletedProcess には `peak_job_bytes`（束の確保の最大）と `limit_bytes` が付く（Windows でなければ None）
    """
    kw: dict = {"cwd": cwd, "env": dict(os.environ if env is None else env), "text": text, "encoding": encoding}
    if capture_output:
        kw["stdout"] = subprocess.PIPE
        kw["stderr"] = subprocess.PIPE
    if input is not None:
        kw["stdin"] = subprocess.PIPE
    if not IS_WINDOWS:   # 上限の仕組みが Windows の物。このアプリは Windows だけなので、通すだけ
        r = subprocess.run(args, input=input, timeout=timeout, check=check, **kw)
        r.peak_job_bytes = None
        r.limit_bytes = None
        return r

    lim = limit_bytes() if limit is None else limit
    kw["env"][LIMIT_ON_ENV] = "1"
    job = _LimitedJob(lim)
    try:
        proc = subprocess.Popen(args, creationflags=CREATE_SUSPENDED, **kw)
        try:
            job.assign_and_resume(proc)   # 束へ入れてから動かす。入れられなければ、上限なしでは回さない
        except BaseException:
            proc.kill()
            proc.wait()
            raise
        stop = threading.Event()
        watcher = threading.Thread(target=_watch, args=(job, stop), daemon=True)
        watcher.start()
        timed_out: subprocess.TimeoutExpired | None = None
        try:
            out, err = proc.communicate(input, timeout)
        except subprocess.TimeoutExpired as e:
            job.terminate()   # 子・孫も含めて止める
            out, err = proc.communicate()
            timed_out = e
        except BaseException:
            job.terminate()
            proc.wait()
            raise
        finally:
            stop.set()
            watcher.join(WATCH_JOIN_SEC)
        while job.poll(0):   # 見張りが受ける前に終わった通知を拾う
            pass
        peak = job.peak_bytes()
        if job.exceeded:
            tail = (err or "")[-1500:] if isinstance(err, str) else ""
            raise NodeMemoryLimitExceeded(
                f"node がメモリの上限（{lim // (1024 * 1024)} MB）を超えようとしたので、束ごと止めた"
                f"（確保の最大 {peak // (1024 * 1024)} MB）。時間切れではない。\n{tail}")
        if timed_out is not None:
            raise subprocess.TimeoutExpired(args, timeout, output=out, stderr=err)
        r = subprocess.CompletedProcess(args, proc.returncode, out, err)
        if check and r.returncode != 0:
            raise subprocess.CalledProcessError(r.returncode, args, output=out, stderr=err)
        r.peak_job_bytes = peak
        r.limit_bytes = lim
        return r
    finally:
        job.close()
