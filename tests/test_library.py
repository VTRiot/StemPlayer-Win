"""P2-6a 段 6a-1: 分離済みの曲の一覧と、消す道（app/library.py）の試験。受け入れ条件 L1〜L4・D1〜D6・W2・W3。

ファイルは全部 tmp_path の下の作り物（小さい WAV）。本物の _work/ と MusicSource/ の曲には触らない。本物の ffmpeg も曲も使わない
（曲名を読む ffmpeg は偽物の模型。本物の曲での実測は未実施）。

作りの型: 動きの確かめは「場面（sc_…）」の関数にする。場面は、試験の本体（本物の library.py）と、変異の試験
（library.py の文を 1 か所だけ書き換えた物を、メモリー上で作って同じ場面を通し、AssertionError で落ちる事を見る）の両方から呼ぶ。
変異はメモリー上だけで作る（ディスクの library.py は書き換えない。試験の最後に内容の一致も確かめる）。
"""
from __future__ import annotations

import ast
import hashlib
import os
import re
import shutil
import subprocess
import time
import types
from collections import namedtuple
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from app import library
from stemcore import config
from stemcore.stemset import META_NAME, STEM_NAMES

REPO = Path(__file__).resolve().parents[1]
SRC = Path(library.__file__)
FRAMES = 4410          # 作り物の WAV の長さ（サンプル。0.1 秒）。値に意味は無い
WAVS = [f"{n}.wav" for n in STEM_NAMES]
ALLOWED = set(WAVS) | {META_NAME}

Cache = namedtuple("Cache", "id key folder song root")


# ---------------------------------------------------------------- 道具
def sha_of(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def make_cache(base: Path, seed: str, *, key: str | None = None, frames: int = FRAMES, song: bool = True,
               mtime_ns: int | None = None) -> Cache:
    """base/stems_cache/<64 桁> に、作り物の結果を、製品と同じ作り（.tmp に作って rename）で作る。"""
    root = base / "stems_cache"
    root.mkdir(parents=True, exist_ok=True)
    cid = hashlib.sha256(f"id-{seed}".encode()).hexdigest()
    key = key or hashlib.sha256(f"song-{seed}".encode()).hexdigest()
    songs = base / "songs"
    songs.mkdir(exist_ok=True)
    song_path = songs / f"{seed}.mp3"
    if song:
        song_path.write_bytes(b"fake mp3 " + seed.encode())
    tmp = root / (cid + ".tmp")
    tmp.mkdir()
    rate = config.load()["audio"]["sample_rate"]
    sf.write(tmp / WAVS[0], np.zeros((frames, 2), dtype=np.float32), rate, subtype="FLOAT")
    for name in WAVS[1:]:
        shutil.copyfile(tmp / WAVS[0], tmp / name)
    import json
    meta = {"job": 1, "source": {"path": str(song_path), "size": 1, "mtime": "x", "sha256": key},
            "model": {"name": "m"}, "samples": frames, "check": {}, "skipped": 0}
    (tmp / META_NAME).write_text(json.dumps(meta), encoding="utf-8")
    final = root / cid
    tmp.rename(final)
    if mtime_ns is not None:
        os.utime(final, ns=(mtime_ns, mtime_ns))
    return Cache(cid, key, final, song_path, root)


def snapshot(base: Path, exclude: Path | None = None) -> dict:
    """base の下の全部（名前→中身の SHA-256。フォルダは None）。exclude の下は数えない。"""
    snap: dict = {}
    for dp, dn, fn in os.walk(base):
        for name in dn + fn:
            p = Path(dp) / name
            if exclude is not None and (p == exclude or exclude in p.parents):
                continue
            snap[str(p.relative_to(base))] = None if name in dn else sha_of(p)
    return snap


def make_link(link: Path, target: Path) -> None:
    """リンク（無理なら、権限の要らないジャンクション）を作る。どちらも作れなければ「未実施」で飛ばす。"""
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except (OSError, NotImplementedError):
        pass
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True,
                       creationflags=no_window)
    if r.returncode != 0 or not link.exists():
        pytest.skip("未実施（この環境ではリンクもジャンクションも作れなかった）")


class FakeFfmpeg:
    """曲名を読む ffmpeg の模型。出力は曲のパス → (終了コード, 標準出力) か、投げる例外。"""

    def __init__(self, outputs: dict) -> None:
        self.outputs = outputs
        self.calls: list = []

    def __call__(self, args, timeout):
        self.calls.append((list(args), timeout))
        out = self.outputs[args[args.index("-i") + 1]]
        if isinstance(out, BaseException):
            raise out
        return types.SimpleNamespace(returncode=out[0], stdout=out[1])


# ---------------------------------------------------------------- 場面（本物にも変異にも通す）
def sc_delete_scope(mod, base: Path) -> None:
    """D1: 消すのは、その結果のフォルダの中身だけ。曲・結果のフォルダ（ハードリンク先）・覚え・ほかの結果は 1 バイトも変わらない。"""
    a = make_cache(base, "a")
    make_cache(base, "b")
    stems = base / "stems" / "job1"
    stems.mkdir(parents=True)
    for n in WAVS:
        os.link(a.folder / n, stems / n)
    (base / "memory.json").write_text("{}", encoding="utf-8")
    before = snapshot(base, exclude=a.folder)
    res = mod.Library(a.root).delete(a.id, a.key)
    assert res.get("ok") is True and res.get("id") == a.id and res.get("files") == 5, res
    assert not a.folder.exists()
    assert snapshot(base, exclude=a.folder) == before
    assert all((stems / n).exists() for n in WAVS)


def sc_wrong_key(mod, base: Path) -> None:
    """D2: 画面が言った指紋と違う結果は、何も消さずに断る。"""
    a = make_cache(base, "a")
    b = make_cache(base, "b")
    before = snapshot(base)
    lib = mod.Library(a.root)
    for bad in (b.key, None):
        assert lib.delete(a.id, bad) == {"ok": False, "reason": "key_mismatch"}
    for bad in ("xyz", 5, "0" * 63):
        assert lib.delete(a.id, bad) == {"ok": False, "reason": "bad_key"}
    assert snapshot(base) == before


def sc_key_unreadable(mod, base: Path) -> None:
    """D2: meta.json が読めない結果は、画面も null（壊れた結果）と言った時だけ消せる。ほかの指紋では消せない。"""
    a = make_cache(base, "a")
    (a.folder / META_NAME).write_text("{ not json", encoding="utf-8")
    before = snapshot(base)
    lib = mod.Library(a.root)
    assert lib.delete(a.id, a.key) == {"ok": False, "reason": "key_mismatch"}
    assert snapshot(base) == before
    res = lib.delete(a.id, None)
    assert res["ok"] is True, res
    assert not a.folder.exists()


def sc_bad_ids(mod, base: Path) -> None:
    """D2: 名前の形が悪い・置き場の外を指す（.. ・絶対パス・区切り入り）・大文字の名前は、何も消さずに断る。"""
    a = make_cache(base, "a")
    n = 0
    while True:   # 名前に a〜f が入る結果を 1 つ、大文字のフォルダ名にする（名前の形の確かめだけが止められる物）
        c = make_cache(base, f"upper{n}")
        if c.id != c.id.upper():
            break
        n += 1
    os.rename(c.folder, c.root / c.id.upper())
    before = snapshot(base)
    lib = mod.Library(a.root)
    ids = ["..", "../" + a.id, "..\\" + a.id, str(a.root), str(a.folder), a.id + "\n", a.id[:-1], a.id + "0",
           a.id + "/", a.id + "\\", "", None, 5, c.id.upper()]
    for bad in ids:
        res = lib.delete(bad, a.key)
        assert res == {"ok": False, "reason": "bad_id"}, (bad, res)
    assert snapshot(base) == before


def sc_unexpected(mod, base: Path) -> None:
    """D2: 知らない物が入ったフォルダは、何も消さずに断る（rmtree を使わない）。"""
    lib = None
    for i, kind in enumerate(("file", "dir")):
        c = make_cache(base, f"x{i}")
        if kind == "file":
            (c.folder / "notes.txt").write_text("keep me", encoding="utf-8")
        else:
            (c.folder / "sub").mkdir()
            (c.folder / "sub" / "inner.txt").write_text("keep me", encoding="utf-8")
        before = snapshot(base)
        lib = mod.Library(c.root)
        res = lib.delete(c.id, c.key)
        assert res == {"ok": False, "reason": "unexpected_content"}, (kind, res)
        assert snapshot(base) == before
        row = next(r for r in lib.list_songs()["items"] if r["id"] == c.id)
        assert row["valid"] is False and row["unexpected"] is True   # 一覧では壊れた結果（開けない）


def sc_links(mod, base: Path) -> None:
    """D2: リンク・ジャンクションは、指す先（置き場の外）も含めて、何も消さずに断る。一覧にも出ない。"""
    a = make_cache(base, "a")
    decoy = make_cache(base / "outside", "decoy")   # 置き場の外の、消えてはいけない結果（中身は消す道が受け付ける形）
    link = a.root / hashlib.sha256(b"link").hexdigest()
    make_link(link, decoy.folder)
    before = snapshot(decoy.folder.parent)
    res = mod.Library(a.root).delete(link.name, decoy.key)
    assert res == {"ok": False, "reason": "not_plain"}, res
    assert snapshot(decoy.folder.parent) == before
    assert link.name not in [r["id"] for r in mod.Library(a.root).list_songs()["items"]]


def sc_in_use(mod, base: Path) -> None:
    """D4（直し）: いま開いている曲と同じ指紋の結果は、どれも消せない。別の曲の結果は消せる。busy の間は何も消せない。"""
    now = time.time_ns()
    a = make_cache(base, "a", mtime_ns=now)
    old = make_cache(base, "a_old", key=a.key, mtime_ns=now - 10_000_000_000)
    b = make_cache(base, "b")
    c = make_cache(base, "c")
    lib = mod.Library(a.root)
    assert lib.delete(a.id, a.key, open_key=a.key) == {"ok": False, "reason": "in_use"}
    assert lib.delete(old.id, old.key, open_key=a.key) == {"ok": False, "reason": "in_use"}
    assert a.folder.exists() and old.folder.exists()
    assert lib.delete(c.id, c.key, busy=True) == {"ok": False, "reason": "busy"}
    assert c.folder.exists()
    assert lib.delete(b.id, b.key, open_key=a.key)["ok"] is True
    assert not b.folder.exists()


def sc_partial(mod, base: Path) -> None:
    """D5: meta.json が最初に消える。途中で失敗したら、残りは壊れた結果として出て、もう一度消せる。"""
    a = make_cache(base, "a")
    lib = mod.Library(a.root)
    calls: list = []
    real = os.unlink

    def flaky(path, *args, **kw):
        calls.append(Path(path))
        if len(calls) == 2:
            raise PermissionError("locked")
        return real(path, *args, **kw)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "unlink", flaky)
        res = lib.delete(a.id, a.key)
    assert calls[0].name == META_NAME, calls
    assert res == {"ok": False, "reason": "partial", "deleted": 1, "left": WAVS}, res
    row = next(r for r in lib.list_songs()["items"] if r["id"] == a.id)
    assert row["valid"] is False and row["key"] is None
    again = lib.delete(a.id, row["key"])
    assert again["ok"] is True, again
    assert not a.folder.exists()


def sc_range(mod, base: Path) -> None:
    """D3: 消す道が呼ぶ os.unlink・os.rmdir の対象は、全部、置き場の直下の 1 つのフォルダの下。rmtree・remove・rename は呼ばない。"""
    a = make_cache(base, "a")
    b = make_cache(base, "b")
    (b.folder / "notes.txt").write_text("x", encoding="utf-8")
    unlinks: list = []
    rmdirs: list = []
    others: list = []
    real_unlink, real_rmdir = os.unlink, os.rmdir

    def rec_unlink(path, *args, **kw):
        unlinks.append(Path(path))
        return real_unlink(path, *args, **kw)

    def rec_rmdir(path, *args, **kw):
        rmdirs.append(Path(path))
        return real_rmdir(path, *args, **kw)

    def rec_other(*args, **kw):
        others.append(args)
        raise AssertionError("消す道が呼んではいけない物を呼んだ")

    lib = mod.Library(a.root)
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(os, "unlink", rec_unlink)
        mp.setattr(os, "rmdir", rec_rmdir)
        for target in (os, shutil):
            for name in ("remove", "rename", "replace") if target is os else ("rmtree", "move"):
                mp.setattr(target, name, rec_other)
        lib.delete(b.id, b.key)              # 知らない物入り: 断る
        lib.delete(a.id, b.key)              # 指紋違い: 断る
        lib.delete("../" + a.id, a.key)      # 名前の形: 断る
        assert unlinks == [] and rmdirs == []
        assert lib.delete(a.id, a.key)["ok"] is True
    assert others == []
    assert len(unlinks) == 5 and all(p.parent == a.folder and p.name in ALLOWED for p in unlinks), unlinks
    assert rmdirs == [a.folder], rmdirs


def sc_no_delete_on_list(mod, base: Path) -> None:
    """D6: 一覧を出す（タグを読む場合も）道は、何も消さない・動かさない・書き換えない。"""
    a = make_cache(base, "a")
    make_cache(base, "b")
    fake = FakeFfmpeg({str(a.song): (0, b"title=T\n"), str(base / "songs" / "b.mp3"): (0, b"")})
    lib = mod.Library(a.root, run_ffmpeg=fake)
    calls: list = []

    def rec(*args, **kw):
        calls.append(args)
        raise AssertionError("一覧の道が書き換えの道具を呼んだ")

    before = snapshot(base)
    with pytest.MonkeyPatch.context() as mp:
        for name in ("unlink", "rmdir", "remove", "rename", "replace", "utime", "mkdir"):
            mp.setattr(os, name, rec)
        mp.setattr(shutil, "rmtree", rec)
        lib.list_songs(read_tags=True)
        lib.refresh_tags()
        lib.list_songs()
    assert calls == []
    assert snapshot(base) == before


def sc_list_filter(mod, base: Path) -> None:
    """L4: .tmp 名・64 桁でない名前・ファイルは一覧に出ない。"""
    a = make_cache(base, "a")
    ghost = hashlib.sha256(b"ghost").hexdigest()
    (a.root / (ghost + ".tmp")).mkdir()
    (a.root / (ghost + ".tmp") / "meta.json").write_text("{}", encoding="utf-8")
    (a.root / ghost[:63]).mkdir()
    (a.root / (ghost[:63] + "g")).mkdir()
    (a.root / hashlib.sha256(b"file").hexdigest()).write_bytes(b"i am a file")
    (a.root / "readme.txt").write_text("x", encoding="utf-8")
    out = mod.Library(a.root).list_songs()
    assert [r["id"] for r in out["items"]] == [a.id], out["items"]
    assert out["count"] == 1


def sc_broken(mod, base: Path) -> None:
    """L3: 壊れた結果（meta が無い・読めない・WAV が欠ける・短い・指紋や長さが無い）は、壊れた結果として出て、消せる。"""
    good = make_cache(base, "good")
    cases = {}
    c = make_cache(base, "nometa")
    (c.folder / META_NAME).unlink()
    cases[c.id] = c
    c = make_cache(base, "garbage")
    (c.folder / META_NAME).write_text("\x00\x01 not json", encoding="utf-8")
    cases[c.id] = c
    c = make_cache(base, "nowav")
    (c.folder / "bass.wav").unlink()
    cases[c.id] = c
    c = make_cache(base, "short")
    (c.folder / "drums.wav").write_bytes(b"RIFF")
    cases[c.id] = c
    import json
    for seed, patch in (("nosha", lambda m: m["source"].pop("sha256")), ("nosamples", lambda m: m.pop("samples")),
                        ("zerosamples", lambda m: m.update(samples=0))):
        c = make_cache(base, seed)
        meta = json.loads((c.folder / META_NAME).read_text(encoding="utf-8"))
        patch(meta)
        (c.folder / META_NAME).write_text(json.dumps(meta), encoding="utf-8")
        cases[c.id] = c
    lib = mod.Library(good.root)
    rows = {r["id"]: r for r in lib.list_songs()["items"]}
    assert rows[good.id]["valid"] is True
    for cid, c in cases.items():
        assert rows[cid]["valid"] is False, c.song.stem
        assert rows[cid]["stale"] is False
    for cid, c in cases.items():
        res = lib.delete(cid, rows[cid]["key"])
        assert res["ok"] is True, (c.song.stem, res)
        assert not c.folder.exists()
    assert good.folder.exists()


def sc_stale(mod, base: Path) -> None:
    """同じ曲（同じ指紋）の結果が 2 つ在る時は 2 行のまま出し、古い方だけに「古い結果」の印。新しい順。"""
    now = time.time_ns()
    new = make_cache(base, "new", mtime_ns=now)
    old = make_cache(base, "old", key=new.key, mtime_ns=now - 10_000_000_000)
    other = make_cache(base, "other", mtime_ns=now - 20_000_000_000)
    items = mod.Library(new.root).list_songs()["items"]
    assert [r["id"] for r in items] == [new.id, old.id, other.id]
    assert [r["stale"] for r in items] == [False, True, False]


def sc_order_real(mod, base: Path) -> None:
    """X11: 実フォルダ（.tmp に作って rename）の更新の時刻が、作られた順として使える。"""
    a = make_cache(base, "first")
    time.sleep(0.05)
    b = make_cache(base, "second")
    assert os.lstat(b.folder).st_mtime_ns > os.lstat(a.folder).st_mtime_ns
    assert [r["id"] for r in mod.Library(a.root).list_songs()["items"]] == [b.id, a.id]


def sc_list_values(mod, base: Path) -> None:
    """L1: 名前・長さ・大きさが出る。親（Library）を作り直しても同じ。合計と注意（知らせるだけ）。"""
    a = make_cache(base, "alpha")
    b = make_cache(base, "beta", frames=FRAMES * 2)
    out = mod.Library(a.root).list_songs()
    rows = {r["id"]: r for r in out["items"]}
    rate = config.load()["audio"]["sample_rate"]
    assert rows[a.id]["title"] == "alpha" and rows[b.id]["title"] == "beta"   # タグが無ければファイルの名前
    assert rows[a.id]["seconds"] == pytest.approx(FRAMES / rate)
    assert rows[b.id]["seconds"] == pytest.approx(FRAMES * 2 / rate)
    for c in (a, b):
        assert rows[c.id]["bytes"] == sum(p.stat().st_size for p in c.folder.iterdir())
        assert rows[c.id]["key"] == c.key and rows[c.id]["song_exists"] is True
        # 場所は、曲の在るフォルダ（検索のため）だけ。曲のファイルのパスや、分離の結果の置き場は返さない
        assert "path" not in rows[c.id] and rows[c.id]["folder"] == str(c.song.parent)
        assert not any(isinstance(v, str) and str(base) in v for k, v in rows[c.id].items() if k != "folder")
    assert out["count"] == 2 and out["total_bytes"] == rows[a.id]["bytes"] + rows[b.id]["bytes"]
    assert mod.Library(a.root).list_songs()["items"] == out["items"]   # 作り直しても同じ
    big = mod.Library(a.root, warn_gb=out["total_bytes"] * 2 / 1e9).list_songs()
    small = mod.Library(a.root, warn_gb=out["total_bytes"] * 0.5 / 1e9).list_songs()
    assert big["warn"] is False and small["warn"] is True
    assert len(big["items"]) == 2 and a.folder.exists() and b.folder.exists()   # 注意が出ても何も消さない
    assert mod.Library(base / "nothing-here").list_songs()["items"] == []        # 置き場が無くても一覧は出る
    assert mod.Library(None).list_songs()["count"] == 0


def sc_tags(mod, base: Path) -> None:
    """L2: タグの曲名が在れば曲名。無い・読めない・曲のファイルが無い・ffmpeg の失敗はファイルの名前。一覧は ffmpeg に頼らず出る。"""
    seeds = {"t1": (0, b";FFMETADATA1\ntitle=Hello\\=World\\;\nartist=X\n"),
             "t2": (0, b";FFMETADATA1\nartist=X\n[STREAM]\ntitle=NotThis\n"),
             "t3": FileNotFoundError("no ffmpeg"),
             "t4": subprocess.TimeoutExpired("ffmpeg", 5),
             "t6": (0, b";FFMETADATA1\ntitle=\x01\x02 \n"),
             "t7": (1, b"title=ErrorOutput\n")}
    caches = {s: make_cache(base, s) for s in seeds}
    nofile = make_cache(base, "t5", song=False)
    fake = FakeFfmpeg({str(c.song): seeds[s] for s, c in caches.items()})
    lib = mod.Library(nofile.root, ffmpeg="ffmpeg-fake", tag_timeout_sec=7, run_ffmpeg=fake)

    def titles():
        return {r["id"]: r["title"] for r in lib.list_songs()["items"]}

    stems = {c.id: s for s, c in {**caches, "t5": nofile}.items()}
    assert titles() == stems and fake.calls == []          # 名前だけで出る。ffmpeg は起こさない
    assert lib.refresh_tags() == 6                         # 曲のファイルが在る 6 曲だけ読む（t5 は読まない）
    assert len(fake.calls) == 6
    for args, timeout in fake.calls:
        assert timeout == 7                                # library_tag_timeout_sec が渡る
        assert args[0] == "ffmpeg-fake" and args[1:3] == ["-v", "error"] and args[-3:] == ["-f", "ffmetadata", "-"]
        assert args[-4] == args[args.index("-i") + 1] and Path(args[-4]).suffix == ".mp3"   # 入力は曲のファイル 1 つ。出力は標準出力
    got = titles()
    assert got[caches["t1"].id] == "Hello=World;"
    for s in ("t2", "t3", "t4", "t6", "t7"):
        assert got[caches[s].id] == s, s                   # タグ無し・失敗は、ファイルの名前
    assert got[nofile.id] == "t5"
    assert lib.refresh_tags() == 0 and len(fake.calls) == 6   # 読んだ曲はもう読まない（失敗も覚える）
    caches["t1"].song.write_bytes(b"changed and longer")   # 曲が書き換わったら読み直す
    assert lib.refresh_tags() == 1
    fake2 = FakeFfmpeg({str(c.song): seeds[s] for s, c in caches.items()})
    lib2 = mod.Library(nofile.root, ffmpeg="ffmpeg-fake", run_ffmpeg=fake2)
    assert {r["title"] for r in lib2.list_songs(read_tags=True)["items"]} >= {"Hello=World;"}   # 読んでから出す形


def sc_ffmpeg_missing(mod, base: Path) -> None:
    """L2: ffmpeg を起こせなくても一覧は出る（本物の起こし方。存在しない名前）。"""
    a = make_cache(base, "a")
    lib = mod.Library(a.root, ffmpeg="no-such-ffmpeg-for-test-0")
    assert lib.refresh_tags() == 1
    assert [r["title"] for r in lib.list_songs(read_tags=True)["items"]] == ["a"]


SCENARIOS = {fn.__name__: fn for fn in (
    sc_delete_scope, sc_wrong_key, sc_key_unreadable, sc_bad_ids, sc_unexpected, sc_links, sc_in_use, sc_partial,
    sc_range, sc_no_delete_on_list, sc_list_filter, sc_broken, sc_stale, sc_order_real, sc_list_values, sc_tags,
    sc_ffmpeg_missing)}


@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_scenario_on_real_library(name, tmp_path):
    SCENARIOS[name](library, tmp_path / name)


# ---------------------------------------------------------------- 変異（W2）
def make_mutant(replacements: list) -> types.ModuleType:
    text = SRC.read_text(encoding="utf-8")
    for old, new in replacements:
        assert text.count(old) == 1, f"変異の対象が 1 か所でない: {old!r}"
        text = text.replace(old, new)
    mod = types.ModuleType("library_mutant")
    mod.__file__ = str(SRC)
    exec(compile(text, "library_mutant", "exec"), mod.__dict__)
    return mod


GUARD_ID = ("if not isinstance(cache_id, str) or not _ID_RE.fullmatch(cache_id):", "if not isinstance(cache_id, str):")
GUARD_PLAIN = ("        if not _plain_dir(st):\n            return self._reject(R_NOT_PLAIN",
               "        if False:\n            return self._reject(R_NOT_PLAIN")
GUARD_PARENT = ("!= os.path.normcase(os.path.realpath(root)):", "!= os.path.normcase(os.path.realpath(root)) and False:")

MUTATIONS = [
    # (名前, 置き換え, 落ちるはずの場面)
    ("id_form_guard_off", [GUARD_ID], ["sc_bad_ids"]),
    ("key_check_off", [("if _meta_key(_read_meta(folder)) != want_key:", "if False:")], ["sc_wrong_key"]),
    ("key_check_ignores_unreadable", [("if _meta_key(_read_meta(folder)) != want_key:",
                                       "if (_meta_key(_read_meta(folder)) or want_key) != want_key:")],
     ["sc_key_unreadable"]),
    ("in_use_off", [("if open_key is not None and want_key == normalize_key(open_key):", "if False:")], ["sc_in_use"]),
    ("busy_off", [("        if busy:\n", "        if False:\n")], ["sc_in_use"]),
    ("unexpected_check_off", [("return self._reject(R_UNEXPECTED, cache_id)", "pass")], ["sc_unexpected"]),
    ("meta_not_first", [("(META_NAME, *_STEM_FILES)", "(*_STEM_FILES, META_NAME)")], ["sc_partial"]),
    ("unlink_outside_folder", [("os.unlink(folder / name)", "os.unlink(root / name)")], ["sc_range", "sc_delete_scope"]),
    ("links_both_guards_off", [GUARD_PLAIN, GUARD_PARENT], ["sc_links"]),
    ("partial_left_empty", [("order[deleted:])", "[])")], ["sc_partial"]),
    ("list_name_filter_off", [("if not _ID_RE.fullmatch(entry.name):", "if False:")], ["sc_list_filter"]),
    ("valid_size_check_off", [(">= need for name in _STEM_FILES", ">= 0 for name in _STEM_FILES")], ["sc_broken"]),
    ("stale_mark_off", [('row["stale"] = row["key"] in seen_keys', 'row["stale"] = False')], ["sc_stale"]),
    ("warn_inverted", [('"warn": total > warn_bytes', '"warn": total < warn_bytes')], ["sc_list_values"]),
    ("order_oldest_first", [('(-item[0]["mtime_ns"], item[0]["id"])', '(item[0]["mtime_ns"], item[0]["id"])')],
     ["sc_stale", "sc_order_real"]),
    ("tag_timeout_ignored", [("self._run(args, self.tag_timeout_sec)", "self._run(args, 0)")], ["sc_tags"]),
]


def test_mutant_harness_control(tmp_path):
    """変異なし（置き換えが空）の物は、全場面を通る。変異の試験の物差しが、それ自身で壊れていない事。"""
    mod = make_mutant([])
    for name, fn in SCENARIOS.items():
        fn(mod, tmp_path / name)


@pytest.mark.parametrize("name,repls,expect", MUTATIONS, ids=[m[0] for m in MUTATIONS])
def test_mutation_is_killed(name, repls, expect, tmp_path):
    before = sha_of(SRC)
    mod = make_mutant(repls)
    killed = []
    for sc in expect:
        try:
            SCENARIOS[sc](mod, tmp_path / sc)
        except AssertionError:
            killed.append(sc)
    assert sha_of(SRC) == before   # ディスクの library.py は書き換えていない（変異はメモリー上だけ）
    assert killed == expect, f"{name}: 落ちるはずの場面 {expect} のうち落ちた物 {killed}"


@pytest.mark.parametrize("guard", [GUARD_PLAIN, GUARD_PARENT], ids=["reparse_check_only", "parent_check_only"])
def test_link_guards_are_defense_in_depth(guard, tmp_path):
    """リンク対策は 2 重（リンク印の確認・解決した親の確認）。どちらか 1 つを外しても、もう 1 つが止める。"""
    sc_links(make_mutant([guard]), tmp_path / "links")


# ---------------------------------------------------------------- そのほか
def test_parse_ffmetadata_title():
    p = library.parse_ffmetadata_title
    assert p(";FFMETADATA1\ntitle=Plain\n") == "Plain"
    assert p(";FFMETADATA1\r\nTITLE=Upper Key\r\n") == "Upper Key"
    assert p("title=a\\=b\\;c\\#d\\\\e\n") == "a=b;c#d\\e"
    assert p("title=line one\\\nline two\n") == "line one"   # 逃がされた改行: 最初の行だけ
    assert p("[STREAM]\ntitle=nope\n") is None
    assert p("artist=x\n") is None and p("") is None and p("title=   \n") is None
    assert p("title=a\x00b\n") == "a b"


def test_library_has_no_parent_or_window_imports():
    """親（JobManager）・配信口・窓を読み込まない（単体で試験できる）。stemcore は config と stemset だけ。"""
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "相対の読み込みは使わない"
            imported.add(node.module)
    assert imported <= {"__future__", "json", "os", "re", "shutil", "stat", "subprocess", "threading", "pathlib",
                        "typing", "stemcore", "stemcore.stemset"}, imported
    attrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    assert "rmtree" not in attrs and "remove" not in attrs and "removedirs" not in attrs


def test_numbers_are_in_config_with_labels():
    """W3: 新しい数字は設定に在り、札（【仮置き】と見直しの合図）が付く。"""
    app = config.load()["app"]
    assert app["library_warn_gb"] == 6 and app["library_tag_timeout_sec"] == 5
    lines = (REPO / "config" / "default.toml").read_text(encoding="utf-8").splitlines()
    for key in ("library_warn_gb", "library_tag_timeout_sec"):
        line = next(ln for ln in lines if ln.startswith(key + " "))
        assert "【仮置き】" in line and "見直しの合図" in line, key
    lib = library.Library(None)
    assert lib.warn_gb == 6 and lib.tag_timeout_sec == 5
