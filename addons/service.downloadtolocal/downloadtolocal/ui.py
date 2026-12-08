"""Kodi dialogs used by the service: download progress in the background and notifications."""

from __future__ import annotations

from typing import Any, Callable

import xbmcgui

from .paths import clock

NOTIFY_MS = 4000
MSG_RESUME, MSG_FROM_START = 30217, 30218


def make_tr(addon: Any) -> Callable[..., str]:
    def tr(string_id: int, *args: Any) -> str:
        text = addon.getLocalizedString(string_id)
        return text.format(*args) if args else text

    return tr


def make_ask_resume(tr: Callable[..., str]) -> Callable[[float], bool | None]:
    """Kodi's own question: resume or start from the beginning (None: cancelled)."""

    def ask(position: float) -> bool | None:
        choice = xbmcgui.Dialog().contextmenu([tr(MSG_RESUME, clock(position)), tr(MSG_FROM_START)])
        return None if choice < 0 else choice == 0

    return ask


class KodiUi:
    def __init__(self, heading: str, icon: str) -> None:
        self.heading = heading
        self.icon = icon
        self.dialog: xbmcgui.DialogProgressBG | None = None

    def start(self, title: str, show: bool) -> None:
        if show:
            self.dialog = xbmcgui.DialogProgressBG()
            self.dialog.create(self.heading, title)

    def progress(self, percent: int, text: str) -> None:
        if self.dialog:
            self.dialog.update(percent, self.heading, text)

    def finish(self) -> None:
        if self.dialog:
            self.dialog.close()
            self.dialog = None

    def notify(self, text: str) -> None:
        xbmcgui.Dialog().notification(self.heading, text, self.icon, NOTIFY_MS)
