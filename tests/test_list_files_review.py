"""曲の一覧のファイルの保存と開くで、直した穴が戻らない事の受け入れの試験。"""
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from test_list_files import SAVE, WAIT, document, env, info, last, post, result, row, wait_keys, write_list  # noqa: F401


def seeded(e):
    e.new_server()
    a = e.cached("seed")
    assert post(e, "playlist_add", a)["accepted"]
    return a


# ---- R1 保存の窓が返した名前
@pytest.mark.parametrize("answer", ["cancel", "same"])
def test_completed_name_that_exists_asks_again(env, answer):
    e = env
    a = seeded(e)
    target = e.base / "take.v2.stemlist"
    target.write_bytes(b"keep me")
    seen = []

    def save(suggested, start_dir):
        seen.append((suggested, Path(start_dir)))
        assert target.read_bytes() == b"keep me"
        if len(seen) == 1:
            return str(e.base / "take.v2")
        assert len(seen) == 2, "窓を出し続けている"
        return None if answer == "cancel" else str(target)

    e.srv.set_list_dialogs(save, lambda _: None)
    if answer == "cancel":
        result(e, "save", SAVE, reason="dialog_cancelled")
        assert target.read_bytes() == b"keep me"
        assert info(e)["name"] is None
        last(e, 1, "save", "dialog_cancelled")
    else:
        result(e, "save", SAVE, name="take.v2")
        assert json.loads(target.read_bytes()) == document([row(e.songs / "seed.mp3", a["key"])], "take.v2")
        last(e, 1, "save")
    assert seen[1] == ("take.v2.stemlist", e.base)


@pytest.mark.parametrize("chosen,written,exists", [
    ("new.v2", "new.v2.stemlist", False),
    ("done.stemlist", "done.stemlist", True),
    ("DONE2.STEMLIST", "DONE2.STEMLIST", True),
])
def test_names_that_do_not_ask_again(env, chosen, written, exists):
    e = env
    seeded(e)
    if exists:
        (e.base / written).write_bytes(b"old")
    calls = []

    def save(*args):
        calls.append(args)
        return str(e.base / chosen)

    e.srv.set_list_dialogs(save, lambda _: None)
    result(e, "save", SAVE, name=Path(written).stem)
    assert len(calls) == 1
    assert json.loads((e.base / written).read_bytes())["version"] == 1


def test_name_that_cannot_be_completed(env):
    e = env
    seeded(e)
    e.srv.set_list_dialogs(lambda *_: Path(e.base).anchor, lambda _: None)
    result(e, "save", SAVE, reason="write_failed")
    last(e, 1, "save", "write_failed")


# ---- R2 自己試験は、利用者の古い一覧を動かさない
def test_selftest_does_not_migrate(env):
    source = env.base / "playlist.json"
    write_list(source, [row(env.song("old"))])
    before = source.read_bytes()
    env.new_server(selftest=SimpleNamespace(finished=Event()))
    assert env.listing() == (0, [])
    assert source.read_bytes() == before
    assert not (env.base / "playlists").exists()


# ---- R3 状態の返事は 1 つの時点の値
def shown(e):
    p = e.c.state()["playlist"]
    return p["rev"], p["file"]["name"], p["file"]["dirty"], p["file"]["last"], p["picking"]


def bind(e, name):
    e.srv.set_list_dialogs(lambda *_: str(e.base / f"{name}.stemlist"), lambda _: None)
    result(e, "save", SAVE, name=name)


def test_state_is_consistent_while_a_song_is_being_added(env, monkeypatch):
    e = env
    a = seeded(e)
    bind(e, "first")
    before = shown(e)
    assert before[1:3] == ("first", False)
    added, release = Event(), Event()
    real = e.srv.playlist.add

    def add(*args, **kwargs):
        out = real(*args, **kwargs)
        added.set()
        assert release.wait(WAIT)
        return out

    monkeypatch.setattr(e.srv.playlist, "add", add)
    song = e.song("auto")
    try:
        e.srv.note_song(song)
        assert added.wait(WAIT)
        assert shown(e) == before
    finally:
        release.set()
    wait_keys(e, [a["key"], row(song)["key"]])
    after = shown(e)
    assert (after[0], after[1], after[2]) == (before[0] + 1, "first", True)


def test_state_is_consistent_while_a_list_is_being_opened(env, monkeypatch):
    e = env
    seeded(e)
    bind(e, "first")
    source = write_list(e.base / "second.stemlist", [row(e.song("b"))])
    before = shown(e)
    replaced, release = Event(), Event()
    real = e.srv.playlist.replace

    def replace(*args, **kwargs):
        out = real(*args, **kwargs)
        replaced.set()
        assert release.wait(WAIT)
        return out

    monkeypatch.setattr(e.srv.playlist, "replace", replace)
    e.srv.set_list_dialogs(lambda *_: None, lambda _: str(source))
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(post, e, "playlist_open", {})
        try:
            assert replaced.wait(WAIT)
            assert shown(e) == (*before[:4], True)   # 窓の頼みの途中なので picking だけが真
        finally:
            release.set()
        assert pending.result(timeout=WAIT)["accepted"]
    assert shown(e) == (before[0] + 1, "second", False,
                        {"n": 2, "op": "open", "accepted": True, "reason": None}, False)


# ---- R4 窓の例外
@pytest.mark.parametrize("op,body", [("save", SAVE), ("open", {})])
def test_dialog_exception_has_a_reason(env, monkeypatch, op, body):
    e = env
    seeded(e)
    events = []
    monkeypatch.setattr(e.m.log, "write", lambda event, **fields: events.append(event))

    def broken(*_):
        raise RuntimeError("dialog failed")

    e.srv.set_list_dialogs(broken, broken)
    result(e, op, body, reason="no_dialog")
    last(e, 1, op, "no_dialog")
    assert "playlist_dialog_failed" in events
    assert e.c.state()["playlist"]["picking"] is False


# ---- 黙って書いてよいのは、自分が最後に読み書きした中身のままのファイルだけ
def opened(e, source):
    e.new_server()
    e.srv.set_list_dialogs(lambda *_: pytest.fail("save dialog"), lambda _: str(source))
    result(e, "open", {}, name=source.stem)


def asks(e, answer):
    seen = []

    def save(suggested, start_dir):
        seen.append((suggested, Path(start_dir)))
        return answer

    e.srv.set_list_dialogs(save, lambda _: None)
    return seen


@pytest.mark.parametrize("extra", ["none", "duplicate", "invalid", "second_list", "over_limit"])
@pytest.mark.parametrize("answer", ["cancel", "same"])
def test_file_with_omitted_contents_is_not_overwritten_silently(env, monkeypatch, extra, answer):
    e = env
    a, b = row(e.song("a")), row(e.song("b"))
    data = document([a, b], "mixed")
    if extra == "duplicate":
        data["playlists"][0]["items"].append(a)
    elif extra == "invalid":
        data["playlists"][0]["items"].append({"key": "x"})
    elif extra == "second_list":
        data["playlists"].append({"name": "other", "items": []})
    elif extra == "over_limit":
        from stemcore import config
        real = config.load
        monkeypatch.setattr(config, "load", lambda *args, **kw: {
            **real(*args, **kw), "app": {**real(*args, **kw)["app"], "playlist_max_items": 1}})
    source = e.base / "mixed.stemlist"
    source.write_text(json.dumps(data), encoding="utf-8")
    original = source.read_bytes()
    opened(e, source)
    assert info(e)["dirty"] is False
    seen = asks(e, None if answer == "cancel" else str(source))
    if extra == "none":
        result(e, "save", {"as": False}, name="mixed")
        assert seen == []
        return
    if answer == "cancel":
        result(e, "save", {"as": False}, reason="dialog_cancelled")
        assert source.read_bytes() == original
    else:
        result(e, "save", {"as": False}, name="mixed")   # 窓が上書きを確かめた
        assert source.read_bytes() != original
        result(e, "save", {"as": False}, name="mixed")   # 今度は自分が書いた中身なので、窓は出ない
    assert seen == [("mixed", e.base)]


@pytest.mark.parametrize("bound_by", ["open", "save"])
@pytest.mark.parametrize("change", ["other_copy", "deleted"])
def test_file_changed_by_someone_else(env, bound_by, change):
    e = env
    target = e.base / "shared.stemlist"
    if bound_by == "open":
        opened(e, write_list(target, [row(e.song("a"))]))
    else:
        seeded(e)
        bind(e, "shared")
    if change == "deleted":
        target.unlink()
    else:
        write_list(target, [row(e.song("theirs"))])
    theirs = target.read_bytes() if target.exists() else None
    seen = asks(e, None)
    if change == "deleted":
        result(e, "save", {"as": False}, name="shared")
        assert (seen, target.is_file()) == ([], True)
    else:
        result(e, "save", {"as": False}, reason="dialog_cancelled")
        assert target.read_bytes() == theirs
        assert seen == [("shared", e.base)]


@pytest.mark.parametrize("typed", ["fresh.stemlist", "fresh"])
def test_file_that_appears_after_the_dialog_is_kept(env, monkeypatch, typed):
    e = env
    seeded(e)
    target = e.base / "fresh.stemlist"
    seen = []
    real = e.srv.playlist.items

    def items():
        if len(seen) == 1 and not target.exists():   # 窓が閉じた後、書く前に、ほかの StemPlayer が同じ名前で保存した
            target.write_bytes(b"theirs")
        return real()

    monkeypatch.setattr(e.srv.playlist, "items", items)

    def save(suggested, start_dir):
        seen.append((suggested, Path(start_dir)))
        return str(e.base / typed) if len(seen) == 1 else None

    e.srv.set_list_dialogs(save, lambda _: None)
    result(e, "save", SAVE, reason="dialog_cancelled")
    assert target.read_bytes() == b"theirs"
    assert seen[1] == ("fresh.stemlist", e.base)


def test_changed_file_without_a_dialog(env):
    e = env
    seeded(e)
    bind(e, "shared")
    target = write_list(e.base / "shared.stemlist", [row(e.song("theirs"))])
    theirs = target.read_bytes()
    e.srv.set_list_dialogs(None, None)
    result(e, "save", {"as": False}, reason="no_dialog")
    assert target.read_bytes() == theirs
