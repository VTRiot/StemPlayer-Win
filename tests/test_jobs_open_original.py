"""親の口 `JobManager.open_original`（未分離の曲を、分離せずに開く）と、それに伴う `app/jobs.py` の足し物（P2-6b-0 段 1a の D2・D3）。

見る物: `JobRecord.kind`（既定 "stems"）／`JobManager(prepare_original=…)`／`validate_result` の種類 "original" の枝
（"stems" の検査は今のまま）／`current_kind()`／`open_original` の手順 1〜4 と「守る性質」。

要: この口は **どんな時も分離を始めない**／**元の曲のファイルを、書き換えない・動かさない・消さない**。
前者は、分離の子を起こす偽の `spawn` が呼ばれた数 0 と、`start` など分離の道を呼んだら記録して失敗する差し替えで見る。
後者は、全部の場面（成功・どの断り）で、曲のファイルの中身・大きさ・更新の時刻・在る事を前後で比べて見る。

どの試験も、一時フォルダの中だけを使う（本物の `_work/`・曲には触らない）。子は起こさない。`prepare_original` は偽の物
（作り物の小さい WAV と meta.json を書く／例外を出す／検査に通らない物を書く）に差し替える。本物の `prepare_original`
の形は `tests/test_original.py` が見る。手順 2 は錠の外なので、偽の `prepare_original` の中で `threading.Event` を待たせ、
その間に別の係から他の口を呼んで見る（待ちには時間切れを付け、時間切れは試験の失敗にする。固まらせない）。

見ていない物（約束しない物）: 本物の画面が D を見て読み込む所／配信口／同時に 2 つの起動が開く事／並べ方の細部（内部の補助の名前）。
"""
from __future__ import annotations

import hashlib
import inspect
import json
import os
import shutil
import threading
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from app import jobs, original
from app.original import KIND_ORIGINAL, KIND_STEMS, ORIGINAL_NAME
from stemcore import config, i18n
from stemcore.stemset import META_NAME, STEM_NAMES, WAV_SUBTYPE, stem_path

SAMPLES = 8
CHANNELS = config.load()["audio"]["channels"]
RATE = config.load()["audio"]["sample_rate"]
BYTES_PER_SAMPLE = 4   # float32（stemset.WAV_SUBTYPE = "FLOAT"）。真の定数
# 【仮置き】別の係の待ち・試験の待ちの上限（秒）。通常は 0.1 秒未満。決まらなければ失敗（固まらせない）。見直しの合図: 遅い機械で偽の失敗が出たら
WAIT_SEC = 10


# ---------------------------------------------------------------- 道具
class FakeClock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _song_key(p: Path) -> tuple:
    st = p.stat()
    return (st.st_size, st.st_mtime_ns, _sha(p))


def _spawn_marker(calls: list):
    def spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
        calls.append(job)
        raise OSError("spawn is not expected to be called in this test")
    return spawn


def _write_wav(path: Path, frames: int = SAMPLES) -> None:
    sf.write(path, np.zeros((frames, CHANNELS), dtype="float32"), RATE, subtype=WAV_SUBTYPE)


def _need(samples: int = SAMPLES) -> int:
    return samples * CHANNELS * BYTES_PER_SAMPLE


def _write_original(d: Path, job: int, *, samples: int = SAMPLES, kind: str = KIND_ORIGINAL, meta_job=None,  # noqa: ANN001
                    meta_samples=None, wav: bool = True, meta: bool = True) -> None:  # noqa: ANN001
    d.mkdir(parents=True, exist_ok=True)
    if wav:
        _write_wav(d / ORIGINAL_NAME, samples)
    if meta:
        body = {"kind": kind, "job": job if meta_job is None else meta_job,
                "samples": samples if meta_samples is None else meta_samples, "source": {"path": "x"}}
        (d / META_NAME).write_text(json.dumps(body), encoding="utf-8")


def _prep(calls: list, mode: str = "ok"):
    """偽の `prepare_original(song, out_dir, job)`。呼ばれた引数を `calls` に控える。"""
    def prepare(song, out_dir, job):  # noqa: ANN001, ANN202
        calls.append((Path(song), Path(out_dir), job))
        d = Path(out_dir)
        if mode == "ok":
            _write_original(d, job)
        elif mode == "raise":
            raise OSError("prepare failed (test)")
        elif mode == "raise_after_write":
            _write_original(d, job)
            raise RuntimeError("prepare failed half way (test)")
        elif mode == "nothing":
            pass
        elif mode == "wrong_job":
            _write_original(d, job, meta_job=job + 100)
        elif mode == "job_bool":
            _write_original(d, job, meta_job=True)
        elif mode == "job_missing":
            _write_original(d, job)
            body = json.loads((d / META_NAME).read_text(encoding="utf-8"))
            del body["job"]
            (d / META_NAME).write_text(json.dumps(body), encoding="utf-8")
        elif mode == "kind_stems":
            _write_original(d, job, kind=KIND_STEMS)
        elif mode == "samples_zero":
            _write_original(d, job, meta_samples=0)
        elif mode == "samples_bool":
            _write_original(d, job, meta_samples=True)
        elif mode == "samples_text":
            _write_original(d, job, meta_samples="8")
        elif mode == "wav_missing":
            _write_original(d, job, wav=False)
        elif mode == "wav_small":
            _write_original(d, job, wav=False)
            (d / ORIGINAL_NAME).write_bytes(b"\0" * (_need() - 1))
        elif mode == "meta_missing":
            _write_original(d, job, meta=False)
        elif mode == "meta_unreadable":
            _write_original(d, job, meta=False)
            (d / META_NAME).write_text("{ not json", encoding="utf-8")
        elif mode == "meta_list":
            _write_original(d, job, meta=False)
            (d / META_NAME).write_text("[1, 2]", encoding="utf-8")
        else:
            raise AssertionError(mode)
    return prepare


def _mgr(base: Path, spawn_calls: list, prep_calls: list, mode: str = "ok", *, cache: bool = False,
         clock: FakeClock | None = None, prepare=None) -> jobs.JobManager:  # noqa: ANN001
    kw = {}
    if clock is not None:
        kw["clock"] = clock
    return jobs.JobManager(spawn=_spawn_marker(spawn_calls), stems_root=base / "stems",
                           cache_root=(base / "cache") if cache else None,
                           prepare_original=prepare or _prep(prep_calls, mode), **kw)


def _song(base: Path, name: str = "a.mp3", body: bytes = b"song-bytes-" * 5) -> Path:
    p = base / name
    p.write_bytes(body)
    return p


def _view(m) -> tuple:  # noqa: ANN001
    """「断ったら何も動かさない」を見るための、状態の写し（ジョブの番号の進みだけは別に見る）。"""
    return (m.state, m.select_id, m.selected_path, m.error_text, m.notice_text, m.current)


def _stems_empty(base: Path) -> bool:
    s = base / "stems"
    return not s.exists() or not any(s.iterdir())


def _make_stems_result(m, base: Path, song: Path, job: int = 1) -> Path:
    """R（結果あり）を、分離せずに手で作る（4 本の WAV と meta.json）。"""
    d = m.stems_root / f"job{job}"
    d.mkdir(parents=True)
    for n in STEM_NAMES:
        _write_wav(stem_path(d, n))
    (d / META_NAME).write_text(json.dumps({"job": job, "samples": SAMPLES, "source": {"path": str(song)}}), encoding="utf-8")
    rec = jobs.JobRecord(job=job, in_path=song, out_dir=d)
    rec.outcome = jobs.OUTCOME_SUCCESS
    rec.done.set()
    m.job_counter = max(m.job_counter, job)
    m.select_id += 1
    m.selected_path = song
    m.current = rec
    m.state = jobs.STATE_R
    return d


def _make_cache(root: Path, song: Path, tag: str) -> str:
    name = hashlib.sha256(("dir:" + tag).encode()).hexdigest()
    d = root / name
    d.mkdir(parents=True)
    for i, n in enumerate(STEM_NAMES):
        stem_path(d, n).write_bytes(bytes([i + 1]) * _need())
    meta = {"job": 7, "samples": SAMPLES, "source": {"path": str(song), "sha256": hashlib.sha256(tag.encode()).hexdigest()}}
    (d / META_NAME).write_text(json.dumps(meta), encoding="utf-8")
    return name


def _within(fn, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
    """別の係から呼び、WAIT_SEC で返らなければ試験の失敗にする（錠の外で待たされない事を見る）。"""
    box: dict = {}

    def run() -> None:
        try:
            box["v"] = fn(*a, **k)
        except BaseException as e:  # noqa: BLE001
            box["e"] = e

    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(WAIT_SEC)
    if th.is_alive():
        pytest.fail(f"{getattr(fn, '__name__', fn)} was blocked for {WAIT_SEC} s (it must not wait for prepare_original)")
    if "e" in box:
        raise box["e"]
    return box["v"]


class Gate:
    """偽の `prepare_original`。入ったら `entered` を立て、`go` が立つまで待ち、その後 `inner` を呼ぶ（手順 2 の間を作る）。"""

    def __init__(self, inner) -> None:  # noqa: ANN001
        self.inner = inner
        self.count = 0
        self.entered = threading.Event()
        self.go = threading.Event()

    def __call__(self, song, out_dir, job):  # noqa: ANN001, ANN202
        self.count += 1
        self.entered.set()
        if not self.go.wait(WAIT_SEC):
            raise RuntimeError("gate timeout (test)")
        return self.inner(song, out_dir, job)


class Running:
    """`open_original` を別の係で走らせ、手順 2 で止めておく。"""

    def __init__(self, m, gate: Gate, path) -> None:  # noqa: ANN001
        self.gate, self.box = gate, {}

        def run() -> None:
            try:
                self.box["v"] = m.open_original(path)
            except BaseException as e:  # noqa: BLE001
                self.box["e"] = e

        self.th = threading.Thread(target=run, daemon=True)
        self.th.start()
        if not gate.entered.wait(WAIT_SEC):
            gate.go.set()
            pytest.fail("open_original never reached prepare_original")

    def finish(self) -> dict:
        self.gate.go.set()
        self.th.join(WAIT_SEC)
        assert not self.th.is_alive(), "open_original did not return"
        assert "e" not in self.box, f"open_original raised: {self.box.get('e')!r}"
        return self.box["v"]


# ---------------------------------------------------------------- D2: 足し物
def test_record_kind_default_and_constants():
    assert KIND_STEMS == "stems" and KIND_ORIGINAL == "original" and ORIGINAL_NAME == "original.wav"
    rec = jobs.JobRecord(job=1, in_path=Path("a.mp3"), out_dir=Path("o"))
    assert rec.kind == KIND_STEMS == "stems"
    assert jobs.JobRecord(job=1, in_path=Path("a.mp3"), out_dir=Path("o"), kind=KIND_ORIGINAL).kind == "original"


def test_default_prepare_original_is_the_real_one(tmp_path):
    """既定は `app.original.prepare_original`（引数を渡さなければ本物）。差し替えの口は、キーワードの `prepare_original=` だけで足りる。"""
    param = inspect.signature(jobs.JobManager.__init__).parameters["prepare_original"]
    assert param.kind is inspect.Parameter.KEYWORD_ONLY and param.default is original.prepare_original
    m = jobs.JobManager(spawn=_spawn_marker([]), stems_root=tmp_path / "stems")
    assert callable(m.open_original) and callable(m.current_kind)


def test_prepare_original_receives_song_dir_job(tmp_path):
    song = _song(tmp_path)
    sp, pc = [], []
    m = _mgr(tmp_path, sp, pc)
    assert m.open_original(song)["accepted"] is True
    assert len(pc) == 1
    got_song, got_dir, got_job = pc[0]
    assert got_song == song and got_dir == m.stems_root / "job1" and got_job == 1 and type(got_job) is int


# ---------------------------------------------------------------- D2: validate_result の original の枝
def _rec(d: Path, job: int = 1, kind: str = KIND_ORIGINAL) -> jobs.JobRecord:
    return jobs.JobRecord(job=job, in_path=Path("x.mp3"), out_dir=d, kind=kind)


def test_validate_original_good(tmp_path):
    d = tmp_path / "r"
    _write_original(d, 1)
    assert jobs.validate_result(_rec(d)) is None


def test_validate_original_size_boundary(tmp_path):
    """大きさは「サンプルの数 × チャンネル数 × 4 バイト」以上（ちょうどは合格・1 バイト足りないは不合格）。"""
    d = tmp_path / "r"
    _write_original(d, 1, wav=False)
    (d / ORIGINAL_NAME).write_bytes(b"\0" * _need())
    assert jobs.validate_result(_rec(d)) is None
    (d / ORIGINAL_NAME).write_bytes(b"\0" * (_need() - 1))
    assert isinstance(jobs.validate_result(_rec(d)), str)
    (d / ORIGINAL_NAME).write_bytes(b"\0" * (_need() + 100))
    assert jobs.validate_result(_rec(d)) is None


@pytest.mark.parametrize("mode", [
    "wrong_job", "job_bool", "job_missing", "kind_stems", "samples_zero", "samples_bool", "samples_text",
    "wav_missing", "wav_small", "meta_missing", "meta_unreadable", "meta_list"])
def test_validate_original_bad(tmp_path, mode):
    d = tmp_path / "job1"
    _prep([], mode)(tmp_path / "s.mp3", d, 1)
    why = jobs.validate_result(_rec(d, job=1))
    assert isinstance(why, str) and why


@pytest.mark.parametrize("bad", [-1, 1.5, None, [8], {"n": 8}])
def test_validate_original_bad_samples_values(tmp_path, bad):
    d = tmp_path / "r"
    _write_original(d, 1)
    body = json.loads((d / META_NAME).read_text(encoding="utf-8"))
    body["samples"] = bad
    (d / META_NAME).write_text(json.dumps(body), encoding="utf-8")
    assert isinstance(jobs.validate_result(_rec(d)), str)


def test_validate_original_kind_missing_or_other(tmp_path):
    for i, kind_value in enumerate((None, "Original", "ORIGINAL", "", 5)):
        d = tmp_path / f"k{i}"
        _write_original(d, 1)
        body = json.loads((d / META_NAME).read_text(encoding="utf-8"))
        if kind_value is None:
            del body["kind"]
        else:
            body["kind"] = kind_value
        (d / META_NAME).write_text(json.dumps(body), encoding="utf-8")
        assert isinstance(jobs.validate_result(_rec(d)), str), kind_value


def test_validate_original_needs_the_original_wav_not_the_stems(tmp_path):
    """4 本の WAV が在っても、original.wav が無ければ不合格。逆に、4 本が無くても original.wav が在れば合格。"""
    d = tmp_path / "r"
    _write_original(d, 1, wav=False)
    for n in STEM_NAMES:
        _write_wav(stem_path(d, n))
    assert isinstance(jobs.validate_result(_rec(d)), str)
    d2 = tmp_path / "r2"
    _write_original(d2, 1)
    assert [p.name for p in d2.iterdir() if p.name not in (ORIGINAL_NAME, META_NAME)] == []
    assert jobs.validate_result(_rec(d2)) is None


def test_validate_stems_branch_is_unchanged(tmp_path):
    """種類が "stems" の検査は今のまま: 4 本と meta.json（kind の鍵は見ない）。original.wav だけの物は不合格。"""
    d = tmp_path / "s"
    d.mkdir()
    for n in STEM_NAMES:
        _write_wav(stem_path(d, n))
    (d / META_NAME).write_text(json.dumps({"job": 1, "samples": SAMPLES}), encoding="utf-8")
    assert jobs.validate_result(_rec(d, kind=KIND_STEMS)) is None
    assert jobs.validate_result(jobs.JobRecord(job=1, in_path=Path("x"), out_dir=d)) is None   # 既定の種類
    (d / META_NAME).write_text(json.dumps({"job": 1, "samples": SAMPLES, "kind": "original"}), encoding="utf-8")
    assert jobs.validate_result(_rec(d, kind=KIND_STEMS)) is None   # meta の kind は stems の検査に効かない
    only = tmp_path / "o"
    _write_original(only, 1)
    assert isinstance(jobs.validate_result(_rec(only, kind=KIND_STEMS)), str)
    stems_wrong_job = tmp_path / "w"
    stems_wrong_job.mkdir()
    for n in STEM_NAMES:
        _write_wav(stem_path(stems_wrong_job, n))
    (stems_wrong_job / META_NAME).write_text(json.dumps({"job": 2, "samples": SAMPLES}), encoding="utf-8")
    assert isinstance(jobs.validate_result(_rec(stems_wrong_job, kind=KIND_STEMS)), str)


# ---------------------------------------------------------------- D2: current_kind
@pytest.mark.parametrize("state,expected", [
    (jobs.STATE_A, None), (jobs.STATE_S, None), (jobs.STATE_B, None), (jobs.STATE_C, None),
    (jobs.STATE_D, "original"), (jobs.STATE_R, "original"), (jobs.STATE_G, None)])
def test_current_kind_by_state(tmp_path, state, expected):
    m = _mgr(tmp_path, [], [])
    m.current = _rec(tmp_path / "x", kind=KIND_ORIGINAL)
    m.state = state
    assert m.current_kind() == expected


@pytest.mark.parametrize("state", [jobs.STATE_D, jobs.STATE_R])
def test_current_kind_stems_and_no_job(tmp_path, state):
    m = _mgr(tmp_path, [], [])
    m.state = state
    assert m.current_kind() is None   # 今のジョブが無い
    m.current = jobs.JobRecord(job=1, in_path=Path("a.mp3"), out_dir=tmp_path / "x")
    assert m.current_kind() == "stems"


def test_current_kind_is_read_only_even_when_load_has_expired(tmp_path):
    """読むだけ: D の時間切れの始末も走らせない（状態は D のまま・原因の文は動かない・何も消えない）。"""
    clock = FakeClock()
    m = _mgr(tmp_path, [], [], clock=clock)
    song = _song(tmp_path)
    assert m.open_original(song)["accepted"] is True
    clock.t = m.load_wait_sec + 1000
    before = (_view(m), m.job_counter, (m.stems_root / "job1" / ORIGINAL_NAME).exists())
    assert m.current_kind() == "original"
    assert (_view(m), m.job_counter, (m.stems_root / "job1" / ORIGINAL_NAME).exists()) == before
    assert m.state == jobs.STATE_D
    assert m.snapshot()["state"] == jobs.STATE_A   # 始末は、ふつうの口（snapshot）が走らせる（物差しの確認）


def test_current_kind_through_the_flow(tmp_path):
    m = _mgr(tmp_path, [], [])
    assert m.current_kind() is None
    song, other = _song(tmp_path), _song(tmp_path, "b.mp3")
    m.open_original(song)
    assert m.current_kind() == "original"
    assert m.report_load(1, True) is True and m.state == jobs.STATE_R and m.current_kind() == "original"
    assert m.select(other)["accepted"] is True and m.current_kind() is None   # S


# ---------------------------------------------------------------- D3: 成功
def test_open_from_a(tmp_path):
    sp, pc = [], []
    clock = FakeClock()
    clock.t = 5.5
    m = _mgr(tmp_path, sp, pc, clock=clock)
    song = _song(tmp_path)
    r = m.open_original(song)
    assert r == {"accepted": True, "reason": None, "select_id": 1, "job": 1}
    assert sp == [] and len(pc) == 1
    assert m.state == jobs.STATE_D and m.job_counter == 1 and m.select_id == 1 and m.selected_path == song
    rec = m.current
    assert rec.job == 1 and rec.kind == "original" and rec.in_path == song and rec.out_dir == m.stems_root / "job1"
    assert rec.outcome == jobs.OUTCOME_SUCCESS and rec.done.is_set()
    assert rec.cache_dir is None and rec.load_started == 5.5 and m.error_text is None
    assert jobs.validate_result(rec) is None
    assert m.snapshot()["state"] == "D" and m.snapshot()["job"] == 1 and m.snapshot()["select_id"] == 1
    assert m.current_kind() == "original"
    assert m.log.find("open_original")[-1]["job"] == 1
    assert not m.log.find("open_original_rejected") and not m.log.find("job_start") and not m.log.find("cache_hit")


def test_open_then_report_load_makes_r_and_leaves_no_cache(tmp_path):
    sp, pc = [], []
    m = _mgr(tmp_path, sp, pc, cache=True)
    song = _song(tmp_path)
    assert m.open_original(song)["accepted"] is True
    assert m.report_load(1, True) is True and m.state == jobs.STATE_R
    assert m.snapshot()["state"] == "R" and m.snapshot()["job"] == 1
    assert (m.stems_root / "job1" / ORIGINAL_NAME).is_file()
    assert not (tmp_path / "cache").exists() or list((tmp_path / "cache").iterdir()) == []   # 保存の置き場に残さない
    assert sp == []


def test_report_load_failure_drops_the_folder(tmp_path):
    m = _mgr(tmp_path, [], [])
    song = _song(tmp_path)
    m.open_original(song)
    assert m.report_load(1, False, "load failed (test)") is True
    assert m.state == jobs.STATE_A and m.error_text == "load failed (test)" and m.selected_path is None
    assert _stems_empty(tmp_path)


def test_open_from_s(tmp_path):
    sp, pc = [], []
    m = _mgr(tmp_path, sp, pc)
    a, b = _song(tmp_path, "a.mp3"), _song(tmp_path, "b.wav")
    assert m.select(a)["accepted"] and m.select_id == 1 and m.state == jobs.STATE_S
    r = m.open_original(b)
    assert r == {"accepted": True, "reason": None, "select_id": 2, "job": 1}
    assert m.selected_path == b and m.current.in_path == b and m.state == jobs.STATE_D and sp == []


@pytest.mark.parametrize("name", ["UPPER.MP3", "mixed.M4a", "w.WAV"])
def test_open_accepts_the_same_suffixes_as_select(tmp_path, name):
    m = _mgr(tmp_path, [], [])
    assert m.open_original(_song(tmp_path, name))["accepted"] is True


def test_open_from_r_of_stems_drops_the_old_result(tmp_path):
    sp, pc = [], []
    m = _mgr(tmp_path, sp, pc)
    a, b = _song(tmp_path, "a.mp3"), _song(tmp_path, "b.mp3")
    old = _make_stems_result(m, tmp_path, a)
    released: list = []
    m.add_release_listener(released.append)
    r = m.open_original(b)
    assert r == {"accepted": True, "reason": None, "select_id": 2, "job": 2}
    assert not old.exists() and released == [1]
    assert (m.stems_root / "job2" / ORIGINAL_NAME).is_file() and m.state == jobs.STATE_D and m.selected_path == b
    assert pc[0][2] == 2 and sp == []


def test_open_from_r_of_original_drops_original_wav_folder(tmp_path):
    m = _mgr(tmp_path, [], [])
    a, b = _song(tmp_path, "a.mp3"), _song(tmp_path, "b.mp3")
    released: list = []
    m.add_release_listener(released.append)
    m.open_original(a)
    m.report_load(1, True)
    out1 = m.stems_root / "job1"
    assert (out1 / ORIGINAL_NAME).is_file()
    r = m.open_original(b)
    assert r == {"accepted": True, "reason": None, "select_id": 2, "job": 2}
    assert not out1.exists() and released == [1]       # original.wav ごと消える
    assert [p.name for p in m.stems_root.iterdir()] == ["job2"]


def test_select_after_original_result_drops_the_folder(tmp_path):
    m = _mgr(tmp_path, [], [])
    a, b = _song(tmp_path, "a.mp3"), _song(tmp_path, "b.mp3")
    m.open_original(a)
    m.report_load(1, True)
    assert m.select(b)["accepted"] is True
    assert not (m.stems_root / "job1").exists()


def test_job_numbers_keep_counting(tmp_path):
    m = _mgr(tmp_path, [], [])
    a = _song(tmp_path)
    for expected in (1, 2, 3):
        r = m.open_original(a)
        assert r["accepted"] and r["job"] == expected and r["select_id"] == expected
        assert m.report_load(expected, True)
    assert m.job_counter == 3


def test_stale_folder_with_the_same_name_is_removed_first(tmp_path):
    seen: list = []

    def prepare(song, out_dir, job):  # noqa: ANN001, ANN202
        seen.append(sorted(p.name for p in Path(out_dir).iterdir()) if Path(out_dir).exists() else [])
        _write_original(Path(out_dir), job)

    m = _mgr(tmp_path, [], [], prepare=prepare)
    stale = m.stems_root / "job1"
    stale.mkdir(parents=True)
    (stale / "leftover.bin").write_bytes(b"old")
    (stale / "sub").mkdir()
    (stale / "sub" / "deep.bin").write_bytes(b"old")
    assert m.open_original(_song(tmp_path))["accepted"] is True
    assert seen == [[]]    # prepare_original が呼ばれた時、古い物は無い
    assert sorted(p.name for p in stale.iterdir()) == sorted([ORIGINAL_NAME, META_NAME])


# ---------------------------------------------------------------- D3: 断り
@pytest.mark.parametrize("st", [jobs.STATE_B, jobs.STATE_C, jobs.STATE_D, jobs.STATE_G])
def test_reject_state(tmp_path, st):
    sp, pc = [], []
    m = _mgr(tmp_path, sp, pc)
    song = _song(tmp_path)
    m.state = st
    before, counter = _view(m), m.job_counter
    r = m.open_original(song)
    assert r == {"accepted": False, "reason": "state", "select_id": 0, "job": None}
    assert _view(m) == before and m.job_counter == counter and pc == [] and sp == [] and _stems_empty(tmp_path)
    assert m.log.find("open_original_rejected")[-1]["reason"] == "state"
    assert not m.log.find("open_original")


def _bad_paths(tmp_path: Path) -> dict:
    d = tmp_path / "dir.mp3"
    d.mkdir()
    txt = tmp_path / "t.txt"
    txt.write_bytes(b"x")
    flac = tmp_path / "t.flac"
    flac.write_bytes(b"x")
    return {"missing": tmp_path / "nope.mp3", "wrong_suffix": txt, "flac": flac, "directory": d,
            "no_suffix": _song(tmp_path, "noext", b"x"), "text_path": str(tmp_path / "nope2.mp3")}


@pytest.mark.parametrize("which", ["missing", "wrong_suffix", "flac", "directory", "no_suffix", "text_path"])
@pytest.mark.parametrize("start", ["A", "S", "R"])
def test_reject_not_audio(tmp_path, which, start):
    sp, pc = [], []
    m = _mgr(tmp_path, sp, pc)
    good = _song(tmp_path, "good.mp3")
    if start == "S":
        assert m.select(good)["accepted"]
    elif start == "R":
        _make_stems_result(m, tmp_path, good)
    bad = _bad_paths(tmp_path)[which]
    before, counter = _view(m), m.job_counter
    r = m.open_original(bad)
    assert r == {"accepted": False, "reason": "not_audio", "select_id": before[1], "job": None}
    assert _view(m) == before and m.error_text == before[3]     # 原因の文は、select と違って動かさない
    assert m.job_counter == counter and pc == [] and sp == []
    assert m.log.find("open_original_rejected")[-1]["reason"] == "not_audio"
    if start == "R":
        assert (m.stems_root / "job1" / META_NAME).is_file()    # 今の結果は残る


@pytest.mark.parametrize("bad", [None, 5, 1.5, ["a.mp3"]])
def test_reject_not_audio_odd_types_without_exception(tmp_path, bad):
    m = _mgr(tmp_path, [], [])
    before = _view(m)
    r = m.open_original(bad)
    assert r["accepted"] is False and r["reason"] == "not_audio" and r["job"] is None
    assert _view(m) == before and m.job_counter == 0


def test_state_is_checked_before_the_path(tmp_path):
    m = _mgr(tmp_path, [], [])
    m.state = jobs.STATE_B
    assert m.open_original(tmp_path / "nope.mp3")["reason"] == "state"


@pytest.mark.parametrize("mode", ["raise", "raise_after_write"])
@pytest.mark.parametrize("start", ["A", "S", "R"])
def test_reject_decode_failed(tmp_path, mode, start):
    sp, pc = [], []
    holder = {"mode": mode}

    def switchable(song, out_dir, job):  # noqa: ANN001, ANN202
        return _prep(pc, holder["mode"])(song, out_dir, job)

    m = _mgr(tmp_path, sp, pc, prepare=switchable)
    song, good = _song(tmp_path), _song(tmp_path, "good.mp3")
    if start == "S":
        assert m.select(good)["accepted"]
    elif start == "R":
        _make_stems_result(m, tmp_path, good)
    released: list = []
    m.add_release_listener(released.append)
    before, counter = _view(m), m.job_counter
    r = m.open_original(song)       # 例外は外へ出ない
    assert r == {"accepted": False, "reason": "decode_failed", "select_id": before[1], "job": None}
    assert len(pc) == 1 and sp == []
    assert _view(m) == before
    assert m.job_counter == counter + 1                              # 手順 1 で進めた番号は、戻さない
    assert not (m.stems_root / f"job{counter + 1}").exists()         # 作りかけは消える
    assert released == []
    assert m.log.find("open_original_rejected")[-1]["reason"] == "decode_failed"
    if start == "R":
        assert m.state == jobs.STATE_R and (m.stems_root / "job1" / META_NAME).is_file()
    # 印は下りている: 次の頼みは受かり、番号は使い回さない
    holder["mode"] = "ok"
    r2 = m.open_original(song)
    assert r2["accepted"] is True and r2["job"] == counter + 2


@pytest.mark.parametrize("mode", [
    "nothing", "wrong_job", "job_bool", "job_missing", "kind_stems", "samples_zero", "samples_bool", "samples_text",
    "wav_missing", "wav_small", "meta_missing", "meta_unreadable", "meta_list"])
@pytest.mark.parametrize("start", ["A", "R"])
def test_reject_invalid(tmp_path, mode, start):
    sp, pc = [], []
    m = _mgr(tmp_path, sp, pc, mode)
    song, good = _song(tmp_path), _song(tmp_path, "good.mp3")
    if start == "R":
        _make_stems_result(m, tmp_path, good)
    released: list = []
    m.add_release_listener(released.append)
    before, counter = _view(m), m.job_counter
    r = m.open_original(song)
    assert r == {"accepted": False, "reason": "invalid", "select_id": before[1], "job": None}, mode
    assert _view(m) == before and sp == [] and m.job_counter == counter + 1
    assert not (m.stems_root / f"job{counter + 1}").exists() and released == []
    assert m.log.find("open_original_rejected")[-1]["reason"] == "invalid"
    if start == "R":
        assert m.state == jobs.STATE_R and (m.stems_root / "job1" / META_NAME).is_file()


def test_cleanup_failure_does_not_stop_the_reject(tmp_path, monkeypatch):
    """作りかけを消せなくても、止まらず断る・印は下りる（rmtree は、中身が在る物だけ失敗させる）。"""
    sp, pc = [], []
    m = _mgr(tmp_path, sp, pc, "raise_after_write")
    song = _song(tmp_path)
    real = shutil.rmtree

    def failing(path, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if Path(path).exists():
            if k.get("ignore_errors"):   # 本物の rmtree も、ignore_errors の時は失敗を外へ出さない（消せずに残る）
                return None
            raise OSError("cannot remove (test)")
        return real(path, *a, **k)

    monkeypatch.setattr(shutil, "rmtree", failing)
    r = m.open_original(song)
    assert r["accepted"] is False and r["reason"] == "decode_failed" and m.state == jobs.STATE_A
    monkeypatch.undo()
    # 印は下りている（busy にならない）: 別の頼みが、断られるにしても理由は busy でない
    again = m.open_original(tmp_path / "nope.mp3")
    assert again["reason"] == "not_audio"


# ---------------------------------------------------------------- 守る性質: 分離を起こさない・曲を動かさない
def _guard_separation(m, monkeypatch) -> list:  # noqa: ANN001
    hits: list = []
    for name in ("start", "_start_locked", "_start_from_cache_locked", "_link_cache_locked"):
        def boom(*a, _n=name, **k):  # noqa: ANN002, ANN003, ANN202
            hits.append(_n)
            raise AssertionError(f"{_n} must not be called by open_original")
        monkeypatch.setattr(m, name, boom)
    return hits


@pytest.mark.parametrize("scenario", ["ok", "state", "not_audio", "decode_failed", "invalid", "from_r"])
def test_never_separates_and_never_touches_the_song(tmp_path, monkeypatch, scenario):
    sp, pc = [], []
    mode = {"decode_failed": "raise", "invalid": "wrong_job"}.get(scenario, "ok")
    m = _mgr(tmp_path, sp, pc, mode, cache=True)
    song = _song(tmp_path)
    other = _song(tmp_path, "other.mp3", b"other-song-bytes")
    hits = _guard_separation(m, monkeypatch)
    if scenario == "state":
        m.state = jobs.STATE_B
    if scenario == "from_r":
        _make_stems_result(m, tmp_path, other)
    target = tmp_path / "nope.mp3" if scenario == "not_audio" else song
    keys = {p: _song_key(p) for p in (song, other)}
    others_before = sorted(p.name for p in tmp_path.iterdir() if p.name not in ("stems", "cache"))
    m.open_original(target)
    if scenario in ("ok", "from_r"):
        m.report_load(m.current.job, True)
    assert sp == [] and hits == []
    assert {p: _song_key(p) for p in (song, other)} == keys                              # 中身・大きさ・更新の時刻
    assert song.is_file() and other.is_file()
    assert sorted(p.name for p in tmp_path.iterdir() if p.name not in ("stems", "cache")) == others_before   # 動かさない・増やさない
    assert not (tmp_path / "cache").exists() or list((tmp_path / "cache").iterdir()) == []
    assert not m.log.find("job_start") and not m.log.find("cache_hit") and not m.log.find("cache_rejected")


def test_song_survives_a_full_open_close_cycle(tmp_path):
    m = _mgr(tmp_path, [], [])
    a, b = _song(tmp_path, "a.mp3"), _song(tmp_path, "b.mp3", b"bbb")
    ka, kb = _song_key(a), _song_key(b)
    m.open_original(a)
    m.report_load(1, True)
    m.open_original(b)
    m.report_load(2, False)           # 読み込みの失敗で結果を捨てる
    m.open_original(a)
    m.report_load(3, True)
    m.select(b)                      # R から選び直して、結果を捨てる
    assert _song_key(a) == ka and _song_key(b) == kb


def test_state_unchanged_flag_does_not_leak_into_other_mouths(tmp_path):
    """成功の後の流れ（他の口）は今までどおり: R の後 select・start の入口の断りなど、open_original に引きずられない。"""
    sp = []
    m = _mgr(tmp_path, sp, [])
    a, b = _song(tmp_path, "a.mp3"), _song(tmp_path, "b.mp3")
    m.open_original(a)
    assert m.start() is False and sp == []          # D では `start` は断る（分離を始めない）
    m.report_load(1, True)
    assert m.select(b)["accepted"] is True
    assert m.start() is False and sp == [2]         # 選んだ曲を分離するのは、今までどおり start（偽の子が呼ばれる）


# ---------------------------------------------------------------- 入口の時間切れの始末
def test_entry_expiry_then_accept(tmp_path):
    clock = FakeClock()
    sp, pc = [], []
    m = _mgr(tmp_path, sp, pc, clock=clock)
    a, b = _song(tmp_path, "a.mp3"), _song(tmp_path, "b.mp3")
    released: list = []
    m.add_release_listener(released.append)
    assert m.open_original(a)["job"] == 1 and m.state == jobs.STATE_D
    clock.t = m.load_wait_sec + 1
    r = m.open_original(b)           # 入口の始末で A になり、その後の状態（A）で受ける
    assert r == {"accepted": True, "reason": None, "select_id": 2, "job": 2}
    assert m.state == jobs.STATE_D and m.error_text is None and m.selected_path == b
    assert not (m.stems_root / "job1").exists() and released == [1]
    assert sp == []


def test_entry_expiry_then_reject_keeps_the_timeout_text(tmp_path):
    clock = FakeClock()
    m = _mgr(tmp_path, [], [], clock=clock)
    m.open_original(_song(tmp_path))
    clock.t = m.load_wait_sec + 1
    r = m.open_original(tmp_path / "nope.mp3")
    assert r["accepted"] is False and r["reason"] == "not_audio" and r["select_id"] == 1
    assert m.state == jobs.STATE_A and m.error_text == i18n.t("job.load_timeout")   # 断りが書き換えない
    assert not (m.stems_root / "job1").exists()                                      # 始末が返したフォルダは消える


def test_entry_expiry_then_decode_failed(tmp_path):
    clock = FakeClock()
    m = _mgr(tmp_path, [], [], "raise", clock=clock)
    # 1 回目だけ成功させる代わりに、手で D を作る
    a = _song(tmp_path)
    old = _make_stems_result(m, tmp_path, a)
    m.state = jobs.STATE_D
    m.current.load_started = clock.t
    clock.t = m.load_wait_sec + 1
    r = m.open_original(_song(tmp_path, "b.mp3"))
    assert r["reason"] == "decode_failed" and m.state == jobs.STATE_A and m.error_text == i18n.t("job.load_timeout")
    assert not old.exists()


# ---------------------------------------------------------------- 錠の外（手順 2）
def test_other_mouths_are_not_blocked_during_prepare(tmp_path):
    sp, pc = [], []
    gate = Gate(_prep(pc))
    m = _mgr(tmp_path, sp, pc, prepare=gate)
    song, other = _song(tmp_path), _song(tmp_path, "b.mp3")
    run = Running(m, gate, song)
    try:
        snap = _within(m.snapshot)
        assert snap["state"] == "A" and snap["job"] is None and snap["select_id"] == 0
        assert _within(m.report_load, 99, True) is False
        assert _within(m.current_kind) is None
        sel = _within(m.select, other)       # 別の曲を選ぶのは、待たされない
        assert sel["accepted"] is True and m.state == jobs.STATE_S
    finally:
        r = run.finish()
    assert r == {"accepted": True, "reason": None, "select_id": 2, "job": 1}   # S のままなら、手順 3 は受ける
    assert m.state == jobs.STATE_D and m.selected_path == song and sp == []


def test_second_open_original_is_busy(tmp_path):
    sp, pc = [], []
    gate = Gate(_prep(pc, "raise"))
    m = _mgr(tmp_path, sp, pc, prepare=gate)
    song = _song(tmp_path)
    run = Running(m, gate, song)
    try:
        before = (_view(m), m.job_counter)
        r2 = _within(m.open_original, song)
        assert r2 == {"accepted": False, "reason": "busy", "select_id": 0, "job": None}
        r3 = _within(m.open_original, tmp_path / "nope.mp3")      # 断る順は、busy が not_audio より先
        assert r3["reason"] == "busy"
        assert (_view(m), m.job_counter) == before and gate.count == 1   # 2 つ目は prepare_original まで進まない
        assert m.log.find("open_original_rejected")[-1]["reason"] == "busy"
    finally:
        r1 = run.finish()
    assert r1["accepted"] is False and r1["reason"] == "decode_failed" and m.job_counter == 1
    # 印が下りた後は、受かる（番号は使い回さない）
    gate.inner = _prep(pc, "ok")
    r4 = m.open_original(song)
    assert r4["accepted"] is True and r4["job"] == 2 and sp == []


def test_state_changed_to_b_during_prepare_is_rejected_at_step_3(tmp_path):
    sp, pc = [], []
    gate = Gate(_prep(pc))
    m = _mgr(tmp_path, sp, pc, prepare=gate)
    song = _song(tmp_path)
    run = Running(m, gate, song)
    try:
        with m.lock:                       # 別の口が、分離を始めた
            m.state = jobs.STATE_B
        view_b = _view(m)
    finally:
        r = run.finish()
    assert r == {"accepted": False, "reason": "state", "select_id": 0, "job": None}
    assert _view(m) == view_b and m.state == jobs.STATE_B and m.current is None
    assert m.job_counter == 1 and not (m.stems_root / "job1").exists()    # 作りかけは消える・番号は戻さない
    assert m.log.find("open_original_rejected")[-1]["reason"] == "state" and not m.log.find("open_original")


def test_state_changed_to_d_by_open_cached_during_prepare_is_rejected_at_step_3(tmp_path):
    sp, pc = [], []
    gate = Gate(_prep(pc))
    m = _mgr(tmp_path, sp, pc, cache=True, prepare=gate)
    song, cached_song = _song(tmp_path), _song(tmp_path, "c.mp3")
    name = _make_cache(tmp_path / "cache", cached_song, "one")
    run = Running(m, gate, song)
    try:
        oc = _within(m.open_cached, name)
        assert oc["accepted"] is True and m.state == jobs.STATE_D       # 手順 2 の間に D になった
        view_d = _view(m)
    finally:
        r = run.finish()
    assert r["accepted"] is False and r["reason"] == "state" and r["job"] is None
    assert _view(m) == view_d and m.current.kind == "stems" and m.selected_path == cached_song
    assert not (m.stems_root / "job1").exists() and (m.stems_root / "job2").is_dir()   # 作りかけだけ消え、開いた結果は残る
    assert m.job_counter == 2 and sp == []
    # 印は下りている: 読み込みが済めば R になり、次は番号 3 で開ける
    assert m.report_load(2, True) and m.open_original(song) == {"accepted": True, "reason": None, "select_id": 2, "job": 3}


def test_old_result_is_released_once_when_select_replaces_it_during_prepare(tmp_path):
    """手順 2 の間に、R の結果を別の口（select）が捨てた時: 手順 3 の時点で R でないので、前の結果として二重に消さない。"""
    sp, pc = [], []
    gate = Gate(_prep(pc))
    m = _mgr(tmp_path, sp, pc, prepare=gate)
    a, b, c = _song(tmp_path, "a.mp3"), _song(tmp_path, "b.mp3"), _song(tmp_path, "c.mp3")
    old = _make_stems_result(m, tmp_path, a)
    released: list = []
    m.add_release_listener(released.append)
    run = Running(m, gate, b)
    try:
        assert _within(m.select, c)["accepted"] is True
        assert not old.exists() and released == [1]
    finally:
        r = run.finish()
    assert r["accepted"] is True and r["job"] == 2 and released == [1]
    assert m.state == jobs.STATE_D and m.selected_path == b and (m.stems_root / "job2" / ORIGINAL_NAME).is_file()


def test_old_result_stays_while_prepare_runs_and_goes_after_success(tmp_path):
    """R から開く時、前の結果は、手順 2 の間はまだ在る（失敗したら残す）。成功の後に消える。"""
    sp, pc = [], []
    gate = Gate(_prep(pc))
    m = _mgr(tmp_path, sp, pc, prepare=gate)
    a, b = _song(tmp_path, "a.mp3"), _song(tmp_path, "b.mp3")
    old = _make_stems_result(m, tmp_path, a)
    run = Running(m, gate, b)
    try:
        assert old.is_dir() and m.state == jobs.STATE_R
        snap = _within(m.snapshot)
        assert snap["state"] == "R" and snap["job"] == 1
    finally:
        r = run.finish()
    assert r["accepted"] is True and not old.exists() and m.state == jobs.STATE_D


def test_flag_is_down_after_every_way_out(tmp_path):
    """印は、成功・どの断り・prepare の例外のどの道でも、返る前に下りている（次の頼みが busy にならない）。"""
    pc: list = []
    for mode in ("raise", "wrong_job", "nothing"):
        sub = tmp_path / mode
        sub.mkdir()
        m = _mgr(sub, [], pc, mode)
        song = _song(sub, "a.mp3")
        assert m.open_original(song)["reason"] in ("decode_failed", "invalid")
        assert m.open_original(song)["reason"] in ("decode_failed", "invalid")   # busy ではない
        assert m.open_original(sub / "nope.mp3")["reason"] == "not_audio"
    sub = tmp_path / "ok_case"
    sub.mkdir()
    m = _mgr(sub, [], pc)
    song = _song(sub, "a.mp3")
    assert m.open_original(song)["accepted"] is True
    m.state = jobs.STATE_B
    assert m.open_original(song)["reason"] == "state"
    m.state = jobs.STATE_R
    assert m.open_original(song)["reason"] != "busy"
