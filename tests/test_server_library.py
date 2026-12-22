"""配信口の、分離済みの曲の一覧の 3 経路（`GET api/library`・`POST api/library_open`・`POST api/library_delete`。P2-6a-3）の試験。

配信口は本物の 127.0.0.1 の口で、http.client から問い合わせる。親は本物の `JobManager`（子は起こさない模型。「分離が起きた」は模型が呼ばれた事で見る）、
一覧と消す道は本物の `Library`（曲名を読む ffmpeg だけ模型）。結果は作り物の小さい WAV。置き場は pytest の一時フォルダだけ（本物の `_work/` と曲には触らない）。
窓も画面も出さない。

場面（`sc_*`）は、配信口の部品（`app.server` か、その文を 1 か所書き換えて作った変異版）を引数に取る関数。本物には全部が通り、
変異版では、書き換えた守りに当たる場面が落ちる（`test_mutation_is_killed`。変異版はメモリー上だけで作り、ディスクの `app/server.py` は書き換えない）。
見ていない物: 画面（6a-4）・本物の ffmpeg が出す形・2 つの起動が同時に消す事（約束しない物）。
"""
from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
import types
from pathlib import Path

import pytest

import support
from app import jobs, server
from app.library import Library
from app.memory import MemoryStore
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path
from test_jobs_open_cached import _hex, _make_cache, _spawn_marker
from test_server import STATE_KEYS, Client

SERVER_PY = Path(server.__file__).resolve()
TAG_OUT = b";FFMETADATA1\ntitle=Tagged Song\n"
LIB_ROUTES = ("library_open", "library_delete")
RESULT_KEYS = {"accepted", "reason", "bytes", "files", "left"}


class _Res:
    def __init__(self, code: int, out: bytes) -> None:
        self.returncode, self.stdout = code, out


def _no_ffmpeg(args, timeout):  # noqa: ANN001, ANN202  タグが読めない ffmpeg の模型
    return _Res(1, b"")


def _build(mod, base: Path, calls: list, *, ffmpeg=_no_ffmpeg, default_library: bool = False):  # noqa: ANN001, ANN202
    """親・配信口（本物の口。起こした）・問い合わせの道具を作る。`default_library` なら、配信口に一覧の部品を渡さない（既定の作り方を見る）。"""
    m = jobs.JobManager(spawn=_spawn_marker(calls), stems_root=base / "stems", cache_root=base / "cache")
    web = base / "web"
    web.mkdir(exist_ok=True)
    (web / "index.html").write_text("<html>idx</html>", encoding="utf-8")
    kw = {} if default_library else {"library": Library(base / "cache", run_ffmpeg=ffmpeg, log=m.log.write)}
    srv = mod.AppServer(m, web_dir=web, memory=MemoryStore.from_config(root=base / "mem"), **kw)
    srv.start()
    return m, srv, Client(srv)


def _post(c: Client, route: str, obj=None, **kw):  # noqa: ANN001, ANN003, ANN201
    st, _h, data = c.post(route, obj, **kw)
    return st, (json.loads(data.decode("utf-8")) if data else None)


def _lib(c: Client) -> tuple[int, dict | None, bytes]:
    st, _h, data = c.get("api/library")
    return st, (json.loads(data.decode("utf-8")) if data else None), data


def _snap(base: Path, skip: tuple[Path, ...] = ()) -> dict[str, str]:
    """base の下の全ファイルの SHA-256（skip の下は除く）。前後で比べて、何も動かなかった事を見る。"""
    out = {}
    for p in sorted(base.rglob("*")):
        if p.is_file() and not any(s == p or s in p.parents for s in skip):
            out[str(p)] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def _wait(cond, what: str) -> None:  # noqa: ANN001
    end = time.monotonic() + support.tcfg()["server_http_timeout_sec"]
    while time.monotonic() < end:
        if cond():
            return
        time.sleep(0.01)
    raise AssertionError(f"待ちが決まらなかった: {what}")


def _songs(base: Path, *names: str) -> list[Path]:
    out = []
    for n in names:
        p = base / n
        p.write_bytes(n.encode() * 4)
        out.append(p)
    return out


# ---------------------------------------------------------------- 場面（本物にも変異版にも通す）
def sc_auth(mod, base: Path, mp) -> None:  # noqa: ANN001  S1（合言葉）
    """合言葉が違う・無い物は、3 経路とも 404。何も動かさない（結果も状態も）。"""
    calls: list = []
    m, srv, c = _build(mod, base, calls)
    try:
        (song,) = _songs(base, "a.mp3")
        name, key = _make_cache(base / "cache", song, "one")
        before = _snap(base)
        for tok in ("wrong", "", srv.token[:-1], srv.token + "x"):
            assert c.get("api/library", token=tok)[0] == 404, tok
            assert c.post("library_open", {"name": name}, token=tok)[0] == 404, tok
            assert c.post("library_delete", {"id": name, "key": key}, token=tok)[0] == 404, tok
        assert _snap(base) == before and m.state == jobs.STATE_A and calls == [] and m.job_counter == 0
        assert c.get("api/library")[0] == 200   # 合言葉が合えば出る（物差しの確認）
    finally:
        srv.stop()


def sc_list(mod, base: Path, mp) -> None:  # noqa: ANN001  S1・S4（一覧の形と、問い合わせの返事が変わらない事）
    """一覧の行・合計。場所は、曲の在るフォルダ（検索のため）だけ。`api/state` の項目は増えない（STATE_KEYS のまま）。"""
    calls: list = []
    m, srv, c = _build(mod, base, calls)
    try:
        sa, sb = _songs(base, "alpha.mp3", "beta.mp3")
        na, _ = _make_cache(base / "cache", sa, "a")
        time.sleep(0.05)
        nb, _ = _make_cache(base / "cache", sb, "b")
        (base / "cache" / "stray.txt").write_text("x", encoding="utf-8")   # 一覧に出ない物
        (base / "cache" / (_hex("tmp") + ".tmp")).mkdir()
        st, got, raw = _lib(c)
        assert st == 200 and got["failed"] is False and got["count"] == 2
        assert [r["id"] for r in got["items"]] == [nb, na]                  # 新しく作られた順
        assert [r["title"] for r in got["items"]] == ["beta", "alpha"]      # 名前だけ（タグは読めない模型）
        assert all(r["valid"] and r["song_exists"] and r["bytes"] > 0 for r in got["items"])
        assert got["total_bytes"] == sum(r["bytes"] for r in got["items"]) and got["warn"] is False
        assert all(r["folder"] == str(sa.parent) for r in got["items"])
        text = json.dumps({**got, "items": [{k: v for k, v in r.items() if k != "folder"} for r in got["items"]]}, ensure_ascii=False)
        assert ".mp3" not in raw.decode("utf-8")
        for leak in (str(base), str(base).replace("\\", "\\\\"), base.name, ".mp3"):   # ほかの項目にパスを入れない
            assert leak not in text, leak
        state = c.state()
        assert set(state) == STATE_KEYS and "library" not in state          # S4: 既存の項目は変わらず、増えない
        assert state["state"] == jobs.STATE_A and calls == []                 # 一覧を取っても、状態は動かず、分離も起きない
    finally:
        srv.stop()


def sc_tags(mod, base: Path, mp) -> None:  # noqa: ANN001  一覧の返事が、ffmpeg の待ちで止まらない
    """ffmpeg の模型を止めたまま一覧を取る: すぐ返り（名前で）、`tags_pending` が真。読みの係は 1 本だけ。
    止めを解くと曲名が出て、`tags_pending` が偽に戻り、同じ曲を読み直さない。"""
    gate = threading.Event()
    calls_ff: list = []

    def slow_ffmpeg(args, timeout):  # noqa: ANN001, ANN202
        calls_ff.append(list(args))
        gate.wait(5)
        return _Res(0, TAG_OUT)

    calls: list = []
    m, srv, c = _build(mod, base, calls, ffmpeg=slow_ffmpeg)
    try:
        (song,) = _songs(base, "plain.mp3")
        _make_cache(base / "cache", song, "t")
        t0 = time.monotonic()
        st, got, _ = _lib(c)
        assert time.monotonic() - t0 < 3.0 and st == 200, "一覧の返事が ffmpeg の待ちで止まった"
        assert got["tags_pending"] is True and got["items"][0]["title"] == "plain"
        _wait(lambda: len(calls_ff) == 1, "ffmpeg の模型が 1 回呼ばれる")
        for _ in range(3):   # 係が動いている間は、取っても係が増えない
            st, got, _ = _lib(c)
            assert got["tags_pending"] is True and got["items"][0]["title"] == "plain"
        gate.set()
        srv._tags_thread.join(5)
        assert not srv._tags_thread.is_alive()
        st, got, _ = _lib(c)
        assert got["items"][0]["title"] == "Tagged Song" and got["tags_pending"] is False
        st, got, _ = _lib(c)
        assert got["tags_pending"] is False and len(calls_ff) == 1   # 読み直さない
        # 曲のファイルが書き換わり、その読みが途中で落ちる時: 1 回だけ起こし、取るたびに起こし直さない
        def broken():  # noqa: ANN202
            raise RuntimeError("読みの係が落ちた")

        srv.library.refresh_tags = broken
        song.write_bytes(song.read_bytes() + b"x")
        assert _lib(c)[1]["tags_pending"] is True
        srv._tags_thread.join(5)
        assert _lib(c)[1]["tags_pending"] is False
        assert calls == []
    finally:
        gate.set()
        srv.stop()


def sc_list_failed(mod, base: Path, mp) -> None:  # noqa: ANN001  一覧が出せなくても、200 と空の一覧（起動も曲を開く道も止めない）
    calls: list = []
    m, srv, c = _build(mod, base, calls)
    try:
        (song,) = _songs(base, "a.mp3")
        name, _ = _make_cache(base / "cache", song, "one")

        def boom(**kw):  # noqa: ANN003, ANN202
            raise OSError("list is broken")

        mp.setattr(srv.library, "list_songs", boom)
        st, got, _ = _lib(c)
        assert st == 200 and got["failed"] is True and got["items"] == [] and got["count"] == 0 and got["tags_pending"] is False
        assert any(e["event"] == "library_list_failed" for e in m.log.entries)
        assert c.state()["state"] == jobs.STATE_A
        assert _post(c, "library_open", {"name": name})[1]["accepted"] is True   # 開く道は一覧に依らない
    finally:
        srv.stop()


def sc_open(mod, base: Path, mp) -> None:  # noqa: ANN001  S2（開く）
    """開く: 受けるのは名前だけ。分離は起こさない。悪い本文・悪い名前は断り、状態は動かない。"""
    calls: list = []
    m, srv, c = _build(mod, base, calls)
    try:
        sa, sb = _songs(base, "a.mp3", "b.mp3")
        na, _ = _make_cache(base / "cache", sa, "a")
        nb, _ = _make_cache(base / "cache", sb, "b")
        view = (m.state, m.select_id, m.job_counter)
        bads = [None, 5, True, ["x"], {"a": 1}, "", "../x", "..\\x", str(base / "cache" / na), na.upper(), na[:-1], na + "0", na + "\n"]
        for bad in bads:
            assert _post(c, "library_open", {"name": bad}) == (200, {"accepted": False, "reason": "bad_id"}), bad
        assert _post(c, "library_open", {"name": _hex("nothing")}) == (200, {"accepted": False, "reason": "not_found"})
        for body in ({}, {"id": na}, {"path": str(sa)}):   # 名前の項目が無い
            assert _post(c, "library_open", body) == (200, {"accepted": False, "reason": "bad_request"}), body
        for raw in (b"not json", b"[1]", b'"x"', b"", b"\xff\xfe"):   # 辞書でない本文
            assert _post(c, "library_open", raw=raw) == (200, {"accepted": False, "reason": "bad_request"}), raw
        assert (m.state, m.select_id, m.job_counter) == view and calls == []
        # 余計な項目（path など）は読まない。開くのは名前の結果だけ
        got = _post(c, "library_open", {"name": na, "path": str(sb), "song": str(sb), "id": nb})
        assert got == (200, {"accepted": True, "reason": None}), got
        assert m.state == jobs.STATE_D and m.selected_path == sa and calls == []   # 分離は起きず、D（読み込み待ち）
        assert _post(c, "library_open", {"name": nb}) == (200, {"accepted": False, "reason": "state"})   # D の間は断る
        assert m.selected_path == sa
        assert c.state()["state"] == jobs.STATE_D
    finally:
        srv.stop()


def sc_delete_scope(mod, base: Path, mp) -> None:  # noqa: ANN001  S2・S3（消す: 名前と指紋だけ。パスは無視。範囲の外は動かない）
    calls: list = []
    m, srv, c = _build(mod, base, calls)
    try:
        sa, sb, sc = _songs(base, "a.mp3", "b.mp3", "c.mp3")
        na, ka = _make_cache(base / "cache", sa, "a")
        nb, kb = _make_cache(base / "cache", sb, "b")
        nc, kc = _make_cache(base / "cache", sc, "c")
        (base / "mem").mkdir(exist_ok=True)
        (base / "mem" / "memory.json").write_text("{}", encoding="utf-8")
        before_all = _snap(base)
        # 断る物（何も消えない）
        bad_ids = [None, 5, ["x"], "", "../x", "..\\x", str(base / "cache" / nb), str(base), nb.upper(), nb[:-1], nb + "\n", "/", "C:\\"]
        for bad in bad_ids:
            got = _post(c, "library_delete", {"id": bad, "key": kb})
            assert got == (200, {"accepted": False, "reason": "bad_id"}), (bad, got)
        for bad in (5, "zz", ["x"], True, kb + "0"):
            assert _post(c, "library_delete", {"id": nb, "key": bad}) == (200, {"accepted": False, "reason": "bad_key"}), bad
        assert _post(c, "library_delete", {"id": nb, "key": ka}) == (200, {"accepted": False, "reason": "key_mismatch"})
        assert _post(c, "library_delete", {"id": nb, "key": None}) == (200, {"accepted": False, "reason": "key_mismatch"})
        assert _post(c, "library_delete", {"id": _hex("none"), "key": kb}) == (200, {"accepted": False, "reason": "not_found"})
        for body in ({}, {"id": nb}, {"key": kb}, {"id": nb, "path": str(sb)}):   # id か key が無い（key 無しを「壊れた結果」と読まない）
            assert _post(c, "library_delete", body) == (200, {"accepted": False, "reason": "bad_request"}), body
        for raw in (b"not json", b"[1]", b""):
            assert _post(c, "library_delete", raw=raw) == (200, {"accepted": False, "reason": "bad_request"}), raw
        assert _snap(base) == before_all and (m.state, m.job_counter) == (jobs.STATE_A, 0) and calls == []
        # 消す: 余計な項目（path・パスらしい物）を付けても、消えるのは名前の 1 件の中だけ
        junk = {"id": nb, "key": kb, "path": str(sb), "song": str(sb), "cache_root": str(base), "root": str(base / "cache"), "files": [str(sa)]}
        st, got = _post(c, "library_delete", junk)
        assert st == 200 and got["accepted"] is True and got["reason"] is None and got["files"] == 5 and got["bytes"] > 0, got
        assert set(got) <= RESULT_KEYS
        assert not (base / "cache" / nb).exists()
        assert _snap(base) == {k: v for k, v in before_all.items() if (base / "cache" / nb) not in Path(k).parents}   # 曲・覚え・ほかの結果は 1 バイトも動かない
        assert _post(c, "library_delete", {"id": nb, "key": kb}) == (200, {"accepted": False, "reason": "not_found"})
        # 壊れた結果（meta 無し）は、key を null と言った時だけ消せる
        broken = _hex("broken")
        (base / "cache" / broken).mkdir()
        stem_path(base / "cache" / broken, STEM_NAMES[0]).write_bytes(b"x")
        assert _post(c, "library_delete", {"id": broken, "key": ka}) == (200, {"accepted": False, "reason": "key_mismatch"})
        assert _post(c, "library_delete", {"id": broken, "key": None})[1]["accepted"] is True
        assert not (base / "cache" / broken).exists() and (base / "cache" / na).is_dir() and (base / "cache" / nc).is_dir()
        raw = c.post("library_delete", {"id": nc, "key": kc})[2].decode("utf-8")   # 返事にパスを入れない
        assert str(base) not in raw and str(base).replace("\\", "\\\\") not in raw
    finally:
        srv.stop()


def sc_delete_state(mod, base: Path, mp) -> None:  # noqa: ANN001  S2（親の状態の守りが、配信口から効く）
    """D の間は何も消せない（busy）。R では、開いている曲と同じ指紋の結果は新旧どちらも消せない（in_use）。別の曲は消せる。"""
    calls: list = []
    m, srv, c = _build(mod, base, calls)
    try:
        sa, sb = _songs(base, "a.mp3", "b.mp3")
        a1, ka = _make_cache(base / "cache", sa, "a1", key_tag="A")
        a2, ka2 = _make_cache(base / "cache", sa, "a2", key_tag="A")   # 同じ曲（同じ指紋）の、保存し直した古い結果
        b1, kb = _make_cache(base / "cache", sb, "b1", key_tag="B")
        assert ka == ka2 != kb
        assert _post(c, "library_open", {"name": a1})[1]["accepted"] is True and m.state == jobs.STATE_D
        assert _post(c, "library_delete", {"id": b1, "key": kb}) == (200, {"accepted": False, "reason": "busy"})
        assert (base / "cache" / b1).is_dir()
        assert m.report_load(1, True) and m.state == jobs.STATE_R
        for victim in (a1, a2):
            assert _post(c, "library_delete", {"id": victim, "key": ka}) == (200, {"accepted": False, "reason": "in_use"}), victim
        assert (base / "cache" / a1).is_dir() and (base / "cache" / a2).is_dir()
        got = _post(c, "library_delete", {"id": b1, "key": kb})
        assert got[1]["accepted"] is True, got
        assert not (base / "cache" / b1).exists() and m.state == jobs.STATE_R and jobs.validate_result(m.current) is None
        assert calls == []
    finally:
        srv.stop()


def sc_lock(mod, base: Path, mp) -> None:  # noqa: ANN001  消す道が、親の錠の中で、親の「今の値」を受けて呼ばれる
    calls: list = []
    m, srv, c = _build(mod, base, calls)
    try:
        seen: list = []

        def fake_delete(cache_id, key, **kw):  # noqa: ANN001, ANN003, ANN202
            seen.append((cache_id, key, dict(kw), m.lock._is_owned()))   # 配信の係の中で、錠を持っているか
            return {"ok": False, "reason": "fake"}

        mp.setattr(srv.library, "delete", fake_delete)
        got = _post(c, "library_delete", {"id": "i", "key": None, "path": "ignored"})
        assert got == (200, {"accepted": False, "reason": "fake"})
        assert seen == [("i", None, m.delete_guard(), True)], seen
        assert seen[0][2] == {"busy": False, "open_key": None}
    finally:
        srv.stop()


def sc_default(mod, base: Path, mp) -> None:  # noqa: ANN001  一覧の部品の既定の作り方（置き場は親の cache_root と同じ・記録は親の記録へ）
    calls: list = []
    m, srv, c = _build(mod, base, calls, default_library=True)
    try:
        assert srv.library.cache_root == m.cache_root == base / "cache"
        (song,) = _songs(base, "a.mp3")
        name, key = _make_cache(base / "cache", song, "one")
        n0 = len(m.log.entries)
        assert _post(c, "library_delete", {"id": name, "key": ka_wrong(key)}) == (200, {"accepted": False, "reason": "key_mismatch"})
        assert any(e["event"] == "library_delete_rejected" for e in m.log.entries[n0:])   # 親の記録に出る
        assert (base / "cache" / name).is_dir()
    finally:
        srv.stop()


def ka_wrong(key: str) -> str:
    return _hex("other") if key != _hex("other") else _hex("another")


SCENARIOS = [sc_auth, sc_list, sc_tags, sc_list_failed, sc_open, sc_delete_scope, sc_delete_state, sc_lock, sc_default]


@pytest.mark.parametrize("fn", SCENARIOS, ids=lambda f: f.__name__)
def test_scenario_on_real_server(fn, tmp_path):
    with pytest.MonkeyPatch.context() as mp:
        fn(server, tmp_path, mp)


def test_route_table_is_closed():
    """配信口が受ける新しい POST の経路は 2 つだけ（画面から、パスを受ける別の経路が増えていない）。"""
    assert server.LIBRARY_POST_ROUTES == LIB_ROUTES
    assert set(server.LIBRARY_POST_ROUTES).isdisjoint(server.POST_ROUTES + server.EXPORT_POST_ROUTES + server.MEMORY_POST_ROUTES)


# ---------------------------------------------------------------- 変異（メモリー上だけ。ディスクの app/server.py は書き換えない）
_MUT_SEQ = [0]


def _load_mutant(snippet: str | None, replacement: str = "") -> types.ModuleType:
    text = SERVER_PY.read_text(encoding="utf-8")
    if snippet is not None:
        assert text.count(snippet) == 1, f"変異の対象が 1 か所でない: {snippet!r}（{text.count(snippet)} か所）"
        text = text.replace(snippet, replacement)
    _MUT_SEQ[0] += 1
    mod = types.ModuleType(f"app._server_mutant{_MUT_SEQ[0]}")
    mod.__package__ = "app"
    mod.__file__ = str(SERVER_PY)
    sys.modules[mod.__name__] = mod
    try:
        exec(compile(text, str(SERVER_PY), "exec"), mod.__dict__)  # noqa: S102
    except BaseException:
        sys.modules.pop(mod.__name__, None)
        raise
    return mod


def _run_all(mod, base: Path) -> list[str]:
    failed = []
    for fn in SCENARIOS:
        sub = base / fn.__name__
        sub.mkdir()
        try:
            with pytest.MonkeyPatch.context() as mp:
                fn(mod, sub, mp)
        except Exception:  # noqa: BLE001 - 落ちた＝この場面が変異を見つけた
            failed.append(fn.__name__)
    return failed


_DEL = 'res = self.library.delete(body.get("id"), body.get("key"), **mgr.delete_guard())'
MUTATIONS = [
    ("MS1 一覧を返す時に、曲名を読み終わるまで待つ（ffmpeg の待ちで止まる）",
     "self.library.list_songs(read_tags=False)", "self.library.list_songs(read_tags=True)", "sc_tags"),
    ("MS2 読みを始めた結果を覚えない（取るたびに読む物があると見なす）",
     "self._tags_tried.update(fresh)", "pass", "sc_tags"),
    ("MS3 消す道へ、親の「今の値」（busy・開いている曲の指紋）を渡さない",
     _DEL, 'res = self.library.delete(body.get("id"), body.get("key"))', "sc_delete_state"),
    ("MS4 消す道を、親の錠の外で呼ぶ",
     "        with mgr.lock:\n            " + _DEL, "        if True:\n            " + _DEL, "sc_lock"),
    ("MS5 消す本文に key が無くても受ける（無い key を「壊れた結果」と読む）",
     'if "id" not in body or "key" not in body:', 'if "id" not in body:', "sc_delete_scope"),
    ("MS6 開く本文に name が無くても受ける", 'if "name" not in body:', "if False:", "sc_open"),
    ("MS7 一覧が出せない時の例外を握らない",
     "        except Exception as e:  # noqa: BLE001  一覧が出せなくても、起動も曲を開く道も止めない",
     "        except ZeroDivisionError as e:  # 変異", "sc_list_failed"),
    ("MS8 開く返事に、断る理由を入れない",
     'return {"accepted": bool(res.get("accepted")), "reason": res.get("reason")}',
     'return {"accepted": bool(res.get("accepted")), "reason": None}', "sc_open"),
    ("MS9 一覧の 2 経路を、POST の受け口の表に入れない",
     "or rest[1] in LIBRARY_POST_ROUTES or", "or", "sc_open"),
    ("MS10 `GET api/library` の経路を外す", 'if rest == ["api", "library"]:', "if False:", "sc_list"),
    ("MS11 既定の一覧の部品の置き場を、親の cache_root にしない",
     "Library(manager.cache_root, log=manager.log.write)", "Library(None, log=manager.log.write)", "sc_default"),
    ("MS12 既定の一覧の部品の記録を、親の記録へつながない",
     "Library(manager.cache_root, log=manager.log.write)", "Library(manager.cache_root)", "sc_default"),
]


def test_mutant_harness_control(tmp_path):
    """物差しの確認: 書き換えなしの変異版は、全場面を通る（通らなければ、変異の「落ちた」に意味が無い）。"""
    assert _run_all(_load_mutant(None), tmp_path) == []


@pytest.mark.parametrize("label,snippet,replacement,expected", MUTATIONS, ids=[m[0].split(" ")[0] for m in MUTATIONS])
def test_mutation_is_killed(label, snippet, replacement, expected, tmp_path):
    before = hashlib.sha256(SERVER_PY.read_bytes()).hexdigest()
    failed = _run_all(_load_mutant(snippet, replacement), tmp_path)
    assert expected in failed, f"{label}: 落ちるはずの {expected} が通った（落ちた場面: {failed}）"
    assert hashlib.sha256(SERVER_PY.read_bytes()).hexdigest() == before   # ディスクの app/server.py は動かしていない
