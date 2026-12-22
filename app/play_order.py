"""Choose the next or previous playlist track."""

from collections import deque
from random import Random


MODES = ("off", "all", "one", "shuffle")


def _normalize_mode(mode):
    return mode if isinstance(mode, str) and mode in MODES else "off"


def _result(action, key=None):
    return {"action": action, "key": key}


def _ordered(keys, now_key, direction, source, mode):
    if direction == "next" and source == "ended" and mode == "one":
        return _result("same", now_key) if now_key is not None else _result("stop")
    if not keys:
        return _result("stop")
    try:
        index = keys.index(now_key)
    except ValueError:
        if direction == "next" and (source == "button" or mode == "all"):
            return _result("open", keys[0])
        return _result("stop")

    target = index + (1 if direction == "next" else -1)
    if 0 <= target < len(keys):
        return _result("open", keys[target])
    if mode != "all":
        return _result("stop")
    if len(keys) == 1:
        return _result("same", now_key)
    return _result("open", keys[target % len(keys)])


class PlayOrder:
    def __init__(self, rng=None, history_max=200):
        self._rng = Random() if rng is None else rng
        self._played = set()
        self._history = deque(maxlen=history_max)

    def reset(self) -> None:
        self._played.clear()
        self._history.clear()

    def decide(self, keys, now_key, direction, source, mode) -> dict:
        mode = _normalize_mode(mode)
        if mode != "shuffle":
            self.reset()
            return _ordered(keys, now_key, direction, source, mode)
        if not keys:
            return _result("stop")
        if direction == "prev":
            while self._history:
                key = self._history.pop()
                if key != now_key and key in keys:
                    return _result("open", key)
            if len(keys) == 1 and keys[0] == now_key:
                return _result("same", now_key)
            return _result("stop")

        candidates = [
            key for key in keys if key != now_key and key not in self._played
        ]
        if not candidates:
            candidates = [key for key in keys if key != now_key]
            if not candidates:
                return _result("same", now_key)
            self._played.clear()
        key = self._rng.choice(candidates)
        if now_key is not None:
            self._history.append(now_key)
        if now_key in keys:
            self._played.add(now_key)
        self._played.add(key)
        return _result("open", key)

    def peek(self, keys, now_key, direction, mode) -> bool:
        mode = _normalize_mode(mode)
        if mode != "shuffle":
            return _ordered(keys, now_key, direction, "button", mode)["action"] != "stop"
        if direction == "next":
            return bool(keys)
        return (len(keys) == 1 and keys[0] == now_key) or any(
            key != now_key and key in keys for key in self._history
        )
