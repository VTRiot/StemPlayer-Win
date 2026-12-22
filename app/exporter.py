"""書き出しの管理（P2-2）: 1 本ずつ書き出しを受け、状態を持ち、やめる・曲が替わる・窓を閉じるのどれでも、
書きかけのファイルと ffmpeg を残さない。混ぜる計算そのものは stemcore/mixdown.py（芯）。

- 入口は `pick`（保存の窓を出す）と `start`（書き出しを始める）。どちらも、動く前に必ず機能の口（`FeatureGate`）へ聞く。
  閉じていれば (False, "locked")。ここ以外の場所で口に聞かない
- 錠の順: JobManager の `lock`（親）→ ここの `_lock`。逆はしない。どちらの錠の中でも、ファイルを調べない・保存の窓を待たない・混ぜない
  （ファイルの照会は錠の外で行い、登録の時に番号と保存先の選びが変わっていない事を見直す）。`snapshot()` は `_lock` だけ
- 書き出しは親の中の 1 本の係（thread）で行う。ffmpeg は起こした直後に束（WinJob）へ入れる（親が消えれば ffmpeg も終わる）
- やめる合図は区切りごと・名前を替える直前にしか見られない。ffmpeg の標準入力が詰まって係が止まったときは、一定時間の後に束ごと止める。
  止める責任は、束に入れる前・後・終わった後のどの段でも 1 人に決まっている（`_force_stop`・`_on_spawn`・`_drop_wjob` の説明）
- 終わりの決まり（1 つ。`_finish_run`）: 状態を公開する錠の中で、その時の合図を見て決める。名前を替えて出来た物は「出来た」（その後の合図は効かない）。
  名前を替えずに終わり、合図が立っていた物（係を起こせなかった時も）は、原因が何でも「やめた」（最初の理由）。合図が無い失敗は「失敗」。
  `cancel`・`release`・`stop` は、対象の回を取る事と合図を立てる事を同じ錠の中で行う（公開した後に来た「やめる」は、その回を変えず偽を返す）。
  「終わった」の印は、状態を公開し、束も手放した後に立つ。別の曲（release）の時は、終わった後に、その曲の番号・保存先・結果を捨てる
"""
from __future__ import annotations

import os
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from stemcore import config as _config
from stemcore import mixdown
from stemcore.i18n import t

from .features import EXPORT, FeatureGate
from .jobs import STATE_R, JobManager
from .original import KIND_ORIGINAL
from .winjob import WinJob

# 入口が断る理由の名前（状態の返事・POST の返事の reason。画面と試験はこの名前で振り分ける）
REASON_BAD_REQUEST = "bad_request"
REASON_NO_RESULT = "no_result"
REASON_NO_STEMS = "no_stems"
REASON_JOB_MISMATCH = "job_mismatch"
REASON_BUSY = "busy"
REASON_NO_DESTINATION = "no_destination"
REASON_FORMAT_MISMATCH = "format_mismatch"
REASON_DEST_IS_SOURCE = "dest_is_source"
REASON_DEST_EXISTS = "dest_exists"                    # 拡張子を直した後の名前が、窓で確かめていない既存のファイル
REASON_DEST_IN_MANAGED_DIR = "dest_in_managed_dir"    # アプリが管理するフォルダ（結果の根・控えの根とその下）の中
REASON_DIALOG_CANCELLED = "dialog_cancelled"
REASON_PICK_FAILED = "pick_failed"                    # 保存の窓・保存先の照会が例外で落ちた（使う人が「選ばなかった」のとは別）
REASON_FILE_MISSING = "file_missing"                  # 「フォルダを開く」: 出来たはずのファイルが、もう無い
REASON_OPEN_FAILED = "open_failed"                    # 「フォルダを開く」: エクスプローラーを起こせなかった
# 口の理由（locked・unknown_feature）は features.py の名前をそのまま返す

# 状態の返事の status
STATUS_IDLE = "idle"
STATUS_RUNNING = "running"
STATUS_DONE = "done"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

# 係が見た終わり方（`_finish_run` が、状態を公開する錠の中で、その時の合図を見て最終の状態に決める）
_END_REPLACED = "replaced"          # 名前を替えた（出来た。その後の合図は効かない）
_END_CANCEL_RAISED = "cancel_raised"  # 芯が「やめた」と投げた
_END_FAILED = "failed"              # 名前を替えずに失敗した（合図が立っていれば、公開する時に「やめた」に直る）

# やめた理由（状態の返事の reason）
CANCEL_USER = "user"
CANCEL_SONG_CHANGED = "song_changed"
CANCEL_CLOSING = "closing"

# Windows のファイルの名前に使えない字（保存の窓の初めの案から取る）。末尾の点と空白も取る
_BAD_NAME_CHARS = set('<>:"/\\|?*')
_BAD_NAME_TAIL = " ."

SaverFn = Callable[[str, str, "str | None"], "str | None"]
RevealFn = Callable[[str], None]


def _launch_explorer(path: str) -> None:
    """エクスプローラーで、ファイルのあるフォルダを開き、そのファイルを選んだ状態にする。
    シェルは通さない。命令の行は、自分で組んだ 1 本の文字列で渡す: エクスプローラーは `/select,"<パス>"` の形（パスだけを引用符で囲む）
    しか読まない。引数の配列で渡すと、`/select,` ごと引用符で囲まれて、既定のフォルダが開いてしまう。
    Windows のファイルの名前に引用符は使えないので、パスの文字が引用符を閉じる事は無い（念のため、在れば断る）。
    待たない（エクスプローラーは終わりの値を当てにできない）。起こせなければ OSError。"""
    norm = os.path.normpath(path)
    if '"' in norm:
        raise OSError("path contains a quote")
    root = os.environ.get("SystemRoot") or "C:\\Windows"
    exe = os.path.join(root, "explorer.exe")
    subprocess.Popen(f'"{exe}" /select,"{norm}"',
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)


class _ProcHandle:
    """WinJob.assign が読む形（`handle`）に、起こした ffmpeg を包む。"""

    def __init__(self, proc) -> None:  # noqa: ANN001
        self.handle = int(proc._handle)  # Windows のプロセスのハンドル（jobs.RealChild と同じ取り方）


@dataclass
class _Run:
    """1 回の書き出しの持ち物。"""

    job: int
    overwrite_ok: bool = True       # 保存先を上書きしてよいか（窓が返した名前のまま＝窓が確かめた。拡張子を直した名前は偽）
    cancel: threading.Event = field(default_factory=threading.Event)
    finished: threading.Event = field(default_factory=threading.Event)  # 係が、状態を公開し、束も手放した後に立つ
    reason: str | None = None       # やめた理由（最初の 1 つだけ採る。合図と同じ錠の中で決める）
    wjob: Any = None                # ffmpeg を入れた束（MP3 のときだけ）
    kill_armed: bool = False
    released: bool = False          # 別の曲で結果が捨てられた（終わった後に、その曲の番号・保存先・結果を捨てる）
    thread: threading.Thread | None = None


def _suggest_name(stem: str, fallback: str, ext: str) -> str:
    """曲の名前から、保存の窓の初めの案を作る（Windows で使えない字・末尾の点と空白を取る）。空になれば fallback。"""
    cleaned = "".join(c for c in stem if c not in _BAD_NAME_CHARS and ord(c) >= 32).rstrip(_BAD_NAME_TAIL).lstrip()
    return f"{cleaned or fallback}.{ext}"


def _with_format_ext(path: Path, fmt: str) -> Path:
    """名前の拡張子を形式に合わせる。別の書き出しの拡張子（.mp3 と .wav）は替え、それ以外（"a.b"）は後ろへ足す。"""
    want = f".{fmt}"
    suffix = path.suffix.lower()
    if suffix == want:
        return path
    if suffix in {f".{f}" for f in mixdown.FORMATS}:
        return path.with_suffix(want)
    return path.with_name(path.name + want)


def _same_file(a: Path, b: Path) -> bool:
    """同じファイルか。両方在れば実体で比べ、無ければ（まだ作っていない保存先）絶対パスの大文字小文字を無視した一致で比べる。
    ファイルを調べる（待たされうる）ので、錠の中では呼ばない。"""
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def _real(p: Path | str) -> str:
    """実体の絶対パス（無い名前も解く）の、大文字小文字を揃えた形。"""
    return os.path.normcase(os.path.realpath(p))


def _entry_real(p: Path | str) -> str:
    """名前そのものが置かれる場所: 親フォルダを実体まで解いた場所＋最後の名前（最後の名前のリンクは、たどらない）。"""
    p = Path(p)
    return os.path.normcase(os.path.normpath(os.path.join(os.path.realpath(p.parent), p.name)))


def _is_under(target: Path | str, root: Path | str) -> bool:
    """target が root そのもの、または root の下か。見るのは 2 つ: ①置き換える名前そのものの場所（最後の名前がリンクでも、たどらない）
    ②最後の名前をたどった先（たどった先が root の中なら、それも断る）。どちらかが root の中なら真。"""
    rr = _real(root)
    return any(tr == rr or tr.startswith(os.path.join(rr, "")) for tr in (_entry_real(target), _real(target)))


class ExportManager:
    """書き出しの状態と係。`saver` は保存の窓（B2b が窓の側から渡す。口として受けるだけ）。

    saver(提案の名前, 形式, 始めの場所 か None) -> 選ばれた保存先のパス か None（やめた）。窓が閉じるまで返らなくてよい。
    run・popen・job_factory・config は、試験が差し替える口。"""

    def __init__(self, manager: JobManager, gate: FeatureGate, *, saver: SaverFn | None = None,
                 run: Callable[..., mixdown.ExportOutcome] = mixdown.export_mix,
                 job_factory: Callable[[], Any] = WinJob, popen: Callable[..., Any] = subprocess.Popen,
                 config: dict | None = None, reveal: RevealFn = _launch_explorer,
                 export_dir: Callable[[], str | None] | None = None) -> None:
        self._mgr = manager
        self._export_dir = export_dir  # 設定で決めた書き出し先を返す口（決めていなければ None を返す）。試験が差し替える口
        self._gate = gate
        self._saver = saver
        self._reveal = reveal   # 「フォルダを開く」で起こす道具。試験が差し替える口
        self._run_fn = run
        self._job_factory = job_factory
        self._popen = popen
        self._cfg_arg = config  # mixdown へ渡す設定（None なら mixdown が読む）
        ex = (_config.load() if config is None else config)["export"]
        # 別の曲・窓を閉じるが待つ上限は、後始末の最長から式で出す 1 つの値（値を別々に持たない）
        self._release_wait = self._stop_wait = mixdown.cleanup_wait_sec(ex)
        self._grace = ex["cancel_grace_sec"]
        self._lock = threading.Lock()
        self._seq = 0
        self._status = STATUS_IDLE
        self._job: int | None = None         # 結び付いた結果の番号（pick・start で結ぶ。release で解く）
        self._dest: Path | None = None
        self._dest_fmt: str | None = None
        self._dest_overwrite_ok = False      # 保存先が「窓が返した名前のまま」か（上書きの確かめを窓が取った）。拡張子を直した名前は偽
        self._dest_gen = 0                   # 保存先を置くたびに進む（同じ値へ選び直されても、start が登録の時に気付く）
        self._progress: float | None = None
        self._result: dict | None = None
        self._error: str | None = None
        self._reason: str | None = None
        self._run: _Run | None = None
        self._epoch = 0                      # release のたびに進む（保存の窓を開いている間・登録の前後で、曲が替わった事を見分ける）
        self._picking = False                # 保存の窓が開いている間は真（状態の返事の `picking`。画面が「選び中」を見分ける）
        # 直近の保存の窓の結果（状態の返事の `last_pick` = {n, job, accepted, reason}。job はその回の曲の番号）。
        # 窓の返事が画面に届かなくても、断られた理由を画面が読めるようにする。
        # `_pick_n` は通し番号（release でも戻さない。画面は「増えたか」で見分けるので、戻すと古い回と取り違える）。
        # `_picking` が偽になる時と一緒に、同じ錠の中で書き換える（「選び中が終わったのに結果が古い」状態を見せない）
        self._pick_n = 0
        self._last_pick: dict | None = None
        self._closing = False
        self._last_dir: str | None = None
        manager.add_release_listener(self.release)

    # ------------------------------------------------------------------ 窓の口
    def set_saver(self, fn: SaverFn | None) -> None:
        """保存の窓を後から渡す（AppServer ができた後に、窓の側が渡す）。"""
        self._saver = fn

    # ------------------------------------------------------------------ 状態の見え方
    def snapshot(self) -> dict:
        """状態の返事の `export`。この錠だけを取り、混ぜや I/O を待たない。"""
        with self._lock:
            return {
                "seq": self._seq,
                "status": self._status,
                "job": self._job,
                "destination": ({"name": self._dest.name, "format": self._dest_fmt} if self._dest is not None else None),
                "picking": self._picking,
                "last_pick": dict(self._last_pick) if self._last_pick is not None else None,
                "progress": self._progress,
                "result": dict(self._result) if self._result is not None else None,
                "error": self._error,
                "reason": self._reason,
            }

    # ------------------------------------------------------------------ 入口 1: 保存の窓
    def pick(self, job: Any, fmt: Any) -> tuple[bool, str | None]:  # noqa: ANN401
        """保存の場所を窓で選ばせる。選ばれたら `destination` に名前を置く。戻り値 (受けたか, 断る理由)。

        「曲の確かめ」と「窓の予約」は、1 つの錠の中で行う（確かめた後・予約の前に曲が替わって、旧曲の窓を出さない）。
        「窓の予約の解除」と「保存先を置く」も 1 つの錠の中で行う（解除と置くの間に、始まった回を idle に戻さない）。
        窓が返った時、予約した回の物でなければ（曲が替わった・閉窓）、何も置かない。"""
        ans = self._gate.ask(EXPORT)  # 口: 動く前に聞く
        if not ans.open:
            return False, ans.reason
        if not self._valid_request(job, fmt):
            return False, REASON_BAD_REQUEST
        saver = self._saver
        with self._mgr.lock:
            with self._lock:
                if self._closing:
                    return False, REASON_NO_RESULT
                if self._status == STATUS_RUNNING or self._picking:
                    return False, REASON_BUSY
                rec, why = self._bound_result(job)
                if rec is None:
                    return False, why
                if rec.kind == KIND_ORIGINAL:
                    return False, REASON_NO_STEMS
                if saver is None:
                    return False, REASON_NO_DESTINATION
                self._picking = True
                self._job = job
                epoch = self._epoch
                start_dir = self._last_dir
                in_path = rec.in_path
                reserved = rec
        dest: Path | None = None
        chosen: Path | None = None
        refusal: str | None = None
        failed = False
        try:
            suggested = _suggest_name(in_path.stem, t("export.default_name"), fmt)
            # 始めの場所の順: 設定で決めた書き出し先（フォルダが在るとき）→ 前に書き出した場所（在るとき）→ 曲の場所
            # （ファイルの照会は、錠の外）
            configured = self._configured_export_dir()
            if configured is not None:
                start_dir = configured
            elif start_dir is None or not os.path.isdir(start_dir):
                start_dir = str(in_path.parent) if in_path.parent.is_dir() else None
            picked = saver(suggested, fmt, start_dir)
            if picked:
                chosen = Path(picked)
                dest = _with_format_ext(chosen, fmt)
                refusal = self._dest_refusal(dest, chosen)
        except Exception as e:  # noqa: BLE001 - 窓・照会の失敗で、窓の予約を残さない。「選ばれなかった」とは別の理由（pick_failed）にする
            self._log("export_pick_error", job=job, error=repr(e))
            dest, chosen, refusal, failed = None, None, None, True
        finally:
            # 窓が返った後の断る理由の順（決めた順。上が先）: 閉窓 → no_result／世代・番号・親の記録が替わった → job_mismatch／
            # 例外 → pick_failed／選ばれなかった → dialog_cancelled／管理するフォルダの中 → dest_in_managed_dir／
            # 直した名前が既に在る → dest_exists／それ以外 → 受ける。親の記録の見直しのため、親の錠 → ここの錠の順で取る（start と同じ）
            with self._mgr.lock:
                with self._lock:
                    self._picking = False
                    result: tuple[bool, str | None]
                    if self._closing:
                        result = (False, REASON_NO_RESULT)
                    elif epoch != self._epoch or self._job != job or self._bound_result(job)[0] is not reserved:
                        result = (False, REASON_JOB_MISMATCH)   # 窓を開いている間に、曲が替わった
                    elif failed:
                        result = (False, REASON_PICK_FAILED)
                    elif dest is None or chosen is None:
                        result = (False, REASON_DIALOG_CANCELLED)
                    elif refusal is not None:
                        result = (False, refusal)
                    else:
                        self._dest, self._dest_fmt = dest, fmt
                        # 窓が返した名前のまま（窓が上書きの確かめを取った）か。拡張子を直した名前は、確かめを通っていない
                        self._dest_overwrite_ok = os.path.normcase(str(dest)) == os.path.normcase(str(chosen))
                        self._dest_gen += 1
                        self._last_dir = str(dest.parent)
                        # 新しい選び直し: 前の回の結果は見せない（窓は seq で、窓を開いた後に始めた回だけを見る）
                        self._status = STATUS_IDLE
                        self._progress = self._result = self._error = self._reason = None
                        result = (True, None)
                    # 予約まで進んだ回は、結果が何でも（選ばれた・やめた・断られた・例外・曲の入れ替え・閉窓）1 つ数えて書く
                    self._pick_n += 1
                    self._last_pick = {"n": self._pick_n, "job": job, "accepted": result[0], "reason": result[1]}
        return result

    def _configured_export_dir(self) -> str | None:
        """設定で決めた書き出し先（口が返した文字列で、いまそのフォルダが在るときだけ）。口が無い・決めていない・例外のときは None
        （保存の窓は今までの順で始まる。ここの失敗で、窓の予約を残さない）。ファイルを調べるので、錠の外で呼ぶ。"""
        if self._export_dir is None:
            return None
        try:
            value = self._export_dir()
            return value if isinstance(value, str) and value and os.path.isdir(value) else None
        except Exception:  # noqa: BLE001
            return None

    def _dest_refusal(self, dest: Path, chosen: Path) -> str | None:
        """保存先として置いてはいけない理由（無ければ None）。ファイルを調べるので、錠の外で呼ぶ。
        - アプリが管理するフォルダ（結果の根・控えの根とその下）の中: 結果の 4 本を壊し、後の選曲で書き出した物も消える
        - 拡張子を直した結果が、窓で選ばれた名前と違い、その名前のファイルが既に在る: 窓の上書きの確認を通っていない
          （選んだ後に出来る場合は、保存先の印 `_dest_overwrite_ok` が偽のまま書き出しまで持ち越され、名前を替える所で断る）"""
        if self._in_managed_dir(dest):
            return REASON_DEST_IN_MANAGED_DIR
        if os.path.normcase(str(dest)) != os.path.normcase(str(chosen)) and os.path.lexists(dest):
            return REASON_DEST_EXISTS
        return None

    def _in_managed_dir(self, dest: Path) -> bool:
        """結果の根（stems_root）・控えの根（cache_root。無ければ見ない）、またはその下か。根は親（JobManager）の持つ値から取る。"""
        roots = [r for r in (self._mgr.stems_root, self._mgr.cache_root) if r is not None]
        return any(_is_under(dest, r) for r in roots)

    # ------------------------------------------------------------------ 入口 2: 書き出しを始める
    def start(self, job: Any, fmt: Any, mix_obj: Any, range_obj: Any = None) -> tuple[bool, str | None]:  # noqa: ANN401
        """選んだ保存先へ、いまの混ぜ方で書き出しを始める。戻り値 (受けたか, 断る理由)。受けたら係が走っている

        range_obj: 書き出す範囲 {start, end, rate}（None なら全部。今と同じ）。形が悪ければ bad_request。曲の中に収まるか・最小の長さ以上かは、
        係が 4 本を開いた後に見て、外れたら書きかけも作らずに失敗（理由の文は辞書の export.bad_range）にする。
        （係を起こせなかった時は、受けた上で、状態を失敗に確定する）。

        ファイルを調べる所（元の曲と同じか・管理するフォルダの中か）は、どの錠の外でも行い、登録（錠の中）で、
        番号・保存先の選び・結果が変わっていない事を見直す。"""
        ans = self._gate.ask(EXPORT)  # 口: 動く前に聞く
        if not ans.open:
            return False, ans.reason
        if not self._valid_request(job, fmt):
            return False, REASON_BAD_REQUEST
        try:
            spec = mixdown.parse_mix(mix_obj)
        except Exception:  # noqa: BLE001 - どんな値でも、例外を外へ出さず bad_request（MixError 以外も）
            return False, REASON_BAD_REQUEST
        span = None
        if range_obj is not None:
            try:
                span = mixdown.parse_range(range_obj)
            except Exception:  # noqa: BLE001 - どんな値でも bad_request
                return False, REASON_BAD_REQUEST
        with self._lock:
            if self._closing:
                return False, REASON_NO_RESULT
            if self._status == STATUS_RUNNING or self._picking:
                return False, REASON_BUSY
            dest, dest_fmt, bound, epoch = self._dest, self._dest_fmt, self._job, self._epoch
            gen, overwrite_ok = self._dest_gen, self._dest_overwrite_ok
        rec, why = self._bound_result(job)
        if rec is None:
            return False, why
        if rec.kind == KIND_ORIGINAL:
            return False, REASON_NO_STEMS
        if dest is None:
            return False, REASON_NO_DESTINATION
        if bound != job:
            return False, REASON_JOB_MISMATCH
        if dest_fmt != fmt:
            return False, REASON_FORMAT_MISMATCH
        if _same_file(dest, rec.in_path):  # ファイルの照会: 錠の外
            return False, REASON_DEST_IS_SOURCE
        if self._in_managed_dir(dest):
            return False, REASON_DEST_IN_MANAGED_DIR
        run = _Run(job=job, overwrite_ok=overwrite_ok)
        with self._mgr.lock:  # 親の錠: 「結果が在る」の見直しと登録を一緒に行う（別の曲が先なら断られ、後なら release が登録を見つける）
            with self._lock:
                if self._closing:
                    return False, REASON_NO_RESULT
                if self._status == STATUS_RUNNING or self._picking:
                    return False, REASON_BUSY
                if self._job != job or self._epoch != epoch:  # 照会の間に、曲が替わった
                    return False, REASON_JOB_MISMATCH
                if self._dest != dest or self._dest_fmt != fmt or self._dest_gen != gen:  # 照会の間に、保存先が選び直された（同じ値へも）
                    return False, REASON_BUSY
                rec2, why = self._bound_result(job)
                if rec2 is None or rec2 is not rec:
                    return False, why or REASON_NO_RESULT
                self._seq += 1
                self._status = STATUS_RUNNING
                self._progress, self._result, self._error, self._reason = 0.0, None, None, None
                self._run = run
            out_dir = rec.out_dir
        self._log("export_start", job=job, format=fmt, name=dest.name)
        try:
            run.thread = threading.Thread(target=self._worker, args=(run, out_dir, dest, fmt, spec, span), daemon=True,
                                          name="export")
            run.thread.start()
        except BaseException as e:  # 係を起こせない: running のまま固めず、失敗として状態を確定する
            self._log("export_thread_start_failed", job=job, error=repr(e))
            self._finish_run(run, _END_FAILED, None, t("export.unexpected"))
            if not isinstance(e, Exception):
                raise
        return True, None

    # ------------------------------------------------------------------ やめる（口は通さない: 止めるだけで、機能の使用ではない）
    def cancel(self) -> bool:
        """書き出しの途中ならやめる合図を立てて、すぐ返る。途中でなければ False。"""
        with self._lock:   # 対象の回を取る事と、合図を立てる事は、同じ錠の中（間に係が終わりを公開して、合図を取りこぼさない）
            run = self._run if self._status == STATUS_RUNNING else None
            if run is None:
                return False   # 公開した後のやめるは、その回を変えない
            arm = self._signal_locked(run, CANCEL_USER)
        self._arm_force_stop(run, arm)
        return True

    # ------------------------------------------------------------------ 入口 3: 出来たファイルのフォルダを開く
    def reveal(self, job: Any) -> tuple[bool, str | None]:  # noqa: ANN401
        """出来たファイルを選んだ状態で、そのフォルダをエクスプローラーで開く。戻り値 (受けたか, 断る理由)。
        開く相手は、この管理が覚えている「出来たファイルのパス」だけ（画面からパスの文字は受け取らない）。
        出来た回が無い・番号が違う・ファイルがもう無い時は、開かずに断る。"""
        ans = self._gate.ask(EXPORT)  # 口: 動く前に聞く
        if not ans.open:
            return False, ans.reason
        if not (isinstance(job, int) and not isinstance(job, bool)):
            return False, REASON_BAD_REQUEST
        with self._lock:
            if self._closing or self._status != STATUS_DONE or self._result is None:
                return False, REASON_NO_RESULT
            if self._job != job:
                return False, REASON_JOB_MISMATCH
            path = self._result.get("path")
        if not isinstance(path, str) or not path:
            return False, REASON_NO_RESULT
        if not os.path.isfile(path):  # ファイルの照会は、錠の外
            return False, REASON_FILE_MISSING
        try:
            self._reveal(path)
        except Exception as e:  # noqa: BLE001 - 起こせなかった理由は記録に残し、画面には決まった名前で返す
            self._log("export_reveal_error", job=job, error=repr(e))
            return False, REASON_OPEN_FAILED
        self._log("export_reveal", job=job, name=Path(path).name)
        return True, None

    # ------------------------------------------------------------------ 別の曲（JobManager が、結果のフォルダを消す直前に呼ぶ）
    def release(self, job: int) -> None:
        """結び付いた結果のフォルダが消える。書き出しの途中ならやめて、4 本を閉じるのを待つ。途中でなければ選びを捨てる。
        保存の窓が開いている間なら、その窓の返りが何も置かないよう、世代（epoch）を進める。"""
        with self._lock:
            if self._job != job:
                return
            self._epoch += 1
            self._last_pick = None   # `_pick_n` は戻さない
            run = self._run if self._status == STATUS_RUNNING else None
            arm = False
            if run is None:
                self._status = STATUS_IDLE
                self._job = self._dest = self._dest_fmt = None
                self._progress = self._result = self._error = self._reason = None
            else:
                run.released = True  # 終わった後に、その曲の番号・保存先・結果を捨てる（_finish_run）
                arm = self._signal_locked(run, CANCEL_SONG_CHANGED)   # 対象を取る事と合図を立てる事は、同じ錠の中
        if run is not None:
            self._arm_force_stop(run, arm)
            if not run.finished.wait(self._release_wait):
                self._log("export_release_wait_expired", job=job)

    # ------------------------------------------------------------------ 窓を閉じる
    def stop(self) -> None:
        """窓を閉じる。以後の入口は断る。途中の書き出しはやめて、止まるのを待つ（親が終わる前に呼ぶ）。"""
        with self._lock:
            self._closing = True
            run = self._run if self._status == STATUS_RUNNING else None
            arm = self._signal_locked(run, CANCEL_CLOSING) if run is not None else False   # 対象を取る事と合図を立てる事は、同じ錠の中
        if run is not None:
            self._arm_force_stop(run, arm)
            if not run.finished.wait(self._stop_wait):
                self._log("export_stop_wait_expired", job=run.job)

    # ------------------------------------------------------------------ 中の仕事
    def _log(self, event: str, **fields: Any) -> None:  # noqa: ANN401
        """記録を書く。記録の失敗で、書き出しの状態の確定を止めない。"""
        try:
            self._mgr.log.write(event, **fields)
        except Exception:  # noqa: BLE001
            pass

    def _valid_request(self, job: Any, fmt: Any) -> bool:  # noqa: ANN401
        """番号は整数（真偽を数として受けない）・形式は知っている名前。"""
        return isinstance(job, int) and not isinstance(job, bool) and isinstance(fmt, str) and fmt in mixdown.FORMATS

    def _bound_result(self, job: int) -> tuple[Any, str | None]:
        """親が「状態 R・この番号・結果のフォルダが生きている」と言うか。戻り値 (記録, 断る理由)。親の錠は RLock（中で I/O はしない）。"""
        m = self._mgr
        with m.lock:
            rec = m.current
            if m.state != STATE_R or rec is None or rec.result_dropped:
                return None, REASON_NO_RESULT
            if rec.job != job:
                return None, REASON_JOB_MISMATCH
            return rec, None

    def _signal_locked(self, run: _Run, reason: str) -> bool:
        """やめる合図を立てる（`self._lock` を持って呼ぶ。最初の理由だけ採る。理由と合図は 1 つの錠の中で決め、分類が割れない）。
        呼ぶ側が「対象の回を取る」のと同じ錠の中で呼ぶ。時計を起こす要るか（まだ起こしていないか）を返す。"""
        if run.reason is None:
            run.reason = reason
        run.cancel.set()
        arm = not run.kill_armed
        run.kill_armed = True
        return arm

    def _arm_force_stop(self, run: _Run, arm: bool) -> None:
        """一定時間たっても係が終わらなければ、束ごと止める時計を起こす（ffmpeg の詰まり対策）。"""
        if arm:
            timer = threading.Timer(self._grace, self._force_stop, args=(run,))
            timer.daemon = True
            timer.start()

    def _force_stop(self, run: _Run) -> None:
        """猶予の時計が鳴った。係が終わっていなければ束を止める。止める責任の段（誰が止めるか）:
        ffmpeg を起こす前 = 芯が、起こす前に合図を見て起こさない／起こした後で束に入れる前 = ここは束が無いので何もせず、
        `_on_spawn` が公開の時に合図（この時計より前に立っている）を見て、その場で止める／束に入れた後 = ここが止める
        ／終わった後 = 係が `_drop_wjob` で止めて手放す（ここは何もしない）。"""
        if run.finished.is_set():
            return
        with self._lock:
            wjob = run.wjob
        if wjob is None:
            return
        self._terminate(run, wjob)

    def _terminate(self, run: _Run, wjob: Any) -> None:  # noqa: ANN401
        try:
            wjob.terminate()
            self._log("export_force_stop", job=run.job)
        except Exception:  # noqa: BLE001 - 係が自分で終わって束を手放した
            pass

    def _on_spawn(self, run: _Run, proc: Any) -> None:  # noqa: ANN401
        """ffmpeg を起こした直後に呼ばれる。束へ入れて公開する。入れられなければ投げる（芯が、起こした物を止めて失敗にする）。
        公開する時に、やめる合図がもう立っているなら（猶予の時計が束の無い間に鳴って空振りした場合を含む）、その場で止める。芯は戻った直後に合図を見て、やめる。"""
        wjob = self._job_factory()
        try:
            wjob.assign(_ProcHandle(proc))
        except BaseException:
            wjob.close()
            raise
        with self._lock:
            run.wjob = wjob
            due = run.cancel.is_set()   # 公開の前に立った合図（束を止める時計が、束の無い間に空振りした分も含む）
        if due:
            self._terminate(run, wjob)

    def _drop_wjob(self, run: _Run) -> None:
        """束に残った物（あれば）を止めて手放す。止める・手放すの 1 つが失敗しても、次へ進む（状態の確定を止めない）。"""
        with self._lock:
            wjob, run.wjob = run.wjob, None
        if wjob is None:
            return
        for step in (wjob.terminate, wjob.close):
            try:
                step()
            except Exception as e:  # noqa: BLE001
                self._log("export_job_cleanup_failed", job=run.job, error=repr(e))

    def _on_progress(self, run: _Run, done: int, total: int) -> None:
        with self._lock:
            if self._run is run and self._status == STATUS_RUNNING and total > 0:
                self._progress = done / total

    def _finish_run(self, run: _Run, end: str, result: dict | None, error: str | None) -> None:
        """この回の終わりを確定して公開する（状態・理由・「終わった」の印）。どんな例外でも、印は必ず立てる。

        終わりの分け方は、状態を公開する錠の中で、その時の合図を見て決める（`cancel`・`release`・`stop` は、対象を取る事と合図を立てる事を
        同じ錠の中で行うので、この錠の前に立った合図は必ず見え、後に来た「やめる」は、公開済みの回を変えず偽を返す）:
        名前を替えた → 出来た／替えていなくて、芯が「やめた」と投げた・合図が立っている → やめた（最初の理由。係を起こせなかった時も同じ）／
        替えていなくて合図なし → 失敗。「終わった」の印は、状態を公開し、束も手放した後（呼び出し側が束を先に手放す）に立てる。"""
        try:
            with self._lock:
                if end == _END_REPLACED:
                    status = STATUS_DONE
                elif end == _END_CANCEL_RAISED or run.cancel.is_set():
                    status = STATUS_CANCELLED
                else:
                    status = STATUS_FAILED
                if status != STATUS_DONE:
                    result = None
                error = (error or t("export.unexpected")) if status == STATUS_FAILED else None
                reason = (run.reason or CANCEL_USER) if status == STATUS_CANCELLED else None
                if self._run is run:
                    self._status, self._result, self._error, self._reason = status, result, error, reason
                    self._progress = 1.0 if status == STATUS_DONE else None
                    if run.released:  # 別の曲: 終わった後も、その曲の番号・保存先・結果を捨てる
                        self._job = self._dest = self._dest_fmt = None
                        self._result = None
            self._log("export_end", job=run.job, status=status, reason=reason)
        finally:
            run.finished.set()

    def _worker(self, run: _Run, out_dir: Path, dest: Path, fmt: str, spec: mixdown.MixSpec,
                span: mixdown.RangeSpec | None = None) -> None:
        end, result, error = _END_FAILED, None, None
        try:
            try:
                extra = {} if span is None else {"span": span}   # 範囲がある時だけ渡す（今の呼び方を保つ。差し替えた run が span を受けなくても壊れない）
                outcome = self._run_fn(out_dir, dest, fmt, spec, cancel=run.cancel,
                                       on_progress=lambda d, n: self._on_progress(run, d, n),
                                       on_spawn=lambda p: self._on_spawn(run, p),
                                       on_leftover=lambda p: self._log("export_part_left", job=run.job, name=p.name),
                                       overwrite_ok=run.overwrite_ok, popen=self._popen, config=self._cfg_arg, **extra)
                # 名前を替えて出来た物は「出来た」（その後に来た合図は効かない）
                end, result = _END_REPLACED, {"path": str(outcome.path), "clipped": bool(outcome.clipped)}
            except mixdown.ExportCancelled:
                end = _END_CANCEL_RAISED
            except mixdown.ExportError as e:
                error = e.message   # 合図が立っていれば、公開する時に「やめた」に直る（原因が何でも。止めたのは自分）
            except Exception as e:  # noqa: BLE001 - 想定外でも、状態を必ず決める（running のまま残さない）
                self._log("export_unexpected", job=run.job, error=repr(e))
                error = t("export.unexpected")
        finally:
            try:
                self._drop_wjob(run)
            finally:
                self._finish_run(run, end, result, error)
