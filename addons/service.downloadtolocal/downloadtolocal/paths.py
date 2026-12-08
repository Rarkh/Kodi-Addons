"""Path helpers: which files are videos and where a network file goes on this device."""

from __future__ import annotations

import os
import posixpath
import re
from typing import Iterable

VIDEO_EXT = frozenset(
    (".mkv", ".mp4", ".m4v", ".avi", ".mov", ".wmv", ".ts", ".m2ts", ".mts", ".mpg", ".mpeg",
     ".webm", ".flv", ".iso", ".divx", ".ogm", ".vob")
)  # fmt: skip
SIDECAR_EXT = frozenset((".srt", ".ass", ".ssa", ".sub", ".idx", ".vtt", ".smi", ".sup"))
# Kodi paths that are not plain files on a share (or are already local)
NOT_DOWNLOADABLE = (
    "stack://", "rar://", "zip://", "archive://", "plugin://", "pvr://", "videodb://",
    "multipath://", "special://", "file://",
)  # fmt: skip
UNSAFE = re.compile(r'[<>:"|?*\x00-\x1f]')


def is_remote(path: str) -> bool:
    """A file on a share Kodi can read (smb://, nfs://, ...), not a local or virtual path."""
    return "://" in path and not path.lower().startswith(NOT_DOWNLOADABLE)


def extension(path: str) -> str:
    return posixpath.splitext(path)[1].lower()


def is_video(path: str) -> bool:
    return extension(path) in VIDEO_EXT


def folder_slash(path: str) -> str:
    return path if path.endswith("/") else path + "/"


def split(path: str) -> tuple[str, str]:
    """"smb://nas/a/b.mkv" -> ("smb://nas/a/", "b.mkv")."""
    cut = path.rfind("/") + 1
    return path[:cut], path[cut:]


def is_sidecar(video_name: str, other: str) -> bool:
    """A subtitle that belongs to the video: same name stem, a subtitle extension."""
    stem = posixpath.splitext(video_name)[0].lower() + "."
    return extension(other) in SIDECAR_EXT and other.lower().startswith(stem)


def last_segment(folder: str) -> str:
    return folder.rstrip("/").rsplit("/", 1)[-1]


def safe(segment: str) -> str:
    """A file or folder name every platform accepts."""
    return UNSAFE.sub("_", segment).strip().rstrip(".") or "_"


def local_target(remote: str, roots: Iterable[str], base: str) -> str:
    """Where a network file is stored: below the download folder, in the same folders as below the
    source (or watch folder) it is in, starting with that source's folder name."""
    matching = [folder_slash(r) for r in roots if remote.startswith(folder_slash(r))]
    if matching:
        root = max(matching, key=len)
        parts = [last_segment(root), *remote[len(root) :].split("/")]
    else:
        folder, name = split(remote)
        parts = [last_segment(folder), name]
    return os.path.join(base, *(safe(part) for part in parts if part))


def human_size(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def clock(seconds: float) -> str:
    whole = int(seconds)
    return f"{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}"
