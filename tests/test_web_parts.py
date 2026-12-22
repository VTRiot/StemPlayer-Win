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
from pathlib import Path

import pytest

import node_guard
import support
import vendor_part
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


def scan_dir(root: Path, vendor: vendor_part.Vendor = vendor_part.PART) -> tuple[list[str], list[str], dict[str, list[str]]]:
    """root の下の全ファイルを見る。返り: (見たファイル, 中身を見なかった画像, {ファイル: 見つけた物})。
    例外は 1 つだけ（P2-3 M1）: 同梱の部品（vendor）の注釈の中の URL 1 件。ファイルの名前が root 直下の vendor.name・
    中身の sha256 が vendor.sha256・その URL がちょうど 1 回で注釈の中、の全部が成り立つときだけ（vendor_part.without_allowed_url）。"""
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
        text = p.read_text(encoding="utf-8", errors="replace")
        if rel == vendor.name:
            text =vendor_part.without_allowed_url(p.read_bytes(), text, vendor)
        found = scan_text(text, p.suffix)
        if found:
            hits[rel] = found
    return seen, skipped, hits


def test_web_has_no_external_url():
    """app/web/ の全ファイル（サブフォルダも・配信されない物も）に、127.0.0.1 以外の URL・@import・//host が無い。"""
    seen, skipped, hits = scan_dir(WEB_DIR)
    print(f"見たファイル（{len(seen)} 件）: {seen}")
    print(f"中身を見なかった画像（{len(skipped)} 件）: {skipped}")
    assert "loader.js" in seen and "mixer.js" in seen, "この段の部品が対象に入っていない"
    assert vendor_part.PART.name in seen and vendor_part.LICENSE_NAME in seen, "同梱の部品と LICENSE が対象に入っていない（例外が効く物を見ていない）"
    assert hits == {}, f"外向きの URL がある: {hits}"


def _vendor_dir(tmp_path: Path, text: str, name: str = vendor_part.PART.name) -> tuple[Path, vendor_part.Vendor]:
    """tmp_path に、text を中身とする部品のファイルを 1 つ置き、その中身の sha256 で縛った vendor を返す（例外の範囲の試験用）。"""
    (tmp_path / name).write_text(text, encoding="utf-8", newline="")
    raw = (tmp_path / name).read_bytes()
    return tmp_path, vendor_part.Vendor(name=vendor_part.PART.name, sha256=vendor_part.sha256_of(raw), allowed_url=vendor_part.PART.allowed_url)


def test_vendor_exception_is_exactly_the_pinned_part(tmp_path):
    """例外の範囲: 本物の部品は、その URL 1 件が外れて hits が空。部品の中身が 1 バイトでも違えば（sha256 が合わない）例外は効かない。"""
    root = vendor_part.PART.name
    real = (WEB_DIR / root).read_bytes()
    assert vendor_part.sha256_of(real) == vendor_part.PART.sha256
    seen, _skipped, hits = scan_dir(WEB_DIR)
    assert root in seen and root not in hits
    # 1 バイト足した写し（名前は同じ）: 例外は効かず、URL が見つかる
    (tmp_path / root).write_bytes(real + b"\n")
    _seen, _sk, hits2 = scan_dir(tmp_path)
    assert hits2 == {root: ["https://developer.mozilla.org"]}, hits2


def test_vendor_exception_needs_the_url_in_a_comment_and_only_once(tmp_path):
    """例外の範囲（sha256 を縛った上で）: 注釈の外にある URL・2 回目の URL・ほかの URL は、見つかる。"""
    url = vendor_part.PART.allowed_url
    # 注釈の中に 1 件だけ → 例外が効く（hits 空）
    ok_dir = tmp_path / "ok"
    ok_dir.mkdir()
    root, v = _vendor_dir(ok_dir, f"/** doc {url} */\nvar a = 1;\n")
    assert scan_dir(root, v)[2] == {}
    # 注釈の外（コードの中の文字列）→ 見つかる
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    root, v = _vendor_dir(out_dir, f"/** c */\nfetch('{url}');\n")
    assert scan_dir(root, v)[2], "注釈の外の URL が見逃された"
    # 注釈の中に 2 回 → 見つかる
    two_dir = tmp_path / "two"
    two_dir.mkdir()
    root, v = _vendor_dir(two_dir, f"/** {url} {url} */\n")
    assert scan_dir(root, v)[2], "2 回目の URL が見逃された"
    # 注釈の中の 1 件 + 注釈の外の別の URL → 見つかる
    other_dir = tmp_path / "other"
    other_dir.mkdir()
    root, v = _vendor_dir(other_dir, f"/** {url} */\nvar u = 'https://example.com/x';\n")
    assert scan_dir(root, v)[2] == {vendor_part.PART.name: ["https://example.com"]}


def test_vendor_exception_does_not_apply_to_another_file_name(tmp_path):
    """同じ中身でも、名前が部品の名前でなければ例外は効かない（別の名前で持ち込めない）。"""
    url = vendor_part.PART.allowed_url
    root, v = _vendor_dir(tmp_path, f"/** {url} */\n", name="Other.js")
    seen, _sk, hits = scan_dir(root, v)
    assert seen == ["Other.js"] and "Other.js" in hits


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
        "speed_fade_sec": cfg["web"]["speed_fade_sec"],
        "speed_tail_sec": cfg["web"]["speed_tail_sec"],
        "speed_lead_sec": cfg["web"]["speed_lead_sec"],
        "speed_lead_margin_sec": cfg["web"]["speed_lead_margin_sec"],
        "synth_frames": t["web_synth_frames"],
        "seek_frame": t["web_seek_frame"],
        "sim_step_sec": t["web_sim_step_sec"],
    }


@pytest.fixture(scope="module")
def node_exe():
    if NODE is None:
        pytest.skip("node が無い。窓なしの JS の試験は未実施（M4 の自己試験の S1・S2 が代わりに見る）")
    return NODE


@pytest.mark.parametrize("suite", ["test_loader.cjs", "test_mixer.cjs", "test_mixer_speed.cjs", "test_stretch_model.cjs", "test_mixer_prep.cjs", "test_mixer_play.cjs", "test_mixer_speedflow.cjs", "test_mixer_preptimeout.cjs", "test_mixer_coalesce.cjs", "test_mixer_loop_transport.cjs", "test_mixer_loop.cjs"])
def test_web_js_suites(suite, node_exe):
    """loader.js・mixer.js の窓なしの試験を node で回す。1 つでも落ちたら、node の出力を付けて落とす。"""
    env = dict(os.environ, STEMPLAYER_WEB_CFG=json.dumps(_web_cfg()))
    proc = node_guard.run_node(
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
    out = node_guard.run_node([node_exe, str(JS_DIR / "print_defaults.cjs")], capture_output=True, text=True,
                         encoding="utf-8", timeout=support.tcfg()["web_node_timeout_sec"], check=True)
    return json.loads(out.stdout)


def test_web_default_lead_matches_config(node_exe):
    """mixer.js の既定の先読みが、config/default.toml の [web] start_lead_sec と同じ（JS は toml を読めない）。"""
    d = _printed_defaults(node_exe)
    assert d["mixer_defaults"]["startLeadSec"] == config.load()["web"]["start_lead_sec"]


def test_web_speed_defaults_match_config(node_exe):
    """mixer.js の速さの数（絞り・鳴り残し・先読み・余裕）が、config/default.toml の [web] speed_*（JS は toml を読めない）。速さの上下は 0 < 下限 <= 1 <= 上限。"""
    d = _printed_defaults(node_exe)
    s = d["mixer_speed_defaults"]
    web = config.load()["web"]
    assert s["fadeSec"] == web["speed_fade_sec"]
    assert s["tailSec"] == web["speed_tail_sec"]
    assert s["stretchLeadSec"] == web["speed_lead_sec"]
    assert s["leadMarginSec"] == web["speed_lead_margin_sec"]
    assert d["mixer_speed_unity"] == 1
    assert 0 < s["minRate"] <= 1 <= s["maxRate"]


def test_web_section_min_matches_config(node_exe):
    """mixer.js の区間の最小の長さ（SECTION_DEFAULTS.sectionMinSec）が、config/default.toml の [web] section_min_sec と同じ（JS は toml を読めない）。"""
    d = _printed_defaults(node_exe)
    web = config.load()["web"]
    assert web["section_min_sec"] > 0
    assert d["mixer_section_defaults"]["sectionMinSec"] == web["section_min_sec"]


def _speed_slider_attrs() -> dict:
    """index.html の速さのつまみ（<input id="speed" ...>）の min・max・step・value の属性。"""
    tag = re.search(r'<input id="speed"[^>]*>', (WEB_DIR / "index.html").read_text(encoding="utf-8"))
    assert tag is not None, "速さのつまみが index.html に無い"
    return dict(re.findall(r'\s(min|max|step|value)="([^"]*)"', tag.group(0)))


def test_web_speed_slider_range_matches_config(node_exe):
    """速さのつまみの幅・刻み・既定（index.html の属性・芯の SPEED・mixer.js の上下）と、用意の時間の上限が、config/default.toml の [web] と同じ。
    つまみの 100% は刻みの上に乗る（100% に合わせられる）。"""
    d = _printed_defaults(node_exe)
    web = config.load()["web"]
    lo, hi, step = web["speed_min_percent"], web["speed_max_percent"], web["speed_step_percent"]
    a = _speed_slider_attrs()
    assert (int(a["min"]), int(a["max"]), int(a["step"]), int(a["value"])) == (lo, hi, step, 100)
    assert (hi - lo) % step == 0 and (100 - lo) % step == 0
    c = d["core_speed"]
    assert (round(c["min"] * 100), round(c["max"] * 100), round(c["step"] * 100), c["unity"]) == (lo, hi, step, 1)
    s = d["mixer_speed_defaults"]
    assert (round(s["minRate"] * 100), round(s["maxRate"] * 100)) == (lo, hi)
    assert d["mixer_prep_defaults"]["timeoutSec"] == web["speed_prep_timeout_sec"] > 0


def test_web_parts_names_match_stemset(node_exe):
    """loader.js・mixer.js のパートの名前と並びが、結果のフォルダの STEM_NAMES と同じ。音量の範囲は 0〜1。"""
    d = _printed_defaults(node_exe)
    assert tuple(d["loader_parts"]) == stemset.STEM_NAMES
    assert tuple(d["mixer_parts"]) == stemset.STEM_NAMES
    assert (d["gain_min"], d["gain_max"]) == (0, 1)
