"""ffmpeg で MP3・m4a・WAV を 44.1 kHz・ステレオ・float32 に読む（計画 §3-2 の手順 2）。

接続を止める作り: 入力はローカルのファイルだけ・入れ物は拡張子から決め打ち（`[decode.formats]`）。
（HLS・連結の台本を曲の名前で置かれた物から、外への接続が起きないように。m4a は外部参照も切る）
"""
from __future__ import annotations

import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import config, errors
from .errors import StemError
from .i18n import t


@dataclass
class Decoded:
    samples: np.ndarray  # float32、形は (サンプル数, チャンネル数)
    skipped: int  # ffmpeg の標準エラーの空でない行の数（読み飛ばしの数）


def supported_suffixes() -> list[str]:
    """読める拡張子（小文字。`[decode.formats]` の一覧。選曲の受け付けと同じ一覧）。"""
    return list(config.load()["decode"]["formats"])


def build_args(ffmpeg: str, path: Path | str) -> list[str]:
    """ffmpeg の引数。-xerror は付けない（読み飛ばしを許す）。
    入れ物は拡張子から決め打ち（`-f`）。一覧に無い拡張子は StemError（DECODE_FAILED）。"""
    cfg = config.load()
    suffix = Path(path).suffix.lower()
    container = cfg["decode"]["formats"].get(suffix)
    if container is None:
        raise StemError(errors.DECODE_FAILED, t("error.decode_failed"))
    extra = list(cfg["decode"].get("format_options", {}).get(suffix, []))
    audio = cfg["audio"]
    return [
        ffmpeg, "-v", "error",
        "-protocol_whitelist", "file", "-f", container, *extra,
        "-i", str(path),
        "-f", "f32le", "-ac", str(audio["channels"]), "-ar", str(audio["sample_rate"]), "-",
    ]


def _run_ffmpeg(args: list[str], timeout: float) -> subprocess.CompletedProcess:
    # 試験が差し替える口。標準入力は閉じておく（ffmpeg が端末を読まないように）
    # 黒い窓を出さない: 端末を持たない親（窓だけの exe の子）から起こすと、ffmpeg のために黒い窓が一瞬出る。
    # この指定は、ある OS でだけ値を持つ（無い OS では 0＝何も変えない）。出力はパイプで受けるので、窓は要らない
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, creationflags=no_window)


def _last_line(raw: bytes) -> str:
    lines = [x.strip() for x in raw.decode(errors="replace").splitlines() if x.strip()]
    return lines[-1] if lines else ""


# ffmpeg を呼び出す側の入口（shim 型の起動の道具）が、本物の ffmpeg を起こせなかった時に言う文の目印。
# ffmpeg 自身が曲を読めなかった時の文ではない（その時は今までどおり、曲が読めなかった文を出す）
_LAUNCH_FAILED_MARK = "could not create process"


def _launch_failed(raw: bytes) -> bool:
    return _LAUNCH_FAILED_MARK in raw.decode(errors="replace").lower()


def _sleep(sec: float) -> None:
    # 試験が差し替える口（待たずに、待つ長さだけを見る）
    time.sleep(sec)


def _run_with_launch_retry(args: list[str], decode_cfg: dict) -> subprocess.CompletedProcess:
    """ffmpeg を起こす。0 以外で終わり、出力に「起こせなかった」の目印がある時だけ、短く待って決まった回数やり直す
    （起動した直後の環境の揺れで 1 度だけ起こせない事があるため）。曲が読めなかった失敗は、やり直さない。"""
    retries = decode_cfg["launch_retry_count"]
    wait = decode_cfg["launch_retry_wait_sec"]
    r = _run_ffmpeg(args, decode_cfg["timeout_sec"])
    for _ in range(retries):
        if r.returncode == 0 or not _launch_failed(r.stderr):
            break
        _sleep(wait)
        r = _run_ffmpeg(args, decode_cfg["timeout_sec"])
    return r


def decode_audio(path: Path | str) -> Decoded:
    """MP3・m4a・WAV を読む（拡張子で入れ物を決め打ち）。失敗は StemError（ffmpeg が無い／読めない／短すぎる）。"""
    cfg = config.load()
    ffmpeg = shutil.which(cfg["decode"]["ffmpeg"])
    if ffmpeg is None:
        raise StemError(errors.FFMPEG_MISSING, t("error.ffmpeg_missing"))
    try:
        r = _run_with_launch_retry(build_args(ffmpeg, path), cfg["decode"])
    except subprocess.TimeoutExpired:
        raise StemError(errors.DECODE_FAILED, t("error.decode_timeout", base=t("error.decode_failed"))) from None
    except FileNotFoundError:
        raise StemError(errors.FFMPEG_MISSING, t("error.ffmpeg_missing")) from None
    if r.returncode != 0:
        if _launch_failed(r.stderr):  # やり直しても起こせなかった: 曲のせいに見える文を出さない
            raise StemError(errors.FFMPEG_LAUNCH_FAILED, t("error.ffmpeg_launch_failed"))
        tail = _last_line(r.stderr)
        base = t("error.decode_failed")
        raise StemError(errors.DECODE_FAILED, t("error.with_detail", base=base, detail=tail) if tail else base)

    channels = cfg["audio"]["channels"]
    frame_bytes = 4 * channels  # float32
    usable = len(r.stdout) - len(r.stdout) % frame_bytes
    samples = np.frombuffer(r.stdout, dtype="<f4", count=usable // 4).reshape(-1, channels).copy()
    if samples.shape[0] < cfg["audio"]["min_duration_sec"] * cfg["audio"]["sample_rate"]:
        raise StemError(errors.TOO_SHORT, t("error.too_short"))
    skipped = len([x for x in r.stderr.decode(errors="replace").splitlines() if x.strip()])
    return Decoded(samples=samples, skipped=skipped)


decode_mp3 = decode_audio  # 旧名（M7-formats より前の呼び出しと試験が使う）
