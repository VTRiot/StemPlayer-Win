"""画面の側の状態と通信の決まり app/web/ui_core.js の試験（M3-B3a）。窓も画面も出さない。

- test_web_core_suite: node の組み込みの試験の道具で tests/web_js/test_core.cjs を回す（時計・配信口・音の部品は模型）
- 部品の持つ決まった値が、config/default.toml の [web]・stemcore と食い違っていないこと
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest

import node_guard
import support
from jobs_support import kit  # noqa: F401  (kit は試験の道具)
from stemcore import config, i18n, stemset

REPO = Path(__file__).resolve().parent.parent
JS_DIR = Path(__file__).resolve().parent / "web_js"
NODE = shutil.which("node")


def _core_cfg() -> dict:
    w = config.load()["web"]
    return {k: w[k] for k in ("state_timeout_sec", "state_fail_limit", "post_timeout_sec", "poll_interval_sec",
                              "gain_curve_power")}


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node が無い。ui_core.js の窓なしの試験は未実施（M3-B4 の実機の確認が代わりに見る）")
    return NODE


def run_core_suite(node_exe: str, extra_env: dict | None = None):
    # 芯の試験へ渡す辞書（鍵 → 文）。実機では index.html に埋まった物。ここでは、いま使っている言語の辞書の全部を JSON に書いて渡す
    with tempfile.TemporaryDirectory() as d:
        catalog_file = Path(d) / "catalog.json"
        catalog_file.write_text(json.dumps(i18n.catalog(), ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()), STEMPLAYER_CATALOG_JSON=str(catalog_file),
                   **(extra_env or {}))
        return node_guard.run_node(
            [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / "test_core.cjs")],
            capture_output=True, text=True, encoding="utf-8", env=env,
            timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
        )


def test_web_core_suite(node_exe):
    """ui_core.js の窓なしの試験を node で回す。1 つでも落ちたら、node の出力を付けて落とす。"""
    proc = run_core_suite(node_exe)
    print(proc.stdout[-3000:])
    assert proc.returncode == 0, f"test_core.cjs が落ちた:\n{proc.stdout[-6000:]}\n{proc.stderr[-2000:]}"
    m = re.search(r"ℹ fail (\d+)", proc.stdout)
    assert m is not None and m.group(1) == "0", "node の試験の要約が読めない・失敗が 0 でない"
    pm = re.search(r"ℹ pass (\d+)", proc.stdout)
    assert pm is not None and int(pm.group(1)) > 0, "通った試験が 0 件（何も回っていない）"
    sk = re.search(r"ℹ skipped (\d+)", proc.stdout)
    assert sk is None or sk.group(1) == "0", "node の試験に飛ばした物がある"


def _printed(node_exe) -> dict:
    out = node_guard.run_node([node_exe, str(JS_DIR / "print_core_defaults.cjs")], capture_output=True, text=True,
                         encoding="utf-8", timeout=support.tcfg()["web_node_timeout_sec"], check=True)
    return json.loads(out.stdout)


def test_web_core_defaults_match_config(node_exe):
    """ui_core.js の既定（時間切れ・回数・間隔）が config/default.toml の [web] と同じ（JS は toml を読めない）。"""
    d = _printed(node_exe)["defaults"]
    c = _core_cfg()
    assert d["stateTimeoutSec"] == c["state_timeout_sec"]
    assert d["stateFailLimit"] == c["state_fail_limit"]
    assert d["postTimeoutSec"] == c["post_timeout_sec"]
    assert d["pollIntervalSec"] == c["poll_interval_sec"]
    assert d["gainCurvePower"] == c["gain_curve_power"]


def test_web_core_parts_match_stemset(node_exe):
    """ui_core.js のパートの名前と並びが、結果のフォルダの STEM_NAMES と同じ。"""
    assert tuple(_printed(node_exe)["parts"]) == stemset.STEM_NAMES


def _import_or_skip(name: str):
    """Python の側の約束（別の段が作る）がまだ無ければ、理由つきで飛ばす（無いまま通ったことにしない）。"""
    import importlib

    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as e:
        if e.name != name:
            raise
        pytest.skip(f"{name} がまだ無い（別の段の物）。突き合わせは未実施")


def test_web_core_export_names_match_python(node_exe):
    """書き出しの形式・機能名・閉じている理由の名前が、Python の側（stemcore/mixdown.py・app/features.py）と同じ。"""
    out = node_guard.run_node([node_exe, str(JS_DIR / "print_export_contract.cjs")], capture_output=True, text=True,
                         encoding="utf-8", timeout=support.tcfg()["web_node_timeout_sec"], check=True)
    js = json.loads(out.stdout)
    mixdown = _import_or_skip("stemcore.mixdown")
    assert tuple(js["formats"]) == tuple(mixdown.FORMATS)
    features = _import_or_skip("app.features")   # B2a の物。無ければ、ここから先だけ未実施
    assert js["feature"] == features.EXPORT
    assert js["reasonLocked"] == features.REASON_LOCKED
    exporter = _import_or_skip("app.exporter")
    assert js["reasonDialogCancelled"] == exporter.REASON_DIALOG_CANCELLED


def _sent_export_start(node_exe: str, rate: int, select: str) -> list:
    """画面の芯が、区間（A=1 秒・B=2 秒）の曲で、書き出しを始める時に実際に送る本文（export_start の POST の全部）。"""
    with tempfile.TemporaryDirectory() as d:
        catalog_file = Path(d) / "catalog.json"
        catalog_file.write_text(json.dumps(i18n.catalog(), ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()), STEMPLAYER_CATALOG_JSON=str(catalog_file))
        out = node_guard.run_node([node_exe, str(JS_DIR / "print_export_range.cjs"), str(rate), select], capture_output=True,
                                  text=True, encoding="utf-8", env=env, timeout=support.tcfg()["web_node_timeout_sec"], check=True)
    return json.loads(out.stdout)


@pytest.mark.parametrize("rate", [44100, 48000])
def test_web_core_sent_range_is_accepted_by_the_python_side(node_exe, rate):
    """画面が送る range を、Python の側の検査（mixdown.parse_range）が受ける。選びが切なら range を送らない（今の形）。"""
    from stemcore import mixdown

    (body,) = _sent_export_start(node_exe, rate, "on")
    assert set(body) == {"job", "format", "mix", "range"}
    spec = mixdown.parse_range(body["range"])
    assert (spec.start, spec.end, spec.rate) == (rate, 2 * rate, rate)
    assert mixdown.parse_mix(body["mix"]) is not None           # 混ぜ方の形は今のまま
    (off,) = _sent_export_start(node_exe, rate, "off")
    assert set(off) == {"job", "format", "mix"}
    assert off["mix"] == body["mix"]


def test_web_core_reads_the_parents_real_last_pick(node_exe, kit, tmp_path):  # noqa: F811
    """親（ExportManager）が本当に返す `export`（last_pick を含む）を、画面の芯の normalize に通す。形が悪い物として捨てられず、
    last_pick が名前どおり（n・job・accepted・reason）に読める（job は D2 の芯が足すまで落ちうる）。選ばれた・やめた・断られた・別の曲（null）の各場合。"""
    from test_exporter import JOB, Ready, make  # tests/ は pytest の rootdir から import できる

    r = Ready(kit, tmp_path)
    picks = iter([str(r.dest_dir / "a.wav"), None, str(r.m.stems_root / "x.wav")])
    em = make(r, saver=lambda name, fmt, start_dir: next(picks))

    def through() -> dict:
        reply = {"state": "R", "job": JOB, "export": em.snapshot()}
        out = node_guard.run_node([node_exe, str(JS_DIR / "print_export_normalized.cjs")], input=json.dumps(reply), capture_output=True,
                             text=True, encoding="utf-8", timeout=support.tcfg()["web_node_timeout_sec"], check=True)
        return json.loads(out.stdout)

    first = through()
    assert first["export"] is not None and first["export"]["lastPick"] is None      # まだ 1 回も無い
    steps = [((True, None), 1), ((False, "dialog_cancelled"), 2), ((False, "dest_in_managed_dir"), 3)]
    for want, n in steps:
        assert em.pick(JOB, "wav") == want
        lp = through()["export"]["lastPick"]
        assert lp == {"n": n, "job": JOB, "accepted": want[0], "reason": want[1]}   # 段の間の約束: last_pick = {n, job, accepted, reason}
    em.release(JOB)
    after = through()
    assert after["export"] is not None and after["export"]["lastPick"] is None      # 別の曲: null（形の悪い物ではない）


def test_web_core_export_has_no_new_text_keys():
    """芯は書き出しの文を持たない（辞書の鍵は B3b が足す）。芯が引く鍵は、既存の KEYS・LOAD_KEYS だけ。"""
    text = (REPO / "app" / "web" / "ui_core.js").read_text(encoding="utf-8")
    code = "\n".join(line.split("//")[0] for line in text.splitlines())
    assert not re.search(r"['\"]export\.[a-z_]+['\"]", code), "芯が書き出しの辞書の鍵を直に引いている"


def test_web_core_is_dom_free():
    """ui_core.js は画面の見た目に触らない（document・window・DOM の部品を使わない）。次の担当が見た目をつなぐ。"""
    text = (REPO / "app" / "web" / "ui_core.js").read_text(encoding="utf-8")
    code = "\n".join(line.split("//")[0] for line in text.splitlines())
    for word in ("document", "window", "querySelector", "getElementById", "innerHTML", "addEventListener(\"click"):
        assert word not in code, f"{word} を使っている"
