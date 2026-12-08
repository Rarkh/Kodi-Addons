"""What the context menu and the menu share: the profile folder and requests to the service."""

from __future__ import annotations

import os
from typing import Any

import xbmc
import xbmcvfs

from . import inbox
from .runtime import NOTIFY_WAKE, PROFILE_URL


def profile() -> str:
    return xbmcvfs.translatePath(PROFILE_URL)


def send(payload: dict[str, Any]) -> None:
    """Hand a request to the service and wake it up."""
    inbox.send(os.path.join(profile(), "requests"), payload)
    xbmc.executebuiltin(NOTIFY_WAKE)
