"""試験が使う言語の名前を、辞書の置き場に無い名前から選ぶ（M7-dict の 3 回目のレビュー [2][4]）。

なぜ要るか: 試験は「これから足す言語」と「辞書の無い言語」の名前を使う。名前を固定すると、言語を足した人がその名前で辞書を置いたときに、
訳が完全でも試験が落ちる。置き場を見て、無い名前を選べば、どの名前・いくつの辞書を置いても落ちない。
見ていない物: 名前を選んだ後に、別のプロセスが同じ名前の辞書を置く事（試験の間に置き場を書き換える人は居ない前提）。
"""
from __future__ import annotations

from pathlib import Path

DICT_SUFFIX = ".toml"  # 辞書の拡張子（stemcore/i18n.py と同じ。置き場の一覧を読むためだけに使う）


def unused_language_name(directory: Path, first: str, taken: tuple = ()) -> str:
    """`directory` に辞書が無い名前を返す。`first` が空いていれば `first`、塞がっていれば `first` に番号を付けた名前。
    大文字と小文字の違いは同じ名前として扱う（Windows では同じファイルになる）。`taken` は、置き場に無くても避ける名前。
    置き場のファイルは有限なので、必ず終わる。"""
    used = {p.stem.lower() for p in Path(directory).glob(f"*{DICT_SUFFIX}")} | {t.lower() for t in taken}
    if first.lower() not in used:
        return first
    number = 1
    while f"{first}{number}".lower() in used:
        number += 1
    return f"{first}{number}"
