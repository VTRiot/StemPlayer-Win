"""`app/original.py`（P2-6b-0 段 1a の D1）: 曲を分離せずに「元の曲 1 本の結果」として書き出す部品 `prepare_original`。

見る物: 3 つの定数／書く 2 つのファイルの形（`original.wav` と `meta.json`。ほかに何も残さない）／
中身（音は `decode_audio` の返事そのまま・meta の 4 つの鍵と値）／曲のファイルを読むだけ（1 バイトも変えない）／
`out_dir` の外に何も増えない／失敗は例外のまま外へ出る。
曲は、試験の中で作った数秒の作り物（本物の曲・本物の書く根・`_work/` には触らない）。ffmpeg は `tests/test_decode.py` と同じく
PATH にある前提（無ければ試験は落ちる＝飛ばさない）。
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from app import original
from app.original import KIND_ORIGINAL, KIND_STEMS, ORIGINAL_NAME, prepare_original
from stemcore import config, errors
from stemcore.decode import decode_audio
from stemcore.errors import StemError
from stemcore.stemset import META_NAME, WAV_SUBTYPE, describe_source, file_sha256

CFG = config.load()
SINE_SEC = CFG["tests"]["fmt_sine_sec"]
SINE_RATE = 48000   # 設定の音の標準（44100）と違う値にして、読んだ後に標準へ揃う事も見る


def _make_song(dest: Path) -> Path:
    """作り物の曲（正弦波）を ffmpeg で作る。形式は拡張子で決まる（wav は 16 bit）。"""
    suffix = dest.suffix.lower()
    codec = ["-c:a", "libmp3lame", "-b:a", "128k"] if suffix == ".mp3" else ["-c:a", "pcm_s16le"]
    cmd = [CFG["decode"]["ffmpeg"], "-v", "error", "-y", "-f", "lavfi",
           "-i", f"sine=frequency=440:sample_rate={SINE_RATE}:duration={SINE_SEC}", "-ac", "2", *codec, str(dest)]
    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, timeout=CFG["tests"]["cut_timeout_sec"])
    assert r.returncode == 0 and dest.is_file(), r.stderr.decode(errors="replace")[-300:]
    return dest


def _stat_key(p: Path) -> tuple:
    st = p.stat()
    return (st.st_size, st.st_mtime_ns, file_sha256(p))


def _tree(root: Path) -> dict[str, tuple]:
    """root の下の全部の名前と、ファイルの中身の指紋（フォルダは None）。"""
    out: dict[str, tuple | None] = {}
    for p in sorted(root.rglob("*")):
        out[str(p.relative_to(root))] = _stat_key(p) if p.is_file() else None
    return out


def test_constants():
    assert ORIGINAL_NAME == "original.wav"
    assert KIND_STEMS == "stems"
    assert KIND_ORIGINAL == "original"
    assert original.ORIGINAL_NAME == ORIGINAL_NAME


@pytest.mark.parametrize("name", ["a.wav", "B.WAV", "a.mp3"])
def test_two_files_and_their_shape(tmp_path, name):
    (tmp_path / "songs").mkdir()
    song = _make_song(tmp_path / "songs" / name)
    out = tmp_path / "res" / "deep" / "job7"   # 無い入れ物も作る
    assert prepare_original(song, out, 7) is None
    assert sorted(os.listdir(out)) == sorted([ORIGINAL_NAME, META_NAME])   # 書きかけ（.tmp など）も残さない
    info = sf.info(out / ORIGINAL_NAME)
    assert info.samplerate == CFG["audio"]["sample_rate"]
    assert info.channels == CFG["audio"]["channels"]
    assert info.subtype == WAV_SUBTYPE and info.format == "WAV"
    decoded = decode_audio(song)
    data, rate = sf.read(out / ORIGINAL_NAME, dtype="float32", always_2d=True)
    assert rate == CFG["audio"]["sample_rate"]
    assert data.shape == decoded.samples.shape and np.array_equal(data, decoded.samples)   # 音は decode_audio の返事そのまま
    meta = json.loads((out / META_NAME).read_text(encoding="utf-8"))
    assert set(meta) == {"kind", "job", "samples", "source"}
    assert meta["kind"] == KIND_ORIGINAL
    assert type(meta["job"]) is int and meta["job"] == 7
    assert type(meta["samples"]) is int and meta["samples"] == decoded.samples.shape[0] == info.frames
    assert meta["source"] == describe_source(song)


def test_existing_out_dir_is_fine_and_job_number_is_written(tmp_path):
    song = _make_song(tmp_path / "a.wav")
    out = tmp_path / "res"
    out.mkdir()
    prepare_original(song, out, 12)
    assert json.loads((out / META_NAME).read_text(encoding="utf-8"))["job"] == 12


@pytest.mark.parametrize("name", ["a.wav", "a.mp3"])
def test_song_is_only_read(tmp_path, name):
    """曲のファイルは、中身・大きさ・更新の時刻のどれも変わらず、そこに在り続ける。"""
    song = _make_song(tmp_path / name)
    before = _stat_key(song)
    prepare_original(song, tmp_path / "res", 1)
    assert song.is_file() and _stat_key(song) == before


def test_song_can_be_read_only(tmp_path):
    """読む以外に開かない: 書き込めない曲でも通る（元の曲の置き場が読み取り専用でもよい）。"""
    song = _make_song(tmp_path / "a.wav")
    before = _stat_key(song)
    os.chmod(song, stat.S_IREAD)
    try:
        prepare_original(song, tmp_path / "res", 1)
        assert _stat_key(song) == before
    finally:
        os.chmod(song, stat.S_IREAD | stat.S_IWRITE)


def test_nothing_is_added_outside_out_dir(tmp_path):
    songs = tmp_path / "songs"
    songs.mkdir()
    song = _make_song(songs / "a.wav")
    (tmp_path / "other").mkdir()
    (tmp_path / "other" / "keep.txt").write_bytes(b"keep")
    before = _tree(tmp_path)
    out = tmp_path / "res" / "job3"
    prepare_original(song, out, 3)
    after = _tree(tmp_path)
    inside = {k for k in after if k == "res" or k.startswith("res" + os.sep)}
    assert {k: v for k, v in after.items() if k not in inside} == before
    assert {Path(k).name for k in inside if k.startswith("res" + os.sep + "job3" + os.sep)} == {ORIGINAL_NAME, META_NAME}


def _garbage(tmp_path: Path) -> Path:
    p = tmp_path / "songs" / "bad.mp3"
    p.parent.mkdir()
    p.write_bytes(b"this is not audio at all" * 20)
    return p


def _too_short(tmp_path: Path) -> Path:
    p = tmp_path / "songs" / "short.wav"
    p.parent.mkdir()
    sf.write(p, np.zeros((1, CFG["audio"]["channels"]), dtype="float32"), CFG["audio"]["sample_rate"])
    return p


def _empty(tmp_path: Path) -> Path:
    p = tmp_path / "songs" / "empty.mp3"
    p.parent.mkdir()
    p.write_bytes(b"")
    return p


@pytest.mark.parametrize("maker", [_garbage, _too_short, _empty])
def test_unreadable_song_raises_stemerror_and_touches_nothing(tmp_path, maker):
    """読めない・短すぎる曲は、例外のまま外へ出る（握らない）。曲のファイルは動かず、out_dir の外も増えない。"""
    song = maker(tmp_path)
    before_song = _stat_key(song)
    before = _tree(tmp_path)
    with pytest.raises(StemError):
        prepare_original(song, tmp_path / "res" / "job1", 1)
    assert _stat_key(song) == before_song
    after = _tree(tmp_path)
    assert {k: v for k, v in after.items() if not k.startswith("res")} == {k: v for k, v in before.items() if not k.startswith("res")}


def test_missing_song_raises(tmp_path):
    with pytest.raises(Exception):
        prepare_original(tmp_path / "nope.mp3", tmp_path / "res", 1)


def test_unsupported_suffix_raises(tmp_path):
    song = tmp_path / "a.flac"
    song.write_bytes(b"x" * 100)
    before = _stat_key(song)
    with pytest.raises(StemError) as e:
        prepare_original(song, tmp_path / "res", 1)
    assert e.value.code == errors.DECODE_FAILED
    assert _stat_key(song) == before


def test_ffmpeg_missing_raises_stemerror(tmp_path, monkeypatch):
    song = _make_song(tmp_path / "a.wav")
    before = _stat_key(song)
    monkeypatch.setattr(shutil, "which", lambda *a, **k: None)
    with pytest.raises(StemError) as e:
        prepare_original(song, tmp_path / "res", 1)
    assert e.value.code == errors.FFMPEG_MISSING
    assert _stat_key(song) == before


def test_unwritable_out_dir_raises(tmp_path):
    """書けない（out_dir の名前に、すでに普通のファイルが在る）時は、例外のまま外へ出る。そのファイルも曲も動かない。"""
    song = _make_song(tmp_path / "a.wav")
    blocker = tmp_path / "blocker"
    blocker.write_bytes(b"i am a file")
    before = (_stat_key(song), _stat_key(blocker))
    with pytest.raises(Exception):
        prepare_original(song, blocker, 1)
    assert (_stat_key(song), _stat_key(blocker)) == before
