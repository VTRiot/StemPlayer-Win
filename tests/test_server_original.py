"""配信口（app/server.py）の、未分離の曲のための 3 つの口（P2-6b-0 段 1b）の試験。

D1: `GET api/state` の項目 `source_kind`（"stems" / "original" / None）。今の項目は変わらない。
D2: `GET stems/<番号>/<名前>` の、結果の種類ごとの取れる名前の表（全部のます）。
D3: `POST api/play_original`（分離せずに開く）。順に見る断り・親の理由のそのまま・分離を起こさない・曲のパスを本文から受けない。

配信口は本物の 127.0.0.1 の口、親は本物の `JobManager`（子は起こさない模型。`prepare_original` は作り物の小さい WAV と meta.json を書く偽物）。
置き場は pytest の一時フォルダだけ。窓も画面も出さない。
見ていない物（約束しない物）: 本物の `prepare_original` の形（tests/test_original.py）／画面（次の段）／ジョブが B・C・G の間の `source_kind`
（約束は「結果の種類」までで、D・R の外の値は決めていない）。
"""
from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest

from app import jobs, server
from app.library import Library
from app.memory import MemoryStore
from test_jobs_open_original import Gate, Running, _make_stems_result, _mgr, _prep, _song, _song_key
from test_server import STATE_KEYS, Client

OLD_KEYS = {"state", "job", "select_id", "name", "error", "notice", "progress", "features", "export", "memory"}  # D1 の前の項目の集合
ORIGINAL_ONLY = "original.wav"
STEM_WAVS = ("vocals.wav", "drums.wav", "bass.wav", "other.wav")
ALL_NAMES = STEM_WAVS + (ORIGINAL_ONLY, "meta.json")
# D2 の表（決まりの表を手で写した）: 結果の種類 → 取れる名前。それ以外は 404
SERVED = {
    "stems": {"vocals.wav", "drums.wav", "bass.wav", "other.wav", "meta.json"},
    "original": {"original.wav", "meta.json"},
}
WAV_TYPE, JSON_TYPE = "audio/wav", "application/json"


class Env:
    """親・配信口・問い合わせの道具と、「分離が起きたか・窓が出たか」を見る記録。"""

    def __init__(self, base: Path, *, mode: str = "ok", prepare=None) -> None:  # noqa: ANN001
        self.base = base
        self.spawn_calls: list = []
        self.prep_calls: list = []
        self.start_calls: list = []
        self.picker_calls: list = []
        self.m = _mgr(base, self.spawn_calls, self.prep_calls, mode, prepare=prepare)

        def no_start(*a, **k):  # noqa: ANN002, ANN003, ANN202
            self.start_calls.append((a, k))
            return False

        self.m.start = no_start   # 分離を起こす口。呼ばれたら記録する

        def picker():  # noqa: ANN202
            self.picker_calls.append(1)
            return None

        web = base / "web"
        web.mkdir(exist_ok=True)
        (web / "index.html").write_text("<html>idx</html>", encoding="utf-8")
        self.srv = server.AppServer(self.m, web_dir=web, picker=picker, memory=MemoryStore.from_config(root=base / "mem"),
                                    library=Library(base / "cache", log=self.m.log.write))
        self.srv.start()
        self.c = Client(self.srv)

    def stop(self) -> None:
        self.srv.stop()

    def select(self, name: str = "a.mp3") -> tuple[Path, int]:
        song = _song(self.base, name)
        res = self.m.select(song)
        assert res["accepted"], res
        return song, res["select_id"]

    def to_d_original(self, name: str = "a.mp3") -> tuple[Path, jobs.JobRecord]:
        song, _ = self.select(name)
        assert self.m.open_original(song)["accepted"]
        assert self.m.state == jobs.STATE_D
        return song, self.m.current

    def to_r_original(self, name: str = "a.mp3") -> tuple[Path, jobs.JobRecord]:
        song, rec = self.to_d_original(name)
        assert self.m.report_load(rec.job, True)
        assert self.m.state == jobs.STATE_R
        return song, rec

    def to_stems(self, state: str, name: str = "a.mp3") -> tuple[Path, jobs.JobRecord]:
        """4 パートに分けた結果（本物の作り方に近い手作り）を D か R に置く。"""
        song = _song(self.base, name)
        _make_stems_result(self.m, self.base, song)
        rec = self.m.current
        if state == jobs.STATE_D:
            self.m.state = jobs.STATE_D
            rec.load_started = self.m._clock()
        return song, rec

    def play(self, body=None, **kw):  # noqa: ANN001, ANN003, ANN201
        st, _h, data = self.c.post("play_original", body, **kw)
        return st, (json.loads(data.decode("utf-8")) if data else None)

    def state(self) -> dict:
        return self.c.state()

    def nothing_started(self) -> None:
        """分離の子も、分離を起こす口も、ファイルを選ぶ窓も、呼ばれていない。"""
        assert self.spawn_calls == [] and self.start_calls == [] and self.picker_calls == []


@pytest.fixture
def env(tmp_path):  # noqa: ANN001, ANN201
    made: list[Env] = []

    def make(**kw) -> Env:  # noqa: ANN003
        e = Env(tmp_path, **kw)
        made.append(e)
        return e

    yield make
    for e in made:
        e.stop()


# ---------------------------------------------------------------- D1: 状態の返事の source_kind
def test_state_keys_are_the_old_keys_plus_source_kind():
    assert STATE_KEYS == OLD_KEYS | {"source_kind", "playlist"}  # playlist は P2-6b 段 3c-1 で足した


@pytest.mark.parametrize("scene", ["A", "S", "D_stems", "R_stems", "D_original", "R_original", "S_after_original"])
def test_state_reply_source_kind_and_old_items_unchanged(env, scene):  # noqa: ANN001
    e = env()
    song = None
    if scene == "S":
        song, _ = e.select()
    elif scene.endswith("_stems"):
        song, rec = e.to_stems(scene[0])
    elif scene == "S_after_original":   # 下の「_original で終わる」より先に見る（名前の終わりが同じなので、後ろに置くと届かない）
        e.to_r_original()
        song, _ = e.select("b.mp3")   # 選び直すと前の結果は捨てられる
    elif scene.endswith("_original"):
        song, rec = e.to_d_original() if scene[0] == "D" else e.to_r_original()
    reply = e.state()
    assert set(reply) == OLD_KEYS | {"source_kind", "playlist"}  # playlist は P2-6b 段 3c-1 で足した
    expect_kind = {"D_stems": "stems", "R_stems": "stems", "D_original": "original", "R_original": "original"}.get(scene)
    assert reply["source_kind"] == expect_kind
    if scene in ("A", "S", "S_after_original"):
        assert reply["job"] is None and reply["progress"] is None
    else:
        assert reply["job"] == rec.job
    assert reply["state"] == {"A": "A", "S": "S", "S_after_original": "S"}.get(scene, scene[0])
    assert reply["select_id"] == e.m.select_id
    assert reply["name"] == (song.stem if song is not None else None)
    assert reply["error"] is None and reply["notice"] is None


def test_source_kind_is_none_when_the_current_job_is_not_the_job_in_the_reply(env):  # noqa: ANN001
    """返事の job を決めた後に、今のジョブが別の物に替わっていたら、別のジョブの種類を返さない（None）。"""
    e = env()
    e.to_r_original()
    real = e.m.snapshot

    def snapshot_then_replace():  # noqa: ANN202
        snap = real()
        with e.m.lock:
            old = e.m.current
            e.m.current = jobs.JobRecord(job=old.job + 50, in_path=old.in_path, out_dir=old.out_dir, kind="stems")
        return snap

    e.m.snapshot = snapshot_then_replace
    reply = e.state()
    assert reply["job"] is not None and reply["source_kind"] is None


# ---------------------------------------------------------------- D2: 結果のファイルの配信（全部のます）
def _put_decoys(rec: jobs.JobRecord, kind: str) -> None:
    """表で 404 になる名前のファイルも、実際に置く（無いから 404、ではなく、種類で決まる事を見る）。"""
    d = Path(rec.out_dir)
    for name in ALL_NAMES:
        p = d / name
        if name not in SERVED[kind] and not p.exists():
            p.write_bytes(f"decoy|{name}|".encode() * 4)


def _results(e: Env, kind: str, state: str) -> jobs.JobRecord:
    if kind == "stems":
        _, rec = e.to_stems(state)
    else:
        _, rec = e.to_d_original() if state == jobs.STATE_D else e.to_r_original()
    _put_decoys(rec, kind)
    return rec


@pytest.mark.parametrize("kind", ["stems", "original"])
@pytest.mark.parametrize("state", [jobs.STATE_D, jobs.STATE_R])
@pytest.mark.parametrize("name", ALL_NAMES)
def test_served_names_by_kind(env, kind, state, name):  # noqa: ANN001
    e = env()
    rec = _results(e, kind, state)
    st, h, data = e.c.get(f"stems/{rec.job}/{name}")
    if name in SERVED[kind]:
        want = (Path(rec.out_dir) / name).read_bytes()
        assert st == 200 and data == want, (kind, state, name, st)
        assert h["content-type"] == (WAV_TYPE if name.endswith(".wav") else JSON_TYPE)
        assert h["content-length"] == str(len(want))
    else:
        assert st == 404 and data == b"", (kind, state, name, st)


@pytest.mark.parametrize("kind", ["stems", "original"])
@pytest.mark.parametrize("state", [jobs.STATE_A, jobs.STATE_S, jobs.STATE_B, jobs.STATE_C, jobs.STATE_G])
def test_nothing_is_served_outside_d_and_r(env, kind, state):  # noqa: ANN001
    e = env()
    rec = _results(e, kind, jobs.STATE_R)
    e.m.state = state
    for name in ALL_NAMES:
        assert e.c.get(f"stems/{rec.job}/{name}")[0] == 404, (kind, state, name)


@pytest.mark.parametrize("kind", ["stems", "original"])
def test_nothing_is_served_for_another_job_number_or_after_the_result_is_dropped(env, kind):  # noqa: ANN001
    e = env()
    rec = _results(e, kind, jobs.STATE_R)
    for other in (rec.job + 1, rec.job + 7, 0):
        for name in ALL_NAMES:
            assert e.c.get(f"stems/{other}/{name}")[0] == 404, (kind, other, name)
    assert e.c.get(f"stems/{rec.job}/meta.json")[0] == 200   # 物差し
    rec.result_dropped = True
    for name in ALL_NAMES:
        assert e.c.get(f"stems/{rec.job}/{name}")[0] == 404, (kind, name)


def test_the_original_result_is_gone_after_choosing_another_song(env):  # noqa: ANN001
    e = env()
    rec = e.to_r_original()[1]
    assert e.c.get(f"stems/{rec.job}/original.wav")[0] == 200
    e.select("b.mp3")
    for name in ALL_NAMES:
        assert e.c.get(f"stems/{rec.job}/{name}")[0] == 404


def test_original_wav_is_byte_for_byte_what_was_placed(env):  # noqa: ANN001
    e = env()
    rec = e.to_r_original()[1]
    st, _h, data = e.c.get(f"stems/{rec.job}/original.wav")
    assert st == 200 and data == (Path(rec.out_dir) / "original.wav").read_bytes() and len(data) > 0


# ---------------------------------------------------------------- D3: POST api/play_original
def test_play_original_success(env):  # noqa: ANN001
    e = env()
    song, sid = e.select()
    before = _song_key(song)
    st, reply = e.play({"select_id": sid})
    assert st == 200 and reply == {"accepted": True, "reason": None}
    assert e.m.state == jobs.STATE_D and e.m.current.kind == "original"
    assert len(e.prep_calls) == 1 and e.prep_calls[0][0] == song     # 開いたのは選んだ曲
    e.nothing_started()
    assert _song_key(song) == before
    reply = e.state()
    assert reply["state"] == "D" and reply["source_kind"] == "original" and reply["job"] == e.m.current.job
    rec = e.m.current
    assert e.c.get(f"stems/{rec.job}/original.wav")[0] == 200 and e.c.get(f"stems/{rec.job}/meta.json")[0] == 200
    assert e.m.report_load(rec.job, True) and e.m.state == jobs.STATE_R   # 成功の後は、今までの流れ


@pytest.mark.parametrize("raw", [b"[1, 2]", b'"x"', b"not json", b"null", b"", b"1"])
def test_bad_body_is_bad_request(env, raw):  # noqa: ANN001
    e = env()
    song, sid = e.select()
    before = _song_key(song)
    st, reply = e.play(raw=raw)
    assert st == 200 and reply == {"accepted": False, "reason": "bad_request"}
    assert e.prep_calls == [] and e.m.state == jobs.STATE_S and _song_key(song) == before
    e.nothing_started()


@pytest.mark.parametrize("body", [{}, {"select_id": None}, {"select_id": "1"}, {"select_id": True}, {"select_id": False},
                                  {"select_id": 1.0}, {"select_id": [1]}, {"id": 1}])
def test_bad_select_id_is_bad_request_even_when_the_state_is_wrong(env, body):  # noqa: ANN001
    e = env()
    st, reply = e.play(body)            # 状態 A でも、形の断りが先
    assert st == 200 and reply == {"accepted": False, "reason": "bad_request"}
    song, _ = e.select()
    st, reply = e.play(body)            # 状態 S でも同じ
    assert st == 200 and reply == {"accepted": False, "reason": "bad_request"}
    assert e.prep_calls == [] and e.m.state == jobs.STATE_S
    e.nothing_started()


@pytest.mark.parametrize("state", ["A", "D", "R", "B", "C", "G"])
def test_state_other_than_s_is_state(env, state):  # noqa: ANN001
    e = env()
    if state == "A":
        sid = e.m.select_id
    elif state in ("D", "R"):
        _, rec = e.to_d_original() if state == "D" else e.to_r_original()
        sid = e.m.select_id
    else:
        _, sid = e.select()
        e.m.state = state           # B・C・G は、子を起こさずに直に置く
    before = e.m.state
    st, reply = e.play({"select_id": sid})
    assert st == 200 and reply == {"accepted": False, "reason": "state"}
    assert e.m.state == before and len(e.prep_calls) == (1 if state in ("D", "R") else 0)   # D・R は最初に開いた 1 回だけ
    e.nothing_started()
    # 状態が S でないなら、番号が合わなくても、理由は state（stale より先）
    st, reply = e.play({"select_id": sid + 5})
    assert reply == {"accepted": False, "reason": "state"}


@pytest.mark.parametrize("delta", [1, -1, 5])
def test_wrong_select_id_is_stale(env, delta):  # noqa: ANN001
    e = env()
    song, sid = e.select()
    st, reply = e.play({"select_id": sid + delta})
    assert st == 200 and reply == {"accepted": False, "reason": "stale"}
    assert e.prep_calls == [] and e.m.state == jobs.STATE_S
    e.nothing_started()


def test_an_old_select_id_is_stale_after_choosing_again(env):  # noqa: ANN001
    e = env()
    _, old = e.select("a.mp3")
    _, new = e.select("b.mp3")
    assert new != old
    assert e.play({"select_id": old})[1] == {"accepted": False, "reason": "stale"}
    assert e.prep_calls == []
    assert e.play({"select_id": new})[1] == {"accepted": True, "reason": None}
    assert e.prep_calls[0][0].name == "b.mp3"


def test_the_body_path_is_never_read(env):  # noqa: ANN001
    e = env()
    song, sid = e.select("a.mp3")
    other = _song(e.base, "b.mp3", b"other-song-bytes-" * 3)
    before = (_song_key(song), _song_key(other))
    body = {"select_id": sid, "path": str(other), "in_path": str(other), "song": str(other), "file": str(other)}
    st, reply = e.play(body)
    assert st == 200 and reply == {"accepted": True, "reason": None}
    assert [c[0] for c in e.prep_calls] == [song]          # 開いたのは、選んだ曲だけ
    assert e.m.selected_path == song
    assert (_song_key(song), _song_key(other)) == before
    e.nothing_started()


def test_a_body_with_only_a_path_opens_nothing(env):  # noqa: ANN001
    e = env()
    song, sid = e.select("a.mp3")
    other = _song(e.base, "b.mp3")
    st, reply = e.play({"path": str(other)})
    assert reply == {"accepted": False, "reason": "bad_request"} and e.prep_calls == []


@pytest.mark.parametrize(("mode", "reason"), [("raise", "decode_failed"), ("wrong_job", "invalid"), ("wav_missing", "invalid")])
def test_reasons_of_open_original_are_returned_as_they_are(env, mode, reason):  # noqa: ANN001
    """偽の prepare_original が失敗する・検査に通らない物を書く時の、親の理由（decode_failed・invalid）が、そのまま返る。"""
    e = env(mode=mode)
    song, sid = e.select()
    before = _song_key(song)
    st, reply = e.play({"select_id": sid})
    assert st == 200 and reply == {"accepted": False, "reason": reason}
    assert e.m.state == jobs.STATE_S and _song_key(song) == before
    e.nothing_started()


def test_not_audio_when_the_selected_file_is_gone(env):  # noqa: ANN001
    e = env()
    song, sid = e.select()
    e.m.selected_path = e.base / "gone.mp3"        # 選んだ曲のパスが、曲でなくなった
    st, reply = e.play({"select_id": sid})
    assert st == 200 and reply == {"accepted": False, "reason": "not_audio"} and e.prep_calls == []
    e.nothing_started()


def test_busy_while_another_open_is_in_progress(env):  # noqa: ANN001
    pc: list = []
    gate = Gate(_prep(pc, "ok"))
    e = env(prepare=gate)
    song, sid = e.select()
    running = Running(e.m, gate, song)
    try:
        st, reply = e.play({"select_id": sid})
        assert st == 200 and reply == {"accepted": False, "reason": "busy"}
        assert gate.count == 1
    finally:
        res = running.finish()
    assert res["accepted"] is True and e.m.state == jobs.STATE_D
    e.nothing_started()


def test_a_reason_from_open_original_is_passed_on_with_the_selected_path(env):  # noqa: ANN001
    """手順 2 と 3 の間に状態が変わった時の断り（open_original が決める）を、そのまま返す。呼ぶ時のパスは、手順 2 で取った曲。"""
    e = env()
    song, sid = e.select()
    seen: list = []

    def refuse(path):  # noqa: ANN001, ANN202
        seen.append(Path(path))
        return {"accepted": False, "reason": "state", "select_id": sid, "job": None}

    e.m.open_original = refuse
    st, reply = e.play({"select_id": sid, "path": "C:/elsewhere/x.mp3"})
    assert st == 200 and reply == {"accepted": False, "reason": "state"}
    assert seen == [song]
    e.nothing_started()


def test_open_original_runs_outside_the_parent_lock(env):  # noqa: ANN001
    """曲を読む間（open_original の中）、親の錠は持たれていない: 同じ間に状態の問い合わせが返る。"""
    pc: list = []
    gate = Gate(_prep(pc, "ok"))
    e = env(prepare=gate)
    song, sid = e.select()
    out: dict = {}
    th = threading.Thread(target=lambda: out.setdefault("r", e.play({"select_id": sid})), daemon=True)
    th.start()
    assert gate.entered.wait(10)
    try:
        assert e.state()["state"] == "S"
    finally:
        gate.go.set()
        th.join(10)
    assert out["r"] == (200, {"accepted": True, "reason": None})


def test_an_unexpected_exception_is_500_and_the_server_keeps_working(env):  # noqa: ANN001
    e = env()
    song, sid = e.select()

    def boom(path):  # noqa: ANN001, ANN202
        raise RuntimeError("boom (test)")

    e.m.open_original = boom
    st, reply = e.play({"select_id": sid})
    assert st == 500 and reply == {"accepted": False}
    assert any(x.get("event") == "server_error" for x in e.m.log.entries)
    assert e.c.get("api/state")[0] == 200
    del e.m.open_original                           # 本物に戻す
    st, reply = e.play({"select_id": sid})          # 係が落ちていない: 次の頼みが通る
    assert st == 200 and reply == {"accepted": True, "reason": None}
    e.nothing_started()


def test_play_original_needs_the_token_and_the_exact_route(env):  # noqa: ANN001
    e = env()
    song, sid = e.select()
    before = _song_key(song)
    for tok in ("wrong", "", e.srv.token[:-1], e.srv.token + "x"):
        assert e.c.post("play_original", {"select_id": sid}, token=tok)[0] == 404, tok
    assert e.c.post("play_original/x", {"select_id": sid})[0] == 404
    assert e.c.post("play_originals", {"select_id": sid})[0] == 404
    assert e.c.get("api/play_original")[0] == 404           # GET では受けない
    assert e.prep_calls == [] and e.m.state == jobs.STATE_S and _song_key(song) == before
    e.nothing_started()
    assert e.play({"select_id": sid})[1] == {"accepted": True, "reason": None}   # 物差し


def test_the_existing_post_routes_still_answer_as_before(env):  # noqa: ANN001
    """今の POST の経路の受け方は変わらない（pick は窓の模型が呼ばれて偽、cancel・load_report は番号違いで偽）。"""
    e = env()
    for route, body in (("pick", {}), ("cancel", {"job": 1}), ("load_report", {"job": 1, "ok": True})):
        st, _h, data = e.c.post(route, body)
        assert st == 200 and json.loads(data.decode("utf-8")) == {"accepted": False}, route
    assert e.picker_calls == [1]
