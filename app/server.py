"""配信口（計画 §3-4。M3-B1）: 画面（WebView2）と親（`JobManager`）をつなぐ、127.0.0.1 だけの小さな HTTP の口。

出す物・受ける物（URL の先頭は、起動ごとの合言葉 `/<token>/`。合言葉が違えば、どの経路も 404）:

- GET  `api/state`                  状態の問い合わせ（1 件ずつ。返事は `_state_reply`）
- GET  `app/<ファイル名>`           画面の部品（`[server] web_dir` の直下にある、拡張子が決まった物だけ）。
                                   `index.html` だけは、辞書の文を入れ、辞書の全部（JSON）を埋めて出す（`render_index`）
- GET  `stems/<ジョブの番号>/<名前>` 今のジョブの結果の 5 ファイル（4 本の WAV と meta.json）。親の状態が D か R の間だけ
- POST `api/pick`                   ファイル選択を開き、選ばれた曲を `select` へ渡す（開く道具は窓の側が `picker` で渡す）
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

POST の返事は {"accepted": 真偽} だけ（状態は入れない。状態は問い合わせで取る）。書き出しの 4 経路だけ、断る理由があるときに
"reason": 決まった名前 を足す（古い経路の返事は変えない）。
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
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable

import numpy as np
import soundfile as sf

from stemcore import config, i18n
from stemcore.decode import decode_audio
from stemcore.errors import StemError
from stemcore.stemset import META_NAME, STEM_NAMES, stem_path

from .exporter import REASON_BAD_REQUEST as BAD_REQUEST
from .exporter import ExportManager
from .features import FeatureGate
from .jobs import STATE_A, STATE_D, STATE_R, JobManager
from . import settings

HOST = "127.0.0.1"  # 真の定数: 外のアドレスからつながせない約束（計画 §3-4）
SERVED_STATES = (STATE_D, STATE_R)  # 結果のフォルダを出してよい親の状態
RESULT_FILES = tuple(stem_path("", n).name for n in STEM_NAMES) + (META_NAME,)  # 今のジョブの結果の 5 ファイル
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
POST_ROUTES = ("pick", "start", "cancel", "load_report")
ROUTE_EXPORT_PICK, ROUTE_EXPORT_START, ROUTE_EXPORT_CANCEL = "export_pick", "export_start", "export_cancel"
ROUTE_EXPORT_REVEAL = "export_reveal"
EXPORT_POST_ROUTES = (ROUTE_EXPORT_PICK, ROUTE_EXPORT_START, ROUTE_EXPORT_CANCEL, ROUTE_EXPORT_REVEAL)  # 書き出しの経路（返事に reason が付く。POST_ROUTES とは別の組）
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


class AppServer:
    """配信口。`start()` で 127.0.0.1 の空いた番号を取って待ち受け、`stop()` で止める。"""

    def __init__(self, manager: JobManager, *, web_dir: Path | str | None = None,
                 picker: Callable[[], str | None] | None = None, token: str | None = None,
                 selftest: SelfTestBench | None = None, features: FeatureGate | None = None,
                 export: ExportManager | None = None,
                 export_dir: Callable[[], str | None] | None = settings.export_dir) -> None:
        cfg = config.load()["server"]
        self.manager = manager
        # 機能の口と書き出しの管理は、ここで 1 つずつ作る（ExportManager は作った時に親へ知らせの先を足し、外す口は無いので、2 つ作らない）。
        # 保存の窓は、窓の側が後から `set_saver` で渡す。試験は作った物を渡してよい
        self.features = features if features is not None else FeatureGate()
        # 保存の窓の始めの場所の「設定で決めた書き出し先」は、読む口（既定は設定のファイルを読む物。試験は差し替える）を渡す
        self.export = export if export is not None else ExportManager(manager, self.features, export_dir=export_dir)
        self.selftest = selftest  # 自己試験の起動のときだけある。無ければ、selftest の経路はどれも 404
        self.web_dir = Path(web_dir) if web_dir else config.REPO_ROOT / cfg["web_dir"]
        self.picker = picker
        self.token = token or secrets.token_urlsafe(cfg["token_bytes"])
        self._cfg = cfg
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._index_lock = threading.Lock()
        self._index_cache: tuple | None = None  # (元のファイルの印, 使った辞書, 出す中身)。同じ間は入れ替えをやり直さない

    # ------------------------------------------------------------------ 起こす・止める
    def start(self) -> str:
        """待ち受けを始め、画面の入口の URL を返す。"""
        self._httpd = ThreadingHTTPServer((HOST, 0), self._make_handler())
        self._thread = threading.Thread(target=self._httpd.serve_forever, args=(self._cfg["poll_sec"],), daemon=True, name="app-server")
        self._thread.start()
        self.manager.log.write("server_start", port=self.port)  # 合言葉は記録に書かない
        return self.url

    def set_saver(self, fn: Callable[[str, str, str | None], str | None] | None) -> None:
        """保存の窓（窓の側が持つ）を書き出しの管理へ渡す。"""
        self.export.set_saver(fn)

    def stop(self) -> None:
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
        with mgr.lock:
            if snap["state"] != STATE_A and mgr.select_id == snap["select_id"] and mgr.selected_path is not None:
                name = mgr.selected_path.stem   # 画面の題は拡張子なし（Sample Song.mp3 -> Sample Song。a.b.mp3 -> a.b）
        snap["name"] = name
        # 錠の外で足す。どちらも書き出しの小さい錠だけを取り、混ぜや保存の窓を待たない（状態の問い合わせは 1 秒に 4 回来る）
        snap["features"] = self.features.snapshot()
        snap["export"] = self.export.snapshot()
        return snap

    def _open_result_file(self, job: int, name: str):  # noqa: ANN202
        """今のジョブの結果の 1 ファイルを開く。状態が D・R で、番号が今のジョブと同じで、名前が 5 つのどれかのときだけ。
        状態の確かめと開くことは、錠の中で一緒に行う（確かめた後に状態が替わって別の結果が出ることを防ぐ）。"""
        mgr = self.manager
        mgr.snapshot()  # D の時間切れ（→A）を先に見る
        if name not in RESULT_FILES:
            return None
        with mgr.lock:
            rec = mgr.current
            if mgr.state not in SERVED_STATES or rec is None or rec.job != job or rec.result_dropped:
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

    # ------------------------------------------------------------------ POST の受け口
    def _post(self, route: str, body: dict) -> bool:
        mgr = self.manager
        if route == "selftest_report":
            return self.selftest is not None and self.selftest.submit(body)
        if route == "pick":
            if self.picker is None:
                return False
            picked = self.picker()
            return bool(picked) and bool(mgr.select(picked)["accepted"])
        if route == "start":
            sid = body.get("select_id")
            return _is_int(sid) and mgr.start(sid)  # select_id を欠いた「分離」は受けない（H3）
        if route == "cancel":
            job = body.get("job")
            return _is_int(job) and mgr.cancel(job)
        # load_report: 値の検査と捨てた記録は、親（report_load）が行う
        msg = body.get("message")
        msg = msg[: self._cfg["message_max_chars"]] if isinstance(msg, str) else None
        return bool(mgr.report_load(body.get("job"), body.get("ok"), msg))

    def _export_post(self, route: str, body: dict) -> tuple[bool, str | None]:
        """書き出しの 4 経路。呼ぶのは `ExportManager` の入口だけ（口に聞くのも、値の検査も、そちらが行う）。戻り値 (受けたか, 断る理由)。"""
        ex = self.export
        if route == ROUTE_EXPORT_PICK:
            return ex.pick(body.get("job"), body.get("format"))
        if route == ROUTE_EXPORT_START:
            return ex.start(body.get("job"), body.get("format"), body.get("mix"))
        if route == ROUTE_EXPORT_REVEAL:
            return ex.reveal(body.get("job"))  # 開く相手は、書き出しの管理が覚えているパスだけ（中身のパスの文字は読まない）
        return ex.cancel(), None  # ROUTE_EXPORT_CANCEL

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
                        rest[1] in POST_ROUTES or rest[1] in EXPORT_POST_ROUTES
                        or (rest[1] == "selftest_report" and app.selftest is not None)):
                    return self._not_found()
                route = rest[1]
                body = self._parse_body(raw)
                if route in EXPORT_POST_ROUTES:
                    return self._export_reply(route, body)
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
