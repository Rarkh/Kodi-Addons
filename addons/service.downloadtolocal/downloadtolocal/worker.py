"""The download worker: requests, the queue, local copies, badges and watch folders.

It runs in its own thread; it is the only code that changes the index.
"""

from __future__ import annotations

import os
import threading
import zlib
from dataclasses import dataclass
from typing import Any, Callable

from . import badge, inbox
from .badge import BadgeError
from .config import Config
from .copier import Copier, DownloadError, read_all
from .library import (
    Item,
    Rpc,
    RpcError,
    cached_texture,
    find_by_file,
    get_art,
    set_art,
    sources,
)
from .logger import DEBUG, WARNING, Log
from .paths import folder_slash, human_size, is_remote, is_sidecar, local_target, safe, split
from .store import DONE, FAILED, QUEUED, Entry, Index, write_json
from .watch import Watcher, list_videos

IDLE_S = 2.0  # wait between looks when there is nothing to do (a request wakes it earlier)
PEEK_S = 2.0  # a running download looks this often for new requests
RETRY_S = 300.0  # wait before trying again when the share was not reachable
SETTLE_S = 60.0  # look again this soon at a new file that may still be copied to the share
RECONCILE_S = 3600.0
ART_KEYS = {"movie": "poster", "episode": "thumb"}
STATUS_FILE = "status.json"
MSG_DOWNLOADED, MSG_FAILED, MSG_NEW_FILES = 30205, 30206, 30207


@dataclass
class WorkerEnv:
    index: Index
    watcher: Watcher
    copier: Copier
    rpc: Rpc
    vfs: Any
    ui: Any  # start(title, show), progress(percent, text), finish(), notify(text)
    tr: Callable[..., str]
    log: Log
    mono: Callable[[], float]
    profile: str  # the add-on profile folder on this device
    profile_url: str  # the same folder as special:// path (stored in the library)
    pil: Any = None  # PIL.Image if Kodi offers it


def to_item(data: Any) -> Item | None:
    if not isinstance(data, dict) or not isinstance(data.get("remote"), str):
        return None
    return Item(
        data["remote"],
        str(data.get("dbtype") or ""),
        int(data.get("dbid") or 0),
        str(data.get("title") or ""),
    )


def ignore_progress(done: int, total: int) -> None:
    """Subtitles are small: no progress shown."""


def never() -> bool:
    return False


def remove_quietly(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass  # already gone or locked: nothing more to do about it


class Worker:
    def __init__(self, env: WorkerEnv, config: Config) -> None:
        self.env = env
        self.config = config
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.paused = False  # set by the service while a video plays from the network
        self.reconcile_due = True
        self.next_reconcile = 0.0
        self.next_scan = 0.0
        self.retry_at = 0.0
        self.current: Entry | None = None
        self._percent = -1
        self._next_peek = 0.0
        self._status: dict[str, Any] = {}
        self.inbox = os.path.join(env.profile, "requests")
        self.badges = os.path.join(env.profile, "badges")
        self.badge_url = env.profile_url + "badges/"

    # ---- loop -----------------------------------------------------------------------------

    def loop(self) -> None:
        while not self.stop.is_set():
            try:
                busy = self.work_once()
            except Exception as exc:  # noqa: BLE001  (the worker must keep running)
                self.env.log(f"Worker error: {exc!r}", WARNING)
                busy = False
            if not busy:
                self.wake.wait(IDLE_S)
                self.wake.clear()

    def work_once(self) -> bool:
        """Do the next thing; True if a download ran (then look again right away)."""
        self.handle_requests()
        now = self.env.mono()
        if self.reconcile_due or now >= self.next_reconcile:
            self.reconcile()
        if self.config.watchfolders and self.config.download_root and now >= self.next_scan:
            self.scan()
        entry = self.next_download(now)
        if entry is None:
            self.write_status()
            return False
        self.download(entry)
        return True

    def next_download(self, now: float) -> Entry | None:
        if self.paused or not self.config.download_root or now < self.retry_at:
            return None
        queued = self.env.index.with_state(QUEUED)
        return queued[0] if queued else None

    # ---- requests -------------------------------------------------------------------------

    def handle_requests(self) -> None:
        requests = inbox.take(self.inbox)
        if not requests:
            return
        roots = self.roots()
        for request in requests:
            self.handle(request, roots)
        self.env.index.save()
        self.env.watcher.save()

    def handle(self, request: dict[str, Any], roots: list[str]) -> None:
        action = request.get("action")
        items = [i for i in map(to_item, request.get("items") or []) if i]
        if action == "download":
            added = sum(self.enqueue(item, roots) for item in items)
            self.env.log(f"{added} of {len(items)} file(s) queued")
        elif action == "remove":
            for item in items:
                self.remove(item.remote)
        elif action == "fetch":
            self.fetch_folder(str(request.get("folder") or ""), roots)
        elif action == "scan":
            self.next_scan = 0.0
        elif action == "reconcile":
            self.reconcile_due = True

    def roots(self) -> list[str]:
        """Folders a local copy path is built from: video sources and watch folders."""
        try:
            found = sources(self.env.rpc)
        except RpcError as exc:
            self.env.log(f"Cannot read the video sources: {exc}", WARNING)
            found = []
        return found + list(self.config.watchfolders)

    def enqueue(self, item: Item, roots: list[str]) -> bool:
        if not is_remote(item.remote) or not self.config.download_root:
            self.env.log(f"Not downloadable here: {item.remote}", DEBUG)
            return False
        entry = self.env.index.get(item.remote)
        if entry and entry.state != FAILED:
            return False  # queued or there already
        local = local_target(item.remote, roots, self.config.download_root)
        title = item.title or split(item.remote)[1]
        self.env.index.put(Entry(item.remote, local, title, item.dbtype, item.dbid))
        self.retry_at = 0.0  # something new was asked for: try the share again now
        return True

    def remove(self, remote: str) -> None:
        entry = self.env.index.get(remote)
        if entry is None:
            return
        self.delete_files(entry)
        self.restore_art(entry)
        self.env.index.drop(remote)
        self.env.log(f"Local copy removed: {entry.title}")

    def fetch_folder(self, folder: str, roots: list[str]) -> None:
        """Queue every video already in a (watch) folder."""
        if not folder:
            return
        folder = folder_slash(folder)
        if not self.env.watcher.reachable(folder):
            self.env.log(f"{folder} is not reachable", WARNING)
            return
        files = list_videos(self.env.vfs, folder)
        added = sum(self.enqueue(Item(path), roots) for path in files)
        self.env.watcher.remember(folder, files)
        self.env.log(f"{added} file(s) from {folder} queued")

    # ---- watch folders --------------------------------------------------------------------

    def scan(self) -> None:
        now = self.env.mono()
        watcher = self.env.watcher
        ready = watcher.scan(self.config.watchfolders)
        if ready:
            roots = self.roots()
            for path in ready:
                self.enqueue(Item(path), roots)
            self.env.log(f"{len(ready)} new file(s) in the watch folders")
            self.env.ui.notify(self.env.tr(MSG_NEW_FILES, len(ready)))
            self.env.index.save()
        watcher.save()
        self.next_scan = now + (SETTLE_S if watcher.pending else self.config.scan_interval)

    # ---- downloads ------------------------------------------------------------------------

    def download(self, entry: Entry) -> None:
        env = self.env
        self.current, self._percent = entry, -1
        env.log(f"Downloading {entry.remote} to {entry.local}")
        env.ui.start(entry.title, self.config.show_progress)
        error: DownloadError | None = None
        complete = False
        try:
            complete = env.copier.copy(entry.remote, entry.local, self.progress, self.interrupted)
        except DownloadError as exc:
            error = exc
        finally:
            self.current = None
            env.ui.finish()  # the progress closes before any message
        if error is not None:
            self.failed(entry, error)
        elif complete:
            self.finished(entry)

    def interrupted(self) -> bool:
        """A running download stops (and goes on later) for shutdown, playback or requests."""
        if self.stop.is_set() or self.paused:
            return True
        now = self.env.mono()
        if now < self._next_peek:
            return False
        self._next_peek = now + PEEK_S
        return inbox.waiting(self.inbox)

    def progress(self, done: int, total: int) -> None:
        percent = done * 100 // total if total > 0 else 0
        if percent == self._percent or self.current is None:
            return
        self._percent = percent
        text = f"{human_size(done)} / {human_size(total)}"
        self.env.ui.progress(percent, f"{self.current.title}  {text}")
        self.write_status()

    def failed(self, entry: Entry, exc: DownloadError) -> None:
        if exc.retry:
            self.retry_at = self.env.mono() + RETRY_S
            self.env.log(f"{entry.title}: {exc}; trying again later", WARNING)
            return
        entry.state, entry.error = FAILED, str(exc)
        self.env.index.put(entry)
        self.env.index.save()
        self.env.log(f"Download of {entry.title} failed: {exc}", WARNING)
        self.env.ui.notify(self.env.tr(MSG_FAILED, entry.title, exc))

    def finished(self, entry: Entry) -> None:
        entry.size = os.path.getsize(entry.local)
        entry.sidecars = self.copy_sidecars(entry)
        entry.state, entry.error = DONE, ""
        if not entry.dbid:
            self.find_in_library(entry)
        self.add_badge(entry)
        self.env.index.put(entry)
        self.env.index.save()
        self.env.log(
            f"Downloaded {entry.title} ({human_size(entry.size)}), "
            f"library: {entry.dbtype or '-'} {entry.dbid}, file: {entry.remote}"
        )
        self.env.ui.notify(self.env.tr(MSG_DOWNLOADED, entry.title))

    def copy_sidecars(self, entry: Entry) -> list[str]:
        """Subtitles next to the video go along."""
        folder, name = split(entry.remote)
        copied = []
        for other in self.env.vfs.listdir(folder)[1]:
            if not is_sidecar(name, other):
                continue
            target = os.path.join(os.path.dirname(entry.local), safe(other))
            try:
                self.env.copier.copy(folder + other, target, ignore_progress, never)
            except DownloadError as exc:
                self.env.log(f"Subtitle {other} not copied: {exc}", WARNING)
                continue
            copied.append(target)
        return copied

    def find_in_library(self, entry: Entry) -> None:
        try:
            item = find_by_file(self.env.rpc, entry.remote)
        except RpcError as exc:
            self.env.log(f"Library lookup failed: {exc}", WARNING)
            return
        if item:
            entry.dbtype, entry.dbid = item.dbtype, item.dbid
            entry.title = item.title or entry.title

    def delete_files(self, entry: Entry) -> None:
        for path in (entry.local, entry.local + ".part", *entry.sidecars):
            remove_quietly(path)
        self.prune(os.path.dirname(entry.local))

    def prune(self, folder: str) -> None:
        """Remove folders left empty, up to the download folder."""
        if not self.config.download_root:
            return
        root = os.path.normpath(self.config.download_root) + os.sep
        folder = os.path.normpath(folder)
        while folder.startswith(root):
            try:
                os.rmdir(folder)  # only works for an empty folder
            except OSError:
                return
            folder = os.path.dirname(folder)

    # ---- badges ---------------------------------------------------------------------------

    def reconcile(self) -> None:
        """Copies deleted by hand are forgotten, new library items get their badge, and a badge
        that a library refresh replaced is set again (or removed if switched off)."""
        self.reconcile_due = False
        self.next_reconcile = self.env.mono() + RECONCILE_S
        for entry in self.env.index.with_state(DONE):
            if not os.path.isfile(entry.local):
                self.restore_art(entry)
                self.env.index.drop(entry.remote)
                self.env.log(f"Local copy is gone: {entry.local}")
                continue
            if not entry.dbid:
                self.find_in_library(entry)
            if self.config.badge:
                self.add_badge(entry)
            else:
                self.restore_art(entry)
        self.env.index.save()

    def is_badge(self, url: str) -> bool:
        return url.startswith(self.badge_url)

    def add_badge(self, entry: Entry) -> None:
        key = ART_KEYS.get(entry.dbtype)
        if not self.config.badge or not key or not entry.dbid:
            self.env.log(f"No badge for {entry.title}: not a library movie or episode", DEBUG)
            return
        rpc = self.env.rpc
        try:
            current = get_art(rpc, entry.dbtype, entry.dbid).get(key, "")
            if not current or self.is_badge(current):
                self.env.log(f"No new badge for {entry.title}: {key} is '{current}'", DEBUG)
                return
            cached = cached_texture(rpc, current)
            data, ext = badge.render(read_all(self.env.vfs, cached or current), self.env.pil)
            name = f"{entry.dbtype}-{entry.dbid}-{zlib.crc32(current.encode('utf-8')):08x}.{ext}"
            os.makedirs(self.badges, exist_ok=True)
            with open(os.path.join(self.badges, name), "wb") as file:
                file.write(data)
            url = self.badge_url + name
            set_art(rpc, entry.dbtype, entry.dbid, {key: url})
            self.env.log(f"Badge set for {entry.title}: {key} = {url}", DEBUG)
        except (RpcError, BadgeError, OSError) as exc:
            self.env.log(f"No badge for {entry.title}: {exc}", WARNING)
            return
        old = entry.art_badge
        entry.art_key, entry.art_orig, entry.art_badge = key, current, url
        if old and old != url:
            self.delete_badge(old)

    def restore_art(self, entry: Entry) -> None:
        """Put the original artwork back (if the badge is still what the library shows)."""
        if not entry.art_badge:
            return
        if entry.dbid and entry.dbtype in ART_KEYS:
            try:
                current = get_art(self.env.rpc, entry.dbtype, entry.dbid).get(entry.art_key, "")
                if current == entry.art_badge:
                    original = entry.art_orig or None
                    set_art(self.env.rpc, entry.dbtype, entry.dbid, {entry.art_key: original})
            except RpcError as exc:
                self.env.log(f"Artwork of {entry.title} not restored: {exc}", WARNING)
        self.delete_badge(entry.art_badge)
        entry.art_badge = ""

    def delete_badge(self, url: str) -> None:
        remove_quietly(os.path.join(self.badges, url.rsplit("/", 1)[-1]))

    # ---- status for the menu --------------------------------------------------------------

    def write_status(self) -> None:
        current = self.current
        status = {
            "current": current.title if current else "",
            "percent": max(0, self._percent) if current else 0,
            "paused": self.paused,
            "waiting_for_network": self.env.mono() < self.retry_at,
        }
        if status == self._status:
            return
        self._status = status
        try:
            write_json(os.path.join(self.env.profile, STATUS_FILE), status)
        except OSError:
            pass  # only the menu reads it
