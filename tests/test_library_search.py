"""Acceptance tests for the search box of the Separated songs window. No browser, audio playback, or real ffmpeg."""
from __future__ import annotations

import json
import os
import subprocess
import time
import tomllib
from pathlib import Path
from threading import Event

import pytest

import node_guard
import support
from app import jobs, server
from app.library import Library
from app.memory import MemoryStore
from app.playlist import PlaylistStore
from stemcore import i18n
from test_library import FakeFfmpeg, make_cache
from test_server import Client
from test_web_library_core import _core_cfg
from test_web_ui import node_exe  # noqa: F401

REPO = Path(__file__).resolve().parents[1]
SUITE = REPO / "tests" / "web_js" / "test_library_search.cjs"


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (b"title=First\\=Song\nartist=One\\;Two\x01Three\nalbum=Set\\#1\n"
         b"album_artist=Ignored\n[STREAM]\nartist=Wrong\nalbum=Wrong\n",
         ("First=Song", "One;Two Three", "Set#1")),
        (b"album_artist=Ensemble\n[STREAM]\ntitle=Wrong\nartist=Wrong\nalbum=Wrong\n",
         ("source", "Ensemble", None)),
        (b"artist=\x01\x02 \nalbum=\x01 \n[STREAM]\nartist=Wrong\nalbum=Wrong\n",
         ("source", None, None)),
        (subprocess.TimeoutExpired("ffmpeg", 2), ("source", None, None)),
    ],
    ids=["global-tags", "album-artist", "empty-tags", "timeout"],
)
def test_tags_title_and_single_read(tmp_path, data, expected):
    cache = make_cache(tmp_path, "source")
    fake = FakeFfmpeg({str(cache.song): (0, data) if isinstance(data, bytes) else data})
    lib = Library(cache.root, tag_timeout_sec=2, run_ffmpeg=fake)
    before = lib.list_songs()["items"][0]
    assert before["title"] == "source" and fake.calls == []
    tagged = lib.list_songs(read_tags=True)["items"][0]
    cached = lib.list_songs(read_tags=True)["items"][0]
    assert len(fake.calls) == 1
    assert fake.calls[0][1] == 2
    for row in (tagged, cached):
        assert row["title"] == expected[0]
        assert row.get("artist", "missing") == expected[1]
        assert row.get("album", "missing") == expected[2]
        for key in ("id", "key", "seconds", "bytes", "valid", "stale", "unexpected", "song_exists", "mtime_ns"):
            assert row[key] == before[key]


@pytest.fixture
def serve(tmp_path):
    instances = []

    def start(lib):
        def unexpected_spawn(*args, **kwargs):
            pytest.fail("一覧の試験から分離を起動した")

        manager = jobs.JobManager(spawn=unexpected_spawn, stems_root=tmp_path / "stems",
                                  cache_root=lib.cache_root)
        app = server.AppServer(manager, web_dir=REPO / "app" / "web", library=lib,
                               memory=MemoryStore.from_config(root=tmp_path / "mem"),
                               playlist=PlaylistStore.session(9))
        instances.append(app)
        app.start()
        return Client(app)

    yield start
    for app in instances:
        app.stop()


def test_list_reply_folder_and_background_tags(tmp_path, serve):
    known = make_cache(tmp_path, "known")
    unknown = make_cache(tmp_path, "unknown")
    meta = unknown.folder / "meta.json"
    data = json.loads(meta.read_text(encoding="utf-8"))
    del data["source"]["path"]
    meta.write_text(json.dumps(data), encoding="utf-8")
    release = Event()
    timeout = support.tcfg()["server_http_timeout_sec"]
    fake = FakeFfmpeg({str(known.song): (0, b"title=Tagged\nartist=Artist\nalbum=Album\n")})

    def read_tags(args, tag_timeout):
        if not release.wait(timeout * 2):
            raise TimeoutError("test did not release ffmpeg")
        return fake(args, tag_timeout)

    client = serve(Library(known.root, run_ffmpeg=read_tags))

    def listing():
        status, _, body = client.get("api/library")
        assert status == 200
        out = json.loads(body)
        return out, {row["id"]: row for row in out["items"]}

    try:
        out, before = listing()
        assert out["tags_pending"] is True and before[known.id]["title"] == "known"
        assert listing()[0]["tags_pending"] is True
    finally:
        release.set()

    deadline = time.monotonic() + timeout
    while True:
        out, after = listing()
        if not out["tags_pending"]:
            break
        assert time.monotonic() < deadline, "background tags did not finish"
        time.sleep(0.01)

    assert len(fake.calls) == 1
    assert out["count"] == 2 and out["total_bytes"] == sum(row["bytes"] for row in after.values())
    assert {key: after[known.id].get(key) for key in ("title", "artist", "album", "folder")} == {
        "title": "Tagged", "artist": "Artist", "album": "Album", "folder": str(known.song.parent),
    }
    for key in ("artist", "album", "folder"):
        assert key in after[unknown.id] and after[unknown.id][key] is None
    assert after[unknown.id]["title"] is None


@pytest.mark.parametrize("lang,key,expected", [
    pytest.param("ja", "search", "曲名・アーティスト・アルバム・フォルダで探す", id="ja-search"),
    pytest.param("en", "search", "Search by title, artist, album or folder", id="en-search"),
    pytest.param("ja", "search_none", "「{query}」に当たる曲はありません。", id="ja-search_none"),
    pytest.param("en", "search_none", "No songs match “{query}”.", id="en-search_none"),
    pytest.param("ja", "search_count", "{count} 曲のうち {shown} 曲", id="ja-search_count"),
    pytest.param("en", "search_count", "{shown} of {count} songs", id="en-search_count"),
])
def test_search_dictionary(lang, key, expected):
    path = REPO / "config" / "lang" / f"{lang}.toml"
    table = tomllib.loads(path.read_text(encoding="utf-8"))["library"]
    assert table.get(key) == expected, f"{lang}: library.{key}"


@pytest.mark.parametrize("lang", ["ja", "en"])
def test_search_web(node_exe, tmp_path, serve, lang):
    i18n.use(lang)
    client = serve(Library(tmp_path / "empty"))
    status, _, body = client.get("app/index.html")
    assert status == 200
    html = tmp_path / "served.html"
    html.write_bytes(body)
    proc = node_guard.run_node(
        [node_exe, "--test", "--test-reporter=spec", str(SUITE)],
        cwd=str(REPO), capture_output=True, encoding="utf-8", text=True,
        env=dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()), STEMPLAYER_INDEX_HTML=str(html)),
        timeout=support.tcfg()["web_node_timeout_sec"],
    )
    assert proc.returncode == 0, f"{proc.stdout}\n{proc.stderr}"


NEL, LINE_SEP, RLO = "\N{NEXT LINE}", "\N{LINE SEPARATOR}", "\N{RIGHT-TO-LEFT OVERRIDE}"


@pytest.mark.parametrize(("lines", "expected"), [
    # 改行の入ったコメント・歌詞の続きの行は、タグとも区画の見出しとも読まない（行の終わりの @ は「次の行へ続く」の印）
    (["title=T", "comment=one@", "artist=Ghost@", "[Verse]@", "title=Ghost", "artist=Real", "album=Al"], ("T", "Real", "Al")),
    (["comment=ends with an escaped backslash@@", "artist=Real"], (None, "Real", None)),
    (["title=first@", "second", "artist=A"], ("first", "A", None)),
    # 行を分けるのは改行だけ。ほかの制御文字と、字の向きを変える印は空白にする
    ([f"artist=One{NEL}Two", f"album=X{LINE_SEP}Y{RLO}Z"], (None, "One Two", "X Y Z")),
    ([f"artist={NEL}{RLO}", "album=B"], (None, None, "B")),
    (["artist=A\N{ARABIC LETTER MARK}B"], (None, "A B", None)),
])
def test_multiline_values_and_control_characters(tmp_path, lines, expected):
    text = "\n".join(lines).replace("@", chr(92)) + "\n"
    cache = make_cache(tmp_path, "source")
    lib = Library(cache.root, run_ffmpeg=FakeFfmpeg({str(cache.song): (0, text.encode("utf-8"))}))
    row = lib.list_songs(read_tags=True)["items"][0]
    assert (row["title"], row["artist"], row["album"]) == (expected[0] or "source", expected[1], expected[2])


def test_tags_edited_while_running_are_read_again(tmp_path, serve):
    """同じ起動の間に、曲のファイルのタグを書き換えた時: 一覧を開き直すと、新しいタグが出る。読むのは変わった時だけ。"""
    cache = make_cache(tmp_path, "known")
    replies = {str(cache.song): (0, b"title=Old\nartist=Before\n")}
    fake = FakeFfmpeg(replies)
    client = serve(Library(cache.root, run_ffmpeg=fake))
    timeout = support.tcfg()["server_http_timeout_sec"]

    def settled():
        deadline = time.monotonic() + timeout
        while True:
            status, _, body = client.get("api/library")
            out = json.loads(body)
            assert status == 200 and "unread_tags" not in out
            if not out["tags_pending"]:
                return out["items"][0]
            assert time.monotonic() < deadline, "background tags did not finish"
            time.sleep(0.01)

    assert settled()["artist"] == "Before"
    replies[str(cache.song)] = (0, b"title=New\nartist=After\n")
    cache.song.write_bytes(cache.song.read_bytes() + b"x")   # 大きさが変わる = 書き換えられた
    row = settled()
    assert (row["title"], row["artist"]) == ("New", "After")
    settled()
    assert len(fake.calls) == 2
