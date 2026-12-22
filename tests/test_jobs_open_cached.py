"""親の口 `JobManager.open_cached`（一覧から、分離を起こさずに開く）と、消す道へ渡す値 `delete_guard`（P2-6a-2）。

どの試験も、一時フォルダの結果の置き場と保存の置き場だけを使う（本物の `_work/` と曲には触らない）。子は起こさない
（`spawn` は、呼ばれた番号を控えて OSError を出す模型。「分離が起きた」は、この模型が呼ばれた事で見る）。WAV は作り物の小さい物。

場面（`sc_*`）は、親の部品（`app.jobs` か、その文を 1 か所書き換えて作った変異版）を引数に取る関数。本物には全部が通り、
変異版では、書き換えた守りに当たる場面が落ちる（`test_mutation_is_killed`。変異版はメモリー上だけで作り、ディスクの `app/jobs.py` は書き換えない）。
見ていない物: 本物の画面が D を見て 4 本を読み込む所・WAV の中身が正しい音である事・2 つの起動が同時に開く事（約束しない物）。
"""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from app import jobs
from app.library import Library
from stemcore import config
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path

SAMPLES = 8
JOBS_PY = Path(jobs.__file__).resolve()


def _hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _spawn_marker(calls: list):
    def spawn(in_path, out_dir, job):  # noqa: ANN001, ANN202
        calls.append(job)
        raise OSError("spawn is not expected to succeed in this test")
    return spawn


def _make_cache(root: Path, song: Path, tag: str, *, name: str | None = None, key_tag: str | None = None,
                job: int = 7) -> tuple[str, str]:
    """保存の置き場に、分離済みの結果を 1 つ作る（作り物の WAV 4 本と meta.json）。返す物: (フォルダ名, 曲の指紋)。
    `job` は、わざと今のジョブの番号と違う値にしておく（開く時に書き換わる事を見るため）。"""
    name = name or _hex("dir:" + tag)
    key = _hex("song:" + (key_tag or tag))
    d = root / name
    d.mkdir(parents=True)
    size = SAMPLES * config.load()["audio"]["channels"] * 4
    for i, n in enumerate(STEM_NAMES):
        stem_path(d, n).write_bytes(bytes([i + 1]) * size)
    meta = {"job": job, "samples": SAMPLES, "source": {"path": str(song), "sha256": key}, "extra": "kept"}
    (d / META_NAME).write_text(json.dumps(meta), encoding="utf-8")
    return name, key


def _mgr(mod, base: Path, calls: list, *, cache: bool = True):  # noqa: ANN001, ANN202
    return mod.JobManager(spawn=_spawn_marker(calls), stems_root=base / "stems",
                          cache_root=(base / "cache") if cache else None)


def _view(m) -> tuple:  # noqa: ANN001
    """「断ったら何も動かさない」を見るための、状態の写し。"""
    return (m.state, m.select_id, m.selected_path, m.error_text, m.notice_text, m.job_counter, m.current)


def _stems_empty(base: Path) -> bool:
    s = base / "stems"
    return not s.exists() or not any(s.iterdir())


# ---------------------------------------------------------------- 場面（本物にも変異版にも通す）
def sc_open_basic(mod, base: Path, mp) -> None:  # noqa: ANN001  O1
    """一覧の曲を開くと、分離を起こさず D へ進む。結果のフォルダは控えへのリンク＋番号だけ書き換えた meta。"""
    calls: list = []
    m = _mgr(mod, base, calls)
    song = base / "a.mp3"
    song.write_bytes(b"x" * 10)
    name, key = _make_cache(base / "cache", song, "one")
    cdir = base / "cache" / name
    cmeta0 = (cdir / META_NAME).read_bytes()
    n0 = len(m.log.entries)
    r = m.open_cached(name)
    assert r == {"accepted": True, "reason": None, "select_id": 1, "job": 1}
    assert calls == [] and m.state == mod.STATE_D and m.current.job == 1 and m.job_counter == 1
    assert m.selected_path == song and m.current.in_path == song
    assert m.current.cache_dir is None   # 控えから開いた結果は、控えを作り直さない
    out = m.stems_root / "job1"
    meta = json.loads((out / META_NAME).read_text(encoding="utf-8"))
    assert meta["job"] == 1 and meta["source"]["sha256"] == key and meta["extra"] == "kept"
    assert (cdir / META_NAME).read_bytes() == cmeta0 and json.loads(cmeta0)["job"] == 7   # 控えの側は書き換えない
    assert all(os.path.samefile(stem_path(cdir, n), stem_path(out, n)) for n in STEM_NAMES)
    assert m.report_load(1, True) is True and m.state == mod.STATE_R
    assert mod.validate_result(m.current) is None
    ev = [e["event"] for e in m.log.entries[n0:]
          if e["event"] in ("cache_hit", "open_cached", "load_report", "job_start", "state", "select_accepted")]
    assert ev == ["cache_hit", "open_cached", "load_report"]   # 子を起こす記録（job_start・state）は 1 つも無い
    assert [p.name for p in (base / "cache").iterdir()] == [name]


def sc_song_gone(mod, base: Path, mp) -> None:  # noqa: ANN001  O2
    """元の曲のファイルが、無い・書き換わった・動いた後でも開ける。"""
    for tag, setup in (("gone", "absent"), ("rewritten", "rewritten"), ("moved", "moved")):
        sub = base / tag
        sub.mkdir()
        calls: list = []
        m = _mgr(mod, sub, calls)
        song = sub / "lost" / "s.mp3"
        if setup == "rewritten":
            song = sub / "s.mp3"
            song.write_bytes(b"different bytes now")
        elif setup == "moved":
            song = sub / "s_new_place.mp3"
            song.write_bytes(b"x")   # 結果の記録の曲のパスとは別の所に在る
        name, _ = _make_cache(sub / "cache", sub / "old_place" / "s.mp3" if setup == "moved" else song, tag)
        r = m.open_cached(name)
        assert r["accepted"] is True and r["reason"] is None, (tag, r)
        assert calls == [] and m.state == mod.STATE_D
        assert m.selected_path == (sub / "old_place" / "s.mp3" if setup == "moved" else song)
        assert m.report_load(1, True) is True and m.state == mod.STATE_R


def sc_states(mod, base: Path, mp) -> None:  # noqa: ANN001  O3（状態）
    """A・S は受ける。B・C・D・G は断り、何も動かさず、何も作らない。"""
    song = base / "a.mp3"
    song.write_bytes(b"x")
    name, _ = _make_cache(base / "cache", song, "st")
    for st in (mod.STATE_B, mod.STATE_C, mod.STATE_D, mod.STATE_G):
        calls: list = []
        sub = base / ("no" + st)
        sub.mkdir()
        m = _mgr(mod, sub, calls)
        m.cache_root = base / "cache"   # 保存の置き場は共有する（結果の置き場だけ状態ごとに分ける）
        m.state = st
        before = _view(m)
        r = m.open_cached(name)
        assert r["accepted"] is False and r["reason"] == "state", (st, r)
        assert _view(m) == before and calls == [] and _stems_empty(sub), st
        assert m.log.find("open_cached_rejected")[-1]["reason"] == "state"
    for pre in ("A", "S"):
        sub = base / ("ok" + pre)
        sub.mkdir()
        calls = []
        m = _mgr(mod, sub, calls)
        m.cache_root = base / "cache"
        if pre == "S":
            assert m.select(song)["accepted"]
        assert m.open_cached(name)["accepted"] is True and m.state == mod.STATE_D and calls == []


def sc_from_r(mod, base: Path, mp) -> None:  # noqa: ANN001  O3（R から）
    """R から別の曲を開くと、前の結果のフォルダが消え（書き出しへも知らせる）、控えは残る。"""
    calls: list = []
    m = _mgr(mod, base, calls)
    sa, sb = base / "a.mp3", base / "b.mp3"
    sa.write_bytes(b"a")
    sb.write_bytes(b"b")
    na, _ = _make_cache(base / "cache", sa, "A")
    nb, _ = _make_cache(base / "cache", sb, "B")
    released: list = []
    m.add_release_listener(released.append)
    assert m.open_cached(na)["accepted"] and m.report_load(1, True) and m.state == mod.STATE_R
    out1 = m.stems_root / "job1"
    assert out1.is_dir()
    r = m.open_cached(nb)
    assert r == {"accepted": True, "reason": None, "select_id": 2, "job": 2}
    assert not out1.exists() and released == [1]          # 前の結果のフォルダは消えた
    assert (m.stems_root / "job2").is_dir() and m.state == mod.STATE_D and calls == []
    for n in STEM_NAMES:                                   # 控えは両方とも残っている（ハードリンクの名前が 1 つ減っただけ）
        assert stem_path(base / "cache" / na, n).stat().st_size > 0
    assert (base / "cache" / na / META_NAME).is_file()
    assert m.report_load(2, True) and m.open_cached(na)["job"] == 3   # 同じ曲をもう 1 度開ける


def sc_bad_ids(mod, base: Path, mp) -> None:  # noqa: ANN001  O4（名前の形）
    calls: list = []
    m = _mgr(mod, base, calls)
    song = base / "a.mp3"
    song.write_bytes(b"x")
    name, _ = _make_cache(base / "cache", song, "ids")
    bad = ["", "x", name[:63], name + "0", name.upper(), "../" + name, "..\\" + name, str(base / "cache" / name),
           name + "\n", " " + name, "..", "g" * 64, None, 5, 1.5, [name], {"id": name}]
    for b in bad:
        before = _view(m)
        r = m.open_cached(b)
        assert r["accepted"] is False and r["reason"] == "bad_id", (b, r)
        assert _view(m) == before and calls == [] and _stems_empty(base), b
    assert m.open_cached(name)["accepted"] is True   # 正しい名前なら開く（試験の物差しの確認）


def sc_not_found(mod, base: Path, mp) -> None:  # noqa: ANN001  O4（置き場・フォルダ）
    calls: list = []
    m = _mgr(mod, base, calls)
    ghost = _hex("ghost")
    (base / "cache").mkdir()
    (base / "cache" / _hex("afile")).write_bytes(b"i am a file")
    for n in (ghost, _hex("afile")):
        before = _view(m)
        r = m.open_cached(n)
        assert r["accepted"] is False and r["reason"] == "not_found", (n, r)
        assert _view(m) == before and calls == [] and _stems_empty(base)
    m2 = _mgr(mod, base / "nocache", calls, cache=False)   # 保存の置き場を持たない設定
    assert m2.open_cached(ghost)["reason"] == "not_found" and calls == [] and _stems_empty(base / "nocache")


def sc_invalid(mod, base: Path, mp) -> None:  # noqa: ANN001  O4（壊れた結果）
    """壊れた結果は、分離を起こさず理由を返し、作りかけのフォルダも番号の進みも残さない。"""
    song = base / "a.mp3"
    song.write_bytes(b"x")
    damages = {
        "meta_missing": lambda d: (d / META_NAME).unlink(),
        "meta_unreadable": lambda d: (d / META_NAME).write_text("{ not json", encoding="utf-8"),
        "meta_not_dict": lambda d: (d / META_NAME).write_text("[1, 2]", encoding="utf-8"),
        "no_source": lambda d: (d / META_NAME).write_text(json.dumps({"job": 1, "samples": SAMPLES}), encoding="utf-8"),
        "source_not_text": lambda d: (d / META_NAME).write_text(
            json.dumps({"job": 1, "samples": SAMPLES, "source": {"path": 5}}), encoding="utf-8"),
        "no_samples": lambda d: (d / META_NAME).write_text(
            json.dumps({"job": 1, "source": {"path": str(song)}}), encoding="utf-8"),
        "wav_missing": lambda d: stem_path(d, STEM_NAMES[0]).unlink(),
        "wav_short": lambda d: stem_path(d, STEM_NAMES[1]).write_bytes(b"\x00"),
    }
    for tag, damage in damages.items():
        sub = base / tag
        sub.mkdir()
        calls: list = []
        m = _mgr(mod, sub, calls)
        name, _ = _make_cache(sub / "cache", song, tag)
        damage(sub / "cache" / name)
        before = _view(m)
        r = m.open_cached(name)
        assert r["accepted"] is False and r["reason"] == "invalid", (tag, r)
        assert _view(m) == before and calls == [], tag
        assert not (m.stems_root / "job1").exists() and m.job_counter == 0, tag
        assert m.log.find("open_cached_rejected")[-1]["reason"] == "invalid"
        assert not m.log.find("job_start") and not m.log.find("cache_hit")


def sc_link_failed(mod, base: Path, mp) -> None:  # noqa: ANN001  O4（作れなかった）
    song = base / "a.mp3"
    song.write_bytes(b"x")

    def boom(*a, **k):  # noqa: ANN002, ANN003, ANN202
        raise OSError("cannot link (test)")

    calls: list = []
    m = _mgr(mod, base, calls)
    name, _ = _make_cache(base / "cache", song, "lf")
    mp.setattr(mod.os, "link", boom)
    before = _view(m)
    r = m.open_cached(name)
    assert r["accepted"] is False and r["reason"] == "link_failed", r
    assert _view(m) == before and calls == [] and not (m.stems_root / "job1").exists() and m.job_counter == 0
    # 作りかけを消せなかった時は、番号を飛ばす（ふつうの分離が、そのフォルダを使わないように）。それでも分離は起こさない
    mp.setattr(mod.shutil, "rmtree", lambda *a, **k: None)
    r = m.open_cached(name)
    assert r["accepted"] is False and r["reason"] == "link_failed" and calls == []
    assert (m.stems_root / "job1").exists() and m.job_counter == 1 and m.state == mod.STATE_A
    assert m.log.find("cache_rejected")[-1]["left"] is True
    mp.undo()
    assert (base / "cache" / name / META_NAME).is_file()   # 控えは無傷


def sc_start_path(mod, base: Path, mp) -> None:  # noqa: ANN001  O5（`start` の道が変わらない）
    """曲のパスから控えを引く今の道: 選んだ後に `start` で開く。選曲の番号は `select` の 1 回だけ。"""
    calls: list = []
    m = _mgr(mod, base, calls)
    song = base / "a.mp3"
    song.write_bytes(b"x" * 10)
    name = m._cache_dir_for(song).name
    _make_cache(base / "cache", song, "sp", name=name)
    assert m.select(song)["accepted"] and m.select_id == 1
    assert m.start() is True and calls == []
    assert m.select_id == 1 and m.state == mod.STATE_D and m.current.job == 1 and m.current.in_path == song
    assert not m.log.find("open_cached")
    # 控えが無い曲は、今までどおり分離へ進む（模型の子が呼ばれる）
    other = base / "b.mp3"
    other.write_bytes(b"y" * 10)
    assert m.report_load(1, True) and m.select(other)["accepted"]
    assert m.start() is False and calls == [2]


def sc_guard(mod, base: Path, mp) -> None:  # noqa: ANN001  delete_guard の形
    calls: list = []
    m = _mgr(mod, base, calls)
    song, other = base / "a.mp3", base / "b.mp3"
    song.write_bytes(b"x")
    other.write_bytes(b"y")
    name, key = _make_cache(base / "cache", song, "g")
    assert m.delete_guard() == {"busy": False, "open_key": None}                   # A
    assert m.select(song)["accepted"]
    assert m.delete_guard() == {"busy": False, "open_key": None}                   # S
    for st in (mod.STATE_B, mod.STATE_C, mod.STATE_D, mod.STATE_G):
        m.state = st
        assert m.delete_guard() == {"busy": True, "open_key": None}, st
    m.state = mod.STATE_S
    assert m.open_cached(name)["accepted"]
    assert m.delete_guard() == {"busy": True, "open_key": None}                    # D（開いている途中）
    assert m.report_load(1, True) and m.state == mod.STATE_R
    assert m.delete_guard() == {"busy": False, "open_key": key}                    # R
    meta_path = m.current.out_dir / META_NAME
    good = meta_path.read_bytes()
    meta_path.write_text("{ broken", encoding="utf-8")                              # R だが、開いている曲の指紋が読めない → 堅い側
    assert m.delete_guard() == {"busy": True, "open_key": None}
    meta_path.write_bytes(good)
    assert m.select(other)["accepted"] and m.state == mod.STATE_S                    # R から選び直した後は、前の曲は開いていない
    assert m.delete_guard() == {"busy": False, "open_key": None}


def sc_guard_delete(mod, base: Path, mp) -> None:  # noqa: ANN001  delete_guard ＋ Library.delete（次の段の使い方）
    calls: list = []
    m = _mgr(mod, base, calls)
    sa, sb = base / "a.mp3", base / "b.mp3"
    sa.write_bytes(b"a")
    sb.write_bytes(b"b")
    cache = base / "cache"
    a1, ka = _make_cache(cache, sa, "a1", key_tag="A")
    a2, ka2 = _make_cache(cache, sa, "a2", key_tag="A")   # 同じ曲（同じ指紋）の、保存し直した古い結果
    b1, kb = _make_cache(cache, sb, "b1", key_tag="B")
    assert ka == ka2 != kb
    lib = Library(cache)
    assert m.open_cached(a1)["accepted"]
    with m.lock:                                           # D（読み込み中）: 何も消せない
        g = m.delete_guard()
        assert lib.delete(b1, kb, **g) == {"ok": False, "reason": "busy"}
    assert (cache / b1).is_dir()
    assert m.report_load(1, True) and m.state == mod.STATE_R
    with m.lock:                                           # R: 開いている曲と同じ指紋の結果は、新旧どちらも消せない
        g = m.delete_guard()
        for victim in (a1, a2):
            assert lib.delete(victim, ka, **g) == {"ok": False, "reason": "in_use"}, victim
        assert (cache / a1).is_dir() and (cache / a2).is_dir()
        res = lib.delete(b1, kb, **g)                       # 別の曲の結果は消せる
        assert res["ok"] is True, res
    assert not (cache / b1).exists() and (cache / a1).is_dir()
    assert m.state == mod.STATE_R and mod.validate_result(m.current) is None   # 開いている曲は無傷


def sc_link(mod, base: Path, mp) -> None:  # noqa: ANN001  O4（リンク・ジャンクション）
    """名前の形が正しくても、リンクは開かない（置き場の外の物を開かない）。作れない環境では「未実施」で飛ばす。"""
    calls: list = []
    m = _mgr(mod, base, calls)
    song = base / "a.mp3"
    song.write_bytes(b"x")
    real, _ = _make_cache(base / "elsewhere", song, "lk")
    link = base / "cache" / _hex("linkname")
    (base / "cache").mkdir()
    try:
        os.symlink(base / "elsewhere" / real, link, target_is_directory=True)
    except (OSError, NotImplementedError):
        r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(base / "elsewhere" / real)], capture_output=True,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if r.returncode != 0 or not link.exists():
            pytest.skip("未実施（この環境ではリンクもジャンクションも作れなかった）")
    before = _view(m)
    r = m.open_cached(link.name)
    assert r["accepted"] is False and r["reason"] == "not_found", r
    assert _view(m) == before and calls == [] and _stems_empty(base)


def sc_cache_none(mod, base: Path, mp) -> None:  # noqa: ANN001  保存の置き場が無い設定でも、落ちずに断る
    m = _mgr(mod, base, [], cache=False)
    assert m.open_cached(_hex("x")) == {"accepted": False, "reason": "not_found", "select_id": 0, "job": None}


SCENARIOS = [sc_open_basic, sc_song_gone, sc_states, sc_from_r, sc_bad_ids, sc_not_found, sc_invalid, sc_link_failed,
             sc_start_path, sc_guard, sc_guard_delete, sc_cache_none]
BY_NAME = {f.__name__: f for f in SCENARIOS}


@pytest.mark.parametrize("fn", SCENARIOS + [sc_link], ids=lambda f: f.__name__)
def test_scenario_on_real_jobs(fn, tmp_path):
    with pytest.MonkeyPatch.context() as mp:
        fn(jobs, tmp_path, mp)


# ---------------------------------------------------------------- 変異（メモリー上だけ。ディスクの app/jobs.py は書き換えない）
_MUT_SEQ = [0]


def _load_mutant(snippet: str | None, replacement: str = "") -> types.ModuleType:
    text = JOBS_PY.read_text(encoding="utf-8")
    if snippet is not None:
        assert text.count(snippet) == 1, f"変異の対象が 1 か所でない: {snippet!r}（{text.count(snippet)} か所）"
        text = text.replace(snippet, replacement)
    _MUT_SEQ[0] += 1
    mod = types.ModuleType(f"app._jobs_mutant{_MUT_SEQ[0]}")
    mod.__package__ = "app"
    mod.__file__ = str(JOBS_PY)
    sys.modules[mod.__name__] = mod   # dataclass が、自分の所属の部品を引くため
    try:
        exec(compile(text, str(JOBS_PY), "exec"), mod.__dict__)  # noqa: S102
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


MUTATIONS = [
    ("M1 状態の確かめ（A・S・R だけ）を外す（open_cached）",
     '        if self.state not in (STATE_A, STATE_S, STATE_R):\n            return no("state")',
     '        if False:\n            return no("state")', "sc_states"),
    ("M2 名前の形（64 桁・16 進・小文字）の確かめを外す",
     "if not isinstance(name, str) or normalize_key(name) != name:",
     "if not isinstance(name, str):", "sc_bad_ids"),
    ("M3 通常のフォルダ（リンク・ファイルでない）の確かめを外す",
     "if not _plain_dir(os.lstat(src)):", "if False:", "sc_not_found"),
    ("M4 保存の置き場が無い時の断りを外す",
     '        if self.cache_root is None:\n            return no("not_found")',
     '        if False:\n            return no("not_found")', "sc_cache_none"),
    ("M5 元の曲のパスが無い結果の断りを外す",
     '        if song_text is None:\n            return no("invalid")',
     '        if False:\n            return no("invalid")', "sc_invalid"),
    ("M6 失敗したら、分離へ進む（勝手に分離を始める）",
     'return no(why or "invalid")',
     'self.selected_path = Path(song_text)\n            self._start_locked()\n            return no(why or "invalid")',
     "sc_invalid"),
    ("M7 成功の時に選曲の番号を進めない",
     "        if enter_song:\n            self._enter_selected(song)",
     "        if False:\n            self._enter_selected(song)", "sc_open_basic"),
    ("M8 R から開いた時に、前の結果のフォルダを消さない",
     "if reason is None:\n                dropped = dropped or old",
     "if reason is None:\n                pass", "sc_from_r"),
    ("M9 作りかけが残った時に、番号を飛ばさない",
     'self.job_counter = job\n            self.log.write("cache_rejected", job=job, detail=why, left=left)',
     'pass\n            self.log.write("cache_rejected", job=job, detail=why, left=left)', "sc_link_failed"),
    ("M10 作れなかった理由（link_failed）を区別しない",
     '            reason = "link_failed"', "            pass", "sc_link_failed"),
    ("M11 `start` の道が、曲を選び直す（選曲の番号が 2 回進む）",
     "return self._link_cache_locked(src, self.selected_path)[0]",
     "return self._link_cache_locked(src, self.selected_path, enter_song=True)[0]", "sc_start_path"),
    ("M12 delete_guard: 状態の確かめ（A・S・R 以外は busy）を外す",
     '            if self.state not in (STATE_A, STATE_S, STATE_R):\n                return {"busy": True, "open_key": None}',
     '            if False:\n                return {"busy": True, "open_key": None}', "sc_guard"),
    ("M13 delete_guard: 開いている曲の指紋が読めない時に、堅い側へ倒さない",
     'return {"busy": key is None, "open_key": key}', 'return {"busy": False, "open_key": key}', "sc_guard"),
    ("M14 delete_guard: 開いている曲の指紋を渡さない",
     'return {"busy": key is None, "open_key": key}', 'return {"busy": key is None, "open_key": None}', "sc_guard_delete"),
]


def test_mutant_harness_control(tmp_path):
    """物差しの確認: 書き換えなしの変異版は、全場面を通る（通らなければ、変異の「落ちた」に意味が無い）。"""
    assert _run_all(_load_mutant(None), tmp_path) == []


@pytest.mark.parametrize("label,snippet,replacement,expected", MUTATIONS, ids=[m[0].split(" ")[0] for m in MUTATIONS])
def test_mutation_is_killed(label, snippet, replacement, expected, tmp_path):
    before = hashlib.sha256(JOBS_PY.read_bytes()).hexdigest()
    failed = _run_all(_load_mutant(snippet, replacement), tmp_path)
    assert expected in failed, f"{label}: 落ちるはずの {expected} が通った（落ちた場面: {failed}）"
    assert hashlib.sha256(JOBS_PY.read_bytes()).hexdigest() == before   # ディスクの app/jobs.py は動かしていない
