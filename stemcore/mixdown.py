"""書き出しの芯（P2-2）: 結果のフォルダの 4 本を、画面で合わせた混ぜ方で 1 本の MP3・WAV にする。

- 混ぜる計算は Python の側（結果の 4 本から）。画面の Web Audio の出力は録らない（再生の位置・途切れに左右されるため）
- 倍率は画面（app/web/ui_core.js の partAmp・masterAmp・effectiveGain）と同じ式。写しなので、試験
  （tests/test_mixdown_gain_parity.py）が本物の ui_core.js を動かして取った倍率と毎回突き合わせる
- ±1.0 を超えたら切り落とす（勝手に全体を下げない。聞いていた大きさを変えないため）。超えた事は結果に出す
- 書きかけは「保存先と同じフォルダの別名」へ書き、終わってから名前を替える。どの終わり方でも、ffmpeg を止め・ファイルを閉じ・書きかけを消す
- この部品は `app/` を読み込まない・Windows だけの部品を使わない（`stemcore/` の約束）。外へ接続しない（ffmpeg の入力は自分で作った生の PCM だけ）
"""
from __future__ import annotations

import math
import os
import secrets
import shutil
import subprocess
import threading
import time
from collections import deque
from contextlib import ExitStack
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import soundfile as sf

from . import config as _config
from . import errors
from .errors import StemError
from .i18n import t
from .stemset import STEM_NAMES, stem_path

FORMAT_MP3 = "mp3"
FORMAT_WAV = "wav"
FORMATS = (FORMAT_MP3, FORMAT_WAV)

# 全体の音量の範囲と 100%（app/web/ui_core.js の MASTER と同じ。試験が突き合わせる）。位置 1 = 100%
MASTER_MIN = 0.0
MASTER_MAX = 2.0
MASTER_UNITY = 1.0
GAIN_MIN = 0.0   # パートのスライダーの位置の範囲（ui_core.js の setGain の丸めと同じ）
GAIN_MAX = 1.0
FULL_SCALE = 1.0  # 切り落とす高さ（±1.0。物理の上限＝浮動小数の音の満尺）

# 失敗の符号（ExportError.code。管理と画面はこの名前で振り分ける）
CODE_STEM_MISMATCH = "stem_mismatch"
CODE_BAD_CONFIG = "bad_config"
CODE_MP3_ENCODER_MISSING = "mp3_encoder_missing"
CODE_ENCODER_FAILED = "encoder_failed"
CODE_WRITE_FAILED = "write_failed"
CODE_DEST_APPEARED = "dest_appeared"   # 上書きの確かめを通っていない保存先に、後からファイルが出来た（名前を替えずに失敗にする）
CODE_BAD_RANGE = "bad_range"   # 書き出す範囲（区間）が、曲の中に収まらない・最小の長さより短い（ファイルを作らずに断る）
CODE_FFMPEG_MISSING = errors.FFMPEG_MISSING

# ffmpeg の標準エラーに、書き出し口が無い事を示す行の語（ffmpeg の出力の文字。大文字小文字は見ない）。
# 「libmp3lame」という名前だけでは決めない（口が在って別の理由で失敗しても、名前は出る）
_ENCODER_MISSING_MARKER = "unknown encoder"
# WAV の深さ → soundfile の種類。16 だけを受ける（他の値は bad_config。24 bit・float は後の段）
_WAV_SUBTYPES = {16: "PCM_16"}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # decode.py の _run_ffmpeg と同じ（窓を出さない。無い OS では 0）


class MixError(ValueError):
    """混ぜ方の指定が正しくない（parse_mix の失敗。開発者向けの文で、使う人には見せない）。"""


class ExportCancelled(Exception):
    """書き出しをやめた（cancel の合図）。書きかけは残さない。"""


class ExportError(StemError):
    """書き出しの失敗。code は決まった名前、message は辞書の文。"""


@dataclass(frozen=True)
class MixSpec:
    """画面の混ぜ方。gains は位置（0〜1）、master は位置（0〜2）。速さの項目は作らない（速さの段で足す）。"""

    gains: dict
    muted: dict
    master: float


@dataclass(frozen=True)
class RangeSpec:
    """書き出す範囲。start・end は rate で数えたフレーム（始めは含み、終わりは含まない）。rate は、ファイルのサンプルレートと同じでなければ断る。"""

    start: int
    end: int
    rate: int


@dataclass(frozen=True)
class ExportOutcome:
    path: Path
    frames: int
    rate: int
    clipped: bool         # 使う人に「切り落としました」と知らせるか（最大の高さが満尺を [export] clip_report_margin より大きく超えた）
    clipped_samples: int  # ±1.0 を超えて切り落とした数（サンプルの数。チャンネルごとに数える。余白なしの厳密な数）
    peak: float           # 切り落とす前の最大の高さ（絶対値）


# ---------------------------------------------------------------- 混ぜ方の検査
def _is_number(v) -> bool:  # noqa: ANN001
    """有限の数か（真偽は数でない）。float に直せないほど大きい整数（math.isfinite が OverflowError）も、例外にせず「数でない」。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    try:
        return math.isfinite(v)
    except OverflowError:
        return False


def parse_mix(obj) -> MixSpec:  # noqa: ANN001
    """辞書（{gains, muted, master}）を検査して MixSpec にする。名前は 4 パートちょうど・数は有限・範囲内・
    ミュートは真偽。真偽を数として受けない（True は 1 ではない）。json.loads が通す NaN・Infinity は断る。"""
    if not isinstance(obj, dict) or set(obj) != {"gains", "muted", "master"}:
        raise MixError("mix must be an object with exactly gains, muted, master")
    gains, muted, master = obj["gains"], obj["muted"], obj["master"]
    if not isinstance(gains, dict) or set(gains) != set(STEM_NAMES):
        raise MixError("gains must have exactly the four parts")
    if not isinstance(muted, dict) or set(muted) != set(STEM_NAMES):
        raise MixError("muted must have exactly the four parts")
    for name in STEM_NAMES:
        g = gains[name]
        if not _is_number(g) or not GAIN_MIN <= g <= GAIN_MAX:
            raise MixError(f"gain of {name} must be a finite number in [{GAIN_MIN}, {GAIN_MAX}]")
        if not isinstance(muted[name], bool):
            raise MixError(f"muted of {name} must be a boolean")
    if not _is_number(master) or not MASTER_MIN <= master <= MASTER_MAX:
        raise MixError(f"master must be a finite number in [{MASTER_MIN}, {MASTER_MAX}]")
    return MixSpec(gains={n: float(gains[n]) for n in STEM_NAMES}, muted={n: muted[n] for n in STEM_NAMES},
                   master=float(master))


def _is_int(v) -> bool:  # noqa: ANN001
    """整数か（真偽は整数でない）。"""
    return isinstance(v, int) and not isinstance(v, bool)


def parse_range(obj) -> RangeSpec:  # noqa: ANN001
    """辞書（{start, end, rate}）の形を検査して RangeSpec にする。項目はちょうど 3 つ・全部が整数（真偽は断る）・rate > 0。
    曲の中に収まるか・最小の長さ以上かは、4 本を開いた後に export_mix が見る（曲の長さを知らないとここでは決められない）。"""
    if not isinstance(obj, dict) or set(obj) != {"start", "end", "rate"}:
        raise MixError("range must be an object with exactly start, end, rate")
    start, end, rate = obj["start"], obj["end"], obj["rate"]
    if not (_is_int(start) and _is_int(end) and _is_int(rate)):
        raise MixError("range start, end and rate must be integers")
    if rate <= 0:
        raise MixError("range rate must be positive")
    return RangeSpec(start=start, end=end, rate=rate)


def _resolve_span(span: RangeSpec | None, total: int, file_rate: int, cfg: dict) -> tuple[int, int]:
    """範囲 → ファイルの (始め, 終わり) のフレーム。span なしは全部（0, total）。外れたら ExportError(CODE_BAD_RANGE)。
    検査: 範囲を数えたサンプルレートがファイルと同じ・始め ≥ 0・終わり ≤ 曲の長さ・長さ ≥ 最小の長さ（[web] section_min_sec をフレームにした数。
    切り上げ。設定は正の数だけ受けるので、長さ ≥ 1 フレーム＝終わり > 始め も、これで見る）。
    サンプルレートが違う範囲は、直さずに断る: 丸めて直すと、曲の外にはみ出した範囲・短すぎる範囲が、丸めで通る境目が出来る。
    画面は、いつもファイルのレートで数える（ミキサーを曲のレートで作る）ので、違うレートの範囲が届く事は無い。"""
    if span is None:
        return 0, total
    min_sec = cfg["web"]["section_min_sec"]
    if not _is_number(min_sec) or min_sec <= 0:
        raise ExportError(CODE_BAD_CONFIG, t("export.bad_config"))
    s, e = span.start, span.end
    if span.rate != file_rate or s < 0 or e > total or e - s < math.ceil(min_sec * file_rate):
        raise ExportError(CODE_BAD_RANGE, t("export.bad_range"))
    return s, e


# ---------------------------------------------------------------- 倍率（ui_core.js と同じ式）
def curve_amp(pos: float, power: float) -> float:
    """スライダーの位置（0〜1）→ 波の倍率。位置の power 乗（ui_core.js の partAmp）。"""
    return float(pos) ** power


def master_amp(pos: float, power: float) -> float:
    """全体の音量の位置（0〜2）→ 倍率。100% 以下は同じ曲線、超える側は位置そのまま（ui_core.js の masterAmp）。"""
    return curve_amp(pos, power) if pos <= MASTER_UNITY else float(pos)


def part_amps(spec: MixSpec, power: float) -> dict:
    """パートごとの倍率。ミュートは 0（ui_core.js の effectiveGain）。"""
    return {n: 0.0 if spec.muted[n] else curve_amp(spec.gains[n], power) for n in STEM_NAMES}


def _curve_power(cfg: dict) -> float:
    """画面と同じ乗数（[web] gain_curve_power）。数でない・有限でない・0 以下は bad_config（画面は既定へ戻すが、書き出しは黙って別の音にしない）。"""
    p = cfg["web"]["gain_curve_power"]
    if not _is_number(p) or p <= 0:
        raise ExportError(CODE_BAD_CONFIG, t("export.bad_config"))
    return float(p)


# ---------------------------------------------------------------- 書き出し
def cleanup_wait_sec(ex: dict) -> float:
    """やめる合図から、書き出しが後始末（ffmpeg を止める・書きかけを消す）を終えるまでの最長。別の曲を開く・窓を閉じるが待つ上限は、
    これ 1 つの式から出す（待ちを別々に持つと、後始末より短くなって、残したまま先へ進む）。
    = やめる猶予（係が自分で終わらなければ束を止める）＋ ffmpeg の片付け全体の上限（`ffmpeg_stop_wait_sec` の 1 つの期限。止める・入力を閉じる・
    読み手を待つ・標準エラーを閉じるが、これを分け合う。片付けは 1 回だけ走るので、呼び出しの数で増えない）＋ 書きかけを消せるまでの上限 ＋ 余白。
    片付けが期限に達した・失敗した時は、名前を替えずに失敗（やめた）にする（式の上限を超えて待たない）。"""
    return ex["cancel_grace_sec"] + ex["ffmpeg_stop_wait_sec"] + ex["part_remove_wait_sec"] + ex["cleanup_margin_sec"]


def _part_path(dest: Path, suffix: str, random_bytes: int) -> Path:
    """書きかけの名前: 保存先の名前 + "." + ランダム + "." + suffix（保存先と同じフォルダ。同じ場所でないと名前替えが 1 回で済まない）。"""
    return dest.with_name(f"{dest.name}.{secrets.token_hex(random_bytes)}.{suffix}")


def _open_stems(stack: ExitStack, stems_dir: Path | str) -> dict:
    """4 本を開き、長さ・速さ・チャンネルが揃っている事を見る。読めない・揃わないは stem_mismatch。"""
    files: dict = {}
    try:
        for name in STEM_NAMES:
            files[name] = stack.enter_context(sf.SoundFile(str(stem_path(stems_dir, name)), mode="r"))
    except (OSError, RuntimeError, sf.SoundFileError):
        raise ExportError(CODE_STEM_MISMATCH, t("export.stem_mismatch")) from None
    first = files[STEM_NAMES[0]]
    shape = (first.frames, first.samplerate, first.channels)
    if any((f.frames, f.samplerate, f.channels) != shape for f in files.values()) or first.frames <= 0:
        raise ExportError(CODE_STEM_MISMATCH, t("export.stem_mismatch"))
    return files


def _mix_block(files: dict, amps: dict, master: float, frames: int) -> np.ndarray:
    """1 区切りを混ぜる: 全体の倍率 × Σ(パートの倍率 × 4 本)。float64 で足す（丸めは書く直前の 1 回だけ）。"""
    acc = None
    for name in STEM_NAMES:
        data = files[name].read(frames, dtype="float64", always_2d=True)
        if data.shape[0] != frames:
            raise ExportError(CODE_STEM_MISMATCH, t("export.stem_mismatch"))
        part = data * amps[name]
        acc = part if acc is None else acc + part
    return acc * master


class _Encoder:
    """MP3 を書く ffmpeg（標準入力へ生の PCM を流す）。標準エラーは別の係が読み続け（溜まって止まらないように）、末尾の数行を持つ。

    起こした子は、この物ができた時から `shutdown()` が止める責任を持つ（作る途中で失敗しても、ここで止めてから投げ直す）。
    `shutdown()` は、止める・入力を閉じる・読み手を待つ・標準エラーを閉じる、を 1 つずつ守り、どれかが失敗しても次へ進む。
    片付けは 1 回だけ走り（2 回目からは最初の結果を返すだけ）、待ちは `stop_wait_sec` の 1 つの期限を全部で分け合う。"""

    def __init__(self, proc, tail_lines: int, stop_wait_sec: float) -> None:  # noqa: ANN001
        self.proc = proc
        self._stop_wait = stop_wait_sec
        self.lines: deque = deque(maxlen=tail_lines)
        self._lines_lock = threading.Lock()   # 読み手が足す間に、数え直し（tail）が走らない
        self._down_lock = threading.Lock()    # 片付けを 1 回にする（同時に呼ばれても、期限を使い直さない）
        self._down_errs: list[Exception] | None = None   # 片付けが済んだら、失敗の一覧（None = まだ）
        self._early_errs: list[Exception] = []   # 片付けの前に起きた失敗（finish の最初の入力クローズ）。片付けの一覧の先頭に入る
        self._reader: threading.Thread | None = None
        try:
            reader = threading.Thread(target=self._drain, daemon=True)
            reader.start()
            self._reader = reader
        except BaseException:
            self.shutdown()
            raise

    def _drain(self) -> None:
        try:
            for line in self.proc.stderr:
                with self._lines_lock:
                    self.lines.append(line)
        except (OSError, ValueError):  # 閉じられた
            pass

    def write(self, data: bytes) -> None:
        self.proc.stdin.write(data)

    @staticmethod
    def _start_helper(run) -> threading.Thread:  # noqa: ANN001
        """助けの係を起こす（試験が、起こせない場合に差し替える口）。"""
        th = threading.Thread(target=run, daemon=True)
        th.start()
        return th

    @staticmethod
    def _bounded(fn, wait_sec: float) -> None:  # noqa: ANN001
        """fn を別の係で走らせ、wait_sec まで待つ。終わらなければ TimeoutError（係は残るが daemon で、閉じる相手が死ねば終わる）。
        fn の例外は投げ直す。係を起こせなければ、fn を呼ばずに RuntimeError（その場で閉じると、詰まった時に期限へ戻れない。
        呼んだ側は「閉じられなかった」として失敗の一覧に足し、次の片付けへ進む）。
        パイプを閉じる呼びは、相手が読まないと詰まりうる（残りを流し切れない）ので、期限を付けて呼ぶ。"""
        box: list[BaseException] = []

        def run() -> None:
            try:
                fn()
            except BaseException as e:  # noqa: BLE001 - 呼んだ側へ渡す
                box.append(e)

        try:
            th = _Encoder._start_helper(run)
        except BaseException as exc:  # noqa: BLE001
            raise RuntimeError("could not start the helper for a bounded close") from exc
        th.join(timeout=wait_sec)
        if th.is_alive():
            raise TimeoutError("close did not return in time")
        if box:
            raise box[0]

    def finish(self, wait_sec: float) -> int | None:
        """入力を閉じ、終わりを待つ（閉じる待ちと終わりの待ちで、全部で wait_sec）。待ちが切れたら止める（None）。
        終わったら（どちらでも）止める・閉じる・読み手を待つを済ませる。終了コードを返す。"""
        deadline = time.monotonic() + wait_sec
        try:
            self._bounded(self.proc.stdin.close, wait_sec)
        except Exception as exc:  # noqa: BLE001 - 閉じられない・詰まった: 捨てずに「片付けが済んでいない」に数える（名前は替えない）
            self._early_errs.append(exc)
        try:
            rc = self.proc.wait(timeout=max(0.0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            rc = None
        self.shutdown()
        return rc

    def shutdown(self) -> list[Exception]:
        """残さずに片付ける（何度呼んでもよい。投げない）。止める → 入力を閉じる → 読み手を待つ → 標準エラーを閉じる。
        片付けは 1 回だけ走る。2 回目からは、最初の結果の一覧を返すだけ（期限を使い直さない）。
        待ちは全部で `stop_wait_sec` の 1 つの期限（入力・標準エラーを閉じる待ちも含む）。読み手が期限までに終わらなければ、
        標準エラーは閉じない（読んでいる最中に閉じると、閉じる側が詰まる）。失敗した物は一覧で返す（呼ぶ側は、すでに決まった失敗を替えない）。"""
        with self._down_lock:
            if self._down_errs is None:
                self._down_errs = self._shutdown_once()
            return list(self._down_errs)

    def cleanup_ok(self) -> bool:
        """片付けが全部済んだか（期限切れ・失敗が 1 つも無い）。名前を替えてよいのは、これが真の時だけ。"""
        return not self.shutdown()

    def _shutdown_once(self) -> list[Exception]:
        errs: list[Exception] = list(self._early_errs)
        deadline = time.monotonic() + self._stop_wait

        def left() -> float:
            return max(0.0, deadline - time.monotonic())

        def step(fn) -> None:  # noqa: ANN001
            try:
                fn()
            except Exception as e:  # noqa: BLE001 - 次の片付けへ進む
                errs.append(e)

        def kill_and_wait() -> None:
            if self.proc.poll() is None:
                self.proc.kill()
            self.proc.wait(timeout=left())

        def join_reader() -> None:
            if self._reader is not None:
                self._reader.join(timeout=left())
                if self._reader.is_alive():
                    raise TimeoutError("stderr reader did not finish in time")

        step(kill_and_wait)
        step(lambda: self._bounded(self.proc.stdin.close, left()))
        step(join_reader)
        if self._reader is None or not self._reader.is_alive():
            step(lambda: self._bounded(self.proc.stderr.close, left()))
        return errs

    def stop(self) -> None:
        """止めて待つ（残さない）。`shutdown` と同じ。"""
        self.shutdown()

    def lines_text(self) -> list[str]:
        """標準エラーの末尾の行（空でない行・前後の空白を取る）。読み手が足している間も、数え直しは壊れない。"""
        with self._lines_lock:
            raw = b"".join(x if isinstance(x, bytes) else x.encode() for x in self.lines)
        return [x.strip() for x in raw.decode(errors="replace").splitlines() if x.strip()]

    def tail(self) -> str:
        lines = self.lines_text()
        return lines[-1] if lines else ""


def _encoder_error(enc: _Encoder) -> ExportError:
    """ffmpeg の失敗の理由。「書き出し口が無い」と言うのは、標準エラーの保持した行のどれかに `unknown encoder` が在る時だけ。"""
    lines = enc.lines_text()
    if any(_ENCODER_MISSING_MARKER in x.lower() for x in lines):
        return ExportError(CODE_MP3_ENCODER_MISSING, t("export.mp3_encoder_missing"))
    tail = lines[-1] if lines else ""
    base = t("export.encoder_failed")
    return ExportError(CODE_ENCODER_FAILED, t("error.with_detail", base=base, detail=tail) if tail else base)


def _write_failed(exc: BaseException) -> ExportError:
    base = t("export.write_failed")
    detail = str(exc)
    return ExportError(CODE_WRITE_FAILED, t("error.with_detail", base=base, detail=detail) if detail else base)


def _ffmpeg_args(ffmpeg: str, rate: int, channels: int, kbps: int, out: Path) -> list[str]:
    """MP3 を書く ffmpeg の引数。入力は標準入力の生の PCM（pipe:0）・出力は書きかけのファイル。
    入れ物は決め打ち（-f）。-protocol_whitelist file,pipe で、ほかの入力口（網）を閉じる。-nostdin は、標準入力の PCM を操作キーに読ませない。"""
    return [
        ffmpeg, "-y", "-v", "error", "-nostdin",
        "-protocol_whitelist", "file,pipe",
        "-f", "f32le", "-ar", str(rate), "-ac", str(channels), "-i", "pipe:0",
        "-c:a", "libmp3lame", "-b:a", f"{kbps}k", "-f", "mp3", str(out),
    ]


def export_mix(stems_dir: Path | str, dest: Path | str, fmt: str, spec: MixSpec, *, cancel,  # noqa: ANN001
               on_progress: Callable[[int, int], None] | None = None,
               on_spawn: Callable[[object], None] | None = None,
               on_leftover: Callable[[Path], None] | None = None,
               overwrite_ok: bool = True,
               popen=subprocess.Popen,  # noqa: ANN001
               config: dict | None = None,
               span: RangeSpec | None = None) -> ExportOutcome:
    """結果のフォルダの 4 本を spec の混ぜ方で 1 本にして dest へ書く。成功したときだけ dest が出来る。

    cancel: `is_set()` を持つ物（threading.Event）。区切りごとと、**名前を替える直前**に見る。やめたら ExportCancelled。
      境目は 1 つ: 名前を替える直前に合図が立っていれば、名前を替えずに書きかけを消してやめる（既存の dest は変わらない）。
      合図を見てから名前を替えるまでの間には、ほかの処理（ファイルの照会・記録・呼び戻し）を挟まない（書きかけの照会は、合図を見る前に済ませる）。
      名前を替えた後に来た合図は効かない（出来た）。ffmpeg を止める・ファイルを閉じる・読み手を待つは、名前を替える前に全部済ませる。
      MP3 は、ffmpeg が終了コード 0 で終わり、片付け（止める・閉じる・読み手を待つ）が期限内に全部済んだ時だけ、名前を替える。
    overwrite_ok: 偽なら、保存先が既に在る時は上書きせず、名前を替えずに ExportError(CODE_DEST_APPEARED)（呼ぶ側の確かめを通っていない名前に、
      後からファイルが出来た場合）。真（既定）なら、置き換える（保存の窓が、上書きの確かめを取った名前）。偽の時の「在るか」の確かめは、名前替えそのものが行う（照会を挟まない）。
    span: 書き出す範囲（None なら全部）。4 本を開いた後・書き込み口を作る前に検査し、外れたら書きかけも作らずに ExportError(CODE_BAD_RANGE)。
      範囲は、4 本を始めの位置へ送ってから終わりまでを同じ混ぜ方で書く。進み・成果の数・切り落としの数え方は、範囲の中だけ。
    on_progress(done_frames, total_frames): 区切りごと（範囲があれば、範囲の長さが total_frames）。
    on_spawn(proc): MP3 の ffmpeg を起こした直後・最初の書き込みの前に呼ぶ（束へ入れる口）。投げたら、起こした物を止めて encoder_failed にする。
      返った直後に cancel を見る（束へ入れる間に来た合図を取りこぼさない）。
    on_leftover(path): 書きかけを消せなかった時（待ちの上限を超えた）に、最後に 1 回呼ぶ（記録に書くため。投げても失敗は替わらない）。
    popen・config: 試験が差し替える口。失敗は ExportError（code は CODE_*）。
    """
    if fmt not in FORMATS:
        raise ValueError(f"unknown format: {fmt!r}")
    cfg = _config.load() if config is None else config
    ex = cfg["export"]
    power = _curve_power(cfg)
    block = ex["block_frames"]
    bits = ex["wav_bits"]
    margin = ex["clip_report_margin"]
    if (not isinstance(block, int) or isinstance(block, bool) or block <= 0 or bits not in _WAV_SUBTYPES
            or not _is_number(margin) or margin < 0):
        raise ExportError(CODE_BAD_CONFIG, t("export.bad_config"))
    amps = part_amps(spec, power)
    master = master_amp(spec.master, power)
    dest = Path(dest)
    if not dest.parent.is_dir():
        raise _write_failed(FileNotFoundError(str(dest.parent)))
    ffmpeg = None
    if fmt == FORMAT_MP3:
        ffmpeg = shutil.which(cfg["decode"]["ffmpeg"])
        if ffmpeg is None:
            raise ExportError(CODE_FFMPEG_MISSING, t("error.ffmpeg_missing"))
    part = _part_path(dest, ex["part_suffix"], ex["part_random_bytes"])
    enc: _Encoder | None = None
    sink = None
    try:
        with ExitStack() as stack:
            files = _open_stems(stack, stems_dir)
            head = files[STEM_NAMES[0]]
            total, rate, channels = head.frames, head.samplerate, head.channels
            seek_to, end_at = _resolve_span(span, total, rate, cfg)   # 書き込み口を作る前（外れたら、書きかけも出来ない）
            total = end_at - seek_to                                  # 以降の「total」は書く長さ（範囲なしは曲の全部）
            for f in files.values():
                f.seek(seek_to)
            try:
                if fmt == FORMAT_WAV:
                    try:
                        sink = sf.SoundFile(str(part), mode="w", samplerate=rate, channels=channels,
                                            format="WAV", subtype=_WAV_SUBTYPES[bits])
                    except (OSError, RuntimeError, sf.SoundFileError) as exc:
                        raise _write_failed(exc) from None
                else:
                    if cancel.is_set():
                        raise ExportCancelled()
                    try:
                        proc = popen(_ffmpeg_args(ffmpeg, rate, channels, ex["mp3_bitrate_kbps"], part),
                                     stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                     creationflags=_NO_WINDOW)
                    except FileNotFoundError:
                        raise ExportError(CODE_FFMPEG_MISSING, t("error.ffmpeg_missing")) from None
                    except OSError as exc:
                        raise ExportError(CODE_ENCODER_FAILED, t("error.with_detail", base=t("export.encoder_failed"),
                                                                 detail=str(exc))) from None
                    # 起こした直後から、止める責任は _Encoder が持つ（作る途中で失敗しても、そこで止めてから投げ直す）
                    enc = _Encoder(proc, cfg["process"]["stderr_tail_lines"], ex["ffmpeg_stop_wait_sec"])
                    if on_spawn is not None:
                        try:
                            on_spawn(proc)
                        except Exception as exc:  # 束へ入れられない: 起こした物を止めて失敗にする（finally でも止める）
                            raise ExportError(CODE_ENCODER_FAILED, t("error.with_detail", base=t("export.encoder_failed"),
                                                                     detail=str(exc))) from None
                    if cancel.is_set():  # 束へ入れる間に来た合図（管理の側は、公開の時に束を止めている）
                        raise ExportCancelled()
                scale = 1 << (bits - 1)
                done = 0
                peak = 0.0
                clipped_samples = 0
                while done < total:
                    if cancel.is_set():
                        raise ExportCancelled()
                    n = min(block, total - done)
                    x = _mix_block(files, amps, master, n)
                    over = np.abs(x)
                    peak = max(peak, float(over.max()))
                    clipped_samples += int(np.count_nonzero(over > FULL_SCALE))
                    x = np.clip(x, -FULL_SCALE, FULL_SCALE)
                    try:
                        if sink is not None:
                            # 整数の配列を自分で作って渡す（soundfile の浮動小数の自動変換に尺度を任せない）。+1.0 は上限 2^(bits-1)-1 に詰まる
                            q = np.clip(np.rint(x * scale), -scale, scale - 1).astype(f"<i{bits // 8}")
                            sink.write(q)
                        else:
                            enc.write(x.astype("<f4").tobytes())
                    except (OSError, ValueError, RuntimeError, sf.SoundFileError) as exc:
                        if enc is not None:  # ffmpeg が途中で死んだ（標準入力が閉じた）。正常の終わり方（入力を閉じて長く待つ）には入らず、
                            enc.shutdown()   # 先に子を止める片付けをする。標準エラーの末尾は、片付けの後に読む
                            if cancel.is_set():
                                raise ExportCancelled() from None
                            raise _encoder_error(enc) from None
                        raise _write_failed(exc) from None
                    done += n
                    if on_progress is not None:
                        on_progress(done, total)
                if enc is not None:
                    rc = enc.finish(ex["ffmpeg_finish_wait_sec"])
                    if rc != 0:
                        if cancel.is_set():  # 止めたのは自分（やめる合図の後の束の停止）
                            raise ExportCancelled()
                        raise _encoder_error(enc)
                    if not enc.cleanup_ok():  # 片付けが期限に達した・失敗した: 名前を替えずに失敗（やめた）にする
                        if cancel.is_set():
                            raise ExportCancelled()
                        raise _encoder_error(enc)
                if sink is not None:  # 閉じる時に書き切れない（ディスクが一杯など）事も、ここで失敗にする
                    closing, sink = sink, None
                    try:
                        closing.close()
                    except (OSError, RuntimeError, sf.SoundFileError) as exc:
                        raise _write_failed(exc) from None
            finally:
                _close_quietly(sink)
                if enc is not None:
                    enc.shutdown()
        # ここで 4 本・sink は閉じていて、ffmpeg は終わり、入出力と読み手も片付いている。
        # 書きかけの照会は、合図を見る前に済ませる。その後、名前を替える直前に合図を見る（境目は 1 つ）。立っていれば、名前を替えずに
        # 書きかけを消してやめる。既存の dest は変わらない。合図を見てから名前を替えるまでの間に、ほかの処理を挟まない
        if not part.is_file() or part.stat().st_size == 0:
            if fmt == FORMAT_WAV:
                raise ExportError(CODE_WRITE_FAILED, t("export.write_failed"))
            raise ExportError(CODE_ENCODER_FAILED, t("export.encoder_failed"))
        if cancel.is_set():
            raise ExportCancelled()
        try:
            _place(part, dest, overwrite_ok)
        except FileExistsError:
            raise ExportError(CODE_DEST_APPEARED, t("export.dest_appeared")) from None
        except OSError as exc:
            raise _write_failed(exc) from None
        # 「切り落としました」と知らせるのは、最大の高さが満尺を clip_report_margin より大きく超えた時だけ。
        # 4 本を足し戻した時の浮動小数の誤差（実測 6e-8 ほど）で、満尺ちょうどの曲に知らせが出るのを避ける。
        # 切り落とす事そのもの（±1.0）と、数（clipped_samples）は、余白なしの厳密なまま
        clipped = clipped_samples > 0 and peak > FULL_SCALE + ex["clip_report_margin"]
        return ExportOutcome(path=dest, frames=total, rate=rate, clipped=clipped,
                             clipped_samples=clipped_samples, peak=peak)
    finally:
        _close_quietly(sink)
        if enc is not None:
            enc.shutdown()   # すでに片付いていれば何もしない（投げない）
        if not _remove_part(part, cfg["export"]["part_remove_wait_sec"], cfg["process"]["poll_sec"]) and on_leftover is not None:
            try:
                on_leftover(part)
            except Exception:  # noqa: BLE001 - 知らせの失敗で、決まった結果を替えない
                pass


def _place(part: Path, dest: Path, overwrite_ok: bool) -> None:
    """書きかけを保存先の名前にする（名前替え 1 回）。overwrite_ok なら置き換える。偽なら、保存先が在れば FileExistsError（上書きしない）。
    偽の時の「在るか」の確かめと名前替えは、1 つの OS の呼びで、間に別のファイルが出来る隙が無い:
    Windows の os.rename は保存先が在ると断る。それ以外の OS は、ハードリンクが在ると断る（書きかけは、後で `_remove_part` が消す）。"""
    if overwrite_ok:
        os.replace(part, dest)
    elif os.name == "nt":
        os.rename(part, dest)
    else:
        os.link(part, dest)


def _close_quietly(sink) -> None:  # noqa: ANN001
    """書き出し先を閉じる（既に閉じていても、閉じられなくても、投げない。成功の道では、閉じる失敗は別に write_failed にしてある）。"""
    if sink is None:
        return
    try:
        sink.close()
    except Exception:  # noqa: BLE001
        pass


def _remove_part(part: Path, wait_sec: float, poll_sec: float) -> bool:
    """書きかけを消す。止めた直後の ffmpeg や、新しいファイルを調べる OS の部品が、短い間ファイルを掴んでいる事があるので、
    消せるまで wait_sec まで試す（消せなければ諦める。書き出しの失敗は、すでに決まっている）。消えた（無かった）なら True、残したなら False。"""
    deadline = time.monotonic() + wait_sec
    while True:
        try:
            part.unlink(missing_ok=True)
            return True
        except OSError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(poll_sec)
