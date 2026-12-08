"""Copying a file from a share (read with xbmcvfs) to this device (written with plain Python).

The copy grows as <name>.part and is renamed when it is complete. An interrupted copy goes on
where it stopped.
"""

from __future__ import annotations

import os
import shutil
from typing import Any, Callable

import xbmcvfs

CHUNK = 1 << 20
RESERVE = 200 << 20  # free space left on the device after a download


class DownloadError(Exception):
    """The copy failed. retry=True: the share is not reachable now, try again later."""

    def __init__(self, message: str, retry: bool = False) -> None:
        super().__init__(message)
        self.retry = retry


def free_space(folder: str) -> int:
    return shutil.disk_usage(folder).free


def read_all(vfs: Any, path: str) -> bytes:
    file = vfs.File(path)
    try:
        parts = []
        while True:
            chunk = bytes(file.readBytes(CHUNK))
            if not chunk:
                return b"".join(parts)
            parts.append(chunk)
    finally:
        file.close()


class Copier:
    def __init__(
        self,
        vfs: Any = xbmcvfs,
        space: Callable[[str], int] = free_space,
        chunk: int = CHUNK,
    ) -> None:
        self.vfs = vfs
        self.space = space
        self.chunk = chunk

    def copy(
        self,
        remote: str,
        local: str,
        progress: Callable[[int, int], None],
        stop: Callable[[], bool],
    ) -> bool:
        """True when the copy is complete, False when stop() asked to pause (the part stays)."""
        if not self.vfs.exists(remote):
            raise DownloadError(f"{remote} is not reachable", retry=True)
        folder = os.path.dirname(local)
        os.makedirs(folder, exist_ok=True)
        part = local + ".part"
        source = self.vfs.File(remote)
        try:
            total = int(source.size())
            done = os.path.getsize(part) if os.path.isfile(part) else 0
            if total <= 0 or done > total:
                done = 0  # unknown size or a different file: start again
            needed = max(0, total - done)
            if needed + RESERVE > self.space(folder):
                raise DownloadError(f"not enough free space ({needed >> 20} MB needed)")
            if done:
                source.seek(done, 0)
            with open(part, "ab" if done else "wb") as target:
                while not stop():
                    chunk = source.readBytes(self.chunk)
                    if not chunk:
                        break
                    target.write(chunk)
                    done += len(chunk)
                    progress(done, total)
                else:
                    return False
        finally:
            source.close()
        if total > 0 and done != total:
            raise DownloadError(f"incomplete: {done} of {total} bytes", retry=True)
        os.replace(part, local)
        return True
