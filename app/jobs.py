"""親の側（計画 §1-3・§1-4・§3-3）: 分離のジョブの状態を 1 つの錠で持ち、子を起こし、終わり方を決める。

M2-B1 の範囲: 子を起こす（§1-4「起こすとき」の段 1〜4）・子が自分で終わったときの終わり方の判定・
状態の入れ物（錠）。M2-B2 の範囲: 中止の 5 秒の時計・窓を閉じるとき（`shutdown`）・結果の検査（`validate_result`）。
M2-B3a の範囲: 選曲の受け付け・読み込みの返事・片付け。M2-B3b の範囲: 進み具合の通知の採否（`_handle_notice`）・
表示の中身（`snapshot()` の progress）・記録のファイル（`FileSink`。製品の入口 `JobManager.for_app()` が使う）。

親は重い部品（torch・demucs）を読み込まない。子は `python -m stemcore.cli separate` で起こす。
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import psutil

from stemcore import config, i18n
from stemcore.cli import EXIT_NO_GO, GO_LINE
from stemcore.i18n import t
from stemcore.progress import (STAGE_COMPUTE, STAGE_DONE, STAGE_FAILED, STAGE_PREPARE, STAGE_READY,
                               STAGE_WRITE)
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path

from .library import _meta_key, _meta_source_path, _plain_dir, _read_meta, normalize_key
from .original import KIND_ORIGINAL, KIND_STEMS, ORIGINAL_NAME, prepare_original
from .winjob import WinJob

# 親が持つ状態（計画 §1-3。R の中の E・F の区別は画面の側が持つ）
STATE_A = "A"  # 曲なし
STATE_S = "S"  # 選んだ
STATE_B = "B"  # 分離中
STATE_C = "C"  # 中止中
STATE_D = "D"  # 読み込み中
STATE_R = "R"  # 結果あり
STATE_G = "G"  # 操作不能
ALL_STATES = (STATE_A, STATE_S, STATE_B, STATE_C, STATE_D, STATE_R, STATE_G)

# ジョブの終わり方（錠の中で 1 回だけ決める。決めた後は変えない）
OUTCOME_SUCCESS = "success"
OUTCOME_FAILED = "failed"
OUTCOME_CANCELLED = "cancelled"
OUTCOME_STUCK = "stuck"  # 止められたか分からない（→ G）
# 決まった時点で、束が 0 本だと確かめてある終わり方（止められたか分からない、だけが確かめていない）
_ZERO_CONFIRMED = (OUTCOME_SUCCESS, OUTCOME_FAILED, OUTCOME_CANCELLED)

# 画面に出す文（計画 §1-3・§1-4・§1-5 の表）は辞書（config/lang/<言語>.toml の [job]・[progress]）にある。
# `jobs.MSG_*` の名前は、辞書から取る読み方として残す（下の `__getattr__`。取るたびに辞書を引く）。
# 製品のコードは `t("job.…")` を直に呼ぶ。記録の reason は "not_mp3" のまま（記録を読む物を壊さない）
_MESSAGE_KEYS = {
    "MSG_START_FAILED": "job.start_failed",
    "MSG_CANCELLED": "job.cancelled",
    "MSG_NOT_EXITED": "job.not_exited",
    "MSG_OUTPUT_NOT_CLOSED": "job.output_not_closed",
    "MSG_STUCK": "job.stuck",
    "MSG_RESULT_INVALID": "job.result_invalid",
    "MSG_NOT_AUDIO": "job.not_audio",
    "MSG_NOT_MP3": "job.not_audio",  # 旧名（M7-formats より前の試験が使う）
    "MSG_LOAD_TIMEOUT": "job.load_timeout",
    "MSG_LOAD_FAILED": "job.load_failed",  # 画面が失敗の返事に原因の文を付けなかったとき
    "MSG_PROGRESS_PREPARE": "progress.prepare",
    "MSG_PROGRESS_COMPUTE": "progress.compute",
    "MSG_PROGRESS_WRITE": "progress.write",
    "MSG_PROGRESS_CANCEL": "progress.cancel",
    "MSG_PROGRESS_LOAD": "progress.load",
}


def __getattr__(name: str) -> str:
    key = _MESSAGE_KEYS.get(name)
    if key is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    return t(key)

# 子の通知の段のうち、親が採る物（これ以外の段名は形の合わない行として捨てる）
_KNOWN_STAGES = (STAGE_READY, STAGE_PREPARE, STAGE_COMPUTE, STAGE_WRITE, STAGE_DONE, STAGE_FAILED)
_SECONDS_PER_MINUTE = 60  # 真の定数（時間の単位）

# float32 の WAV の 1 サンプル（1 チャンネル）の大きさ。stemcore.stemset の WAV_SUBTYPE = "FLOAT" による真の定数
_BYTES_PER_SAMPLE = 4

# 子との約束の語（stemcore の定数を使う。親が読んでよい向き）
_NOTICE_KEYS = ("job", "seq", "stage")


def validate_result(rec: "JobRecord") -> str | None:
    """成功の条件の 1 つ（計画 §3-3）: 結果のフォルダの `meta.json` が読める・ジョブの番号が今のジョブと同じ
    （無い・違うは不合格）・サンプルの数が 1 以上・4 本の WAV があり、大きさが「サンプルの数 × チャンネル数 × 4 バイト」
    以上。合格なら None、不合格なら画面に出す文。例外は呼ぶ側（`_run_validate`）が失敗にする。"""
    d = Path(rec.out_dir)

    def bad(key: str, **values: str) -> str:
        return t("result.invalid", base=t("job.result_invalid"), why=t(key, **values))

    try:
        meta = json.loads((d / META_NAME).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return bad("result.file_missing", name=META_NAME)
    except (OSError, ValueError):
        return bad("result.file_unreadable", name=META_NAME)
    if not isinstance(meta, dict):
        return bad("result.meta_shape", name=META_NAME)
    if "job" not in meta:
        return bad("result.job_missing")
    if isinstance(meta["job"], bool) or meta["job"] != rec.job:
        return bad("result.job_mismatch")
    samples = meta.get("samples")
    if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1:
        return bad("result.samples_invalid")
    need = samples * config.load()["audio"]["channels"] * _BYTES_PER_SAMPLE
    # 種類の無い記録（この関数だけを使う、前からの呼び手）は、今までどおり 4 パートの結果として検査する
    if getattr(rec, "kind", KIND_STEMS) == KIND_ORIGINAL:
        if meta.get("kind") != KIND_ORIGINAL:
            return bad("result.meta_shape", name=META_NAME)
        path = d / ORIGINAL_NAME
        try:
            if not path.is_file():
                return bad("result.file_missing", name=path.name)
            size = path.stat().st_size
        except OSError:
            return bad("result.file_missing", name=path.name)
        if size < need:
            return bad("result.file_too_small", name=path.name)
        return None
    for name in STEM_NAMES:
        path = stem_path(d, name)
        try:
            size = path.stat().st_size
        except OSError:
            return bad("result.file_missing", name=path.name)
        if size < need:
            return bad("result.file_too_small", name=path.name)
    return None


def _resolved(p: Path | str) -> Path:
    """比べるための絶対パス（大文字小文字・相対・`..` の違いをならす）。解けなければ、絶対にしただけの物。"""
    try:
        return Path(p).resolve()
    except OSError:
        return Path(p).absolute()


def configured_logs_dir() -> Path:
    """記録のファイルの置き場（設定の `[separate] logs_dir`。子の予期しない失敗の記録と同じ場所）。"""
    return config.DATA_ROOT / config.load()["separate"]["logs_dir"]


def _app_logs_dir() -> Path:
    """製品の入口（`for_app`）が使う置き場。試験はここを差し替えて、本物の `_work/logs/` へ書かない。"""
    return configured_logs_dir()


class FileSink:
    """記録をファイルへ 1 行 1 件の JSON で書き足す関数（`EventLog(sink=…)` へ渡す）。

    - 1 行 = {"t": 時刻（ミリ秒まで・ローカル）, "event": 名前, …}。書くたびに開いて閉じる（落ちても行が残る）
    - 大きさが `max_bytes` を超えていたら、書く前に 1 つ前の世代（`<名前>.1`）へ回す。古い世代は 1 つだけ残し、
      それより古い物は消える（大きくなり過ぎない）
    - 書けなくても例外は呼び元（`EventLog.write`）が握りつぶす。親の処理は止まらない（H5）"""

    def __init__(self, directory: Path, name: str | None = None, max_bytes: int | None = None) -> None:
        cfg = config.load()["app"]
        self.directory = Path(directory)
        self.path = self.directory / (name or cfg["log_file"])
        self.max_bytes = cfg["log_max_bytes"] if max_bytes is None else max_bytes
        self._lock = threading.Lock()

    def __call__(self, entry: dict) -> None:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
        ms = int((time.time() % 1) * 1000)
        line = json.dumps({"t": f"{stamp}.{ms:03d}", **entry}, ensure_ascii=False, default=str) + "\n"
        with self._lock:
            self.directory.mkdir(parents=True, exist_ok=True)
            self._rotate_if_big()
            with open(self.path, "a", encoding="utf-8", newline="\n") as f:
                f.write(line)

    def _rotate_if_big(self) -> None:
        try:
            big = self.path.stat().st_size > self.max_bytes
        except OSError:
            return  # まだ無い
        if big:
            os.replace(self.path, self.path.with_name(self.path.name + ".1"))


class EventLog:
    """記録（計画 §3-3）。メモリーに積み（試験が中身を見る）、`sink` があれば 1 件ずつ書き出す。
    書き出しの失敗は握りつぶす（記録の失敗で親の処理を止めない）。"""

    def __init__(self, sink: Callable[[dict], None] | None = None) -> None:
        self.entries: list[dict] = []
        self._sink = sink
        self._lock = threading.Lock()

    def write(self, event: str, **fields: Any) -> None:  # noqa: ANN401
        entry = {"event": event, **fields}
        with self._lock:
            self.entries.append(entry)
        if self._sink is not None:
            try:
                self._sink(entry)
            except Exception:  # 記録の失敗で本流を止めない（H5 と同じ考え方）
                pass

    def find(self, event: str) -> list[dict]:
        with self._lock:
            return [e for e in self.entries if e["event"] == event]


class RealChild:
    """本物の子（`subprocess.Popen`）の包み。親は、ここに挙げた入口だけを使う（偽物も同じ入口を持つ）:
    stdin・stdout・pid・handle・poll()・wait(timeout)・kill()・stderr_tail()。"""

    def __init__(self, popen: subprocess.Popen, stderr_lines: int) -> None:
        self._p = popen
        self.stdin = popen.stdin
        self.stdout = popen.stdout
        self.pid = popen.pid
        self.handle = int(popen._handle)  # Windows のプロセスのハンドル。P5 でこの形で束へ入れられると確かめた
        self._tail: deque[str] = deque(maxlen=stderr_lines)
        # 標準エラーは読み続ける（溜まって子が止まらないように）。子が消えれば閉じて終わる
        threading.Thread(target=self._pump_err, daemon=True).start()

    def _pump_err(self) -> None:
        try:
            for ln in self._p.stderr:
                self._tail.append(ln.rstrip("\r\n"))
        except (OSError, ValueError):
            pass

    def poll(self) -> int | None:
        return self._p.poll()

    def wait(self, timeout: float | None = None) -> int:
        return self._p.wait(timeout=timeout)

    def kill(self) -> None:
        try:
            self._p.kill()
        except OSError:
            pass

    def stderr_tail(self) -> list[str]:
        return list(self._tail)


CHILD_FLAG = "--stemcore-child"  # exe が自分を子として起こすときの隠しの引数（入口が見て、子の入口へ回す）


def _is_exe() -> bool:
    """exe（まとめた物）として動いているか。見分けを書く所は、ここの 1 か所だけ（D7）。"""
    return bool(getattr(sys, "frozen", False))


def child_python() -> tuple[str, dict[str, str] | None, int]:
    """Python として子を起こす時の、実行体・環境変数（None は親のまま）・起こす時の印。

    `.venv` の python は、起こすと本物の Python を子として起こす中継。端末を持つ python は、端末の係（conhost）を連れてくる。
    どちらも、混んだ機械では子を束へ入れる前に生まれて束の外に残り、分離を始められない（H76）。そこで、本物の Python を直に起こし
    （`.venv` の部品は環境変数で見える。標準の multiprocessing と同じやり方）、端末も持たせない。
    これで「始めてよい」の前に、中継と端末の係は生まれない（起動の時に別のプロセスを起こす部品を入れた環境は、`_check_membership` が見る）。"""
    if sys.platform != "win32":
        return sys.executable, None, 0
    base = getattr(sys, "_base_executable", None) or sys.executable
    if os.path.normcase(base) == os.path.normcase(sys.executable):
        return sys.executable, None, subprocess.DETACHED_PROCESS
    return base, {**os.environ, "__PYVENV_LAUNCHER__": sys.executable}, subprocess.DETACHED_PROCESS


def child_command(in_path: Path, out_dir: Path, job: int) -> list[str]:
    """子を起こす命令。exe（まとめた物）のときは、同じ exe に隠しの引数を付ける（`sys.executable -m` は exe では成り立たない）。
    開発の起こし方のときは `python -m stemcore.cli`（どの python かは `child_python`）。"""
    tail = ["separate", "--in", str(in_path), "--out", str(out_dir), "--job", str(job)]
    if _is_exe():
        return [sys.executable, CHILD_FLAG, *tail]
    return [child_python()[0], "-m", "stemcore.cli", *tail]


def child_cwd() -> Path:
    """子の作業フォルダ。exe のときは書く根（束の中を作業場所にしない。無ければ作る）、開発のときは今まで通り REPO_ROOT。"""
    if _is_exe():
        config.DATA_ROOT.mkdir(parents=True, exist_ok=True)
        return config.DATA_ROOT
    return config.REPO_ROOT


def default_spawn(in_path: Path, out_dir: Path, job: int) -> RealChild:
    """子を起こす（開発は `python -m stemcore.cli separate`、exe は同じ exe に隠しの引数）。窓は出さない。起こせなければ OSError。"""
    return spawn_command(child_command(in_path, out_dir, job))


def spawn_command(cmd: list[str]) -> RealChild:
    """子の命令を、製品の環境・印・管で起こす（試験の偽物の子も、ここを通す）。"""
    env, flags = (None, getattr(subprocess, "CREATE_NO_WINDOW", 0)) if _is_exe() else child_python()[1:]
    p = subprocess.Popen(cmd, cwd=child_cwd(), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8", creationflags=flags)
    return RealChild(p, config.load()["process"]["stderr_tail_lines"])


class _PidRef(int):
    """番号に、数えた時点のプロセス（`proc`）を持たせた物。止める前に「同じ物か」を確かめるのに使う。
    ただの int としても使える（束への問い合わせ・試験の偽物は番号だけを見る）。"""

    proc: psutil.Process


def _ref(p: psutil.Process) -> _PidRef:
    r = _PidRef(p.pid)
    r.proc = p
    return r


def default_tree_pids(child: Any) -> list[int]:  # noqa: ANN401
    """子と、その時点で居る子孫（中継 exe の起こした実際の Python など）の番号。子がもう無ければ空。
    各番号は数えた時点のプロセスを持つ（番号の再利用で別の物を止めないため）。
    調べられなかったら psutil.Error（呼ぶ側が「確かめられない」に振り分ける）。"""
    try:
        p = psutil.Process(int(child.pid))
        return [_ref(p)] + [_ref(c) for c in p.children(recursive=True)]
    except psutil.NoSuchProcess:
        return []


def _proc_of(pid: int) -> psutil.Process | None:
    """数えた時点のプロセス。持っていない（ただの番号）なら今開く。もう無ければ None。開けなければ psutil.Error。"""
    p = getattr(pid, "proc", None)
    if p is not None:
        return p
    try:
        return psutil.Process(int(pid))
    except psutil.NoSuchProcess:
        return None


def _still_running(p: psutil.Process) -> bool:
    """数えた時点のその物が、まだ動いているか。番号が別の物に再利用されていれば False（別の物は「消えた」側に数えない）。"""
    try:
        if not p.is_running():  # 番号と開始時刻の組が違えば、別の物
            return False
        p.wait(0)               # 終わっているなら（ハンドルが残っていても）すぐ返る
        return False
    except psutil.TimeoutExpired:
        return True
    except psutil.NoSuchProcess:
        return False


def default_kill_pids(pids: list[int]) -> None:
    """番号のプロセスを止める（待たない）。数えた時点と同じ物だけを止める。止められなかった物は、
    消えたかの確かめ（`default_wait_gone`）で分かる。開けない物があれば psutil.Error（止まったと確かめられない）。"""
    for pid in pids:
        p = _proc_of(pid)
        if p is None or not p.is_running():
            continue
        try:
            p.kill()
        except psutil.Error:
            pass  # 止まったかは、消えたかの確かめで分かる


def default_wait_gone(pids: list[int], wait_sec: float) -> bool:
    """番号の物が全部いなくなるのを最長 wait_sec 待つ（0 なら 1 回見るだけ）。いなくなったと確かめられたら True。
    数えた時点と別の物（番号の再利用）は「いなくなった」側。開けない物があれば False。"""
    try:
        procs = [p for p in (_proc_of(pid) for pid in pids) if p is not None]
    except psutil.Error:
        return False
    poll = config.load()["process"]["poll_sec"]
    deadline = time.monotonic() + wait_sec
    while True:
        if not any(_still_running(p) for p in procs):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(poll)


@dataclass
class JobRecord:
    """1 回のジョブの持ち物。ジョブの番号・子・束・読んだ通知・終わり方。"""

    job: int
    in_path: Path
    out_dir: Path
    child: Any = None
    wjob: Any = None
    events: "queue.Queue[tuple[str, Any]]" = field(default_factory=queue.Queue)
    last_stage: str | None = None
    last_seq: int = 0
    failure_message: str | None = None   # 子が「失敗」の通知で知らせた原因の文
    outcome: str | None = None
    done: threading.Event = field(default_factory=threading.Event)  # 終わり方が決まったら立つ（試験が待つ）
    thread: threading.Thread | None = None
    load_started: float | None = None    # D に入った時刻（時計の値。読み込みを待つ時計の元）
    load_reported: bool = False          # 画面の読み込みの返事を 1 度採った（2 度目は捨てる）
    result_dropped: bool = False         # 結果のフォルダを消した（曲を替えた・読み込みの失敗・時間切れ）
    # 進み具合の表示の元（計画 §1-5。採った通知だけで更新する。時計の値は `JobManager._clock` のもの）
    b_started: float | None = None       # B に入った時刻
    view_stage: str | None = None        # 表示に効いた最後の段（prepare・compute・write。用意できた・完了・失敗は替えない）
    compute_done: int = 0
    compute_total: int = 0
    compute0_at: float | None = None     # `compute 0/N` を採った時刻（残りの目安の元）
    # 束の外に居た物（または子孫を数えられなかった場合）が「消えたと確かめられていない」間 True。窓を閉じる記録を zero にしない
    outside_unconfirmed: bool = False
    # 済んだ結果の控えの置き場（分離を起こす直前に、曲の場所・大きさ・更新の時刻から決めた物）。None は「控えに残さない」
    # （控えを使わない設定・`--restore` で戻した結果〔由来の曲の版が分からない〕・控えから始めた結果〔もう在る〕）
    cache_dir: Path | None = None
    kind: str = KIND_STEMS


class JobManager:
    """状態の入れ物。状態・ジョブの番号・原因の文は、1 つの錠（`lock`）の中でだけ読み書きする。"""

    def __init__(self, *, spawn: Callable[..., Any] = default_spawn,
                 job_factory: Callable[[], Any] = WinJob,
                 validate: Callable[[JobRecord], str | None] | None = None,
                 stems_root: Path | None = None,
                 exit_wait_sec: float | None = None,
                 ready_wait_sec: float | None = None,
                 poll_sec: float | None = None,
                 cancel_clock_sec: float | None = None,
                 exit_fn: Callable[[], None] | None = None,
                 load_wait_sec: float | None = None,
                 clock: Callable[[], float] = time.monotonic,
                 clean_on_start: bool = False,
                 keep: Path | None = None,
                 cache_root: Path | None = None,
                 tree_pids: Callable[[Any], list[int]] = default_tree_pids,
                 kill_pids: Callable[[list[int]], None] = default_kill_pids,
                 wait_gone: Callable[[list[int], float], bool] = default_wait_gone,
                 prepare_original: Callable[[Path, Path, int], None] = prepare_original,
                 log: EventLog | None = None) -> None:
        cfg = config.load()
        self.lock = threading.RLock()
        self.state = STATE_A
        self.error_text: str | None = None     # 画面に出す原因の文（A のとき）
        self.notice_text: str | None = None    # 画面に出す知らせ（「中止しました」など）
        self.current: JobRecord | None = None  # 今のジョブ（成功・失敗・中止の後も、次のジョブが始まるまで残す）
        self.job_counter = 0
        self._prepare_original = prepare_original
        self._opening_original = False
        self.select_id = 0                     # 選曲の番号（M2-B3 が受け付けの規則を足す）
        self.selected_path: Path | None = None
        self._spawn = spawn
        self._job_factory = job_factory
        self._validate = validate or validate_result  # 成功の前の、meta.json と WAV の検査（試験は差し替えられる）
        self._exit_fn = exit_fn or _hard_exit          # 窓を閉じるとき、最後に親を終わらせる関数（M3 が窓の後で呼ぶ）
        self._starting = False                         # 起こしている途中か（窓を閉じるときの記録用。錠を取らずに読む）
        self._starting_rec: JobRecord | None = None    # 束へ入れた後〜決まるまでの、起こしている途中のジョブ（錠を取らずに読む）
        self._closing = False                          # 窓を閉じる処理が始まったか（始まったら「始めてよい」を送らない）
        self._tree_pids = tree_pids                    # 子と子孫の番号を調べる関数（試験は差し替えられる）
        self._kill_pids = kill_pids                    # 束の外に居た物を止める関数（待たない。同上）
        self._wait_gone = wait_gone                    # 束の外に居た物が消えたことを確かめる関数（最長の待ちを渡す。同上）
        self.stems_root = Path(stems_root) if stems_root else config.DATA_ROOT / cfg["app"]["stems_dir"]
        # 済んだ結果の控えの置き場（無ければ控えを使わない＝今までどおり。`for_app` が既定の置き場を渡す）
        self.cache_root = Path(cache_root) if cache_root else None
        self.exit_wait_sec = cfg["process"]["exit_wait_sec"] if exit_wait_sec is None else exit_wait_sec
        self.ready_wait_sec = cfg["process"]["ready_wait_sec"] if ready_wait_sec is None else ready_wait_sec
        self.poll_sec = cfg["process"]["poll_sec"] if poll_sec is None else poll_sec
        self.cancel_clock_sec = cfg["process"]["cancel_clock_sec"] if cancel_clock_sec is None else cancel_clock_sec
        self.load_wait_sec = cfg["app"]["load_wait_sec"] if load_wait_sec is None else load_wait_sec
        self._select_suffixes = frozenset(s.lower() for s in cfg["decode"]["formats"])  # 読める形式の一覧と同じ（一覧は 1 つ）
        self._clock = clock                            # 読み込みを待つ時計の元（試験は偽の時計を渡す）
        self.log = log or EventLog()
        # 結果のフォルダを消す直前に、その番号を知らせる先（書き出しが、4 本を閉じてから消させるため。P2-2）
        self._release_listeners: list[Callable[[int], None]] = []
        if clean_on_start:
            self.clean_old_results(keep)

    @classmethod
    def for_app(cls, **kw: Any) -> "JobManager":  # noqa: ANN401
        """アプリの起動で使う入口。前の起動の結果を消してから始める（結果のフォルダの名前 job<番号> は起動ごとに
        1 から振るので、前の結果が残っていると混ざる）。M3 は `JobManager()` でなくこちらを使う。
        既定の `JobManager()` が消さないのは、試験などが既定の置き場を持つ manager を作っても、本物の結果を
        消さないため。

        記録は `_work/logs/`（設定の `logs_dir`）のファイルへも書く。`logs_dir` で置き場を替えられる（試験用）。
        `log` を渡したときは、それを使い、ファイルは作らない。

        `keep=<結果のフォルダ>` を渡すと、片付けはそのフォルダだけを残す（前の画面を渡して起きるとき。`restore_result`）。
        渡さなければ、今までどおり全部消す。"""
        kw.setdefault("clean_on_start", True)
        if "cache_root" not in kw:
            # 既定の置き場を使うときだけ、設定の控えの置き場を使う。置き場を替えた呼び手（試験など）は、その隣に置く
            # （試験が、本物の控えに触らないため）
            root = kw.get("stems_root")
            cache_dir = config.load()["app"]["cache_dir"]
            kw["cache_root"] = (Path(root).parent / Path(cache_dir).name) if root else config.DATA_ROOT / cache_dir
        logs_dir = kw.pop("logs_dir", None)
        if kw.get("log") is None:
            kw["log"] = EventLog(sink=FileSink(Path(logs_dir) if logs_dir else _app_logs_dir()))
            kw["log"].write("app_start", pid=os.getpid())
            i18n.set_reporter(kw["log"].write)  # 辞書の不備（鍵が無い・辞書が読めない）を、この記録へ 1 行残す
        return cls(**kw)

    # ------------------------------------------------------------------ 起動のときの片付け
    def clean_old_results(self, keep: Path | None = None) -> dict:
        """`stems_root` の下を全部消す（stems_root 自身は残す）。消せない物があっても止めず、記録に残す。
        `keep` があれば、`stems_root` の直下の子で、それと同じ場所の 1 つだけを消さずに残す（記録 `startup_clean` に `kept` を足す。
        `keep` が無いときの記録の形は今までどおり）。直下の子でない物を渡されたら、何も残さない（全部消す）。"""
        removed, failed, kept = 0, [], 0
        root = self.stems_root
        keep_at = _resolved(keep) if keep is not None else None
        try:
            entries = list(root.iterdir()) if root.is_dir() else []
        except OSError as e:
            self.log.write("startup_clean_failed", path=str(root), error=str(e))
            entries = []
        for p in entries:
            if keep_at is not None and _resolved(p) == keep_at:
                kept += 1
                continue
            try:
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                else:
                    p.unlink()
                removed += 1
            except FileNotFoundError:
                pass
            except OSError as e:
                failed.append(p.name)
                self.log.write("startup_clean_failed", path=str(p), error=str(e))
        info = {"removed": removed, "failed": len(failed)}
        if keep is not None:
            info["kept"] = kept
        self.log.write("startup_clean", **info)
        return info

    # ------------------------------------------------------------------ 状態の見え方
    def snapshot(self) -> dict:
        """問い合わせの返事（画面は、これをそのまま見せる）。D が時間切れなら、ここで →A にする（出来事 17。
        別の係は持たない: 問い合わせに答えるときに時間を見る）。

        項目: state・job・error・notice・select_id・progress。
        - job は、ジョブがある状態（B・C・D・R・G）の番号。曲なし（A）・選んだ（S）では None（前のジョブの番号を
          残すと、画面が古い番号で中止や返事を送れてしまう。親は番号の違いで捨てるが、返事の側で出さない）
        - progress は B・C・D のとき（計画 §1-5 の表）。それ以外は None。中身は `_progress_locked`"""
        with self.lock:
            dropped = self._expire_load_locked()
            has_job = self.state in (STATE_B, STATE_C, STATE_D, STATE_R, STATE_G) and self.current is not None
            snap = {"state": self.state, "job": self.current.job if has_job else None,
                    "error": self.error_text, "notice": self.notice_text, "select_id": self.select_id,
                    "progress": self._progress_locked()}
        if dropped is not None:
            self._drop_result_dir(dropped)
        return snap

    def _progress_locked(self) -> dict | None:
        """表示の中身（計画 §1-5 の表。錠の中で呼ぶ）。キー: bar（0〜1 か None）・text・elapsed_sec（B のときだけ）・
        elapsed_text・remaining_sec（compute k/N の k が 1 以上で、`compute 0/N` を採ってあるときだけ）・remaining_text。
        出さない項目は None。経過と残りは、呼ばれたときの時計から作る（問い合わせの間も進む）。"""
        rec = self.current
        out: dict = {"bar": None, "text": None, "elapsed_sec": None, "elapsed_text": None,
                     "remaining_sec": None, "remaining_text": None}
        if self.state == STATE_C:
            out["text"] = t("progress.cancel")
            return out
        if self.state == STATE_D:
            out["text"] = t("progress.load")
            return out
        if self.state != STATE_B or rec is None:
            return None
        now = self._clock()
        if rec.b_started is not None:
            out["elapsed_sec"] = max(0.0, now - rec.b_started)
            out["elapsed_text"] = t("progress.elapsed", time=_min_sec(out["elapsed_sec"]))
        if rec.view_stage == STAGE_WRITE:
            out["bar"], out["text"] = 1.0, t("progress.write")
        elif rec.view_stage == STAGE_COMPUTE:
            out["text"] = t("progress.compute")
            out["bar"] = rec.compute_done / rec.compute_total
            if rec.compute_done >= 1 and rec.compute0_at is not None:
                rest = max(0.0, now - rec.compute0_at) * (rec.compute_total - rec.compute_done) / rec.compute_done
                out["remaining_sec"] = rest
                out["remaining_text"] = t("progress.remaining", time=_min_sec(rest))
        else:  # まだ prepare が来ない・prepare
            out["bar"], out["text"] = 0.0, t("progress.prepare")
        return out

    # ------------------------------------------------------------------ 選曲（出来事 1・2）
    def select(self, path: str | Path) -> dict:
        """曲（MP3・m4a・WAV）を選ぶ。A・S・R のときだけ受け付け、B・C・D・G では何も変えずに断る。実在する対応の拡張子の物でなければ
        状態は変えず原因文だけを出す（A・S・R）。受け付けたら選曲の番号を 1 つ進める（「分離」はこの番号を付ける）。
        返すのは {"accepted": bool, "reason": ..., "select_id": 今の番号}。"""
        p = Path(path)
        with self.lock:
            dropped = self._expire_load_locked()
            if self.state not in (STATE_A, STATE_S, STATE_R):
                self.log.write("select_rejected", reason="state", state=self.state)
                res = {"accepted": False, "reason": "state", "select_id": self.select_id}
            elif p.suffix.lower() not in self._select_suffixes or not p.is_file():
                self.error_text = t("job.not_audio")
                self.log.write("select_rejected", reason="not_mp3", state=self.state)
                res = {"accepted": False, "reason": "not_mp3", "select_id": self.select_id}
            else:
                old = self.current if self.state == STATE_R else None  # R で選び直すと、前の結果は捨てる
                self._enter_selected(p)
                # path: 入れ替えの命令が、曲を選んだだけの画面（S）を戻すために読む
                self.log.write("select_accepted", select_id=self.select_id, was=STATE_R if old else None, path=str(p))
                res = {"accepted": True, "reason": None, "select_id": self.select_id}
                dropped = dropped or old
        if dropped is not None:
            self._drop_result_dir(dropped)
        return res

    # ------------------------------------------------------------------ 済んだ結果を受け取って始める
    def restore_result(self, result_dir: str | Path) -> bool:
        """済んだ結果のフォルダを受け取り、「読み込み中（D）」に入る（起動のときだけ使う。入れ替えた新しい版が、前の版の結果を引き継ぐ道）。
        あとは通常の分離の後と同じ: 画面が D を見て 4 本を読み込み、返事（`report_load`）で →R になる（分離はやり直さない）。

        受け付けるのは、状態が A で、フォルダが `stems_root` の直下の子で、`meta.json` が読めて（番号・`source.path`）、
        フォルダの名前が `job<番号>` で、曲のファイルが在り、結果の検査（`validate_result` と同じ検査）を通るとき。
        どれかが違えば、状態を何も変えず、記録 `restore_rejected`（reason は state・not_under_root・meta_unreadable・song_missing・invalid）
        を 1 行書いて False を返す（呼ぶ側は何もしない＝ふつうの起動。逃げ先はこの 1 つだけ）。
        受け付けたら、記録 `restore_result`（job・ok）を 1 行。窓を閉じたときの後始末は、成功で決まったジョブと同じ道を通る（束なし）。

        入れ替えの命令（tools/swap_exe.py の `check_result`）の事前の検査との違い（範囲の外。実行される行ではなく、前提の説明）: この検査は、フォルダの親を
        解決した後の場所で `stems_root` と比べ、フォルダの名前を `job<番号>` と照合する。命令の側は `stems_root / job<番号>` をそのまま見る。製品が作る
        `job<番号>` のフォルダと、製品が書く絶対の曲のパスでは同じ結果になる。大文字小文字だけ違う名前・ジャンクションでは、命令が通して、ここが断る事がある
        （断られたら、`restore_rejected` を書いて、ふつうの起動）。相対の曲のパスは、基準の作業フォルダが命令とここで違う（製品は絶対のパスを書く）。
        同じ前提が、起動の片付け（`clean_old_results` の `keep`）にも在る: 解決した場所だけで比べるので、同じ場所を指す直下の物が複数在れば、複数残す。"""
        d = _resolved(result_dir)
        with self.lock:
            if self.state != STATE_A:
                return self._restore_rejected("state", d, state=self.state)
            if d.parent != _resolved(self.stems_root) or not d.is_dir():
                return self._restore_rejected("not_under_root", d)
            try:
                meta = json.loads((d / META_NAME).read_text(encoding="utf-8"))
                job, song = meta["job"], Path(meta["source"]["path"])
                if isinstance(job, bool) or not isinstance(job, int):
                    raise TypeError("job is not int")
            except (OSError, ValueError, KeyError, TypeError):
                return self._restore_rejected("meta_unreadable", d)
            if job < 1 or d.name != f"job{job}":
                return self._restore_rejected("invalid", d, detail="folder_name")   # 番号と、フォルダの名前が合わない
            if not song.is_file():
                return self._restore_rejected("song_missing", d)
            rec = JobRecord(job=job, in_path=song, out_dir=d)
            why = self._validate(rec)
            if why is not None:
                return self._restore_rejected("invalid", d, detail=why)
            rec.outcome = OUTCOME_SUCCESS
            rec.done.set()
            self.job_counter = max(self.job_counter, job)   # 次の分離が、同じ番号のフォルダを使わない
            self._enter_selected(song)
            self.current = rec
            self.state = STATE_D
            rec.load_started = self._clock()
            self.log.write("restore_result", job=job, ok=True)
            return True

    def _restore_rejected(self, reason: str, d: Path, **extra: Any) -> bool:  # noqa: ANN401
        self.log.write("restore_rejected", reason=reason, path=str(d), **extra)
        return False

    # ------------------------------------------------------------------ 読み込みの返事（出来事 10・11・17）
    def report_load(self, job: Any, ok: Any, message: str | None = None) -> bool:  # noqa: ANN401
        """画面の「4 本を読み込めた／読み込めなかった」の返事。採るのは「D で、今のジョブの番号で、1 度目」だけ。
        成功なら →R、失敗なら →A（原因文あり。結果は消す）。それ以外は何も変えず、捨てたことを記録に書く。"""
        with self.lock:
            dropped = self._expire_load_locked()
            rec = self.current
            reason = None
            if isinstance(job, bool) or not isinstance(job, int) or rec is None or job != rec.job:
                reason = "job_mismatch"
            elif not isinstance(ok, bool):
                reason = "bad_report"
            elif rec.load_reported:
                reason = "duplicate"
            elif self.state != STATE_D:
                reason = "state"
            if reason is not None:
                self.log.write("load_report_dropped", reason=reason, job=job if isinstance(job, int) else None,
                               state=self.state)
                accepted = False
            else:
                rec.load_reported = True
                accepted = True
                if ok:
                    self.state = STATE_R
                    self.log.write("load_report", job=rec.job, ok=True, to=STATE_R)
                else:
                    self.state = STATE_A
                    self.error_text = str(message) if message else t("job.load_failed")
                    self.selected_path = None
                    self.log.write("load_report", job=rec.job, ok=False, to=STATE_A, message=self.error_text)
                    dropped = dropped or rec
        if dropped is not None:
            self._drop_result_dir(dropped)
        elif accepted and ok:
            self._cache_save(rec)
        return accepted

    def _expire_load_locked(self) -> JobRecord | None:
        """（錠の中で）D に入ってから load_wait_sec たっていれば →A にする。消すフォルダの持ち主を返す
        （消すのは錠の外）。D でない・まだ時間内なら None。"""
        rec = self.current
        if self.state != STATE_D or rec is None or rec.load_started is None:
            return None
        if self._clock() - rec.load_started < self.load_wait_sec:
            return None
        self.state = STATE_A
        self.error_text = t("job.load_timeout")
        self.selected_path = None
        self.log.write("load_timeout", job=rec.job, wait_sec=self.load_wait_sec)
        return rec

    def _drop_result_dir(self, rec: JobRecord) -> None:
        """結果のフォルダを消す（錠の外。消せなくても止まらず、記録に残す。次の起動で消す）。"""
        if rec.result_dropped:
            return
        rec.result_dropped = True
        self._notify_release(rec.job)
        try:
            shutil.rmtree(rec.out_dir)
        except FileNotFoundError:
            pass
        except OSError as e:
            self.log.write("result_dir_remove_failed", job=rec.job, error=str(e))

    def add_release_listener(self, fn: Callable[[int], None]) -> None:
        """結果のフォルダを消す直前に fn(ジョブの番号) を呼ぶ先を足す（錠の外で呼ぶ。状態の決まりは変えない）。
        fn は、そのフォルダの 4 本を開いている物が閉じるまで待ってから返してよい。"""
        self._release_listeners.append(fn)

    def _notify_release(self, job: int) -> None:
        """知らせの先を全部呼ぶ。1 つが失敗しても、記録に書いて先へ進む（フォルダを消す側を止めない）。"""
        for fn in list(self._release_listeners):
            try:
                fn(job)
            except Exception as e:  # noqa: BLE001 - 知らせの先の不具合で、結果を捨てる側を止めない
                self.log.write("release_listener_failed", job=job, error=str(e))

    def _enter_selected(self, path: Path) -> None:
        """曲を選んだ状態（S）にする。M2-B3 が、この上に受け付けの規則（出来事 1・2）を足す。"""
        with self.lock:
            self.select_id += 1
            self.selected_path = Path(path)
            self.state = STATE_S
            self.error_text = None

    # ------------------------------------------------------------------ 起こす（§1-4「起こすとき」）
    def start(self, select_id: int | None = None) -> bool:
        """「分離」ボタン（出来事 3）。S のときだけ受け付け、錠の中で段 1〜4 を順に行う。"""
        with self.lock:
            if self.state != STATE_S or self.selected_path is None:
                self.log.write("start_rejected", reason="state", state=self.state)
                return False
            if select_id is not None and select_id != self.select_id:
                self.log.write("start_rejected", reason="select_id", given=select_id, now=self.select_id)
                return False
            if self._start_from_cache_locked():
                return True
            self._starting = True
            try:
                return self._start_locked()
            finally:
                self._starting = False
                self._starting_rec = None  # 成功なら current が、失敗なら _start_failed／_start_stuck が持っている

    # ------------------------------------------------------------------ 済んだ結果の控え（同じ曲を、分離をやり直さずに開く）
    def _cache_dir_for(self, song: Path) -> Path | None:
        """この曲の控えの置き場。曲の場所・大きさ・更新の時刻から名前を作る（曲が書き換わったら別の名前＝控えを使わない）。
        控えを使わない設定・曲が読めないときは None。"""
        if self.cache_root is None:
            return None
        try:
            st = song.stat()
            key = f"{_resolved(song)}|{st.st_size}|{st.st_mtime_ns}"
        except OSError:
            return None
        return self.cache_root / hashlib.sha256(key.encode("utf-8")).hexdigest()

    def _cache_save(self, rec: JobRecord) -> None:
        """読み込めた結果（R に入った物）を、控えに残す（錠の外）。WAV は写さず、同じ中身を指す名前（ハードリンク）を足すだけなので、
        すぐ終わり、場所も増えない。結果のフォルダが消されても、控えは残る。できなくても止めず、記録に残す（次は分離からやり直すだけ）。

        残すのは、分離を起こす直前に決めた置き場（`rec.cache_dir`）が、いま測り直しても同じ時だけ。分離の間・読み込みの間に曲のファイルが
        差し替わっていたら（場所・大きさ・更新の時刻のどれかが違う）、この結果は差し替え前の曲の物なので、残さない（`cache_skipped`）。
        `rec.cache_dir` が無い結果（`--restore` で戻した物・控えから始めた物）は残さない。"""
        dst = rec.cache_dir
        if dst is None:
            return
        tmp = dst.with_name(dst.name + ".tmp")
        try:
            if self._cache_dir_for(rec.in_path) != dst:
                self.log.write("cache_skipped", job=rec.job, reason="song_changed")
                return
            if dst.exists():
                return
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            for f in Path(rec.out_dir).iterdir():
                if f.is_file():
                    os.link(f, tmp / f.name)
            tmp.rename(dst)   # 途中の控えを、出来上がった控えとして見せない
            self.log.write("cache_saved", job=rec.job)
        except OSError as e:
            shutil.rmtree(tmp, ignore_errors=True)
            self.log.write("cache_save_failed", job=rec.job, error=str(e))

    def _start_from_cache_locked(self) -> bool:
        """（錠の中で）選んだ曲の控えがあれば、新しい番号の結果のフォルダを控えから作り、「読み込み中（D）」に入る（子は起こさない）。
        あとは通常の分離の後と同じ（画面が D を見て 4 本を読み込む）。控えが無い・壊れている・作れないときは、状態を変えずに False
        （呼ぶ側が、ふつうの分離を始める。逃げ先はこの 1 つだけ）。ジョブの番号も、ふつうは進めない（控えが無い・問い合わせの失敗・作りかけを消せた）。
        作りかけの結果のフォルダが残った・消えたか確かめられないときだけ、番号を 1 つ進めてから False（ふつうの分離が、そのフォルダを使わないように）。"""
        src = self._cache_dir_for(self.selected_path)
        try:
            if src is None or not src.is_dir():
                return False
        except OSError as e:   # 控えが在るかを問い合わせられない（権限など）。控えは使わず、ふつうの分離へ
            self.log.write("cache_rejected", job=None, detail=str(e))
            return False
        return self._link_cache_locked(src, self.selected_path)[0]

    def _link_cache_locked(self, src: Path, song: Path, *, enter_song: bool = False) -> tuple[bool, str | None]:
        """（錠の中で）控えのフォルダ `src` から、新しい番号の結果のフォルダを作り、検査を通れば「読み込み中（D）」に入る。
        `start` の道（曲のパスから控えを引く）と、`open_cached`（一覧から開く。控えの名前が先に決まっている）が共有する。
        成功は (True, None)。失敗は (False, 理由): "link_failed"（フォルダ・リンク・写しを作れなかった）／"invalid"（作れたが検査を通らない）。
        失敗のときの状態・番号の扱いは、`_start_from_cache_locked` の docstring のとおり。
        `enter_song` が真なら、成功の直前に `song` を選んだ状態（`_enter_selected`＝選曲の番号が進む）にしてから D に入る
        （`start` の道は、選んだ後に呼ばれるので偽）。失敗では選曲の番号も選んだ曲も動かさない。"""
        job = self.job_counter + 1
        out = self.stems_root / f"job{job}"
        rec = JobRecord(job=job, in_path=song, out_dir=out)
        reason = "invalid"
        try:
            if out.exists():
                shutil.rmtree(out)
            out.mkdir(parents=True)
            for f in src.iterdir():
                if f.name == META_NAME:   # 番号だけ、今のジョブの物に書き換えた写しを置く（控えの側は書き換えない）
                    meta = json.loads(f.read_text(encoding="utf-8"))
                    meta["job"] = job
                    (out / META_NAME).write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
                elif f.is_file():
                    os.link(f, out / f.name)
            why = self._validate(rec)
        except (OSError, ValueError, TypeError) as e:
            why = str(e)
            reason = "link_failed"
        if why is not None:
            shutil.rmtree(out, ignore_errors=True)
            left = True   # 作りかけを消せたか分からないときは、残っている側に倒す
            try:
                left = out.exists()
            except OSError:
                pass
            if left:
                # 作りかけのフォルダを消せなかった。ふつうの分離が同じ番号のフォルダ（控えを指すリンクが残っている）へ書かないように、番号を飛ばす
                self.job_counter = job
            self.log.write("cache_rejected", job=job, detail=why, left=left)
            return False, reason
        self.job_counter = job
        rec.outcome = OUTCOME_SUCCESS
        rec.done.set()
        if enter_song:
            self._enter_selected(song)
        self.current = rec
        self.state = STATE_D
        rec.load_started = self._clock()
        self.log.write("cache_hit", job=job)
        return True, None

    # ------------------------------------------------------------------ 一覧から開く（分離を起こさない口。P2-6a）
    def open_cached(self, name: Any) -> dict:  # noqa: ANN401
        """分離済みの曲を、保存の置き場の名前（64 桁の 16 進のフォルダ名）で開く。曲のパスから引き直さない（曲のファイルが動いた・
        消えた・書き換わった後でも開ける）。**どの失敗でも分離を起こさない**（子を起こす道へ進まない。`start` を呼ばない）。
        受けるのは A・S・R のとき（B・C・D・G は断る。`select` と同じ）。R から開くと、前の結果のフォルダを消す（控えは残る）。

        返すのは {"accepted": bool, "reason": 理由|None, "select_id": 今の番号, "job": 開いたジョブの番号|None}。
        理由: state（A・S・R でない）／bad_id（名前の形が悪い）／not_found（置き場が無い・その名前の通常のフォルダが無い・リンク）／
        invalid（meta.json が読めない・曲の元のパスが無い・結果の検査を通らない）／link_failed（結果のフォルダを作れなかった）。
        断ったときは、状態・選曲の番号・選んだ曲・原因の文を 1 つも動かさない。記録 `open_cached_rejected`（reason・name）を 1 行。
        ただし、ほかの口（`snapshot`・`select`・`report_load`）と同じく、入口で読み込みの時間切れの始末を先に走らせる。
        受けるか断るかは、その始末の後の状態で決める（時間切れは、時刻が起こす変化で、断った事が起こす変化ではない）。"""
        with self.lock:
            dropped = self._expire_load_locked()
            old = self.current if self.state == STATE_R else None
            reason = self._open_cached_locked(name)
            if reason is None:
                dropped = dropped or old
            res = {"accepted": reason is None, "reason": reason, "select_id": self.select_id,
                   "job": self.current.job if reason is None else None}
        if dropped is not None:
            self._drop_result_dir(dropped)
        return res

    def current_kind(self) -> str | None:
        with self.lock:
            if self.state in (STATE_D, STATE_R) and self.current is not None:
                return self.current.kind
            return None

    def _original_path(self, path: object) -> Path | None:
        if not isinstance(path, (str, Path)):
            return None
        try:
            song = Path(path)
            if song.suffix.lower() not in self._select_suffixes or not song.is_file():
                return None
            if song.resolve(strict=True).is_relative_to(self.stems_root.resolve()):
                return None
        except (OSError, ValueError, RuntimeError):
            return None
        return song

    def open_original(self, path: str | Path) -> dict:
        """Prepare one WAV outside the lock, then publish it as a loading result."""
        allowed = (STATE_A, STATE_S, STATE_R)
        expired = old = None
        owns_open = False
        out = None
        opened_job = None
        reason = "state"
        try:
            with self.lock:
                expired = self._expire_load_locked()
                if self.state in allowed:
                    reason = "busy"
                    if not self._opening_original:
                        reason = "not_audio"
                        song = self._original_path(path)
                        if song is not None:
                            self._opening_original = owns_open = True
                            self.job_counter += 1
                            job = self.job_counter

            if owns_open:
                reason = "decode_failed"
                out = self.stems_root / f"job{job}"
                if out.exists():
                    shutil.rmtree(out)
                out.mkdir(parents=True)
                self._prepare_original(song, out, job)
                reason = "invalid"
                rec = JobRecord(job=job, in_path=song, out_dir=out, kind=KIND_ORIGINAL)
                if self._validate(rec) is None:
                    reason = "state"
                    with self.lock:
                        if self.state in allowed:
                            load_started = self._clock()
                            rec.outcome = OUTCOME_SUCCESS
                            rec.done.set()
                            rec.load_started = load_started
                            old = self.current if self.state == STATE_R else None
                            self._enter_selected(song)
                            self.current = rec
                            self.state = STATE_D
                            self._opening_original = owns_open = False
                            opened_job = job
                            reason = None
                            select_id = self.select_id
        except Exception:
            # Keep the failure reason for the stage that raised.
            pass
        finally:
            if owns_open:
                try:
                    if out is not None:
                        shutil.rmtree(out, ignore_errors=True)
                except Exception:
                    pass
                finally:
                    with self.lock:
                        self._opening_original = False
                        select_id = self.select_id
            elif opened_job is None:
                with self.lock:
                    select_id = self.select_id
            for dropped in (old, expired):
                if dropped is not None:
                    try:
                        self._drop_result_dir(dropped)
                    except Exception:
                        pass

        if reason is None:
            self.log.write("open_original", job=opened_job)
        else:
            self.log.write("open_original_rejected", reason=reason)
        return {"accepted": reason is None, "reason": reason, "select_id": select_id,
                "job": opened_job}

    def _open_cached_locked(self, name: Any) -> str | None:  # noqa: ANN401
        """`open_cached` の本体（錠の中）。成功は None、断ったときは理由。"""
        def no(reason: str) -> str:
            self.log.write("open_cached_rejected", reason=reason, name=name if isinstance(name, str) else None)
            return reason

        if self.state not in (STATE_A, STATE_S, STATE_R):
            return no("state")
        if not isinstance(name, str) or normalize_key(name) != name:   # 64 桁・16 進・小文字だけ（区切り・.. ・絶対パス・大文字は全部ここで落ちる）
            return no("bad_id")
        if self.cache_root is None:
            return no("not_found")
        src = self.cache_root / name
        try:
            if not _plain_dir(os.lstat(src)):   # フォルダでない・リンク・ジャンクション
                return no("not_found")
        except OSError:
            return no("not_found")
        song_text = _meta_source_path(_read_meta(src))
        if song_text is None:
            return no("invalid")
        done, why = self._link_cache_locked(src, Path(song_text), enter_song=True)
        if not done:
            return no(why or "invalid")
        self.log.write("open_cached", job=self.current.job, name=name)
        return None

    def delete_guard(self) -> dict:
        """消す道（`Library.delete(id, key, **guard)`）へ渡す 2 つの値を、錠の中で 1 度に取る。読むだけ（状態は動かさない）。

        busy: 状態が A・S・R でなければ True（B・C・D・G は消せない）。R で、いま開いている曲の指紋が読めないときも True
        （どの結果が同じ曲か比べられないので、堅い側に倒す）。open_key: R のとき、今の結果の meta.json の source.sha256（小文字 64 桁）。
        R 以外・読めないときは None。
        次の段へ: 取ってから消すまでの間に状態が動かないよう、`with mgr.lock:` で `delete_guard()` と `delete` を包む（錠は入れ子にできる）。"""
        with self.lock:
            if self.state not in (STATE_A, STATE_S, STATE_R):
                return {"busy": True, "open_key": None}
            if self.state != STATE_R:
                return {"busy": False, "open_key": None}
            rec = self.current
            key = None if rec is None or rec.result_dropped else _meta_key(_read_meta(Path(rec.out_dir)))
            return {"busy": key is None, "open_key": key}

    def _start_locked(self) -> bool:
        self.job_counter += 1
        rec = JobRecord(job=self.job_counter, in_path=self.selected_path,
                        out_dir=self.stems_root / f"job{self.job_counter}")
        rec.cache_dir = self._cache_dir_for(rec.in_path)   # 子が曲を読む前に測る（R に入った時に測り直して、同じ時だけ控えに残す）
        self.log.write("job_start", job=rec.job)

        # 段 1: 子を起こす
        try:
            rec.child = self._spawn(rec.in_path, rec.out_dir, rec.job)
        except OSError as e:
            self.log.write("start_failed", job=rec.job, step=1, error=str(e))
            return self._start_failed(rec)

        # 段 2: 子を束へ入れる
        try:
            rec.wjob = self._job_factory()
            rec.wjob.assign(rec.child)
        except OSError as e:
            self.log.write("start_failed", job=rec.job, step=2, error=str(e))
            return self._step2_failed(rec)
        # 束に入ったと確かめ終わるまで、窓を閉じる記録を zero にしない（束の 0 本は、中継が起こした実物の Python の不在を言わない）
        rec.outside_unconfirmed = True
        self._starting_rec = rec  # ここから、窓を閉じる処理がこのジョブの束を見られる

        # 「用意できた」を受けてから「始めてよい」を送る（H7）。段 3
        self._start_helpers(rec)
        if not self._await_ready(rec):
            self.log.write("start_failed", job=rec.job, step=3, error="用意できたが来なかった")
            return self._step3_failed(rec)
        # 「始めてよい」の前に、分離をするプロセス（中継の子孫を含む）が全部束に入っていると確かめる（M6-F1）
        suspects, failed, enumerated = self._check_membership(rec)
        if not (suspects or failed):
            rec.outside_unconfirmed = False  # 全部束の中と確かめ終わった。以後の 0 本は束の外の不在も言う
        if suspects or failed:
            self.log.write("start_failed", job=rec.job, step=3,
                           error="束の外にプロセスが居た" if not failed else "束に入っているか確かめられなかった",
                           reason="outside_job" if not failed else "membership_unknown", pids=suspects)
            return self._step3_outside(rec, suspects, enumerated)
        if self._closing:  # 窓を閉じる処理が束を止めた（または止めている）。始めない
            self.log.write("start_failed", job=rec.job, step=3, error="窓を閉じる途中だった", reason="closing")
            return self._step3_failed(rec)
        try:
            rec.child.stdin.write(GO_LINE + "\n")
            rec.child.stdin.flush()
        except (OSError, ValueError) as e:
            self.log.write("start_failed", job=rec.job, step=3, error=str(e))
            return self._step3_failed(rec)

        # 段 4: このジョブの係を 1 本動かす
        self.current = rec
        self.state = STATE_B
        rec.b_started = self._clock()
        self.error_text = None
        self.notice_text = None
        rec.thread = threading.Thread(target=self._watch, args=(rec,), daemon=True, name=f"job{rec.job}-watch")
        rec.thread.start()
        self.log.write("state", job=rec.job, to=STATE_B)
        return True

    def _start_failed(self, rec: JobRecord) -> bool:
        """起こすときの失敗の終わり（失敗 →A）。止める物が無い、または 0 本と確かめた後。"""
        self.job_counter = max(self.job_counter, rec.job)
        self.current = rec
        rec.outcome = OUTCOME_FAILED
        rec.done.set()
        self.state = STATE_A
        self.error_text = t("job.start_failed")
        self.selected_path = None
        self.log.write("state", job=rec.job, to=STATE_A, reason="start_failed")
        return False

    def _start_stuck(self, rec: JobRecord) -> bool:
        """起こすときに、止められたか分からない（→G）。束も子も、手放さずに残す。"""
        self.current = rec
        rec.outcome = OUTCOME_STUCK
        rec.done.set()
        self.state = STATE_G
        self.error_text = t("job.stuck")
        self.log.write("state", job=rec.job, to=STATE_G, reason="start_stuck")
        return False

    def _step2_failed(self, rec: JobRecord) -> bool:
        """束へ入れられない: 子の標準入力を閉じ、終了コード 3 が返るのを最長 exit_wait 待つ。"""
        self._close_stdin(rec.child)
        try:
            rc = rec.child.wait(timeout=self.exit_wait_sec)
        except subprocess.TimeoutExpired:
            rc = None
        if rc == EXIT_NO_GO:
            self._close_job(rec)
            return self._start_failed(rec)
        rec.child.kill()
        self.log.write("start_stuck", job=rec.job, step=2, exit_code=rc)
        return self._start_stuck(rec)

    def _step3_failed(self, rec: JobRecord) -> bool:
        """「始めてよい」を送れない: 束を強制終了し、0 本になるのを最長 exit_wait 待つ。"""
        zero = self._terminate_and_wait_zero(rec)
        if zero:
            self._close_job(rec)
            return self._start_failed(rec)
        self.log.write("start_stuck", job=rec.job, step=3)
        return self._start_stuck(rec)

    def _check_membership(self, rec: JobRecord) -> tuple[list[int], bool, bool]:
        """子と子孫のうち、束に入っていない物を調べる。返すのは（束の外の番号・確かめられなかったか・子孫を数えられたか）。
        確かめられなかったときは「入っていない」と同じに扱うので、数えた全部（子を含む）を返す。"""
        try:
            pids = list(self._tree_pids(rec.child))
        except (OSError, psutil.Error) as e:
            self.log.write("membership_query_failed", job=rec.job, step="tree", error=repr(e))
            return [], True, False
        try:
            by_pid = {int(p): p for p in pids}  # 束が返すのは番号だけ。数えた時点のプロセスを持つ物へ戻す
            return [by_pid.get(int(o), o) for o in rec.wjob.outside_pids(pids)], False, True
        except OSError as e:
            self.log.write("membership_query_failed", job=rec.job, step="job", error=str(e))
            return pids, True, True

    def _step3_outside(self, rec: JobRecord, suspects: list[int], enumerated: bool) -> bool:
        """束の外に居た（または確かめられなかった）: 束と外の物の両方に先に停止を掛け、その後の確かめ（束の 0 本・外の物の消失）は
        合わせて exit_wait の 1 つの期限の内に収める。全部確かめられたら失敗 →A。
        子孫を数えられなかった・止まったと確かめられないなら →G。確かめ終わるまで、窓を閉じる記録を zero にしない。"""
        deadline = time.monotonic() + self.exit_wait_sec
        self._terminate_job(rec)
        stopped = True
        try:
            if suspects:
                self._kill_pids(suspects)
        except Exception as e:  # noqa: BLE001  止める道具の失敗は、止まったと確かめられないこと
            self.log.write("kill_outside_failed", job=rec.job, error=repr(e))
            stopped = False
        zero = self._wait_zero(rec, max(0.0, deadline - time.monotonic()))
        gone = False
        if stopped:
            try:
                gone = self._wait_gone(suspects, max(0.0, deadline - time.monotonic())) if suspects else True
            except Exception as e:  # noqa: BLE001
                self.log.write("kill_outside_failed", job=rec.job, error=repr(e))
        if zero and gone and enumerated:
            rec.outside_unconfirmed = False  # 外の物の消失まで確かめ終わった（→G では立ったまま）
            self._close_job(rec)
            return self._start_failed(rec)
        self.log.write("start_stuck", job=rec.job, step=3, zero=zero, gone=gone, enumerated=enumerated)
        return self._start_stuck(rec)

    def _await_ready(self, rec: JobRecord) -> bool:
        """子の「用意できた」を待つ。出力が閉じた・子が終わった・時間切れは False。"""
        deadline = time.monotonic() + self.ready_wait_sec
        while True:
            try:
                kind, val = rec.events.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                return False
            if kind != "line":
                return False  # eof か exit。「用意できた」の前に終わった
            self._handle_notice(rec, val, starting=True)
            if rec.last_stage == STAGE_READY:
                return True

    def _start_helpers(self, rec: JobRecord) -> None:
        """出力を 1 行ずつ読む役と、子の終了を待つ役。どちらも出来事を 1 本の列（rec.events）へ入れるだけで、
        終わり方は決めない（決めるのは係の 1 本だけ）。"""
        threading.Thread(target=_read_lines, args=(rec.child.stdout, rec.events), daemon=True).start()
        threading.Thread(target=_wait_exit, args=(rec.child, rec.events), daemon=True).start()

    # ------------------------------------------------------------------ 係（§1-4「動いている間」）
    def _watch(self, rec: JobRecord) -> None:
        """係。出力の行と子の終了を、1 本の列から順に受け取る（H10 の作り）。

        - 子の終了を見たら、すぐ束を強制終了して 0 本を確かめる。孫が出力の管を握っていても、ここで消えて管が閉じる
        - その後、出力が閉じる（eof）のを最長 exit_wait 待つ。管に残っていた行（「完了」など）は、閉じるより前に
          読み終えるので、「完了を出してすぐ終わった」子も成功になる
        - 出力が先に閉じて子が終わらないときは、最長 exit_wait 待ってから束を強制終了する
        """
        exit_code: int | None = None
        exited = eof = False
        zero = True  # 束を調べるのは、子の終了を見たとき（と、終わらないとき）だけ
        while not (exited and eof):
            try:
                kind, val = rec.events.get(timeout=self.exit_wait_sec if (exited or eof) else None)
            except queue.Empty:
                break  # 片方が済んだのに、もう片方が来ない
            if kind == "line":
                self._handle_notice(rec, val)
            elif kind == "eof":
                eof = True
            else:
                exited, exit_code = True, val
                zero = self._terminate_and_wait_zero(rec)
                if not zero:
                    break
        if not exited:
            zero = self._terminate_and_wait_zero(rec)  # 出力が閉じたのに終わらない
        self._decide(rec, exit_code=exit_code, exited=exited, eof=eof, zero=zero)

    def _handle_notice(self, rec: JobRecord, line: str, starting: bool = False) -> None:
        """子の通知の 1 行を読む（計画 §1-5）。採るのは、次が全部成り立つときだけ。欠けたら何も変えず、捨てた理由を
        記録に書く（reason）:
        - 行が JSON の物で、job・seq・stage を持つ（not_json・no_keys）
        - ジョブの番号が、このジョブの番号と同じ（job_mismatch）
        - このジョブが今のジョブで、状態が B（not_current・state。中止の後・終わった後に読んだ行は捨てる）。
          起こしている途中（`starting`）は「用意できた」だけを採る（状態はまだ S）
        - 通し番号が整数で、最後に採った通し番号より大きい（bad_seq・seq。同じ・小さいは捨てる）
        - 段が知っている名前で、compute は done・total が正しい（bad_stage・bad_fields）
        採った通知は、段・通し番号・原因の文・表示の元（view_stage など）を覚える。"""
        try:
            notice = json.loads(line)
        except ValueError:
            self.log.write("notice_dropped", job=rec.job, reason="not_json", line=line[:200])
            return
        if not isinstance(notice, dict) or any(k not in notice for k in _NOTICE_KEYS):
            self.log.write("notice_dropped", job=rec.job, reason="no_keys", line=line[:200])
            return
        if isinstance(notice["job"], bool) or notice["job"] != rec.job:
            self.log.write("notice_dropped", job=rec.job, reason="job_mismatch", got=notice["job"])
            return
        stage, seq = notice["stage"], notice["seq"]
        with self.lock:
            if starting:
                reason = None if stage == STAGE_READY and self._starting else "state"
            elif self.current is not rec:
                reason = "not_current"
            elif self.state != STATE_B:
                reason = "state"
            else:
                reason = None
            if reason is None:
                if isinstance(seq, bool) or not isinstance(seq, int):
                    reason = "bad_seq"
                elif seq <= rec.last_seq:
                    reason = "seq"
                elif not isinstance(stage, str) or stage not in _KNOWN_STAGES:
                    reason = "bad_stage"
                elif stage == STAGE_COMPUTE and not _valid_compute(notice.get("done"), notice.get("total")):
                    reason = "bad_fields"
            if reason is not None:
                self.log.write("notice_dropped", job=rec.job, reason=reason, state=self.state, seq=seq,
                               last_seq=rec.last_seq, stage=stage if isinstance(stage, str) else None)
                return
            rec.last_stage = stage
            rec.last_seq = seq
            if stage == STAGE_FAILED and notice.get("message"):
                rec.failure_message = str(notice["message"])
            if stage in (STAGE_PREPARE, STAGE_COMPUTE, STAGE_WRITE):
                rec.view_stage = stage
            if stage == STAGE_COMPUTE:
                rec.compute_done, rec.compute_total = notice["done"], notice["total"]
                if rec.compute_done == 0:
                    rec.compute0_at = self._clock()
            # 段の変わり目だけ記録に残す（compute の途中は、数十件になるので残さない）
            if stage != STAGE_COMPUTE or notice["done"] == 0:
                self.log.write("progress_stage", job=rec.job, stage=stage, seq=seq)

    # ------------------------------------------------------------------ 終わり方を決める
    def _decide(self, rec: JobRecord, *, exit_code: int | None, exited: bool, eof: bool, zero: bool,
                from_clock: bool = False) -> None:
        """係、または中止の時計が、読んだ・待った結果から終わり方を決める（錠の中で 1 回だけ。決まっていれば何もしない）。
        `from_clock` は中止の 5 秒の時計から呼ばれたとき。C で 0 本でなければ、係は「決めない」が、時計は
        「止められなかった →G」にする（計画 §1-4 の C の表）。"""
        validation: str | None = None
        if zero and exited and eof and exit_code == 0 and rec.last_stage == STAGE_DONE:
            validation = self._run_validate(rec)  # M2-B2 の検査の差し込み口。錠の外で走らせる
        with self.lock:
            if rec.outcome is not None or self.current is not rec:
                self.log.write("outcome_ignored", job=rec.job)
                return
            if self.state == STATE_C:
                if not zero and not from_clock:
                    self.log.write("decide_deferred", job=rec.job)
                    return  # 係は決めない（中止の時計に任せる）
                if not zero:
                    outcome, message = OUTCOME_STUCK, t("job.stuck")
                else:
                    outcome, message = OUTCOME_CANCELLED, t("job.cancelled")
            elif not zero:
                outcome, message = OUTCOME_STUCK, t("job.stuck")
            elif not exited:
                outcome, message = OUTCOME_FAILED, t("job.not_exited")
            elif not eof:
                outcome, message = OUTCOME_FAILED, t("job.output_not_closed")
            elif exit_code == 0 and rec.last_stage == STAGE_DONE and validation is None:
                outcome, message = OUTCOME_SUCCESS, None
            else:
                outcome = OUTCOME_FAILED
                exit_key = "error.unexpected_exit" if rec.last_stage == STAGE_DONE else "error.unexpected_exit_no_done"
                message = (validation or rec.failure_message or
                           t(exit_key, base=t("error.unexpected"), code=exit_code))
            self._apply_outcome(rec, outcome, message, exit_code)
        self._after_outcome(rec, outcome)

    def _run_validate(self, rec: JobRecord) -> str | None:
        try:
            return self._validate(rec)
        except Exception as e:  # 検査が例外で落ちたら、成功にせず失敗にする
            self.log.write("validate_error", job=rec.job, error=repr(e))
            return t("error.with_detail", base=t("error.unexpected"), detail=t("result.check_crashed"))

    def _apply_outcome(self, rec: JobRecord, outcome: str, message: str | None, exit_code: int | None) -> None:
        """錠の中で、終わり方と状態の移りを書く。"""
        rec.outcome = outcome
        if outcome == OUTCOME_SUCCESS:
            self.state = STATE_D
            rec.load_started = self._clock()          # 読み込みを待つ時計（出来事 17）の始まり
        elif outcome == OUTCOME_STUCK:
            self.state, self.error_text = STATE_G, t("job.stuck")
        else:
            self.state = STATE_A
            self.selected_path = None
            if outcome == OUTCOME_CANCELLED:
                self.notice_text = t("job.cancelled")
            else:
                self.error_text = message
        self.log.write("outcome", job=rec.job, outcome=outcome, to=self.state, exit_code=exit_code, message=message)

    def _after_outcome(self, rec: JobRecord, outcome: str) -> None:
        """錠の外の後始末: 失敗・中止なら結果のフォルダを消す（消せなくても止まらない）。止められたか分からない
        ときは、束にも結果にも触らない。終わりが決まって 0 本なら、束を手放す。"""
        try:
            if outcome in (OUTCOME_FAILED, OUTCOME_STUCK):
                self._log_child_stderr(rec)
            self._cleanup_after_outcome(rec, outcome)
        finally:
            rec.done.set()  # 後始末まで済んでから立てる（試験も、画面の問い合わせも、後始末の途中を見ない）

    def _log_child_stderr(self, rec: JobRecord) -> None:
        """失敗・止められなかったときに、子の標準エラーの末尾を記録に残す（後から原因を追えるように）。
        偽物の子は持たない。取れなくても止まらない。"""
        try:
            tail = rec.child.stderr_tail()
        except Exception:  # noqa: BLE001
            return
        if tail:
            self.log.write("child_stderr_tail", job=rec.job, lines=tail)

    def _cleanup_after_outcome(self, rec: JobRecord, outcome: str) -> None:
        if outcome == OUTCOME_STUCK:
            return
        if outcome in (OUTCOME_FAILED, OUTCOME_CANCELLED):
            try:
                shutil.rmtree(rec.out_dir, ignore_errors=False)
            except FileNotFoundError:
                pass
            except OSError as e:
                self.log.write("result_dir_remove_failed", job=rec.job, error=str(e))  # 次の起動で消す（M2-B3）
        self._close_job(rec)

    # ------------------------------------------------------------------ 中止（出来事 4。M2-B1 は 4 通りの順番の試験に要る所まで）
    def cancel(self, job: int) -> bool:
        """中止ボタン。B で、番号が今のジョブと同じときだけ →C にして束を強制終了する。
        成功・失敗が先に決まっていたら何もしない。強制終了の後、5 秒の時計を 1 本起こす（`_cancel_clock`）。"""
        with self.lock:
            rec = self.current
            if self.state != STATE_B or rec is None or rec.job != job or rec.outcome is not None:
                self.log.write("cancel_ignored", job=job, state=self.state)
                return False
            self.state = STATE_C
            self.log.write("state", job=rec.job, to=STATE_C)
        try:
            rec.wjob.terminate()
        except Exception as e:  # noqa: BLE001  束の失敗で係を落とさない（落ちると状態が B・C のまま残る）
            self.log.write("terminate_failed", job=rec.job, error=repr(e))
        threading.Thread(target=self._cancel_clock, args=(rec,), daemon=True, name=f"job{rec.job}-cancel-clock").start()
        return True

    def _cancel_clock(self, rec: JobRecord) -> None:
        """中止の 5 秒の時計。係が先に決めたら（`rec.done`）何もせず終わる。時間切れになったら、束の本数を 1 回見て、
        0 本なら中止、0 本でなければ「止められなかった →G」にする。決めた後に子が終わっても変わらない。"""
        if rec.done.wait(self.cancel_clock_sec):
            return
        zero = self._zero_now(rec)
        self.log.write("cancel_clock_fired", job=rec.job, zero=zero)
        self._decide(rec, exit_code=None, exited=False, eof=False, zero=zero, from_clock=True)

    def _zero_now(self, rec: JobRecord) -> bool:
        """束が今 0 本か（1 回だけ見る）。問い合わせが失敗したら「確かめられない」（False）。"""
        try:
            return rec.wjob.active_count() == 0
        except OSError as e:
            self.log.write("active_query_failed", job=rec.job, error=str(e))
            return rec.outcome in _ZERO_CONFIRMED  # 決める前に束を手放した（0 本を確かめてある）場合だけ真

    # ------------------------------------------------------------------ 窓を閉じるとき（§1-4。H5）
    def shutdown(self, exit_fn: Callable[[], None] | None = None) -> dict:
        """窓の処理が戻った後に、主の流れが呼ぶ。錠は取らない（起こしている途中でも待たされない）。
        束があれば強制終了して 0 本を待ち、0 本なら済んでいないジョブの結果のフォルダを消し、確かめの結果を記録に書く。
        どの段が失敗しても（例外・記録の失敗を含む）、最後に必ず `exit_fn`（既定は親を終わらせる `os._exit`）を呼ぶ（H5）。
        返すのは記録に書いた中身。"""
        fn = exit_fn or self._exit_fn
        result: dict = {"checked": "unknown"}
        self._closing = True  # 起こしている途中のジョブが「始めてよい」を送らないように（錠は取らない）
        try:
            result = self._shutdown_steps()
        except BaseException as e:  # noqa: BLE001  どんな失敗でも、親を終われる所まで進める
            result = {"checked": "unknown", "error": repr(e)}
        finally:
            try:
                self.log.write("shutdown", **result)
            except BaseException:  # noqa: BLE001
                pass
            fn()
        return result

    def _shutdown_steps(self) -> dict:
        # 錠を取らずに読む（参照の読み出しは 1 命令）。起こしている途中のジョブは current より新しいので先に見る
        rec = self._starting_rec or self.current
        info: dict = {"starting": self._starting, "job": rec.job if rec is not None else None}
        if rec is None or rec.wjob is None or rec.outcome in _ZERO_CONFIRMED:
            return {**info, "checked": "none"}  # 束が無い、または前のジョブは 0 本を確かめて終わっている
        try:
            zero = self._terminate_and_wait_zero(rec)
        except Exception as e:  # noqa: BLE001  束が壊れていても、確かめられなかったとして先へ進む
            self.log.write("shutdown_terminate_error", job=rec.job, error=repr(e))
            zero = False
        if not zero:
            return {**info, "checked": "not_confirmed"}  # 親が終わると束が手放され、束の指定で残りが終わる（P5）
        if rec.outside_unconfirmed:  # 束は 0 本でも、束の外の物が消えたと確かめられていない（止めている最中・→G）
            return {**info, "checked": "not_confirmed", "outside_unconfirmed": True}
        removed = False
        try:
            shutil.rmtree(rec.out_dir)
            removed = True
        except FileNotFoundError:
            pass
        except OSError as e:
            self.log.write("result_dir_remove_failed", job=rec.job, error=str(e))  # 次の起動で消す（M2-B3）
        return {**info, "checked": "zero", "dir_removed": removed}

    # ------------------------------------------------------------------ 束・子の道具
    def _terminate_and_wait_zero(self, rec: JobRecord) -> bool:
        if rec.outcome in _ZERO_CONFIRMED:
            return True  # 別の係が、0 本を確かめて決め、束を手放した後（手放した束へ問い合わせて待たない）
        self._terminate_job(rec)
        return self._wait_zero(rec)

    def _terminate_job(self, rec: JobRecord) -> None:
        """束に停止を掛ける（待たない）。"""
        try:
            rec.wjob.terminate()
        except Exception as e:  # noqa: BLE001  束の失敗で係を落とさない（落ちると状態が B・C のまま残る）
            self.log.write("terminate_failed", job=rec.job, error=repr(e))

    def _wait_zero(self, rec: JobRecord, wait_sec: float | None = None) -> bool:
        """束が 0 本になるのを、最長 wait_sec（既定は exit_wait）待つ。0 なら 1 回見るだけ。
        問い合わせが失敗し続ければ「確かめられない」（False）。"""
        deadline = time.monotonic() + (self.exit_wait_sec if wait_sec is None else wait_sec)
        while True:
            try:
                if rec.wjob.active_count() == 0:
                    return True
            except OSError as e:
                self.log.write("active_query_failed", job=rec.job, error=str(e))
                if rec.outcome in _ZERO_CONFIRMED:
                    return True  # 待っている間に別の係が決めて、束を手放した
            if time.monotonic() >= deadline:
                return False
            time.sleep(self.poll_sec)

    def _close_job(self, rec: JobRecord) -> None:
        if rec.wjob is not None:
            try:
                rec.wjob.close()
            except OSError:
                pass
        self._close_stdin(rec.child)

    @staticmethod
    def _close_stdin(child: Any) -> None:  # noqa: ANN401
        try:
            child.stdin.close()
        except (OSError, ValueError, AttributeError):
            pass


def _valid_compute(done: Any, total: Any) -> bool:  # noqa: ANN401
    """`compute done/total` の形: どちらも整数（真偽でない）で、total は 1 以上、done は 0 以上 total 以下。"""
    return (all(isinstance(x, int) and not isinstance(x, bool) for x in (done, total))
            and total >= 1 and 0 <= done <= total)


def _min_sec(seconds: float) -> str:
    """秒を「m 分 s 秒」にする（秒は四捨五入。計画 §1-5 の「残り およそ m 分 s 秒」と経過の書き方）。"""
    total = int(round(seconds))
    return t("progress.min_sec", minutes=total // _SECONDS_PER_MINUTE, seconds=total % _SECONDS_PER_MINUTE)


def _hard_exit() -> None:
    """親を、係や時計を待たずに終わらせる。窓を閉じるとき、片付けと記録の後の最後の 1 手。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.flush()
        except (OSError, ValueError, AttributeError):
            pass
    os._exit(0)


def _read_lines(stdout: Any, out: "queue.Queue[tuple[str, Any]]") -> None:  # noqa: ANN401
    """子の標準出力を、閉じるまで 1 行ずつ列へ入れる。閉じたら ("eof", None)。"""
    try:
        for line in iter(stdout.readline, ""):
            out.put(("line", line.rstrip("\r\n")))
    except (OSError, ValueError):
        pass
    finally:
        out.put(("eof", None))
        try:
            stdout.close()
        except (OSError, ValueError):
            pass


def _wait_exit(child: Any, out: "queue.Queue[tuple[str, Any]]") -> None:  # noqa: ANN401
    """子の終了を待ち、終了コードを列へ入れる。"""
    out.put(("exit", child.wait()))
