"""結果のフォルダの置き方: 4 本の WAV と meta.json（計画 §3-2 の手順 5〜7）。

画面側との境目はこのフォルダのファイルだけ。検査は、保存した物をファイルから読み直して行う。
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import soundfile as sf

from . import config, errors
from .errors import StemError
from .i18n import t

STEM_NAMES = ("vocals", "drums", "bass", "other")  # 結果のフォルダのファイル名（vocals.wav など）。作りの約束
META_NAME = "meta.json"
WAV_SUBTYPE = "FLOAT"  # float32。16 bit にしないのは、丸めで足し戻しが崩れるため（計画 §3-2）
_HASH_CHUNK_BYTES = 1 << 20  # SHA-256 を計算するときの読み込みの区切り（性能だけの値）


def stem_path(out_dir: Path | str, name: str) -> Path:
    return Path(out_dir) / f"{name}.wav"


def save_stems(out_dir: Path | str, stems: dict[str, np.ndarray]) -> None:
    """4 本を float32 の WAV で書く。stems の各値は (サンプル数, チャンネル数) の float32。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rate = config.load()["audio"]["sample_rate"]
    for name in STEM_NAMES:
        sf.write(stem_path(out, name), stems[name], rate, subtype=WAV_SUBTYPE)


def verify_saved(out_dir: Path | str, mix: np.ndarray, tolerance: float | None = None) -> float:
    """保存した 4 本を読み直して検査する。合格なら最大の差を返す。外れたら StemError（CHECK_FAILED）。

    見ること: 読み直せる／float32／長さが元と同じ／数値がすべて有限／
    `（（ボーカル＋ドラム）＋ベース）＋その他` と元の最大の差が許容以内。
    """
    tol = config.load()["check"]["tolerance"] if tolerance is None else tolerance
    out = Path(out_dir)
    rate = config.load()["audio"]["sample_rate"]
    read: dict[str, np.ndarray] = {}
    base = t("error.check_failed")
    for name in STEM_NAMES:
        path = stem_path(out, name)
        try:
            info = sf.info(path)
            if info.subtype != WAV_SUBTYPE or info.samplerate != rate:
                raise StemError(errors.CHECK_FAILED, t("check.bad_format", base=base, name=name))
            data, _ = sf.read(path, dtype="float32", always_2d=True)
        except StemError:
            raise
        except Exception as exc:  # 読み直せない
            raise StemError(errors.CHECK_FAILED, t("check.unreadable", base=base, name=name)) from exc
        if data.shape != mix.shape:
            raise StemError(errors.CHECK_FAILED, t("check.bad_length", base=base, name=name))
        if not np.isfinite(data).all():
            raise StemError(errors.CHECK_FAILED, t("check.non_finite", base=base, name=name))
        read[name] = data
    resum = ((read["vocals"] + read["drums"]) + read["bass"]) + read["other"]
    diff = float(np.abs(resum - mix).max())
    if not diff <= tol:
        raise StemError(errors.CHECK_FAILED, t("check.max_diff", base=base, diff=f"{diff:.3g}"))
    return diff


def file_sha256(path: Path | str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(_HASH_CHUNK_BYTES), b""):
            h.update(chunk)
    return h.hexdigest()


def describe_source(src: Path | str) -> dict:
    p = Path(src)
    st = p.stat()
    return {
        "path": str(p.resolve()),
        "size": st.st_size,
        "mtime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        "sha256": file_sha256(p),
    }


def clear_meta(out_dir: Path | str) -> None:
    """前の結果の meta.json が残っていて、今回の失敗を成功に見せないようにする。"""
    (Path(out_dir) / META_NAME).unlink(missing_ok=True)


def write_meta(out_dir: Path | str, meta: dict) -> Path:
    """meta.json を、別の名前で書いてから名前を替えて作る（書きかけの meta.json は出来ない）。"""
    out = Path(out_dir)
    tmp = out / (META_NAME + ".tmp")
    final = out / META_NAME
    tmp.write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, final)
    return final
