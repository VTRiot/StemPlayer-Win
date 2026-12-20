"""書き出しの芯 stemcore/mixdown.py の試験の道具（P2-2 B1）。見せかけの 4 本・設定の差し替え・偽物の ffmpeg。"""
from __future__ import annotations

import copy
import subprocess
import sys
from pathlib import Path

import numpy as np
import psutil
import soundfile as sf

import support
from stemcore import config, stemset
from stemcore.mixdown import MixSpec

ALL = stemset.STEM_NAMES


def tcfg() -> dict:
    return support.tcfg()


def export_cfg(**export_overrides) -> dict:
    """設定の写し。[export] block_frames を試験用の小さい区切りにし、export_overrides でさらに替える。製品の設定は書き換えない。"""
    cfg = copy.deepcopy(config.load())
    cfg["export"]["block_frames"] = tcfg()["export_block_frames"]
    cfg["export"].update(export_overrides)
    return cfg


def make_stems(out_dir: Path, *, peak: float | None = None, seconds: float | None = None) -> dict:
    """見せかけの 4 本（float32・設定どおりの速さ・2ch）を out_dir に書き、名前 → 配列（float32）を返す。
    各本は ±peak の一様な雑音（和は 4 × peak 以下）。毎回同じ音（種は [tests] export_seed）。"""
    t = tcfg()
    pk = t["export_stem_peak"] if peak is None else peak
    rate = config.load()["audio"]["sample_rate"]
    frames = int(round((t["export_signal_sec"] if seconds is None else seconds) * rate))
    rng = np.random.default_rng(t["export_seed"])
    stems = {n: rng.uniform(-pk, pk, size=(frames, config.load()["audio"]["channels"])).astype("float32") for n in ALL}
    stemset.save_stems(out_dir, stems)
    return stems


TONE_HZ = {"vocals": 220.0, "drums": 330.0, "bass": 440.0, "other": 550.0}   # パートごとに違う高さ（どの音が混ざったか見分けるため）


def make_tone_stems(out_dir: Path) -> dict:
    """見せかけの 4 本の、音の高さが違う正弦波版（MP3 のような損失のある形でも、元との近さを見られる。雑音は損失で大きく外れる）。"""
    t = tcfg()
    rate = config.load()["audio"]["sample_rate"]
    frames = int(round(t["export_signal_sec"] * rate))
    x = np.arange(frames) / rate
    stems = {}
    for n in ALL:
        left = t["export_stem_peak"] * np.sin(2 * np.pi * TONE_HZ[n] * x)
        right = t["export_stem_peak"] * np.sin(2 * np.pi * TONE_HZ[n] * x + 1.0)   # 左右で位相を変える（入れ替わりを見分ける）
        stems[n] = np.stack([left, right], axis=1).astype("float32")
    stemset.save_stems(out_dir, stems)
    return stems


def spec(gains=None, muted=None, master: float = 1.0) -> MixSpec:
    """既定は全部 100%・ミュート無し。gains・muted は一部だけ渡してよい。"""
    g = {n: 1.0 for n in ALL}
    g.update(gains or {})
    m = {n: False for n in ALL}
    m.update(muted or {})
    return MixSpec(gains=g, muted=m, master=master)


def reference_mix(stems: dict, amps: dict, master_amp: float) -> np.ndarray:
    """期待の混ぜ（float64）: 全体の倍率 × Σ(倍率 × 4 本)。芯と同じ順（ボーカル・ドラム・ベース・その他）で足す。"""
    acc = None
    for n in ALL:
        part = stems[n].astype("float64") * amps[n]
        acc = part if acc is None else acc + part
    return acc * master_amp


def read_wav(path: Path) -> np.ndarray:
    """書き出した WAV を float64 で読む（16 bit の整数 ÷ 32768。丸めの無い読み戻し）。"""
    data, _ = sf.read(str(path), dtype="float64", always_2d=True)
    return data


def ffmpeg_children() -> list:
    """このプロセスの子孫の ffmpeg（残っていれば数える）。"""
    me = psutil.Process()
    return [p for p in me.children(recursive=True) if "ffmpeg" in p.name().lower()]


def python_children() -> list:
    me = psutil.Process()
    return [p for p in me.children(recursive=True) if p.pid != me.pid]


def fake_popen(script: str):
    """偽物の ffmpeg を起こす popen。実物の引数は捨て、python の短い台本を同じ口（標準入力・標準エラー・窓を出さない指定）で起こす。"""
    def _popen(args, **kw):  # noqa: ANN001, ANN003
        _popen.args = args
        _popen.kw = kw
        return subprocess.Popen([sys.executable, "-c", script, str(args[-1])], **kw)   # 台本の argv[1] = 実物の出力の置き場（書きかけ）
    _popen.args = None
    _popen.kw = None
    return _popen


class RecordingPopen:
    """実物の ffmpeg を起こしながら、渡された引数と指定を記録する popen。"""

    def __init__(self) -> None:
        self.args = None
        self.kw = None
        self.proc = None

    def __call__(self, args, **kw):  # noqa: ANN001, ANN003
        self.args, self.kw = args, kw
        self.proc = subprocess.Popen(args, **kw)
        return self.proc


class CancelFlag:
    """cancel の合図（is_set だけ持つ）。"""

    def __init__(self, set_: bool = False) -> None:
        self._set = set_

    def set(self) -> None:
        self._set = True

    def is_set(self) -> bool:
        return self._set
