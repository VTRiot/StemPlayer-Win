"""画面の部品（app/web/）の試験（計画 §3-5・§4-1。M3-B2）。窓も画面も出さない。

- test_web_has_no_external_url: `app/web/` の直下とその下の全ファイルに、127.0.0.1 以外の URL が無い
  （後の段が部品を足したら、自動で対象に入る。配信口が出さないサブフォルダも見る）
- test_web_js_suites[...]: loader.js・mixer.js の窓なしの試験（node の組み込みの試験の道具で回す）。
  Web Audio は模型（tests/web_js/support.cjs）。実機の出口の数値は M4 の自己試験が測る
- 部品の持つ決まった値が、config/default.toml・stemcore と食い違っていないこと
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

import support
from stemcore import config, stemset

REPO = Path(__file__).resolve().parent.parent
WEB_DIR = REPO / "app" / "web"
JS_DIR = Path(__file__).resolve().parent / "web_js"

# 中身を読んで URL を探す拡張子の外（画像）。中に文字列があっても、部品の動作の URL ではない
BINARY_SUFFIXES = {".png", ".ico", ".jpg", ".jpeg", ".gif", ".webp", ".woff", ".woff2", ".ttf", ".otf"}
ALLOWED_HOST = "127.0.0.1"

# 外へ出られる形。どれも見つけたら不合格（127.0.0.1 だけは許す）
SCHEME_URL = re.compile(r"\b([A-Za-z][A-Za-z0-9+.\-]*)://([^\s/'\"`)>]*)")
PROTOCOL_RELATIVE = re.compile(r"""(?:\b(?:src|href|action|data|poster|srcset|content)\s*=\s*|url\(\s*|@import\s+|\bimport\s*\(?\s*|\bfetch\s*\(\s*|\bimportScripts\s*\(\s*|\bnew\s+Worker\s*\(\s*|\bwindow\.open\s*\(\s*|location(?:\.href)?\s*=\s*)["'`]?\s*//""")
AT_IMPORT = re.compile(r"@import\b", re.IGNORECASE)
SVG_NAMESPACE_ATTR = re.compile(r"""\bxmlns(?::[A-Za-z0-9_\-]+)?\s*=\s*(?:"[^"]*"|'[^']*')""")


def scan_text(text: str, suffix: str = "") -> list[str]:
    """1 つのファイルの中身から、外向きの URL の形を探して、見つけた物の一覧を返す（無ければ空）。"""
    if suffix.lower() == ".svg":
        text = SVG_NAMESPACE_ATTR.sub("", text)  # SVG の名前空間（xmlns="http://www.w3.org/2000/svg"）は URL として取りに行かない
    found: list[str] = []
    for m in SCHEME_URL.finditer(text):
        host = m.group(2).split(":")[0].split("@")[-1]
        if host != ALLOWED_HOST:
            found.append(m.group(0))
    for m in PROTOCOL_RELATIVE.finditer(text):
        found.append(m.group(0).strip())
    for m in AT_IMPORT.finditer(text):
        found.append(m.group(0))
    return found


def scan_dir(root: Path) -> tuple[list[str], list[str], dict[str, list[str]]]:
    """root の下の全ファイルを見る。返り: (見たファイル, 中身を見なかった画像, {ファイル: 見つけた物})。"""
    seen: list[str] = []
    skipped: list[str] = []
    hits: dict[str, list[str]] = {}
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(root).as_posix()
        if p.suffix.lower() in BINARY_SUFFIXES:
            skipped.append(rel)
            continue
        seen.append(rel)
        found = scan_text(p.read_text(encoding="utf-8", errors="replace"), p.suffix)
        if found:
            hits[rel] = found
    return seen, skipped, hits


def test_web_has_no_external_url():
    """app/web/ の全ファイル（サブフォルダも・配信されない物も）に、127.0.0.1 以外の URL・@import・//host が無い。"""
    seen, skipped, hits = scan_dir(WEB_DIR)
    print(f"見たファイル（{len(seen)} 件）: {seen}")
    print(f"中身を見なかった画像（{len(skipped)} 件）: {skipped}")
    assert "loader.js" in seen and "mixer.js" in seen, "この段の部品が対象に入っていない"
    assert hits == {}, f"外向きの URL がある: {hits}"


@pytest.mark.parametrize(
    "suffix,text",
    [
        (".js", "fetch('https://example.com/a')"),
        (".js", "const u = 'http://cdn.example.com/x.js'"),
        (".js", "new WebSocket('ws://example.com/s')"),
        (".js", "const u = 'http://127.0.0.1.evil.com/'"),
        (".js", "const u = 'http://127.0.0.1@evil.com/'"),
        (".js", "importScripts('//cdn.example.com/w.js')"),
        (".js", "import('//cdn.example.com/m.js')"),
        (".js", "fetch('//cdn.example.com/a')"),
        (".html", '<script src="//cdn.example.com/a.js"></script>'),
        (".html", '<link rel="stylesheet" href="https://fonts.example.com/css">'),
        (".css", "@import url('fonts.css');"),
        (".css", "@import 'fonts.css';"),
        (".css", "body { background: url(//cdn.example.com/b.png); }"),
        (".css", "body { background: url('https://cdn.example.com/b.png'); }"),
        (".svg", '<svg xmlns="http://www.w3.org/2000/svg"><image href="https://x.example.com/a.png"/></svg>'),
    ],
)
def test_web_url_scanner_catches_bad_patterns(suffix, text):
    """探す道具の自己確認: 外へ出る形は見つかる（見つからないと、上の試験は何も守っていない）。"""
    assert scan_text(text, suffix), f"見つからなかった: {text}"


@pytest.mark.parametrize(
    "suffix,text",
    [
        (".js", "fetch(base + 'api/state')"),
        (".js", "// コメントの // は URL ではない\nconst a = 1 // 行末のコメント"),
        (".js", "const u = 'http://127.0.0.1:5000/x'"),
        (".js", "const u = 'http://127.0.0.1/x'"),
        (".html", '<script src="loader.js"></script><link rel="stylesheet" href="style.css">'),
        (".css", "body { background: url(icon.svg); }"),
        (".svg", '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink"><rect/></svg>'),
    ],
)
def test_web_url_scanner_accepts_local_patterns(suffix, text):
    """探す道具の自己確認: 127.0.0.1・相対・コメントの // は見つけない（過剰に落とさない）。"""
    assert scan_text(text, suffix) == [], f"誤って見つけた: {text}"


def test_web_url_scanner_walks_subfolders_and_every_file(tmp_path):
    """後の段が足した部品・サブフォルダ・配信されない拡張子も、自動で対象に入る。画像は中身を見ない。"""
    (tmp_path / "sub").mkdir()
    (tmp_path / "ok.js").write_text("const a = 1;\n", encoding="utf-8")
    (tmp_path / "sub" / "bad.js").write_text("fetch('https://example.com/x')\n", encoding="utf-8")
    (tmp_path / "notes.txt").write_text("see http://example.com\n", encoding="utf-8")
    (tmp_path / "pic.png").write_bytes(b"\x89PNG http://example.com/xmp")
    seen, skipped, hits = scan_dir(tmp_path)
    assert seen == ["notes.txt", "ok.js", "sub/bad.js"]
    assert skipped == ["pic.png"]
    assert set(hits) == {"notes.txt", "sub/bad.js"}


# ---- node で回す窓なしの試験 ----
NODE = shutil.which("node")


def _web_cfg() -> dict:
    cfg = config.load()
    t = cfg["tests"]
    return {
        "sample_rate": cfg["audio"]["sample_rate"],
        "start_lead_sec": cfg["web"]["start_lead_sec"],
        "synth_frames": t["web_synth_frames"],
        "seek_frame": t["web_seek_frame"],
        "sim_step_sec": t["web_sim_step_sec"],
    }


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node が無い。窓なしの JS の試験は未実施（M4 の自己試験の S1・S2 が代わりに見る）")
    return NODE


@pytest.mark.parametrize("suite", ["test_loader.cjs", "test_mixer.cjs"])
def test_web_js_suites(suite, node_exe):
    """loader.js・mixer.js の窓なしの試験を node で回す。1 つでも落ちたら、node の出力を付けて落とす。"""
    env = dict(os.environ, STEMPLAYER_WEB_CFG=json.dumps(_web_cfg()))
    proc = subprocess.run(
        [node_exe, "--test", "--test-reporter=spec", str(JS_DIR / suite)],
        capture_output=True, text=True, encoding="utf-8", env=env,
        timeout=support.tcfg()["web_node_timeout_sec"], cwd=str(REPO),
    )
    print(proc.stdout[-3000:])
    assert proc.returncode == 0, f"{suite} が落ちた:\n{proc.stdout[-6000:]}\n{proc.stderr[-2000:]}"
    m = re.search(r"# fail (\d+)", proc.stdout) or re.search(r"ℹ fail (\d+)", proc.stdout)
    assert m is not None and m.group(1) == "0", "node の試験の要約が読めない・失敗が 0 でない"
    pm = re.search(r"ℹ pass (\d+)", proc.stdout)
    assert pm is not None and int(pm.group(1)) > 0, "通った試験が 0 件（何も回っていない）"
    sk = re.search(r"ℹ skipped (\d+)", proc.stdout)
    assert sk is None or sk.group(1) == "0", "node の試験に飛ばした物がある"


def _printed_defaults(node_exe) -> dict:
    out = subprocess.run([node_exe, str(JS_DIR / "print_defaults.cjs")], capture_output=True, text=True,
                         encoding="utf-8", timeout=support.tcfg()["web_node_timeout_sec"], check=True)
    return json.loads(out.stdout)


def test_web_default_lead_matches_config(node_exe):
    """mixer.js の既定の先読みが、config/default.toml の [web] start_lead_sec と同じ（JS は toml を読めない）。"""
    d = _printed_defaults(node_exe)
    assert d["mixer_defaults"]["startLeadSec"] == config.load()["web"]["start_lead_sec"]


def test_web_parts_names_match_stemset(node_exe):
    """loader.js・mixer.js のパートの名前と並びが、結果のフォルダの STEM_NAMES と同じ。音量の範囲は 0〜1。"""
    d = _printed_defaults(node_exe)
    assert tuple(d["loader_parts"]) == stemset.STEM_NAMES
    assert tuple(d["mixer_parts"]) == stemset.STEM_NAMES
    assert (d["gain_min"], d["gain_max"]) == (0, 1)
