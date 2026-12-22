"""曲の並びを版 1 の JSON に保存する。"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
from pathlib import Path

from stemcore import config

FORMAT_VERSION = 1
_KEY_RE = re.compile(r"[0-9a-f]{64}")
PREVIOUS_NAME = "Previous list"  # 前の版が自動で残した列を、移すときの名前


def _valid_key(key) -> bool:
    return isinstance(key, str) and _KEY_RE.fullmatch(key) is not None


def _valid_item(path, title) -> bool:
    return isinstance(path, str) and path != "" and isinstance(title, str)


def _result(reason: str | None = None) -> dict:
    return {"ok": reason is None, "reason": reason}


def _base(root=None) -> Path:
    """書く根。from_config も、一覧のフォルダ・移し替えも、ここを通る。"""
    return Path(root) if root is not None else config.DATA_ROOT


def list_folder(root=None) -> Path:
    """名前を付けた一覧を置くフォルダ（保存・開く窓の、はじめの場所）。"""
    return _base(root) / config.load()["app"]["playlist_dir"]


def list_suffix() -> str:
    return config.load()["app"]["playlist_suffix"]


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_digest(path) -> str | None:
    """ファイルの中身の指紋。読めないときは None。"""
    try:
        return _digest(Path(path).read_bytes())
    except OSError:
        return None


def read_list(path, max_items) -> tuple[list[dict], str | None]:
    """一覧のファイルの (列, 中身の指紋)。読めないときは例外、版や形が違うときは列が空。
    読む時に省いた物（上限を超えた曲・同じ鍵の行・形の悪い行・2 つ目より後の一覧）が在れば、指紋は None
    （そのまま書き戻すと省いた物が消えるので、黙って書いてよい中身が無い）。"""
    data = Path(path).read_bytes()
    document = json.loads(data.decode("utf-8-sig"))
    items = PlaylistStore(path, max_items)._parse(document)[1]
    if not items:
        return [], None
    playlists = document["playlists"]
    whole = len(playlists) == 1 and len(items) == len(playlists[0]["items"])
    return items, _digest(data) if whole else None


def write_list(path, name: str, items: list[dict], *, exclusive: bool = False) -> str:
    """一覧のファイルを 1 つ書き（一時ファイルから置き換える）、書いた中身の指紋を返す。書けないときは例外。
    exclusive なら、そのパスに何か在る時は置き換えずに FileExistsError（先に空のファイルを排他で作り、名前を押さえる）。"""
    store = PlaylistStore(path, len(items))
    payload = {"version": FORMAT_VERSION, "playlists": [{"name": name, "items": items}]}
    if not exclusive:
        return _digest(store._write_atomic(payload))
    try:
        store.path.parent.mkdir(parents=True, exist_ok=True)
    except FileExistsError as exc:  # 親がファイル。「書く先が現れた」とは分ける
        raise NotADirectoryError(str(store.path.parent)) from exc
    store.path.open("xb").close()
    try:
        return _digest(store._write_atomic(payload))
    except BaseException:
        try:
            if store.path.stat().st_size == 0:  # 自分が押さえた空のファイルだけ片付ける
                store.path.unlink()
        except OSError:
            pass
        raise


def migrate_previous(max_items, log=None, root=None) -> None:
    """前の版が残した列のファイルに曲が在れば、一覧のフォルダへ移す。起動は止めない。"""
    try:
        source = _base(root) / config.load()["app"]["playlist_file"]
        if not source.is_file():
            return
        old = PlaylistStore(source, max_items)
        old.load()
        if not old.items():
            return
        folder, suffix = list_folder(root), list_suffix()
        folder.mkdir(parents=True, exist_ok=True)
        target, number = folder / f"{PREVIOUS_NAME}{suffix}", 1
        while os.path.lexists(target):
            number += 1
            target = folder / f"{PREVIOUS_NAME} ({number}){suffix}"
        os.rename(source, target)  # Windows の rename は、在る名前を上書きしない
    except Exception as exc:
        try:
            if log is not None:
                log.write("playlist_migrate_failed", error=f"{type(exc).__name__}: {exc}")
        except Exception:
            pass


class PlaylistStore:
    """同じインスタンスの読み書きを一つの錠で順に行う。path が None の列（session）は、ファイルを持たない。"""

    def __init__(self, path, max_items, log=None):
        self.path = None if path is None else Path(path)
        self.max_items = max_items
        self._log = log
        self._lock = threading.Lock()
        self._name = ""
        self._items: list[dict] = []
        self._later: list = []

    @classmethod
    def session(cls, max_items, log=None):
        """空から始まり、どこにも書かない列（窓を開いている間だけ持つ）。"""
        return cls(None, max_items, log)

    @classmethod
    def from_config(cls, log=None, root=None):
        app = config.load()["app"]
        store = cls(_base(root) / app["playlist_file"], app["playlist_max_items"], log)
        store.load()
        return store

    def load(self) -> None:
        with self._lock:
            try:
                self._name, self._items, self._later = self._read()
            except Exception:
                self._name, self._items, self._later = "", [], []

    def _read(self) -> tuple[str, list[dict], list]:
        with self.path.open(encoding="utf-8-sig") as source:
            return self._parse(json.load(source))

    def _parse(self, data) -> tuple[str, list[dict], list]:
        empty = ("", [], [])
        if not isinstance(data, dict):
            return empty
        version = data.get("version")
        if isinstance(version, bool) or version != FORMAT_VERSION:
            return empty
        playlists = data.get("playlists")
        if not isinstance(playlists, list) or not playlists:
            return empty
        first = playlists[0]
        if not isinstance(first, dict) or not isinstance(first.get("items"), list):
            return empty

        items = []
        seen = set()
        for raw in first["items"]:
            if len(items) >= self.max_items:
                break
            if not isinstance(raw, dict):
                continue
            key, path, title = raw.get("key"), raw.get("path"), raw.get("title")
            if _valid_key(key) and _valid_item(path, title) and key not in seen:
                seen.add(key)
                items.append({"key": key, "path": path, "title": title})
        name = first.get("name")
        return (name if isinstance(name, str) else "", items, playlists[1:])

    def items(self) -> list[dict]:
        with self._lock:
            return [item.copy() for item in self._items]

    def _index(self, key) -> int | None:
        return next((i for i, item in enumerate(self._items) if item["key"] == key), None)

    def add(self, key, path, title) -> dict:
        if not _valid_key(key):
            return _result("bad_key")
        if not _valid_item(path, title):
            return _result("bad_item")
        with self._lock:
            if self._index(key) is not None:
                return _result("duplicate")
            if len(self._items) >= self.max_items:
                return _result("full")
            return self._save([*self._items, {"key": key, "path": path, "title": title}])

    def remove(self, key) -> dict:
        if not _valid_key(key):
            return _result("bad_key")
        with self._lock:
            index = self._index(key)
            if index is None:
                return _result("not_found")
            items = self._items.copy()
            del items[index]
            return self._save(items)

    def move(self, key, to) -> dict:
        if not _valid_key(key):
            return _result("bad_key")
        with self._lock:
            index = self._index(key)
            if index is None:
                return _result("not_found")
            if type(to) is not int or not 0 <= to < len(self._items):
                return _result("out_of_range")
            if index == to:
                return _result()
            items = self._items.copy()
            items.insert(to, items.pop(index))
            return self._save(items)

    def replace(self, items: list[dict]) -> dict:
        """列を丸ごと置き換える。items は、read_list が返した形（検査済み）の物。"""
        with self._lock:
            return self._save([item.copy() for item in items])

    def _save(self, items: list[dict]) -> dict:
        """呼び出し元が錠を持つ。置き換え後にだけ中の列を更新する。"""
        if self.path is None:
            self._items = items
            return _result()
        try:
            self._write_atomic({
                "version": FORMAT_VERSION,
                "playlists": [{"name": self._name, "items": items}, *self._later],
            })
        except Exception as exc:
            try:
                if self._log is not None:
                    self._log.write("playlist_save_failed", error=f"{type(exc).__name__}: {exc}")
            except Exception:
                pass
            return _result("write_failed")
        self._items = items
        return _result()

    def _write_atomic(self, payload: dict) -> bytes:
        """書いた中身を返す。"""
        data = json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        # 失敗で残った同じ PID の一時ファイルは、次の書き込みで使い直す。
        with tmp.open("wb") as target:
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
        os.replace(tmp, self.path)
        return data
