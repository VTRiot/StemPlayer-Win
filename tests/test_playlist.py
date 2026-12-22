"""P2-6b 段 1a: 曲の列（Playlist）の保存の部品（app/playlist.py）の受け入れの試験。受け入れ条件 2〜6・8（と 1）。

約束した口と決まりだけを外から見る。
内部の属性・補助の関数・記録の語の名前には頼らない。ファイルは全部 tmp_path の下（本物の書く根には触らない）。

使う人にとっての要:
 (1) 手で組んだ列が、黙って消えない・順が変わらない
 (2) 列のファイルが壊れていても、例外が外へ出ず、列は空になる（起動と曲を開く事が止まらない）。元のファイルは load では触らない
 (3) 書けなかった時に、中の列とファイルが食い違わない
見ていない物: 画面・配信口・次の曲を決める所（この段の外）／本物の書く根（%LOCALAPPDATA%）／負荷の下の挙動。
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

import pytest

from app import playlist
from app.playlist import PlaylistStore
from stemcore import config

REPO = Path(__file__).resolve().parents[1]
FILE_NAME = "playlist.json"


def key_n(n: int) -> str:
    return format(n, "064x")


def item_n(n: int) -> dict:
    return {"key": key_n(n), "path": f"C:/songs/{n}.mp3", "title": f"曲{n}"}


def store_at(tmp_path: Path, max_items: int = 200, log=None) -> PlaylistStore:
    return PlaylistStore(tmp_path / FILE_NAME, max_items, log)


def loaded(tmp_path: Path, max_items: int = 200) -> PlaylistStore:
    s = store_at(tmp_path, max_items)
    s.load()
    return s


def add_n(store: PlaylistStore, n: int) -> dict:
    it = item_n(n)
    return store.add(it["key"], it["path"], it["title"])


def fill(store: PlaylistStore, ns) -> None:
    for n in ns:
        assert add_n(store, n) == {"ok": True, "reason": None}


def write_file(tmp_path: Path, content) -> Path:
    path = tmp_path / FILE_NAME
    if isinstance(content, bytes):
        path.write_bytes(content)
    elif isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
    return path


def doc(items=None, extra_lists=(), name="", version=1, **extra) -> dict:
    first = {"name": name, "items": [item_n(1)] if items is None else items}
    d = {"version": version, "playlists": [first, *extra_lists]}
    d.update(extra)
    return d


def read_doc(tmp_path: Path) -> dict:
    return json.loads((tmp_path / FILE_NAME).read_text(encoding="utf-8"))


def ng(reason: str) -> dict:
    return {"ok": False, "reason": reason}


OK = {"ok": True, "reason": None}


class RaisingLog:
    def __init__(self):
        self.calls = 0

    def write(self, name, **fields):
        self.calls += 1
        raise RuntimeError("記録が壊れている")


def fail_replace(monkeypatch, exc=OSError("置き換えに失敗（模型）")):
    def boom(*a, **k):
        raise exc

    monkeypatch.setattr(os, "replace", boom)


# ---------------------------------------------------------------- 口の形・ファイルの形

def test_format_version_is_1_and_saved_shape_is_version_1(tmp_path):
    assert playlist.FORMAT_VERSION == 1
    s = loaded(tmp_path)
    fill(s, [1, 2])
    d = read_doc(tmp_path)
    assert d["version"] == 1 and type(d["version"]) is int
    assert isinstance(d["playlists"], list) and len(d["playlists"]) == 1
    assert d["playlists"][0]["name"] == ""
    assert d["playlists"][0]["items"] == [item_n(1), item_n(2)]


def test_items_before_load_is_empty_even_if_file_has_songs(tmp_path):
    write_file(tmp_path, doc())
    s = store_at(tmp_path)
    assert s.items() == []
    s.load()
    assert s.items() == [item_n(1)]


def test_items_returns_a_copy(tmp_path):
    s = loaded(tmp_path)
    fill(s, [1, 2])
    got = s.items()
    got.append({"key": key_n(9), "path": "x", "title": "y"})
    got[0]["title"] = "書き換えた"
    got[1].clear()
    assert s.items() == [item_n(1), item_n(2)]
    assert read_doc(tmp_path)["playlists"][0]["items"] == [item_n(1), item_n(2)]


def test_item_dicts_have_exactly_key_path_title(tmp_path):
    s = loaded(tmp_path)
    fill(s, [1])
    assert set(s.items()[0]) == {"key", "path", "title"}


def test_empty_title_is_allowed(tmp_path):
    s = loaded(tmp_path)
    assert s.add(key_n(1), "C:/a.mp3", "") == OK
    assert s.items() == [{"key": key_n(1), "path": "C:/a.mp3", "title": ""}]


# ---------------------------------------------------------------- 条件 2: 足す・外す・並べ替えが残る

def test_add_appends_to_the_end_in_order_and_survives_reopen(tmp_path):
    s = loaded(tmp_path)
    fill(s, [3, 1, 2])
    want = [item_n(3), item_n(1), item_n(2)]
    assert s.items() == want
    assert loaded(tmp_path).items() == want


def test_remove_survives_reopen_and_keeps_the_rest_in_order(tmp_path):
    s = loaded(tmp_path)
    fill(s, [1, 2, 3, 4])
    assert s.remove(key_n(2)) == OK
    want = [item_n(1), item_n(3), item_n(4)]
    assert s.items() == want
    assert loaded(tmp_path).items() == want


def test_removed_key_can_be_added_again_at_the_end(tmp_path):
    s = loaded(tmp_path)
    fill(s, [1, 2])
    assert s.remove(key_n(1)) == OK
    assert add_n(s, 1) == OK
    assert loaded(tmp_path).items() == [item_n(2), item_n(1)]


@pytest.mark.parametrize("src", range(4))
@pytest.mark.parametrize("dst", range(4))
def test_move_every_position_pair(tmp_path, src, dst):
    s = loaded(tmp_path)
    fill(s, [1, 2, 3, 4])
    order = [1, 2, 3, 4]
    n = order.pop(src)
    order.insert(dst, n)  # to=dst の位置へ動き、ほかの相対の順は保つ
    assert s.move(key_n(src + 1), dst) == OK
    want = [item_n(i) for i in order]
    assert s.items() == want
    assert loaded(tmp_path).items() == want


def test_move_to_same_position_is_ok_and_changes_nothing(tmp_path):
    s = loaded(tmp_path)
    fill(s, [1, 2, 3])
    assert s.move(key_n(2), 1) == OK
    assert s.items() == [item_n(1), item_n(2), item_n(3)]
    assert loaded(tmp_path).items() == [item_n(1), item_n(2), item_n(3)]


def test_operations_after_reopen_continue_from_saved_state(tmp_path):
    fill(loaded(tmp_path), [1, 2, 3])
    s2 = loaded(tmp_path)
    assert s2.move(key_n(3), 0) == OK
    assert add_n(s2, 4) == OK
    assert loaded(tmp_path).items() == [item_n(3), item_n(1), item_n(2), item_n(4)]


def test_japanese_title_is_written_as_is_not_escaped(tmp_path):
    s = loaded(tmp_path)
    assert s.add(key_n(1), "C:/音楽/作り物の朝の歌.mp3", "作り物の朝の歌") == OK
    raw = (tmp_path / FILE_NAME).read_bytes()
    assert "作り物の朝の歌".encode("utf-8") in raw
    assert b"\\u" not in raw
    assert loaded(tmp_path).items()[0]["title"] == "作り物の朝の歌"


def test_folder_is_made_when_missing(tmp_path):
    p = tmp_path / "a" / "b" / FILE_NAME
    s = PlaylistStore(p, 200)
    s.load()
    assert add_n(s, 1) == OK
    assert p.exists()


def test_broken_file_is_replaced_by_the_next_change(tmp_path):
    write_file(tmp_path, "壊れた中身")
    s = loaded(tmp_path)
    assert s.items() == []
    assert add_n(s, 1) == OK
    assert loaded(tmp_path).items() == [item_n(1)]
    assert "壊れた" not in (tmp_path / FILE_NAME).read_text(encoding="utf-8")


# ---------------------------------------------------------------- 条件 3: 壊れたファイルでも例外が出ず、列が空

WHOLE_BROKEN = [
    ("無い", None),
    ("空", b""),
    ("空白だけ", "   \n"),
    ("途中まで", '{"version":1,"playlists":[{"name":"","items":[{"key":"'),
    ("頭だけ", "{"),
    ("JSON でない", "これは JSON ではない"),
    ("バイナリのゴミ", b"\xff\xfe\x00\x01\x80\x81"),
    ("辞書でない（配列）", "[1,2,3]"),
    ("辞書でない（文字列）", '"abc"'),
    ("辞書でない（数）", "42"),
    ("辞書でない（null）", "null"),
    ("版が無い", {"playlists": [{"name": "", "items": [item_n(1)]}]}),
    ("版 0", doc(version=0)),
    ("版 2", doc(version=2)),
    ("版が文字列", doc(version="1")),
    ("版が真偽 true", doc(version=True)),
    ("版が小数 1.5", doc(version=1.5)),
    ("版が null", doc(version=None)),
    ("playlists が無い", {"version": 1}),
    ("playlists が辞書", {"version": 1, "playlists": {"name": "", "items": [item_n(1)]}}),
    ("playlists が文字列", {"version": 1, "playlists": "abc"}),
    ("playlists が null", {"version": 1, "playlists": None}),
    ("playlists が空", {"version": 1, "playlists": []}),
    ("playlists[0] が数", {"version": 1, "playlists": [5]}),
    ("playlists[0] が null", {"version": 1, "playlists": [None]}),
    ("playlists[0] が配列", {"version": 1, "playlists": [[item_n(1)]]}),
    ("playlists[0] が文字列", {"version": 1, "playlists": ["x"]}),
    ("items が無い", {"version": 1, "playlists": [{"name": ""}]}),
    ("items が辞書", {"version": 1, "playlists": [{"name": "", "items": {"a": item_n(1)}}]}),
    ("items が文字列", {"version": 1, "playlists": [{"name": "", "items": "abc"}]}),
    ("items が null", {"version": 1, "playlists": [{"name": "", "items": None}]}),
]


@pytest.mark.parametrize("name,content", WHOLE_BROKEN, ids=[c[0] for c in WHOLE_BROKEN])
def test_whole_file_broken_gives_empty_list_and_leaves_the_file_alone(tmp_path, name, content):
    path = tmp_path / FILE_NAME
    if content is not None:
        write_file(tmp_path, content)
    before = path.read_bytes() if path.exists() else None
    s = store_at(tmp_path)
    s.load()  # 例外が外へ出ない
    assert s.items() == []
    s.load()  # 2 回目も同じ
    assert s.items() == []
    after = path.read_bytes() if path.exists() else None
    assert after == before  # load では書き換えない・消さない・作らない


def test_directory_in_place_of_file_gives_empty_list(tmp_path):
    (tmp_path / FILE_NAME).mkdir()
    s = store_at(tmp_path)
    s.load()
    assert s.items() == []


def test_from_config_with_broken_file_does_not_raise(tmp_path):
    write_file(tmp_path, "壊れた")
    s = PlaylistStore.from_config(root=tmp_path)
    assert s.items() == []
    assert (tmp_path / config.load()["app"]["playlist_file"]).read_text(encoding="utf-8") == "壊れた"


# 項目ごとの検査: 外れた項目だけ捨て、残りは使う
def _it(**kw) -> dict:
    base = item_n(7)
    base.update(kw)
    return base


def _without(field: str) -> dict:
    d = item_n(7)
    del d[field]
    return d


BAD_ITEMS = [
    ("辞書でない（文字列）", "x"),
    ("辞書でない（null）", None),
    ("辞書でない（配列）", [item_n(7)]),
    ("辞書でない（数）", 7),
    ("key が無い", _without("key")),
    ("path が無い", _without("path")),
    ("title が無い", _without("title")),
    ("key が大文字", _it(key="A" * 64)),
    ("key が 63 桁", _it(key="a" * 63)),
    ("key が 65 桁", _it(key="a" * 65)),
    ("key が 16 進でない", _it(key="g" * 64)),
    ("key が空", _it(key="")),
    ("key が数", _it(key=7)),
    ("key が null", _it(key=None)),
    ("key の前後に空白", _it(key=" " + "a" * 63)),
    ("path が空", _it(path="")),
    ("path が数", _it(path=5)),
    ("path が null", _it(path=None)),
    ("title が数", _it(title=5)),
    ("title が null", _it(title=None)),
    ("title が配列", _it(title=["a"])),
]


@pytest.mark.parametrize("name,bad", BAD_ITEMS, ids=[c[0] for c in BAD_ITEMS])
def test_bad_item_is_dropped_but_the_rest_is_used(tmp_path, name, bad):
    write_file(tmp_path, doc(items=[item_n(1), bad, item_n(2)]))
    s = loaded(tmp_path)
    assert s.items() == [item_n(1), item_n(2)]


def test_all_items_bad_gives_empty_list(tmp_path):
    write_file(tmp_path, doc(items=["x", None, _it(path="")]))
    assert loaded(tmp_path).items() == []


def test_item_with_empty_title_is_kept(tmp_path):
    write_file(tmp_path, doc(items=[_it(title="")]))
    assert loaded(tmp_path).items() == [_it(title="")]


def test_unknown_keys_in_item_are_skipped_and_not_written_back(tmp_path):
    odd = {**item_n(1), "extra": "余計", "note": {"a": 1}}
    write_file(tmp_path, doc(items=[odd]))
    s = loaded(tmp_path)
    assert s.items() == [item_n(1)]
    assert add_n(s, 2) == OK
    written = read_doc(tmp_path)["playlists"][0]["items"]
    assert written == [item_n(1), item_n(2)]


def test_duplicate_key_in_file_keeps_the_first_only(tmp_path):
    first = {**item_n(1), "title": "先"}
    second = {**item_n(1), "title": "後"}
    write_file(tmp_path, doc(items=[first, item_n(2), second]))
    assert loaded(tmp_path).items() == [first, item_n(2)]


def test_file_longer_than_max_uses_the_front_part_only(tmp_path):
    write_file(tmp_path, doc(items=[item_n(i) for i in range(1, 6)]))
    s = loaded(tmp_path, max_items=3)
    assert s.items() == [item_n(1), item_n(2), item_n(3)]


def test_file_exactly_at_max_is_fully_used(tmp_path):
    write_file(tmp_path, doc(items=[item_n(i) for i in range(1, 4)]))
    assert loaded(tmp_path, max_items=3).items() == [item_n(1), item_n(2), item_n(3)]


# ---------------------------------------------------------------- 条件 6: 2 つ目以降・name が残る

def test_later_playlists_survive_load_and_every_kind_of_change(tmp_path):
    rest = [{"name": "二つ目", "items": [item_n(5)], "color": "red"}, "辞書でない", 5, None, [1, 2], {"x": {"y": [1]}}]
    write_file(tmp_path, doc(items=[item_n(1), item_n(2)], extra_lists=rest, name="練習用"))
    s = loaded(tmp_path)
    assert s.items() == [item_n(1), item_n(2)]

    assert add_n(s, 3) == OK
    d = read_doc(tmp_path)
    assert d["playlists"][1:] == rest and d["playlists"][0]["name"] == "練習用"

    assert s.move(key_n(3), 0) == OK
    d = read_doc(tmp_path)
    assert d["playlists"][1:] == rest and d["playlists"][0]["name"] == "練習用"

    assert s.remove(key_n(1)) == OK
    d = read_doc(tmp_path)
    assert d["playlists"][1:] == rest and d["playlists"][0]["name"] == "練習用"
    assert d["playlists"][0]["items"] == [item_n(3), item_n(2)]

    # 作り直しても同じ
    s2 = loaded(tmp_path)
    assert s2.items() == [item_n(3), item_n(2)]
    assert add_n(s2, 4) == OK
    d = read_doc(tmp_path)
    assert d["playlists"][1:] == rest and d["playlists"][0]["name"] == "練習用"


def test_name_that_is_not_a_string_is_written_as_empty(tmp_path):
    for bad in (5, None, ["a"], {"a": 1}, True):
        write_file(tmp_path, doc(items=[item_n(1)], name=bad))
        s = loaded(tmp_path)
        assert add_n(s, 2) == OK
        assert read_doc(tmp_path)["playlists"][0]["name"] == "", bad
        (tmp_path / FILE_NAME).unlink()


def test_empty_name_stays_empty(tmp_path):
    write_file(tmp_path, doc(name=""))
    s = loaded(tmp_path)
    assert add_n(s, 2) == OK
    assert read_doc(tmp_path)["playlists"][0]["name"] == ""


# ---------------------------------------------------------------- 条件 5: 理由の名前・検査の順・同じ曲は 2 回入らない・上限

BAD_KEYS = [
    ("大文字", "A" * 64),
    ("63 桁", "a" * 63),
    ("65 桁", "a" * 65),
    ("16 進でない", "z" * 64),
    ("空", ""),
    ("数", 5),
    ("null", None),
    ("バイト列", b"a" * 64),
]


@pytest.mark.parametrize("name,k", BAD_KEYS, ids=[c[0] for c in BAD_KEYS])
def test_add_bad_key(tmp_path, name, k):
    s = loaded(tmp_path)
    fill(s, [1])
    before = (tmp_path / FILE_NAME).read_bytes()
    assert s.add(k, "C:/a.mp3", "題") == ng("bad_key")
    assert s.items() == [item_n(1)]
    assert (tmp_path / FILE_NAME).read_bytes() == before


@pytest.mark.parametrize("name,k", BAD_KEYS, ids=[c[0] for c in BAD_KEYS])
def test_remove_and_move_bad_key(tmp_path, name, k):
    s = loaded(tmp_path)
    fill(s, [1, 2])
    before = (tmp_path / FILE_NAME).read_bytes()
    assert s.remove(k) == ng("bad_key")
    assert s.move(k, 0) == ng("bad_key")
    assert s.items() == [item_n(1), item_n(2)]
    assert (tmp_path / FILE_NAME).read_bytes() == before


BAD_ITEM_ARGS = [
    ("path が空", "", "題"),
    ("path が数", 5, "題"),
    ("path が null", None, "題"),
    ("title が数", "C:/a.mp3", 5),
    ("title が null", "C:/a.mp3", None),
    ("title が配列", "C:/a.mp3", ["x"]),
]


@pytest.mark.parametrize("name,path,title", BAD_ITEM_ARGS, ids=[c[0] for c in BAD_ITEM_ARGS])
def test_add_bad_item(tmp_path, name, path, title):
    s = loaded(tmp_path)
    fill(s, [1])
    before = (tmp_path / FILE_NAME).read_bytes()
    assert s.add(key_n(2), path, title) == ng("bad_item")
    assert s.items() == [item_n(1)]
    assert (tmp_path / FILE_NAME).read_bytes() == before


def test_add_duplicate_key_is_refused_and_list_is_unchanged(tmp_path):
    s = loaded(tmp_path)
    fill(s, [1, 2])
    before = (tmp_path / FILE_NAME).read_bytes()
    assert s.add(key_n(1), "C:/other.mp3", "別の題") == ng("duplicate")
    assert s.items() == [item_n(1), item_n(2)]
    assert (tmp_path / FILE_NAME).read_bytes() == before
    assert loaded(tmp_path).items() == [item_n(1), item_n(2)]


def test_add_when_full_is_refused_and_nothing_is_dropped(tmp_path):
    s = loaded(tmp_path, max_items=3)
    fill(s, [1, 2, 3])
    before = (tmp_path / FILE_NAME).read_bytes()
    assert add_n(s, 4) == ng("full")
    assert s.items() == [item_n(1), item_n(2), item_n(3)]  # 古い物を落として入れない
    assert (tmp_path / FILE_NAME).read_bytes() == before
    assert loaded(tmp_path, max_items=3).items() == [item_n(1), item_n(2), item_n(3)]


def test_one_below_max_is_accepted_and_removing_makes_room(tmp_path):
    s = loaded(tmp_path, max_items=3)
    fill(s, [1, 2])
    assert add_n(s, 3) == OK
    assert add_n(s, 4) == ng("full")
    assert s.remove(key_n(1)) == OK
    assert add_n(s, 4) == OK
    assert s.items() == [item_n(2), item_n(3), item_n(4)]


def test_check_order_bad_key_first(tmp_path):
    s = loaded(tmp_path, max_items=1)
    fill(s, [1])  # 満杯
    # 鍵が不正・path も不正・満杯: 先に bad_key
    assert s.add("A" * 64, "", 5) == ng("bad_key")


def test_check_order_bad_item_before_duplicate_and_full(tmp_path):
    s = loaded(tmp_path, max_items=1)
    fill(s, [1])  # 満杯・鍵 1 は在る
    assert s.add(key_n(1), "", "題") == ng("bad_item")  # 重複でもあるが先に bad_item
    assert s.add(key_n(2), "", "題") == ng("bad_item")  # 満杯でもあるが先に bad_item


def test_check_order_duplicate_before_full(tmp_path):
    s = loaded(tmp_path, max_items=1)
    fill(s, [1])  # 満杯
    assert s.add(key_n(1), "C:/a.mp3", "題") == ng("duplicate")
    assert s.add(key_n(2), "C:/a.mp3", "題") == ng("full")


def test_remove_and_move_not_found(tmp_path):
    s = loaded(tmp_path)
    fill(s, [1, 2])
    before = (tmp_path / FILE_NAME).read_bytes()
    assert s.remove(key_n(9)) == ng("not_found")
    assert s.move(key_n(9), 0) == ng("not_found")
    assert s.items() == [item_n(1), item_n(2)]
    assert (tmp_path / FILE_NAME).read_bytes() == before


def test_remove_from_empty_list_is_not_found(tmp_path):
    s = loaded(tmp_path)
    assert s.remove(key_n(1)) == ng("not_found")
    assert s.move(key_n(1), 0) == ng("not_found")


BAD_TO = [
    ("負", -1),
    ("長さと同じ", 3),
    ("長さより大きい", 99),
    ("真偽 true", True),
    ("真偽 false", False),
    ("小数", 1.0),
    ("小数 1.5", 1.5),
    ("文字列", "0"),
    ("null", None),
]


@pytest.mark.parametrize("name,to", BAD_TO, ids=[c[0] for c in BAD_TO])
def test_move_out_of_range(tmp_path, name, to):
    s = loaded(tmp_path)
    fill(s, [1, 2, 3])
    before = (tmp_path / FILE_NAME).read_bytes()
    assert s.move(key_n(2), to) == ng("out_of_range")
    assert s.items() == [item_n(1), item_n(2), item_n(3)]
    assert (tmp_path / FILE_NAME).read_bytes() == before


def test_move_last_valid_position_is_accepted(tmp_path):
    s = loaded(tmp_path)
    fill(s, [1, 2, 3])
    assert s.move(key_n(1), 2) == OK
    assert s.items() == [item_n(2), item_n(3), item_n(1)]


def test_results_are_always_exactly_ok_and_reason(tmp_path):
    s = loaded(tmp_path)
    for r in (add_n(s, 1), add_n(s, 1), s.remove(key_n(9)), s.move(key_n(1), 0), s.move(key_n(1), 5), s.remove(key_n(1))):
        assert set(r) == {"ok", "reason"}
        assert isinstance(r["ok"], bool)
        assert (r["reason"] is None) == r["ok"]


# ---------------------------------------------------------------- 条件 4: 書く途中で失敗しても、前のファイルと中の列が残る

@pytest.mark.parametrize("exc", [OSError("失敗"), PermissionError("使用中")], ids=["OSError", "PermissionError"])
def test_add_write_failure_rolls_back_list_and_keeps_file(tmp_path, monkeypatch, exc):
    s = loaded(tmp_path)
    fill(s, [1, 2])
    before = (tmp_path / FILE_NAME).read_bytes()
    fail_replace(monkeypatch, exc)
    assert add_n(s, 3) == ng("write_failed")
    assert s.items() == [item_n(1), item_n(2)]
    assert (tmp_path / FILE_NAME).read_bytes() == before
    monkeypatch.undo()
    assert loaded(tmp_path).items() == s.items()


def test_remove_write_failure_rolls_back_list_and_keeps_file(tmp_path, monkeypatch):
    s = loaded(tmp_path)
    fill(s, [1, 2, 3])
    before = (tmp_path / FILE_NAME).read_bytes()
    fail_replace(monkeypatch)
    assert s.remove(key_n(2)) == ng("write_failed")
    assert s.items() == [item_n(1), item_n(2), item_n(3)]
    assert (tmp_path / FILE_NAME).read_bytes() == before
    monkeypatch.undo()
    assert loaded(tmp_path).items() == s.items()


def test_move_write_failure_rolls_back_list_and_keeps_file(tmp_path, monkeypatch):
    s = loaded(tmp_path)
    fill(s, [1, 2, 3])
    before = (tmp_path / FILE_NAME).read_bytes()
    fail_replace(monkeypatch)
    assert s.move(key_n(3), 0) == ng("write_failed")
    assert s.items() == [item_n(1), item_n(2), item_n(3)]
    assert (tmp_path / FILE_NAME).read_bytes() == before
    monkeypatch.undo()
    assert loaded(tmp_path).items() == s.items()


def test_first_write_failure_leaves_no_file_and_empty_list(tmp_path, monkeypatch):
    s = loaded(tmp_path)
    fail_replace(monkeypatch)
    assert add_n(s, 1) == ng("write_failed")
    assert s.items() == []
    assert not (tmp_path / FILE_NAME).exists()


def test_write_failure_keeps_later_playlists_in_the_file(tmp_path, monkeypatch):
    rest = [{"name": "二つ目", "items": []}, "x"]
    write_file(tmp_path, doc(items=[item_n(1)], extra_lists=rest, name="練習用"))
    s = loaded(tmp_path)
    before = (tmp_path / FILE_NAME).read_bytes()
    fail_replace(monkeypatch)
    assert add_n(s, 2) == ng("write_failed")
    assert (tmp_path / FILE_NAME).read_bytes() == before
    monkeypatch.undo()
    assert add_n(s, 2) == OK  # 失敗の後も、次の操作は普通に通る
    d = read_doc(tmp_path)
    assert d["playlists"][1:] == rest and d["playlists"][0]["name"] == "練習用"
    assert d["playlists"][0]["items"] == [item_n(1), item_n(2)]


def test_after_a_failure_the_next_change_works_and_state_is_consistent(tmp_path, monkeypatch):
    s = loaded(tmp_path)
    fill(s, [1])
    fail_replace(monkeypatch)
    assert add_n(s, 2) == ng("write_failed")
    assert s.remove(key_n(1)) == ng("write_failed")
    monkeypatch.undo()
    assert add_n(s, 2) == OK  # 失敗した 2 が、中に半端に残っていない（duplicate にならない）
    assert s.remove(key_n(1)) == OK  # 失敗した外しが、中に半端に残っていない（not_found にならない）
    assert s.items() == [item_n(2)]
    assert loaded(tmp_path).items() == [item_n(2)]


def test_write_failure_with_full_list_does_not_change_fullness(tmp_path, monkeypatch):
    s = loaded(tmp_path, max_items=2)
    fill(s, [1, 2])
    fail_replace(monkeypatch)
    assert s.remove(key_n(1)) == ng("write_failed")
    monkeypatch.undo()
    assert add_n(s, 3) == ng("full")  # 外しが戻っているので、まだ満杯


# ---------------------------------------------------------------- 書き方: 一時ファイル → os.replace

def test_write_goes_through_tmp_file_then_os_replace(tmp_path, monkeypatch):
    real = os.replace
    calls: list = []

    def spy(src, dst, *a, **k):
        calls.append((Path(os.fspath(src)), Path(os.fspath(dst))))
        return real(src, dst, *a, **k)

    s = loaded(tmp_path)
    monkeypatch.setattr(os, "replace", spy)
    assert add_n(s, 1) == OK
    assert len(calls) >= 1
    src, dst = calls[-1]
    assert dst == tmp_path / FILE_NAME
    assert src.parent == tmp_path
    assert src.name == f"{FILE_NAME}.{os.getpid()}.tmp"


def test_no_stray_files_remain_after_successful_changes(tmp_path):
    s = loaded(tmp_path)
    fill(s, [1, 2, 3])
    assert s.move(key_n(3), 0) == OK
    assert s.remove(key_n(2)) == OK
    assert sorted(p.name for p in tmp_path.iterdir()) == [FILE_NAME]


def test_a_stale_tmp_file_of_someone_else_does_not_break_writing(tmp_path):
    (tmp_path / f"{FILE_NAME}.{os.getpid()}.tmp").write_text("古い書きかけ" * 50, encoding="utf-8")
    s = loaded(tmp_path)
    assert add_n(s, 1) == OK
    assert loaded(tmp_path).items() == [item_n(1)]


# ---------------------------------------------------------------- 記録（log）が壊れても止まらない

def test_log_none_is_fine_and_raising_log_does_not_stop_anything(tmp_path, monkeypatch):
    log = RaisingLog()
    s = store_at(tmp_path, 3, log)
    s.load()
    fill(s, [1, 2])
    assert s.move(key_n(2), 0) == OK
    assert s.remove(key_n(1)) == OK
    assert add_n(s, 2) == ng("duplicate")
    assert s.items() == [item_n(2)]
    fail_replace(monkeypatch)
    assert add_n(s, 3) == ng("write_failed")
    monkeypatch.undo()
    assert loaded(tmp_path, 3).items() == [item_n(2)]


def test_raising_log_does_not_stop_loading_a_broken_file(tmp_path):
    write_file(tmp_path, "壊れた")
    s = PlaylistStore(tmp_path / FILE_NAME, 5, RaisingLog())
    s.load()
    assert s.items() == []


# ---------------------------------------------------------------- 同時に呼ばれても壊れない（小さい数）

def test_concurrent_adds_from_several_threads_are_all_kept(tmp_path):
    s = loaded(tmp_path)
    workers, per = 4, 10
    results: list = []
    errors: list = []

    def work(w: int) -> None:
        try:
            for i in range(per):
                results.append(add_n(s, w * 100 + i + 1))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=work, args=(w,)) for w in range(workers)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=60)
    assert not errors
    assert all(not t.is_alive() for t in ts)
    assert results == [OK] * (workers * per)
    want_keys = {key_n(w * 100 + i + 1) for w in range(workers) for i in range(per)}
    assert {it["key"] for it in s.items()} == want_keys and len(s.items()) == workers * per
    # ファイルは壊れておらず、中と同じ並び
    assert loaded(tmp_path).items() == s.items()
    assert sorted(p.name for p in tmp_path.iterdir()) == [FILE_NAME]


def test_concurrent_mixed_changes_keep_file_and_list_in_step(tmp_path):
    s = loaded(tmp_path)
    fill(s, range(1, 11))
    errors: list = []

    def adder() -> None:
        try:
            for n in range(101, 111):
                add_n(s, n)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    def mover() -> None:
        try:
            for n in range(1, 11):
                s.move(key_n(n), 0)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    def remover() -> None:
        try:
            for n in range(1, 6):
                s.remove(key_n(n))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=f) for f in (adder, mover, remover)]
    for t in ts:
        t.start()
    for t in ts:
        t.join(timeout=60)
    assert not errors
    keys = [it["key"] for it in s.items()]
    assert len(keys) == len(set(keys))
    assert set(keys) >= {key_n(n) for n in range(101, 111)}
    assert loaded(tmp_path).items() == s.items()


# ---------------------------------------------------------------- from_config と設定（条件 8）

def test_from_config_reads_the_file_under_the_given_root(tmp_path):
    app = config.load()["app"]
    (tmp_path / app["playlist_file"]).write_text(json.dumps(doc(items=[item_n(1), item_n(2)]), ensure_ascii=False), encoding="utf-8")
    s = PlaylistStore.from_config(root=tmp_path)
    assert s.items() == [item_n(1), item_n(2)]  # load まで済ませて返る
    assert add_n(s, 3) == OK
    assert read_doc_at(tmp_path / app["playlist_file"])["playlists"][0]["items"] == [item_n(1), item_n(2), item_n(3)]
    assert sorted(p.name for p in tmp_path.iterdir()) == [app["playlist_file"]]


def read_doc_at(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_from_config_uses_configured_max_items(tmp_path):
    app = config.load()["app"]
    n = app["playlist_max_items"]
    assert isinstance(n, int) and n >= 1
    s = PlaylistStore.from_config(root=tmp_path)
    # 上限そのものまで入り、次で断る（古い物を落とさない）。上限の数だけの書き込みなので小さい
    for i in range(1, n + 1):
        assert s.add(key_n(i), f"C:/s/{i}.mp3", f"曲{i}") == OK
    assert s.add(key_n(n + 1), "C:/s/x.mp3", "x") == ng("full")
    assert len(s.items()) == n and s.items()[0]["key"] == key_n(1)


def test_from_config_default_root_is_data_root(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    s = PlaylistStore.from_config()
    assert add_n(s, 1) == OK
    assert (tmp_path / config.load()["app"]["playlist_file"]).exists()
    assert PlaylistStore.from_config().items() == [item_n(1)]


def test_from_config_accepts_log(tmp_path):
    s = PlaylistStore.from_config(log=RaisingLog(), root=tmp_path)
    assert add_n(s, 1) == OK


def test_numbers_are_in_config_with_labels():
    """条件 8: 新しい数字は設定に在り、札（【根拠】か【仮置き】）が行のコメントに付く。"""
    app = config.load()["app"]
    assert app["playlist_file"] == "playlist.json" and app["playlist_max_items"] == 200
    lines = (REPO / "config" / "default.toml").read_text(encoding="utf-8").splitlines()
    for key in ("playlist_file", "playlist_max_items"):
        line = next(ln for ln in lines if ln.startswith(key + " ") or ln.startswith(key + "="))
        assert "【根拠】" in line or "【仮置き】" in line, key
    max_line = next(ln for ln in lines if ln.startswith("playlist_max_items"))
    assert "【仮置き】" in max_line and "見直しの合図" in max_line
