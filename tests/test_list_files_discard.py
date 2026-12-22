"""開く時に、保存していない並びを守る事の受け入れの試験。"""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest

from test_list_files import SAVE, WAIT, env, info, last, post, row, unchanged, wait_keys, write_list  # noqa: F401


def ready(e, *, saved):
    e.new_server()
    a = e.cached("seed")
    assert post(e, "playlist_add", a)["accepted"]
    if saved:
        e.srv.set_list_dialogs(lambda *_: str(e.base / "mine.stemlist"), lambda _: None)
        assert post(e, "playlist_save", SAVE)["accepted"]
    source = write_list(e.base / "other.stemlist", [row(e.song("b"))])
    shown = []

    def pick(_):
        shown.append(1)
        return str(source)

    e.srv.set_list_dialogs(lambda *_: None, pick)
    return a, row(e.songs / "b.mp3")["key"], shown


@pytest.mark.parametrize("answer", ["absent", "null", "empty", "part", "order", "current"])
@pytest.mark.parametrize("saved", [False, True])
def test_unsaved_songs_need_an_answer_for_this_exact_list(env, answer, saved):
    e = env
    _, other, shown = ready(e, saved=saved)
    second = e.cached("second")
    if not saved:
        assert post(e, "playlist_add", second)["accepted"]
    rev, keys = e.listing()
    body = {"absent": {}, "null": {"discard_keys": None}, "empty": {"discard_keys": []},
            "part": {"discard_keys": keys[:-1]}, "order": {"discard_keys": keys[::-1]},
            "current": {"discard_keys": keys}}[answer]
    before, n = unchanged(e), int(saved)
    reply = post(e, "playlist_open", body)
    if saved or answer == "current":
        assert reply == {"accepted": True, "reason": None, "name": "other"}
        assert e.listing() == (rev + 1, [other])
        assert shown == [1]
    else:
        assert reply == {"accepted": False, "reason": "unsaved", "name": None}
        assert unchanged(e) == before
        assert shown == []
        last(e, n + 1, "open", "unsaved")


@pytest.mark.parametrize("value", [True, "1", 1, {}, [1], [None]])
def test_malformed_answer(env, value):
    e = env
    _, _, shown = ready(e, saved=False)
    before, previous = unchanged(e), info(e)["last"]
    assert post(e, "playlist_open", {"discard_keys": value})["reason"] == "bad_request"
    assert (unchanged(e), info(e)["last"], shown) == (before, previous, [])


def test_emptied_list_has_nothing_to_protect(env):
    e = env
    a, other, _ = ready(e, saved=True)
    assert post(e, "playlist_remove", {"key": a["key"]})["accepted"]
    assert info(e)["dirty"] is True
    assert post(e, "playlist_open", {})["accepted"]
    assert e.listing()[1] == [other]


@pytest.mark.parametrize("saved", [False, True])
def test_song_added_while_the_dialog_is_open_is_kept(env, saved):
    e = env
    a, _, _ = ready(e, saved=saved)
    source, auto = e.base / "other.stemlist", e.song("auto")
    entered, release = Event(), Event()

    def pick(_):
        entered.set()
        assert release.wait(WAIT)
        return str(source)

    e.srv.set_list_dialogs(lambda *_: None, pick)
    body = {} if saved else {"discard_keys": e.listing()[1]}
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(post, e, "playlist_open", body)
        try:
            assert entered.wait(WAIT)
            e.srv.note_song(auto)
            wait_keys(e, [a["key"], row(auto)["key"]])
            before = unchanged(e)
        finally:
            release.set()
        assert pending.result(timeout=WAIT) == {"accepted": False, "reason": "unsaved", "name": None}
    assert unchanged(e) == before
    last(e, 1 + int(saved), "open", "unsaved")
