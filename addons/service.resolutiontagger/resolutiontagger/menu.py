"""Script entry (Programs and the settings button): ask the service for a run over all shows."""

from __future__ import annotations

import xbmc
import xbmcaddon
import xbmcgui

from .runtime import NOTIFY_RUN

MSG_STARTED = 30032


def run(argv: list[str]) -> None:
    """RunScript(service.resolutiontagger[,run]): the service does the work in its own thread,
    so the dialog that called this is free again at once."""
    addon = xbmcaddon.Addon()
    xbmc.executebuiltin(NOTIFY_RUN)
    xbmcgui.Dialog().notification(
        addon.getAddonInfo("name"), addon.getLocalizedString(MSG_STARTED), sound=False
    )
