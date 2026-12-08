"""The list of local copies and queued downloads (index.json in the add-on profile).

The service is the only writer; the menu and the context menu only read it.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass, field, fields
from typing import Any

QUEUED, DONE, FAILED = "queued", "done", "failed"


@dataclass
class Entry:
    remote: str  # the file on the share, as Kodi names it
    local: str  # the copy on this device
    title: str = ""
    dbtype: str = ""  # movie / episode, "" if not (yet) in the library
    dbid: int = 0
    state: str = QUEUED
    size: int = 0
    seq: int = 0  # order of the queue
    sidecars: list[str] = field(default_factory=list)  # subtitles copied with the video
    art_key: str = ""  # the artwork that got the badge (poster / thumb)
    art_orig: str = ""  # its value before
    art_badge: str = ""  # the badge image set instead
    error: str = ""


def read_json(path: str, default: Any) -> Any:
    try:
        with open(path, encoding="utf-8") as file:
            return json.load(file)
    except (OSError, ValueError):
        return default


def write_json(path: str, data: Any) -> None:
    """Write via a temporary file, so a reader never sees half a file."""
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as file:
        json.dump(data, file, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


ENTRY_FIELDS = frozenset(f.name for f in fields(Entry))


def to_entry(item: Any) -> Entry | None:
    if not isinstance(item, dict):
        return None
    try:
        return Entry(**{key: value for key, value in item.items() if key in ENTRY_FIELDS})
    except TypeError:  # remote or local missing
        return None


class Index:
    def __init__(self, path: str) -> None:
        self.path = path
        self.lock = threading.RLock()  # the player callbacks read while the worker writes
        self.entries: dict[str, Entry] = {}

    def load(self) -> None:
        data = read_json(self.path, {})
        items = data.get("entries", []) if isinstance(data, dict) else []
        entries = {e.remote: e for e in map(to_entry, items) if e}
        with self.lock:
            self.entries = entries

    def save(self) -> None:
        with self.lock:
            data = {"entries": [asdict(entry) for entry in self.all()]}
        write_json(self.path, data)

    def get(self, remote: str) -> Entry | None:
        with self.lock:
            return self.entries.get(remote)

    def put(self, entry: Entry) -> None:
        with self.lock:
            if not entry.seq:
                entry.seq = max((e.seq for e in self.entries.values()), default=0) + 1
            self.entries[entry.remote] = entry

    def drop(self, remote: str) -> None:
        with self.lock:
            self.entries.pop(remote, None)

    def all(self) -> list[Entry]:
        with self.lock:
            return sorted(self.entries.values(), key=lambda entry: entry.seq)

    def with_state(self, state: str) -> list[Entry]:
        return [entry for entry in self.all() if entry.state == state]

    def local_copy(self, remote: str) -> Entry | None:
        """The finished copy of a network file, if it is still on this device."""
        entry = self.get(remote)
        if entry and entry.state == DONE and os.path.isfile(entry.local):
            return entry
        return None

    def by_local(self, local: str) -> Entry | None:
        """The finished copy stored at this path of the device (played directly)."""
        wanted = same_path(local)
        for entry in self.with_state(DONE):
            if same_path(entry.local) == wanted:
                return entry
        return None


def same_path(path: str) -> str:
    return os.path.normcase(os.path.normpath(path)) if path else ""
