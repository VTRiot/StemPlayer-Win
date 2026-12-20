"""試験の土台: 切り出し・接続を数える聞き耳・入口を回す道具 run_cli。

作った音（切り出しの MP3）は _work/test_cut/ に置く（リポジトリに入る場所へ置かない）。
待ち時間などの数は config/default.toml の [tests] から読む。
"""
from __future__ import annotations

import json
import queue
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from stemcore import config

REPO_ROOT = config.REPO_ROOT
CUT_DIR = REPO_ROOT / "_work" / "test_cut"
READY_WORD = "用意できた"
GO_LINE = "始めてよい"
TEST_JOB = 7  # 試験が入口へ渡す任意のジョブの番号（通知と meta.json に戻ってくることを見る）


def tcfg() -> dict:
    return config.load()["tests"]


def song_path() -> Path:
    """指定の曲。無ければ、飛ばさずに失敗にする（飛ばした試験は「通った」と扱わない）。"""
    import pytest

    p = REPO_ROOT / tcfg()["song"]
    if not p.is_file():
        pytest.fail(f"指定の曲を `MusicSource/` に置いてください: {p}", pytrace=False)
    return p


def cut_mp3(src: Path, dest: Path, start_sec: float, length_sec: float) -> Path:
    """src の start_sec 秒目から length_sec 秒を ffmpeg で MP3 に切り出す（H9）。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    cmd = [config.load()["decode"]["ffmpeg"], "-v", "error", "-y",
           "-ss", str(start_sec), "-t", str(length_sec), "-i", str(src),
           "-vn", "-c:a", "libmp3lame", "-q:a", "2", "-f", "mp3", str(dest)]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=tcfg()["cut_timeout_sec"])
    if r.returncode != 0 or not dest.is_file():
        raise RuntimeError(f"切り出しに失敗: {r.stderr.decode(errors='replace')[-300:]}")
    return dest


class Listener:
    """127.0.0.1 で接続を数える（外の役）。データは返さず、すぐ閉じる。"""

    BACKLOG = 16  # 同時に待たせる接続の数（数えるだけなので性能の値。合否に効かない）

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(self.BACKLOG)
        self.sock.settimeout(tcfg()["listener_poll_sec"])
        self.port = self.sock.getsockname()[1]
        self.count = 0
        self._stop = False
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop:
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            self.count += 1
            conn.close()

    def close(self) -> None:
        self._stop = True
        self._thread.join(timeout=tcfg()["listener_join_sec"])
        self.sock.close()


@dataclass
class CliResult:
    returncode: int
    notices: list[dict] = field(default_factory=list)  # 標準出力の JSON の行
    raw_lines: list[str] = field(default_factory=list)
    stderr: str = ""
    ready_seen: bool = False


def _is_ready(line: str) -> bool:
    try:
        obj = json.loads(line)
    except ValueError:
        return READY_WORD in line
    return READY_WORD in [v for v in obj.values() if isinstance(v, str)] if isinstance(obj, dict) else False


class CliProc:
    """入口の子と、標準出力・標準エラーを読む係。標準エラーも読み続ける（溜まって子が止まらないように）。"""

    def __init__(self, args: list[str], env: dict | None = None) -> None:
        cmd = [sys.executable, "-m", "stemcore.cli", *args]
        self.proc = subprocess.Popen(cmd, cwd=REPO_ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, env=env, text=True, encoding="utf-8")
        self.lines: queue.Queue = queue.Queue()
        self.err_chunks: list[str] = []
        threading.Thread(target=self._pump_out, daemon=True).start()
        self._err_thread = threading.Thread(target=self._pump_err, daemon=True)
        self._err_thread.start()

    def _pump_out(self) -> None:
        for ln in self.proc.stdout:
            self.lines.put(ln.rstrip("\r\n"))
        self.lines.put(None)

    def _pump_err(self) -> None:
        for ln in self.proc.stderr:
            self.err_chunks.append(ln)

    def get_line(self, timeout: float) -> str | None:
        """次の 1 行。出力が閉じたら None。時間切れは TimeoutError。"""
        try:
            return self.lines.get(timeout=max(0.0, timeout))
        except queue.Empty:
            raise TimeoutError("入口の出力が来なかった") from None

    def send_go(self) -> None:
        self.proc.stdin.write(GO_LINE + "\n")
        self.proc.stdin.flush()

    def close_stdin(self) -> None:
        try:
            self.proc.stdin.close()
        except OSError:
            pass

    def stderr_text(self) -> str:
        self._err_thread.join(timeout=tcfg()["listener_join_sec"])
        return "".join(self.err_chunks)


def run_cli(args: list[str], env: dict | None = None, send_go: bool = True,
            wait_sec: float | None = None) -> CliResult:
    """入口を回す。製品の親と同じ順: 子を起こす →「用意できた」を待つ →「始めてよい」を送る
    → 出力を最後まで読む → 終了を待つ（上限つき。H7）。"""
    wait = wait_sec or tcfg()["cli_wait_sec"]
    cp = CliProc(args, env)
    res = CliResult(returncode=-1)
    deadline = time.monotonic() + wait
    sent = False
    try:
        while True:
            try:
                ln = cp.get_line(deadline - time.monotonic())
            except TimeoutError:
                cp.proc.kill()
                raise TimeoutError(f"入口が {wait} 秒で終わらなかった") from None
            if ln is None:
                break
            res.raw_lines.append(ln)
            try:
                res.notices.append(json.loads(ln))
            except ValueError:
                pass
            if not sent and _is_ready(ln):
                res.ready_seen = True
                sent = True
                if send_go:
                    cp.send_go()
                else:
                    cp.close_stdin()
        cp.close_stdin()
        res.returncode = cp.proc.wait(timeout=max(tcfg()["cli_min_wait_sec"], deadline - time.monotonic()))
        res.stderr = cp.stderr_text()
    finally:
        if cp.proc.poll() is None:
            cp.proc.kill()
    return res
