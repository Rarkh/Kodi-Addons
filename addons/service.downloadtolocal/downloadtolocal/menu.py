"""Program add-on menu and RunScript actions (called from the settings dialog)."""

from __future__ import annotations

import os
from typing import Any

import xbmcaddon
import xbmcgui
import xbmcvfs

from .client import profile, send
from .config import SETTING_FOLDERS, download_root, format_folders, parse_folders
from .copier import free_space
from .paths import folder_slash, human_size, is_remote
from .runtime import load_pil
from .store import DONE, FAILED, QUEUED, Index, read_json
from .ui import make_tr
from .worker import STATUS_FILE

ADDON = xbmcaddon.Addon()
HEADING = ADDON.getAddonInfo("name")
FOLDER_DIALOG = 0
MSG_CONFIRM, MSG_REMOVING, MSG_FETCH, MSG_ADD = 30203, 30204, 30209, 30210
MSG_STOP_WATCHING, MSG_CHOOSE, MSG_NO_COPIES, MSG_STATUS = 30211, 30212, 30213, 30214
MSG_NOTHING, MSG_SCANNING, MSG_NOT_SET, MSG_NONE = 30215, 30216, 30219, 30221


def tr(string_id: int, *args: Any) -> str:
    return make_tr(ADDON)(string_id, *args)


def load_index() -> Index:
    index = Index(os.path.join(profile(), "index.json"))
    index.load()
    return index


def show_status() -> None:
    index = load_index()
    status = read_json(os.path.join(profile(), STATUS_FILE), {})
    root = download_root(ADDON, xbmcvfs.translatePath)
    free = human_size(free_space(root)) if root and os.path.isdir(root) else "-"
    current = f"{status['current']} ({status.get('percent', 0)} %)" if status.get("current") else ""
    done = index.with_state(DONE)
    failed = ", ".join(entry.title for entry in index.with_state(FAILED))
    folders = parse_folders(ADDON.getSettingString(SETTING_FOLDERS))
    text = tr(
        MSG_STATUS,
        root or tr(MSG_NOT_SET),
        free,
        current or tr(MSG_NOTHING),
        len(index.with_state(QUEUED)),
        len(done),
        human_size(sum(entry.size for entry in done)),
        failed or tr(MSG_NONE),
        "".join(f"\n    {folder}" for folder in folders) or tr(MSG_NONE),
        "Pillow" if load_pil() else "Python",
    )
    xbmcgui.Dialog().textviewer(HEADING, text)


def show_copies() -> None:
    done = load_index().with_state(DONE)
    if not done:
        xbmcgui.Dialog().ok(HEADING, tr(MSG_NO_COPIES))
        return
    labels: list[str | xbmcgui.ListItem] = [
        f"{entry.title}  ({human_size(entry.size)})" for entry in done
    ]
    choice = xbmcgui.Dialog().select(HEADING, labels)
    if choice >= 0 and xbmcgui.Dialog().yesno(HEADING, tr(MSG_CONFIRM, 1)):
        send({"action": "remove", "items": [{"remote": done[choice].remote}]})
        xbmcgui.Dialog().notification(HEADING, tr(MSG_REMOVING))


def add_watchfolder(folders: list[str]) -> None:
    dialog = xbmcgui.Dialog()
    chosen = dialog.browseSingle(FOLDER_DIALOG, tr(MSG_CHOOSE), "video")
    folder = folder_slash(chosen) if chosen else ""
    if not is_remote(folder) or folder in folders:
        return
    ADDON.setSettingString(SETTING_FOLDERS, format_folders([*folders, folder]))
    if dialog.yesno(HEADING, tr(MSG_FETCH)):
        send({"action": "fetch", "folder": folder})


def edit_watchfolders() -> None:
    while True:
        folders = parse_folders(ADDON.getSettingString(SETTING_FOLDERS))
        choice = xbmcgui.Dialog().select(HEADING, [*folders, tr(MSG_ADD)])
        if choice < 0:
            return
        if choice == len(folders):
            add_watchfolder(folders)
        elif xbmcgui.Dialog().yesno(HEADING, tr(MSG_STOP_WATCHING, folders[choice])):
            del folders[choice]
            ADDON.setSettingString(SETTING_FOLDERS, format_folders(folders))


def scan_now() -> None:
    send({"action": "scan"})
    xbmcgui.Dialog().notification(HEADING, tr(MSG_SCANNING))


ACTIONS = {
    "status": (30011, show_status),
    "copies": (30012, show_copies),
    "watchfolders": (30002, edit_watchfolders),
    "scan": (30013, scan_now),
}


def run(argv: list[str]) -> None:
    """RunScript(service.downloadtolocal,<action>) runs one action; otherwise show the menu."""
    name = argv[1] if len(argv) > 1 else ""
    if name not in ACTIONS:
        keys = list(ACTIONS)
        choice = xbmcgui.Dialog().select(HEADING, [tr(ACTIONS[k][0]) for k in keys])
        if choice < 0:
            return
        name = keys[choice]
    ACTIONS[name][1]()
