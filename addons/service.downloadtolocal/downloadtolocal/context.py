"""The context menu (long press): download, delete the local copy, watch a show's folder."""

from __future__ import annotations

import os
import sys
from dataclasses import asdict
from typing import Any

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .client import profile, send
from .config import SETTING_FOLDERS, download_root, format_folders, parse_folders
from .library import Item, Rpc, RpcError, get_playstate, items_for, make_rpc, show_folder
from .paths import folder_slash, is_remote, is_video
from .player import SEEK_MIN_S
from .store import Entry, Index
from .ui import make_ask_resume, make_tr

ADDON = xbmcaddon.Addon()
HEADING = ADDON.getAddonInfo("name")
MSG_QUEUED, MSG_NOTHING, MSG_NO_FOLDER, MSG_CONFIRM = 30200, 30201, 30202, 30203
MSG_REMOVING, MSG_WATCHING, MSG_FETCH, MSG_NO_COPY = 30204, 30208, 30209, 30222


def tr(string_id: int, *args: Any) -> str:
    return make_tr(ADDON)(string_id, *args)


def notify(text: str) -> None:
    xbmcgui.Dialog().notification(HEADING, text)


def selected_items(rpc: Rpc, listitem: Any) -> list[Item]:
    """The files of the item the menu was opened on (a library item or a file on a share)."""
    tag = listitem.getVideoInfoTag()
    dbtype, dbid = tag.getMediaType(), tag.getDbId()
    if dbid > 0 and dbtype:
        return items_for(rpc, dbtype, dbid)
    path = listitem.getPath()
    return [Item(path, title=listitem.getLabel())] if is_video(path) and is_remote(path) else []


def download(rpc: Rpc, listitem: Any) -> None:
    if not download_root(ADDON, xbmcvfs.translatePath):
        xbmcgui.Dialog().ok(HEADING, tr(MSG_NO_FOLDER))
        ADDON.openSettings()
        return
    items = selected_items(rpc, listitem)
    if not items:
        notify(tr(MSG_NOTHING))
        return
    send({"action": "download", "items": [asdict(item) for item in items]})
    notify(tr(MSG_QUEUED, len(items)))


def remove(rpc: Rpc, listitem: Any) -> None:
    items = selected_items(rpc, listitem)
    if items and xbmcgui.Dialog().yesno(HEADING, tr(MSG_CONFIRM, len(items))):
        send({"action": "remove", "items": [asdict(item) for item in items]})
        notify(tr(MSG_REMOVING))


def watch(rpc: Rpc, listitem: Any) -> None:
    """Make the show's folder a watch folder: new episodes are downloaded automatically."""
    tag = listitem.getVideoInfoTag()
    folder = folder_slash(show_folder(rpc, tag.getMediaType(), tag.getDbId()))
    folders = parse_folders(ADDON.getSettingString(SETTING_FOLDERS))
    if folder not in folders:
        ADDON.setSettingString(SETTING_FOLDERS, format_folders([*folders, folder]))
    if xbmcgui.Dialog().yesno(HEADING, tr(MSG_FETCH)):
        send({"action": "fetch", "folder": folder})
    notify(tr(MSG_WATCHING, folder))


def local_copy(items: list[Item]) -> Entry | None:
    index = Index(os.path.join(profile(), "index.json"))
    index.load()
    for item in items:
        entry = index.local_copy(item.remote)
        if entry:
            return entry
    return None


def play(rpc: Rpc, listitem: Any) -> None:
    """Play the local copy without touching the network (works without the NAS)."""
    entry = local_copy(selected_items(rpc, listitem))
    if entry is None:
        notify(tr(MSG_NO_COPY))
        return
    start = get_playstate(rpc, entry.dbtype, entry.dbid)[1] if entry.dbid else 0.0
    if start >= SEEK_MIN_S:
        answer = make_ask_resume(tr)(start)
        if answer is None:
            return
        start = start if answer else 0.0
    item = xbmcgui.ListItem(entry.title, path=entry.local)
    if start >= SEEK_MIN_S:
        item.setProperty("StartOffset", str(start))
    xbmc.Player().play(entry.local, item)


ACTIONS = {"download": download, "remove": remove, "watch": watch, "play": play}


def run(action: str, listitem: Any = None) -> None:
    item = listitem or getattr(sys, "listitem", None)
    if item is None:
        return
    try:
        ACTIONS[action](make_rpc(xbmc.executeJSONRPC), item)
    except RpcError as exc:
        xbmc.log(f"[DownloadToLocal] {action} failed: {exc}", xbmc.LOGWARNING)
        xbmcgui.Dialog().ok(HEADING, str(exc))
