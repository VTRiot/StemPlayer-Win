"""分離・保存・検査・通知・入口の試験（計画 §4-1 の Y2・Y4・Y5・Y6 の行のうち stemcore で確かめられる物）。

重い試験（本物のモデルを回す）: e2e を使う物と test_progress_standin_same_result。
本物のモデルを回さない物: test_saved_wav_tamper_fails・test_cli_checks_after_write・
test_cli_missing_weights・test_cli_unexpected_failure_is_reported。
"""
import io
import json
import os

import numpy as np
import pytest
import soundfile as sf

import support
from stemcore import cli, config, decode, errors, separate, stemset
from stemcore.progress import STAGE_COMPUTE, STAGE_DONE, STAGE_FAILED, STAGE_PREPARE, STAGE_READY, STAGE_WRITE

TOL = config.load()["check"]["tolerance"]


def read_stems(out):
    data = {}
    for name in stemset.STEM_NAMES:
        a, rate = sf.read(stemset.stem_path(out, name), dtype="float32", always_2d=True)
        assert rate == config.load()["audio"]["sample_rate"]
        data[name] = a
    return data


def run_inproc(args):
    """入口を同じプロセスで回す（stdin・stdout は差し替え）。モデルの差し替えを入れたいときに使う。"""
    out = io.StringIO()
    rc = cli.main(args, io.StringIO(support.GO_LINE + "\n"), out)
    return rc, [json.loads(x) for x in out.getvalue().splitlines()]


def install_fake_model(monkeypatch):
    """本物のモデルの代わり（モデルの出力を、元の何割かで作る）。保存・検査・通知の配線だけを見る試験用。"""
    monkeypatch.setattr(separate, "load_model", lambda: object())

    def fake_compute(model, samples, notify=None):
        if notify:
            notify(0, 1)
            notify(1, 1)
        # 4 本の割合は試験の入力（足すと 1.0 になる。「その他」は作り直されるので、割合は結果に効かない）
        return {"vocals": (samples * 0.3).astype(np.float32), "drums": (samples * 0.2).astype(np.float32),
                "bass": (samples * 0.1).astype(np.float32), "other": (samples * 0.4).astype(np.float32)}

    monkeypatch.setattr(separate, "compute_stems", fake_compute)


# --- Y4 ---

def test_resum_within_tolerance(e2e, cut30):
    """切り出しを分離して保存し、読み直した 4 本の和と元の差が 0.000001 以内・長さが同じ。
    製品の検査の関数は使わず、ここで読み直して足す（独立の確かめ）。"""
    assert e2e.res.returncode == 0, e2e.res.raw_lines[-3:]
    mix = decode.decode_mp3(cut30).samples
    st = read_stems(e2e.out)
    for name, a in st.items():
        assert a.shape == mix.shape, name
        assert a.dtype == np.float32
    resum = ((st["vocals"] + st["drums"]) + st["bass"]) + st["other"]
    assert float(np.abs(resum - mix).max()) <= TOL


def test_saved_wav_tamper_fails(cut30, tmp_path):
    """4 本を保存した後、1 本の 1 サンプルをずらして書き戻す（大きさは同じ）。読み直しの検査が失敗になる。"""
    mix = decode.decode_mp3(cut30).samples
    stems = {"vocals": (mix * 0.3).astype(np.float32), "drums": (mix * 0.2).astype(np.float32),
             "bass": (mix * 0.1).astype(np.float32)}
    stems["other"] = separate.rebuild_other(mix, stems)
    stemset.save_stems(tmp_path, stems)
    assert stemset.verify_saved(tmp_path, mix) <= TOL  # 対照: 触っていなければ合格

    path = stemset.stem_path(tmp_path, "vocals")
    size_before = path.stat().st_size
    a, rate = sf.read(path, dtype="float32", always_2d=True)
    a[a.shape[0] // 2, 0] += config.load()["tests"]["tamper_amount"]
    sf.write(path, a, rate, subtype=stemset.WAV_SUBTYPE)
    assert path.stat().st_size == size_before
    with pytest.raises(errors.StemError) as e:
        stemset.verify_saved(tmp_path, mix)
    assert e.value.code == errors.CHECK_FAILED
    assert errors.MSG_CHECK_FAILED in e.value.message


def test_saved_wav_wrong_length_or_nonfinite_fails(cut30, tmp_path):
    """長さが違う・有限でない値・読めない、のそれぞれも失敗になる（保存した物を信用しない）。"""
    mix = decode.decode_mp3(cut30).samples
    stems = {"vocals": (mix * 0.3).astype(np.float32), "drums": (mix * 0.2).astype(np.float32),
             "bass": (mix * 0.1).astype(np.float32)}
    stems["other"] = separate.rebuild_other(mix, stems)
    rate = config.load()["audio"]["sample_rate"]

    stemset.save_stems(tmp_path, stems)
    sf.write(stemset.stem_path(tmp_path, "drums"), stems["drums"][:-1], rate, subtype=stemset.WAV_SUBTYPE)
    with pytest.raises(errors.StemError, match="長さ"):
        stemset.verify_saved(tmp_path, mix)

    stemset.save_stems(tmp_path, stems)
    bad = stems["bass"].copy()
    bad[0, 0] = np.nan
    sf.write(stemset.stem_path(tmp_path, "bass"), bad, rate, subtype=stemset.WAV_SUBTYPE)
    with pytest.raises(errors.StemError, match="有限でない"):
        stemset.verify_saved(tmp_path, mix)

    stemset.save_stems(tmp_path, stems)
    stemset.stem_path(tmp_path, "other").write_bytes(b"not a wav")
    with pytest.raises(errors.StemError, match="読み直せません"):
        stemset.verify_saved(tmp_path, mix)


def test_cli_checks_after_write(cut30, tmp_path, monkeypatch):
    """保存の関数を「保存してから 1 サンプルをずらす」物に差し替えると、終了コード 1・「元の曲と合いませんでした」・
    meta.json が無い（検査が保存の後に走っていること）。対照: ずらさない保存なら成功して meta.json が出来る。"""
    install_fake_model(monkeypatch)
    real_save = stemset.save_stems

    out_ok = tmp_path / "ok"
    rc, notices = run_inproc(["separate", "--in", str(cut30), "--out", str(out_ok), "--job", "1"])
    assert rc == 0 and notices[-1]["stage"] == STAGE_DONE
    assert (out_ok / stemset.META_NAME).is_file()

    def save_then_tamper(out_dir, stems):
        real_save(out_dir, stems)
        path = stemset.stem_path(out_dir, "vocals")
        a, rate = sf.read(path, dtype="float32", always_2d=True)
        a[a.shape[0] // 2, 0] += config.load()["tests"]["tamper_amount"]
        sf.write(path, a, rate, subtype=stemset.WAV_SUBTYPE)

    monkeypatch.setattr(stemset, "save_stems", save_then_tamper)
    out_bad = tmp_path / "bad"
    rc, notices = run_inproc(["separate", "--in", str(cut30), "--out", str(out_bad), "--job", "2"])
    assert rc == 1
    last = notices[-1]
    assert last["stage"] == STAGE_FAILED and last["code"] == errors.CHECK_FAILED
    assert errors.MSG_CHECK_FAILED in last["message"]
    assert not (out_bad / stemset.META_NAME).exists()


def test_cli_stale_meta_is_removed_on_failure(cut30, tmp_path, monkeypatch):
    """前の結果の meta.json が残っていても、今回が失敗なら meta.json は無い（失敗を成功に見せない）。"""
    install_fake_model(monkeypatch)
    out = tmp_path / "out"
    rc, _ = run_inproc(["separate", "--in", str(cut30), "--out", str(out), "--job", "1"])
    assert rc == 0 and (out / stemset.META_NAME).is_file()

    real_save = stemset.save_stems

    def broken_save(out_dir, stems):
        real_save(out_dir, stems)
        stemset.stem_path(out_dir, "bass").write_bytes(b"x")

    monkeypatch.setattr(stemset, "save_stems", broken_save)
    rc, notices = run_inproc(["separate", "--in", str(cut30), "--out", str(out), "--job", "2"])
    assert rc == 1 and notices[-1]["stage"] == STAGE_FAILED
    assert not (out / stemset.META_NAME).exists()


# --- Y5 ---

def test_progress_standin_same_result(cut30):
    """同じ切り出しで、代役あり・なしの結果が完全に同じ。代役は抜けた後に元へ戻る。"""
    import demucs.apply as demucs_apply

    original_tqdm = demucs_apply.tqdm
    mix = decode.decode_mp3(cut30).samples
    model = separate.load_model()
    plain = separate.compute_stems(model, mix, notify=None)
    events = []
    with_standin = separate.compute_stems(model, mix, notify=lambda done, total: events.append((done, total)))
    assert demucs_apply.tqdm is original_tqdm
    assert set(plain) == set(with_standin)
    for name in plain:
        assert np.array_equal(plain[name], with_standin[name]), name
    total = events[0][1]
    assert total >= 2
    assert [d for d, _ in events] == list(range(total + 1))  # 0/N から N/N まで 1 ずつ
    assert {t for _, t in events} == {total}


# --- Y2・Y5 ---

def test_cli_end_to_end_cut(e2e, cut30):
    r = e2e.res
    assert r.returncode == 0, r.raw_lines[-3:]
    assert len(r.raw_lines) == len(r.notices)  # 標準出力は通知の行だけ（ほかの出力が混ざらない）
    stages = [n["stage"] for n in r.notices]
    n_compute = stages.count(STAGE_COMPUTE)
    assert stages == [STAGE_READY, STAGE_PREPARE] + [STAGE_COMPUTE] * n_compute + [STAGE_WRITE, STAGE_DONE]
    assert n_compute >= 2
    assert [n["seq"] for n in r.notices] == list(range(1, len(r.notices) + 1))  # 1 から 1 ずつ
    assert {n["job"] for n in r.notices} == {e2e.job}
    comp = [n for n in r.notices if n["stage"] == STAGE_COMPUTE]
    total = comp[0]["total"]
    assert [n["done"] for n in comp] == list(range(total + 1))
    assert {n["total"] for n in comp} == {total}
    assert r.notices[-1]["net_attempts"] == 0  # 接続を止めたまま分離が通った

    meta = json.loads((e2e.out / stemset.META_NAME).read_text(encoding="utf-8"))
    assert meta["job"] == e2e.job
    assert set(meta) == {"job", "source", "model", "samples", "check", "skipped"}
    assert set(meta["source"]) == {"path", "size", "mtime", "sha256"}
    assert meta["source"]["size"] == cut30.stat().st_size
    assert meta["source"]["sha256"] == stemset.file_sha256(cut30)
    assert meta["model"]["name"] == config.load()["separate"]["model"]
    assert meta["model"]["version"]
    assert meta["samples"] == decode.decode_mp3(cut30).samples.shape[0]
    assert meta["check"]["max_abs_diff"] <= meta["check"]["tolerance"] == TOL
    assert isinstance(meta["skipped"], int)
    for name in stemset.STEM_NAMES:
        info = sf.info(stemset.stem_path(e2e.out, name))
        assert info.subtype == stemset.WAV_SUBTYPE  # float32
        assert info.frames == meta["samples"]
    assert not list(e2e.out.glob("*.tmp"))


def test_cli_missing_weights(cut30, tmp_path):
    """重みの置き場を空のフォルダに向けると、終了コード 1・「モデルのデータがありません」・
    接続の試みが 1 以上で、どれも止められている・meta.json が無い。"""
    empty_home = tmp_path / "empty_torch_home"
    empty_home.mkdir()
    env = dict(os.environ, TORCH_HOME=str(empty_home))
    out = tmp_path / "out"
    r = support.run_cli(["separate", "--in", str(cut30), "--out", str(out), "--job", "3"], env=env)
    assert r.returncode == 1, r.raw_lines[-3:]
    last = r.notices[-1]
    assert last["stage"] == STAGE_FAILED
    assert last["code"] == errors.NO_WEIGHTS
    # 子は別のプロセスで、文は設定どおりの言語（`[i18n] language`）で作る。試験の側（日本語に固定）の定数とは比べず、
    # 設定どおりの言語の辞書から引いた文と比べる（既定の言語を英語にした後の全体の試験で、ここだけ落ちた。2026-12-20）
    from stemcore import i18n
    i18n.use()
    assert last["message"] == i18n.t("error.no_weights")
    assert last["net_attempts"] >= 1
    assert last["net_targets"]  # 止めた接続先が記録されている
    assert not (out / stemset.META_NAME).exists()
    assert not list(empty_home.rglob("*.th"))  # 何も取得できていない（接続は成立していない）


def test_cli_unexpected_failure_is_reported(cut30, tmp_path, monkeypatch):
    """予期しない失敗は、「分離の途中で失敗しました」＋例外の最後の 1 行＋記録のファイルの場所。"""
    install_fake_model(monkeypatch)

    def boom(model, samples, notify=None):
        raise RuntimeError("メモリが足りません（試験の代役）")

    monkeypatch.setattr(separate, "compute_stems", boom)
    # 記録は書く根（config.DATA_ROOT）の下に書かれる。本物の _work/logs/ に試験の行を残さないよう、試験専用の根へ向ける（H24・M7-exe の条件 21）。
    # 残る危険（直さない）: 製品の記録の関数が DATA_ROOT でなく REPO_ROOT を使う形に戻った版では、この試験は本物の _work/logs/separate_job4.log に書いてから失敗する
    monkeypatch.setattr(config, "DATA_ROOT", tmp_path / "data")
    rc, notices = run_inproc(["separate", "--in", str(cut30), "--out", str(tmp_path / "o"), "--job", "4"])
    assert rc == 1
    last = notices[-1]
    assert last["code"] == errors.UNEXPECTED
    assert errors.MSG_UNEXPECTED in last["message"] and "メモリが足りません" in last["message"]
    log = config.DATA_ROOT / config.load()["separate"]["logs_dir"] / "separate_job4.log"
    assert log.is_file() and "RuntimeError" in log.read_text(encoding="utf-8")
    assert str(log) in last["message"]
