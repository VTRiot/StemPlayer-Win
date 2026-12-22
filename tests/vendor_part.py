"""同梱した伸び縮みの部品（Signalsmith Stretch・MIT）の「どの物か」を 1 か所で持つ（P2-3 段 M1）。

使う所: tests/test_speed_part.py（出どころ・sha256・配信・exe の一覧）と、tests/test_web_parts.py の
「外へ向かう URL が無い」試験（部品の注釈の中の URL を 1 件だけ許す例外。範囲は、この部品のファイル・この sha256・注釈の中の 1 件）。
値の出どころは THIRD_PARTY_NOTICES.md（sha256・commit）。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass


@dataclass(frozen=True)
class Vendor:
    name: str          # app/web/ の直下のファイル名
    sha256: str        # 中身の sha256（取った物を 1 バイトも変えていない印）
    allowed_url: str   # 外への URL の検査で、注釈の中にだけ 1 件許す URL


PART = Vendor(
    name="SignalsmithStretch.js",
    sha256="fe0e23b6bb5dbffb231a91e7dc39f9d2a7d10c7f793fb0237d819ca748f7f778",
    allowed_url="https://developer.mozilla.org/en-US/docs/Web/API/AudioWorkletNode/AudioWorkletNode#options",
)
LICENSE_NAME = "SignalsmithStretch.LICENSE.txt"
LICENSE_SHA256 = "ee2ef82481ffb445ecdd4b3a4c1f82c0cddb2da8fe39d8e8dc384fffb3e7f06f"
SOURCE_REPO = "https://github.com/Signalsmith-Audio/signalsmith-stretch"
SOURCE_PART_URL = "https://raw.githubusercontent.com/Signalsmith-Audio/signalsmith-stretch/main/web/release/SignalsmithStretch.js"
SOURCE_LICENSE_URL = "https://raw.githubusercontent.com/Signalsmith-Audio/signalsmith-stretch/main/LICENSE.txt"
SOURCE_COMMIT = "222093b4cc13ddb4d07c826bc3c1559326091731"  # この部品のファイルを最後に変えた commit
FETCHED_ON = "2026-12-20"


def sha256_of(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def inside_block_comment(text: str, index: int) -> bool:
    """text の index の字が、`/* ... */` の注釈の中か（直前の `/*` が、直前の `*/` より後にある）。"""
    start = text.rfind("/*", 0, index)
    end = text.rfind("*/", 0, index)
    return start != -1 and start > end


def without_allowed_url(raw: bytes, text: str, vendor: Vendor = PART) -> str:
    """部品の中身から、許す URL を 1 件だけ取り除いた文字列を返す。次の 3 つが全部成り立つときだけ（1 つでも崩れたら、何も取り除かず元の文字列）。
    (1) 中身の sha256 が vendor.sha256 と同じ (2) 許す URL がちょうど 1 回だけ出る (3) その 1 回が、注釈（`/* */`）の中にある"""
    if sha256_of(raw) != vendor.sha256:
        return text
    if text.count(vendor.allowed_url) != 1:
        return text
    if not inside_block_comment(text, text.index(vendor.allowed_url)):
        return text
    return text.replace(vendor.allowed_url, "", 1)
