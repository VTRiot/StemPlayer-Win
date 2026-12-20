"""config/default.toml を読む。決まった数はここから取り、コードに直書きしない。"""
from __future__ import annotations

import os
import tomllib
from functools import lru_cache
from pathlib import Path

# 読む物（設定・辞書・画面の部品・アイコン）の根
REPO_ROOT = Path(__file__).resolve().parent.parent
ENV_DATA_ROOT = "STEMPLAYER_DATA_ROOT"


def _resolve_data_root() -> Path:
    """書く根を、環境変数から 1 回だけ決める。無い・空なら REPO_ROOT（開発の起こし方と試験は今のまま）。
    相対の値は、この時点の作業フォルダで絶対にして環境変数へ置き直す（子は親の環境を引き継ぐので、親子で同じ絶対パスになる）。"""
    raw = os.environ.get(ENV_DATA_ROOT)
    if not raw:
        return REPO_ROOT
    absolute = os.path.abspath(raw)
    os.environ[ENV_DATA_ROOT] = absolute
    return Path(absolute)


# 書く物（記録・分離の結果・自己試験の結果）の根。置く側（exe の入口・launcher）が、この部品を読み込む前に環境変数を決める
DATA_ROOT = _resolve_data_root()
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "default.toml"


@lru_cache(maxsize=None)
def _load(path: str) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def load(path: Path | str | None = None) -> dict:
    """設定を返す（読み取り専用の扱い。書き換えない）。"""
    return _load(str(path or DEFAULT_CONFIG_PATH))
