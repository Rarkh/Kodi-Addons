"""Requests to the service: the context menu and the menu drop small JSON files in a folder.

Only the service changes the index, so nothing races; a NotifyAll wakes it up.
"""

from __future__ import annotations

import itertools
import os
import time
import uuid
from typing import Any

from .store import read_json, write_json

COUNTER = itertools.count()


def send(folder: str, payload: dict[str, Any]) -> None:
    """The name starts with the time, so the service handles requests in their order."""
    name = f"{time.time_ns():020d}-{next(COUNTER):06d}-{uuid.uuid4().hex[:8]}.json"
    write_json(os.path.join(folder, name), payload)


def names(folder: str) -> list[str]:
    try:
        return sorted(name for name in os.listdir(folder) if name.endswith(".json"))
    except OSError:
        return []


def waiting(folder: str) -> bool:
    return bool(names(folder))


def take(folder: str) -> list[dict[str, Any]]:
    """All waiting requests, oldest first; they are removed."""
    requests = []
    for name in names(folder):
        path = os.path.join(folder, name)
        data = read_json(path, None)
        try:
            os.remove(path)
        except OSError:
            pass  # read again next time; a request that is done twice does no harm
        if isinstance(data, dict):
            requests.append(data)
    return requests
