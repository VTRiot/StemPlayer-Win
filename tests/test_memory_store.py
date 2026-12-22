"""P2-5 段 A: 音量・ミュート・位置の覚え（app/memory.py）の試験。受け入れ条件 5・6・9・11・13（Python 側）。

本物の %LOCALAPPDATA%\\StemPlayer には書かない。ファイルは全部 tmp_path の下。
"""
from __future__ import annotations

import json
import re
import threading
from pathlib import Path

import pytest

from app import memory
from app.memory import MemoryStore
from stemcore import config

REPO = Path(__file__).resolve().parents[1]

KEY = format(1, "064x")
KEY2 = format(2, "064x")
GOOD_SONG = {
    "gains": {"vocals": 0.5, "drums": 1.0, "bass": 0.0, "other": 0.25},
    "muted": {"vocals": True, "drums": False, "bass": False, "other": True},
    "position_frame": 123456,
}
GOOD_PREFS = {"master": 1.5, "repeat": True}


def key_n(n: int) -> str:
    return format(n, "064x")


def store_at(tmp_path: Path, max_songs: int = 200, log=None) -> MemoryStore:
    return MemoryStore(tmp_path / "memory.json", max_songs, log)


def write_file(tmp_path: Path, content) -> Path:
    path = tmp_path / "memory.json"
    if isinstance(content, bytes):
        path.write_bytes(content)
    elif isinstance(content, str):
        path.write_text(content, encoding="utf-8")
    else:
        path.write_text(json.dumps(content), encoding="utf-8")
    return path


def doc(prefs=None, songs=None, version=1, seq=5, **extra) -> dict:
    d = {"version": version, "prefs": GOOD_PREFS if prefs is None else prefs,
         "songs": {KEY: {**GOOD_SONG, "seq": 3}} if songs is None else songs, "seq": seq}
    d.update(extra)
    return d


EMPTY = {"prefs": {}, "song": None}


# ---- 受け入れ条件 5: ファイル全体の壊れ・欠けの表（組・期待「保存なし」） -----------------

WHOLE_FILE_CASES = [
    ("無い", None),
    ("空", b""),
    ("空白だけ", "   \n"),
    ("途中まで", '{"version":1,"prefs":{"master":1.0},"songs":{"' + KEY),
    ("途中まで（頭だけ）", "{"),
    ("JSON でない", "これは JSON ではない"),
    ("バイナリのゴミ", b"\xff\xfe\x00\x01\x80\x81"),
    ("辞書でない（配列）", "[1,2,3]"),
    ("辞書でない（文字列）", '"abc"'),
    ("辞書でない（数）", "42"),
    ("辞書でない（null）", "null"),
    ("版が無い", {"prefs": GOOD_PREFS, "songs": {}}),
    ("古い版 0", doc(version=0)),
    ("新しい版 2", doc(version=2)),
    ("版が文字列", doc(version="1")),
    ("版が真偽値 true（1 と等しく見える）", doc(version=True)),
    ("版が小数 1.5", doc(version=1.5)),
    ("版が null", doc(version=None)),
]


@pytest.mark.parametrize("name,content", WHOLE_FILE_CASES, ids=[c[0] for c in WHOLE_FILE_CASES])
def test_whole_file_broken_is_empty_memory(tmp_path, name, content):
    if content is not None:
        write_file(tmp_path, content)
    store = store_at(tmp_path)  # 例外が外へ出ない
    assert store.snapshot(KEY) == EMPTY
    store.load()
    assert store.snapshot(KEY) == EMPTY


def test_whole_file_broken_is_replaced_by_next_save(tmp_path):
    write_file(tmp_path, "壊れた中身")
    store = store_at(tmp_path)
    assert store.save(KEY, GOOD_SONG, GOOD_PREFS) is True
    again = store_at(tmp_path)
    assert again.snapshot(KEY)["song"]["position_frame"] == 123456
    assert "壊れた" not in (tmp_path / "memory.json").read_text(encoding="utf-8")


def test_directory_in_place_of_file_is_empty_memory(tmp_path):
    (tmp_path / "memory.json").mkdir()
    assert store_at(tmp_path).snapshot(KEY) == EMPTY


def test_bom_file_is_still_read(tmp_path):
    (tmp_path / "memory.json").write_bytes(b"\xef\xbb\xbf" + json.dumps(doc()).encode("utf-8"))
    assert store_at(tmp_path).snapshot(KEY)["song"]["position_frame"] == 123456


def test_valid_file_is_read_fully(tmp_path):
    write_file(tmp_path, doc())
    snap = store_at(tmp_path).snapshot(KEY)
    assert snap["prefs"] == {"master": 1.5, "repeat": True}
    assert snap["song"] == {**GOOD_SONG, "seq": 3}


# ---- 受け入れ条件 5: 部分の壊れ（その項目・その曲だけ捨てる） ---------------------------

def test_prefs_and_songs_not_dict_dropped_only_that_part(tmp_path):
    write_file(tmp_path, doc(prefs=[1, 2]))
    snap = store_at(tmp_path).snapshot(KEY)
    assert snap["prefs"] == {} and snap["song"] is not None
    write_file(tmp_path, doc(songs=[1, 2]))
    snap = store_at(tmp_path).snapshot(KEY)
    assert snap["prefs"] == GOOD_PREFS and snap["song"] is None
    write_file(tmp_path, doc(prefs="x", songs="y"))
    assert store_at(tmp_path).snapshot(KEY) == EMPTY


PREFS_ITEM_CASES = [
    ("master 範囲の外 上", {"master": 2.5, "repeat": True}, {"repeat": True}),
    ("master 範囲の外 下", {"master": -0.1, "repeat": False}, {"repeat": False}),
    ("master 文字列", {"master": "1.0", "repeat": True}, {"repeat": True}),
    ("master 真偽値（数として受けない）", {"master": True, "repeat": True}, {"repeat": True}),
    ("master null", {"master": None, "repeat": True}, {"repeat": True}),
    ("master 配列", {"master": [1], "repeat": True}, {"repeat": True}),
    ("master NaN", '{"master": NaN, "repeat": true}', {"repeat": True}),
    ("master Infinity", '{"master": Infinity, "repeat": true}', {"repeat": True}),
    ("master 巨大な整数", '{"master": 1' + "0" * 400 + ', "repeat": true}', {"repeat": True}),
    ("master 下端 0", {"master": 0, "repeat": True}, {"master": 0.0, "repeat": True}),
    ("master 上端 2", {"master": 2, "repeat": True}, {"master": 2.0, "repeat": True}),
    ("repeat 数 1（真偽値でない）", {"master": 1.0, "repeat": 1}, {"master": 1.0}),
    ("repeat 文字列", {"master": 1.0, "repeat": "true"}, {"master": 1.0}),
    ("repeat null", {"master": 1.0, "repeat": None}, {"master": 1.0}),
    ("知らない項目は読み捨て", {"master": 1.0, "repeat": False, "volume_boost": 9}, {"master": 1.0, "repeat": False}),
]


@pytest.mark.parametrize("name,prefs,expected", PREFS_ITEM_CASES, ids=[c[0] for c in PREFS_ITEM_CASES])
def test_prefs_item_out_of_range_or_wrong_type_dropped_per_item(tmp_path, name, prefs, expected):
    if isinstance(prefs, str):
        text = '{"version":1,"prefs":' + prefs + ',"songs":{},"seq":1}'
        write_file(tmp_path, text)
    else:
        write_file(tmp_path, doc(prefs=prefs, songs={}))
    assert store_at(tmp_path).snapshot(KEY)["prefs"] == expected


def _song_with(**fields) -> dict:
    return {**GOOD_SONG, "seq": 4, **fields}


SONG_ITEM_CASES = [
    # (名前, 曲の記録, 期待: その曲で残る項目の一部)
    ("gains 範囲の外（上）", _song_with(gains={"vocals": 1.5, "drums": 0.5, "bass": 0.5, "other": 0.5}),
     {"gains": {"drums": 0.5, "bass": 0.5, "other": 0.5}}),
    ("gains 範囲の外（下）", _song_with(gains={"vocals": -0.01, "drums": 0.5, "bass": 0.5, "other": 0.5}),
     {"gains": {"drums": 0.5, "bass": 0.5, "other": 0.5}}),
    ("gains 真偽値（数として受けない）", _song_with(gains={"vocals": True, "drums": False, "bass": 0.5, "other": 0.5}),
     {"gains": {"bass": 0.5, "other": 0.5}}),
    ("gains 文字列・null", _song_with(gains={"vocals": "1", "drums": None, "bass": 0.5, "other": 0.5}),
     {"gains": {"bass": 0.5, "other": 0.5}}),
    ("gains 辞書でない", _song_with(gains=[1, 1, 1, 1]), {"gains": None}),
    ("gains 知らないパート", _song_with(gains={"vocals": 0.5, "guitar": 0.5}), {"gains": {"vocals": 0.5}}),
    ("gains 端 0 と 1", _song_with(gains={"vocals": 0, "drums": 1, "bass": 0.5, "other": 0.5}),
     {"gains": {"vocals": 0.0, "drums": 1.0, "bass": 0.5, "other": 0.5}}),
    ("muted 数 0/1（真偽値でない）", _song_with(muted={"vocals": 1, "drums": 0, "bass": True, "other": False}),
     {"muted": {"bass": True, "other": False}}),
    ("muted 文字列・null", _song_with(muted={"vocals": "true", "drums": None, "bass": False, "other": True}),
     {"muted": {"bass": False, "other": True}}),
    ("muted 辞書でない", _song_with(muted="all"), {"muted": None}),
    ("position 負", _song_with(position_frame=-1), {"position_frame": None}),
    ("position 小数", _song_with(position_frame=1.5), {"position_frame": None}),
    ("position 真偽値", _song_with(position_frame=True), {"position_frame": None}),
    ("position 文字列", _song_with(position_frame="100"), {"position_frame": None}),
    ("position null", _song_with(position_frame=None), {"position_frame": None}),
    ("position 0 は有効", _song_with(position_frame=0), {"position_frame": 0}),
    ("知らない項目は読み捨て", _song_with(zoom=3), {}),
]


@pytest.mark.parametrize("name,song,overrides", SONG_ITEM_CASES, ids=[c[0] for c in SONG_ITEM_CASES])
def test_song_item_bad_values_dropped_per_item_rest_kept(tmp_path, name, song, overrides):
    """期待 = 正常な基準の記録に overrides を重ねた物（None は「捨てられて無い」）。残りの項目は変わらない事まで見る。"""
    write_file(tmp_path, doc(songs={KEY: song}))
    got = store_at(tmp_path).snapshot(KEY)["song"]
    assert got is not None
    base = {**GOOD_SONG, "seq": 4}
    expected = {k: v for k, v in {**base, **overrides}.items() if v is not None}
    assert got == expected


def test_song_nan_in_gains_dropped(tmp_path):
    text = ('{"version":1,"prefs":{},"songs":{"' + KEY + '":{"gains":{"vocals":NaN,"drums":0.5},'
            '"position_frame":7,"seq":1}},"seq":1}')
    write_file(tmp_path, text)
    got = store_at(tmp_path).snapshot(KEY)["song"]
    assert got["gains"] == {"drums": 0.5} and got["position_frame"] == 7


BAD_KEYS = [
    ("短い", "a" * 63),
    ("長い", "a" * 65),
    ("16 進でない", "g" * 64),
    ("空", ""),
    ("空白つき", " " + "a" * 63),
]


@pytest.mark.parametrize("name,bad", BAD_KEYS, ids=[c[0] for c in BAD_KEYS])
def test_song_with_bad_key_dropped_only_that_song(tmp_path, name, bad):
    write_file(tmp_path, doc(songs={bad: {**GOOD_SONG, "seq": 1}, KEY: {**GOOD_SONG, "seq": 2}}))
    store = store_at(tmp_path)
    assert store.snapshot(KEY)["song"] is not None
    assert store.snapshot(bad)["song"] is None


def test_song_entry_not_dict_dropped_only_that_song(tmp_path):
    write_file(tmp_path, doc(songs={KEY: "x", KEY2: {**GOOD_SONG, "seq": 2}}))
    store = store_at(tmp_path)
    assert store.snapshot(KEY)["song"] is None
    assert store.snapshot(KEY2)["song"] is not None


def test_uppercase_key_is_normalized_and_lookup_is_case_insensitive(tmp_path):
    upper = ("ABCDEF" * 11)[:64]
    write_file(tmp_path, doc(songs={upper: {**GOOD_SONG, "seq": 1}}))
    store = store_at(tmp_path)
    assert store.snapshot(upper.lower())["song"] is not None
    assert store.snapshot(upper)["song"] is not None


def test_bad_seq_is_treated_as_oldest_and_song_is_kept(tmp_path):
    write_file(tmp_path, doc(songs={KEY: {**GOOD_SONG, "seq": "x"}, KEY2: {**GOOD_SONG, "seq": 9}}, seq="bad"))
    store = store_at(tmp_path, max_songs=2)
    assert store.snapshot(KEY)["song"]["seq"] == 0
    assert store.snapshot(KEY2)["song"]["seq"] == 9
    store.save(key_n(3), GOOD_SONG)
    assert store.snapshot(KEY)["song"] is None  # seq 0 の曲が先に捨てられる
    assert store.snapshot(KEY2)["song"] is not None


def test_unknown_items_are_not_carried_into_written_file(tmp_path):
    write_file(tmp_path, doc(extra_top=1, prefs={**GOOD_PREFS, "x": 1},
                             songs={KEY: {**GOOD_SONG, "seq": 3, "zoom": 2}}))
    store = store_at(tmp_path)
    assert store.save(KEY2, GOOD_SONG)
    written = json.loads((tmp_path / "memory.json").read_text(encoding="utf-8"))
    assert set(written) == {"version", "prefs", "songs", "seq"}
    assert set(written["prefs"]) <= {"master", "repeat"}
    for rec in written["songs"].values():
        assert set(rec) <= {"gains", "muted", "position_frame", "seq"}


# ---- 書く側も同じ検査を通る -----------------------------------------------------------

def test_save_applies_same_validation_per_item(tmp_path):
    store = store_at(tmp_path)
    bad_song = {"gains": {"vocals": 3, "drums": 0.5, "bass": True, "other": "x"},
                "muted": {"vocals": 1, "drums": True},
                "position_frame": -5, "zoom": 1}
    assert store.save(KEY, bad_song, {"master": 9, "repeat": "yes"}) is True  # drums gains・drums muted が正しい
    snap = store.snapshot(KEY)
    assert snap["song"]["gains"] == {"drums": 0.5}
    assert snap["song"]["muted"] == {"drums": True}
    assert "position_frame" not in snap["song"]
    assert snap["prefs"] == {}


def test_save_with_nothing_valid_writes_nothing(tmp_path):
    store = store_at(tmp_path)
    assert store.save(KEY, {"position_frame": -1}, {"master": 99}) is False
    assert store.save("bad-key", GOOD_SONG) is False  # 鍵が悪い曲は受けない・好みも無い
    assert store.save() is False
    assert not (tmp_path / "memory.json").exists()


def test_save_bad_key_still_saves_valid_prefs(tmp_path):
    store = store_at(tmp_path)
    assert store.save("bad-key", GOOD_SONG, GOOD_PREFS) is True
    assert store.snapshot("bad-key") == {"prefs": GOOD_PREFS, "song": None}
    assert json.loads((tmp_path / "memory.json").read_text(encoding="utf-8"))["songs"] == {}


def test_save_merges_partial_updates_and_roundtrips(tmp_path):
    store = store_at(tmp_path)
    store.save(KEY, GOOD_SONG, GOOD_PREFS)
    store.save(KEY, {"gains": {"vocals": 0.1}})  # 一部だけの更新
    store.save(None, None, {"repeat": False})
    again = store_at(tmp_path).snapshot(KEY)
    assert again["song"]["gains"] == {**GOOD_SONG["gains"], "vocals": 0.1}
    assert again["song"]["muted"] == GOOD_SONG["muted"]
    assert again["song"]["position_frame"] == 123456
    assert again["prefs"] == {"master": 1.5, "repeat": False}


def test_save_position_zero_is_kept(tmp_path):
    store = store_at(tmp_path)
    store.save(KEY, {"position_frame": 10})
    store.save(KEY, {"position_frame": 0})
    assert store_at(tmp_path).snapshot(KEY)["song"]["position_frame"] == 0


def test_seq_increases_each_save_and_survives_reload(tmp_path):
    store = store_at(tmp_path)
    store.save(KEY, GOOD_SONG)
    first = store.snapshot(KEY)["song"]["seq"]
    store.save(KEY2, GOOD_SONG)
    store.save(KEY, GOOD_SONG)
    third = store.snapshot(KEY)["song"]["seq"]
    assert third > store.snapshot(KEY2)["song"]["seq"] > first
    reloaded = store_at(tmp_path)
    reloaded.save(KEY2, GOOD_SONG)
    assert reloaded.snapshot(KEY2)["song"]["seq"] > third


def test_snapshot_is_a_copy(tmp_path):
    store = store_at(tmp_path)
    store.save(KEY, GOOD_SONG, GOOD_PREFS)
    snap = store.snapshot(KEY)
    snap["song"]["gains"]["vocals"] = 0.99
    snap["prefs"]["master"] = 0.0
    again = store.snapshot(KEY)
    assert again["song"]["gains"]["vocals"] == 0.5 and again["prefs"]["master"] == 1.5


def test_snapshot_never_raises_on_odd_keys(tmp_path):
    store = store_at(tmp_path)
    for odd in (None, 5, [], {}, b"x", "", "z" * 64):
        assert store.snapshot(odd)["song"] is None


def test_concurrent_saves_leave_a_valid_file(tmp_path):
    store = store_at(tmp_path, max_songs=50)
    errors: list = []

    def work(n):
        try:
            for i in range(10):
                store.save(key_n(n * 100 + i), {"position_frame": i}, {"master": 1.0})
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert errors == []
    data = json.loads((tmp_path / "memory.json").read_text(encoding="utf-8"))
    assert len(data["songs"]) == 50
    assert len({s["seq"] for s in data["songs"].values()}) == 50  # seq が重ならない（錠）


# ---- 受け入れ条件 6: 書いている最中に落ちても、前の保存が読める --------------------------

def test_crash_before_replace_keeps_previous_file(tmp_path, monkeypatch):
    store = store_at(tmp_path)
    store.save(KEY, GOOD_SONG, GOOD_PREFS)
    path = tmp_path / "memory.json"
    before = path.read_bytes()

    def boom(src, dst):
        raise OSError("落ちた（置き換えの前）")

    monkeypatch.setattr(memory.os, "replace", boom)
    assert store.save(KEY, {"position_frame": 999}, {"master": 0.5}) is False
    assert path.read_bytes() == before  # 前の保存はそのまま
    assert store.snapshot(KEY)["song"]["position_frame"] == 123456  # 写しもファイルと一致
    assert store.snapshot(KEY)["prefs"]["master"] == 1.5
    reread = store_at(tmp_path).snapshot(KEY)
    assert reread["song"]["position_frame"] == 123456
    tmp = store.tmp_path()
    assert tmp.exists()  # 書きかけは残ってよい

    monkeypatch.undo()
    assert store.save(KEY, {"position_frame": 999}) is True  # 次の書き込みで必ず置き換わる
    assert not tmp.exists()
    assert store_at(tmp_path).snapshot(KEY)["song"]["position_frame"] == 999


def test_half_written_tmp_only_is_empty_memory(tmp_path):
    (tmp_path / "memory.json.tmp").write_text('{"version":1,"songs":{"', encoding="utf-8")
    assert store_at(tmp_path).snapshot(KEY) == EMPTY


def test_half_written_tmp_beside_valid_file_is_ignored(tmp_path):
    write_file(tmp_path, doc())
    (tmp_path / "memory.json.tmp").write_text("{壊れた書きかけ", encoding="utf-8")
    assert store_at(tmp_path).snapshot(KEY)["song"]["position_frame"] == 123456


def test_stale_tmp_is_overwritten_by_next_save(tmp_path):
    store = store_at(tmp_path)
    store.tmp_path().write_text("古い書きかけ" * 100, encoding="utf-8")
    assert store.save(KEY, GOOD_SONG) is True
    assert not store.tmp_path().exists()
    assert store_at(tmp_path).snapshot(KEY)["song"] is not None


def test_tmp_name_does_not_collide_with_part_or_settings(tmp_path):
    store = store_at(tmp_path)
    tmp = store.tmp_path()
    # 一時ファイルの名前は、書き手（プロセス）ごとに別（2 つの窓が、同じ一時ファイルを取り合わない）
    assert tmp.name == f"memory.json.{memory.os.getpid()}.tmp"
    assert not tmp.name.endswith(".part")
    assert tmp.name != "settings.json" and tmp != store.path
    # 保存の途中で、settings.json と .part の書きかけには触らない
    (tmp_path / "settings.json").write_text('{"music_dir": "x"}', encoding="utf-8")
    (tmp_path / "memory.json.part").write_text("別の物の書きかけ", encoding="utf-8")
    store.save(KEY, GOOD_SONG)
    assert (tmp_path / "settings.json").read_text(encoding="utf-8") == '{"music_dir": "x"}'
    assert (tmp_path / "memory.json.part").read_text(encoding="utf-8") == "別の物の書きかけ"


def test_written_file_is_utf8_json_with_version_1(tmp_path):
    store_at(tmp_path).save(KEY, GOOD_SONG, GOOD_PREFS)
    data = json.loads((tmp_path / "memory.json").read_bytes().decode("utf-8"))
    assert data["version"] == 1 and set(data["songs"]) == {KEY}


# ---- 受け入れ条件 9: 上限（古い順に捨てる・ちょうどでは捨てない） -----------------------

def test_limit_exactly_is_not_trimmed_and_over_drops_oldest(tmp_path):
    store = store_at(tmp_path, max_songs=3)
    for n in (1, 2, 3):
        store.save(key_n(n), {"position_frame": n})
    assert all(store.snapshot(key_n(n))["song"] is not None for n in (1, 2, 3))  # ちょうど
    data = json.loads((tmp_path / "memory.json").read_text(encoding="utf-8"))
    assert len(data["songs"]) == 3
    store.save(key_n(4), {"position_frame": 4})  # 超えた
    assert store.snapshot(key_n(1))["song"] is None  # いちばん古い
    assert all(store.snapshot(key_n(n))["song"] is not None for n in (2, 3, 4))
    assert set(json.loads((tmp_path / "memory.json").read_text(encoding="utf-8"))["songs"]) == {
        key_n(2), key_n(3), key_n(4)}


def test_resaving_a_song_makes_it_newest_so_another_is_dropped(tmp_path):
    store = store_at(tmp_path, max_songs=3)
    for n in (1, 2, 3):
        store.save(key_n(n), {"position_frame": n})
    store.save(key_n(1), {"position_frame": 100})  # 1 が最新になる（曲数は 3 のまま・捨てない）
    assert all(store.snapshot(key_n(n))["song"] is not None for n in (1, 2, 3))
    store.save(key_n(4), {"position_frame": 4})
    assert store.snapshot(key_n(2))["song"] is None  # 次に古いのは 2
    assert store.snapshot(key_n(1))["song"]["position_frame"] == 100


def test_prefs_only_save_does_not_trim_or_count_as_song(tmp_path):
    store = store_at(tmp_path, max_songs=2)
    store.save(key_n(1), {"position_frame": 1})
    store.save(key_n(2), {"position_frame": 2})
    store.save(None, None, {"master": 1.0})
    assert store.snapshot(key_n(1))["song"] is not None and store.snapshot(key_n(2))["song"] is not None


def test_file_over_limit_is_trimmed_on_load_oldest_first(tmp_path):
    songs = {key_n(n): {**GOOD_SONG, "seq": n} for n in range(1, 6)}
    write_file(tmp_path, doc(songs=songs, seq=5))
    store = store_at(tmp_path, max_songs=3)
    assert [store.snapshot(key_n(n))["song"] is not None for n in range(1, 6)] == [False, False, True, True, True]


def test_file_at_limit_is_not_trimmed_on_load(tmp_path):
    songs = {key_n(n): {**GOOD_SONG, "seq": n} for n in range(1, 4)}
    write_file(tmp_path, doc(songs=songs, seq=3))
    store = store_at(tmp_path, max_songs=3)
    assert all(store.snapshot(key_n(n))["song"] is not None for n in range(1, 4))


def test_max_songs_below_one_still_keeps_the_just_saved_song(tmp_path):
    for bad in (0, -5, None, "x"):
        store = MemoryStore(tmp_path / f"m{abs(hash(str(bad)))}.json", bad)
        assert store.save(KEY, GOOD_SONG) is True
        assert store.snapshot(KEY)["song"] is not None


# ---- 受け入れ条件 11（Python 側）: 保存に失敗しても、例外を出さず、写しは変わらない ---------

class _Log:
    def __init__(self):
        self.lines: list = []

    def write(self, event, **fields):
        self.lines.append((event, fields))


def test_unwritable_folder_returns_false_logs_and_does_not_raise(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("これはファイル", encoding="utf-8")  # この下にはフォルダを作れない
    log = _Log()
    store = MemoryStore(blocker / "sub" / "memory.json", 200, log)
    assert store.save(KEY, GOOD_SONG, GOOD_PREFS) is False
    assert [event for event, _ in log.lines] == ["memory_save_failed"]
    assert "error" in log.lines[0][1]
    assert store.snapshot(KEY) == EMPTY  # 書けなかった物は写しに入れない（ファイルと一致）
    assert blocker.read_text(encoding="utf-8") == "これはファイル"
    assert store.save(KEY, GOOD_SONG) is False  # 何度でも例外なく失敗する


def test_directory_in_place_of_file_makes_save_fail_cleanly(tmp_path):
    (tmp_path / "memory.json").mkdir()
    log = _Log()
    store = MemoryStore(tmp_path / "memory.json", 200, log)
    assert store.save(KEY, GOOD_SONG) is False
    assert log.lines and log.lines[0][0] == "memory_save_failed"


def test_failing_log_does_not_escape(tmp_path):
    class Bad:
        def write(self, *a, **k):
            raise RuntimeError("記録が壊れている")

    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    store = MemoryStore(blocker / "memory.json", 200, Bad())
    assert store.save(KEY, GOOD_SONG) is False


def test_save_works_without_log(tmp_path):
    blocker = tmp_path / "blocker"
    blocker.write_text("x", encoding="utf-8")
    assert MemoryStore(blocker / "memory.json", 200).save(KEY, GOOD_SONG) is False


def test_failed_save_keeps_previous_state_then_recovers(tmp_path, monkeypatch):
    store = store_at(tmp_path)
    store.save(KEY, GOOD_SONG)

    def boom(src, dst):
        raise PermissionError("書けない")

    monkeypatch.setattr(memory.os, "replace", boom)
    assert store.save(KEY2, GOOD_SONG) is False
    assert store.snapshot(KEY2)["song"] is None
    monkeypatch.undo()
    assert store.save(KEY2, GOOD_SONG) is True
    assert store_at(tmp_path).snapshot(KEY2)["song"] is not None


# ---- 受け入れ条件 13（Python 側）: [app] の 2 つの札 ----------------------------------

def _toml_app_lines() -> dict:
    """default.toml の [app] の、鍵ごとの行（コメント込み）。"""
    lines, in_app, out = (REPO / "config" / "default.toml").read_text(encoding="utf-8").splitlines(), False, {}
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("["):
            in_app = stripped == "[app]"
            continue
        m = re.match(r"([A-Za-z_]+)\s*=", stripped)
        if in_app and m:
            out[m.group(1)] = line
    return out


def test_config_has_memory_keys_with_expected_types():
    app = config.load()["app"]
    assert isinstance(app["memory_file"], str) and app["memory_file"] == Path(app["memory_file"]).name
    assert isinstance(app["memory_max_songs"], int) and not isinstance(app["memory_max_songs"], bool)
    assert app["memory_max_songs"] >= memory.MIN_SONGS
    assert app["memory_file"] not in ("settings.json", app["log_file"])


def test_config_memory_numbers_have_labels_and_review_signs():
    lines = _toml_app_lines()
    for key in ("memory_file", "memory_max_songs"):
        comment = lines[key].split("#", 1)[1]
        assert "【仮置き】" in comment or "【根拠】" in comment, key
        assert "見直しの合図" in comment, key
    assert "【仮置き】" in lines["memory_max_songs"]


def test_from_config_uses_the_two_app_keys_under_the_given_root(tmp_path):
    cfg = {"app": {"memory_file": "mem_x.json", "memory_max_songs": 2}}
    store = MemoryStore.from_config(cfg, root=tmp_path)
    assert store.path == tmp_path / "mem_x.json" and store.max_songs == 2
    store.save(key_n(1), {"position_frame": 1})
    store.save(key_n(2), {"position_frame": 2})
    store.save(key_n(3), {"position_frame": 3})
    assert store.snapshot(key_n(1))["song"] is None
    assert (tmp_path / "mem_x.json").exists()


def test_default_store_path_is_under_data_root_not_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path)
    store = MemoryStore.from_config()
    assert store.path.parent == tmp_path
    assert store.max_songs == config.load()["app"]["memory_max_songs"]


def test_200_songs_file_is_small(tmp_path):
    store = store_at(tmp_path, max_songs=config.load()["app"]["memory_max_songs"])
    for n in range(300):
        store.save(key_n(n + 1), GOOD_SONG)
    size = (tmp_path / "memory.json").stat().st_size
    assert len(json.loads((tmp_path / "memory.json").read_text(encoding="utf-8"))["songs"]) == 200
    assert size < 100 * 1024  # 計画 2-4 の見込み（1 曲数百バイト・全体 100 KB 未満）


# --- 保存の錠と一時ファイルの守り ---

SNAPSHOT_WAIT_SEC = 5  # 読みが塞がれていない事を見る待ちの上限（塞がれていれば、ここで落ちる。通る時は一瞬で返る）


def test_snapshot_is_not_blocked_while_a_save_waits_for_the_disk(tmp_path, monkeypatch):
    """ディスクの待ち（fsync）の間も、状態の問い合わせの読み（snapshot）は返る。
    前は、書き終わるまで同じ錠を持っていたので、ディスクが詰まると状態の返事が止まり、画面が「通信できません」になりえた。"""
    store = store_at(tmp_path)
    assert store.save(KEY, GOOD_SONG, GOOD_PREFS)
    entered, release = threading.Event(), threading.Event()
    real_fsync = memory.os.fsync

    def slow_fsync(fd):
        entered.set()
        release.wait(SNAPSHOT_WAIT_SEC * 2)
        return real_fsync(fd)

    monkeypatch.setattr(memory.os, "fsync", slow_fsync)
    result = {}
    writer = threading.Thread(target=lambda: result.setdefault("saved", store.save(KEY, {"position_frame": 7})))
    writer.start()
    try:
        assert entered.wait(SNAPSHOT_WAIT_SEC), "書き込みが fsync まで来ない"
        got = {}
        reader = threading.Thread(target=lambda: got.setdefault("snap", store.snapshot(KEY)))
        reader.start()
        reader.join(SNAPSHOT_WAIT_SEC)
        assert not reader.is_alive(), "書き込みがディスクを待つ間、読みが塞がれている"
        assert got["snap"]["song"]["position_frame"] == GOOD_SONG["position_frame"]  # 書き終わるまでは、前の値
    finally:
        release.set()
        writer.join(SNAPSHOT_WAIT_SEC * 3)
    assert result["saved"] is True
    assert store.snapshot(KEY)["song"]["position_frame"] == 7


def test_tmp_file_is_created_exclusively(tmp_path, monkeypatch):
    """一時ファイルは、ほかの書き手と同時に開かない形（在れば失敗する作り方）で作る。
    2 つの窓が同じ一時ファイルへ同時に書くと、短い中身の後ろに長い中身の残りが付いた物が、置き換えで公開されえた。"""
    store = store_at(tmp_path)
    seen = []
    real_open = memory.os.open

    def spy(path, flags, *a, **k):
        seen.append((str(path), flags))
        return real_open(path, flags, *a, **k)

    monkeypatch.setattr(memory.os, "open", spy)
    assert store.save(KEY, GOOD_SONG)
    tmp_opens = [f for p, f in seen if p.endswith(memory.TMP_SUFFIX)]
    assert tmp_opens and all(f & memory.os.O_EXCL for f in tmp_opens)
    assert json.loads((tmp_path / "memory.json").read_text(encoding="utf-8"))["version"] == 1


def test_another_process_tmp_is_never_replaced_into_the_file(tmp_path, monkeypatch):
    """別の窓（別のプロセス）が、自分の一時ファイルを閉じた後・置き換える前に、こちらが保存しても、
    相手の一時ファイルには触らない（消さない・置き換えない）。こちらの保存は、こちらの中身で memory.json になる。"""
    store = store_at(tmp_path)
    mine = store.tmp_path()
    monkeypatch.setattr(memory.os, "getpid", lambda: 999999)   # 別の窓の番号の模型
    other = store.tmp_path()
    monkeypatch.undo()
    assert other != mine
    other.write_text('{"version":1,"songs":{"', encoding="utf-8")   # 相手の書きかけ（途中まで）
    assert store.save(KEY, GOOD_SONG) is True
    assert json.loads((tmp_path / "memory.json").read_text(encoding="utf-8"))["songs"][KEY]["position_frame"] == 123456
    assert other.read_text(encoding="utf-8") == '{"version":1,"songs":{"'   # 相手の物は、そのまま


def test_a_tmp_file_held_by_another_writer_fails_the_save_and_keeps_the_file(tmp_path):
    """別の書き手が一時ファイルを開いている間の保存は、失敗（False）で、前のファイルは変わらない。次の保存は通る。"""
    store = store_at(tmp_path)
    assert store.save(KEY, GOOD_SONG)
    before = (tmp_path / "memory.json").read_bytes()
    with open(store.tmp_path(), "wb") as other:
        other.write(b"x" * 10)
        assert store.save(KEY, {"position_frame": 9}) is False
        assert (tmp_path / "memory.json").read_bytes() == before
        assert store.snapshot(KEY)["song"]["position_frame"] == GOOD_SONG["position_frame"]
    assert store.save(KEY, {"position_frame": 9}) is True
    assert store.snapshot(KEY)["song"]["position_frame"] == 9
