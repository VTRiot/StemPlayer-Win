"""P2-6b 段 1b: 次の曲・前の曲を決める部品（app/play_order.py）の受け入れの試験。受け入れ条件 2〜6（と 1）。

約束した口と決まりだけを外から見る。
使う内部の名前は MODES・PlayOrder の __init__・decide・peek・reset と、返事の形だけ。
袋と履歴の中身は、decide・peek の返事と、乱数の係に渡された候補の並びから、外側で確かめる。
期待の値は、決まりの表を 1 行ずつ手で写した物（実装のまねをする関数では作らない）。

使う人にとっての要:
 (1) 列に無い曲・外した曲を開こうとしない
 (2) ランダムで、同じ曲が 2 回続かない・一巡するまで全部の曲が 1 回ずつ鳴る
 (3) 列の端で、決まったとおりに止まる・戻る
見ていない物: 画面・配信口・音／負荷の下の挙動／7（変えたファイルの範囲・import の検索。ここでは見ない）。
"""
from __future__ import annotations

import random

import pytest

from app.play_order import MODES, PlayOrder

ABCD = ["a", "b", "c", "d"]
OUTSIDE = "zz"  # 列に入っていない曲の鍵


# ---------------------------------------------------------------- 道具

class RecRng:
    """choice が呼ばれた時の候補の並びを記録する偽の乱数の係。

    pick: "first" / "last" / 鍵の list（呼ばれるたびに先頭から 1 つ使う。候補に在る事を確かめる） / 関数
    """

    def __init__(self, pick="first"):
        self.calls: list[list[str]] = []
        self.pick = pick

    def choice(self, seq):
        assert isinstance(seq, list), "候補の並びは list で渡す"
        cands = list(seq)
        assert cands, "空の候補で choice を呼んではいけない"
        self.calls.append(cands)
        p = self.pick
        if p == "first":
            return cands[0]
        if p == "last":
            return cands[-1]
        if isinstance(p, list):
            target = p.pop(0)
            assert target in cands, f"台本の曲 {target!r} が候補 {cands!r} に無い"
            return target
        return p(cands)


class CountRandom(random.Random):
    """呼ばれた回数を数える、種つきの random.Random。"""

    def __init__(self, seed):
        super().__init__(seed)
        self.n_calls = 0

    def choice(self, seq):
        self.n_calls += 1
        return super().choice(seq)


def res(code: str, now):
    """表の記号を decide の返事にする。S=stop / M=same / O<鍵>=open <鍵>。"""
    if code == "S":
        return {"action": "stop", "key": None}
    if code == "M":
        assert now is not None
        return {"action": "same", "key": now}
    assert code[0] == "O"
    return {"action": "open", "key": code[1:]}


def now_of(sym: str):
    """表の行の now の記号。N=None / X=列に無い曲 / それ以外は鍵そのもの。"""
    if sym == "N":
        return None
    if sym == "X":
        return OUTSIDE
    return sym


def is_stop(r) -> bool:
    return r["action"] == "stop"


def drive(po: PlayOrder, keys, now, steps: int):
    """next を steps 回続ける。source は交互に変える（shuffle では見ないはず）。返す: 鳴らした順（最初の now を含む）。"""
    plays = [now]
    for i in range(steps):
        r = po.decide(list(keys), plays[-1], "next", "ended" if i % 2 else "button", "shuffle")
        assert r["action"] == "open", r
        assert r["key"] in keys
        plays.append(r["key"])
    return plays


def script_play(po: PlayOrder, keys, start, targets):
    """RecRng(台本) を使う po で、start から targets の順に next を進める。"""
    now = start
    for t in targets:
        r = po.decide(list(keys), now, "next", "button", "shuffle")
        assert r == {"action": "open", "key": t}
        now = t
    return now


# ---------------------------------------------------------------- 表（決まりの N1〜N6・P1〜P3 を手で写した物）
# 行: (keys, now の記号, 6 つの結果)。結果の並び:
#   off-ended, off-button, one-ended, one-button, all-ended, all-button
NEXT_ROWS = [
    ([], "N", "S S S S S S"),
    ([], "X", "S S M S S S"),
    (["a"], "N", "S Oa S Oa Oa Oa"),
    (["a"], "X", "S Oa M Oa Oa Oa"),
    (["a"], "a", "S S M S M M"),
    (["a", "b"], "N", "S Oa S Oa Oa Oa"),
    (["a", "b"], "X", "S Oa M Oa Oa Oa"),
    (["a", "b"], "a", "Ob Ob M Ob Ob Ob"),
    (["a", "b"], "b", "S S M S Oa Oa"),
    (["a", "b", "c"], "N", "S Oa S Oa Oa Oa"),
    (["a", "b", "c"], "X", "S Oa M Oa Oa Oa"),
    (["a", "b", "c"], "a", "Ob Ob M Ob Ob Ob"),
    (["a", "b", "c"], "b", "Oc Oc M Oc Oc Oc"),
    (["a", "b", "c"], "c", "S S M S Oa Oa"),
    (["a", "b", "c", "d"], "N", "S Oa S Oa Oa Oa"),
    (["a", "b", "c", "d"], "X", "S Oa M Oa Oa Oa"),
    (["a", "b", "c", "d"], "a", "Ob Ob M Ob Ob Ob"),
    (["a", "b", "c", "d"], "c", "Od Od M Od Od Od"),
    (["a", "b", "c", "d"], "d", "S S M S Oa Oa"),
]
MODE_SOURCE = [
    ("off", "ended"), ("off", "button"),
    ("one", "ended"), ("one", "button"),
    ("all", "ended"), ("all", "button"),
]
# 行: (keys, now の記号, off, one, all)。source は結果に効かない
PREV_ROWS = [
    ([], "N", "S", "S", "S"),
    ([], "X", "S", "S", "S"),
    (["a"], "N", "S", "S", "S"),
    (["a"], "X", "S", "S", "S"),
    (["a"], "a", "S", "S", "M"),
    (["a", "b"], "N", "S", "S", "S"),
    (["a", "b"], "X", "S", "S", "S"),
    (["a", "b"], "a", "S", "S", "Ob"),
    (["a", "b"], "b", "Oa", "Oa", "Oa"),
    (["a", "b", "c"], "N", "S", "S", "S"),
    (["a", "b", "c"], "X", "S", "S", "S"),
    (["a", "b", "c"], "a", "S", "S", "Oc"),
    (["a", "b", "c"], "b", "Oa", "Oa", "Oa"),
    (["a", "b", "c"], "c", "Ob", "Ob", "Ob"),
    (["a", "b", "c", "d"], "a", "S", "S", "Od"),
    (["a", "b", "c", "d"], "c", "Ob", "Ob", "Ob"),
    (["a", "b", "c", "d"], "d", "Oc", "Oc", "Oc"),
]


def next_cases():
    out = []
    for keys, sym, codes in NEXT_ROWS:
        for (mode, source), code in zip(MODE_SOURCE, codes.split()):
            out.append((keys, sym, mode, source, code))
    return out


def prev_cases():
    out = []
    for keys, sym, off, one, al in PREV_ROWS:
        for mode, code in (("off", off), ("one", one), ("all", al)):
            for source in ("ended", "button"):
                out.append((keys, sym, mode, source, code))
    return out


def dirty(po: PlayOrder):
    """袋と履歴に、中身を入れておく（ランダムで a→…と進めた後）。"""
    r = po.decide(list(ABCD), "a", "next", "button", "shuffle")
    r2 = po.decide(list(ABCD), r["key"], "next", "button", "shuffle")
    assert r["action"] == "open" and r2["action"] == "open"


@pytest.mark.parametrize("is_dirty", [False, True])
@pytest.mark.parametrize("keys,sym,mode,source,code", next_cases())
def test_next_table_non_shuffle(keys, sym, mode, source, code, is_dirty):
    """受け入れ 2: N1〜N6 の全部の行 × off/one/all × ended/button。前に ランダムを使っていても同じ。"""
    po = PlayOrder(RecRng())
    if is_dirty:
        dirty(po)
    now = now_of(sym)
    before = list(keys)
    assert po.decide(keys, now, "next", source, mode) == res(code, now)
    assert keys == before


@pytest.mark.parametrize("is_dirty", [False, True])
@pytest.mark.parametrize("keys,sym,mode,source,code", prev_cases())
def test_prev_table_non_shuffle(keys, sym, mode, source, code, is_dirty):
    """受け入れ 2: P1〜P3 の全部の行。prev は source を見ない。"""
    po = PlayOrder(RecRng())
    if is_dirty:
        dirty(po)
    now = now_of(sym)
    before = list(keys)
    assert po.decide(keys, now, "prev", source, mode) == res(code, now)
    assert keys == before


def test_modes_constant():
    assert tuple(MODES) == ("off", "all", "one", "shuffle")


UNKNOWN_MODES = ["x", "", "OFF", "Shuffle", None, 3, 1.5, ["shuffle"]]


@pytest.mark.parametrize("mode", UNKNOWN_MODES, ids=repr)
def test_unknown_mode_is_off_next(mode):
    """知らない mode は off と同じ（next の全行）。"""
    for keys, sym, codes in NEXT_ROWS:
        for source, code in (("ended", codes.split()[0]), ("button", codes.split()[1])):
            po = PlayOrder(RecRng())
            now = now_of(sym)
            assert po.decide(list(keys), now, "next", source, mode) == res(code, now), (keys, sym, source)


@pytest.mark.parametrize("mode", UNKNOWN_MODES, ids=repr)
def test_unknown_mode_is_off_prev(mode):
    for keys, sym, off, _one, _al in PREV_ROWS:
        po = PlayOrder(RecRng())
        now = now_of(sym)
        assert po.decide(list(keys), now, "prev", "button", mode) == res(off, now), (keys, sym)


@pytest.mark.parametrize("mode", UNKNOWN_MODES, ids=repr)
def test_unknown_mode_drops_shuffle_state_like_off(mode):
    """知らない mode で decide を呼ぶと、off と同じに、袋と履歴が捨てられる。"""
    rng = RecRng(["b", "c"])
    po = PlayOrder(rng)
    script_play(po, ABCD, "a", ["b", "c"])
    po.decide(list(ABCD), "c", "next", "button", mode)
    assert po.decide(list(ABCD), "c", "prev", "button", "shuffle") == {"action": "stop", "key": None}


@pytest.mark.parametrize("mode", UNKNOWN_MODES, ids=repr)
def test_unknown_mode_peek_is_off(mode):
    po = PlayOrder(RecRng())
    assert po.peek(["a", "b"], "b", "next", mode) is False
    assert po.peek(["a", "b"], "a", "next", mode) is True
    assert po.peek(["a", "b"], "a", "prev", mode) is False
    assert po.peek(["a", "b"], "b", "prev", mode) is True


# ---------------------------------------------------------------- shuffle: next

SEEDS = [0, 1, 2, 5, 13]
SIZES = [2, 3, 5]


def key_list(n):
    return [chr(ord("a") + i) for i in range(n)]


def assert_all_once(window, keys):
    assert sorted(window) == sorted(keys), (window, keys)


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("n", SIZES)
def test_shuffle_every_song_once_per_cycle_from_a_listed_song(n, seed):
    """受け入れ 3: 最初の now_key を含めて、n 曲が 1 回ずつ。次の巡りも、変わり目の曲を頭にして 1 回ずつ・同じ曲が続かない。"""
    keys = key_list(n)
    for start in keys:
        po = PlayOrder(random.Random(seed))
        plays = drive(po, keys, start, 4 * (n - 1))
        for m in range(4):
            assert_all_once(plays[m * (n - 1): m * (n - 1) + n], keys)
        assert all(x != y for x, y in zip(plays, plays[1:])), plays


@pytest.mark.parametrize("seed", SEEDS)
@pytest.mark.parametrize("n", SIZES)
@pytest.mark.parametrize("start", [None, OUTSIDE], ids=["None", "outside"])
def test_shuffle_every_song_once_from_unlisted_start(n, seed, start):
    """now_key が None・列に無い所から始めても、巡りで全部の曲が出る。変わり目で同じ曲が続かない。"""
    keys = key_list(n)
    po = PlayOrder(random.Random(seed))
    plays = drive(po, keys, start, n + 3 * (n - 1))
    assert_all_once(plays[1: n + 1], keys)
    for m in range(3):
        assert_all_once(plays[n + m * (n - 1): n + m * (n - 1) + n], keys)
    assert all(x != y for x, y in zip(plays, plays[1:])), plays


@pytest.mark.parametrize("pick", ["first", "last"])
def test_shuffle_every_song_once_with_extreme_picks(pick):
    keys = key_list(5)
    po = PlayOrder(RecRng(pick))
    plays = drive(po, keys, "c", 12)
    for m in range(3):
        assert_all_once(plays[m * 4: m * 4 + 5], keys)
    assert all(x != y for x, y in zip(plays, plays[1:]))


def test_shuffle_ignores_source():
    keys = key_list(4)
    a = PlayOrder(random.Random(3))
    b = PlayOrder(random.Random(3))
    seq_a, seq_b = ["a"], ["a"]
    for _ in range(8):
        seq_a.append(a.decide(list(keys), seq_a[-1], "next", "ended", "shuffle")["key"])
        seq_b.append(b.decide(list(keys), seq_b[-1], "next", "button", "shuffle")["key"])
    assert seq_a == seq_b


def test_shuffle_candidates_keep_keys_order_exclude_now_and_bag():
    """候補の並び: keys の順のまま・空でない・now_key と袋の曲が入っていない。巡りの変わり目では袋が空になり、now_key だけ抜ける。"""
    keys = ["d", "a", "c", "b"]
    rng = RecRng("first")
    po = PlayOrder(rng)
    # 先頭から選ぶ: a が now → 候補 d,c,b → d が出る
    r = po.decide(list(keys), "a", "next", "button", "shuffle")
    assert rng.calls[-1] == ["d", "c", "b"]
    assert r == {"action": "open", "key": "d"}
    # now=d, 袋 {a,d} → 候補 c,b
    r = po.decide(list(keys), "d", "next", "button", "shuffle")
    assert rng.calls[-1] == ["c", "b"]
    assert r == {"action": "open", "key": "c"}
    # now=c, 袋 {a,d,c} → 候補 b
    r = po.decide(list(keys), "c", "next", "button", "shuffle")
    assert rng.calls[-1] == ["b"]
    assert r == {"action": "open", "key": "b"}
    # now=b, 袋が全部 → 新しい巡り: now 以外の全部、keys の順のまま
    r = po.decide(list(keys), "b", "next", "button", "shuffle")
    assert rng.calls[-1] == ["d", "a", "c"]
    assert r == {"action": "open", "key": "d"}
    assert len(rng.calls) == 4


def test_shuffle_candidates_when_now_is_not_listed():
    """now が列に無い時: 候補は列の全部（keys の順のまま）。"""
    rng = RecRng("last")
    po = PlayOrder(rng)
    keys = ["c", "a", "b"]
    for now in (None, OUTSIDE):
        rng.calls.clear()
        po.reset()
        po.decide(list(keys), now, "next", "button", "shuffle")
        assert rng.calls == [["c", "a", "b"]]


def test_shuffle_rng_not_called_when_no_candidate():
    rng = RecRng()
    po = PlayOrder(rng)
    assert po.decide([], None, "next", "button", "shuffle") == {"action": "stop", "key": None}
    assert po.decide([], OUTSIDE, "next", "ended", "shuffle") == {"action": "stop", "key": None}
    assert po.decide(["a"], "a", "next", "button", "shuffle") == {"action": "same", "key": "a"}
    assert rng.calls == []


def test_shuffle_single_song_same_and_state_unchanged():
    """n=1 でいまの曲がその曲なら same。状態は変わらない（履歴にも袋にも足されない）。"""
    rng = RecRng()
    po = PlayOrder(rng)
    for _ in range(3):
        assert po.decide(["a"], "a", "next", "ended", "shuffle") == {"action": "same", "key": "a"}
    # 履歴に何も足されていない: prev は 履歴が空 → 列に a が無い・別の曲 b の所からは stop
    assert po.decide(["a", "b"], "b", "prev", "button", "shuffle") == {"action": "stop", "key": None}
    # 袋にも足されていない: 列が増えたら、a が候補に居る（now=b を除く全部）
    rng.calls.clear()
    po.decide(["a", "b"], "b", "next", "button", "shuffle")
    assert rng.calls == [["a"]]


def test_shuffle_single_song_unlisted_now_opens_it():
    po = PlayOrder(RecRng())
    assert po.decide(["a"], None, "next", "button", "shuffle") == {"action": "open", "key": "a"}
    po2 = PlayOrder(RecRng())
    assert po2.decide(["a"], OUTSIDE, "next", "ended", "shuffle") == {"action": "open", "key": "a"}


def test_shuffle_removed_song_never_comes_out():
    """巡りの途中で外した曲は、その後は出ない（巡りをまたいでも）。"""
    for pick in ("first", "last"):
        po = PlayOrder(RecRng(pick))
        keys = ["a", "b", "c", "d", "e"]
        now = drive(po, keys, "a", 1)[-1]
        keys2 = [k for k in keys if k != "c"]
        plays = drive(po, keys2, now, 12)
        assert "c" not in plays[1:]
    for seed in SEEDS:
        po = PlayOrder(random.Random(seed))
        keys = key_list(6)
        now = drive(po, keys, "a", 2)[-1]
        gone = "b" if now != "b" else "c"
        keys2 = [k for k in keys if k != gone]
        plays = drive(po, keys2, now, 15)
        assert gone not in plays[1:]


def test_shuffle_removed_now_song_is_not_a_candidate_and_play_continues():
    """いま鳴らしている曲を列から外しても（now が列に無い）、残りの曲が 1 回ずつ出る。"""
    for seed in SEEDS:
        po = PlayOrder(random.Random(seed))
        keys = key_list(5)
        now = drive(po, keys, "a", 1)[-1]
        keys2 = [k for k in keys if k != now]
        plays = drive(po, keys2, now, 8)
        assert now not in plays[1:]
        assert all(x != y for x, y in zip(plays, plays[1:]))


def test_shuffle_added_song_comes_out_in_the_same_cycle():
    """巡りの途中で足した曲は、その巡りのうちに出る。"""
    for pick in ("first", "last"):
        po = PlayOrder(RecRng(pick))
        keys = ["a", "b", "c"]
        now = drive(po, keys, "a", 1)[-1]  # 袋: a と now
        keys2 = keys + ["d"]
        rest = {"a", "b", "c", "d"} - {"a", now}
        plays = drive(po, keys2, now, len(rest))
        assert set(plays[1:]) == rest, (plays, rest)
    for seed in SEEDS:
        po = PlayOrder(random.Random(seed))
        keys = key_list(4)
        now = drive(po, keys, "a", 1)[-1]
        keys2 = keys + ["e"]
        remaining = (set(keys2) - {"a", now})
        plays = drive(po, keys2, now, len(remaining))
        assert set(plays[1:]) == remaining
        assert "e" in plays[1:]


def test_shuffle_reorder_changes_nothing_but_candidate_order():
    """並べ替えても、重なりも取りこぼしも出ない（毎回並べ替えながら続ける）。"""
    for seed in SEEDS:
        rnd = random.Random(1000 + seed)
        po = PlayOrder(random.Random(seed))
        keys = key_list(6)
        now = "a"
        plays = [now]
        for _ in range(5 * 3):
            order = list(keys)
            rnd.shuffle(order)
            r = po.decide(order, plays[-1], "next", "button", "shuffle")
            assert r["action"] == "open"
            plays.append(r["key"])
        for m in range(3):
            assert_all_once(plays[m * 5: m * 5 + 6], keys)
        assert all(x != y for x, y in zip(plays, plays[1:]))


def test_shuffle_reorder_candidates_follow_given_order():
    rng = RecRng("first")
    po = PlayOrder(rng)
    po.decide(["a", "b", "c", "d"], "a", "next", "button", "shuffle")
    assert rng.calls[-1] == ["b", "c", "d"]
    po.reset()
    po.decide(["d", "c", "b", "a"], "a", "next", "button", "shuffle")
    assert rng.calls[-1] == ["d", "c", "b"]


def test_shuffle_default_rng_works():
    po = PlayOrder()
    keys = key_list(4)
    plays = drive(po, keys, "a", 9)
    for m in range(3):
        assert_all_once(plays[m * 3: m * 3 + 4], keys)


def test_shuffle_keys_not_mutated_and_rng_gets_a_list():
    rng = RecRng("last")
    po = PlayOrder(rng)
    keys = ["c", "a", "b", "d"]
    before = list(keys)
    for d in ("next", "next", "prev", "next", "prev"):
        po.decide(keys, "a", d, "button", "shuffle")
        assert keys == before
    po.peek(keys, "a", "next", "shuffle")
    po.peek(keys, "a", "prev", "shuffle")
    assert keys == before


# ---------------------------------------------------------------- shuffle: prev

def test_shuffle_prev_walks_back_in_played_order():
    """A→B→C と進んだ後、prev が B、もう 1 回で A、その先は stop。"""
    po = PlayOrder(RecRng(["b", "c"]))
    now = script_play(po, ABCD, "a", ["b", "c"])
    assert now == "c"
    assert po.decide(list(ABCD), "c", "prev", "button", "shuffle") == {"action": "open", "key": "b"}
    assert po.decide(list(ABCD), "b", "prev", "button", "shuffle") == {"action": "open", "key": "a"}
    assert po.decide(list(ABCD), "a", "prev", "button", "shuffle") == {"action": "stop", "key": None}


def test_shuffle_prev_ignores_source():
    for source in ("ended", "button"):
        po = PlayOrder(RecRng(["b", "c"]))
        script_play(po, ABCD, "a", ["b", "c"])
        assert po.decide(list(ABCD), "c", "prev", source, "shuffle") == {"action": "open", "key": "b"}


def test_shuffle_prev_skips_removed_songs():
    po = PlayOrder(RecRng(["b", "c", "d"]))
    script_play(po, ABCD, "a", ["b", "c", "d"])
    keys = ["a", "c", "d"]  # b を外した
    assert po.decide(list(keys), "d", "prev", "button", "shuffle") == {"action": "open", "key": "c"}
    assert po.decide(list(keys), "c", "prev", "button", "shuffle") == {"action": "open", "key": "a"}


def test_shuffle_prev_stop_when_history_runs_out():
    po = PlayOrder(RecRng(["b"]))
    script_play(po, ABCD, "a", ["b"])
    assert po.decide(list(ABCD), "b", "prev", "button", "shuffle") == {"action": "open", "key": "a"}
    for _ in range(2):
        assert po.decide(list(ABCD), "a", "prev", "button", "shuffle") == {"action": "stop", "key": None}


def test_shuffle_prev_fresh_state_n_gt_1_stops_and_single_same():
    po = PlayOrder(RecRng())
    assert po.decide(list(ABCD), "a", "prev", "button", "shuffle") == {"action": "stop", "key": None}
    assert po.decide(list(ABCD), None, "prev", "button", "shuffle") == {"action": "stop", "key": None}
    assert po.decide([], None, "prev", "button", "shuffle") == {"action": "stop", "key": None}
    assert po.decide([], "a", "prev", "button", "shuffle") == {"action": "stop", "key": None}
    # n=1 でいまの曲なら same（履歴が空でも）
    assert po.decide(["a"], "a", "prev", "button", "shuffle") == {"action": "same", "key": "a"}
    # n=1 でも、いまの曲がその曲でなければ（履歴が空なら）stop
    assert po.decide(["a"], "b", "prev", "button", "shuffle") == {"action": "stop", "key": None}
    assert po.decide(["a"], None, "prev", "button", "shuffle") == {"action": "stop", "key": None}


def test_shuffle_prev_single_song_same_even_after_history_consumed():
    po = PlayOrder(RecRng(["b"]))
    script_play(po, ["a", "b"], "a", ["b"])
    # 列が b だけになった: 履歴 [a] は列に無い → 尽きて、列が 1 曲でいまの曲 → same
    assert po.decide(["b"], "b", "prev", "button", "shuffle") == {"action": "same", "key": "b"}


def test_shuffle_next_after_prev_draws_from_bag_not_history():
    """prev の後の next は、袋から引く（履歴の続きを進まない）。prev は袋を変えない。"""
    keys = ["a", "b", "c", "d"]
    rng = RecRng(["b", "c", "d"])
    po = PlayOrder(rng)
    script_play(po, keys, "a", ["b", "c"])           # 袋 {a,b,c}・履歴 [a,b]
    assert po.decide(list(keys), "c", "prev", "button", "shuffle") == {"action": "open", "key": "b"}
    rng.calls.clear()
    r = po.decide(list(keys), "b", "next", "button", "shuffle")
    # 巡りで出ていない d だけが候補（履歴をなぞって c を返さない・袋から b/a/c が戻らない）
    assert rng.calls == [["d"]]
    assert r == {"action": "open", "key": "d"}


def test_shuffle_prev_does_not_push_now_to_history():
    """prev は履歴へ now を足さない: prev で b に戻った後、prev をもう 1 回で a（c に戻らない）。"""
    po = PlayOrder(RecRng(["b", "c"]))
    script_play(po, ABCD, "a", ["b", "c"])
    assert po.decide(list(ABCD), "c", "prev", "button", "shuffle")["key"] == "b"
    assert po.decide(list(ABCD), "b", "prev", "button", "shuffle")["key"] == "a"


def test_shuffle_prev_consumes_history_even_when_stop():
    """取り出した物は履歴から消える: 全部外されて stop になった後、曲を列に戻しても、さかのぼれない。"""
    po = PlayOrder(RecRng(["b"]))
    script_play(po, ABCD, "a", ["b"])                # 履歴 [a]
    assert po.decide(["b", "c"], "b", "prev", "button", "shuffle") == {"action": "stop", "key": None}
    assert po.decide(list(ABCD), "b", "prev", "button", "shuffle") == {"action": "stop", "key": None}


@pytest.mark.parametrize("hmax", [1, 3, 4])
def test_shuffle_history_max_forgets_old(hmax):
    """history_max を超えた古い分は、さかのぼれない（新しい方から hmax 曲だけ戻れる）。"""
    keys = key_list(7)
    targets = ["b", "c", "d", "e", "f", "g"]
    po = PlayOrder(RecRng(list(targets)), history_max=hmax)
    now = script_play(po, keys, "a", targets)
    assert now == "g"
    back = []
    for _ in range(hmax + 2):
        r = po.decide(list(keys), now, "prev", "button", "shuffle")
        if r["action"] == "stop":
            break
        back.append(r["key"])
        now = r["key"]
    expected = ["f", "e", "d", "c", "b", "a"][:hmax]
    assert back == expected


def test_shuffle_history_max_default_is_large():
    keys = key_list(6)
    # 履歴は 200 を超えない範囲（40 手）で全部戻れる
    po = PlayOrder(RecRng("first"))
    plays = drive(po, keys, "a", 40)
    now = plays[-1]
    back = []
    for _ in range(40):
        r = po.decide(list(keys), now, "prev", "button", "shuffle")
        assert r["action"] == "open"
        back.append(r["key"])
        now = r["key"]
    assert back == list(reversed(plays[:-1]))


# ---------------------------------------------------------------- reset と、shuffle 以外での状態の破棄

def drained_state(po_rng_script=("b", "c")):
    rng = RecRng(list(po_rng_script))
    po = PlayOrder(rng)
    script_play(po, ABCD, "a", list(po_rng_script))
    return po, rng


def test_reset_clears_bag_and_history():
    po, rng = drained_state()
    po.reset()
    assert po.decide(list(ABCD), "c", "prev", "button", "shuffle") == {"action": "stop", "key": None}
    rng.pick = "first"
    rng.calls.clear()
    po.decide(list(ABCD), "c", "next", "button", "shuffle")
    assert rng.calls == [["a", "b", "d"]]  # 袋が空: now 以外の全部


@pytest.mark.parametrize("mode", ["off", "one", "all"])
@pytest.mark.parametrize("direction", ["next", "prev"])
@pytest.mark.parametrize("keys", [[], ["a"], ABCD], ids=["empty", "one", "four"])
def test_non_shuffle_decide_drops_bag_and_history(mode, direction, keys):
    """shuffle 以外で decide を 1 回呼ぶと、袋と履歴が捨てられる（結果が stop でも same でも）。"""
    po, rng = drained_state()
    po.decide(list(keys), "c", direction, "button", mode)
    assert po.decide(list(ABCD), "c", "prev", "button", "shuffle") == {"action": "stop", "key": None}
    rng.pick = "first"
    rng.calls.clear()
    po.decide(list(ABCD), "c", "next", "button", "shuffle")
    assert rng.calls == [["a", "b", "d"]]


@pytest.mark.parametrize("mode", ["off", "one", "all"])
@pytest.mark.parametrize("direction", ["next", "prev"])
def test_non_shuffle_peek_keeps_bag_and_history(mode, direction):
    """shuffle 以外で peek を呼んでも、袋と履歴は捨てられない。"""
    po, rng = drained_state()
    for _ in range(3):
        po.peek(list(ABCD), "c", direction, mode)
    rng.pick = "first"
    rng.calls.clear()
    assert po.decide(list(ABCD), "c", "prev", "button", "shuffle") == {"action": "open", "key": "b"}
    assert rng.calls == []
    r = po.decide(list(ABCD), "b", "next", "button", "shuffle")
    assert rng.calls == [["d"]]  # 袋 {a,b,c} が残っている
    assert r == {"action": "open", "key": "d"}


# ---------------------------------------------------------------- peek

PEEK_NEXT = [(k, s, c.split()) for k, s, c in NEXT_ROWS]


@pytest.mark.parametrize("keys,sym,codes", PEEK_NEXT, ids=lambda v: repr(v)[:30])
def test_peek_next_matches_button_table(keys, sym, codes):
    now = now_of(sym)
    rng = RecRng()
    po = PlayOrder(rng)
    for mode, code in (("off", codes[1]), ("one", codes[3]), ("all", codes[5])):
        before = list(keys)
        assert po.peek(keys, now, "next", mode) is (code != "S"), (mode, code)
        assert keys == before
    assert rng.calls == []


@pytest.mark.parametrize("keys,sym,off,one,al", PREV_ROWS, ids=lambda v: repr(v)[:30])
def test_peek_prev_matches_table(keys, sym, off, one, al):
    now = now_of(sym)
    rng = RecRng()
    po = PlayOrder(rng)
    for mode, code in (("off", off), ("one", one), ("all", al)):
        assert po.peek(keys, now, "prev", mode) is (code != "S"), (mode, code)
    assert rng.calls == []


def preface(po, steps):
    keys = list(ABCD)
    now = "a"
    for d in steps:
        r = po.decide(list(keys), now, d, "button", "shuffle")
        if r["action"] == "open":
            now = r["key"]
    return now


PEEK_STEPS = [
    [], ["next"], ["next", "next"], ["next", "next", "prev"],
    ["next", "prev", "prev"], ["next", "next", "next", "next", "next"],
    ["next", "next", "prev", "prev", "prev"],
]


def peek_queries(now):
    return [
        (list(ABCD), now), (list(ABCD), None), (list(ABCD), OUTSIDE),
        ([], now), ([], None), ([now], now), ([now, "q"], now), (["q"], now),
        (["q"], None), (["a"], OUTSIDE), (["a"], "a"), (["a", "b"], "b"),
        (["d", "c", "b", "a"], now), ([k for k in ABCD if k != "a"], now),
        ([k for k in ABCD if k not in ("a", "b")], now),
    ]


@pytest.mark.parametrize("steps", PEEK_STEPS, ids=lambda s: "-".join(s) or "fresh")
@pytest.mark.parametrize("direction", ["next", "prev"])
def test_peek_shuffle_matches_decide_and_changes_nothing(steps, direction):
    """受け入れ 5: shuffle の全部の場面で peek == (decide(button) != stop)。peek は状態を変えず、乱数の係を呼ばない。"""
    probe = CountRandom(11)
    now0 = preface(PlayOrder(probe), steps)
    for keys, now in peek_queries(now0):
        rng1 = CountRandom(11)
        po1 = PlayOrder(rng1)
        assert preface(po1, steps) == now0
        calls_before = rng1.n_calls
        before = list(keys)
        got = [po1.peek(keys, now, direction, "shuffle") for _ in range(3)]
        assert keys == before
        assert rng1.n_calls == calls_before, "peek が乱数の係を呼んだ"
        po2 = PlayOrder(CountRandom(11))
        preface(po2, steps)
        expect = po2.decide(list(keys), now, direction, "button", "shuffle")
        assert got == [expect["action"] != "stop"] * 3, (keys, now, direction, expect)
        # peek の後の decide が、peek をしなかった場合と同じ
        assert po1.decide(list(keys), now, direction, "button", "shuffle") == expect


@pytest.mark.parametrize("steps", PEEK_STEPS, ids=lambda s: "-".join(s) or "fresh")
def test_peek_does_not_change_later_sequence(steps):
    """peek を挟んでも挟まなくても、その後の next/prev の列が同じ。"""
    def run(with_peek):
        po = PlayOrder(CountRandom(21))
        now = preface(po, steps)
        out = []
        for d in ("next", "next", "prev", "next", "next", "next", "prev"):
            if with_peek:
                for dd in ("next", "prev"):
                    po.peek(list(ABCD), now, dd, "shuffle")
                    po.peek(list(ABCD), now, dd, "off")
            r = po.decide(list(ABCD), now, d, "button", "shuffle")
            out.append(r)
            if r["action"] == "open":
                now = r["key"]
        return out
    assert run(True) == run(False)


def test_peek_shuffle_next_true_unless_empty():
    po = PlayOrder(RecRng())
    assert po.peek([], None, "next", "shuffle") is False
    assert po.peek([], "a", "next", "shuffle") is False
    assert po.peek(["a"], "a", "next", "shuffle") is True
    assert po.peek(["a"], None, "next", "shuffle") is True
    assert po.peek(["a", "b"], "a", "next", "shuffle") is True


def test_peek_shuffle_prev_depends_on_history():
    po = PlayOrder(RecRng(["b"]))
    assert po.peek(list(ABCD), "a", "prev", "shuffle") is False  # 履歴が空
    assert po.peek(["a"], "a", "prev", "shuffle") is True        # 1 曲でいまの曲
    script_play(po, ABCD, "a", ["b"])
    assert po.peek(list(ABCD), "b", "prev", "shuffle") is True
    assert po.peek(["b", "c"], "b", "prev", "shuffle") is False  # 履歴の a は列に無い
    # peek は履歴を消さない: その後の本物の prev が a に戻れる
    assert po.decide(list(ABCD), "b", "prev", "button", "shuffle") == {"action": "open", "key": "a"}
