"""Logging to the Kodi log."""

from __future__ import annotations

from typing import Callable

# Same values as xbmc.LOGDEBUG, xbmc.LOGINFO, xbmc.LOGWARNING
DEBUG, INFO, WARNING = 0, 1, 2
PREFIX = "[service.resolutiontagger]"


class Log:
    def __init__(self, sink: Callable[[str, int], None], debug: bool = False) -> None:
        self.sink = sink
        self.debug = debug

    def __call__(self, message: str, level: int = INFO) -> None:
        if level == DEBUG and not self.debug:
            return
        # Debug lines go to the Kodi log as INFO, otherwise Kodi hides them by default
        self.sink(f"{PREFIX} {message}", max(level, INFO))
