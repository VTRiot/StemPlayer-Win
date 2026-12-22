"""「分離済みの曲」の窓の操作（P2-6a-4b）。画面の芯 app/web/ui_core.js の試験 tests/web_js/test_core_library.cjs を node で回す。
窓も画面も出さない。node は tests/node_guard.py の入口（メモリの上限つき）で起こす。

- test_library_core_suite: 受け入れ条件 U1〜U6 の操作の分・X7（A を挟まずに曲が替わる時の画面の動き）
- test_library_core_numbers: W3（新しい数字が設定に在り、札が付き、JS の既定値と同じ）
- test_core_mutation_is_caught: W2（足した守りを 1 つずつ外した ui_core.js の写しを同じ試験に通すと落ちる。ディスクの ui_core.js は書き換えない）
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest

import node_guard
import support
from stemcore import config, i18n

REPO = Path(__file__).resolve().parent.parent
WEB = REPO / "app" / "web"
JS_DIR = Path(__file__).resolve().parent / "web_js"
SUITE = "test_core_library.cjs"
NODE = shutil.which("node")


def _core_cfg() -> dict:
    w = config.load()["web"]
    return {k: w[k] for k in ("state_timeout_sec", "state_fail_limit", "post_timeout_sec", "poll_interval_sec",
                              "gain_curve_power", "library_tag_poll_sec")}


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node が無い。分離済みの曲の窓の芯の試験は未実施")
    return NODE


def run_suite(node_exe: str, core_path: Path | None = None):
    with tempfile.TemporaryDirectory() as d:
        catalog_file = Path(d) / "catalog.json"
        catalog_file.write_text(json.dumps(i18n.catalog(), ensure_ascii=False), encoding="utf-8")
        env = dict(os.environ, STEMPLAYER_CORE_CFG=json.dumps(_core_cfg()), STEMPLAYER_CATALOG_JSON=str(catalog_file))
        if core_path is not None:
            env["STEMPLAYER_CORE_PATH"] = str(core_path)
        return node_guard.run_node(
            [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / SUITE)],
            capture_output=True, text=True, encoding="utf-8", env=env,
            timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
        )


def test_library_core_suite(node_exe):
    proc = run_suite(node_exe)
    print(proc.stdout[-3000:])
    assert proc.returncode == 0, f"{SUITE} が落ちた:\n{proc.stdout[-6000:]}\n{proc.stderr[-2000:]}"
    m = re.search(r"ℹ fail (\d+)", proc.stdout)
    assert m is not None and m.group(1) == "0", "node の試験の要約が読めない・失敗が 0 でない"
    pm = re.search(r"ℹ pass (\d+)", proc.stdout)
    assert pm is not None and int(pm.group(1)) >= 17, "通った試験が少ない（何かが回っていない）"
    sk = re.search(r"ℹ skipped (\d+)", proc.stdout)
    assert sk is None or sk.group(1) == "0", "node の試験に飛ばした物がある"


# ---------------------------------------------------------------- W3: 数字
def test_library_core_numbers():
    """新しい数字（取り直しの間隔）は config/default.toml の [web] に在り、札（【仮置き】）と見直しの合図が付く。値は JS の既定値と同じ事を、node の試験が見る。"""
    w = config.load()["web"]
    assert isinstance(w["library_tag_poll_sec"], (int, float)) and w["library_tag_poll_sec"] > 0
    line = next(ln for ln in (REPO / "config" / "default.toml").read_text(encoding="utf-8").splitlines() if ln.startswith("library_tag_poll_sec"))
    assert "【仮置き】" in line and "見直しの合図" in line and "根拠" in line, line


# ---------------------------------------------------------------- W2: 変異
# 名前 → (ui_core.js の中で 1 か所だけ在る文, 替えた文)
MUTANTS = {
    "ask_delete_sends_without_confirm": (
        "      libConfirm = { id: row.id, key: row.key, title: row.title, bytes: row.bytes };\n      emit('library');\n      return true;",
        "      libConfirm = { id: row.id, key: row.key, title: row.title, bytes: row.bytes };\n      emit('library');\n      libraryConfirmDelete();\n      return true;"),
    "delete_body_has_extra_field": ("{ id: c.id, key: c.key }", "{ id: c.id, key: c.key, name: c.title }"),
    "pending_forgets_delete": (
        "return pendingKinds.has(KIND_LIBRARY_OPEN) || pendingKinds.has(KIND_LIBRARY_DELETE);", "return pendingKinds.has(KIND_LIBRARY_OPEN);"),
    "pending_forgets_open": (
        "return pendingKinds.has(KIND_LIBRARY_OPEN) || pendingKinds.has(KIND_LIBRARY_DELETE);", "return pendingKinds.has(KIND_LIBRARY_DELETE);"),
    "in_use_row_can_delete": ("canDelete: !busy && !current,", "canDelete: !busy,"),
    "in_use_block_name_missing": ("deleteBlock: current ? LIBRARY_BLOCK_IN_USE : null", "deleteBlock: null"),
    "current_never_decided": ("const current = playing !== null && typeof", "const current = false && playing !== null && typeof"),
    "busy_state_missing_B": ("const LIBRARY_STATES = 'ASR';", "const LIBRARY_STATES = 'ASRB';"),
    "busy_note_missing": ("const note = parentBusy ? LIBRARY_REASON_BUSY : (", "const note = false ? LIBRARY_REASON_BUSY : ("),
    "stale_list_reply_accepted": ("libDlg.id !== dlgId || libFetchSeq !== seq) return;", "libDlg.id !== dlgId) return;"),
    "no_refresh_after_delete": (
        "        else setLibNote(result.sent && result.reason ? result.reason : REASON_REQUEST_FAILED);\n        refreshLibrary();",
        "        else setLibNote(result.sent && result.reason ? result.reason : REASON_REQUEST_FAILED);"),
    "no_refresh_after_open_refused": (
        "REASON_REQUEST_FAILED);\n        refreshLibrary();\n      });\n    }\n    // 行の［消す］",
        "REASON_REQUEST_FAILED);\n      });\n    }\n    // 行の［消す］"),
    "no_refresh_on_entering_R": ("if (libDlg !== null && s.state === 'R' && (", "if (false && libDlg !== null && s.state === 'R' && ("),
    "refresh_on_every_R_poll": ("(!prev || prev.state !== 'R' || prev.job !== s.job)", "true"),
    "tag_poll_never": ("if (d.tagsPending && !d.failed) {", "if (false) {"),
    "tag_poll_forever": ("if (d.tagsPending && !d.failed) {", "if (true) {"),
    "open_accepted_keeps_window": ("if (result.accepted) { dropLibrary(); return; }", "if (result.accepted) { return; }"),
    "open_sends_title": ("{ name: row.id }", "{ name: row.title }"),
    "open_broken_result_allowed": ("if (!row || !row.canOpen || !row.valid) return libraryRefusal();", "if (!row || !row.canOpen) return libraryRefusal();"),
    "close_while_request_pending": ("canClose: !pending,", "canClose: true,"),
    "offline_keeps_window": ("        dropLibrary();            // 分離済みの曲の窓も同じ", ""),
    "confirm_survives_missing_row": ("if (!row || row.key !== c.key) { setLibNote(", "if (false) { setLibNote("),
    "confirm_ignores_can_confirm": ("|| v.confirm.canConfirm !== true) return libraryRefusal();", ") return libraryRefusal();"),
    "note_never_expires": ("libNote.sig === libSig()", "true"),
    "delete_failure_has_no_reason": (
        "else setLibNote(result.sent && result.reason ? result.reason : REASON_REQUEST_FAILED);\n        refreshLibrary();",
        "else setLibNote(result.reason);\n        refreshLibrary();"),
    "ask_delete_skips_block": ("if (!row || !row.canDelete || row.deleteBlock !== null) return false;", "if (!row) return false;"),
    "cancel_while_pending": ("if (libConfirm === null || libPending()) return false;", "if (libConfirm === null) return false;"),
    "can_open_on_any_screen": ("(screen === 'select' || screen === 'main')", "true"),
    "bad_shape_not_rejected": ("if (!raw || typeof raw !== 'object' || !Array.isArray(raw.items)) return null;", "if (!raw) return null;"),
    "rows_without_id_kept": ("typeof r.id === 'string' && r.id !== ''", "true"),
}


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


@pytest.mark.parametrize("name", sorted(MUTANTS))
def test_core_mutation_is_caught(name, node_exe, tmp_path):
    """W2: ui_core.js の守りを 1 つ外した物を、同じ窓なしの試験に通すと落ちる。対象の文は ui_core.js に 1 か所だけ在る事も数える。
    ディスクの ui_core.js は書き換えない（一時の置き場に写した物だけを替える。前後の SHA-256 の一致を機械で見る）。"""
    src = WEB / "ui_core.js"
    before = _sha(src)
    text = src.read_text(encoding="utf-8")
    old, new = MUTANTS[name]
    assert text.count(old) == 1, f"{name}: 替える文が ui_core.js に {text.count(old)} か所"
    mutant = tmp_path / "ui_core_mutant.js"
    mutant.write_text(text.replace(old, new), encoding="utf-8")
    proc = run_suite(node_exe, core_path=mutant)
    assert proc.returncode != 0, f"{name}: 守りを外しても試験が通った"
    assert _sha(src) == before, "ディスクの ui_core.js が動いた"


def test_core_mutation_harness_control(node_exe, tmp_path):
    """変異の物差しの確かめ: 何も替えずに写した ui_core.js は、同じ道（STEMPLAYER_CORE_PATH）で全部通る。"""
    copy = tmp_path / "ui_core_copy.js"
    copy.write_text((WEB / "ui_core.js").read_text(encoding="utf-8"), encoding="utf-8")
    proc = run_suite(node_exe, core_path=copy)
    assert proc.returncode == 0, proc.stdout[-3000:]
