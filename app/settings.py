"""使う人の「既定のフォルダ」（曲を選ぶ窓・保存の窓の始めの場所）。

置き場は、書く根（`config.DATA_ROOT`。exe では `%LOCALAPPDATA%\\StemPlayer`）の `settings.json`（UTF-8。BOM が付いていても読める）:

    {"music_dir": "<曲のフォルダ>", "export_dir": "<書き出し先のフォルダ>"}

どちらの項目も無くてよい。ファイルが無い・壊れている・項目が文字列でない・絶対パスでない・そのフォルダがもう無い、のどれでも、
その項目は「決めていない」（None）として扱い、例外は外へ出さない（起動も、窓も止めない）。
値は、呼ぶたびにファイルから取り直す（インストーラーや手で書き換えた物が、次の窓から効く）。
`stemcore/` は `app/` を読まない決まりなので、ここ（`app/`）に置く。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from stemcore import config

SETTINGS_FILE = "settings.json"
KEY_MUSIC_DIR = "music_dir"
KEY_EXPORT_DIR = "export_dir"
MUSIC_FOLDER_NAME = "Music"  # 使う人のホームの下の、Windows が用意する音楽のフォルダの名前（Windows の定め）


def settings_path() -> Path:
    """設定のファイルの置き場（書く根の直下）。"""
    return config.DATA_ROOT / SETTINGS_FILE


def _read(path: Path | str | None) -> dict:
    """設定を辞書で返す。読めない・壊れている・辞書でないときは空（例外は出さない）。"""
    try:
        with open(path if path is not None else settings_path(), "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except Exception:  # noqa: BLE001  無い・読めない・壊れている・文字コードが違う、のどれも「決めていない」
        return {}
    return data if isinstance(data, dict) else {}


def _dir_value(key: str, path: Path | str | None) -> str | None:
    """項目 `key` の値が、絶対パスの文字列で、いまそのフォルダが在るときだけ、その文字列を返す。それ以外は None。"""
    value = _read(path).get(key)
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        if os.path.isabs(value) and os.path.isdir(value):
            return value
    except Exception:  # noqa: BLE001
        pass
    return None


def music_dir(path: Path | str | None = None) -> str | None:
    """曲のフォルダ（`music_dir`）。決めていない・フォルダが無いときは None。"""
    return _dir_value(KEY_MUSIC_DIR, path)


def export_dir(path: Path | str | None = None) -> str | None:
    """書き出し先のフォルダ（`export_dir`）。決めていない・フォルダが無いときは None。"""
    return _dir_value(KEY_EXPORT_DIR, path)


def user_music_dir(home: Path | str | None = None) -> str | None:
    """使う人の「ミュージック」のフォルダ（ホームの下の Music）。在れば、その文字列。無ければ None。"""
    try:
        base = Path(home) if home is not None else Path.home()
        candidate = base / MUSIC_FOLDER_NAME
        return str(candidate) if candidate.is_dir() else None
    except Exception:  # noqa: BLE001  ホームが決まらない
        return None


def song_start_dir(path: Path | str | None = None, home: Path | str | None = None) -> str | None:
    """曲を選ぶ窓の始めの場所。順は、`music_dir` → 使う人のミュージックのフォルダ → 無し（None。窓の部品に任せる）。"""
    return music_dir(path) or user_music_dir(home)
