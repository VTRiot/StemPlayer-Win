"""分離: モデルを当てて 4 本を作り、保存して検査する（計画 §3-2 の手順 2〜7）。

重い部品（torch・demucs）は、関数の中で読み込む。入口が「用意できた」を出す前に読み込まないため。
"""
from __future__ import annotations

import random
from pathlib import Path

import numpy as np

from . import config, decode, errors, stemset
from .errors import StemError
from .i18n import t
from .netguard import MODEL_LOAD, NetGuard
from .progress import STAGE_COMPUTE, STAGE_PREPARE, STAGE_WRITE, Notifier

# 段の名前（接続の試みを、どの段で起きたかで数える）
STAGE_DECODE = "decode"
STAGE_SEPARATE = "separate"
STAGE_SAVE = "save"


def load_model():  # noqa: ANN201
    """htdemucs を読む。重みが無いと Demucs が取りに行こうとする（呼ぶ側が止めて、文に変える）。"""
    from demucs.pretrained import get_model

    model = get_model(config.load()["separate"]["model"])
    model.eval()
    return model


def compute_stems(model, samples: np.ndarray, notify=None) -> dict[str, np.ndarray]:  # noqa: ANN001
    """モデルを当てた 4 本（モデルの出力そのまま）を返す。各値は (サンプル数, チャンネル数) の float32。

    notify が与えられたら、Demucs の進み具合の棒を代役に替えて、(完了数, 全体) を知らせる。
    入力は平均と標準偏差で整えてから当て、出力を戻す（Demucs の正規の手順）。
    """
    import torch
    from demucs.apply import apply_model

    from .progress import patched_demucs_tqdm

    cfg = config.load()["separate"]
    torch.set_num_threads(cfg["threads"])
    wav = torch.from_numpy(samples.T.copy())  # (チャンネル, サンプル)
    ref = wav.mean(0)
    mean, std = ref.mean(), ref.std()
    normalized = (wav - mean) / std

    def run() -> torch.Tensor:
        random.seed(cfg["seed"])
        torch.manual_seed(cfg["seed"])
        with torch.no_grad():
            return apply_model(model, normalized[None], split=True, overlap=cfg["overlap"],
                               shifts=cfg["shifts"], progress=notify is not None, device=cfg["device"])[0]

    if notify is not None:
        with patched_demucs_tqdm(notify):
            est = run()
    else:
        est = run()
    est = est * std + mean
    return {name: est[i].numpy().T.copy() for i, name in enumerate(model.sources)}


def rebuild_other(mix: np.ndarray, stems: dict[str, np.ndarray]) -> np.ndarray:
    """「その他」を「元 −（（ボーカル＋ドラム）＋ベース）」で作り直す（float32）。モデルの「その他」は使わない。"""
    return (mix - ((stems["vocals"] + stems["drums"]) + stems["bass"])).astype(np.float32)


def run(src: Path | str, out_dir: Path | str, job: int, notifier: Notifier, guard: NetGuard) -> dict:
    """MP3・m4a・WAV の 1 曲を分離し、結果のフォルダを作る。失敗は StemError。成功なら meta（dict）を返す。"""
    cfg = config.load()
    notifier.emit(STAGE_PREPARE)
    with guard.stage(STAGE_DECODE):
        decoded = decode.decode_audio(src)
    mix = decoded.samples

    with guard.stage(MODEL_LOAD):
        try:
            model = load_model()
        except Exception as exc:
            if guard.attempts_in(MODEL_LOAD):  # 取りに行こうとして止められた＝重みが無い
                raise StemError(errors.NO_WEIGHTS, t("error.no_weights")) from exc
            raise

    with guard.stage(STAGE_SEPARATE):
        raw = compute_stems(model, mix, notify=lambda done, total: notifier.emit(STAGE_COMPUTE, done=done, total=total))
    stems = {name: raw[name] for name in ("vocals", "drums", "bass")}
    stems["other"] = rebuild_other(mix, stems)
    del raw

    notifier.emit(STAGE_WRITE)
    stemset.clear_meta(out_dir)
    with guard.stage(STAGE_SAVE):
        stemset.save_stems(out_dir, stems)
        diff = stemset.verify_saved(out_dir, mix)
        import demucs

        meta = {
            "job": job,
            "source": stemset.describe_source(src),
            "model": {"name": cfg["separate"]["model"], "version": demucs.__version__},
            "samples": int(mix.shape[0]),
            "check": {"max_abs_diff": diff, "tolerance": cfg["check"]["tolerance"]},
            "skipped": decoded.skipped,
        }
        stemset.write_meta(out_dir, meta)
    return meta
