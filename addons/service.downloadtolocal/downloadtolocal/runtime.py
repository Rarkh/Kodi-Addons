"""The background service: settings, the worker thread, the player and Kodi's notifications."""

from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

import xbmc
import xbmcaddon
import xbmcvfs

from .config import Config, load_config
from .copier import Copier
from .library import Rpc, make_rpc
from .logger import WARNING, Log
from .paths import is_remote
from .player import PlayerMonitor, Redirector
from .store import Index
from .ui import KodiUi, make_ask_resume, make_tr
from .watch import Watcher
from .worker import Worker, WorkerEnv

ADDON_ID = "service.downloadtolocal"
PROFILE_URL = f"special://profile/addon_data/{ADDON_ID}/"
STEP_S = 0.5
METHOD_WAKE = "Other.Wake"
METHOD_SCAN_FINISHED = "VideoLibrary.OnScanFinished"
NOTIFY_WAKE = f"NotifyAll({ADDON_ID},Wake)"
JOIN_S = 10.0


class ServiceMonitor(xbmc.Monitor):
    def __init__(self) -> None:
        super().__init__()
        self.settings_changed = False
        self.worker: Worker | None = None

    def onSettingsChanged(self) -> None:  # noqa: N802
        self.settings_changed = True

    def onNotification(self, sender: str, method: str, data: str) -> None:  # noqa: N802
        worker = self.worker
        if worker is None:
            return
        if method == METHOD_SCAN_FINISHED:
            worker.reconcile_due = True  # new library items may be local copies already
            worker.wake.set()
        elif sender == ADDON_ID and method == METHOD_WAKE:
            worker.wake.set()


@dataclass
class Env:
    """Everything the service takes from outside (replaced by fakes in tests)."""

    addon: Any
    translate: Callable[[str], str]
    sink: Callable[[str, int], None]
    rpc: Rpc
    vfs: Any
    mono: Callable[[], float]
    pil: Any
    profile: str
    play: Callable[[str, str], None]
    seek: Callable[[float], None]
    focused: Callable[[], str]
    ask_resume: Callable[[float], bool | None]
    ui: Any
    copier: Copier


class Service:
    def __init__(self, env: Env, monitor: ServiceMonitor, player: PlayerMonitor) -> None:
        self.env = env
        self.monitor = monitor
        self.player = player
        self.config: Config = load_config(env.addon, env.translate)
        self.log = Log(env.sink, self.config.debug)
        self.index = Index(os.path.join(env.profile, "index.json"))
        self.watcher = Watcher(env.vfs, os.path.join(env.profile, "watch.json"))
        worker_env = WorkerEnv(
            index=self.index,
            watcher=self.watcher,
            copier=env.copier,
            rpc=env.rpc,
            vfs=env.vfs,
            ui=env.ui,
            tr=make_tr(env.addon),
            log=self.log,
            mono=env.mono,
            profile=env.profile,
            profile_url=PROFILE_URL,
            pil=env.pil,
        )
        self.worker = Worker(worker_env, self.config)
        self.redirector = Redirector(
            self.index, env.rpc, env.play, env.seek, env.focused, env.ask_resume, self.log
        )
        player.redirector = self.redirector
        monitor.worker = self.worker

    def apply_config(self) -> None:
        config = self.config = load_config(self.env.addon, self.env.translate)
        self.log.debug = config.debug
        self.worker.config = config
        self.redirector.enabled = config.redirect
        self.worker.reconcile_due = True  # the badge may have been switched on or off
        self.worker.wake.set()
        if not config.download_root:
            self.log("No download folder on this device set in the settings", WARNING)

    def step(self) -> None:
        if self.monitor.settings_changed:
            self.monitor.settings_changed = False
            self.apply_config()
        self.player.poll()
        paused = self.config.pause_while_playing and is_remote(self.player.playing_file())
        if self.worker.paused and not paused:
            self.worker.wake.set()
        self.worker.paused = paused

    def run(self) -> None:
        self.log("Service started")
        self.index.load()
        self.watcher.load()
        self.apply_config()
        thread = threading.Thread(target=self.worker.loop, name="DownloadToLocal", daemon=True)
        thread.start()
        while not self.monitor.abortRequested():
            if self.monitor.waitForAbort(STEP_S):
                break
            self.step()
        self.worker.stop.set()
        self.worker.wake.set()
        thread.join(JOIN_S)
        self.log("Service stopped")


def load_pil() -> Any:
    """PIL.Image if Kodi offers Pillow (script.module.pil), else None."""
    try:
        from PIL import Image
    except ImportError:
        return None
    return Image


def run_service() -> None:
    addon = xbmcaddon.Addon()
    player = PlayerMonitor()
    monitor = ServiceMonitor()
    tr = make_tr(addon)

    def play(path: str, title: str) -> None:
        player.switch_to(path, title, monitor.waitForAbort)

    env = Env(
        addon=addon,
        translate=xbmcvfs.translatePath,
        sink=xbmc.log,
        rpc=make_rpc(xbmc.executeJSONRPC),
        vfs=xbmcvfs,
        mono=time.monotonic,
        pil=load_pil(),
        profile=xbmcvfs.translatePath(PROFILE_URL),
        play=play,
        seek=player.seekTime,
        focused=lambda: xbmc.getInfoLabel("ListItem.FileNameAndPath"),
        ask_resume=make_ask_resume(tr),
        ui=KodiUi(addon.getAddonInfo("name"), addon.getAddonInfo("icon")),
        copier=Copier(),
    )
    Service(env, monitor, player).run()
