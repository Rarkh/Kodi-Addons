"""Settings of the add-on as one value object."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

from .paths import folder_slash

SETTING_FOLDERS = "watchfolders"
SEPARATOR = "|"


@dataclass(frozen=True)
class Config:
    download_root: str  # a folder on this device ("" if not set or not local)
    watchfolders: tuple[str, ...]
    scan_interval: float
    redirect: bool
    badge: bool
    pause_while_playing: bool
    show_progress: bool
    debug: bool


def parse_folders(text: str) -> list[str]:
    folders: list[str] = []
    for part in text.split(SEPARATOR):
        folder = folder_slash(part.strip()) if part.strip() else ""
        if folder and folder not in folders:
            folders.append(folder)
    return folders


def format_folders(folders: list[str]) -> str:
    return SEPARATOR.join(folders)


def download_root(addon: Any, translate: Callable[[str], str]) -> str:
    """The download folder as a path of this device; "" if none is set or it is on a share."""
    configured = addon.getSettingString("download_path").strip()
    root = translate(configured) if configured else ""
    return "" if "://" in root else root


def load_config(addon: Any, translate: Callable[[str], str]) -> Config:
    return Config(
        download_root=download_root(addon, translate),
        watchfolders=tuple(parse_folders(addon.getSettingString(SETTING_FOLDERS))),
        scan_interval=max(5, addon.getSettingInt("scan_interval")) * 60.0,
        redirect=addon.getSettingBool("redirect"),
        badge=addon.getSettingBool("badge"),
        pause_while_playing=addon.getSettingBool("pause_while_playing"),
        show_progress=addon.getSettingBool("show_progress"),
        debug=addon.getSettingBool("debug"),
    )
