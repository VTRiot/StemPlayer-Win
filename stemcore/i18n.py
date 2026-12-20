"""使う人が目にする文を、言語ごとの辞書（1 言語 1 ファイル）から取る（M7-dict）。

- 辞書は TOML。節と名前が鍵（`error.ffmpeg_missing` の形）。値を差し込む所は `{名前}`（半角小文字・数字・_）。
  `stemcore/`・`app/`・画面が、同じファイルから文を取る（画面へは `catalog()` を渡す）
- 言語は設定 `[i18n] language` の 1 か所で選ぶ。辞書が無い・読めないときは `fallback_language` に戻し、その事を知らせる
  （戻し先が選んだ言語と同じなら、試し直さない）。戻し先も読めないとき・鍵が無いときは、文の所に鍵の名前を出す
  （窓は開き、曲選び・分離・再生は動く）
- 辞書は、1 つのプロセスが言語 1 つにつき 1 回だけ読む（文を取るたびにファイルを開かない）
- 辞書のファイルの置き場を解くのは `catalog_path` だけ（exe にまとめるときは、ここだけを直す）
- この部品は `app/` を読み込まない（`stemcore/` だけで同じ文が出る）

辞書の不備（足りない鍵・読めない辞書・戻し・差し込む値の欠け）を知らせる出来事（`i18n_*`）は `_report` が出す。出し先:
- 親の Python: 記録の書き手が登録した関数（`set_reporter`。親は `JobManager.for_app` が登録する）。アプリの記録
  （app_events.jsonl）に残る。登録が無い間は標準エラーへ 1 行書き、登録されたときに、それまでの分を渡し直す
- 分離の子のプロセス: 登録が無いので、標準エラーだけ（親の記録に入るのは、分離が失敗したときの末尾の行など、既存の経路が運んだ分だけ）
- 画面の JavaScript: 画面の開発用の出力（console）だけ。親へは送らない
これとは別に、文の所に出た鍵の名前は、画面に出た文をそのまま写す既存の記録（読み込みの失敗の `load_report` の `message`・
分離の終わり方の `outcome` の `message`）に入る事がある。これは防がない（記録が、画面に出た字を写すもとからの作り）。
"""
from __future__ import annotations

import re
import sys
import threading
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from . import config

PLACEHOLDER = re.compile(r"\{([a-z][a-z0-9_]*)\}")  # 差し込みの印。画面（JavaScript）も、同じ形の印を置き換える（`t()` の説明に、同じ所・違う所）
_LANGUAGE_NAME = re.compile(r"[A-Za-z0-9_-]+")  # 辞書のファイルの名前になる。区切りや .. を入れさせない
_SUFFIX = ".toml"

Reporter = Callable[..., None]


@dataclass(frozen=True)
class Catalog:
    language: str  # 実際に使っている言語（戻したときは fallback_language）
    texts: dict  # 鍵（"節.名前"）→ 文


_lock = threading.RLock()
_catalog: Catalog | None = None
_language_override: str | None = None
_dir_override: Path | None = None
_reporter: Reporter | None = None
_problems: list = []  # 出した問題（event, fields）。登録された書き手へ渡し直すために覚える
_seen: set = set()  # 同じ問題を何度も出さないための印
read_counts: dict = {}  # 言語 → 辞書のファイルを読んだ回数（試験が数える）


def _cfg() -> dict:
    return config.load()["i18n"]


def configured_language() -> str:
    return _language_override or _cfg()["language"]


def fallback_language() -> str:
    return _cfg()["fallback_language"]


def catalog_path(language: str) -> Path | None:
    """辞書のファイルの置き場を解く、製品で唯一の場所。名前が不正なら None。"""
    if not _LANGUAGE_NAME.fullmatch(language):
        return None
    base = _dir_override if _dir_override is not None else config.REPO_ROOT / _cfg()["dir"]
    return base / f"{language}{_SUFFIX}"


def flatten(table: dict, prefix: str = "") -> dict:
    """入れ子の表を、鍵 "節.名前" → 文 の平らな表にする（文でない値は入れない）。"""
    out: dict = {}
    for name, value in table.items():
        key = f"{prefix}{name}"
        if isinstance(value, dict):
            out.update(flatten(value, key + "."))
        elif isinstance(value, str):
            out[key] = value
    return out


def _read_file(path: Path) -> dict:
    with open(path, "rb") as f:
        return tomllib.load(f)


def load_file(language: str) -> dict:
    """1 言語の辞書を読んで平らな表にする（戻しも報告もしない。失敗は例外）。"""
    path = catalog_path(language)
    if path is None:
        raise ValueError(f"invalid language name: {language!r}")
    read_counts[language] = read_counts.get(language, 0) + 1
    return flatten(_read_file(path))


def placeholders(text: str) -> frozenset:
    """文の中の差し込みの名前の集まり。"""
    return frozenset(PLACEHOLDER.findall(text))


def compare(reference: dict, other: dict) -> dict:
    """基準の辞書と、ほかの言語の辞書の食い違い。足りない鍵・余った鍵・差し込みの名前が違う鍵。"""
    missing = sorted(set(reference) - set(other))
    extra = sorted(set(other) - set(reference))
    mismatch = sorted(k for k in set(reference) & set(other) if placeholders(reference[k]) != placeholders(other[k]))
    return {"missing": missing, "extra": extra, "placeholder_mismatch": mismatch}


# ---------------------------------------------------------------- 報告
def set_reporter(fn: Reporter | None) -> None:
    """問題の書き手（記録）を登録する。それまでに出た問題を渡し直す（登録が遅れても記録に残るように）。

    書き手は、この部品の関数（`t`・`active`・`use`）を呼び返さない事（辞書の最初の読み込みの失敗を知らせる間も、
    辞書の錠を持っているので、呼び返すと待ち合わせて止まりうる）。製品の書き手（`EventLog.write`）は呼び返さない。"""
    global _reporter
    with _lock:
        _reporter = fn
        replay = list(_problems) if fn is not None else []
    for event, fields in replay:
        try:
            fn(event, **fields)  # type: ignore[misc]
        except Exception:  # 記録の失敗で文を止めない
            pass


def _report(event: str, once: tuple, **fields) -> None:  # noqa: ANN003
    with _lock:
        if (event, once) in _seen:
            return
        _seen.add((event, once))
        _problems.append((event, fields))
        reporter = _reporter
    try:
        if reporter is not None:
            reporter(event, **fields)
        else:
            sys.stderr.write(f"i18n: {event} {fields}\n")
    except Exception:  # 記録の失敗で文を止めない
        pass


# ---------------------------------------------------------------- 読み込み
def _try_load(language: str) -> dict | None:
    try:
        return load_file(language)
    except FileNotFoundError:
        _report("i18n_catalog_missing", (language,), language=language)
    except (OSError, ValueError) as e:
        _report("i18n_catalog_unreadable", (language,), language=language, error=str(e))
    return None


def _load_active() -> Catalog:
    language = configured_language()
    texts = _try_load(language)
    if texts is not None:
        return Catalog(language, texts)
    fallback = fallback_language()
    if language != fallback:
        _report("i18n_language_fallback", (language, fallback), language=language, fallback=fallback)
        texts = _try_load(fallback)
        if texts is not None:
            return Catalog(fallback, texts)
    return Catalog(language, {})  # 読めない。文の所には鍵の名前が出る


def active() -> Catalog:
    """いま使う辞書（このプロセスで 1 回だけ読む）。"""
    global _catalog
    cat = _catalog
    if cat is not None:
        return cat
    with _lock:
        if _catalog is None:
            _catalog = _load_active()
        return _catalog


def use(language: str | None = None, directory: Path | str | None = None) -> None:
    """言語・置き場を替えて、読み直せる状態に戻す（試験が使う。引数なしで、設定どおりに戻る）。"""
    global _catalog, _language_override, _dir_override
    with _lock:
        _language_override = language
        _dir_override = Path(directory) if directory is not None else None
        _catalog = None
        _problems.clear()
        _seen.clear()
        read_counts.clear()


def catalog() -> dict:
    """いま使う辞書の全部（鍵 → 文）の写し。画面へ渡すのはこれ。"""
    return dict(active().texts)


def t(key: str, **values) -> str:  # noqa: ANN003
    """鍵の文を返し、`{名前}` を values の値で置き換える。鍵が無ければ鍵の名前を返し、その事を知らせる（出し先は上の頭の説明）。

    画面の JavaScript の `text()`（app/web/ui_core.js）と、同じ所・違う所:
    - 同じ: 鍵が無ければ鍵の名前を返す／values の余分な値は使わない／差し込んだ値の中の `{…}` は、もう一度は
      展開しない（1 回の走査で置き換える）／波括弧の規則は `PLACEHOLDER`（半角小文字で始まり、小文字・数字・_）と同じ
    - 違う（1）: 差し込む値が無いとき、どちらも `{名前}` をそのまま残す。Python は `i18n_value_missing` として知らせる
      （親は記録・登録が無い間と子は標準エラー）。JavaScript の `text()` は、どこにも知らせない（`{名前}` を残すだけ）
    - 違う（2）: 鍵が無いときの知らせの出し先。Python は上の頭の説明のとおり。JavaScript は `onMissing` 経由で、
      画面の開発用の出力（console）にだけ出す（同じ鍵は、芯・画面それぞれで 1 回）
    - 違う（3）: 値を字にする規則。Python は `str(値)`、JavaScript は `String(値)`。真偽（True／true）・無い値
      （None／null）・整数値の小数（2.0／2）は、出る字が違う。いまの呼び出しは、字か整数だけを渡している"""
    cat = active()
    text = cat.texts.get(key)
    if text is None:
        _report("i18n_key_missing", (key,), key=key, language=cat.language)
        return key

    def put(m: re.Match) -> str:
        name = m.group(1)
        if name in values:
            return str(values[name])
        _report("i18n_value_missing", (key, name), key=key, name=name)
        return m.group(0)

    return PLACEHOLDER.sub(put, text)
