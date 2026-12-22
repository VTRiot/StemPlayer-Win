"""画面（app/web/index.html・ui.js・style.css）の窓なしの試験（M3-B3b）。窓もブラウザも出さない。

- test_web_ui_suite: node の組み込みの試験の道具で tests/web_js/test_ui.cjs を回す（芯は本物・配信口と音の部品は模型）
- test_web_ui_has_no_core_logic: ui.js に通信・時間切れ・タイマーの決まりを書いていない（芯が持つ。2 か所に書くと食い違う）
- test_web_ui_parts_exist: index.html が読む部品と、style.css が指す部品の実在
"""
from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path

import pytest

import node_guard
import support
from stemcore import config
from web_render import kit, real_index  # noqa: F401  (画面の文字を入れて出す、本物の配信口。kit は real_index が使う試験の道具)

REPO = Path(__file__).resolve().parent.parent
WEB = REPO / "app" / "web"
JS_DIR = Path(__file__).resolve().parent / "web_js"
NODE = shutil.which("node")


def _core_cfg() -> dict:
    w = config.load()["web"]
    return {k: w[k] for k in ("state_timeout_sec", "state_fail_limit", "post_timeout_sec", "poll_interval_sec",
                              "gain_curve_power")}


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node が無い。ui.js の窓なしの試験は未実施（M3-B4 の実機の確認が代わりに見る）")
    return NODE


def run_ui_suite(node_exe: str, index_file: Path, extra_env: dict | None = None):
    """index_file: 配信口が出した index.html の本文を書いた物（画面の文字は辞書から入れて出すため。tests/web_render.py）。"""
    env = dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()), STEMPLAYER_INDEX_HTML=str(index_file),
               **(extra_env or {}))
    return node_guard.run_node(
        [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / "test_ui.cjs")],
        capture_output=True, text=True, encoding="utf-8", env=env,
        timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
    )


def test_web_ui_suite(node_exe, real_index, tmp_path):
    """ui.js・index.html の窓なしの試験を node で回す。1 つでも落ちたら、node の出力を付けて落とす。
    index.html は、本物の配信口が出した本文（辞書の文が入った物）を渡す。"""
    status, _headers, body = real_index()
    assert status == 200
    served = tmp_path / "index_served.html"
    served.write_text(body, encoding="utf-8")
    proc = run_ui_suite(node_exe, served)
    print(proc.stdout[-3000:])
    assert proc.returncode == 0, f"test_ui.cjs が落ちた:\n{proc.stdout[-6000:]}\n{proc.stderr[-2000:]}"
    m = re.search(r"ℹ fail (\d+)", proc.stdout)
    assert m is not None and m.group(1) == "0", "node の試験の要約が読めない・失敗が 0 でない"
    pm = re.search(r"ℹ pass (\d+)", proc.stdout)
    assert pm is not None and int(pm.group(1)) > 0, "通った試験が 0 件（何も回っていない）"
    sk = re.search(r"ℹ skipped (\d+)", proc.stdout)
    assert sk is None or sk.group(1) == "0", "node の試験に飛ばした物がある"


def _code(text: str) -> str:
    return "\n".join(line.split("//")[0] for line in text.splitlines())


def test_web_ui_has_no_core_logic():
    """ui.js は、通信・時間切れ・タイマー・状態の記号（A〜G）を持たない。どの画面か・押せるかは芯の getView() だけで決める。"""
    code = _code((WEB / "ui.js").read_text(encoding="utf-8"))
    for word in ("fetch(", "XMLHttpRequest", "WebSocket", "setTimeout", "setInterval", "AbortController",
                 "api/state", "api/pick", "api/start", "api/cancel", "load_report", "state_timeout", "poll_interval"):
        assert word not in code, f"ui.js に {word} がある（芯の仕事）"
    # 状態の記号（親の A〜G）で画面を決めない。getView の screen / waitKind / can* / transport だけを見る
    assert not re.search(r"""\bstate\s*[!=]==?\s*['"][ABCDRG]['"]""", code), "状態の記号で分岐している"


def test_web_ui_parts_exist():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    css = (WEB / "style.css").read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>")
    for name in ("style.css", "loader.js", "mixer.js", "ui_core.js", "ui.js"):
        assert (WEB / name).is_file(), name
        assert f'"{name}"' in html, f"index.html が {name} を読んでいない"
    assert "@import" not in css
