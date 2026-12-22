"""Prepare a single playable WAV from an unseparated song."""

from pathlib import Path

import soundfile as sf

from stemcore import config, decode, stemset

ORIGINAL_NAME = "original.wav"
KIND_STEMS = "stems"
KIND_ORIGINAL = "original"


def prepare_original(song: str | Path, out_dir: str | Path, job: int) -> None:
    samples = decode.decode_audio(song).samples
    rate = config.load()["audio"]["sample_rate"]
    source = stemset.describe_source(song)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    meta_tmp = out / (stemset.META_NAME + ".tmp")
    if meta_tmp.exists() or meta_tmp.is_symlink():
        raise FileExistsError(meta_tmp)
    with (out / ORIGINAL_NAME).open("xb") as wav:
        sf.write(wav, samples, rate, format="WAV", subtype=stemset.WAV_SUBTYPE)
    stemset.write_meta(out, {
        "kind": KIND_ORIGINAL,
        "job": job,
        "samples": len(samples),
        "source": source,
    })
