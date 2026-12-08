"""Watch folders: video files that newly appear in folders on the share.

The first look at a folder only notes what is there. A new file is reported once its size did
not change between two looks (it may still be copied to the share).
"""

from __future__ import annotations

from typing import Any, Callable, Iterable

from .paths import folder_slash, is_video
from .store import read_json, write_json

MAX_DEPTH = 8


def list_videos(vfs: Any, folder: str, depth: int = 0) -> list[str]:
    """All video files below a folder (folder ends with "/")."""
    dirs, files = vfs.listdir(folder)
    found = [folder + name for name in files if is_video(name)]
    if depth < MAX_DEPTH:
        for name in dirs:
            found += list_videos(vfs, f"{folder}{name}/", depth + 1)
    return found


def file_size(vfs: Any) -> Callable[[str], int]:
    def size(path: str) -> int:
        try:
            return int(vfs.Stat(path).st_size())
        except Exception:  # noqa: BLE001  (Stat raises various errors)
            return -1

    return size


class Watcher:
    def __init__(self, vfs: Any, path: str, size: Callable[[str], int] | None = None) -> None:
        self.vfs = vfs
        self.path = path
        self.size = size or file_size(vfs)
        self.known: dict[str, list[str]] = {}  # folder -> files seen there
        self.pending: dict[str, int] = {}  # new file -> size at the last look

    def load(self) -> None:
        data = read_json(self.path, {})
        data = data if isinstance(data, dict) else {}
        self.known = dict(data.get("known") or {})
        self.pending = dict(data.get("pending") or {})

    def save(self) -> None:
        write_json(self.path, {"known": self.known, "pending": self.pending})

    def reachable(self, folder: str) -> bool:
        return bool(self.vfs.exists(folder))

    def remember(self, folder: str, files: Iterable[str]) -> None:
        folder = folder_slash(folder)
        self.known[folder] = sorted(set(self.known.get(folder, [])) | set(files))

    def scan(self, folders: Iterable[str]) -> list[str]:
        """New files that are complete; folders that cannot be reached now are left alone."""
        folders = [folder_slash(f) for f in folders]
        ready: list[str] = []
        for folder in folders:
            if self.reachable(folder):
                ready += self._scan_folder(folder)
        self.known = {f: files for f, files in self.known.items() if f in folders}
        self.pending = {
            path: size
            for path, size in self.pending.items()
            if path.startswith(tuple(folders)) and path not in ready
        }
        return ready

    def _scan_folder(self, folder: str) -> list[str]:
        found = set(list_videos(self.vfs, folder))
        if folder not in self.known:
            self.known[folder] = sorted(found)  # the first look only notes what is there
            return []
        known = set(self.known[folder])
        ready = []
        for path in sorted(found - known):
            size = self.size(path)
            if size > 0 and self.pending.get(path) == size:
                ready.append(path)
            else:
                self.pending[path] = size
        self.known[folder] = sorted((known & found) | set(ready))
        return ready
