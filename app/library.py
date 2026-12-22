"""分離済みの曲の一覧と、消す道（P2-6a 段 6a-1）。保存の置き場（cache_root）の下だけを見る部品。

決まり:
- 一覧は、置き場を毎回なめて作る（索引のファイルを持たない）。対象は、名前が小文字の 16 進 64 桁の通常のフォルダだけ
  （`.tmp` で終わる作りかけ・ファイル・リンク／ジャンクションは出さない）。
- 画面へ返す行に入れるパスは、元の曲の在るフォルダ（`folder`。検索に使う）だけ。画面が送るのは「フォルダの名前（id）」と「中身の指紋（key）」だけ。
- 消す道は `Library.delete` の 1 つだけ。確かめを全部通った 1 つのフォルダの中の、知っている 5 つの名前のファイルだけを、
  `meta.json` から 1 ファイルずつ `os.unlink` し、最後に `os.rmdir`。`shutil.rmtree` は使わない。
  知らない物が入ったフォルダは、何も消さずに断る。元の曲のファイル・覚え（memory.json）・結果のフォルダには触らない。
- 「いま開いている曲」は、呼び手が渡す曲の指紋（`meta.source.sha256`）で比べる。指紋が同じ結果は、どれも消せない。
- 親（JobManager）・窓・画面は読み込まない。stemcore の設定と結果の置き方の名前だけを使う。
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
import threading
from pathlib import Path, PureWindowsPath
from typing import Any, Callable

from stemcore import config
from stemcore.stemset import META_NAME, STEM_NAMES

# 置き場の直下のフォルダの名前: 曲のパスなどの SHA-256 の 16 進（小文字）64 桁（jobs.py の _cache_dir_for の作り）
_ID_RE = re.compile(r"[0-9a-f]{64}")
# 曲の指紋 = 曲の中身の SHA-256 の 16 進（小文字）64 桁。meta.source.sha256 と同じ形
_KEY_RE = _ID_RE
# float32 の WAV の 1 サンプル（1 チャンネル）の大きさ。stemcore.stemset の WAV_SUBTYPE = "FLOAT" による真の定数
_BYTES_PER_SAMPLE = 4
# GB の定義（10^9 バイト）。単位の定義で、設定の値ではない（library_warn_gb の単位）
_BYTES_PER_GB = 1_000_000_000
# 結果のフォルダに在ってよい名前（4 本の WAV と meta.json）。これ以外が 1 つでも在るフォルダは消さない
_STEM_FILES = tuple(f"{name}.wav" for name in STEM_NAMES)
_ALLOWED_NAMES = frozenset(_STEM_FILES) | {META_NAME}
# 曲名（タグ）を読む ffmpeg の出力の形（ffmetadata）で、区切りとして特別な文字をバックスラッシュで逃がす
_FFMETA_ESCAPE_RE = re.compile(r"\\(.)")
# 空白に替える字: 制御文字・行や段落の区切り・字の向きを変える印（表示の並びを崩す）
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\N{LINE SEPARATOR}\N{PARAGRAPH SEPARATOR}\N{LEFT-TO-RIGHT MARK}\N{ARABIC LETTER MARK}\N{RIGHT-TO-LEFT MARK}"
                         r"\N{LEFT-TO-RIGHT EMBEDDING}-\N{RIGHT-TO-LEFT OVERRIDE}\N{LEFT-TO-RIGHT ISOLATE}-\N{POP DIRECTIONAL ISOLATE}]")

# 消せなかった・開けなかった理由の名前（画面と記録が使う。変えない）
R_BUSY = "busy"
R_BAD_ID = "bad_id"
R_BAD_KEY = "bad_key"
R_NOT_FOUND = "not_found"
R_NOT_PLAIN = "not_plain"
R_KEY_MISMATCH = "key_mismatch"
R_IN_USE = "in_use"
R_UNEXPECTED = "unexpected_content"
R_PARTIAL = "partial"

Logger = Callable[..., None]
RunFfmpeg = Callable[[list, float], Any]


def _is_reparse(st: os.stat_result) -> bool:
    """リンク・ジャンクションなどの「別の場所を指す」印（Python 3.11 に os.path.isjunction が無いので、属性で見る）。"""
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _plain_dir(st: os.stat_result) -> bool:
    return stat.S_ISDIR(st.st_mode) and not _is_reparse(st)


def _plain_file(st: os.stat_result) -> bool:
    return stat.S_ISREG(st.st_mode) and not _is_reparse(st)


def normalize_key(value: Any) -> str | None:
    """指紋（16 進 64 桁）を小文字に揃えて返す。形が違えば None。"""
    if not isinstance(value, str):
        return None
    lowered = value.lower()
    return lowered if _KEY_RE.fullmatch(lowered) else None


def _read_meta(folder: Path) -> dict | None:
    """meta.json を読む。無い・読めない・辞書でない・通常のファイルでない（リンクなど）は None（例外を出さない）。
    リンクの先は読まない（置き場の外の物を、この部品が開かないように。一覧・開く口・消す道が、この読み方を共有する）。"""
    try:
        path = folder / META_NAME
        if not _plain_file(os.lstat(path)):
            return None
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    return meta if isinstance(meta, dict) else None


def _meta_key(meta: dict | None) -> str | None:
    if meta is None:
        return None
    source = meta.get("source")
    if not isinstance(source, dict):
        return None
    return normalize_key(source.get("sha256"))


def _meta_samples(meta: dict | None) -> int | None:
    if meta is None:
        return None
    samples = meta.get("samples")
    if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1:
        return None
    return samples


def _meta_source_path(meta: dict | None) -> str | None:
    if meta is None:
        return None
    source = meta.get("source")
    if not isinstance(source, dict):
        return None
    path = source.get("path")
    return path if isinstance(path, str) and path else None


def _folder_of(src: str | None) -> str | None:
    """元の曲のファイルが在るフォルダのフルパス。記録されたパスから決める。分からなければ None。"""
    if src is None:
        return None
    path = PureWindowsPath(src)
    return str(path.parent) if path.is_absolute() else None


def _scan_folder(folder: Path) -> tuple[dict[str, int], bool]:
    """フォルダの直下を見る。返す物: (通常のファイルの名前→大きさ, 知らない物が在るか)。
    知らない物 = 5 つの名前以外・フォルダ・リンク・通常でないファイル。"""
    sizes: dict[str, int] = {}
    unexpected = False
    with os.scandir(folder) as it:
        for entry in it:
            st = entry.stat(follow_symlinks=False)
            plain = _plain_file(st)
            if plain:
                sizes[entry.name] = st.st_size
            if entry.name not in _ALLOWED_NAMES or not plain:
                unexpected = True
    return sizes, unexpected


def _parse_ffmetadata(text: str) -> dict[str, str | None]:
    """`ffmpeg -f ffmetadata -` の出力の、最初の区画（[STREAM] などの前）のタグ。名前は小文字で、同じ名前は最初の物だけ。
    特別な文字（= ; # \\ と改行）は、バックスラッシュで逃がされている。空・制御文字だけの値は None。
    値の中の改行の続きの行（コメントや歌詞）は、タグとも区画の見出しとも読まない。値は 1 行目だけを使う。"""
    tags: dict[str, str | None] = {}
    continued = False
    for line in text.split("\n"):   # 行を分けるのは改行だけ
        raw = line.rstrip("\r")
        value_goes_on = (len(raw) - len(raw.rstrip("\\"))) % 2 == 1   # 行の終わりの 1 本は「次の行へ続く」の印
        was_continued, continued = continued, value_goes_on
        if was_continued:
            continue
        if raw.startswith("["):
            break
        if raw.startswith((";", "#")):
            continue
        name, sep, value = raw.partition("=")
        name = name.strip().lower()
        if not sep or name in tags:
            continue
        if value_goes_on:
            value = value[:-1]
        tags[name] = _CONTROL_RE.sub(" ", _FFMETA_ESCAPE_RE.sub(r"\1", value)).strip() or None
    return tags


def parse_ffmetadata_title(text: str) -> str | None:
    """`ffmpeg -f ffmetadata -` の出力から、曲名（title）を取る。"""
    return _parse_ffmetadata(text).get("title")


# 覚えるタグの組: (曲名, アーティスト, アルバム)。読めなかった曲は全部 None
_NO_TAGS: tuple[str | None, str | None, str | None] = (None, None, None)


def _default_run_ffmpeg(args: list, timeout: float) -> Any:
    """曲名を読む ffmpeg を起こす（標準入力は閉じる。黒い窓を出さない。出力は標準出力へだけ。曲のファイルへは書かない）。"""
    exe = shutil.which(args[0]) or args[0]
    no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run([exe, *args[1:]], stdin=subprocess.DEVNULL, capture_output=True,
                          timeout=timeout, creationflags=no_window)


class Library:
    """保存の置き場 `cache_root` の下の、分離済みの曲の一覧と、消す道。

    `run_ffmpeg` は試験が差し替える口（args・timeout → .returncode と .stdout を持つ物）。
    `log` は記録の口（`log("library_deleted", id=..., ...)` の形。親が `EventLog.write` へつなぐ）。
    """

    def __init__(self, cache_root: Path | str | None, *, warn_gb: float | None = None,
                 tag_timeout_sec: float | None = None, ffmpeg: str | None = None,
                 run_ffmpeg: RunFfmpeg | None = None, log: Logger | None = None) -> None:
        cfg = config.load()
        self.cache_root = Path(cache_root) if cache_root else None
        self.warn_gb = cfg["app"]["library_warn_gb"] if warn_gb is None else warn_gb
        self.tag_timeout_sec = cfg["app"]["library_tag_timeout_sec"] if tag_timeout_sec is None else tag_timeout_sec
        self.ffmpeg = cfg["decode"]["ffmpeg"] if ffmpeg is None else ffmpeg
        self.sample_rate = cfg["audio"]["sample_rate"]
        self.channels = cfg["audio"]["channels"]
        self._run = run_ffmpeg or _default_run_ffmpeg
        self._log: Logger = log or (lambda *a, **k: None)
        self._tags: dict[tuple, tuple] = {}   # (曲のパス, 大きさ, 更新の時刻ns) → (曲名, アーティスト, アルバム)。この起動の間だけ覚える
        self._tags_lock = threading.Lock()

    # ------------------------------------------------------------------ 一覧
    def _scan(self) -> list[tuple[dict, str | None]]:
        """置き場をなめて、行（新しく作られた順）と、各行の元の曲のパスを返す。取る間に消えた物は、その行だけ捨てる。"""
        root = self.cache_root
        if root is None:
            return []
        try:
            entries = list(os.scandir(root))
        except OSError:
            return []
        found: list[tuple[dict, str | None]] = []
        for entry in entries:
            if not _ID_RE.fullmatch(entry.name):
                continue
            try:
                st = entry.stat(follow_symlinks=False)
                if not _plain_dir(st):
                    continue
                folder = Path(entry.path)
                sizes, unexpected = _scan_folder(folder)
                meta = _read_meta(folder)
                mtime_ns = os.lstat(folder).st_mtime_ns
            except OSError:
                continue
            key = _meta_key(meta)
            samples = _meta_samples(meta)
            try:
                seconds = (samples / self.sample_rate) if samples is not None else None
            except OverflowError:   # 長さを計算できないほど大きい数。その行だけ「壊れた結果」（一覧の全部を落とさない）
                samples = seconds = None
            src = _meta_source_path(meta)
            # 開く口（JobManager.open_cached）が断る物は、一覧でも「壊れた結果」と言う（元の曲のパスが無い物を含む）
            valid = key is not None and samples is not None and src is not None and not unexpected
            if valid:
                need = samples * self.channels * _BYTES_PER_SAMPLE
                valid = all(sizes.get(name, -1) >= need for name in _STEM_FILES)
            row = {
                "id": entry.name,
                "key": key,
                "title": None,
                "artist": None,
                "album": None,
                "folder": _folder_of(src),
                "seconds": seconds,
                "bytes": sum(sizes.values()),
                "valid": valid,
                "stale": False,
                "unexpected": unexpected,
                "song_exists": False,
                "mtime_ns": mtime_ns,
            }
            found.append((row, src))
        found.sort(key=lambda item: (-item[0]["mtime_ns"], item[0]["id"]))
        return found

    @staticmethod
    def _tag_key(path: str) -> tuple | None:
        """曲のファイルが在る時だけ、タグを覚える時の鍵（パス・大きさ・更新の時刻）を返す。"""
        try:
            st = os.stat(path)
        except (OSError, ValueError):   # ValueError: OS が受けない字（NUL など）が入ったパス。その行だけ「曲が無い」扱い
            return None
        return (path, st.st_size, st.st_mtime_ns) if stat.S_ISREG(st.st_mode) else None

    def _read_song_tags(self, path: str) -> tuple:
        """ffmpeg で曲のファイルのタグ（曲名・アーティスト・アルバム）を 1 回で読む。
        失敗（ffmpeg が無い・時間切れ・読めない）と、無いタグは None。アーティストは、無ければ album_artist。"""
        args = [self.ffmpeg, "-v", "error", "-i", path, "-f", "ffmetadata", "-"]
        try:
            result = self._run(args, self.tag_timeout_sec)
            if result.returncode != 0:
                return _NO_TAGS
            out = result.stdout
            text = out.decode("utf-8", errors="replace") if isinstance(out, bytes) else str(out)
        except (OSError, subprocess.SubprocessError, ValueError):
            return _NO_TAGS
        tags = _parse_ffmetadata(text)
        return tags.get("title"), tags.get("artist") or tags.get("album_artist"), tags.get("album")

    def refresh_tags(self) -> int:
        """まだ読んでいない曲のタグを、1 曲ずつ読んで覚える。読んだ数を返す。一覧は、先に名前だけで出してよい（呼び手が後から呼ぶ）。"""
        count = 0
        for _row, src in self._scan():
            tag_key = self._tag_key(src) if src else None
            if tag_key is None:
                continue
            with self._tags_lock:
                if tag_key in self._tags:
                    continue
            tags = self._read_song_tags(src)
            with self._tags_lock:
                self._tags[tag_key] = tags
            count += 1
        return count

    def list_songs(self, *, read_tags: bool = False) -> dict:
        """一覧と合計。`read_tags` が偽なら、覚えているタグだけを使う（ffmpeg を起こさない）。
        title は、タグの曲名 → 元のファイルの名前（拡張子なし）→ None（画面が「名前なし」の文を出す）。
        unread_tags は、まだタグを読んでいない曲のファイル（パス・大きさ・更新の時刻）。画面へは渡さない。"""
        if read_tags:
            self.refresh_tags()
        rows = []
        unread = []
        seen_keys: set[str] = set()
        total = 0
        for row, src in self._scan():
            tag_key = self._tag_key(src) if src else None
            row["song_exists"] = tag_key is not None
            tags = _NO_TAGS
            if tag_key is not None:
                with self._tags_lock:
                    if tag_key not in self._tags:
                        unread.append(tag_key)
                    tags = self._tags.get(tag_key, _NO_TAGS)
            title, row["artist"], row["album"] = tags
            if title is None and src:
                title = PureWindowsPath(src).stem or None
            row["title"] = title
            if row["valid"]:
                row["stale"] = row["key"] in seen_keys   # 新しい順に見ているので、2 つ目以降が古い結果
                seen_keys.add(row["key"])
            total += row["bytes"]
            rows.append(row)
        warn_bytes = self.warn_gb * _BYTES_PER_GB
        return {"items": rows, "count": len(rows), "total_bytes": total,
                "warn_bytes": warn_bytes, "warn": total > warn_bytes, "unread_tags": unread}

    # ------------------------------------------------------------------ 消す（この部品で、消すのはここだけ）
    def _reject(self, reason: str, cache_id: Any) -> dict:
        self._log("library_delete_rejected", id=cache_id if isinstance(cache_id, str) else None, reason=reason)
        return {"ok": False, "reason": reason}

    def delete(self, cache_id: Any, key: Any, *, busy: bool = False, open_key: str | None = None) -> dict:
        """1 件の分離結果を消す。確かめのどれかが外れたら、何も消さずに理由を返す。

        cache_id: 一覧の行の id（フォルダの名前）。key: 一覧の行の key（指紋が読める結果は、壊れていても、その指紋。
        meta.json が無い・読めない・指紋が無い結果だけ None）。
        busy: 親の状態が A・S・R でない（B・C・D・G）。open_key: いま開いている曲の指紋（開いていなければ None）。
        返す形: {"ok": True, "id", "bytes", "files"} か {"ok": False, "reason", ("deleted", "left")}。
        """
        if busy:
            return self._reject(R_BUSY, cache_id)
        if not isinstance(cache_id, str) or not _ID_RE.fullmatch(cache_id):
            return self._reject(R_BAD_ID, cache_id)
        if key is not None and normalize_key(key) is None:
            return self._reject(R_BAD_KEY, cache_id)
        want_key = None if key is None else normalize_key(key)
        root = self.cache_root
        if root is None:
            return self._reject(R_NOT_FOUND, cache_id)
        folder = root / cache_id
        try:
            st = os.lstat(folder)
        except FileNotFoundError:
            return self._reject(R_NOT_FOUND, cache_id)
        except OSError:
            return self._reject(R_NOT_PLAIN, cache_id)
        if not _plain_dir(st):
            return self._reject(R_NOT_PLAIN, cache_id)
        # 解決した親が置き場と同じ（置き場の直下の 1 つ）
        if os.path.normcase(os.path.dirname(os.path.realpath(folder))) != os.path.normcase(os.path.realpath(root)):
            return self._reject(R_NOT_PLAIN, cache_id)
        # 中身の名前と種類を、何かを読む前に見る（知らない物・リンク・フォルダが 1 つでも在れば、何も開かずに断る）
        try:
            sizes, unexpected = _scan_folder(folder)
        except OSError:
            return self._reject(R_NOT_FOUND, cache_id)
        if unexpected:
            return self._reject(R_UNEXPECTED, cache_id)
        # meta.json の指紋が、画面が言った指紋と同じ（指紋が読めない物は、画面も null と言った時だけ）
        if _meta_key(_read_meta(folder)) != want_key:
            return self._reject(R_KEY_MISMATCH, cache_id)
        # いま開いている曲と同じ指紋の結果は、どれも消さない
        if open_key is not None and want_key == normalize_key(open_key):
            return self._reject(R_IN_USE, cache_id)
        ident = (st.st_dev, st.st_ino)
        # meta.json を最初に。途中で止まっても、残りは「壊れた結果」（開けない・もう一度消せる）として一覧に出る
        order = [name for name in (META_NAME, *_STEM_FILES) if name in sizes]
        total = sum(sizes.values())
        deleted = 0
        for name in order:
            # 1 つ消すたびに、フォルダが確かめた時と同じ物かを見直す（途中で、別の場所を指す物へ差し替わったら、そこで止まる）
            if not self._same_folder(folder, ident):
                rest = order[deleted:]
                return self._partial(cache_id, deleted, rest)
            try:
                os.unlink(folder / name)
            except OSError:
                return self._partial(cache_id, deleted, order[deleted:])
            deleted += 1
        if not self._same_folder(folder, ident):
            return self._partial(cache_id, deleted, [])
        try:
            os.rmdir(folder)
        except OSError:
            return self._partial(cache_id, deleted, [])
        self._log("library_deleted", id=cache_id, bytes=total, files=deleted)
        return {"ok": True, "id": cache_id, "bytes": total, "files": deleted}

    @staticmethod
    def _same_folder(folder: Path, ident: tuple) -> bool:
        """`folder` が、確かめた時と同じ通常のフォルダか（リンク・ジャンクションでなく、ファイルの番号が同じ）。
        見直しと消すの間の、ごく短い隙間までは塞げない（OS の口が、フォルダを握ったまま中を消す形を持たないため）。"""
        try:
            now = os.lstat(folder)
        except OSError:
            return False
        return _plain_dir(now) and (now.st_dev, now.st_ino) == ident

    def _partial(self, cache_id: str, deleted: int, left: list[str]) -> dict:
        self._log("library_delete_partial", id=cache_id, deleted=deleted, left=left)
        return {"ok": False, "reason": R_PARTIAL, "deleted": deleted, "left": left}
