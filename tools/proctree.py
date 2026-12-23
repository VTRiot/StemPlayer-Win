"""起こした物を、時間切れのときに子孫ごと止める（tools/stemplayer_exe.py の ffmpeg の導入が使う）。

app/winjob.py は app を読み込むことになるので、入口の仕事には使えない。親だけを止めると孫が残るので、Windows のジョブ（束）に入れて止める。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import subprocess
import time

CREATE_SUSPENDED = 0x00000004            # Windows API の定数（winbase.h）
JOB_BASIC_ACCOUNTING = 1                 # JobObjectBasicAccountingInformation（winnt.h）
JOB_EXTENDED_LIMIT = 9                   # JobObjectExtendedLimitInformation（winnt.h）
KILL_ON_JOB_CLOSE = 0x00002000           # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE（winnt.h）
STOP_EXIT_CODE = 1                       # 止めた物の終了コード（意味は無い）
STOP_WAIT_SEC = 10                       # 【仮置き】止めた後、消えるのを待つ上限
STOP_POLL_SEC = 0.05


class _Accounting(ctypes.Structure):
    _fields_ = [("times", ctypes.c_int64 * 4), ("TotalPageFaultCount", wt.DWORD), ("TotalProcesses", wt.DWORD),
                ("ActiveProcesses", wt.DWORD), ("TotalTerminatedProcesses", wt.DWORD)]


class _ExtendedLimit(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wt.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wt.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wt.DWORD), ("SchedulingClass", wt.DWORD),
                ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


def _kernel32():  # noqa: ANN202
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    k32.CreateJobObjectW.restype = wt.HANDLE
    k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    k32.GetCurrentProcess.restype = wt.HANDLE
    k32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
    k32.QueryInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    return k32


def reset_dll_dir() -> None:
    """exe（PyInstaller）が決めた DLL の探し場所を元に戻す。起こす物へ引き継がれ、束の中の DLL を読ませないため（PyInstaller の文書の定め）。"""
    ctypes.WinDLL("kernel32").SetDllDirectoryW(None)


def hold_tree() -> int | None:
    """いまのプロセスを、終わると中の全部が止まる束に入れる（後で起こす物も自動で入る）。このプロセスが途中で強制終了されても、
    起こした物（止めたまま起こした直後を含む）を残さないため。返す取っ手は、終わるまで閉じない。入れられなければ None（仕事は続ける）。"""
    k32 = _kernel32()
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None
    info = _ExtendedLimit(LimitFlags=KILL_ON_JOB_CLOSE)
    if (k32.SetInformationJobObject(job, JOB_EXTENDED_LIMIT, ctypes.byref(info), ctypes.sizeof(info))
            and k32.AssignProcessToJobObject(job, k32.GetCurrentProcess())):
        return job
    k32.CloseHandle(job)
    return None


def _stop(k32, job, proc: subprocess.Popen) -> None:  # noqa: ANN001
    """子孫ごと止めて、消えるまで待つ。束に入れられなかったときは taskkill で親子をたどる。"""
    if job and k32.TerminateJobObject(job, STOP_EXIT_CODE):
        info = _Accounting()
        deadline = time.monotonic() + STOP_WAIT_SEC
        while (k32.QueryInformationJobObject(job, JOB_BASIC_ACCOUNTING, ctypes.byref(info), ctypes.sizeof(info), None)
               and info.ActiveProcesses and time.monotonic() < deadline):
            time.sleep(STOP_POLL_SEC)
    else:
        taskkill = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "taskkill.exe")
        try:
            subprocess.run([taskkill, "/T", "/F", "/PID", str(proc.pid)], stdin=subprocess.DEVNULL,
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW, timeout=STOP_WAIT_SEC)
        except (OSError, subprocess.SubprocessError):
            pass
    proc.kill()
    try:
        proc.wait(STOP_WAIT_SEC)
    except subprocess.TimeoutExpired:
        pass


def run_tree(cmd: list[str], out, timeout: float, suspend: bool = True) -> int | None:  # noqa: ANN001
    """窓を出さず・標準入力を閉じて起こし、終了コードを返す。時間切れは子孫ごと止めて None。起こせなければ OSError。
    suspend=False は、hold_tree が効かなかったとき。止めたまま起こした直後にこのプロセスが消えると、動けない物が残るので、すぐ動かす。"""
    k32 = _kernel32()
    # 止めたまま起こし、束に入れてから動かす（先に生まれた子が束の外に残らないように）
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NO_WINDOW | (CREATE_SUSPENDED if suspend else 0))
    job = k32.CreateJobObjectW(None, None)
    try:
        if job and not k32.AssignProcessToJobObject(job, int(proc._handle)):
            k32.CloseHandle(job)
            job = None
        if suspend:
            ntdll = ctypes.WinDLL("ntdll")
            ntdll.NtResumeProcess.argtypes = [wt.HANDLE]
            if ntdll.NtResumeProcess(int(proc._handle)):
                proc.kill()
                raise OSError("起こした物を動かせない")
        try:
            return proc.wait(timeout)
        except subprocess.TimeoutExpired:
            _stop(k32, job, proc)
            return None
    finally:
        if job:
            k32.CloseHandle(job)
