"""配信口（計画 §3-4。M3-B1）: 画面（WebView2）と親（`JobManager`）をつなぐ、127.0.0.1 だけの小さな HTTP の口。

出す物・受ける物（URL の先頭は、起動ごとの合言葉 `/<token>/`。合言葉が違えば、どの経路も 404）:

- GET  `api/state`                  状態の問い合わせ（1 件ずつ。返事は `_state_reply`）
- GET  `app/<ファイル名>`           画面の部品（`[server] web_dir` の直下にある、拡張子が決まった物だけ）。
                                   `index.html` だけは、辞書の文を入れ、辞書の全部（JSON）を埋めて出す（`render_index`）
- GET  `stems/<ジョブの番号>/<名前>` 今のジョブの結果の 5 ファイル（4 本の WAV と meta.json）。親の状態が D か R の間だけ
- POST `api/pick`                   ファイル選択を開き、選ばれた曲を `select` へ渡す（開く道具は窓の側が `picker` で渡す）
- GET  `api/settings`               決めてある 2 つのフォルダ {"music_dir": {"path", "found"}, "export_dir": {…}}
- POST `api/settings_pick`          フォルダを選ぶ窓を出し、選ばれた物を保存する。中身 {"key": "music_dir"|"export_dir"}（パスは受けない）
- POST `api/start`                  「分離」。中身 {"select_id": 画面が見ていた選曲の番号}
- POST `api/cancel`                 中止。中身 {"job": ジョブの番号}
- POST `api/load_report`            読み込みの返事。中身 {"job": ジョブの番号, "ok": 真偽, "message": 原因文か null}

自己試験の起動（`SelfTestBench` を渡したとき）だけ、次も出す（`/<token>/` の後ろ。ふつうの起動では 404）:

- GET  `selftest/info.json`                   画面が必要な数の一式（ジョブの番号・人工の音の長さ・比べる区間・Python が WAV から読んだ抜き取りの値・各 URL）
- GET  `selftest/real/stems/<番号>/<名前>`    渡されたフォルダの 4 本の WAV と meta.json（親の状態に関係なく出す）
- GET  `selftest/syn/stems/<番号>/<名前>`     人工の音 4 本と meta.json（Python が式から作る）
- GET  `selftest/mix_cut.wav`                 比べる相手の元の曲（元の曲を読み直した 60 秒目から 3 秒。既定の素材は MP3）
- POST `api/selftest_report`                  画面が測った結果。中身は `SelfTestBench.submit` の形

書き出し（P2-2）の経路（`EXPORT_POST_ROUTES`。口に聞くのは `ExportManager` の入口だけで、ここでは聞かない）:

- POST `api/export_pick`                保存の窓を出して、保存先を選ばせる。中身 {"job": 番号, "format": "mp3"|"wav"}
- POST `api/export_start`               書き出しを始める。中身 {"job": 番号, "format": …, "mix": {"gains", "muted", "master"}}
- POST `api/export_cancel`              書き出しをやめる。中身は JSON の辞書（{}。中の項目は見ない）。辞書でなければ、やめずに bad_request
- POST `api/export_reveal`              出来たファイルを選んだ状態で、そのフォルダをエクスプローラーで開く。中身 {"job": 番号}。
                                        開くのは、書き出しの管理が覚えている出来たファイルのパスだけ（中身にパスは受けない）
- GET  `api/state` の返事に、`features`（機能の口の答え）と `export`（書き出しの状態）が付く

分離済みの曲の一覧（P2-6a。`app/library.py` と `JobManager.open_cached` へ渡すだけ。ここは受けて渡す所）:

- GET  `api/library`                    一覧。窓を開いた時・操作の後・状態が替わった後に画面が取る（`api/state` には混ぜない）。
                                        曲名のタグは、返事を待たせずに後ろで 1 曲ずつ読む（`tags_pending` が真の間、次の取得で曲名が替わりうる）。
                                        行に入れるパスは、元の曲の在るフォルダ（folder）だけ。一覧が出せない時は 200 で `failed` が真（空の一覧）
- POST `api/library_open`               一覧の曲を開く（分離は起こさない）。中身 {"name": フォルダの名前}。返事 {"accepted", "reason"}
- POST `api/library_delete`             1 件の分離結果を消す。中身 {"id": フォルダの名前, "key": 一覧の行の key をそのまま}。
                                        key は、指紋が読める結果なら、壊れていても、その指紋（meta.json が無い・読めない・指紋が無い結果だけ null）。
                                        パスは受けない（ほかの項目は読まない）。返事は、成功 {"accepted", "reason", "bytes", "files"}・
                                        断り {"accepted", "reason"}・途中で止まった {"accepted", "reason": "partial", "deleted": 消せた数,
                                        "left": 消す予定だったのに消していない名前}

曲の一覧のファイル（返事は {"accepted", "reason", "name"}。状態の返事の playlist.file に、名前・変更の有無・直近の結果が付く）:

- POST `api/playlist_save`            いまの列を書く。中身 {"as": 真偽}。偽で、いまの一覧にファイルが在り、
                                        そのファイルが無いか、最後に読み書きした中身のままなら、窓を出さずに書く（違う時は窓を出す）
- POST `api/playlist_open`            開く窓を出し、選ばれたファイルの列で、いまの列を置き換える。中身 {"discard_keys": 曲の鍵の配列}（省ける）。
                                        保存していない並びが在り、discard_keys が順番までいまの並びと同じでなければ、unsaved で断る

POST の返事は {"accepted": 真偽} だけ（状態は入れない。状態は問い合わせで取る）。書き出しの 4 経路だけ、断る理由があるときに
"reason": 決まった名前 を足す（古い経路の返事は変えない）。一覧の 2 経路（開く・消す）の返事は、上の一覧の節のとおり
（いつも "reason" が在り、成功の時は null。消す経路は、成功で "bytes"・"files"、途中で止まった時に "deleted"・"left" も返す）。
断るときも 200 で accepted が偽。404 にするのは、合言葉が違う・経路が無いときだけ。

配信口は、窓も画面も持たない。状態の持ち主は親（`JobManager`）で、ここは受け取って渡すだけ。
"""
from __future__ import annotations

import html as html_lib
import io
import json
import os
import re
import secrets
import shutil
import threading
import time
from collections import deque
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import numpy as np
import soundfile as sf

from stemcore import config, i18n, stemset
from stemcore.decode import decode_audio
from stemcore.errors import StemError
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path

from .exporter import REASON_BAD_REQUEST as BAD_REQUEST
from .exporter import ExportManager
from .features import FeatureGate
from .jobs import STATE_A, STATE_D, STATE_R, STATE_S, JobManager
from .library import Library, _meta_source_path, _read_meta
from .library import normalize_key as normalize_library_key
from .play_order import MODES, PlayOrder
from .playlist import PlaylistStore, file_digest, list_folder, list_suffix, migrate_previous, read_list, write_list
from .memory import MemoryStore, normalize_key
from .original import KIND_ORIGINAL, KIND_STEMS, ORIGINAL_NAME
from . import settings

HOST = "127.0.0.1"  # 真の定数: 外のアドレスからつながせない約束（計画 §3-4）
SERVED_STATES = (STATE_D, STATE_R)  # 結果のフォルダを出してよい親の状態
RESULT_FILES = tuple(stem_path("", n).name for n in STEM_NAMES) + (META_NAME,)  # 今のジョブの結果の 5 ファイル
RESULT_FILES_BY_KIND = {KIND_STEMS: RESULT_FILES, KIND_ORIGINAL: (ORIGINAL_NAME, META_NAME)}
RESULT_TYPES = {".wav": "audio/wav", ".json": "application/json"}
WEB_TYPES = {  # 画面の部品として出す拡張子（これ以外の物は、置いてあっても出さない）
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".json": "application/json",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}
ROUTE_MEMORY_SAVE = "memory_save"  # 音量・ミュート・位置の覚えを書く（P2-5）。状態の番号・epoch には触らない
POST_ROUTES = ("pick", "start", "cancel", "load_report")
ROUTE_PLAY_ORIGINAL = "play_original"
ROUTE_RESELECT = "reselect"
MEMORY_POST_ROUTES = (ROUTE_MEMORY_SAVE,)  # 覚えの経路。POST_ROUTES（親の状態で受け入れが決まる 4 つ）とは別の組（状態に依らず受ける）
ROUTE_EXPORT_PICK, ROUTE_EXPORT_START, ROUTE_EXPORT_CANCEL = "export_pick", "export_start", "export_cancel"
ROUTE_EXPORT_REVEAL = "export_reveal"
EXPORT_POST_ROUTES = (ROUTE_EXPORT_PICK, ROUTE_EXPORT_START, ROUTE_EXPORT_CANCEL, ROUTE_EXPORT_REVEAL)  # 書き出しの経路（返事に reason が付く。POST_ROUTES とは別の組）
ROUTE_LIBRARY_OPEN, ROUTE_LIBRARY_DELETE = "library_open", "library_delete"
ROUTE_PLAYLIST_ADD, ROUTE_PLAYLIST_REMOVE, ROUTE_PLAYLIST_MOVE = "playlist_add", "playlist_remove", "playlist_move"
ROUTE_PLAYLIST_PICK = "playlist_pick"
ROUTE_PLAYLIST_GO, ROUTE_PLAYLIST_SELECT = "playlist_go", "playlist_select"
ROUTE_PLAYLIST_SAVE, ROUTE_PLAYLIST_OPEN = "playlist_save", "playlist_open"
PLAYLIST_POST_ROUTES = (
    ROUTE_PLAYLIST_ADD, ROUTE_PLAYLIST_REMOVE, ROUTE_PLAYLIST_MOVE, ROUTE_PLAYLIST_PICK,
    ROUTE_PLAYLIST_GO, ROUTE_PLAYLIST_SELECT, ROUTE_PLAYLIST_SAVE, ROUTE_PLAYLIST_OPEN,
)
SUGGESTED_LIST_NAME = "Song list"  # 保存の窓にはじめから入れる名前の頭（後ろに今日の日付）
PLAYLIST_OPEN_STATES = (STATE_A, STATE_S, STATE_R)
PLAYLIST_DIRECTIONS = ("next", "prev")
LIBRARY_POST_ROUTES = (ROUTE_LIBRARY_OPEN, ROUTE_LIBRARY_DELETE)  # 一覧の経路（返事に reason が付く。ほかの組とは別）
INDEX_NAME = "index.html"
JSON_TYPE = "application/json; charset=utf-8"


def _is_int(v: Any) -> bool:  # noqa: ANN401
    """真偽（bool）は整数として扱わない（True が番号 1 に当たらないように）。"""
    return isinstance(v, int) and not isinstance(v, bool)


# ====================================================================== 画面の文字を辞書から入れる（M7-dict 段 2a）
# index.html の印（data-i18n・data-i18n-<属性名>・i18n-catalog の script・html の lang）を、辞書の文に入れ替えて出す。
# 入れ替えは Python の `i18n.t()` だけ（JavaScript には、この入れ替えの処理を持たせない）。
_I18N_TEXT = re.compile(r'(?P<open><(?P<tag>[A-Za-z][A-Za-z0-9]*)(?P<attrs>[^<>]*?\sdata-i18n="(?P<key>[^"]*)"[^<>]*)>)'
                        r'(?P<body>[^<]*)(?P<close></(?P=tag)\s*>)')
_I18N_ATTR_TAG = re.compile(r'<[A-Za-z][A-Za-z0-9]*[^<>]*?\sdata-i18n-[a-z][a-z-]*="[^"]*"[^<>]*>')
_I18N_ATTR = re.compile(r'\sdata-i18n-([a-z][a-z-]*)="([^"]*)"')
_I18N_CATALOG = re.compile(r'(?P<open><script type="application/json" id="i18n-catalog">)(?P<body>.*?)(?P<close></script>)', re.S)
_HTML_LANG = re.compile(r'(?P<open><html\b[^<>]*?\slang=")[^"]*(?P<close>")')


def catalog_json(texts: dict) -> str:
    """辞書の全部を、HTML の script の中に置ける JSON にする。`<` は \\u003c にする（`</script>` や `<!--` で script が閉じない・化けない）。"""
    return json.dumps(texts, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")


def render_index(source: str) -> str:
    """index.html の元の文を、いま使う辞書で入れ替えた物にする。印が 1 つも無い文は、そのまま返る。
    - `data-i18n="鍵"` の要素: 中の字（字だけの要素）を、鍵の文にする（HTML の特殊な字は escape）
    - `data-i18n-<属性名>="鍵"`: その属性を、鍵の文にする（元の同じ名前の属性があれば置き換える）
    - `<script type="application/json" id="i18n-catalog">`: 辞書の全部（JSON）を入れる
    - `<html lang="…">`: 使っている言語（辞書が無くて戻したときは、戻した先）にする
    鍵が辞書に無いときは、`t()` が鍵の名前を返し、その知らせが出る（親ではアプリの記録に 1 行残る。画面は鍵の名前のまま出る）。

    読める形（これは HTML の読み取り器ではなく、正規表現。index.html は自分たちの 1 ファイルなので、書き方を縛る）:
    - 印は、直前に空白があり、名前・`=`・二重引用符で囲んだ鍵を、空白も改行も挟まずに続ける（単一引用符・引用符なし・`=` の前後の空白は読めない）
    - 印を持つタグの中（属性の値を含む）に `<` `>` が無い。`data-i18n` の要素は、閉じるタグまで字だけ（入れ子の要素が無い）
    - `data-i18n-<属性名>` で替える属性は、元に同じ名前の属性が無いか、二重引用符で 1 つだけ
    - 注釈の中に印の形が無い（注釈の中の印も入れ替わってしまう）
    読めない形で書かれた印は、黙って入れ替わらない（字が空のまま出る）か、別の属性を壊す。そうならないよう、tests/test_web_i18n.py
    （`marker_problems`）が、いまの index.html の印と、決まった崩し方の例について、この形で書かれている事を見る。上の形の決まりの全部を
    試験が縛るわけではない（見ていない崩し方は、`marker_problems` の説明に並べてある。例: 替える属性と同じ字が、別の属性の値の中にあるとき）。
    印を足す・書き方を変えるときは、この説明と試験を一緒に直す。"""
    def text(m: re.Match) -> str:
        return f'{m.group("open")}{html_lib.escape(i18n.t(m.group("key")), quote=False)}{m.group("close")}'

    def attrs(m: re.Match) -> str:
        tag = m.group(0)
        extra = ""
        for am in _I18N_ATTR.finditer(m.group(0)):
            name = am.group(1)
            tag = re.sub(rf'\s{re.escape(name)}="[^"]*"', "", tag)   # \s が前に付くので、data-i18n-<名前> は消さない
            extra += f' {name}="{html_lib.escape(i18n.t(am.group(2)), quote=True)}"'
        end = 2 if tag.endswith("/>") else 1
        return tag[:-end].rstrip() + extra + tag[-end:] if extra else tag

    cat = i18n.active()
    out = _I18N_TEXT.sub(text, source)
    out = _I18N_ATTR_TAG.sub(attrs, out)
    out = _I18N_CATALOG.sub(lambda m: m.group("open") + catalog_json(cat.texts) + m.group("close"), out)
    return _HTML_LANG.sub(lambda m: m.group("open") + html_lib.escape(cat.language, quote=True) + m.group("close"), out)


# ====================================================================== 自己試験の素材と結果（M4-B1）
SELFTEST_ITEMS = ("S1-1", "S1-2", "S1-3", "S1-4", "S1-5", "S1-6", "S1-7", "S2-1", "S2-2", "S2-3")  # 計画 §4-2 の項目。作りの約束
V_PASS, V_FAIL, V_UNMEASURED = "合格", "不合格", "測れなかった"   # 結果の語（計画 §4-2）。画面もこの語で送る
VERDICTS = (V_PASS, V_FAIL, V_UNMEASURED)
SELFTEST_REAL = "real"   # URL の中の「渡されたフォルダの 4 本」の名前
SELFTEST_SYN = "syn"     # 同じく「人工の音」の名前
SELFTEST_REASONS = ("reported", "timeout", "window_closed", "error")


def synth_samples(part: int, frames: int, ramp_bits: int, right_div: int) -> np.ndarray:
    """人工の音（計画 §4-2）。左 = (n + 1) ÷ 2^ramp_bits × 2^-(part+1)、右 = 左の 1/right_div。float32、形は (frames, 2)。
    値は float64 で計算してから float32 にする（探り P2 と同じ）。n は 0 から。"""
    ramp = (np.arange(frames, dtype=np.float64) + 1.0) / float(2 ** ramp_bits)
    k = 2.0 ** -(part + 1)
    left = (ramp * k).astype(np.float32)
    right = (ramp * k / float(right_div)).astype(np.float32)
    return np.stack([left, right], axis=1)


def wav_bytes(samples: np.ndarray, rate: int) -> bytes:
    """float32 の WAV（分離の出力と同じ形式）をメモリーの中で作る。"""
    bio = io.BytesIO()
    sf.write(bio, samples, rate, subtype="FLOAT", format="WAV")
    return bio.getvalue()


def build_result(posted: Any, reason: str, *, notes: dict | None = None, elapsed_sec: float | None = None) -> dict:  # noqa: ANN401
    """画面から届いた物（届かなければ None）を、書き出す結果にする。確かめるのはここ 1 か所。

    決まり（欠けた・壊れた物を「合格」に見せない）:
    - 項目は SELFTEST_ITEMS の 10 件を、この順で必ず並べる。届いていない項目は「測れなかった」
    - 判定の語が 3 つのどれでもない・同じ番号が 2 回届いた・番号の無い項目は「測れなかった」（detail に理由）
    - 「合格」は、測った値（value）と線の値（line）の両方が、null でなく入っているときだけ通す。無ければ「測れなかった」
    - 全項目が「合格」のときだけ全体が「合格」（終了コード 0）。1 つでも「不合格」なら全体が「不合格」、それ以外は「測れなかった」"""
    entries: dict[str, list[dict]] = {}
    extra_ids: list[Any] = []
    info = None
    top_problem = None
    if isinstance(posted, dict):
        info = posted.get("info") if isinstance(posted.get("info"), dict) else None
        raw_items = posted.get("items")
        if isinstance(raw_items, list):
            for e in raw_items:
                eid = e.get("id") if isinstance(e, dict) else None
                if isinstance(eid, str) and eid in SELFTEST_ITEMS:
                    entries.setdefault(eid, []).append(e)
                else:
                    extra_ids.append(eid if isinstance(eid, str) else None)
        else:
            top_problem = "items が配列でない"
    elif posted is not None:
        top_problem = "結果が辞書でない"
    items = []
    for iid in SELFTEST_ITEMS:
        got = entries.get(iid, [])
        if posted is None:
            item = {"verdict": V_UNMEASURED, "value": None, "line": None, "detail": f"結果が届かなかった（{reason}）"}
        elif top_problem:
            item = {"verdict": V_UNMEASURED, "value": None, "line": None, "detail": top_problem}
        elif not got:
            item = {"verdict": V_UNMEASURED, "value": None, "line": None, "detail": "この項目が届かなかった"}
        elif len(got) > 1:
            item = {"verdict": V_UNMEASURED, "value": None, "line": None, "detail": "同じ番号が複数届いた"}
        else:
            e = got[0]
            verdict = e.get("verdict")
            detail = e.get("detail")
            item = {"verdict": verdict, "value": e.get("value"), "line": e.get("line"), "detail": detail}
            if verdict not in VERDICTS:
                item = {"verdict": V_UNMEASURED, "value": e.get("value"), "line": e.get("line"),
                        "detail": f"判定の語が不正: {verdict!r}"}
            elif verdict == V_PASS and (e.get("value") is None or e.get("line") is None):
                item = {"verdict": V_UNMEASURED, "value": e.get("value"), "line": e.get("line"),
                        "detail": "合格だが、測った値か線の値が無い"}
        items.append({"id": iid, **item})
    verdicts = [it["verdict"] for it in items]
    overall = V_PASS if all(v == V_PASS for v in verdicts) else (V_FAIL if V_FAIL in verdicts else V_UNMEASURED)
    return {
        "overall": overall,
        "exit_code": 0 if overall == V_PASS else 1,
        "reason": reason,
        "counts": {v: verdicts.count(v) for v in VERDICTS},
        "elapsed_sec": elapsed_sec,
        "items": items,
        "extra_ids": extra_ids,
        "info": info,
        "notes": notes or {},
    }


class SelfTestBench:
    """自己試験の素材の配りと、結果の受け取り・書き出し（`python -m app.main --selftest <フォルダ>`）。

    - 渡されたフォルダ（4 本の WAV と meta.json）は、読むだけ。このフォルダへは何も書かない
    - 人工の音 4 本・比べる相手の元の曲は、メモリーの中で作って配る（ファイルを作らない）
    - 結果は `result_path` の 1 つの JSON へ、一度だけ書く（`finalize`）。書く前に必ず `build_result` を通す
    - `finalize` を呼ぶ道は 3 つ（画面の結果・時間切れ・窓が閉じられた）。最初の 1 回だけが効く"""

    def __init__(self, stems_dir: Path | str, result_path: Path | str, *, song: Path | str | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        cfg = config.load()
        self.cfg = cfg["selftest"]
        self.rate = cfg["audio"]["sample_rate"]
        self.stems_dir = Path(stems_dir)
        self.result_path = Path(result_path)
        self.song = Path(song) if song else config.REPO_ROOT / cfg["tests"]["song"]
        self.job = self.cfg["job"]
        self.synth_frames = self.cfg["synth_sec"] * self.rate
        self.cut_start = self.cfg["cut_start_sec"] * self.rate
        self.cut_frames = self.cfg["cut_length_sec"] * self.rate
        self._clock = clock
        self._t0 = clock()
        self._lock = threading.RLock()
        self._cache: dict[str, Any] = {}
        self.notes: dict[str, Any] = {}
        self.finished = threading.Event()
        self.result: dict | None = None
        self.exit_code = 1  # 結果が書けるまでは 1（書けて全部合格のときだけ 0 になる）

    # ------------------------------------------------------------------ 素材
    def real_file(self, name: str):  # noqa: ANN201
        """渡されたフォルダの 5 ファイル（4 本の WAV と meta.json）の 1 つを開く。名前が 5 つのどれかのときだけ。"""
        if name not in RESULT_FILES:
            return None
        try:
            return open(self.stems_dir / name, "rb")  # noqa: SIM115  呼ぶ側が閉じる
        except OSError:
            return None

    def syn_bytes(self, name: str) -> tuple[bytes, str] | None:
        """人工の音 4 本（<名前>.wav）と、その meta.json。(中身, 型)。"""
        if name == META_NAME:
            meta = {"samples": self.synth_frames, "sample_rate": self.rate, "synthetic": True}
            return json.dumps(meta).encode("utf-8"), RESULT_TYPES[".json"]
        for p, part in enumerate(STEM_NAMES):
            if name == f"{part}.wav":
                key = f"syn:{part}"
                with self._lock:
                    if key not in self._cache:
                        data = synth_samples(p, self.synth_frames, self.cfg["synth_ramp_bits"], self.cfg["synth_right_div"])
                        self._cache[key] = wav_bytes(data, self.rate)
                return self._cache[key], RESULT_TYPES[".wav"]
        return None

    def mix_cut_bytes(self) -> bytes | None:
        """比べる相手の元の曲（元の曲を読み直して、60 秒目から 3 秒。既定の素材は MP3）。曲が無い・読めない・短いときは None（理由は notes）。
        4 本の和からは作らない。読み方は分離のときと同じ `stemcore.decode.decode_audio`。"""
        with self._lock:
            if "mix" not in self._cache:
                try:
                    dec = decode_audio(self.song)
                    cut = dec.samples[self.cut_start:self.cut_start + self.cut_frames]
                    if cut.shape[0] != self.cut_frames:
                        raise ValueError(f"曲が短い: 切り出せたのは {cut.shape[0]} サンプル（要る数 {self.cut_frames}）")
                    self._cache["mix"] = wav_bytes(cut, self.rate)
                except (StemError, ValueError, OSError) as e:
                    self._cache["mix"] = None
                    self.notes["mix_cut_error"] = f"{type(e).__name__}: {e}"
            return self._cache["mix"]

    def _real_info(self) -> dict:
        """渡されたフォルダの 4 本から、Python が WAV を読み直して取った抜き取りの値（S2-1 の「Python が書いた値」）。"""
        out: dict[str, Any] = {}
        for name in STEM_NAMES:
            path = stem_path(self.stems_dir, name)
            try:
                info = sf.info(str(path))
                frames = int(info.frames)
                picks = sorted({i for i in self.cfg["pick_frames"] if 0 <= i < frames} | {frames - 1})
                samples = []
                for i in picks:
                    data, _ = sf.read(str(path), start=i, stop=i + 1, dtype="float32", always_2d=True)
                    samples.append({"i": i, "l": float(data[0, 0]), "r": float(data[0, 1])})
                out[name] = {"frames": frames, "bytes": path.stat().st_size, "subtype": info.subtype, "samples": samples}
            except Exception as e:  # noqa: BLE001  読めない 1 本が全体を落とさない。画面は「測れなかった」にする
                out[name] = {"error": f"{type(e).__name__}: {e}"}
        return out

    def info(self) -> dict:
        """画面が最初に取る一式（`selftest/info.json`）。URL は、合言葉の後ろ（`/<token>/` の次）からの相対。"""
        with self._lock:
            if "info" not in self._cache:
                job = self.job
                self._cache["info"] = {
                    "job": job,
                    "sample_rate": self.rate,
                    "parts": list(STEM_NAMES),
                    "items": list(SELFTEST_ITEMS),
                    "syn_frames": self.synth_frames,
                    "cut_start": self.cut_start,
                    "cut_frames": self.cut_frames,
                    "ramp_scale": 2 ** self.cfg["synth_ramp_bits"],
                    "right_div": self.cfg["synth_right_div"],
                    "deadline_sec": self.cfg["deadline_sec"],
                    "bases": {SELFTEST_REAL: f"selftest/{SELFTEST_REAL}/", SELFTEST_SYN: f"selftest/{SELFTEST_SYN}/"},
                    "mix_cut": "selftest/mix_cut.wav",
                    "report": "api/selftest_report",
                    "real": self._real_info(),
                }
            return self._cache["info"]

    # ------------------------------------------------------------------ 結果
    def submit(self, body: dict) -> bool:
        """画面が測り終えた結果を受け取り、書き出す。最初の 1 回だけ受け付ける（2 回目以降・時間切れの後は False）。
        書けたら True（その時点で結果のファイルが在る）。書けなかったら False（終了コードは 1 のまま）。"""
        with self._lock:
            if self.finished.is_set():
                return False
            return self.finalize("reported", body)["written"]

    def finalize(self, reason: str, posted: Any = None) -> dict:  # noqa: ANN401
        """結果を `build_result` に通して 1 回だけ書く。2 回目以降は、最初の結果をそのまま返す。
        書けなかったときは終了コードを 1 のままにし、書けなかったことを返す（"written": False）。"""
        with self._lock:
            if self.finished.is_set():
                return {"written": False, "result": self.result}
            result = build_result(posted, reason, notes=dict(self.notes), elapsed_sec=round(self._clock() - self._t0, 3))
            written = False
            try:
                self._write(result)
                written = True
            except OSError as e:
                result["notes"]["write_error"] = f"{type(e).__name__}: {e}"
            self.result = result
            self.exit_code = result["exit_code"] if written else 1
            self.finished.set()
            return {"written": written, "result": result}

    def _write(self, result: dict) -> None:
        """別の名前で書いてから名前を替える（書きかけの結果のファイルは出来ない）。"""
        self.result_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.result_path.with_name(self.result_path.name + ".tmp")
        tmp.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.result_path)


# 設定の窓の経路（自己試験の起動では出さない。使う人の設定を読まない）
ROUTE_SETTINGS = "settings"
ROUTE_SETTINGS_PICK = "settings_pick"
SETTINGS_KEYS = (settings.KEY_MUSIC_DIR, settings.KEY_EXPORT_DIR)


class AppServer:
    """配信口。`start()` で 127.0.0.1 の空いた番号を取って待ち受け、`stop()` で止める。"""

    def __init__(self, manager: JobManager, *, web_dir: Path | str | None = None,
                 picker: Callable[[], str | None] | None = None, token: str | None = None,
                 selftest: SelfTestBench | None = None, features: FeatureGate | None = None,
                 export: ExportManager | None = None,
                 export_dir: Callable[[], str | None] | None = settings.export_dir,
                 memory: MemoryStore | None = None, library: Library | None = None,
                 playlist: PlaylistStore | None = None, play_order: PlayOrder | None = None) -> None:
        cfg = config.load()["server"]
        self.manager = manager
        # 分離済みの曲の一覧（P2-6a）。置き場は親の cache_root と同じ物、記録は親の記録へ。試験は作った物を渡す
        self.library = library if library is not None else Library(manager.cache_root, log=manager.log.write)
        if playlist is None:
            # 毎回空から始める。前の版が自動で残した列は、名前を付けた一覧として移しておく
            # （自己試験は、使う人の物を動かさない）
            max_items = config.load()["app"]["playlist_max_items"]
            if selftest is None:
                migrate_previous(max_items, log=manager.log)
            playlist = PlaylistStore.session(max_items, log=manager.log)
        self.playlist = playlist
        self.play_order = play_order if play_order is not None else PlayOrder(history_max=self.playlist.max_items)
        self._playlist_lock = threading.Lock()
        # 列から曲を開く頼み（playlist_go・playlist_select）を 1 つずつ通す錠。列の錠（_playlist_lock）とは別:
        # 曲を開く間（元の曲を読むので長い）も、列を見る口・編集の口は止めない。取る順は、この錠 → 親の錠／列の錠
        self._playlist_open_lock = threading.Lock()
        self._playlist_rev = 0
        self._playlist_seq = 0
        # 状態の返事の playlist（rev・seq・picking・last_pick・file）を 1 つの時点の値にする短い錠。
        # この中では、ファイル・窓・指紋・ほかの錠を待たない（選ぶ窓の錠を放すのは、待たない操作）
        self._state_lock = threading.Lock()
        self._multi_picker: Callable[[], list[str]] | None = None
        self._playlist_pick_lock = threading.Lock()
        # まとめて足した直近の結果（状態の返事の last_pick）。書くのは _playlist_pick_lock を持つ間だけで、置いた辞書は書き換えない
        self._playlist_last_pick: dict | None = None
        # 名前を付けた一覧。書くのは _playlist_pick_lock を持つ間だけ。_list_file は (ファイルのパス, その時の列, 指紋) を丸ごと置き換える。
        # 指紋は、最後に読んだか書いた時の中身の物。None なら、在るファイルを黙って書き替えない
        self._list_save_dialog: Callable[[str, str], str | None] | None = None
        self._list_open_dialog: Callable[[str], str | None] | None = None
        self._list_file: tuple[Path, list[dict], str | None] | None = None
        self._list_dir: Path | None = None
        self._list_last: dict | None = None
        # 状態の返事の dirty を決める、公開した列の写し。丸ごと置き換え、中は書き換えない
        try:
            self._shown_items: list[dict] = self.playlist.items()
        except Exception:  # noqa: BLE001  列が読めなくても、起動は止めない
            self._shown_items = []
        # 右の画面で開いた曲を列へ足す、後ろの係（頼まれた順に 1 つずつ）
        self._auto_lock = threading.Lock()
        self._auto_queue: deque = deque()
        self._auto_thread: threading.Thread | None = None
        self._auto_stopped = False
        self._auto_epoch = 0   # stop のたびに進める。前の番号の頼みは足さない
        self._tags_lock = threading.Lock()
        self._tags_tried: set[tuple] = set()   # タグの読みを後ろで始めた曲のファイル（パス・大きさ・更新の時刻。同じ物を取るたびに読み直しの係を起こさない）
        self._tags_thread: threading.Thread | None = None
        # 音量・位置の覚え（P2-5）。試験は作った物（置き場は tmp_path）を渡す。読めなくても例外は出ない（「保存なし」）
        self.memory = memory if memory is not None else MemoryStore.from_config(log=manager.log)
        self._memory_key_lock = threading.Lock()
        self._memory_key_cache: tuple[tuple[int, str], str | None] | None = None  # ((ジョブの番号, 結果のフォルダ), 鍵)。ジョブごとに 1 回だけ読む
        # 機能の口と書き出しの管理は、ここで 1 つずつ作る（ExportManager は作った時に親へ知らせの先を足し、外す口は無いので、2 つ作らない）。
        # 保存の窓は、窓の側が後から `set_saver` で渡す。試験は作った物を渡してよい
        self.features = features if features is not None else FeatureGate()
        # 保存の窓の始めの場所の「設定で決めた書き出し先」は、読む口（既定は設定のファイルを読む物。試験は差し替える）を渡す
        self.export = export if export is not None else ExportManager(manager, self.features, export_dir=export_dir)
        self.selftest = selftest  # 自己試験の起動のときだけある。無ければ、selftest の経路はどれも 404
        self.web_dir = Path(web_dir) if web_dir else config.REPO_ROOT / cfg["web_dir"]
        self.picker = picker
        self._folder_picker: Callable[[str | None], str | None] | None = None
        self._settings_lock = threading.Lock()  # フォルダを選ぶ窓は、同時に 1 つ
        self._closing = False
        self.token = token or secrets.token_urlsafe(cfg["token_bytes"])
        self._cfg = cfg
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._index_lock = threading.Lock()
        self._index_cache: tuple | None = None  # (元のファイルの印, 使った辞書, 出す中身)。同じ間は入れ替えをやり直さない

    # ------------------------------------------------------------------ 起こす・止める
    def start(self) -> str:
        """待ち受けを始め、画面の入口の URL を返す。"""
        with self._auto_lock:
            self._auto_stopped = False
        self._closing = False
        self._httpd = ThreadingHTTPServer((HOST, 0), self._make_handler())
        self._thread = threading.Thread(target=self._httpd.serve_forever, args=(self._cfg["poll_sec"],), daemon=True, name="app-server")
        self._thread.start()
        self.manager.log.write("server_start", port=self.port)  # 合言葉は記録に書かない
        return self.url

    def set_saver(self, fn: Callable[[str, str, str | None], str | None] | None) -> None:
        """保存の窓（窓の側が持つ）を書き出しの管理へ渡す。"""
        self.export.set_saver(fn)

    def set_folder_picker(self, fn: Callable[[str | None], str | None] | None) -> None:
        self._folder_picker = fn

    def set_multi_picker(self, fn: Callable[[], list[str]] | None) -> None:
        self._multi_picker = fn

    def set_list_dialogs(self, save: Callable[[str, str], str | None] | None,
                         open: Callable[[str], str | None] | None) -> None:  # noqa: A002
        self._list_save_dialog = save
        self._list_open_dialog = open

    def begin_close(self) -> None:
        """窓が閉じ始めた合図。後始末（stop）より前に来る。これより後は、設定を保存しない。"""
        self._closing = True

    def stop(self) -> None:
        self._closing = True
        with self._auto_lock:
            self._auto_stopped = True
            self._auto_epoch += 1
            self._auto_queue.clear()
        try:
            self.export.stop()  # 書き出しをやめて待つ。配信口を止める前（親の shutdown → 終了より前）。失敗しても配信口は止める
        finally:
            httpd, self._httpd = self._httpd, None
            if httpd is not None:
                httpd.shutdown()
                httpd.server_close()
            if self._thread is not None:
                self._thread.join(self._cfg["request_timeout_sec"])
                self._thread = None

    @property
    def port(self) -> int:
        assert self._httpd is not None, "start() の前"
        return self._httpd.server_address[1]

    @property
    def base_url(self) -> str:
        return f"http://{HOST}:{self.port}/{self.token}/"

    @property
    def url(self) -> str:
        return self.base_url + f"app/{INDEX_NAME}"

    # ------------------------------------------------------------------ 返事の中身
    def _state_reply(self) -> dict:
        """問い合わせの返事: 親の `snapshot()`（state・job・error・notice・select_id・progress）に、曲の名前（name）を足す。
        name は、選曲の番号が同じ間の「選んだ曲」の名前（拡張子なし）。曲なし（A）では None。"""
        mgr = self.manager
        snap = mgr.snapshot()
        name = None
        source_kind = None
        with mgr.lock:
            if snap["state"] != STATE_A and mgr.select_id == snap["select_id"] and mgr.selected_path is not None:
                name = mgr.selected_path.stem   # 画面の題は拡張子なし（Sample Song.mp3 -> Sample Song。a.b.mp3 -> a.b）
            rec = mgr.current
            if snap["state"] in SERVED_STATES and rec is not None and rec.job == snap["job"]:
                source_kind = mgr.current_kind()
        snap["name"] = name
        snap["source_kind"] = source_kind
        # 錠の外で足す。どちらも書き出しの小さい錠だけを取り、混ぜや保存の窓を待たない（状態の問い合わせは 1 秒に 4 回来る）
        snap["features"] = self.features.snapshot()
        snap["export"] = self.export.snapshot()
        snap["memory"] = self._memory_reply(snap["state"], snap["job"])
        # 列の一覧が分離済みのフォルダを数えている間も、状態の返事は待たせない（列の錠は取らない）
        snap["playlist"] = self._playlist_state()
        return snap

    def _playlist_state(self) -> dict:
        """状態の返事の playlist。まとめて読むので、途中の値は混ざらない。"""
        with self._state_lock:
            reply = {"rev": self._playlist_rev, "seq": self._playlist_seq,
                     "picking": self._playlist_pick_lock.locked(), "last_pick": self._playlist_last_pick}
            bound, items, last = self._list_file, self._shown_items, self._list_last
        dirty = bool(items) if bound is None else items != bound[1]
        reply["file"] = {"name": None if bound is None else bound[0].stem, "dirty": dirty, "last": last}
        return reply

    def _memory_reply(self, state: str, job: int | None) -> dict:
        """状態の返事の `memory`: `{"key": 曲の鍵 or None, "prefs": {...}, "song": {...} or None}`。
        鍵は、状態が D・R の時だけ、今のジョブの結果の `meta.json` の `source.sha256`（曲の中身の SHA-256）。取れなければ None（曲の記録は付けない）。
        好み（prefs）は、状態が何でも付ける（起動時の復元のため）。例外は外へ出さない。"""
        key = self._memory_key(state, job)
        try:
            got = self.memory.snapshot(key)
            prefs, song = got["prefs"], got["song"]
        except Exception as e:  # noqa: BLE001  覚えが読めなくても、状態の返事は止めない
            self.manager.log.write("memory_snapshot_failed", error=repr(e))
            prefs, song = {}, None
        return {"key": key, "prefs": prefs, "song": song}

    def _memory_key(self, state: str, job: int | None) -> str | None:
        """今のジョブの曲の鍵。ジョブごとに 1 回だけ読んで覚える（問い合わせは 1 秒に 4 回来る）。読めない・形が悪い → None（これも覚える）。"""
        if state not in SERVED_STATES or job is None:
            return None
        mgr = self.manager
        with mgr.lock:
            rec = mgr.current
            if mgr.state not in SERVED_STATES or rec is None or rec.job != job or rec.result_dropped:
                return None
            ident = (rec.job, str(rec.out_dir))
            out_dir = Path(rec.out_dir)
        with self._memory_key_lock:
            hit = self._memory_key_cache
            if hit is not None and hit[0] == ident:
                return hit[1]
        key: str | None = None
        try:
            meta = json.loads((out_dir / META_NAME).read_text(encoding="utf-8"))
            key = normalize_key(meta["source"]["sha256"])
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            key = None
        with self._memory_key_lock:
            self._memory_key_cache = (ident, key)
        return key

    def _open_result_file(self, job: int, name: str):  # noqa: ANN202
        """今のジョブが D・R で、番号が一致し、結果の種類で許された名前のファイルを開く。
        状態の確かめと開くことは、錠の中で一緒に行う（確かめた後に状態が替わって別の結果が出ることを防ぐ）。"""
        mgr = self.manager
        mgr.snapshot()  # D の時間切れ（→A）を先に見る
        with mgr.lock:
            rec = mgr.current
            if mgr.state not in SERVED_STATES or rec is None or rec.job != job or rec.result_dropped:
                return None
            if name not in RESULT_FILES_BY_KIND.get(rec.kind, ()):
                return None
            try:
                return open(Path(rec.out_dir) / name, "rb")  # noqa: SIM115  呼ぶ側が閉じる
            except OSError:
                return None

    def _web_file(self, name: str) -> Path | None:
        """画面の部品の置き場の直下にある、名前が一字一句同じファイル（拡張子が WEB_TYPES にある物）。
        一覧にある名前との完全一致で選ぶので、上の階へ抜けるパス・末尾の点や空白・大文字小文字違いは当たらない。"""
        if Path(name).suffix not in WEB_TYPES:
            return None
        try:
            names = {p.name for p in self.web_dir.iterdir() if p.is_file()}
        except OSError:
            return None
        return self.web_dir / name if name in names else None

    def _index_bytes(self, path: Path) -> bytes:
        """index.html を、辞書で入れ替えた物（`render_index`）にして返す。元のファイルと辞書が同じ間は、前に作った物を返す
        （辞書のファイルも、入れ替えも、出すたびにやり直さない）。元のファイルが読めなければ OSError。"""
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
        cat = i18n.active()
        with self._index_lock:
            hit = self._index_cache
            if hit is not None and hit[0] == stamp and hit[1] is cat:
                return hit[2]
        data = render_index(path.read_text(encoding="utf-8")).encode("utf-8")
        with self._index_lock:
            self._index_cache = (stamp, cat, data)
        return data

    def _selftest_get(self, rest: list[str]):  # noqa: ANN202
        """自己試験の素材の経路。返すのは (中身の入れ物, 型, 大きさ)。経路が無い・素材が無いときは None。
        入れ物は、開いたファイルか、メモリーの中身（bytes）。"""
        bench = self.selftest
        if bench is None or not rest or rest[0] != "selftest":
            return None
        tail = rest[1:]
        if tail == ["info.json"]:
            data = json.dumps(bench.info(), ensure_ascii=False).encode("utf-8")
            return data, JSON_TYPE, len(data)
        if tail == ["mix_cut.wav"]:
            data = bench.mix_cut_bytes()
            return None if data is None else (data, RESULT_TYPES[".wav"], len(data))
        # selftest/<real|syn>/stems/<ジョブの番号>/<名前>。番号は、設定の 1 つだけ（10 進の数字の書き方も 1 通り）
        if len(tail) == 4 and tail[1] == "stems" and tail[2] == str(bench.job) and tail[0] in (SELFTEST_REAL, SELFTEST_SYN):
            if tail[0] == SELFTEST_REAL:
                fh = bench.real_file(tail[3])
                if fh is None:
                    return None
                return fh, RESULT_TYPES[Path(tail[3]).suffix], os.fstat(fh.fileno()).st_size
            got = bench.syn_bytes(tail[3])
            return None if got is None else (got[0], got[1], len(got[0]))
        return None

    # ------------------------------------------------------------------ 既定のフォルダの設定
    @staticmethod
    def _settings_reply() -> dict:
        return {key: settings.folder_state(key) for key in SETTINGS_KEYS}

    def _settings_pick(self, body: dict | None) -> dict:
        reason = self._change_folder(body)
        return {"accepted": reason is None, "reason": reason, "settings": self._settings_reply()}

    def _change_folder(self, body: dict | None) -> str | None:
        """フォルダを選ばせて保存する。戻り値は断る理由（受けたら None）。"""
        key = body.get("key") if body is not None else None
        if key not in SETTINGS_KEYS:
            return BAD_REQUEST
        if not self._settings_lock.acquire(blocking=False):
            return "busy"
        try:
            if self._closing:
                return "closing"
            if self._folder_picker is None:
                return "pick_failed"
            try:
                current = settings.folder_state(key)
                chosen = self._folder_picker(current["path"] if current["found"] else settings.user_music_dir())
                # 結果の 4 本や控えのフォルダを書き出し先にすると、書き出しがいつも断られる
                managed = bool(chosen) and key == settings.KEY_EXPORT_DIR and self.export._in_managed_dir(Path(chosen))
            except Exception as e:  # noqa: BLE001
                self.manager.log.write("folder_pick_failed", error=repr(e))
                return "pick_failed"
            if self._closing:  # 閉じている途中に設定だけ変わると、使う人には分からない
                return "closing"
            if not chosen:
                return "dialog_cancelled"
            if managed:
                return "in_managed_dir"
            try:
                settings.save_dir(key, chosen)
            except OSError as e:
                self.manager.log.write("settings_write_failed", error=repr(e))
                return "write_failed"
            return None
        finally:
            self._settings_lock.release()

    # ------------------------------------------------------------------ POST の受け口
    def _post(self, route: str, body: dict) -> bool:
        mgr = self.manager
        if route == "selftest_report":
            return self.selftest is not None and self.selftest.submit(body)
        if route == "pick":
            if self.picker is None:
                return False
            picked = self.picker()
            accepted = bool(picked) and bool(mgr.select(picked)["accepted"])
            if accepted:
                self.note_song(picked)
            return accepted
        if route == "start":
            sid = body.get("select_id")
            return _is_int(sid) and mgr.start(sid)  # select_id を欠いた「分離」は受けない（H3）
        if route == "cancel":
            job = body.get("job")
            return _is_int(job) and mgr.cancel(job)
        if route == ROUTE_MEMORY_SAVE:
            # 値の検査は覚えの部品（読む時と同じ関数）が行う。書けない・形が悪い → 偽（500 にしない）。状態・epoch には触らない
            try:
                return bool(self.memory.save(body.get("key"), body.get("song"), body.get("prefs"), body.get("order")))
            except Exception as e:  # noqa: BLE001  部品が握りつぶすはずだが、配信の係を落とさない
                mgr.log.write("memory_save_failed", error=repr(e))
                return False
        # load_report: 値の検査と捨てた記録は、親（report_load）が行う
        msg = body.get("message")
        msg = msg[: self._cfg["message_max_chars"]] if isinstance(msg, str) else None
        return bool(mgr.report_load(body.get("job"), body.get("ok"), msg))

    def _play_original(self, body: dict | None) -> dict:
        sid = body.get("select_id") if body is not None else None
        if not _is_int(sid):
            return {"accepted": False, "reason": BAD_REQUEST}
        mgr = self.manager
        with mgr.lock:
            if mgr.state != STATE_S:
                return {"accepted": False, "reason": "state"}
            if sid != mgr.select_id:
                return {"accepted": False, "reason": "stale"}
            path = mgr.selected_path
        reply = mgr.open_original(path)
        return {"accepted": reply["accepted"], "reason": reply["reason"]}

    def _reselect(self, body: dict | None) -> dict:
        job = body.get("job") if body is not None else None
        if not _is_int(job):
            return {"accepted": False, "reason": BAD_REQUEST}
        mgr = self.manager
        with mgr.lock:
            if mgr.state != STATE_R:
                return {"accepted": False, "reason": "state"}
            rec = mgr.current
            if rec is None or job != rec.job:
                return {"accepted": False, "reason": "stale"}
            if mgr.current_kind() != KIND_ORIGINAL:
                return {"accepted": False, "reason": "not_original"}
            path = mgr.selected_path
            if path is None:
                return {"accepted": False, "reason": "state"}
        reply = mgr.select(path)
        return {"accepted": reply["accepted"], "reason": reply["reason"]}

    def _export_post(self, route: str, body: dict) -> tuple[bool, str | None]:
        """書き出しの 4 経路。呼ぶのは `ExportManager` の入口だけ（口に聞くのも、値の検査も、そちらが行う）。戻り値 (受けたか, 断る理由)。"""
        ex = self.export
        if route == ROUTE_EXPORT_PICK:
            return ex.pick(body.get("job"), body.get("format"))
        if route == ROUTE_EXPORT_START:
            if body.get("range") is None:   # 範囲なし（省く・null）は、今までと同じ呼び方（3 つの引数）
                return ex.start(body.get("job"), body.get("format"), body.get("mix"))
            return ex.start(body.get("job"), body.get("format"), body.get("mix"), body["range"])
        if route == ROUTE_EXPORT_REVEAL:
            return ex.reveal(body.get("job"))  # 開く相手は、書き出しの管理が覚えているパスだけ（中身のパスの文字は読まない）
        return ex.cancel(), None  # ROUTE_EXPORT_CANCEL

    # ------------------------------------------------------------------ 分離済みの曲の一覧（P2-6a）
    def _library_reply(self) -> dict:
        """`GET api/library` の返事。まず名前だけの一覧（覚えているタグだけ使う。ffmpeg を待たない）を返し、
        まだ読んでいない曲名は後ろの係が 1 曲ずつ読む。`tags_pending` は「曲名がこの後に替わりうる」。例外は外へ出さない。"""
        with self._tags_lock:   # 一覧を作り始める前に、係が動いていたか（作っている間に終わると、この返事の曲名は古いかもしれない）
            reading = self._tags_thread is not None and self._tags_thread.is_alive()
        try:
            listing = self.library.list_songs(read_tags=False)
        except Exception as e:  # noqa: BLE001  一覧が出せなくても、起動も曲を開く道も止めない
            self.manager.log.write("library_list_failed", error=repr(e))
            return {"items": [], "count": 0, "total_bytes": 0, "warn_bytes": 0, "warn": False,
                    "tags_pending": False, "failed": True}
        listing["tags_pending"] = self._kick_tag_read(listing.pop("unread_tags")) or reading
        listing["failed"] = False
        return listing

    def _kick_tag_read(self, unread: list[tuple]) -> bool:
        """読んでいない曲名があり、係が動いていなければ、後ろの係を 1 本起こす。曲名が後で替わりうる間は真。
        一度始めた曲のファイルは、もう起こし直さない（取るたびに係が増えない・終わった後に読む物が無ければ偽に戻る）。
        ファイルが書き換えられたら（大きさか更新の時刻が替わる）、別の物として読み直す。"""
        with self._tags_lock:
            alive = self._tags_thread is not None and self._tags_thread.is_alive()
            fresh = [key for key in unread if key not in self._tags_tried]
            if fresh and not alive:
                self._tags_tried.update(fresh)
                self._tags_thread = threading.Thread(target=self._read_tags, daemon=True, name="library-tags")
                self._tags_thread.start()
                return True
            return alive or bool(fresh)

    def _read_tags(self) -> None:
        try:
            self.library.refresh_tags()
        except Exception as e:  # noqa: BLE001  読めなくても、曲名はファイルの名前のまま出る
            self.manager.log.write("library_tags_failed", error=repr(e))

    def _library_open(self, body: dict) -> dict:
        """一覧から開く。受けるのは名前だけ。分離は起こさない（親の `open_cached` が決める）。"""
        if "name" not in body:
            return {"accepted": False, "reason": BAD_REQUEST}
        res = self.manager.open_cached(body.get("name"))
        if res.get("accepted"):
            self._note_library_song(body.get("name"))
        return {"accepted": bool(res.get("accepted")), "reason": res.get("reason")}

    def _library_delete(self, body: dict) -> dict:
        """1 件の分離結果を消す。受けるのは名前（id）と指紋（key）だけ（パス・ほかの項目は読まない）。
        親の状態の確かめと消すは、錠の中で一緒に行う（取ってから消すまでの間に状態が動かないように）。
        形の正しい頼みは、消す処理が例外で抜けた時も含めて、処理の後に列の変更の番号を進める。"""
        if "id" not in body or "key" not in body:
            return {"accepted": False, "reason": BAD_REQUEST}
        cache_id, key = body["id"], body["key"]
        valid = (isinstance(cache_id, str) and normalize_library_key(cache_id) == cache_id
                 and (key is None or normalize_library_key(key) is not None))
        try:
            return self._library_delete_locked(body)
        finally:
            if valid:
                self._advance_playlist_seq()

    def _library_delete_locked(self, body: dict) -> dict:
        mgr = self.manager
        with mgr.lock:
            res = self.library.delete(body.get("id"), body.get("key"), **mgr.delete_guard())
        if res.get("ok"):
            return {"accepted": True, "reason": None, "bytes": res.get("bytes"), "files": res.get("files")}
        reply: dict[str, Any] = {"accepted": False, "reason": res.get("reason")}
        if "left" in res:
            reply["deleted"] = res.get("deleted")   # 途中で止まった時の、消せた数
            reply["left"] = res["left"]   # 消す予定だったのに消していない名前（ファイルの名前だけ。パスは返さない）
        return reply

    def _library_post(self, route: str, body: dict | None) -> dict:
        if body is None:
            self.manager.log.write("server_post_refused", route=route, reason="bad_body")
            return {"accepted": False, "reason": BAD_REQUEST}
        return self._library_open(body) if route == ROUTE_LIBRARY_OPEN else self._library_delete(body)

    def _playlist_reply(self) -> dict:
        with self._playlist_lock:
            reply = {"rev": self._playlist_rev, "max": self.playlist.max_items, "failed": False, "items": []}
            try:
                items = self.playlist.items()
                # 曲名を読む係（ffmpeg）は起こさない: 引数を省いた既定が read_tags=False（一覧の経路の呼び出しと、字面を分けてある。
                # tests/test_server_library.py の変異が、一覧の経路の 1 か所だけを替えるため）
                listing = self.library.list_songs()
                ready = {row["key"] for row in listing["items"] if row["valid"]}
                mgr = self.manager
                with mgr.lock:
                    state = mgr.state
                    job = mgr.current.job if mgr.current is not None else None
                current_key = self._memory_key(state, job)
                reply["items"] = [
                    {"key": item["key"], "title": item["title"],
                     "status": "ready" if item["key"] in ready else self._playlist_source_status(item["path"]),
                     "current": item["key"] == current_key}
                    for item in items
                ]
            except Exception as e:
                self.manager.log.write("server_error", route="playlist", error=repr(e))
                reply["failed"] = True
        return reply

    @staticmethod
    def _playlist_source_status(path: str) -> str:
        try:
            return "needs_split" if Path(path).is_file() else "missing"
        except Exception:
            return "missing"

    def _playlist_parent(self) -> tuple[str, int | None]:
        mgr = self.manager
        with mgr.lock:
            current = mgr.current
            return mgr.state, current.job if mgr.state == STATE_R and current is not None else None

    def _playlist_nav(self) -> dict:
        with self._playlist_lock:
            reply = {"rev": self._playlist_rev, "failed": False,
                     "nav": {mode: dict.fromkeys(PLAYLIST_DIRECTIONS, False) for mode in MODES}}
            try:
                state, job = self._playlist_parent()
                if state in PLAYLIST_OPEN_STATES:
                    current_key = self._memory_key(state, job) if state == STATE_R else None
                    keys = [item["key"] for item in self.playlist.items()]
                    reply["nav"] = {
                        mode: {direction: self.play_order.peek(keys, current_key, direction, mode)
                               for direction in PLAYLIST_DIRECTIONS}
                        for mode in MODES
                    }
            except Exception as e:
                self.manager.log.write("server_error", route="playlist_nav", error=repr(e))
                reply["failed"] = True
            return reply

    def _open_playlist_item(self, item: dict) -> dict:
        # 一覧の順で最初に見つかった有効な結果を使う。開く間は列も親も施錠しない。
        for row in self.library.list_songs()["items"]:
            if row["valid"] and row["key"] == item["key"]:
                result = self.manager.open_cached(row["id"])
                break
        else:
            path = item["path"]
            if self._playlist_source_status(path) == "missing":
                return {"accepted": False, "reason": "missing"}
            result = self.manager.open_original(path)
        return {"accepted": result["accepted"], "reason": result["reason"]}

    def _advance_playlist_seq(self) -> None:
        # go と delete は別の錠で動く。番号の加算だけを直列にする。
        with self._state_lock:
            self._playlist_seq += 1

    def _publish_playlist(self, rev_step: int) -> None:
        """呼び出し元が列の錠を持つ。いまの列の写しと版を、まとめて公開する。"""
        try:
            items = self.playlist.items()
        except Exception as e:  # noqa: BLE001  列は変わっているので、版は進める（写しは古いまま）
            self.manager.log.write("server_error", route="playlist", error=repr(e))
            items = None
        with self._state_lock:
            if items is not None:
                self._shown_items = items
            self._playlist_rev += rev_step

    def _playlist_go(self, body: dict | None) -> dict:
        reply = {"accepted": False, "reason": BAD_REQUEST, "action": None, "key": None}
        if (not isinstance(body, dict) or body.get("dir") not in PLAYLIST_DIRECTIONS
                or body.get("from") not in ("ended", "button") or "job" not in body
                or (body["job"] is not None and not _is_int(body["job"])) or "mode" not in body):
            return reply

        # 列から曲を開く頼みは、状態の確かめから開き終わるまでを、1 つずつ通す（_playlist_open_lock）。
        # 同じ「次へ」がほぼ同時に 2 つ届いても、2 つ目は、1 つ目が開いた後の状態（D か、別のジョブ）を見て断られる。
        # これが無いと、2 つとも古いジョブで確かめを通り、2 つ目が別の曲を決めて開く（頼んでいない曲が開く）
        with self._playlist_open_lock:
            state, job = self._playlist_parent()
            if state not in PLAYLIST_OPEN_STATES:
                return dict(reply, reason="state")
            if body["job"] != job or (state == STATE_R and job is None):
                return dict(reply, reason="job_mismatch")
            current_key = self._memory_key(state, job) if state == STATE_R else None
            decide_started = False
            try:
                with self._playlist_lock:
                    items = {item["key"]: item for item in self.playlist.items()}
                    keys = list(items)
                    decide_started = True
                    decision = self.play_order.decide(keys, current_key, body["dir"], body["from"], body["mode"])
                action = decision["action"]
                if action == "stop":
                    return dict(reply, reason="end", action=action)
                if action == "same":
                    return dict(reply, accepted=True, reason=None, action=action, key=current_key)
                key = decision["key"]
                opened = self._open_playlist_item(items[key])
                return dict(opened, action="open" if opened["accepted"] else "stop", key=key)
            finally:
                if decide_started:
                    self._advance_playlist_seq()

    def _playlist_select(self, body: dict | None) -> dict:
        if not isinstance(body, dict) or "key" not in body:
            return {"accepted": False, "reason": BAD_REQUEST}
        with self._playlist_open_lock:   # 「次へ・前へ」と同じ錠（開いている最中の頼みと、順に通す）
            state, _ = self._playlist_parent()
            if state not in PLAYLIST_OPEN_STATES:
                return {"accepted": False, "reason": "state"}
            key = body["key"]
            with self._playlist_lock:
                item = next((row for row in self.playlist.items() if row["key"] == key), None)
            if item is None:
                return {"accepted": False, "reason": "not_found"}
            return self._open_playlist_item(item)

    def _playlist_add(self, cache_id: object, key: object) -> dict:
        found = self._library_entry(cache_id, key)
        return self.playlist.add(*found["entry"]) if found["ok"] else found

    def _library_entry(self, cache_id: object, key: object, *, check_key: bool = True) -> dict:
        """分離済みの 1 件から、列に足す (鍵, パス, 題) を作る。"""
        if not isinstance(cache_id, str):
            return {"ok": False, "reason": "not_found"}
        listing = self.library.list_songs()   # 既定が read_tags=False（上の _playlist_reply の注釈と同じ理由で、引数を省く）
        row = next((row for row in listing["items"] if row["id"] == cache_id), None)
        if row is None:
            return {"ok": False, "reason": "not_found"}
        if not check_key:
            key = row["key"]
        elif not isinstance(key, str) or normalize_key(key) is None or row["key"] != key:
            return {"ok": False, "reason": "key_mismatch"}
        if not row["valid"]:
            return {"ok": False, "reason": "invalid"}
        root = self.library.cache_root
        path = _meta_source_path(_read_meta(root / row["id"])) if root is not None else None
        if path is None:
            return {"ok": False, "reason": "invalid"}
        title = row.get("title")
        return {"ok": True, "entry": (key, path, "" if title is None else title)}

    # ------------------------------------------------------------------ 右の画面で開いた曲を、列の末尾に足す
    def note_song(self, path: str | Path) -> None:
        """開いた曲を列へ足すように頼む。指紋の計算は後ろの係がするので、すぐ戻る。例外は外へ出さない。"""
        def resolve() -> dict:
            source = stemset.describe_source(path)
            return {"ok": True, "entry": (source["sha256"], source["path"], Path(path).stem)}

        self._queue_auto_add(resolve)

    def _note_library_song(self, cache_id: object) -> None:
        self._queue_auto_add(lambda: self._library_entry(cache_id, None, check_key=False))

    def _queue_auto_add(self, resolve: Callable[[], dict]) -> None:
        try:
            with self._auto_lock:
                if self._auto_stopped:
                    return
                self._auto_queue.append((self._auto_epoch, resolve))
                if self._auto_thread is None:
                    thread = threading.Thread(target=self._run_auto_add, daemon=True, name="playlist-auto-add")
                    thread.start()
                    self._auto_thread = thread
        except Exception as e:  # noqa: BLE001  足せなくても、曲は開く
            self._log_auto_skip(f"{type(e).__name__}: {e}")

    def _run_auto_add(self) -> None:
        while True:
            with self._auto_lock:
                if not self._auto_queue:
                    self._auto_thread = None
                    return
                epoch, resolve = self._auto_queue.popleft()
            try:
                self._auto_add(epoch, resolve)
            except Exception as e:  # noqa: BLE001  指紋が読めないなど。次の曲へ進む
                self._log_auto_skip("unreadable" if isinstance(e, OSError) else f"{type(e).__name__}: {e}")

    def _auto_add(self, epoch: int, resolve: Callable[[], dict]) -> None:
        found = resolve()   # 錠を持たずに調べる
        if not found["ok"]:
            self._log_auto_skip(found["reason"])
            return
        with self._playlist_lock:
            if epoch != self._auto_epoch:
                return
            result = self.playlist.add(*found["entry"])
            if result["ok"]:
                self._publish_playlist(1)
        if not result["ok"] and result["reason"] != "duplicate":
            self._log_auto_skip(result["reason"])

    def _log_auto_skip(self, reason: str) -> None:
        try:
            self.manager.log.write("playlist_auto_add_skipped", reason=reason)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ 名前を付けた一覧（保存・開く）
    def _list_start_dir(self) -> Path:
        if self._list_dir is not None:
            return self._list_dir
        folder = list_folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:  # 作れなくても、窓は出す
            self.manager.log.write("playlist_folder_failed", error=f"{type(e).__name__}: {e}")
        return folder

    def _list_operation(self, op: str, action: Callable[[Callable[..., dict]], dict]) -> dict:
        """選ぶ窓の錠の中で action(finish) を行う。finish(返事, 結び付き) は、結び付き・列の写し・版・直近の結果（last）を
        まとめて公開して、錠を放す。受かった時（結び付きを渡す時）は、列の錠を持ったまま呼ぶ。"""
        outcome = {"accepted": False, "reason": None, "name": None}
        if not self._playlist_pick_lock.acquire(blocking=False):
            return {**outcome, "reason": "busy"}
        finished = False

        def finish(reply: dict, bound: tuple[Path, list[dict], str | None] | None = None) -> dict:
            nonlocal finished
            previous = self._list_last
            last = {"n": previous["n"] + 1 if previous else 1, "op": op,
                    "accepted": reply["accepted"], "reason": reply["reason"]}
            with self._state_lock:
                if bound is not None:
                    self._list_file = bound
                    self._shown_items = bound[1]
                    self._playlist_rev += 1
                self._list_last = last
                self._playlist_pick_lock.release()
            finished = True
            return reply

        try:
            return action(finish)
        finally:
            if not finished:  # 思わぬ例外。結果を控えて、錠を放す
                finish(outcome)

    def _call_list_dialog(self, dialog: Callable[..., str | None], *args: str) -> tuple[str | None, str | None]:
        """窓を出す。返すのは (選ばれたパス, 断る理由)。窓が出せなくても例外は外へ出さない。"""
        try:
            chosen = dialog(*args)
        except Exception as e:  # noqa: BLE001
            self.manager.log.write("playlist_dialog_failed", error=f"{type(e).__name__}: {e}")
            return None, "no_dialog"
        return (chosen, None) if chosen else (None, "dialog_cancelled")

    def _ask_save_path(self, dialog: Callable[[str, str], str | None], suggested: str,
                       start_dir: Path | None = None) -> tuple[Path | None, bool, str | None]:
        """保存先を選ばせる。返すのは (パス, 窓が返した時に在ったか, 断る理由)。在った物は、置き換える確かめを窓が済ませている。
        拡張子を足した名前に既にファイルが在る時は、その確かめが済んでいないので、書かずに、その名前を入れた窓をもう一度出す。"""
        start = str(start_dir if start_dir is not None else self._list_start_dir())
        suffix = list_suffix()
        while True:
            chosen, reason = self._call_list_dialog(dialog, suggested, start)
            if reason is not None:
                return None, False, reason
            path = Path(chosen)
            if path.suffix.lower() == suffix.lower():
                return path, os.path.lexists(path), None
            try:
                path = path.with_name(path.name + suffix)
            except ValueError as e:  # フォルダの根などは、名前にできない
                self.manager.log.write("playlist_save_failed", error=f"{type(e).__name__}: {e}")
                return None, False, "write_failed"
            if not os.path.lexists(path):
                return path, False, None
            suggested, start = path.name, str(path.parent)

    def _playlist_save(self, body: dict | None) -> dict:
        refused = {"accepted": False, "reason": None, "name": None}
        if not isinstance(body, dict) or not isinstance(body.get("as"), bool):
            return {**refused, "reason": BAD_REQUEST}
        with self._playlist_lock:
            if not self.playlist.items():
                return {**refused, "reason": "empty"}
        save_as, dialog = body["as"], self._list_save_dialog
        if dialog is None and (save_as or self._list_file is None):
            return {**refused, "reason": "no_dialog"}

        def action(finish: Callable[..., dict]) -> dict:
            bound = self._list_file
            # overwrite: 真は置き換える・偽は在れば置き換えない・None は窓で書く先を決める
            silent = bound is not None and not save_as
            path, overwrite, start = None, None, None
            if silent:
                path, start = bound[0], bound[0].parent
                suggested = path.stem
                if not os.path.lexists(path):
                    overwrite = False
                elif bound[2] is not None and file_digest(path) == bound[2]:
                    overwrite = True
            else:
                suggested = bound[0].stem if bound is not None else f"{SUGGESTED_LIST_NAME} {date.today()}"
            while True:
                if overwrite is None:
                    if dialog is None:
                        return finish({**refused, "reason": "no_dialog"})
                    path, overwrite, reason = self._ask_save_path(dialog, suggested, start)
                    if reason is not None:
                        return finish({**refused, "reason": reason})
                    silent = False
                with self._playlist_lock:
                    items = self.playlist.items()
                    if not items:
                        return finish({**refused, "reason": "empty"})
                    try:
                        digest = write_list(path, path.stem, items, exclusive=not overwrite)
                    except Exception as e:  # noqa: BLE001
                        if overwrite or not isinstance(e, FileExistsError):
                            self.manager.log.write("playlist_save_failed", error=f"{type(e).__name__}: {e}")
                            return finish({**refused, "reason": "write_failed"})
                        # 置き換えない書き方の時に、確かめてから書くまでの間に現れた。列の錠を放して、窓で聞く
                        suggested, start, overwrite = path.stem if silent else path.name, path.parent, None
                    else:
                        self._list_dir = path.parent
                        return finish({"accepted": True, "reason": None, "name": path.stem}, (path, items, digest))

        return self._list_operation("save", action)

    def _playlist_open(self, body: dict | None) -> dict:
        refused = {"accepted": False, "reason": None, "name": None}
        answer = body.get("discard_keys") if isinstance(body, dict) else None
        if not isinstance(body, dict) or not (
                answer is None or (isinstance(answer, list) and all(isinstance(key, str) for key in answer))):
            return {**refused, "reason": BAD_REQUEST}
        dialog = self._list_open_dialog
        if dialog is None:
            return {**refused, "reason": "no_dialog"}

        def unsaved() -> bool:
            """呼び出し元が列の錠を持つ。保存していない並びがあり、この並びを捨ててよいとは答えられていないか。"""
            items, bound = self.playlist.items(), self._list_file
            dirty = bound is None or items != bound[1]
            return bool(items) and dirty and answer != [item["key"] for item in items]

        def action(finish: Callable[..., dict]) -> dict:
            with self._playlist_lock:
                if unsaved():   # 窓を出す前に断る
                    return finish({**refused, "reason": "unsaved"})
            chosen, reason = self._call_list_dialog(dialog, str(self._list_start_dir()))
            if reason is not None:
                return finish({**refused, "reason": reason})
            path = Path(chosen)
            try:
                items, digest = read_list(path, self.playlist.max_items)
            except Exception:  # noqa: BLE001  読めない・壊れている
                items, digest = [], None
            if not items:
                return finish({**refused, "reason": "bad_file"})
            with self._playlist_lock:
                if unsaved():   # 窓が出ている間に、列が変わった
                    return finish({**refused, "reason": "unsaved"})
                result = self.playlist.replace(items)
                if not result["ok"]:
                    return finish({**refused, "reason": result["reason"]})
                self.play_order.reset()
                self._list_dir = path.parent
                return finish({"accepted": True, "reason": None, "name": path.stem}, (path, items, digest))

        return self._list_operation("open", action)

    def _playlist_post(self, route: str, body: dict | None) -> dict:
        if route == ROUTE_PLAYLIST_GO:
            return self._playlist_go(body)
        if route == ROUTE_PLAYLIST_SELECT:
            return self._playlist_select(body)
        if route == ROUTE_PLAYLIST_PICK:
            return self._playlist_pick(body)
        if route == ROUTE_PLAYLIST_SAVE:
            return self._playlist_save(body)
        if route == ROUTE_PLAYLIST_OPEN:
            return self._playlist_open(body)
        required = {
            ROUTE_PLAYLIST_ADD: ("id", "key"),
            ROUTE_PLAYLIST_REMOVE: ("key",),
            ROUTE_PLAYLIST_MOVE: ("key", "to"),
        }[route]
        if not isinstance(body, dict) or any(field not in body for field in required):
            return {"accepted": False, "reason": BAD_REQUEST}
        with self._playlist_lock:
            # 「列が実際に変わるか」は、保存の前に読んだ並びで決める（保存が済んだ後に、もう一度読んで比べない:
            # 保存の後の読みが失敗すると、列は変わったのに 500 を返し、版の番号も進まない。
            # 公開する写しの読み直しは _publish_playlist の中で、失敗しても版は進める）
            if route == ROUTE_PLAYLIST_ADD:
                result = self._playlist_add(body["id"], body["key"])
                changed = True          # 足せた時は、必ず末尾に 1 つ増える
            elif route == ROUTE_PLAYLIST_REMOVE:
                result = self.playlist.remove(body["key"])
                changed = True          # 外せた時は、必ず 1 つ減る
            else:
                before = [item["key"] for item in self.playlist.items()]
                result = self.playlist.move(body["key"], body["to"])
                # 動かせた時（鍵は列に在り、to は範囲の中の整数）。同じ位置なら、並びは変わらない
                changed = body["key"] in before and before.index(body["key"]) != body["to"]
            if result["ok"]:
                self._publish_playlist(1 if changed else 0)
            return {"accepted": result["ok"], "reason": result["reason"]}

    def _playlist_pick(self, body: dict | None) -> dict:
        reply = dict(accepted=False, reason=None, added=0, duplicate=0,
                     unsupported=0, unreadable=0, full=0, over_batch=0)
        picker = self._multi_picker
        if not isinstance(body, dict):
            return {**reply, "reason": BAD_REQUEST}
        if picker is None:
            return {**reply, "reason": "no_dialog"}
        if not self._playlist_pick_lock.acquire(blocking=False):
            return {**reply, "reason": "busy"}
        outcome = reply   # 途中で例外になった時は、そこまでに数えた reply（accepted 偽・reason なし）を控える
        try:
            paths = picker()
            if not paths:
                outcome = {**reply, "reason": "dialog_cancelled"}
                return outcome
            cfg = config.load()
            batch_max = cfg["app"]["playlist_add_batch_max"]
            formats = {suffix.lower() for suffix in cfg["decode"]["formats"]}
            for index, selected in enumerate(paths):
                if index >= batch_max:
                    reply["over_batch"] = len(paths) - index
                    break
                path = Path(selected)
                if path.suffix.lower() not in formats or not path.is_file():
                    reply["unsupported"] += 1
                    continue
                try:
                    source = stemset.describe_source(path)
                except Exception:  # noqa: BLE001  指紋の読み取りに失敗しても次の曲へ進む
                    reply["unreadable"] += 1
                    continue
                with self._playlist_lock:
                    result = self.playlist.add(source["sha256"], source["path"], path.stem)
                    if result["ok"]:
                        # 一曲目の保存と版の更新を同じ錠で守る。
                        self._publish_playlist(1 if reply["added"] == 0 else 0)
                        reply["added"] += 1
                        continue
                reason = result["reason"]
                if reason in ("duplicate", "full"):
                    reply[reason] += 1
                else:
                    outcome = {**reply, "reason": reason}
                    return outcome
            outcome = {**reply, "accepted": True}
            return outcome
        finally:
            self._finish_playlist_pick(outcome)

    def _finish_playlist_pick(self, outcome: dict) -> None:
        """直近の結果と seq を公開して、選ぶ窓の錠を放す（まとめて 1 つの時点にする）。"""
        previous = self._playlist_last_pick
        last = {**outcome, "n": previous["n"] + 1 if previous else 1}
        with self._state_lock:
            self._playlist_last_pick = last
            # rev は 1 曲目で 1 回しか増えないので、途中の列を取り込んだ芯が、残りの曲を知れるように seq を進める
            if outcome["added"]:
                self._playlist_seq += 1
            self._playlist_pick_lock.release()

    # ------------------------------------------------------------------ HTTP
    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        app = self
        cfg = self._cfg

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = cfg["request_timeout_sec"]

            def log_message(self, fmt, *args):  # noqa: ANN001, ANN002, ANN202  端末を汚さない
                return

            # -- 返し方
            def _head(self, code: int, length: int, ctype: str | None = None) -> None:
                self.send_response(code)
                if ctype:
                    self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(length))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()

            def _not_found(self) -> None:
                self._head(404, 0)

            def _json(self, obj: Any, code: int = 200) -> None:  # noqa: ANN401
                data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
                self._head(code, len(data), JSON_TYPE)
                self.wfile.write(data)

            def _stream(self, fh, size: int, ctype: str) -> None:  # noqa: ANN001
                try:
                    self._head(200, size, ctype)
                    shutil.copyfileobj(fh, self.wfile, cfg["copy_chunk_bytes"])
                finally:
                    fh.close()

            # -- 経路（合言葉の検査）
            def _route(self) -> list[str] | None:
                """合言葉が合えば、その後ろの区切りの並びを返す。違えば None。問い合わせの `?` 以降は見ない。"""
                segs = self.path.split("?", 1)[0].split("/")
                if len(segs) < 3 or segs[0] != "":
                    return None
                if not secrets.compare_digest(segs[1].encode("utf-8"), app.token.encode("utf-8")):
                    return None
                return segs[2:]

            def do_GET(self) -> None:  # noqa: N802
                rest = self._route()
                if rest is None:
                    return self._not_found()
                try:
                    if rest == ["api", "state"]:
                        return self._json(app._state_reply())
                    if rest == ["api", ROUTE_SETTINGS] and app.selftest is None:
                        return self._json(app._settings_reply())
                    if rest == ["api", "library"]:
                        return self._json(app._library_reply())
                    if rest == ["api", "playlist"]:
                        return self._json(app._playlist_reply())
                    if rest == ["api", "playlist_nav"]:
                        return self._json(app._playlist_nav())
                    if len(rest) == 2 and rest[0] == "app":
                        path = app._web_file(rest[1])
                        if path is None:
                            return self._not_found()
                        if path.name == INDEX_NAME:  # 入口の HTML だけは、辞書の文を入れてから出す
                            try:
                                page = app._index_bytes(path)
                            except OSError:
                                return self._not_found()
                            self._head(200, len(page), WEB_TYPES[path.suffix])
                            self.wfile.write(page)
                            return None
                        return self._stream(open(path, "rb"), path.stat().st_size, WEB_TYPES[path.suffix])  # noqa: SIM115
                    if len(rest) == 3 and rest[0] == "stems":
                        # 番号は 10 進の数字だけ（「01」「+1」「１」のような別の書き方を同じ番号として扱わない）
                        if not (rest[1].isascii() and rest[1].isdigit() and str(int(rest[1])) == rest[1]):
                            return self._not_found()
                        fh = app._open_result_file(int(rest[1]), rest[2])
                        if fh is None:
                            return self._not_found()
                        ctype = RESULT_TYPES[Path(rest[2]).suffix]
                        return self._stream(fh, os.fstat(fh.fileno()).st_size, ctype)
                    got = app._selftest_get(rest)
                    if got is not None:
                        body, ctype, size = got
                        if isinstance(body, bytes):
                            self._head(200, size, ctype)
                            self.wfile.write(body)
                            return None
                        return self._stream(body, size, ctype)
                    return self._not_found()
                except (ConnectionError, TimeoutError):
                    self.close_connection = True  # 相手が先に切った。親の状態には効かない

            def do_POST(self) -> None:  # noqa: N802
                # 中身は、経路や合言葉を見る前に読み切る（読み残したまま返すと、閉じるときに相手の受け取りが切れうる）
                raw = self._read_raw_body()
                rest = self._route()
                if rest is None or len(rest) != 2 or rest[0] != "api" or not (
                        rest[1] in POST_ROUTES or rest[1] in EXPORT_POST_ROUTES or rest[1] in MEMORY_POST_ROUTES
                        or rest[1] in LIBRARY_POST_ROUTES or rest[1] in (ROUTE_PLAY_ORIGINAL, ROUTE_RESELECT)
                        or rest[1] in PLAYLIST_POST_ROUTES
                        or (rest[1] == ROUTE_SETTINGS_PICK and app.selftest is None)
                        or (rest[1] == "selftest_report" and app.selftest is not None)):
                    return self._not_found()
                route = rest[1]
                body = self._parse_body(raw)
                if route in EXPORT_POST_ROUTES:
                    return self._export_reply(route, body)
                if route == ROUTE_SETTINGS_PICK:
                    try:
                        return self._json(app._settings_pick(body))
                    except Exception as e:  # noqa: BLE001  配信の係を落とさない。原因は記録に残す
                        app.manager.log.write("server_error", route=route, error=repr(e))
                        return self._json({"accepted": False}, 500)
                if (route in LIBRARY_POST_ROUTES or route in PLAYLIST_POST_ROUTES
                        or route in (ROUTE_PLAY_ORIGINAL, ROUTE_RESELECT)):
                    try:
                        if route == ROUTE_PLAY_ORIGINAL:
                            return self._json(app._play_original(body))
                        if route == ROUTE_RESELECT:
                            return self._json(app._reselect(body))
                        if route in PLAYLIST_POST_ROUTES:
                            return self._json(app._playlist_post(route, body))
                        return self._json(app._library_post(route, body))
                    except Exception as e:  # noqa: BLE001  配信の係を落とさない。原因は記録に残す
                        app.manager.log.write("server_error", route=route, error=repr(e))
                        return self._json({"accepted": False}, 500)
                if body is None:
                    app.manager.log.write("server_post_refused", route=route, reason="bad_body")
                    return self._json({"accepted": False})
                try:
                    accepted = app._post(route, body)
                except Exception as e:  # noqa: BLE001  配信の係を落とさない。原因は記録に残す
                    app.manager.log.write("server_error", route=route, error=repr(e))
                    return self._json({"accepted": False}, 500)
                self._json({"accepted": bool(accepted)})

            def _export_reply(self, route: str, body: dict | None) -> None:
                """書き出しの経路の返事。pick・start は、中身が JSON の辞書でなくても入口へ渡す（空の辞書として。口が閉じていれば、
                まず口の理由が返り、開いていれば入口が bad_request で断る）。cancel（やめる）は、中身が JSON の辞書の時だけ受ける
                （壊れた頼み・長さの上限超えは、やめずに bad_request で断る。辞書の中身の項目は見ない）。"""
                if body is None:
                    app.manager.log.write("server_post_refused", route=route, reason="bad_body")
                    if route == ROUTE_EXPORT_CANCEL:
                        return self._json({"accepted": False, "reason": BAD_REQUEST})
                try:
                    accepted, reason = app._export_post(route, {} if body is None else body)
                except Exception as e:  # noqa: BLE001  配信の係を落とさない。原因は記録に残す
                    app.manager.log.write("server_error", route=route, error=repr(e))
                    return self._json({"accepted": False}, 500)
                reply: dict[str, Any] = {"accepted": bool(accepted)}
                if reason is not None:
                    reply["reason"] = reason
                self._json(reply)

            def _read_raw_body(self) -> bytes | None:
                """POST の中身の生の列。長さが読めない・負・上限を超えるとき、読んでいる途中で切れたとき、宣言した長さに足りないまま EOF に
                なったときは、None（読めない物。接続も続けない。上限超えは読まずに）。
                `Content-Length` が無い POST は、長さ 0 として扱う。"""
                try:
                    length = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    self.close_connection = True
                    return None
                if length < 0 or length > cfg["max_body_bytes"]:
                    self.close_connection = True
                    return None
                try:
                    raw = self.rfile.read(length)
                except OSError:  # 読んでいる途中で切れた・時間切れ（TimeoutError・ConnectionError も OSError）
                    self.close_connection = True
                    return None
                if len(raw) < length:  # 宣言した長さに足りないまま EOF: 途中で切れた中身は、読めない物として断る
                    self.close_connection = True
                    return None
                return raw

            @staticmethod
            def _parse_body(raw: bytes | None) -> dict | None:
                """JSON の辞書。生の列が無い・JSON でない（深い入れ子で解析が再帰の上限に達する物を含む）・辞書でないなら None。
                どんな入力でも例外を外へ出さない（500 にしない・やめるを通さない）。"""
                if raw is None:
                    return None
                try:
                    obj = json.loads(raw.decode("utf-8"))
                except Exception:  # noqa: BLE001 - ValueError（UnicodeDecodeError を含む）・RecursionError・MemoryError など、全部「読めない」
                    return None
                return obj if isinstance(obj, dict) else None

        return Handler
