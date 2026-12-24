"""配信口の「覚え」の口（P2-5 段 B。app/server.py の状態の返事の `memory` と POST `api/memory_save`）の試験。

親は本物の `JobManager`（子・束・時計は偽物）、覚えの部品は本物の `MemoryStore`（置き場は tmp_path）、配信口は本物の 127.0.0.1 の口。
窓も画面も出さない。本物の %LOCALAPPDATA% には書かない（store は必ず tmp_path の下の物を渡す）。
受け入れ条件: 8 の親側（鍵 = `source.sha256`）・10（結果のフォルダを書き換えない）・11 の親側（書けなくても 200・accepted:false）・
5 の経路（形の悪い POST の本体で 500 にならない）・抱-4（既存の返事の項目・状態の番号に触らない）。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from app import jobs
from app.jobs import STATE_A, STATE_B, STATE_C, STATE_D, STATE_R, STATE_S
from app.memory import MemoryStore
from app.server import EXPORT_POST_ROUTES, MEMORY_POST_ROUTES, POST_ROUTES, ROUTE_MEMORY_SAVE, AppServer
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path
from test_jobs_select_load import _in_state
from test_server import DEEP_NEST, STATE_KEYS, Client

K1 = hashlib.sha256(b"song-one").hexdigest()
K2 = hashlib.sha256(b"song-two").hexdigest()
SONG = {"gains": {"vocals": 0.25, "drums": 1.0, "bass": 0.5, "other": 0.75},
        "muted": {"vocals": True, "drums": False, "bass": False, "other": False}, "position_frame": 12345}
PREFS = {"master": 1.5, "repeat": True}


def _put_result(tmp_path: Path, job: int, sha: str | None, *, name: str = "song.mp3", meta: object = "default") -> Path:
    """結果のフォルダを作る（見せかけの 4 本と meta.json）。meta に "default" 以外を渡すと、その物を meta.json の中身にする（文字列は生のまま）。"""
    out = tmp_path / "stems" / f"job{job}"
    out.mkdir(parents=True, exist_ok=True)
    for n in STEM_NAMES:
        stem_path(out, n).write_bytes(f"{n}|{job}|".encode() * 8)
    if meta == "default":
        body = json.dumps({"job": job, "source": {"path": f"C:/music/{name}", "sha256": sha}})
    else:
        body = meta if isinstance(meta, str) else json.dumps(meta)
    (out / META_NAME).write_text(body, encoding="utf-8")
    return out


def _enter(m, out: Path, job: int, state: str = STATE_R) -> None:  # noqa: ANN001
    with m.lock:
        m.current = jobs.JobRecord(job=job, in_path=out.parent / "song.mp3", out_dir=out)
        m.state = state


def _fingerprint(folder: Path) -> dict[str, str]:
    """フォルダの全部のファイル（名前 → 中身の SHA-256）。"""
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.iterdir()) if p.is_file()}


@pytest.fixture
def serve(tmp_path):
    made: list[AppServer] = []

    def build(m, store: MemoryStore | None = None) -> tuple[AppServer, Client, MemoryStore]:  # noqa: ANN001
        web = tmp_path / "web"
        web.mkdir(exist_ok=True)
        (web / "index.html").write_text("<html>idx</html>", encoding="utf-8")
        st = store if store is not None else MemoryStore(tmp_path / "data" / "memory.json", 200, m.log)
        srv = AppServer(m, web_dir=web, memory=st)
        srv.start()
        made.append(srv)
        return srv, Client(srv), st

    yield build
    for s in made:
        s.stop()


def _save(c: Client, **body):  # noqa: ANN003, ANN202
    st, _h, data = c.post(ROUTE_MEMORY_SAVE, body)
    return st, json.loads(data.decode("utf-8"))


# ---------------------------------------------------------------- 経路の登録
def test_memory_save_is_its_own_post_route_group():
    """既存の 4 経路（親の状態で受け入れが決まる組）は変えない。覚えの経路は別の組（書き出しの組と同じ作り）。"""
    assert ROUTE_MEMORY_SAVE == "memory_save" and MEMORY_POST_ROUTES == (ROUTE_MEMORY_SAVE,)
    assert POST_ROUTES == ("pick", "start", "cancel", "load_report")
    assert ROUTE_MEMORY_SAVE not in POST_ROUTES and ROUTE_MEMORY_SAVE not in EXPORT_POST_ROUTES


# ---------------------------------------------------------------- 鍵 = meta.json の source.sha256（条件 8 の親側）
@pytest.mark.parametrize("state", [STATE_D, STATE_R])
def test_key_is_source_sha256_in_d_and_r(kit, tmp_path, serve, state):  # noqa: F811
    m = kit.manager()
    _enter(m, _put_result(tmp_path, 1, K1), 1, state)
    _srv, c, _st = serve(m)
    mem = c.state()["memory"]
    assert set(mem) == {"key", "prefs", "song"}
    assert mem == {"key": K1, "prefs": {}, "song": None}


def test_key_is_lowercased(kit, tmp_path, serve):  # noqa: F811
    m = kit.manager()
    _enter(m, _put_result(tmp_path, 1, K1.upper()), 1)
    _srv, c, _st = serve(m)
    assert c.state()["memory"]["key"] == K1


def test_same_name_different_content_gets_different_keys_and_records_do_not_cross(kit, tmp_path, serve):  # noqa: F811
    """同じ名前（song.mp3）で中身（sha256）が違う 2 つの結果: 鍵が違い、片方の記録がもう片方に付かない。"""
    m = kit.manager()
    out1, out2 = _put_result(tmp_path, 1, K1, name="song.mp3"), _put_result(tmp_path, 2, K2, name="song.mp3")
    _srv, c, _st = serve(m)
    _enter(m, out1, 1)
    assert c.state()["memory"]["key"] == K1
    assert _save(c, key=K1, song=SONG) == (200, {"accepted": True})
    assert c.state()["memory"]["song"] == {**SONG, "seq": 1}
    _enter(m, out2, 2)
    mem2 = c.state()["memory"]
    assert mem2["key"] == K2 and mem2["key"] != K1 and mem2["song"] is None   # 別の中身 → 付かない
    _enter(m, out1, 1)
    assert c.state()["memory"]["song"] == {**SONG, "seq": 1}                    # 戻せば、また付く


def test_same_content_different_name_gets_the_same_key(kit, tmp_path, serve):  # noqa: F811
    m = kit.manager()
    _srv, c, _st = serve(m)
    _enter(m, _put_result(tmp_path, 1, K1, name="a.mp3"), 1)
    assert _save(c, key=K1, song=SONG)[1] == {"accepted": True}
    _enter(m, _put_result(tmp_path, 2, K1, name="b-copy.mp3"), 2)
    mem = c.state()["memory"]
    assert mem["key"] == K1 and mem["song"] == {**SONG, "seq": 1}


@pytest.mark.parametrize("meta", [
    "{not json", "[]", "null", '"str"', {"job": 1}, {"job": 1, "source": None}, {"job": 1, "source": []},
    {"job": 1, "source": {"path": "x"}}, {"job": 1, "source": {"sha256": 12345}}, {"job": 1, "source": {"sha256": None}},
    {"job": 1, "source": {"sha256": "abc"}}, {"job": 1, "source": {"sha256": "g" * 64}}, {"job": 1, "source": {"sha256": K1 + "0"}},
], ids=lambda x: str(x)[:40])
def test_unreadable_or_malformed_meta_means_no_key(kit, tmp_path, serve, meta):  # noqa: F811
    m = kit.manager()
    _enter(m, _put_result(tmp_path, 1, None, meta=meta), 1)
    _srv, c, st = serve(m)
    st.save(K1, SONG)   # 在る記録は、鍵なしの時は返らない
    mem = c.state()["memory"]
    assert mem["key"] is None and mem["song"] is None


def test_missing_meta_file_means_no_key(kit, tmp_path, serve):  # noqa: F811
    m = kit.manager()
    out = _put_result(tmp_path, 1, K1)
    (out / META_NAME).unlink()
    _enter(m, out, 1)
    _srv, c, _st = serve(m)
    assert c.state()["memory"]["key"] is None


def test_key_is_read_once_per_job(kit, tmp_path, serve):  # noqa: F811
    """ジョブごとに 1 回だけ読んで覚える（問い合わせは 1 秒に 4 回来る）。読んだ後に meta が消えても、同じジョブの間は同じ鍵。"""
    m = kit.manager()
    out = _put_result(tmp_path, 1, K1)
    _enter(m, out, 1)
    _srv, c, _st = serve(m)
    assert c.state()["memory"]["key"] == K1
    (out / META_NAME).write_text("{broken", encoding="utf-8")
    assert c.state()["memory"]["key"] == K1                                       # 覚えた鍵
    _enter(m, _put_result(tmp_path, 2, K2), 2)
    assert c.state()["memory"]["key"] == K2                                       # ジョブが替われば読み直す


@pytest.mark.parametrize("state", [STATE_B, STATE_C])
def test_no_key_while_separating_even_if_a_meta_is_readable(kit, tmp_path, serve, state):  # noqa: F811
    """B・C（分離中・やめる途中）では、結果のフォルダに読める meta.json が在っても、鍵は出さない（D・R の時だけ）。"""
    m = kit.manager()
    _enter(m, _put_result(tmp_path, 1, K1), 1, state)
    _srv, c, _st = serve(m)
    assert c.state()["memory"]["key"] is None


def test_result_dropped_means_no_key(kit, tmp_path, serve):  # noqa: F811
    m = kit.manager()
    _enter(m, _put_result(tmp_path, 1, K1), 1)
    m.current.result_dropped = True
    _srv, c, _st = serve(m)
    assert c.state()["memory"]["key"] is None


# ---------------------------------------------------------------- どの状態でも prefs は付く・既存の項目は変わらない（抱-4）
@pytest.mark.parametrize("state", [STATE_A, STATE_S, STATE_B, STATE_C, STATE_D, STATE_R])
def test_prefs_in_every_state_and_existing_keys_unchanged(kit, serve, state):  # noqa: F811
    m, _rec = _in_state(kit, state)
    _srv, c, st = serve(m)
    assert st.save(None, None, PREFS)
    reply = c.state()
    assert set(reply) == STATE_KEYS | {"memory"}                    # 足した物は memory だけ
    snap = m.snapshot()
    assert {k: reply[k] for k in snap} == snap                      # 既存の項目の値は親の snapshot のまま
    assert reply["memory"]["prefs"] == PREFS and reply["memory"]["song"] is None
    assert reply["memory"]["key"] is None                          # 偽物の子は meta.json を作らない → 鍵なし


# ---------------------------------------------------------------- 保存の経路
def test_save_roundtrip_and_persists_across_a_new_store(kit, tmp_path, serve):  # noqa: F811
    m = kit.manager()
    _enter(m, _put_result(tmp_path, 1, K1), 1)
    _srv, c, st = serve(m)
    assert _save(c, key=K1, song=SONG, prefs=PREFS) == (200, {"accepted": True})
    mem = c.state()["memory"]
    assert mem["prefs"] == PREFS and mem["song"] == {**SONG, "seq": 1} and mem["key"] == K1
    again = MemoryStore(st.path, 200)                               # 起こし直し
    assert again.snapshot(K1) == {"prefs": PREFS, "song": {**SONG, "seq": 1}}


def test_prefs_only_save_needs_no_key(kit, serve):  # noqa: F811
    m, _ = _in_state(kit, STATE_A)
    _srv, c, st = serve(m)
    assert _save(c, prefs={"master": 0.5}) == (200, {"accepted": True})
    assert st.snapshot()["prefs"] == {"master": 0.5}


def test_song_without_a_valid_key_is_not_saved(kit, serve):  # noqa: F811
    m, _ = _in_state(kit, STATE_A)
    _srv, c, st = serve(m)
    for body in ({"song": SONG}, {"key": "xyz", "song": SONG}, {"key": 5, "song": SONG}, {"key": None, "song": SONG}):
        assert c.post(ROUTE_MEMORY_SAVE, body)[0] == 200
        assert json.loads(c.post(ROUTE_MEMORY_SAVE, body)[2]) == {"accepted": False}
    assert not st.path.exists()


def test_wrong_token_is_404_and_writes_nothing(kit, serve):  # noqa: F811
    m, _ = _in_state(kit, STATE_A)
    _srv, c, st = serve(m)
    assert c.post(ROUTE_MEMORY_SAVE, {"prefs": PREFS}, token="wrong")[0] == 404
    assert not st.path.exists()


# ---------------------------------------------------------------- 条件 10: 結果のフォルダを書き換えない・消さない
def test_save_and_state_do_not_touch_the_result_folder(kit, tmp_path, serve):  # noqa: F811
    m = kit.manager()
    out = _put_result(tmp_path, 1, K1)
    _enter(m, out, 1)
    _srv, c, _st = serve(m)
    before = _fingerprint(out)
    assert len(before) == len(STEM_NAMES) + 1
    c.state()
    _save(c, key=K1, song=SONG, prefs=PREFS)
    _save(c, key=K1, song={"position_frame": 7})
    c.state()
    assert _fingerprint(out) == before


# ---------------------------------------------------------------- 状態の番号・既存の返事に触らない（抱-4）
def test_memory_save_does_not_touch_the_job_state(kit, tmp_path, serve):  # noqa: F811
    m = kit.manager()
    _enter(m, _put_result(tmp_path, 1, K1), 1)
    _srv, c, _st = serve(m)
    before = {k: v for k, v in c.state().items() if k != "memory"}
    log_before = len(m.log.entries)
    sid, job, state = m.select_id, m.current.job, m.state
    for body in ({"key": K1, "song": SONG, "prefs": PREFS}, {"key": K1, "song": {}}, {"junk": 1}):
        assert _save(c, **body)[0] == 200
    assert {k: v for k, v in c.state().items() if k != "memory"} == before
    assert (m.select_id, m.current.job, m.state) == (sid, job, state)
    assert not [e for e in m.log.entries[log_before:] if "memory" not in json.dumps(e, default=str)]   # 親の記録に足されるのは覚えの物だけ


# ---------------------------------------------------------------- 条件 11（親側）: 書けなくても 200・accepted:false・返事は変わらない
def test_unwritable_store_gives_200_accepted_false_and_changes_nothing(kit, tmp_path, serve):  # noqa: F811
    blocker = tmp_path / "blocker"
    blocker.write_text("a file, not a folder", encoding="utf-8")
    m = kit.manager()
    _enter(m, _put_result(tmp_path, 1, K1), 1)
    store = MemoryStore(blocker / "memory.json", 200, m.log)    # 親が「ファイル」なので、フォルダを作れない
    _srv, c, _st = serve(m, store)
    before = c.state()
    assert _save(c, key=K1, song=SONG, prefs=PREFS) == (200, {"accepted": False})
    after = c.state()
    assert after == before                                        # 状態の番号・既存の項目・memory の中身、全部そのまま
    assert m.log.find("memory_save_failed")
    assert blocker.read_text(encoding="utf-8") == "a file, not a folder"


def test_store_that_raises_is_still_200_accepted_false(kit, serve):  # noqa: F811
    class Boom:
        def snapshot(self, key=None):  # noqa: ANN001, ANN201
            raise RuntimeError("boom")

        def save(self, *a, **k):  # noqa: ANN002, ANN003, ANN201
            raise RuntimeError("boom")

    m, _ = _in_state(kit, STATE_A)
    _srv, c, _st = serve(m, Boom())  # type: ignore[arg-type]
    assert _save(c, prefs=PREFS) == (200, {"accepted": False})
    assert c.state()["memory"] == {"key": None, "prefs": {}, "song": None}   # 覚えが壊れていても、返事は返る
    assert m.log.find("memory_save_failed") and m.log.find("memory_snapshot_failed")


# ---------------------------------------------------------------- 条件 5 の経路: 形の悪い POST の本体で 500 にならない
BAD_RAW = {
    "not_json": b"{nope", "empty": b"", "list": b"[]", "list_of_dict": b'[{"prefs": {"master": 1}}]', "string": b'"x"', "null": b"null",
    "number": b"12", "key_missing_song_only": b'{"song": {"position_frame": 1}}', "key_not_str": b'{"key": 7, "song": {"position_frame": 1}}',
    "song_array": ('{"key": "%s", "song": [1, 2]}' % K1).encode(), "song_str": ('{"key": "%s", "song": "x"}' % K1).encode(),
    "prefs_array": b'{"prefs": [1]}', "prefs_str": b'{"prefs": "x"}',
    "huge_float": ('{"key": "%s", "song": {"gains": {"vocals": 1e999}}}' % K1).encode(),
    "nan": ('{"key": "%s", "song": {"gains": {"vocals": NaN}, "position_frame": NaN}}' % K1).encode(),
    "master_inf": b'{"prefs": {"master": Infinity}}',
    "huge_position_float": ('{"key": "%s", "song": {"position_frame": 1e30}}' % K1).encode(),
    "negative_position": ('{"key": "%s", "song": {"position_frame": -5}}' % K1).encode(),
    "bool_position": ('{"key": "%s", "song": {"position_frame": true}}' % K1).encode(),
    "out_of_range": ('{"key": "%s", "song": {"gains": {"vocals": 5, "drums": -1}}, "prefs": {"master": 9}}' % K1).encode(),
    "wrong_types": ('{"key": "%s", "song": {"gains": "x", "muted": [1], "position_frame": "3"}, "prefs": {"master": "1", "repeat": 1}}' % K1).encode(),
    "deep_nesting": DEEP_NEST,   # 上限を超える長さにすると、解析の前に断られ、返事も途中で消えうる（断る事は test_server.py が見る）
    "invalid_utf8": b'{"key": "\xff\xfe"}',
    "unknown_only": b'{"zzz": 1}',
}


@pytest.mark.parametrize("name", list(BAD_RAW))
def test_malformed_bodies_never_500_and_save_nothing(kit, tmp_path, serve, name):  # noqa: F811
    m = kit.manager()
    out = _put_result(tmp_path, 1, K1)
    _enter(m, out, 1)
    _srv, c, st = serve(m)
    fp = _fingerprint(out)
    status, _h, data = c.post(ROUTE_MEMORY_SAVE, raw=BAD_RAW[name])
    assert status == 200, (name, status)
    assert json.loads(data.decode("utf-8")) == {"accepted": False}
    assert not st.path.exists()                                    # 何も書かない
    assert c.state()["memory"] == {"key": K1, "prefs": {}, "song": None}
    assert _fingerprint(out) == fp


def test_partly_valid_body_keeps_only_valid_items(kit, tmp_path, serve):  # noqa: F811
    """正しい項目が 1 つでも在れば受け（accepted:true）、範囲外・型違いの項目だけ捨てる。ほかの項目は使う。"""
    m = kit.manager()
    _enter(m, _put_result(tmp_path, 1, K1), 1)
    _srv, c, st = serve(m)
    body = {"key": K1, "song": {"gains": {"vocals": 0.5, "drums": 9}, "muted": {"bass": True, "other": "yes"}, "position_frame": -1},
            "prefs": {"master": 7, "repeat": True}}
    assert _save(c, **body) == (200, {"accepted": True})
    mem = c.state()["memory"]
    assert mem["prefs"] == {"repeat": True}
    assert mem["song"] == {"gains": {"vocals": 0.5}, "muted": {"bass": True}, "seq": 1}
