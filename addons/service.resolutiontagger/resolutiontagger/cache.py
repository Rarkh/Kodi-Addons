"""A small file cache for the widget: every plugin call is a new Python run, so the result is
kept in a file in the profile for a few seconds."""

from __future__ import annotations

import json
import os
from typing import Any, Callable

CACHE_FILE = "widget_cache.json"


class Cache:
    def __init__(self, path: str, seconds: float, now: Callable[[], float]) -> None:
        self.path = path
        self.seconds = seconds
        self.now = now

    def _read(self) -> dict[str, Any]:
        try:
            with open(self.path, encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def get(self, key: str) -> Any:
        """The stored value, None if missing, too old or switched off (0 seconds)."""
        if self.seconds <= 0:
            return None
        slot = self._read().get(key)
        if not isinstance(slot, dict) or not isinstance(slot.get("time"), (int, float)):
            return None
        age = self.now() - slot["time"]
        return slot.get("value") if 0 <= age < self.seconds else None

    def put(self, key: str, value: Any) -> None:
        if self.seconds <= 0:
            return
        now = self.now()
        data = {
            k: v
            for k, v in self._read().items()
            if isinstance(v, dict)
            and isinstance(v.get("time"), (int, float))
            and 0 <= now - v["time"] < self.seconds
        }
        data[key] = {"time": now, "value": value}
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as handle:
                json.dump(data, handle)
        except OSError:
            pass  # without a cache the widget is only slower

    def clear(self) -> None:
        try:
            os.remove(self.path)
        except OSError:
            pass  # no cache file: nothing to clear
