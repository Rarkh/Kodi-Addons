"""The background service: waits for library scans and requests, then runs the tagger."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Any, Callable

import xbmc
import xbmcaddon
import xbmcgui
import xbmcvfs

from .cache import CACHE_FILE, Cache
from .config import SETTING_HISTORY, load_config
from .logger import WARNING, Log
from .logic import format_names
from .tagger import Result, Rpc, Tagger, make_rpc

ADDON_ID = "service.resolutiontagger"
PROFILE = f"special://profile/addon_data/{ADDON_ID}/"
STEP_S = 1.0
SCAN_FINISHED = "VideoLibrary.OnScanFinished"
CLEAN_FINISHED = "VideoLibrary.OnCleanFinished"
LIBRARY_UPDATE = "VideoLibrary.OnUpdate"  # e.g. an episode watched: the widget changes
METHOD_RUN = "Other.RunNow"
NOTIFY_RUN = f"NotifyAll({ADDON_ID},RunNow)"

# String ids of the notifications
MSG_CHANGED, MSG_LIBRARY_ERROR, MSG_FAILED = 30030, 30031, 30033


class ServiceMonitor(xbmc.Monitor):
    """Collects requests from Kodi; the service loop acts on them. Requests that arrive while a
    run is going on are merged into one more run afterwards."""

    def __init__(self) -> None:
        super().__init__()
        self.settings_changed = False
        self.pending = False
        self.manual = False
        self.library_changed = False

    def request(self, manual: bool) -> None:
        self.pending = True
        self.manual = self.manual or manual

    def onSettingsChanged(self) -> None:  # noqa: N802
        self.settings_changed = True

    def onNotification(self, sender: str, method: str, data: str) -> None:  # noqa: N802
        if method in (SCAN_FINISHED, CLEAN_FINISHED, LIBRARY_UPDATE):
            self.library_changed = True
        if method in (SCAN_FINISHED, CLEAN_FINISHED):
            self.request(manual=False)
        elif sender == ADDON_ID and method == METHOD_RUN:
            self.request(manual=True)


@dataclass
class Env:
    """Everything the service takes from outside (replaced by fakes in tests)."""

    addon: Any
    sink: Callable[[str, int], None]
    rpc: Rpc
    mono: Callable[[], float]
    notify: Callable[[str], None]
    clear_cache: Callable[[], None]


class Service:
    def __init__(self, env: Env, monitor: ServiceMonitor) -> None:
        self.env = env
        self.monitor = monitor
        self.log = Log(env.sink)
        self.startup_at: float | None = None

    def tr(self, string_id: int, *args: Any) -> str:
        text = self.env.addon.getLocalizedString(string_id)
        return text.format(*args) if args else text

    def tag(self, manual: bool) -> Result:
        """One run with the settings as they are now."""
        config = load_config(self.env.addon)
        self.log.debug = config.debug
        rules = config.rules
        self.log(f"Run started ({'by request' if manual else 'automatic'})")
        result = Tagger(self.env.rpc, rules, self.log, self.monitor.waitForAbort).run()
        self.log(
            f"Run finished: {result.shows} shows, {result.changed} changed, "
            f"{result.unknown} without stream details, {result.failed} errors"
        )
        if result.changed:
            self.env.clear_cache()  # the widget filters by the tags
        if result.complete:
            # Every show carries the current names now; names used before are no longer needed
            self.env.addon.setSettingString(SETTING_HISTORY, format_names(rules.names.values()))
        if config.notify and not result.aborted:
            self._notify(result, manual)
        return result

    def _notify(self, result: Result, manual: bool) -> None:
        if result.library_error:
            self.env.notify(self.tr(MSG_LIBRARY_ERROR))
        elif result.failed:
            self.env.notify(self.tr(MSG_FAILED, result.changed, result.failed))
        elif result.changed or manual:
            self.env.notify(self.tr(MSG_CHANGED, result.changed))

    def step(self) -> None:
        monitor = self.monitor
        if monitor.settings_changed:
            monitor.settings_changed = False
            self.log.debug = load_config(self.env.addon).debug
            self.env.clear_cache()  # the widget's options may have changed
        if monitor.library_changed:
            monitor.library_changed = False
            self.env.clear_cache()
        if self.startup_at is not None and self.env.mono() >= self.startup_at:
            self.startup_at = None
            monitor.request(manual=False)
        if monitor.pending:
            manual = monitor.manual
            monitor.pending = monitor.manual = False
            self.tag(manual)

    def run(self) -> None:
        config = load_config(self.env.addon)
        self.log.debug = config.debug
        self.log("Service started")
        if config.run_at_startup:
            self.startup_at = self.env.mono() + config.startup_delay
        while not self.monitor.abortRequested():
            if self.monitor.waitForAbort(STEP_S):
                break
            try:
                self.step()
            except Exception as exc:  # noqa: BLE001  (the service must keep running)
                self.log(f"Run failed: {exc!r}", WARNING)
        self.log("Service stopped")


def run_service() -> None:
    addon = xbmcaddon.Addon()
    heading = addon.getAddonInfo("name")
    env = Env(
        addon=addon,
        sink=xbmc.log,
        rpc=make_rpc(xbmc.executeJSONRPC),
        mono=time.monotonic,
        notify=lambda text: xbmcgui.Dialog().notification(heading, text, sound=False),
        clear_cache=Cache(
            os.path.join(xbmcvfs.translatePath(PROFILE), CACHE_FILE), 0, time.time
        ).clear,
    )
    Service(env, ServiceMonitor()).run()
