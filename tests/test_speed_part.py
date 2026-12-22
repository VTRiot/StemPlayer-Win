"""同梱した伸び縮みの部品（Signalsmith Stretch・MIT）の試験（P2-3 段 M1）。窓も画面も出さない。

見る物: (1) 部品と LICENSE の中身が、取った物と同じ（sha256）。別の物にすり替わったら落ちる
(2) 部品が、配信口から画面のファイルとして出る (3) 部品と LICENSE が、exe に束ねる一覧に入る
(4) LICENSE が MIT の原文で、著作権の表示を持つ (5) THIRD_PARTY_NOTICES.md に、出どころ（URL・commit・取った日・sha256）が書いてあり、licenses/ に許諾の文が在る
(6) README に、部品を同梱している旨が書いてある。
外へ向かう URL が無いことの試験（部品の注釈の中の URL 1 件の例外つき）は tests/test_web_parts.py にある。
値は tests/vendor_part.py が持つ。
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "tools"))
import build_exe  # noqa: E402
import vendor_part  # noqa: E402
from app.jobs import STATE_A  # noqa: E402
from app.server import AppServer  # noqa: E402
from jobs_support import kit  # noqa: E402, F401  (kit は試験の道具)
from test_jobs_select_load import _in_state  # noqa: E402
from test_server import Client  # noqa: E402

WEB_DIR = REPO / "app" / "web"
PART = WEB_DIR / vendor_part.PART.name
LICENSE = WEB_DIR / vendor_part.LICENSE_NAME
README = REPO / "README.md"
README_EN = REPO / "README.en.md"
NOTICES = REPO / "THIRD_PARTY_NOTICES.md"
LICENSE_COPY = REPO / "licenses" / "signalsmith-stretch" / "LICENSE"


def test_part_and_license_are_the_pinned_bytes():
    """配る部品と LICENSE は、取った物と 1 バイトも違わない（sha256 が、出どころの記録と同じ）。"""
    assert vendor_part.sha256_of(PART.read_bytes()) == vendor_part.PART.sha256
    assert vendor_part.sha256_of(LICENSE.read_bytes()) == vendor_part.LICENSE_SHA256


def test_part_is_the_umd_build_that_defines_the_global():
    """部品は UMD の 1 ファイル（普通の script で SignalsmithStretch が大域に入る）。ES モジュール版（export 文）ではない。"""
    text = PART.read_text(encoding="utf-8")
    assert "SignalsmithStretch" in text
    assert "module.exports" in text and "define" in text  # UMD の入口（無ければ飛ばされる作り）
    assert "\nexport " not in text and "\nimport " not in text, "ES モジュール版（script で読めない）"


def test_license_is_mit_with_a_copyright_line():
    """LICENSE は MIT の原文。著作権の表示（MIT の条件で、部品のコピーに付ける）を持つ。"""
    lines = LICENSE.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "MIT License"
    assert lines[2].startswith("Copyright (c) ") and "Signalsmith Audio" in lines[2]
    body = "\n".join(lines)
    assert "Permission is hereby granted, free of charge" in body
    assert "The above copyright notice and this permission notice shall be included in all" in body


def test_server_serves_the_part_as_javascript(kit):  # noqa: F811
    """画面のファイルとして、部品が配信口から JavaScript で出る（中身は置いた物のまま）。"""
    m, _rec = _in_state(kit, STATE_A)
    srv = AppServer(m, web_dir=WEB_DIR)
    srv.start()
    try:
        st, h, data = Client(srv).get(f"app/{vendor_part.PART.name}")
    finally:
        srv.stop()
    assert st == 200 and h["content-type"].startswith("text/javascript"), (st, h)
    assert data == PART.read_bytes()
    assert h["cache-control"] == "no-store"


def test_exe_bundle_includes_the_part_and_its_license_in_the_screen_folder():
    """exe に束ねる一覧に、部品と LICENSE が、画面のファイルと同じ置き先（app/web）で入る。1 つずつ・控え（.bak）は入らない。"""
    got = {p.name: dest for p, dest in build_exe.bundle_data_files()}
    assert got[vendor_part.PART.name] == "app/web"
    assert got[vendor_part.LICENSE_NAME] == "app/web"
    names = [p.name for p, _d in build_exe.bundle_data_files()]
    assert names.count(vendor_part.PART.name) == 1 and names.count(vendor_part.LICENSE_NAME) == 1
    assert not any(".bak" in n for n in names)


def test_notices_record_where_the_part_came_from():
    """THIRD_PARTY_NOTICES.md に、部品の出どころが、後から誰でも確かめられる形で書いてある（URL・commit・取った日・sha256・LICENSE の置き場）。"""
    text = NOTICES.read_text(encoding="utf-8")
    for needed in (vendor_part.PART.name, vendor_part.SOURCE_REPO, vendor_part.SOURCE_PART_URL,
                   vendor_part.SOURCE_LICENSE_URL, vendor_part.SOURCE_COMMIT, vendor_part.FETCHED_ON,
                   vendor_part.PART.sha256, vendor_part.LICENSE_SHA256, "MIT", "licenses/signalsmith-stretch/LICENSE"):
        assert needed in text, f"THIRD_PARTY_NOTICES.md に無い: {needed}"


def test_license_copy_in_licenses_is_the_same_bytes():
    """licenses/ の許諾の文（インストーラーが licenses\\ の全部を入れる）は、画面の側の原文と 1 バイトも違わない。"""
    assert LICENSE_COPY.read_bytes() == LICENSE.read_bytes()


def test_readmes_mention_the_bundled_part():
    """README（日本語・英語）に、部品を同梱している旨と、詳細の置き場（THIRD_PARTY_NOTICES.md）が書いてある。"""
    for readme in (README, README_EN):
        text = readme.read_text(encoding="utf-8")
        assert "Signalsmith Stretch" in text and vendor_part.PART.name in text and "THIRD_PARTY_NOTICES.md" in text, readme.name


@pytest.mark.parametrize("tamper", ["part", "license"])
def test_tampered_copy_would_be_noticed(tmp_path, tamper):
    """試験の自己確認: 1 バイト足した写しは、sha256 の照合に落ちる（照合が何も守っていない状態ではない）。"""
    src = PART if tamper == "part" else LICENSE
    want = vendor_part.PART.sha256 if tamper == "part" else vendor_part.LICENSE_SHA256
    copy = tmp_path / src.name
    copy.write_bytes(src.read_bytes() + b" ")
    assert vendor_part.sha256_of(copy.read_bytes()) != want
