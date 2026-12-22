"""書き出しの芯 stemcore/mixdown.py の試験（P2-2 B1）。窓も本物の分離も出さない。ffmpeg は窓を出さない指定で起こす。

受け入れ条件 1（WAV が和と同じ）・3（MP3 が読めて長さが合う）・4（切り落としと知らせ）・5（芯の場合の表）・8（外へ出ない・窓を出さない）。
倍率が画面と同じ事（条件 2）は tests/test_mixdown_gain_parity.py。
"""
from __future__ import annotations

import copy
import re
import shutil
import subprocess
import threading
import time

import numpy as np
import pytest
import soundfile as sf

import mixdown_support as ms
import support
from stemcore import config, decode, mixdown, stemset
from stemcore.mixdown import (CODE_BAD_CONFIG, CODE_ENCODER_FAILED, CODE_FFMPEG_MISSING, CODE_MP3_ENCODER_MISSING,
                              CODE_STEM_MISMATCH, CODE_WRITE_FAILED, FORMAT_MP3, FORMAT_WAV, ExportCancelled,
                              ExportError, MixError)

DIE_AFTER_FIRST_BYTE = "import sys; sys.stdin.buffer.read(1); sys.exit(3)"
NO_ENCODER = "import sys; sys.stderr.write(\"Unknown encoder 'libmp3lame'\\n\"); sys.stderr.flush(); sys.exit(1)"
NEVER_FINISH = "import sys, time; sys.stdin.buffer.read(); time.sleep(600)"
PART_NAME = r"^{name}\.[0-9a-f]{{8}}\.part$"  # 書きかけの名前の形（保存先の名前 + . + 16 進 8 字 + .part）


def _bits() -> int:
    return config.load()["export"]["wav_bits"]


def _half_step() -> float:
    return 0.5 * 2.0 ** -(_bits() - 1)


def _slack() -> float:
    return support.tcfg()["export_float_slack"]


@pytest.fixture
def stems(tmp_path):
    d = tmp_path / "stems"
    return d, ms.make_stems(d)


def _entries(folder) -> list:
    return sorted(p.name for p in folder.iterdir())


def _run(stems_dir, dest, fmt, spec=None, **kw):
    kw.setdefault("cancel", ms.CancelFlag())
    kw.setdefault("config", ms.export_cfg())
    return mixdown.export_mix(stems_dir, dest, fmt, spec or ms.spec(), **kw)


# ---------------------------------------------------------------- 設定
def test_export_settings_exist_and_waits_are_shorter_than_the_server_stop_wait():
    """[export] の値が揃い、止める待ちは配信口を止める待ち（window.server_stop_wait_sec）より短い（計画 F9）。"""
    cfg = config.load()
    ex = cfg["export"]
    assert ex["mp3_bitrate_kbps"] > 0 and ex["block_frames"] > 0 and ex["part_suffix"]
    assert ex["wav_bits"] in mixdown._WAV_SUBTYPES
    assert 0 < mixdown.cleanup_wait_sec(ex) < cfg["window"]["server_stop_wait_sec"]   # 別の曲・窓を閉じるが待つ上限（式の値）
    assert ex["ffmpeg_finish_wait_sec"] > 0 and ex["part_remove_wait_sec"] > 0 and ex["part_random_bytes"] > 0
    assert ex["ffmpeg_stop_wait_sec"] > 0 and ex["cleanup_margin_sec"] > 0


def test_remove_part_retries_until_the_file_is_released(tmp_path, monkeypatch):
    """書きかけが短い間掴まれていて消せなくても、待ちの上限までは試して消す。上限を超えたら、投げずに諦める。"""
    from pathlib import Path
    part = tmp_path / "x.wav.00000000.part"
    part.write_bytes(b"x")
    real = Path.unlink
    calls = {"n": 0}

    def flaky(self, *a, **k):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise PermissionError("held")
        return real(self, *a, **k)

    monkeypatch.setattr(Path, "unlink", flaky)
    assert mixdown._remove_part(part, 5.0, 0.01) is True   # 消せた
    assert calls["n"] == 3 and not part.exists()

    def always(self, *a, **k):
        raise PermissionError("held")

    monkeypatch.setattr(Path, "unlink", always)
    t0 = time.monotonic()
    assert mixdown._remove_part(part, 0.1, 0.01) is False   # 例外を投げず、残した事を False で返す
    assert time.monotonic() - t0 >= 0.1


# ---------------------------------------------------------------- 倍率の式・混ぜ方の検査（単体）
def test_curve_functions_formula():
    assert mixdown.curve_amp(0.0, 2) == 0.0 and mixdown.curve_amp(1.0, 2) == 1.0
    assert mixdown.curve_amp(0.5, 2) == 0.25 and mixdown.curve_amp(0.5, 1) == 0.5
    # 全体: 100% 以下は同じ曲線・超える側は位置そのまま・100% でつながる
    assert mixdown.master_amp(0.5, 2) == 0.25
    assert mixdown.master_amp(1.0, 2) == 1.0
    assert mixdown.master_amp(1.5, 2) == 1.5 and mixdown.master_amp(2.0, 2) == 2.0
    s = ms.spec({"vocals": 0.5, "drums": 0.5}, {"drums": True})
    amps = mixdown.part_amps(s, 2)
    assert amps == {"vocals": 0.25, "drums": 0.0, "bass": 1.0, "other": 1.0}


def _good() -> dict:
    return {"gains": {n: 0.5 for n in ms.ALL}, "muted": {n: False for n in ms.ALL}, "master": 1.0}


def test_parse_mix_accepts_and_copies():
    obj = _good()
    s = mixdown.parse_mix(obj)
    assert s.gains == obj["gains"] and s.master == 1.0 and not any(s.muted.values())
    obj["gains"]["vocals"] = 0.0  # 元を書き換えても MixSpec は変わらない
    assert s.gains["vocals"] == 0.5
    assert mixdown.parse_mix(dict(_good(), master=2)).master == 2.0  # 整数も数


BAD_MIXES = {
    "no_master": lambda o: o.pop("master"),
    "extra_top_key": lambda o: o.update(speed=1.0),
    "missing_gain_part": lambda o: o["gains"].pop("bass"),
    "extra_gain_part": lambda o: o["gains"].update(extra=0.5),
    "missing_muted_part": lambda o: o["muted"].pop("other"),
    "gain_nan": lambda o: o["gains"].update(vocals=float("nan")),
    "gain_inf": lambda o: o["gains"].update(vocals=float("inf")),
    "gain_below_0": lambda o: o["gains"].update(vocals=-0.01),
    "gain_above_1": lambda o: o["gains"].update(vocals=1.01),
    "gain_bool": lambda o: o["gains"].update(vocals=True),   # 真偽を数として受けない
    "gain_str": lambda o: o["gains"].update(vocals="0.5"),
    "muted_int": lambda o: o["muted"].update(vocals=1),      # 数を真偽として受けない
    "master_nan": lambda o: o.update(master=float("nan")),
    "master_above_max": lambda o: o.update(master=2.01),
    "master_below_0": lambda o: o.update(master=-0.5),
    "master_bool": lambda o: o.update(master=True),
    "master_none": lambda o: o.update(master=None),
}


@pytest.mark.parametrize("name", sorted(BAD_MIXES))
def test_parse_mix_rejects(name):
    mutate = BAD_MIXES[name]
    obj = copy.deepcopy(_good())
    mutate(obj)
    with pytest.raises(MixError):
        mixdown.parse_mix(obj)


@pytest.mark.parametrize("obj", [None, [], "x", 3, {}])
def test_parse_mix_rejects_non_objects(obj):
    with pytest.raises(MixError):
        mixdown.parse_mix(obj)


def test_parse_mix_range_edges_are_accepted():
    for g in (0.0, 1.0):
        o = _good()
        o["gains"]["vocals"] = g
        mixdown.parse_mix(o)
    for m in (mixdown.MASTER_MIN, mixdown.MASTER_MAX):
        mixdown.parse_mix(dict(_good(), master=m))


# ---------------------------------------------------------------- 条件 1: WAV
def test_wav_all_100_equals_sum_of_stems(stems, tmp_path):
    """全部 100%・ミュート無し・全体 100% の WAV は、4 本の和と、16 bit の半分の段＋浮動小数の誤差の範囲で同じ。"""
    stems_dir, arrays = stems
    dest = tmp_path / "out.wav"
    out = _run(stems_dir, dest, FORMAT_WAV)
    got = ms.read_wav(dest)
    ref = ms.reference_mix(arrays, {n: 1.0 for n in ms.ALL}, 1.0)
    info = sf.info(str(dest))
    assert info.subtype == "PCM_16" and info.format == "WAV"
    assert info.samplerate == config.load()["audio"]["sample_rate"] and info.channels == config.load()["audio"]["channels"]
    assert got.shape == ref.shape and out.frames == ref.shape[0]
    diff = float(np.abs(got - ref).max())
    assert diff <= _half_step() + _slack(), diff
    assert diff > 0.0  # 16 bit に丸めた物（丸めの無い複写ではない）
    assert out.clipped is False and out.clipped_samples == 0
    assert out.peak == pytest.approx(float(np.abs(ref).max()), abs=1e-12)
    assert out.path == dest and out.rate == info.samplerate
    assert _entries(tmp_path) == ["out.wav", "stems"]


def test_wav_peak_near_one_is_within_one_step(tmp_path):
    """+1.0 ぴったりは 16 bit の上限（32767）に詰まるので 1 段ずれる。-1.0 は 32768 で収まる。どちらも切り落としの数に入らない。"""
    n = 3 * support.tcfg()["export_block_frames"] + 17
    z = np.zeros((n, 2), dtype="float32")
    arrays = {k: z.copy() for k in ms.ALL}
    for k in ms.ALL:
        arrays[k][0] = 0.25    # 4 本で +1.0 ぴったり
        arrays[k][1] = -0.25   # 4 本で -1.0 ぴったり
        arrays[k][2] = 0.2     # 4 本で 0.8（満尺から遠い）
    stemset.save_stems(tmp_path / "stems", arrays)
    dest = tmp_path / "edge.wav"
    out = _run(tmp_path / "stems", dest, FORMAT_WAV)
    got = ms.read_wav(dest)
    one_step = 2.0 ** -(_bits() - 1)
    assert got[0, 0] == pytest.approx(1.0 - one_step, abs=_slack())  # 32767 / 32768
    assert got[1, 0] == pytest.approx(-1.0, abs=_slack())
    assert abs(got[2, 0] - 0.8) <= _half_step() + _slack()           # 満尺から遠い所は半分の段
    assert float(np.abs(got - ms.reference_mix(arrays, {k: 1.0 for k in ms.ALL}, 1.0)).max()) <= one_step + _slack()
    assert out.clipped is False and out.clipped_samples == 0 and out.peak == 1.0


def test_progress_is_monotonic_and_ends_at_total(stems, tmp_path):
    stems_dir, arrays = stems
    seen = []
    out = _run(stems_dir, tmp_path / "p.wav", FORMAT_WAV, on_progress=lambda d, t: seen.append((d, t)))
    total = arrays["vocals"].shape[0]
    assert [t for _, t in seen] == [total] * len(seen)
    dones = [d for d, _ in seen]
    assert dones == sorted(set(dones)) and dones[-1] == total and len(dones) > 2
    assert out.frames == total


def test_partial_file_uses_another_name_in_the_same_folder_until_done(stems, tmp_path):
    """書き出している間は、保存先と同じフォルダの別名にだけ書く。終わってから名前を替える（保存先の名前は途中で現れない）。"""
    stems_dir, _ = stems
    dest = tmp_path / "out.wav"
    pattern = re.compile(PART_NAME.format(name=re.escape(dest.name)))
    snaps = []
    _run(stems_dir, dest, FORMAT_WAV, on_progress=lambda d, t: snaps.append([n for n in _entries(tmp_path) if n != "stems"]))
    assert snaps and all(len(s) == 1 and pattern.match(s[0]) for s in snaps[:-1]), snaps
    assert "out.wav" not in snaps[0]
    assert [n for n in _entries(tmp_path) if n != "stems"] == ["out.wav"]


def test_existing_destination_is_replaced_only_at_the_end(stems, tmp_path):
    """既にある保存先は、成功するまで元のまま。やめたら元のまま残る。"""
    stems_dir, _ = stems
    dest = tmp_path / "keep.wav"
    dest.write_bytes(b"old")
    flag = ms.CancelFlag()
    with pytest.raises(ExportCancelled):
        _run(stems_dir, dest, FORMAT_WAV, cancel=flag, on_progress=lambda d, t: flag.set())
    assert dest.read_bytes() == b"old"
    assert [n for n in _entries(tmp_path) if n != "stems"] == ["keep.wav"]
    _run(stems_dir, dest, FORMAT_WAV)
    assert dest.read_bytes() != b"old"


# ---------------------------------------------------------------- 条件 4: 切り落とし
def test_clip_reported_only_when_over_one(stems, tmp_path):
    stems_dir, arrays = stems
    # 超えない（全体 100%。和の最大は 0.9 以下）
    quiet = _run(stems_dir, tmp_path / "quiet.wav", FORMAT_WAV)
    assert quiet.clipped is False and quiet.clipped_samples == 0 and quiet.peak <= 4 * support.tcfg()["export_stem_peak"] + 1e-12
    # 超える（全体 200%）
    loud_spec = ms.spec(master=2.0)
    ref = ms.reference_mix(arrays, {n: 1.0 for n in ms.ALL}, 2.0)
    expected_count = int(np.count_nonzero(np.abs(ref) > 1.0))
    assert expected_count > 0, "試験の信号が小さすぎて、切り落としが起きない"
    loud = _run(stems_dir, tmp_path / "loud.wav", FORMAT_WAV, loud_spec)
    got = ms.read_wav(tmp_path / "loud.wav")
    assert loud.clipped is True and loud.clipped_samples == expected_count
    assert loud.peak == pytest.approx(float(np.abs(ref).max()), abs=1e-12)
    assert float(np.abs(got).max()) <= 1.0                       # 出た値は ±1.0 以内
    assert float(got.max()) == pytest.approx(1.0 - 2.0 ** -(_bits() - 1), abs=_slack())   # 上の端は 32767
    # 切り落とした所以外は、聞いていた大きさのまま（全体を勝手に下げない）
    keep = np.abs(ref) <= 1.0 - 2.0 ** -(_bits() - 1)
    assert float(np.abs(got[keep] - ref[keep]).max()) <= _half_step() + _slack()
    # 切り落とした所は ±1.0 の端
    assert np.all(np.abs(got[np.abs(ref) > 1.0]) >= 1.0 - 2.0 ** -(_bits() - 1) - _slack())


def test_clip_count_boundary_exactly_one_is_not_clipped(tmp_path):
    n = support.tcfg()["export_block_frames"] + 5
    z = np.zeros((n, 2), dtype="float32")
    arrays = {k: z.copy() for k in ms.ALL}
    arrays["vocals"][3] = 0.5
    arrays["drums"][3] = 0.5     # 和が 1.0 ぴったり
    arrays["vocals"][4] = 0.5
    arrays["drums"][4] = 0.5
    arrays["bass"][4] = 2.0 ** -20   # 和が 1.0 をわずかに超える
    stemset.save_stems(tmp_path / "stems", arrays)
    out = _run(tmp_path / "stems", tmp_path / "b.wav", FORMAT_WAV)
    # 4 の左右 2 つを数える（3 は数えない）。超えた分（2^-20）は知らせの余白（clip_report_margin）より小さいので、知らせは出ない
    margin = config.load()["export"]["clip_report_margin"]
    assert 2.0 ** -20 < margin
    assert out.clipped_samples == 2 and out.clipped is False
    arrays["bass"][4] = margin * 4   # 余白より大きく超える → 知らせが出る
    stemset.save_stems(tmp_path / "stems", arrays)
    out1 = _run(tmp_path / "stems", tmp_path / "b1.wav", FORMAT_WAV)
    assert out1.clipped_samples == 2 and out1.clipped is True
    arrays["bass"][4] = 0.0
    stemset.save_stems(tmp_path / "stems", arrays)
    out2 = _run(tmp_path / "stems", tmp_path / "b2.wav", FORMAT_WAV)
    assert out2.clipped is False and out2.clipped_samples == 0


# ---------------------------------------------------------------- 条件 3: MP3
def test_mp3_decodes_with_matching_length_and_mix_and_leaves_only_the_destination(tmp_path):
    """書き出した MP3 を既存の読み込み（decode_audio）で読め、先頭が ID3 か同期語らしく、長さが元と合い、音が元の混ぜと近い
    （混ぜ方が違う物とは遠い）。保存先の名前に日本語・空白を含み、保存先のフォルダに残る物は保存先と stems だけ。信号は高さの違う正弦波
    （雑音は MP3 の損失で大きく外れるため）。音声の形式が MP3（層 III）である事は、ここでは見ない（test_mp3_file_is_layer_iii_… が見る）。"""
    stems_dir = tmp_path / "stems"
    arrays = ms.make_tone_stems(stems_dir)
    dest = tmp_path / "テスト 書き出し.mp3"
    spec = ms.spec({"vocals": 0.0, "drums": 0.6})
    done = []
    out = _run(stems_dir, dest, FORMAT_MP3, spec, on_progress=lambda d, t: done.append(d))
    head = dest.read_bytes()[:3]
    assert head == b"ID3" or (head[0] == 0xFF and head[1] & 0xE0 == 0xE0), head
    dec = decode.decode_audio(dest)
    rate = config.load()["audio"]["sample_rate"]
    tol = support.tcfg()["fmt_mp3_length_tolerance_sec"]
    total = arrays["vocals"].shape[0]
    assert abs(dec.samples.shape[0] - total) / rate <= tol, (dec.samples.shape[0], total)
    power = config.load()["web"]["gain_curve_power"]
    ref = ms.reference_mix(arrays, mixdown.part_amps(spec, power), 1.0)
    n = min(ref.shape[0], dec.samples.shape[0])
    corr = float(np.corrcoef(ref[:n].ravel(), dec.samples[:n].astype("float64").ravel())[0, 1])
    assert corr >= support.tcfg()["export_mp3_min_corr"], corr
    other = ms.reference_mix(arrays, {k: 1.0 for k in ms.ALL}, 1.0)    # 混ぜ方が違う（ボーカルを消していない）物
    corr_other = float(np.corrcoef(other[:n].ravel(), dec.samples[:n].astype("float64").ravel())[0, 1])
    assert corr > corr_other, (corr, corr_other)
    assert out.path == dest and out.frames == total and out.clipped is False
    assert done[-1] == total
    assert _entries(tmp_path) == ["stems", "テスト 書き出し.mp3"]
    assert ms.ffmpeg_children() == []


def test_pcm_sent_to_the_encoder_is_the_clipped_mix(stems, tmp_path):
    """ffmpeg の標準入力へ流す生の PCM（float32・リトルエンディアン・左右交互）が、切り落とした混ぜそのもの。
    偽物の ffmpeg が受けた物をそのまま書きかけへ書き、それが保存先になる。±1.0 を超えた所は ±1.0 に切られ、超えない所は 1 つも変わらない。"""
    stems_dir, arrays = stems
    echo = "import sys; open(sys.argv[1], 'wb').write(sys.stdin.buffer.read())"
    out = _run(stems_dir, tmp_path / "pcm.mp3", FORMAT_MP3, ms.spec(master=2.0), popen=ms.fake_popen(echo))
    got = np.frombuffer((tmp_path / "pcm.mp3").read_bytes(), dtype="<f4").reshape(-1, 2)
    ref = ms.reference_mix(arrays, {n: 1.0 for n in ms.ALL}, 2.0)
    assert out.clipped is True and got.shape == ref.shape
    assert float(np.abs(got).max()) <= 1.0
    assert np.array_equal(got, np.clip(ref, -1.0, 1.0).astype("<f4"))


def test_mp3_clipping_is_reported_and_decodes(stems, tmp_path):
    stems_dir, _ = stems
    out = _run(stems_dir, tmp_path / "loud.mp3", FORMAT_MP3, ms.spec(master=2.0))
    assert out.clipped is True and out.clipped_samples > 0
    assert decode.decode_audio(tmp_path / "loud.mp3").samples.shape[0] > 0


# ---------------------------------------------------------------- 条件 8: 外へ出ない・窓を出さない
def test_mp3_args_have_no_network(stems, tmp_path):
    """ffmpeg の引数に URL の形が無く、入力は標準入力の生の PCM（pipe:0）、出力は保存先と同じフォルダの書きかけ。"""
    stems_dir, _ = stems
    rec = ms.RecordingPopen()
    dest = tmp_path / "net.mp3"
    _run(stems_dir, dest, FORMAT_MP3, popen=rec)
    args = rec.args
    assert not any("://" in a for a in args), args
    assert args[args.index("-i") + 1] == "pipe:0"
    assert args[args.index("-protocol_whitelist") + 1] == "file,pipe"
    assert args[args.index("-f") + 1] == "f32le" and args[args.index("-c:a") + 1] == "libmp3lame"
    assert args[args.index("-b:a") + 1] == f"{config.load()['export']['mp3_bitrate_kbps']}k"
    assert "-nostdin" in args
    assert args[-3:-1] == ["-f", "mp3"]
    out = args[-1]
    assert re.match(PART_NAME.format(name=re.escape(dest.name)), out.split("\\")[-1].split("/")[-1]), out
    assert out.startswith(str(tmp_path))                              # 保存先と同じフォルダ
    assert rec.kw["stdin"] == subprocess.PIPE and rec.kw["stdout"] == subprocess.DEVNULL


def test_encoder_started_without_console_window(stems, tmp_path):
    """ffmpeg は、黒い窓を出さない指定で起こす（decode.py の _run_ffmpeg と同じ値）。無い OS では 0 と同じ。"""
    stems_dir, _ = stems
    rec = ms.RecordingPopen()
    _run(stems_dir, tmp_path / "w.mp3", FORMAT_MP3, popen=rec)
    assert rec.kw["creationflags"] == getattr(subprocess, "CREATE_NO_WINDOW", 0)


def test_export_makes_no_connection(stems, tmp_path, guard):
    """書き出しの間、このプロセスは接続も名前の解決も試みない（NetGuard で数える）。"""
    stems_dir, _ = stems
    _run(stems_dir, tmp_path / "g.wav", FORMAT_WAV)
    _run(stems_dir, tmp_path / "g.mp3", FORMAT_MP3)
    assert guard.attempts == []


# ---------------------------------------------------------------- 条件 5: 場合の表（芯）
def test_cancel_wav_leaves_nothing(stems, tmp_path):
    stems_dir, _ = stems
    dest = tmp_path / "c.wav"
    flag = ms.CancelFlag()
    with pytest.raises(ExportCancelled):
        _run(stems_dir, dest, FORMAT_WAV, cancel=flag, on_progress=lambda d, t: flag.set())
    assert _entries(tmp_path) == ["stems"]


def test_cancel_mp3_leaves_nothing_and_no_ffmpeg(stems, tmp_path):
    stems_dir, _ = stems
    dest = tmp_path / "c.mp3"
    flag = ms.CancelFlag()
    procs = []
    with pytest.raises(ExportCancelled):
        _run(stems_dir, dest, FORMAT_MP3, cancel=flag, on_spawn=procs.append, on_progress=lambda d, t: flag.set())
    assert len(procs) == 1 and procs[0].poll() is not None
    assert _entries(tmp_path) == ["stems"]
    assert ms.ffmpeg_children() == []


def test_cancel_before_start_does_not_start_ffmpeg(stems, tmp_path):
    stems_dir, _ = stems
    rec = ms.RecordingPopen()
    with pytest.raises(ExportCancelled):
        _run(stems_dir, tmp_path / "x.mp3", FORMAT_MP3, cancel=ms.CancelFlag(True), popen=rec)
    assert rec.args is None and _entries(tmp_path) == ["stems"]


def test_cancel_stops_within_a_block_or_two(stems, tmp_path):
    """やめる合図から、次の区間を混ぜる前に止まる（合図の後に書く区間は 0）。"""
    stems_dir, _ = stems
    flag = ms.CancelFlag()
    seen = []

    def prog(d, t):
        seen.append(d)
        if len(seen) == 2:
            flag.set()

    with pytest.raises(ExportCancelled):
        _run(stems_dir, tmp_path / "s.wav", FORMAT_WAV, cancel=flag, on_progress=prog)
    assert len(seen) == 2


def test_ffmpeg_dies_midway_fails_cleanly(stems, tmp_path):
    """ffmpeg が途中で死んだ: 失敗（encoder_failed）・保存先に何も残らない・プロセスが残らない。"""
    stems_dir, _ = stems
    with pytest.raises(ExportError) as ei:
        _run(stems_dir, tmp_path / "d.mp3", FORMAT_MP3, popen=ms.fake_popen(DIE_AFTER_FIRST_BYTE))
    assert ei.value.code == CODE_ENCODER_FAILED and ei.value.message
    assert _entries(tmp_path) == ["stems"]
    assert ms.python_children() == []


def test_mp3_encoder_missing_is_named(stems, tmp_path):
    stems_dir, _ = stems
    with pytest.raises(ExportError) as ei:
        _run(stems_dir, tmp_path / "m.mp3", FORMAT_MP3, popen=ms.fake_popen(NO_ENCODER))
    assert ei.value.code == CODE_MP3_ENCODER_MISSING
    assert _entries(tmp_path) == ["stems"] and ms.python_children() == []


def test_ffmpeg_that_never_finishes_is_killed_after_the_wait(stems, tmp_path):
    """送り終えた後に終わらない ffmpeg は、待ちの上限で止めて失敗にする（残さない）。"""
    stems_dir, _ = stems
    cfg = ms.export_cfg(ffmpeg_finish_wait_sec=0.5)
    t0 = time.monotonic()
    with pytest.raises(ExportError) as ei:
        _run(stems_dir, tmp_path / "n.mp3", FORMAT_MP3, popen=ms.fake_popen(NEVER_FINISH), config=cfg)
    assert ei.value.code == CODE_ENCODER_FAILED
    assert time.monotonic() - t0 < 10 * cfg["export"]["ffmpeg_finish_wait_sec"] + 5
    assert _entries(tmp_path) == ["stems"] and ms.python_children() == []


def test_on_spawn_failure_stops_the_encoder(stems, tmp_path):
    """束へ入れられない（on_spawn が投げる）: 起こした ffmpeg を止めて失敗にする。何も書かない。"""
    stems_dir, _ = stems
    procs = []

    def bad(proc):
        procs.append(proc)
        raise OSError("no job object")

    with pytest.raises(ExportError) as ei:
        _run(stems_dir, tmp_path / "b.mp3", FORMAT_MP3, on_spawn=bad)
    assert ei.value.code == CODE_ENCODER_FAILED
    assert len(procs) == 1 and procs[0].poll() is not None
    assert _entries(tmp_path) == ["stems"] and ms.ffmpeg_children() == []


def test_on_spawn_runs_once_before_the_first_progress_and_not_for_wav(stems, tmp_path):
    stems_dir, _ = stems
    events = []
    _run(stems_dir, tmp_path / "e.mp3", FORMAT_MP3, on_spawn=lambda p: events.append("spawn"),
         on_progress=lambda d, t: events.append("progress"))
    assert events[0] == "spawn" and events.count("spawn") == 1 and "progress" in events
    events2 = []
    _run(stems_dir, tmp_path / "e.wav", FORMAT_WAV, on_spawn=lambda p: events2.append("spawn"))
    assert events2 == []


def test_destination_folder_missing_fails_without_files(stems, tmp_path):
    stems_dir, _ = stems
    for fmt in (FORMAT_WAV, FORMAT_MP3):
        with pytest.raises(ExportError) as ei:
            _run(stems_dir, tmp_path / "no_such_dir" / f"x.{fmt}", fmt)
        assert ei.value.code == CODE_WRITE_FAILED
    assert _entries(tmp_path) == ["stems"] and ms.ffmpeg_children() == []


def test_destination_that_cannot_be_replaced_fails_and_removes_the_part(stems, tmp_path):
    """保存先が置き換えられない（同じ名前のフォルダがある）: 失敗（write_failed）・書きかけを消す。"""
    stems_dir, _ = stems
    (tmp_path / "blocked.wav").mkdir()
    with pytest.raises(ExportError) as ei:
        _run(stems_dir, tmp_path / "blocked.wav", FORMAT_WAV)
    assert ei.value.code == CODE_WRITE_FAILED
    assert _entries(tmp_path) == ["blocked.wav", "stems"]


# ---------------------------------------------------------------- 失敗の名前（入力と設定）
def test_stem_problems_are_stem_mismatch(tmp_path):
    for case in ("missing", "short", "rate", "channels"):
        d = tmp_path / case
        arrays = ms.make_stems(d)
        if case == "missing":
            stemset.stem_path(d, "bass").unlink()
        elif case == "short":
            sf.write(str(stemset.stem_path(d, "bass")), arrays["bass"][:-1], config.load()["audio"]["sample_rate"], subtype="FLOAT")
        elif case == "rate":
            sf.write(str(stemset.stem_path(d, "bass")), arrays["bass"], config.load()["audio"]["sample_rate"] // 2, subtype="FLOAT")
        else:
            sf.write(str(stemset.stem_path(d, "bass")), arrays["bass"][:, :1], config.load()["audio"]["sample_rate"], subtype="FLOAT")
        out_dir = tmp_path / ("out_" + case)
        out_dir.mkdir()
        with pytest.raises(ExportError) as ei:
            _run(d, out_dir / "x.wav", FORMAT_WAV)
        assert ei.value.code == CODE_STEM_MISMATCH, case
        assert _entries(out_dir) == [], case


@pytest.mark.parametrize("edit", [
    lambda c: c["export"].update(wav_bits=24),
    lambda c: c["export"].update(block_frames=0),
    lambda c: c["export"].update(block_frames=True),
    lambda c: c["web"].update(gain_curve_power=0),
    lambda c: c["web"].update(gain_curve_power=-1),
    lambda c: c["web"].update(gain_curve_power=float("nan")),
    lambda c: c["web"].update(gain_curve_power=float("inf")),
    lambda c: c["web"].update(gain_curve_power="2"),
    lambda c: c["web"].update(gain_curve_power=True),
])
def test_bad_config_is_named_and_writes_nothing(stems, tmp_path, edit):
    stems_dir, _ = stems
    cfg = ms.export_cfg()
    edit(cfg)
    with pytest.raises(ExportError) as ei:
        _run(stems_dir, tmp_path / "x.wav", FORMAT_WAV, config=cfg)
    assert ei.value.code == CODE_BAD_CONFIG
    assert _entries(tmp_path) == ["stems"]


def test_ffmpeg_missing_is_named_for_mp3_only(stems, tmp_path):
    stems_dir, _ = stems
    cfg = ms.export_cfg()
    cfg["decode"]["ffmpeg"] = "ffmpeg_that_does_not_exist_p22b1"
    with pytest.raises(ExportError) as ei:
        _run(stems_dir, tmp_path / "x.mp3", FORMAT_MP3, config=cfg)
    assert ei.value.code == CODE_FFMPEG_MISSING
    _run(stems_dir, tmp_path / "x.wav", FORMAT_WAV, config=cfg)   # WAV は ffmpeg が無くても書ける
    assert _entries(tmp_path) == ["stems", "x.wav"]


def test_unknown_format_is_a_programming_error(stems, tmp_path):
    stems_dir, _ = stems
    with pytest.raises(ValueError):
        _run(stems_dir, tmp_path / "x.ogg", "ogg")


def test_failure_messages_are_dictionary_sentences(stems, tmp_path):
    """失敗の文は辞書の文（鍵の名前のままではない）。ja・en の両方で、文が出る。"""
    from stemcore import i18n
    stems_dir, _ = stems
    for lang in ("ja", "en"):
        i18n.use(lang)
        with pytest.raises(ExportError) as ei:
            _run(stems_dir, tmp_path / "no_such_dir" / "x.wav", FORMAT_WAV)
        assert not ei.value.message.startswith("export.") and ei.value.message
        with pytest.raises(ExportError) as ei2:
            _run(stems_dir, tmp_path / "x.mp3", FORMAT_MP3, popen=ms.fake_popen(NO_ENCODER))
        assert ei2.value.message == i18n.t("export.mp3_encoder_missing") and not ei2.value.message.startswith("export.")


# ---------------------------------------------------------------- 直し C1: 終わりの境目・後始末・失敗の名前
ECHO_OK = "import sys; open(sys.argv[1], 'wb').write(sys.stdin.buffer.read())"                      # 受けた物を書きかけへ書いて 0 で終わる
EXIT3_AT_EOF = "import sys; sys.stdin.buffer.read(); sys.exit(3)"                                     # 送り終えた後で失敗する
MISSING_NOT_LAST = ("import sys; sys.stderr.write(\"Unknown encoder 'libmp3lame'\\nlater line\\n\"); "
                    "sys.stderr.flush(); sys.exit(1)")                                                  # 欠落の行が最後の行でない
NAME_ONLY = "import sys; sys.stderr.write('libmp3lame: init failed\\n'); sys.stderr.flush(); sys.exit(1)"   # 名前は出るが「口が無い」ではない


class _LastBlockCancel:
    """最後の区切りの進みの通知で、やめる合図を立てる（最後の区切りの後は、ループの先頭の確かめが無い）。"""

    def __init__(self) -> None:
        self.flag = ms.CancelFlag()

    def __call__(self, done: int, total: int) -> None:
        if done == total:
            self.flag.set()


@pytest.mark.parametrize("fmt", [FORMAT_WAV, FORMAT_MP3])
def test_cancel_during_the_last_block_cancels_and_keeps_the_existing_destination(stems, tmp_path, fmt):
    """最後の区切りの書き込み後に来た合図: 名前を替える直前の確かめで「やめた」（出来た、にならない）。既存の保存先は変わらない（指摘 3）。"""
    stems_dir, _ = stems
    dest = tmp_path / f"keep.{fmt}"
    dest.write_bytes(b"OLD")
    hook = _LastBlockCancel()
    kw = {"popen": ms.fake_popen(ECHO_OK)} if fmt == FORMAT_MP3 else {}
    with pytest.raises(ExportCancelled):
        _run(stems_dir, dest, fmt, cancel=hook.flag, on_progress=hook, **kw)
    assert dest.read_bytes() == b"OLD" and _entries(tmp_path) == [dest.name, "stems"]
    assert ms.python_children() == []


def test_cancel_after_the_boundary_is_ignored_and_the_file_is_complete(stems, tmp_path, monkeypatch):
    """境目は「名前を替える直前」の 1 つ。名前を替える呼び出しの中で来た合図は効かない（出来た）。出来た物は完全で、書きかけは残らない。"""
    stems_dir, arrays = stems
    flag = ms.CancelFlag()
    real = mixdown.os.replace

    def replace_then_late_cancel(src, dst):  # noqa: ANN001, ANN202
        flag.set()   # 確かめの後・名前を替える最中に来た合図
        return real(src, dst)

    monkeypatch.setattr(mixdown.os, "replace", replace_then_late_cancel)
    dest = tmp_path / "late.wav"
    out = _run(stems_dir, dest, FORMAT_WAV, cancel=flag)
    assert out.path == dest and _entries(tmp_path) == ["late.wav", "stems"]
    ref = ms.reference_mix(arrays, {n: 1.0 for n in ms.ALL}, 1.0)
    assert ms.read_wav(dest).shape == ref.shape


def test_cancel_wins_over_a_failed_encoder_exit_after_the_last_block(stems, tmp_path):
    """送り終えた後に ffmpeg が失敗しても、その前に合図が立っていれば「やめた」（止めたのは自分。同じ合図で結果が割れない。指摘 3・11）。"""
    stems_dir, _ = stems
    hook = _LastBlockCancel()
    with pytest.raises(ExportCancelled):
        _run(stems_dir, tmp_path / "x.mp3", FORMAT_MP3, cancel=hook.flag, on_progress=hook, popen=ms.fake_popen(EXIT3_AT_EOF))
    assert _entries(tmp_path) == ["stems"] and ms.python_children() == []
    with pytest.raises(ExportError):   # 合図が無ければ、同じ失敗は失敗のまま
        _run(stems_dir, tmp_path / "y.mp3", FORMAT_MP3, popen=ms.fake_popen(EXIT3_AT_EOF))


def test_cancel_that_arrives_while_the_encoder_is_being_joined_to_the_job_is_seen_right_after(stems, tmp_path):
    """束へ入れる呼び出し（on_spawn）の間に立った合図を、戻った直後に見て、1 区切りも書かずにやめる。起こした ffmpeg は残らない（指摘 5）。"""
    stems_dir, _ = stems
    flag = ms.CancelFlag()
    procs, progress = [], []
    with pytest.raises(ExportCancelled):
        _run(stems_dir, tmp_path / "s.mp3", FORMAT_MP3, cancel=flag, on_spawn=lambda p: (procs.append(p), flag.set()),
             on_progress=lambda d, t: progress.append(d))
    assert len(procs) == 1 and procs[0].poll() is not None and progress == []
    assert _entries(tmp_path) == ["stems"] and ms.python_children() == []


class _Pipe:
    def __init__(self, fail: bool = False) -> None:
        self.fail, self.closed = fail, False

    def __iter__(self):  # noqa: ANN204  標準エラーとして読まれても、何も出さずに終わる
        return iter(())

    def close(self) -> None:
        self.closed = True
        if self.fail:
            raise OSError("close failed")


class _FakeProc:
    """_Encoder が触る口だけの偽物（止める・閉じるの 1 つずつが失敗しても、残りへ進むかを見る）。"""

    def __init__(self, *, kill_fails: bool = False, stdin_fails: bool = False) -> None:
        self.stdin, self.stderr = _Pipe(stdin_fails), _Pipe()
        self.killed, self.kill_fails, self.rc = 0, kill_fails, None

    def poll(self):  # noqa: ANN201
        return self.rc

    def kill(self) -> None:
        self.killed += 1
        if self.kill_fails:
            raise OSError("kill failed")
        self.rc = -9

    def wait(self, timeout=None):  # noqa: ANN001, ANN201
        if self.rc is None:
            raise subprocess.TimeoutExpired("x", timeout)
        return self.rc


@pytest.mark.parametrize("kill_fails,stdin_fails", [(False, False), (True, False), (False, True), (True, True)])
def test_encoder_shutdown_does_every_step_even_when_one_fails(kill_fails, stdin_fails):
    """止める・入力を閉じる・読み手を待つ・標準エラーを閉じる、は 1 つずつ守る。どれかが失敗しても次へ進み、投げず、何度呼んでもよい（指摘 10）。"""
    proc = _FakeProc(kill_fails=kill_fails, stdin_fails=stdin_fails)
    enc = mixdown._Encoder(proc, 3, 0.05)
    enc._reader.join(timeout=1)    # 偽物の標準エラーは読めない（読み手は例外で終わる）
    errs = enc.shutdown()
    assert proc.killed == 1 and proc.stdin.closed and proc.stderr.closed
    assert len(errs) >= int(kill_fails) + int(stdin_fails)
    enc.shutdown()   # 2 回目も投げない


def test_encoder_that_fails_to_start_its_reader_stops_the_child_it_was_given(monkeypatch):
    """子を起こした後、読み手の係を起こせなくても、その子は止めて閉じる（`_Encoder` ができる前に失敗すると、止める人が居ない。指摘 10）。"""
    class NoStart(threading.Thread):
        def start(self):  # noqa: ANN202
            raise RuntimeError("cannot start thread")

    monkeypatch.setattr(mixdown.threading, "Thread", NoStart)
    proc = _FakeProc()
    with pytest.raises(RuntimeError):
        mixdown._Encoder(proc, 3, 0.05)
    # 段 E（指摘 1(a)）: 助けの係を起こせない時は、パイプを直に閉じない（詰まると期限へ戻れない）。子は止める
    assert proc.killed == 1 and not proc.stdin.closed and not proc.stderr.closed


def test_encoder_tail_reads_while_the_reader_is_still_appending(tmp_path):
    """読み手が足している間に数え直しても壊れない（共有の列を、錠なしで走査しない。指摘 10）。"""
    enc = mixdown._Encoder(_FakeProc(), 2, 0.05)
    for i in range(200):
        with enc._lines_lock:
            enc.lines.append(f"line {i}\n".encode())
        assert enc.lines_text()[-1] == f"line {i}"
    assert len(enc.lines_text()) == 2


def test_missing_encoder_is_named_only_when_an_unknown_encoder_line_exists_anywhere_in_the_tail(stems, tmp_path):
    """「口が無い」と言うのは `unknown encoder` の行が在る時だけ。最後の行でなくてもよく、`libmp3lame` の名前だけでは言わない（指摘 17）。"""
    stems_dir, _ = stems
    with pytest.raises(ExportError) as ei:
        _run(stems_dir, tmp_path / "a.mp3", FORMAT_MP3, popen=ms.fake_popen(MISSING_NOT_LAST))
    assert ei.value.code == CODE_MP3_ENCODER_MISSING
    with pytest.raises(ExportError) as ei2:
        _run(stems_dir, tmp_path / "b.mp3", FORMAT_MP3, popen=ms.fake_popen(NAME_ONLY))
    assert ei2.value.code == CODE_ENCODER_FAILED
    assert _entries(tmp_path) == ["stems"]


@pytest.mark.parametrize("fmt,code", [(FORMAT_WAV, CODE_WRITE_FAILED), (FORMAT_MP3, CODE_ENCODER_FAILED)])
def test_an_empty_or_missing_part_is_named_by_the_format(stems, tmp_path, monkeypatch, fmt, code):
    """書きかけが無い・空: WAV は書き出しの失敗（write_failed）、MP3 だけが ffmpeg の失敗（encoder_failed）。WAV に MP3 の文を出さない（指摘 17）。"""
    stems_dir, _ = stems
    real = mixdown.Path.is_file
    monkeypatch.setattr(mixdown.Path, "is_file", lambda self: False if self.name.endswith(".part") else real(self))
    kw = {"popen": ms.fake_popen(ECHO_OK)} if fmt == FORMAT_MP3 else {}
    with pytest.raises(ExportError) as ei:
        _run(stems_dir, tmp_path / f"e.{fmt}", fmt, **kw)
    assert ei.value.code == code
    if fmt == FORMAT_WAV:
        assert ei.value.message == mixdown.t("export.write_failed")


def test_a_part_that_cannot_be_removed_is_reported_once_through_on_leftover(stems, tmp_path, monkeypatch):
    """書きかけを待ちの上限まで消せなかった時は、黙らず `on_leftover(書きかけのパス)` で知らせる（記録に書くため。指摘 4）。決まった結果は替えない。
    消せた時は呼ばない。"""
    stems_dir, _ = stems
    calls = []
    cfg = ms.export_cfg(part_remove_wait_sec=0.05)
    out = _run(stems_dir, tmp_path / "ok.wav", FORMAT_WAV, config=cfg, on_leftover=calls.append)
    assert calls == [] and out.path.exists()
    real = mixdown.Path.unlink

    def stuck(self, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if self.name.endswith(".part"):
            raise PermissionError("held")
        return real(self, *a, **k)

    monkeypatch.setattr(mixdown.Path, "unlink", stuck)
    hook = _LastBlockCancel()   # 書きかけを作ってから、最後の区切りでやめる（書きかけの削除が走る）
    with pytest.raises(ExportCancelled):
        _run(stems_dir, tmp_path / "no2.wav", FORMAT_WAV, cancel=hook.flag, on_progress=hook, config=cfg, on_leftover=calls.append)
    assert len(calls) == 1 and calls[0].name.startswith("no2.wav.") and calls[0].name.endswith(".part")


def test_huge_integers_in_a_mix_are_a_mix_error_not_an_overflow():
    """float に直せないほど大きい整数（json.loads が通す）でも、MixError（例外を外へ出さず断る）。範囲内の整数は受ける（指摘 12）。"""
    good = ms.spec()
    obj = {"gains": dict(good.gains), "muted": dict(good.muted), "master": 10 ** 400}
    with pytest.raises(MixError):
        mixdown.parse_mix(obj)
    obj2 = {"gains": {**good.gains, "bass": -10 ** 400}, "muted": dict(good.muted), "master": 1}
    with pytest.raises(MixError):
        mixdown.parse_mix(obj2)
    assert mixdown.parse_mix({"gains": {n: 1 for n in ms.ALL}, "muted": dict(good.muted), "master": 1}).master == 1.0


def _first_mp3_layer(path) -> int:  # noqa: ANN001
    """MP3 の最初の枠の header から、層の番号（3 = MP3）を読む。ID3 の印があれば、その大きさを飛ばす。"""
    raw = path.read_bytes()
    pos = 0
    if raw[:3] == b"ID3":
        pos = 10 + ((raw[6] & 0x7F) << 21 | (raw[7] & 0x7F) << 14 | (raw[8] & 0x7F) << 7 | (raw[9] & 0x7F))
    assert raw[pos] == 0xFF and raw[pos + 1] & 0xE0 == 0xE0, "枠の同期語が無い"
    return 4 - ((raw[pos + 1] >> 1) & 0x3)   # 層 III = ビット 01 → 3


def test_mp3_first_frame_header_has_the_sync_word_and_layer_iii_bits(stems, tmp_path):
    """見ているのは、最初の枠の header の同期語と層のビットが III（MP3）である事だけ（ID3 があれば飛ばす）。枠として有効か・全体の音は
    見ない（長さと音は test_mp3_decodes_with_matching_length_and_mix_and_leaves_only_the_destination が、デコードして見る。指摘 20・12）。"""
    stems_dir, _ = stems
    _run(stems_dir, tmp_path / "layer.mp3", FORMAT_MP3)
    assert _first_mp3_layer(tmp_path / "layer.mp3") == 3


# ---------------------------------------------------------------- 直し D1: 最後の照会・上書き・後始末の期限
class _QueryCancel:
    """やめる合図の偽物。呼びの並びを log に書く（is_set の呼び）。`on_query` を立てた時だけ、書きかけの照会（is_file・stat）で合図を立てる。"""

    def __init__(self, log: list, *, set_on_query: bool = False) -> None:
        self.log, self.set_on_query, self._set = log, set_on_query, False

    def is_set(self) -> bool:
        self.log.append("is_set")
        return self._set

    def fire(self) -> None:
        self._set = True


def _spy_part_queries(monkeypatch, log: list, cancel: _QueryCancel) -> None:  # noqa: ANN001
    """書きかけ（.part）への Path.is_file・Path.stat と、名前替え（os.replace・os.rename）を、log に書く（合図を立てる設定なら、立てる）。"""
    real_is_file, real_stat = mixdown.Path.is_file, mixdown.Path.stat

    def is_file(self, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if self.name.endswith(".part"):
            log.append("query")
            if cancel.set_on_query:
                cancel.fire()
        return real_is_file(self, *a, **k)

    def stat(self, *a, **k):  # noqa: ANN001, ANN002, ANN003, ANN202
        if self.name.endswith(".part"):
            log.append("query")
            if cancel.set_on_query:
                cancel.fire()
        return real_stat(self, *a, **k)

    monkeypatch.setattr(mixdown.Path, "is_file", is_file)
    monkeypatch.setattr(mixdown.Path, "stat", stat)
    for name in ("replace", "rename"):
        real = getattr(mixdown.os, name)
        monkeypatch.setattr(mixdown.os, name, lambda s, d, _r=real, _n=name: (log.append(_n), _r(s, d))[1])


@pytest.mark.parametrize("fmt", [FORMAT_WAV, FORMAT_MP3])
def test_cancel_that_arrives_during_the_last_part_query_cancels_and_keeps_the_destination(stems, tmp_path, monkeypatch, fmt):
    """D1 指摘 1・10。最後の合図の確かめを、書きかけの照会（is_file・stat）の後に置く。照会の最中に立った合図でも、名前を替えずに
    「やめた」（既存の保存先は変わらない・書きかけは残らない）。照会の後に合図を見ない順だと、置き換えてしまう。"""
    stems_dir, _ = stems
    dest = tmp_path / f"keep.{fmt}"
    dest.write_bytes(b"OLD")
    log: list = []
    cancel = _QueryCancel(log, set_on_query=True)
    _spy_part_queries(monkeypatch, log, cancel)
    kw = {"popen": ms.fake_popen(ECHO_OK)} if fmt == FORMAT_MP3 else {}
    with pytest.raises(ExportCancelled):
        _run(stems_dir, dest, fmt, cancel=cancel, **kw)
    assert dest.read_bytes() == b"OLD" and _entries(tmp_path) == [dest.name, "stems"]
    assert "replace" not in log and "rename" not in log
    assert ms.python_children() == []


@pytest.mark.parametrize("fmt,overwrite_ok,placer", [(FORMAT_WAV, True, "replace"), (FORMAT_MP3, True, "replace"),
                                                      (FORMAT_WAV, False, "rename"), (FORMAT_MP3, False, "rename")])
def test_nothing_runs_between_the_last_cancel_check_and_the_rename(stems, tmp_path, monkeypatch, fmt, overwrite_ok, placer):
    """D1 指摘 1。合図を見た直後が、名前替え（上書きしてよい時は os.replace・してはいけない時は os.rename）。間に、書きかけの照会・
    記録・呼び戻しを挟まない（呼びの並びの最後の 2 つが [is_set, 名前替え]）。Windows 以外では os.rename の代わりにリンクを使うので、その場合は
    名前替えが並びに出ない（出ない時は、並びの最後が is_set）。"""
    stems_dir, _ = stems
    log: list = []
    cancel = _QueryCancel(log)
    _spy_part_queries(monkeypatch, log, cancel)
    kw = {"popen": ms.fake_popen(ECHO_OK)} if fmt == FORMAT_MP3 else {}
    out = _run(stems_dir, tmp_path / f"o.{fmt}", fmt, cancel=cancel, overwrite_ok=overwrite_ok, on_progress=lambda d, t: log.append("progress"),
               **kw)
    assert out.path.exists()
    if placer == "rename" and mixdown.os.name != "nt":
        assert log[-1] == "is_set"
    else:
        assert log[-2:] == ["is_set", placer], log[-6:]


@pytest.mark.parametrize("fmt", [FORMAT_WAV, FORMAT_MP3])
def test_a_file_that_appears_at_the_destination_is_not_overwritten_when_the_name_was_not_confirmed(stems, tmp_path, fmt):
    """D1 指摘 2。上書きの確かめを通っていない名前（overwrite_ok が偽）に、書き出しの途中で別のファイルが出来たら、名前を替えずに
    dest_appeared（そのファイルは変わらない・書きかけは残らない）。窓が確かめた名前（既定）なら、置き換える。出来なければ、偽でも書ける。"""
    stems_dir, _ = stems
    kw = {"popen": ms.fake_popen(ECHO_OK)} if fmt == FORMAT_MP3 else {}
    dest = tmp_path / f"late.{fmt}"

    def appear(done: int, total: int) -> None:
        if not dest.exists():
            dest.write_bytes(b"SOMEONE ELSE")

    with pytest.raises(ExportError) as ei:
        _run(stems_dir, dest, fmt, overwrite_ok=False, on_progress=appear, **kw)
    assert ei.value.code == mixdown.CODE_DEST_APPEARED and ei.value.message == mixdown.t("export.dest_appeared")
    assert dest.read_bytes() == b"SOMEONE ELSE" and _entries(tmp_path) == [dest.name, "stems"]
    out = _run(stems_dir, dest, fmt, on_progress=appear, **kw)   # 窓が確かめた名前: 置き換える
    assert out.path == dest and dest.read_bytes() != b"SOMEONE ELSE"
    fresh = tmp_path / f"fresh.{fmt}"
    assert _run(stems_dir, fresh, fmt, overwrite_ok=False, **kw).path == fresh and fresh.stat().st_size > 0


class _StuckPipe:
    """閉じる呼びが、release が立つまで返らない（読む相手が居なくて詰まったパイプ）。標準エラーとして読まれると、release まで何も出さずに待つ。"""

    def __init__(self, release: threading.Event) -> None:
        self.release, self.closed, self.close_calls = release, False, 0

    def __iter__(self):  # noqa: ANN204
        self.release.wait()
        return iter(())

    def write(self, data) -> int:  # noqa: ANN001
        return len(data)

    def close(self) -> None:
        self.close_calls += 1
        self.release.wait()
        self.closed = True


class _StuckProc:
    """止まらない子（kill が効かず、wait は時間切れになる）。wait・kill の呼びの数を数える。"""

    def __init__(self, release: threading.Event) -> None:
        self.stdin, self.stderr = _StuckPipe(release), _StuckPipe(release)
        self.wait_calls = self.kill_calls = 0

    def poll(self):  # noqa: ANN201
        return None

    def kill(self) -> None:
        self.kill_calls += 1

    def wait(self, timeout=None):  # noqa: ANN001, ANN201
        self.wait_calls += 1
        raise subprocess.TimeoutExpired("x", timeout)


def _stop_wait() -> float:
    return ms.export_cfg()["export"]["ffmpeg_stop_wait_sec"]


def test_encoder_shutdown_runs_once_with_one_deadline_and_never_blocks_on_stuck_pipes():
    """D1 指摘 4・10。止まらない子・詰まったパイプ・終わらない読み手でも、片付けは 1 回だけ走り（wait・kill は 1 回。2 回目からは最初の結果を
    返すだけ）、全部で 1 つの期限の内に返る。読み手が居る間は標準エラーを閉じない（閉じる側が詰まる）。失敗は一覧に残り、cleanup_ok は偽。"""
    release = threading.Event()
    proc = _StuckProc(release)
    enc = mixdown._Encoder(proc, 3, 0.05)
    done = threading.Event()
    results: list = []

    def work() -> None:
        results.append(enc.shutdown())
        results.append(enc.shutdown())
        results.append(enc.cleanup_ok())
        done.set()

    th = threading.Thread(target=work, daemon=True)
    th.start()
    try:
        assert done.wait(support.tcfg()["outcome_wait_sec"]), "片付けが、詰まったパイプの閉じる呼びで返らなかった"
        assert proc.wait_calls == 1 and proc.kill_calls == 1
        assert len(results[0]) >= 3 and [type(e) for e in results[0]] == [type(e) for e in results[1]]
        assert results[2] is False and proc.stderr.close_calls == 0
    finally:
        release.set()
        th.join(support.tcfg()["outcome_wait_sec"])


def test_mp3_cancel_path_stops_and_waits_for_the_child_only_once(stems, tmp_path):
    """D1 指摘 4・10。MP3 でやめた時、止める待ちは 1 回だけ（内側の finally と外側の finally と finish が、それぞれ待ちを使い直さない）。
    子が止まらず、パイプが詰まっていても、書き出しは返り、保存先は変わらず、書きかけは残らない。"""
    stems_dir, _ = stems
    release = threading.Event()
    proc = _StuckProc(release)
    flag = ms.CancelFlag()
    dest = tmp_path / "c.mp3"
    dest.write_bytes(b"OLD")
    try:
        with pytest.raises(ExportCancelled):
            _run(stems_dir, dest, FORMAT_MP3, cancel=flag, popen=lambda a, **k: proc, config=ms.export_cfg(ffmpeg_stop_wait_sec=0.05),
                 on_progress=lambda d, t: flag.set())
        assert proc.wait_calls == 1 and proc.kill_calls == 1
        assert dest.read_bytes() == b"OLD" and _entries(tmp_path) == [dest.name, "stems"]
    finally:
        release.set()


class _OkProc:
    """終了コード 0 で終わり、書きかけに中身を書く子の偽物。標準エラーの読み手は、release まで終わらない（片付けが済まない）。"""

    def __init__(self, out, release: threading.Event) -> None:  # noqa: ANN001
        self.stdin = _OkPipe()
        self.stderr = _StuckPipe(release)
        self._out = out
        self.rc = 0

    def poll(self):  # noqa: ANN201
        return self.rc

    def kill(self) -> None:
        pass

    def wait(self, timeout=None):  # noqa: ANN001, ANN201
        open(self._out, "wb").write(b"mp3-ish bytes")
        return self.rc


class _OkPipe:
    def write(self, data) -> int:  # noqa: ANN001
        return len(data)

    def close(self) -> None:
        pass


class _Clock:
    """仮の時計。進むのは、偽の子の wait が渡された待ちを使った時だけ（実際には待たない）。"""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    sleep = staticmethod(time.sleep)


class _BudgetProc:
    """止まらない子。wait は、渡された待ちを記録し、その分だけ仮の時計を進めて時間切れにする。stdin の close は、開いたら数える（返る）。"""

    def __init__(self, clock: _Clock, release: threading.Event) -> None:
        self.clock, self.waits = clock, []
        self.stdin, self.stderr = _StuckPipe(release), _StuckPipe(release)

    def poll(self):  # noqa: ANN201
        return None

    def kill(self) -> None:
        pass

    def wait(self, timeout=None):  # noqa: ANN001, ANN201
        self.waits.append(timeout)
        self.clock.now += timeout
        raise subprocess.TimeoutExpired("x", timeout)


def test_encoder_cleanup_shares_one_deadline_across_every_step(monkeypatch):
    """E 指摘 3。止める待ちが期限を使い切った後の、入力・標準エラーを閉じる待ちは 0（期限を別々に持たない）。止める待ちは期限以下。"""
    clock = _Clock()
    monkeypatch.setattr(mixdown, "time", clock)
    release = threading.Event()
    proc = _BudgetProc(clock, release)
    bounded_waits: list = []
    real_bounded = mixdown._Encoder._bounded
    monkeypatch.setattr(mixdown._Encoder, "_bounded", staticmethod(lambda fn, w: (bounded_waits.append(w), real_bounded(fn, w))[1]))
    enc = mixdown._Encoder(proc, 3, 0.5)
    try:
        errs = enc.shutdown()
        assert proc.waits == [0.5] and sum(proc.waits) <= 0.5
        assert bounded_waits == [0.0] and len(errs) >= 2   # 入力を閉じる待ちは 0（期限を使い切った）。標準エラーは読み手が居るので閉じない
    finally:
        release.set()


def test_encoder_does_not_close_directly_when_the_helper_cannot_be_started(monkeypatch):
    """E 指摘 1(a)。助けの係を起こせなかったら、パイプを直に閉じない（詰まると期限へ戻れない）。「閉じられなかった」を一覧に足し、cleanup_ok は偽。"""
    release = threading.Event()
    release.set()

    class Pipe:
        def __init__(self) -> None:
            self.close_calls = 0

        def __iter__(self):  # noqa: ANN204
            return iter(())

        def close(self) -> None:
            self.close_calls += 1

    class Proc:
        stdin, stderr = Pipe(), Pipe()

        def poll(self):  # noqa: ANN201
            return 0

        def kill(self) -> None:
            pass

        def wait(self, timeout=None):  # noqa: ANN001, ANN201
            return 0

    def no_helper(run):  # noqa: ANN001, ANN202
        raise RuntimeError("cannot start new thread")

    monkeypatch.setattr(mixdown._Encoder, "_start_helper", staticmethod(no_helper))
    enc = mixdown._Encoder(Proc(), 3, 0.5)
    assert enc.cleanup_ok() is False
    assert Proc.stdin.close_calls == 0 and Proc.stderr.close_calls == 0
    assert any(isinstance(e, RuntimeError) for e in enc.shutdown())


class _OrderPipe:
    def __init__(self, events: list, name: str, lines=(), fail_write: bool = False, fail_first_close: bool = False) -> None:  # noqa: ANN001
        self.events, self.name, self.lines = events, name, list(lines)
        self.fail_write, self.fail_first_close, self.closes = fail_write, fail_first_close, 0

    def __iter__(self):  # noqa: ANN204
        return iter(self.lines)

    def write(self, data) -> int:  # noqa: ANN001
        if self.fail_write:
            raise BrokenPipeError("pipe closed")
        return len(data)

    def close(self) -> None:
        self.closes += 1
        self.events.append(f"{self.name}.close")
        if self.fail_first_close and self.closes == 1:
            raise OSError("close failed")


class _OrderProc:
    """呼びの順を記録する子。生きている（poll が None）間は、止めるまで終わらない。"""

    def __init__(self, out, events: list, **pipe_kw) -> None:  # noqa: ANN001
        self.events, self._out, self.alive, self.waits = events, out, True, []
        self.stdin = _OrderPipe(events, "stdin", **pipe_kw)
        self.stderr = _OrderPipe(events, "stderr", lines=[b"boom detail\n"])

    def poll(self):  # noqa: ANN201
        return None if self.alive else 1

    def kill(self) -> None:
        self.events.append("kill")
        self.alive = False

    def wait(self, timeout=None):  # noqa: ANN001, ANN201
        self.events.append("wait")
        self.waits.append(timeout)
        return 1


def test_mp3_write_failure_stops_the_child_before_closing_the_input(stems, tmp_path):
    """E 指摘 1(b)。書き込みが失敗したら、正常の終わり方（入力を閉じて長く待つ）に入らず、先に子を止める。待ちは止める期限の内。
    ffmpeg の失敗の文（標準エラーの末尾）は、片付けの後でも読める。"""
    stems_dir, _ = stems
    events: list = []
    procs: list = []

    def popen(a, **k):  # noqa: ANN001, ANN202
        procs.append(_OrderProc(a[-1], events, fail_write=True))
        return procs[0]

    cfg = ms.export_cfg(ffmpeg_stop_wait_sec=0.5, ffmpeg_finish_wait_sec=40.0)
    dest = tmp_path / "w.mp3"
    with pytest.raises(ExportError) as ei:
        _run(stems_dir, dest, FORMAT_MP3, config=cfg, popen=popen)
    assert ei.value.code == CODE_ENCODER_FAILED and "boom detail" in ei.value.message
    assert events.index("kill") < events.index("stdin.close")
    assert procs[0].waits and all(w <= 0.5 for w in procs[0].waits)
    assert _entries(tmp_path) == ["stems"]


def test_mp3_is_not_placed_when_the_first_input_close_failed_even_if_later_cleanup_succeeds(stems, tmp_path):
    """E 指摘 1(c)。正常の終わりで最初の入力クローズが失敗したら、子が終了コード 0 で終わり、後の再クローズが成功しても、名前を替えない。
    最初のクローズが成功する子なら置き換わる（対）。"""
    stems_dir, _ = stems
    release = threading.Event()
    release.set()
    dest = tmp_path / "first_close.mp3"
    dest.write_bytes(b"OLD")

    def make(fail: bool):  # noqa: ANN202
        def popen(a, **k):  # noqa: ANN001, ANN202
            proc = _OkProc(a[-1], release)
            proc.stdin = _OrderPipe([], "stdin", fail_first_close=fail)
            return proc
        return popen

    with pytest.raises(ExportError) as ei:
        _run(stems_dir, dest, FORMAT_MP3, popen=make(True))
    assert ei.value.code == CODE_ENCODER_FAILED
    assert dest.read_bytes() == b"OLD" and _entries(tmp_path) == [dest.name, "stems"]
    assert _run(stems_dir, dest, FORMAT_MP3, popen=make(False)).path == dest
    assert dest.read_bytes() == b"mp3-ish bytes"


def test_mp3_is_not_placed_when_the_cleanup_did_not_finish_even_if_the_exit_code_is_zero(stems, tmp_path):
    """D1 指摘 4。終了コード 0 でも、後始末（読み手を待つ）が期限に達したら、名前を替えず失敗にする（保存先は変わらない・書きかけは残らない）。
    後始末が済む子なら、同じ道で置き換わる（対）。"""
    stems_dir, _ = stems
    release = threading.Event()
    dest = tmp_path / "keep_z.mp3"
    dest.write_bytes(b"OLD")
    cfg = ms.export_cfg(ffmpeg_stop_wait_sec=0.05)
    try:
        with pytest.raises(ExportError) as ei:
            _run(stems_dir, dest, FORMAT_MP3, config=cfg, popen=lambda a, **k: _OkProc(a[-1], release))
        assert ei.value.code == CODE_ENCODER_FAILED
        assert dest.read_bytes() == b"OLD" and _entries(tmp_path) == [dest.name, "stems"]
        release.set()   # 読み手が終わる子（対）
        assert _run(stems_dir, dest, FORMAT_MP3, config=cfg, popen=lambda a, **k: _OkProc(a[-1], release)).path == dest
        assert dest.read_bytes() == b"mp3-ish bytes"
    finally:
        release.set()


# ---------------------------------------------------------------- P2-4 B1: 区間だけの書き出し（range / span）
def _file_rate() -> int:
    return config.load()["audio"]["sample_rate"]


def _min_frames() -> int:
    import math
    return math.ceil(config.load()["web"]["section_min_sec"] * _file_rate())


def _total_frames() -> int:
    return int(round(support.tcfg()["export_signal_sec"] * _file_rate()))


MIXES = {
    "default": lambda: ms.spec(),
    "changed": lambda: ms.spec({"vocals": 0.3, "drums": 0.8, "bass": 0.55}, {"other": True}, master=1.4),
}


def _span_placements() -> dict:
    """b-1 の 4 つの置き方（区切り 20000 を基準にする）。"""
    mn, total = _min_frames(), _total_frames()
    return {
        "across_block_boundary": (19000, 19000 + mn + 5000),
        "from_the_head": (0, mn + 7),
        "to_the_end": (total - mn - 3, total),
        "shorter_than_a_block": (30000, 30000 + mn),   # block を 50000 にして、範囲が区切りより短くなるようにする（下の block）
    }


@pytest.mark.parametrize("mix_name", sorted(MIXES))
@pytest.mark.parametrize("place", sorted(_span_placements()))
def test_range_wav_is_the_same_samples_as_the_matching_part_of_the_whole_export(tmp_path, place, mix_name):
    """b-1。区間だけの WAV は、同じ混ぜ方の全部の書き出しの A〜B と 1 サンプルも違わず、長さは B − A。
    置き方 4 つ（区切りをまたぐ・区切りより短い・頭から・終わりまで）× 混ぜ方 2 つ（既定・割合/ミュート/全体を替えた）。"""
    stems_dir = tmp_path / "stems"
    ms.make_stems(stems_dir)
    a, b = _span_placements()[place]
    block = 50000 if place == "shorter_than_a_block" else 20000
    cfg = ms.export_cfg(block_frames=block)
    spec = MIXES[mix_name]()
    full = _run(stems_dir, tmp_path / "full.wav", FORMAT_WAV, spec, config=cfg)
    out = _run(stems_dir, tmp_path / "part.wav", FORMAT_WAV, spec, config=cfg,
               span=mixdown.RangeSpec(a, b, _file_rate()))
    whole, part = ms.read_wav(tmp_path / "full.wav"), ms.read_wav(tmp_path / "part.wav")
    assert whole.shape[0] == full.frames == _total_frames()
    assert out.frames == b - a == part.shape[0]
    assert np.array_equal(part, whole[a:b])
    assert out.rate == _file_rate()


def test_range_progress_and_clipping_count_only_the_range(tmp_path):
    """進み（done, total）は範囲の中だけ（total = B − A）。切り落としの数・最大の高さ・知らせも範囲の中だけで数える
    （範囲の外にだけ大きな音が在っても、知らせない。中に在れば知らせる）。"""
    stems_dir = tmp_path / "stems"
    arrays = ms.make_stems(stems_dir)
    a, b = 30000, 30000 + _min_frames() + 1000
    arrays["bass"][5] = 8.0        # 範囲の外（前）
    arrays["bass"][b + 10] = 8.0   # 範囲の外（後）
    stemset.save_stems(stems_dir, arrays)
    cfg = ms.export_cfg()
    seen = []
    out = _run(stems_dir, tmp_path / "o1.wav", FORMAT_WAV, config=cfg, span=mixdown.RangeSpec(a, b, _file_rate()),
               on_progress=lambda d, n: seen.append((d, n)))
    assert out.clipped is False and out.clipped_samples == 0 and out.peak <= 4 * support.tcfg()["export_stem_peak"] + 1e-6
    assert seen[-1] == (b - a, b - a) and all(n == b - a for _, n in seen) and len(seen) > 1
    arrays["bass"][a + 100] = 8.0  # 範囲の中
    stemset.save_stems(stems_dir, arrays)
    out2 = _run(stems_dir, tmp_path / "o2.wav", FORMAT_WAV, config=cfg, span=mixdown.RangeSpec(a, b, _file_rate()))
    assert out2.clipped is True and out2.clipped_samples >= 1 and out2.peak > 4.0


# B1-5 の決まり: 範囲を数えたサンプルレートがファイルと違う時は、直さずに断る。
# 前は、両端を丸めてファイルのレートへ直していた。丸めた後の値だけを検査するので、曲の外にはみ出した範囲・短すぎる範囲が、丸めで通った。
# 画面は、いつもファイルのレートで数える（ミキサーを、曲のレートで作る）ので、違うレートの範囲が届く事は無い。断る方が、検査が 1 つで済む。


def _bad_range_cases() -> dict:
    mn, total, fr = _min_frames(), _total_frames(), _file_rate()
    return {
        "negative_start": (-1, mn + 10, fr),
        "end_beyond_the_song": (total - mn, total + 1, fr),
        "end_equals_start": (1000, 1000, fr),
        "end_before_start": (50000, 1000, fr),
        "shorter_than_min_by_one": (1000, 1000 + mn - 1, fr),
        # サンプルレートがファイルと違う範囲は、時間としては曲の中・最小の長さ以上でも、断る
        "rate_double_but_valid_as_time": (20000 * 2, (20000 + mn + 321) * 2, fr * 2),
        "rate_half_but_valid_as_time": (20000 // 2, (20000 + 2 * mn) // 2, fr // 2),
        "rate_off_by_one": (20000, 20000 + mn + 321, fr + 1),
        # 前の作りで、丸めで通っていた形（例の型）: 曲の外にはみ出す・短すぎる
        "rate_double_end_just_beyond": (0, total * 2 + 1, fr * 2),
        "rate_double_just_too_short": (0, mn * 2 - 1, fr * 2),
    }


@pytest.mark.parametrize("fmt", [FORMAT_WAV, FORMAT_MP3])
@pytest.mark.parametrize("case", sorted(_bad_range_cases()))
def test_bad_range_is_refused_without_creating_any_file(tmp_path, case, fmt):
    """b-4。始め < 0・終わりが曲の外・終わり ≤ 始め・最小の長さより 1 フレーム短い、の全部で、ファイルも書きかけも作らず、
    ffmpeg も起こさず、理由の符号は bad_range の 1 つ。"""
    stems_dir = tmp_path / "stems"
    ms.make_stems(stems_dir)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    rec = ms.RecordingPopen()
    a, b, rate = _bad_range_cases()[case]
    with pytest.raises(ExportError) as ei:
        _run(stems_dir, out_dir / f"x.{fmt}", fmt, span=mixdown.RangeSpec(a, b, rate), popen=rec)
    assert ei.value.code == mixdown.CODE_BAD_RANGE and ei.value.message
    assert _entries(out_dir) == [] and rec.args is None and ms.ffmpeg_children() == []


def test_range_exactly_the_min_length_and_the_whole_song_are_accepted(tmp_path):
    """境目の対。長さがちょうど最小の長さ・曲の全部（0〜total）は受ける。"""
    stems_dir = tmp_path / "stems"
    ms.make_stems(stems_dir)
    fr = _file_rate()
    assert _run(stems_dir, tmp_path / "a.wav", FORMAT_WAV, span=mixdown.RangeSpec(7, 7 + _min_frames(), fr)).frames == _min_frames()
    assert _run(stems_dir, tmp_path / "b.wav", FORMAT_WAV,
                span=mixdown.RangeSpec(0, _total_frames(), fr)).frames == _total_frames()


def test_range_with_a_bad_min_length_setting_is_bad_config_without_files(tmp_path):
    """最小の長さの設定が数でない・0 以下なら、黙って別の範囲にせず bad_config（ファイルも作らない）。範囲なしの書き出しは設定を見ない。"""
    stems_dir = tmp_path / "stems"
    ms.make_stems(stems_dir)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    for bad in (0, -1, "0.5", True, float("nan")):
        cfg = ms.export_cfg()
        cfg["web"]["section_min_sec"] = bad
        with pytest.raises(ExportError) as ei:
            _run(stems_dir, out_dir / "x.wav", FORMAT_WAV, config=cfg, span=mixdown.RangeSpec(0, 40000, _file_rate()))
        assert ei.value.code == CODE_BAD_CONFIG and _entries(out_dir) == [], bad
    cfg = ms.export_cfg()
    cfg["web"]["section_min_sec"] = 0
    assert _run(stems_dir, out_dir / "y.wav", FORMAT_WAV, config=cfg).frames == _total_frames()


@pytest.mark.parametrize("bad", [
    None, [], 5, {}, {"start": 0, "end": 10}, {"start": 0, "end": 10, "rate": 44100, "x": 1},
    {"start": 0.0, "end": 10, "rate": 44100}, {"start": 0, "end": "10", "rate": 44100}, {"start": True, "end": 10, "rate": 44100},
    {"start": 0, "end": False, "rate": 44100}, {"start": 0, "end": 10, "rate": True}, {"start": 0, "end": 10, "rate": 0},
    {"start": 0, "end": 10, "rate": -44100}, {"start": 0, "end": 10, "rate": None}, {"start": 0, "end": float("nan"), "rate": 44100},
])
def test_parse_range_refuses_a_malformed_shape(bad):
    """b-4（形）。項目が足りない・多い・整数でない・真偽値・rate ≤ 0 は、MixError で断る。"""
    with pytest.raises(MixError):
        mixdown.parse_range(bad)


def test_parse_range_accepts_the_exact_shape():
    assert mixdown.parse_range({"start": 0, "end": 22050, "rate": 44100}) == mixdown.RangeSpec(0, 22050, 44100)


@pytest.mark.parametrize("name, frames", [("min", None), ("mid", 66150)])
def test_range_mp3_length_matches_the_range_within_the_existing_tolerance(tmp_path, name, frames):
    """b-2。区間だけの MP3 を読み直した長さが (B − A) / rate と既存の許容（fmt_mp3_length_tolerance_sec）以内。
    最小の長さ（0.5 秒）と中くらい（1.5 秒）の 2 本。MP3 の読み直しは既存の MP3 の試験と同じ（decode_audio）。"""
    stems_dir = tmp_path / "stems"
    ms.make_tone_stems(stems_dir)
    n = _min_frames() if frames is None else frames
    a = 12345
    dest = tmp_path / f"r_{name}.mp3"
    out = _run(stems_dir, dest, FORMAT_MP3, ms.spec({"vocals": 0.0}), span=mixdown.RangeSpec(a, a + n, _file_rate()))
    ffmpeg = shutil.which(config.load()["decode"]["ffmpeg"])
    r = decode._run_ffmpeg(decode.build_args(ffmpeg, dest), config.load()["decode"]["timeout_sec"])   # decode_audio は短すぎる曲を断るので、長さだけを直に測る
    assert r.returncode == 0
    got = len(r.stdout) // (4 * config.load()["audio"]["channels"])
    assert out.frames == n
    assert abs(got - n) / _file_rate() <= support.tcfg()["fmt_mp3_length_tolerance_sec"], (got, n)
    assert _entries(tmp_path) == [dest.name, "stems"] and ms.ffmpeg_children() == []


def test_range_mp3_encoder_receives_exactly_the_range_pcm(tmp_path):
    """MP3 の ffmpeg の標準入力へ流す PCM は、全部を書き出した時の A〜B の部分そのもの（偽物の ffmpeg が受けた物をそのまま書く）。"""
    stems_dir = tmp_path / "stems"
    ms.make_stems(stems_dir)
    echo = "import sys; open(sys.argv[1], 'wb').write(sys.stdin.buffer.read())"
    a, n = 15000, _min_frames() + 99
    full = tmp_path / "full.mp3"
    _run(stems_dir, full, FORMAT_MP3, popen=ms.fake_popen(echo))
    part = tmp_path / "part.mp3"
    _run(stems_dir, part, FORMAT_MP3, popen=ms.fake_popen(echo), span=mixdown.RangeSpec(a, a + n, _file_rate()))
    ch = config.load()["audio"]["channels"]
    whole = np.frombuffer(full.read_bytes(), dtype="<f4").reshape(-1, ch)
    got = np.frombuffer(part.read_bytes(), dtype="<f4").reshape(-1, ch)
    assert got.shape[0] == n and np.array_equal(got, whole[a:a + n])
