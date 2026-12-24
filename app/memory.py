"""音量・ミュート・位置・区間の「覚え」（P2-5 段 A）。1 つの JSON ファイルに、曲ごとの記録と好みを書き、読む。

置き場: 書く根（`config.DATA_ROOT`）の下の `[app] memory_file`（既定 `memory.json`）。`settings.json` とは別。
形（版 1）:

    {"version": 1,
     "prefs": {"master": 1.0, "repeat": false, "repeat_mode": "off"},
     "songs": {"<sha256 小文字 64 桁>": {"gains": {...}, "muted": {...}, "position_frame": 0,
                                      "section": {"start_frame": 0, "end_frame": 1}, "seq": 1}},
     "seq": 1}

`section`（A-B の区間。速さ 100% の位置で、曲頭からのフレーム）は、覚えた曲にだけ在る。保存の頼みでは、
`null` は消す・項目が無い（または形が壊れている）は前の値を残す。無くても読めるので、版は 1 のまま。

決まり:
- 読む側は、何が来ても例外を外へ出さない。ファイルが無い・空・壊れ・辞書でない・版が違う、は全体を「保存なし」にし、
  項目の型違い・範囲の外は、その項目だけ捨てる（直して使わない）。
- 書く側は、全部をメモリー上で組み、同じフォルダの一時ファイル（`<ファイル名>.<プロセスの番号>.tmp`）へ書いて `os.replace` で置き換える。
  途中で落ちても、前のファイルは壊れない。一時ファイルは、書けなかった時に残ってよく、次の書き込みで上書きされる。
- 値の検査は、読む時と書く時で同じ関数（`clean_prefs`・`clean_song`）を通す。
- 上限（`memory_max_songs`）を超えたら、`seq` の小さい曲から捨てる。上限ちょうどでは捨てない。
- `stemcore` は `config` だけを使う。`app` の他の部品は読み込まない。
"""
from __future__ import annotations

import json
import math
import os
import re
import threading
from pathlib import Path
from typing import Any

from stemcore import config

# 形の版。形を替える時に増やす約束の真の定数（設定には置かない。計画 2-5 の札【根拠】）
FORMAT_VERSION = 1
REPEAT_MODES = ("off", "all", "one", "shuffle")
# 4 パートの名前。meta・結果の WAV の名前と同じ（形の一部であり、設定の値ではない）
PARTS = ("vocals", "drums", "bass", "other")
# 画面の操作の範囲（ui_core.js: gains はスライダー位置 0〜1、master は 0〜2）。範囲の外は直さず捨てる。画面の形の一部で、設定の値ではない
GAIN_MIN, GAIN_MAX = 0.0, 1.0
MASTER_MIN, MASTER_MAX = 0.0, 2.0
# 曲の鍵 = 曲の中身の SHA-256 の 16 進（小文字）64 桁（SHA-256 の定め）
_KEY_RE = re.compile(r"[0-9a-f]{64}")
# 一時ファイルの名前の足し方。保存先の書きかけ（`.part`）・設定のファイルと紛れない名前にする
TMP_SUFFIX = ".tmp"
# 覚える曲の数の下限（0 以下だと、いま保存した曲をその場で捨ててしまうので、最低 1 曲は覚える）
MIN_SONGS = 1


# --- 値の検査（読む時と書く時で共通） -------------------------------------------------

def _number(value: Any, lo: float, hi: float) -> float | None:
    """真偽値でない有限の数で、lo〜hi の中なら float を返す。それ以外は None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (OverflowError, ValueError):
        return None
    if not math.isfinite(number) or number < lo or number > hi:
        return None
    return number


def normalize_key(key: Any) -> str | None:
    """曲の鍵（16 進 64 桁）を小文字に揃えて返す。形が違えば None。"""
    if not isinstance(key, str):
        return None
    lowered = key.lower()
    return lowered if _KEY_RE.fullmatch(lowered) else None


def clean_prefs(raw: Any) -> dict:
    """好み（master・repeat・repeat_mode）のうち、正しい項目だけの辞書を返す。辞書でなければ空。"""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    master = _number(raw.get("master"), MASTER_MIN, MASTER_MAX)
    if master is not None:
        out["master"] = master
    if isinstance(raw.get("repeat"), bool):
        out["repeat"] = raw["repeat"]
    repeat_mode = raw.get("repeat_mode")
    if isinstance(repeat_mode, str) and repeat_mode in REPEAT_MODES:
        out["repeat_mode"] = repeat_mode
    return out


def _is_count(value: Any) -> bool:
    """曲の中の位置（フレーム）・通し番号の形: 真偽値でない 0 以上の整数。"""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def clean_song(raw: Any) -> dict:
    """曲の記録（gains・muted・position_frame・section）のうち、正しい項目だけの辞書を返す（seq は含めない）。"""
    out: dict = {}
    if not isinstance(raw, dict):
        return out
    gains_raw = raw.get("gains")
    if isinstance(gains_raw, dict):
        gains = {}
        for part in PARTS:
            value = _number(gains_raw.get(part), GAIN_MIN, GAIN_MAX)
            if value is not None:
                gains[part] = value
        if gains:
            out["gains"] = gains
    muted_raw = raw.get("muted")
    if isinstance(muted_raw, dict):
        muted = {part: muted_raw[part] for part in PARTS if isinstance(muted_raw.get(part), bool)}
        if muted:
            out["muted"] = muted
    position = raw.get("position_frame")
    if _is_count(position):
        out["position_frame"] = position
    section = raw.get("section")
    if isinstance(section, dict):
        start, end = section.get("start_frame"), section.get("end_frame")
        if _is_count(start) and _is_count(end) and end > start:
            out["section"] = {"start_frame": start, "end_frame": end}
    return out


def _clean_seq(value: Any) -> int:
    """seq は 0 以上の整数。それ以外は 0（いちばん古い扱い）。"""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def clean_order(value: Any) -> tuple[str, int] | None:
    """保存の頼みの順 [窓の名前, 通し番号]。形が違えば None（順を見ない）。"""
    if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and _is_count(value[1]):
        return value[0], value[1]
    return None


# --- 本体 --------------------------------------------------------------------------

class MemoryStore:
    """覚えの読み書き。メモリー上の写しを持ち、書く時はファイル全体を原子的に置き換える。"""

    def __init__(self, path: Path | str, max_songs: int, log: Any = None) -> None:
        self.path = Path(path)
        try:
            self.max_songs = max(MIN_SONGS, int(max_songs))
        except (TypeError, ValueError, OverflowError):
            self.max_songs = MIN_SONGS
        self._log = log
        # 錠は 2 つ。_lock は写し（_prefs・_songs・_seq）を読む・替える短い間だけ持つ。_write_lock は保存 1 回の全部（組む → 書く → 写しを替える）を順に並べる。
        # ディスクの待ち（fsync・置き換え）の間は _lock を持たない（状態の問い合わせの読み snapshot を、ディスクの待ちで止めない）。取る順は _write_lock → _lock
        self._lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._last_order: tuple[str, int] | None = None   # 最後に書いた頼みの (窓の名前, 通し番号)。_write_lock の中だけで触る
        self._prefs: dict = {}
        self._songs: dict[str, dict] = {}
        self._seq = 0
        self.load()

    @classmethod
    def from_config(cls, cfg: dict | None = None, log: Any = None, root: Path | str | None = None) -> "MemoryStore":
        """`[app] memory_file`・`memory_max_songs` から作る。置き場は書く根（`config.DATA_ROOT`）の下。"""
        app = (cfg if cfg is not None else config.load())["app"]
        base = Path(root) if root is not None else config.DATA_ROOT
        return cls(base / app["memory_file"], app["memory_max_songs"], log)

    # -- 読む --
    def load(self) -> None:
        """ファイルから写しを作り直す。例外は外へ出さない（壊れ・欠けは「保存なし」か、その項目だけ捨てる）。"""
        with self._write_lock:
            prefs, songs, seq = self._read_file()
            self._trim(songs)
            with self._lock:
                self._prefs, self._songs, self._seq = prefs, songs, seq

    def _read_file(self) -> tuple[dict, dict[str, dict], int]:
        try:
            with open(self.path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except Exception:  # noqa: BLE001  無い・読めない・空・JSON でない・文字コード違い・深すぎる、のどれも「保存なし」
            return {}, {}, 0
        try:
            if not isinstance(data, dict) or data.get("version") != FORMAT_VERSION or isinstance(data.get("version"), bool):
                return {}, {}, 0
            prefs = clean_prefs(data.get("prefs"))
            songs: dict[str, dict] = {}
            songs_raw = data.get("songs")
            if isinstance(songs_raw, dict):
                for raw_key, raw_song in songs_raw.items():
                    key = normalize_key(raw_key)
                    if key is None or not isinstance(raw_song, dict):
                        continue
                    record = clean_song(raw_song)
                    record["seq"] = _clean_seq(raw_song.get("seq"))
                    # 大文字小文字違いの同じ鍵が 2 つ在れば、新しい方（seq が大きい方）を残す
                    if key not in songs or record["seq"] >= songs[key]["seq"]:
                        songs[key] = record
            seq = max([_clean_seq(data.get("seq"))] + [s["seq"] for s in songs.values()])
            return prefs, songs, seq
        except Exception:  # noqa: BLE001  想定外の形でも、外へ出さない
            return {}, {}, 0

    def snapshot(self, key: Any = None) -> dict:
        """`{"prefs": {...}, "song": {...} or None}`。写しの複製を返す（呼ぶ側が書き換えても写しは変わらない）。"""
        normalized = normalize_key(key)
        with self._lock:
            song = self._songs.get(normalized) if normalized else None
            return {
                "prefs": json.loads(json.dumps(self._prefs)),
                "song": json.loads(json.dumps(song)) if song is not None else None,
            }

    # -- 書く --
    def save(self, key: Any = None, song: Any = None, prefs: Any = None, order: Any = None) -> bool:
        """検査して、写しを更新し、ファイルへ原子的に書く。書けたら True。

        `song` は鍵が正しい時だけ受ける。正しい項目が 1 つも無ければ何も書かず False。
        `order` は [窓の名前, 通し番号]。同じ窓の、もっと新しい頼みを書いた後に届いた古い頼みは、書かずに False
        （画面が時間切れで見限った頼み。画面はその分を覚えていて、送り直す）。無い・形が悪い時は、順を見ない。
        書けなかった時（例外）は、写しも元のまま（ファイルと一致）にして False を返し、例外は外へ出さない。
        """
        try:
            return self._save(key, song, prefs, order)
        except Exception as exc:  # noqa: BLE001  書けない・ディスクが一杯・想定外、のどれも握りつぶして記録に残す
            self._note_failure(exc)
            return False

    def _save(self, key: Any, song: Any, prefs: Any, order: Any) -> bool:
        normalized = normalize_key(key)
        song_clean = clean_song(song) if normalized is not None else {}
        prefs_clean = clean_prefs(prefs)
        # 区間を消す頼み（section が null）。clean_song はファイルを読む時にも使うので、消す意味はここで見る
        drop_section = normalized is not None and isinstance(song, dict) and "section" in song and song["section"] is None
        if not song_clean and not prefs_clean and not drop_section:
            return False
        mine = clean_order(order)
        with self._write_lock:
            last = self._last_order
            if mine and last and mine[0] == last[0] and mine[1] < last[1]:
                return False
            with self._lock:
                new_prefs = {**self._prefs, **prefs_clean}
                new_songs = {k: dict(v) for k, v in self._songs.items()}
                new_seq = self._seq + 1
            if song_clean or (drop_section and normalized in new_songs):
                old = new_songs.get(normalized, {})
                merged = dict(old)
                for field in ("gains", "muted"):
                    if field in song_clean:
                        merged[field] = {**old.get(field, {}), **song_clean[field]}
                if "position_frame" in song_clean:
                    merged["position_frame"] = song_clean["position_frame"]
                if "section" in song_clean:
                    merged["section"] = song_clean["section"]
                elif drop_section:
                    merged.pop("section", None)
                merged["seq"] = new_seq
                new_songs[normalized] = merged
            self._trim(new_songs)
            self._write_atomic({
                "version": FORMAT_VERSION,
                "prefs": new_prefs,
                "songs": new_songs,
                "seq": new_seq,
            })
            with self._lock:
                self._prefs, self._songs, self._seq = new_prefs, new_songs, new_seq
            self._last_order = mine or last
        return True

    def _trim(self, songs: dict[str, dict]) -> None:
        """上限を超えた分を、seq の小さい曲から捨てる。上限ちょうどでは捨てない。seq が同じなら鍵の順（決まった順）。"""
        while len(songs) > self.max_songs:
            oldest = min(songs, key=lambda k: (songs[k].get("seq", 0), k))
            del songs[oldest]

    def tmp_path(self) -> Path:
        """この書き手（プロセス）の一時ファイル: `<ファイル名>.<プロセスの番号>.tmp`。
        窓（プロセス）ごとに別の名前にする: 同じ名前だと、片方が閉じてから置き換えるまでの間に、もう片方が同じ名前を作り直し、
        書きかけの中身が置き換えで公開されうる。落ちた窓の残り（1 窓につき 1 つ・小さい）は、同じ番号の窓が次に書く時に消える。"""
        return self.path.with_name(f"{self.path.name}.{os.getpid()}{TMP_SUFFIX}")

    def _write_atomic(self, payload: dict) -> None:
        text = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.tmp_path()
        # 一時ファイルは、書き手（プロセス）ごとに別の名前（tmp_path）。2 つ目の窓の一時ファイルを、消さない・置き換えない。
        # 自分の前の残りを消してから「在れば失敗する」形で作る（同じプロセスの中の二重の書き込みも、同じ一時ファイルへ同時に書かない）
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0))
        with os.fdopen(fd, "wb") as f:
            f.write(text.encode("utf-8"))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.path)

    def _note_failure(self, exc: BaseException) -> None:
        try:
            if self._log is not None:
                self._log.write("memory_save_failed", error=f"{type(exc).__name__}: {exc}")
        except Exception:  # noqa: BLE001  記録に失敗しても、保存の失敗を外へ広げない
            pass
