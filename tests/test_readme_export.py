"""README の書き出しの説明（P2-2 の受け入れ条件 10）の試験。窓もブラウザも ffmpeg も起こさない。

- 使い方の 6 に、書き出しの使い方がある（ボタン・形式・保存する場所・やめる・出来た・切り落とし）
- README が引く画面の語（ボタンの名前・終わりの文）は、既定の言語（en）の辞書の文と同じ字
- 数（MP3 の kbps・WAV の bit）は設定と同じ
- 手順 2 に、MP3 の書き出しには ffmpeg の MP3 の書き出し口（libmp3lame）が要る事と、WAV には要らない事がある
"""
from __future__ import annotations

import re

from stemcore import config, i18n

REPO = config.REPO_ROOT


def readme() -> str:
    return (REPO / "README.md").read_text(encoding="utf-8")


def usage_item_6() -> str:
    m = re.search(r"^6\. (.*)$", readme().split("\n## 使い方\n", 1)[1], re.M)
    assert m, "README の「使い方」に 6 の項が無い"
    return m.group(1)


def step_2() -> str:
    m = re.search(r"^### 手順 2: ffmpeg を入れる\n(.*?)(?=^### )", readme(), re.S | re.M)
    assert m, "README に手順 2 が無い"
    return m.group(1)


def en() -> dict:
    return i18n.load_file("en")


def test_usage_item_6_describes_export_with_the_words_the_screen_shows():
    """README が「」で引く画面の語は、既定の言語（en）の辞書の文と同じ。見る物: 使い方の 6 の「…」の中の字の全部。
    見ていない物: 文の意味・窓の見え方。"""
    assert config.load()["i18n"]["language"] == "en", "README の引用は既定の言語（en）の文。既定を替えたら README も替える"
    item = usage_item_6()
    quoted = set(re.findall(r"「([^」]+)」", item))
    cat = en()
    words = {cat["page.export_open"], cat["page.export_choose"], cat["page.export_start"], cat["page.cancel"],
             cat["export.done"], cat["page.export_locked"], cat["page.export_reveal"], cat["page.export_section"]}
    assert words <= quoted, sorted(words - quoted)
    assert quoted <= words, sorted(quoted - words)
    for must in ("MP3", "WAV", "ffmpeg", "libmp3lame", "切り落として", "鍵の印"):
        assert must in item, must


def test_usage_item_6_numbers_equal_the_settings():
    item = usage_item_6()
    ex = config.load()["export"]
    assert f"{ex['mp3_bitrate_kbps']} kbps" in item and f"{ex['wav_bits']} bit" in item


def test_step_2_says_mp3_export_needs_the_mp3_encoder_and_wav_does_not():
    text = step_2()
    assert "libmp3lame" in text and "ffmpeg -encoders" in text
    assert re.search(r"WAV の書き出しには要りません", text)
    assert i18n.load_file("en")["export.mp3_encoder_missing"].endswith("See step 2 in the README")
