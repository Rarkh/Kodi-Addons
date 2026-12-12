"""Routing of the video plugin, without Kodi imports so it is tested directly.

plugin://service.resolutiontagger/                       the root folder (also action=root)
plugin://service.resolutiontagger/?action=continue&filter=4k|hd|all&limit=25
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable
from urllib.parse import parse_qs, urlencode

from .continuing import FILTER_ALL, FILTER_HD, FILTER_UHD, FILTERS, Choice

ACTION_ROOT, ACTION_CONTINUE = "root", "continue"
CONTENT_ROOT, CONTENT_CONTINUE = "files", "episodes"
MAX_LIMIT = 200
MEDIA = "resources/media/"  # icons, relative to the add-on folder

# filter, label, description, icon
ROOT_FOLDERS = (
    (FILTER_UHD, 30040, 30048, "continue_4k.png"),
    (FILTER_HD, 30041, 30049, "continue_hd.png"),
    (FILTER_ALL, 30042, 30050, "continue_all.png"),
)


@dataclass(frozen=True)
class Request:
    action: str
    choice: Choice


@dataclass(frozen=True)
class Folder:
    url: str
    label: str
    description: str
    icon: str


def parse_request(
    query: str, default_limit: int, ignore_specials: bool = True, respect_gaps: bool = False
) -> Request:
    """Unknown actions show the root; unknown filters mean all; a bad limit the default."""
    params = parse_qs(query.lstrip("?"))

    def first(key: str) -> str:
        return (params.get(key) or [""])[0].strip().lower()

    action = ACTION_CONTINUE if first("action") == ACTION_CONTINUE else ACTION_ROOT
    name = first("filter")
    try:
        limit = int(first("limit"))
    except ValueError:
        limit = default_limit
    return Request(
        action,
        Choice(
            filter=name if name in FILTERS else FILTER_ALL,
            limit=min(MAX_LIMIT, max(1, limit)),
            ignore_specials=ignore_specials,
            respect_gaps=respect_gaps,
        ),
    )


def continue_url(base: str, filter_name: str, limit: int) -> str:
    query = urlencode({"action": ACTION_CONTINUE, "filter": filter_name, "limit": limit})
    return f"{base}?{query}"


def root_folders(base: str, limit: int, addon_path: str, tr: Callable[[int], str]) -> list[Folder]:
    """The three lists as folders, so the widget dialog of a skin can pick them."""
    folder = addon_path.rstrip("/\\") + "/" + MEDIA
    return [
        Folder(continue_url(base, name, limit), tr(label), tr(description), folder + icon)
        for name, label, description, icon in ROOT_FOLDERS
    ]
