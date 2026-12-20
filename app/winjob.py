"""Windows のジョブ（束）: 子と、子が起こす物をまとめて止め、本数を数える（計画 §1-4・P5）。

`tools/probe_jobkill.py` で実機で確かめた作りを写した（元は変えていない）。
- 束には「持ち主が消えたら全部終わらせる」の指定（KILL_ON_JOB_CLOSE）を付ける
- 中止は束ごとの強制終了（TerminateJobObject）。P5 で 4 本が 0.01 秒で 0 本になった
- 「束が 0 本」は、束に動いているプロセスの数を Windows に問い合わせて確かめる

Windows だけの部品なので `app/` に置く（`stemcore/` は読み込まない・読み込まれない）。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import sys

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000  # Windows API の定数（winnt.h）
JobObjectBasicAccountingInformation = 1      # 同上
JobObjectExtendedLimitInformation = 9        # 同上
DEFAULT_TERMINATE_CODE = 1                   # 強制終了されたプロセスの終了コード（意味は無い）
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000   # Windows API の定数（winnt.h）。束に入っているかを問うのに要る最小の権利
ERROR_INVALID_PARAMETER = 87                 # OpenProcess が「その番号のプロセスは無い」と返すときの値（winerror.h）
SYNCHRONIZE = 0x00100000                     # Windows API の定数（winnt.h）。WaitForSingleObject で待つのに要る権利
WAIT_TIMEOUT = 0x102                         # WaitForSingleObject が「まだ動いている」と返すときの値（winerror.h）
WAIT_OBJECT_0 = 0                           # WaitForSingleObject が「もう終わっている」と返すときの値（winbase.h）


class _BasicLimit(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wt.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wt.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wt.DWORD),
        ("SchedulingClass", wt.DWORD),
    ]


class _IoCounters(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _ExtLimit(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimit),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class _Accounting(ctypes.Structure):
    _fields_ = [
        ("TotalUserTime", ctypes.c_int64),
        ("TotalKernelTime", ctypes.c_int64),
        ("ThisPeriodTotalUserTime", ctypes.c_int64),
        ("ThisPeriodTotalKernelTime", ctypes.c_int64),
        ("TotalPageFaultCount", wt.DWORD),
        ("TotalProcesses", wt.DWORD),
        ("ActiveProcesses", wt.DWORD),
        ("TotalTerminatedProcesses", wt.DWORD),
    ]


def _load_kernel32():  # noqa: ANN202
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wt.LPCWSTR]
    k32.CreateJobObjectW.restype = wt.HANDLE
    k32.SetInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD]
    k32.SetInformationJobObject.restype = wt.BOOL
    k32.AssignProcessToJobObject.argtypes = [wt.HANDLE, wt.HANDLE]
    k32.AssignProcessToJobObject.restype = wt.BOOL
    k32.TerminateJobObject.argtypes = [wt.HANDLE, wt.UINT]
    k32.TerminateJobObject.restype = wt.BOOL
    k32.QueryInformationJobObject.argtypes = [wt.HANDLE, ctypes.c_int, ctypes.c_void_p, wt.DWORD, ctypes.c_void_p]
    k32.QueryInformationJobObject.restype = wt.BOOL
    k32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
    k32.OpenProcess.restype = wt.HANDLE
    k32.IsProcessInJob.argtypes = [wt.HANDLE, wt.HANDLE, ctypes.POINTER(wt.BOOL)]
    k32.IsProcessInJob.restype = wt.BOOL
    k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
    k32.WaitForSingleObject.restype = wt.DWORD
    k32.CloseHandle.argtypes = [wt.HANDLE]
    k32.CloseHandle.restype = wt.BOOL
    return k32


_K32 = _load_kernel32() if sys.platform == "win32" else None


def _check(ok: int, what: str) -> None:
    if not ok:
        raise OSError(f"{what} が失敗しました（winerror {ctypes.get_last_error()}）")


class WinJob:
    """Windows のジョブ 1 つ。失敗は OSError で知らせる（呼ぶ側が「束へ入れられない」などに振り分ける）。"""

    def __init__(self) -> None:
        if _K32 is None:
            raise OSError("Windows のジョブは Windows でだけ使えます")
        self._handle = _K32.CreateJobObjectW(None, None)
        _check(self._handle, "CreateJobObjectW")
        info = _ExtLimit()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        try:
            _check(_K32.SetInformationJobObject(self._handle, JobObjectExtendedLimitInformation,
                                                ctypes.byref(info), ctypes.sizeof(info)),
                   "SetInformationJobObject")
        except OSError:
            self.close()
            raise

    def assign(self, child) -> None:  # noqa: ANN001
        """子（`handle` に Windows のプロセスのハンドルを持つ物）を束へ入れる。"""
        self._require_open()
        _check(_K32.AssignProcessToJobObject(self._handle, int(child.handle)), "AssignProcessToJobObject")

    def terminate(self, exit_code: int = DEFAULT_TERMINATE_CODE) -> None:
        """束の中のプロセスを全部、強制終了する。"""
        self._require_open()
        _check(_K32.TerminateJobObject(self._handle, exit_code), "TerminateJobObject")

    def active_count(self) -> int:
        """束の中で動いているプロセスの数。"""
        self._require_open()
        acct = _Accounting()
        _check(_K32.QueryInformationJobObject(self._handle, JobObjectBasicAccountingInformation,
                                              ctypes.byref(acct), ctypes.sizeof(acct), None),
               "QueryInformationJobObject")
        return int(acct.ActiveProcesses)

    def outside_pids(self, pids: list[int]) -> list[int]:
        """pids のうち、この束に入っていない物（動いている物だけ）の番号。

        もう無い物・調べている間に終わった物は数えない（束の外で動いている物ではないので）。
        調べられなかったら OSError（呼ぶ側は「入っていない」と同じに扱う）。
        """
        self._require_open()
        out: list[int] = []
        for pid in pids:
            h = _K32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | SYNCHRONIZE, False, int(pid))
            if not h:
                if ctypes.get_last_error() == ERROR_INVALID_PARAMETER:
                    continue  # その番号のプロセスはもう無い
                _check(0, f"OpenProcess（pid {pid}）")
            try:
                inside = wt.BOOL()
                _check(_K32.IsProcessInJob(h, self._handle, ctypes.byref(inside)), f"IsProcessInJob（pid {pid}）")
                if inside.value:
                    continue
                waited = _K32.WaitForSingleObject(h, 0)
                if waited == WAIT_OBJECT_0:
                    continue  # 終わった物は束から外れる。束の外で動いているのではない
                if waited != WAIT_TIMEOUT:
                    _check(0, f"WaitForSingleObject（pid {pid}）")  # 調べられなかった
                out.append(int(pid))  # まだ動いている
            finally:
                _K32.CloseHandle(h)
        return out

    def close(self) -> None:
        """束を手放す。まだ動いている物があれば、KILL_ON_JOB_CLOSE の指定で終わらされる。"""
        h, self._handle = getattr(self, "_handle", None), None
        if h:
            _K32.CloseHandle(h)

    def _require_open(self) -> None:
        if not self._handle:
            raise OSError("束はもう手放されています")
