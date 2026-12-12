"""One run over the library: read shows and episodes by JSON-RPC, write the tags that changed."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Tuple, Union

from .logger import DEBUG, INFO, WARNING, Log
from .logic import Rules, decide

Rpc = Callable[[str, Dict[str, Any]], Dict[str, Any]]
PAUSE_S = 0.05  # between two shows: keeps Kodi responsive and lets a shutdown stop the run


class RpcError(Exception):
    pass


Call = Tuple[str, Dict[str, Any]]
Batch = Callable[[List[Call]], List[Union[Dict[str, Any], RpcError]]]


def _decode(text: Any) -> Any:
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


def _result(method: str, response: Any) -> dict[str, Any]:
    """The result of one JSON-RPC answer; RpcError for errors and broken answers."""
    if not isinstance(response, dict):
        raise RpcError(f"{method}: invalid response")
    if "error" in response:
        error = response["error"]
        message = error.get("message", error) if isinstance(error, dict) else error
        raise RpcError(f"{method}: {message}")
    result = response.get("result")
    return result if isinstance(result, dict) else {}


def make_rpc(execute: Callable[[str], str]) -> Rpc:
    """Wrap xbmc.executeJSONRPC as rpc(method, params) -> result."""
    counter = {"id": 0}

    def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        counter["id"] += 1
        request = {"jsonrpc": "2.0", "id": counter["id"], "method": method, "params": params}
        return _result(method, _decode(execute(json.dumps(request))))

    return rpc


def make_batch(execute: Callable[[str], str]) -> Batch:
    """Several requests in one JSON-RPC call (a JSON array). Each answer is a result or an
    RpcError. If Kodi does not answer with an array, the calls are sent one by one."""
    single = make_rpc(execute)

    def one(method: str, params: dict[str, Any]) -> dict[str, Any] | RpcError:
        try:
            return single(method, params)
        except RpcError as exc:
            return exc

    def batch(calls: list[Call]) -> list[dict[str, Any] | RpcError]:
        if not calls:
            return []
        request = [
            {"jsonrpc": "2.0", "id": index, "method": method, "params": params}
            for index, (method, params) in enumerate(calls)
        ]
        response = _decode(execute(json.dumps(request)))
        if not isinstance(response, list):
            return [one(method, params) for method, params in calls]
        by_id = {r.get("id"): r for r in response if isinstance(r, dict)}
        answers: list[dict[str, Any] | RpcError] = []
        for index, (method, _) in enumerate(calls):
            try:
                answers.append(_result(method, by_id.get(index)))
            except RpcError as exc:
                answers.append(exc)
        return answers

    return batch


@dataclass
class Result:
    shows: int = 0
    changed: int = 0
    unknown: int = 0  # shows without a single episode with stream details
    failed: int = 0  # shows whose episodes could not be read or tags not written
    library_error: bool = False  # the list of shows could not be read
    aborted: bool = False

    @property
    def complete(self) -> bool:
        return not (self.library_error or self.aborted or self.failed)


class Tagger:
    def __init__(self, rpc: Rpc, rules: Rules, log: Log, wait: Callable[[float], bool]) -> None:
        self.rpc = rpc
        self.rules = rules
        self.log = log
        self.wait = wait  # monitor.waitForAbort: True when Kodi shuts down

    def run(self) -> Result:
        result = Result()
        try:
            listing = self.rpc("VideoLibrary.GetTVShows", {"properties": ["title", "tag"]})
        except RpcError as exc:
            self.log(f"Cannot read the TV shows: {exc}", WARNING)
            result.library_error = True
            return result
        shows = [s for s in listing.get("tvshows") or [] if isinstance(s, dict)]
        if not shows:
            self.log("The video library has no TV shows")
            return result
        for show in shows:
            if self.wait(PAUSE_S):
                result.aborted = True
                self.log("Kodi is shutting down, run stopped")
                break
            result.shows += 1
            self._show(show, result)
        return result

    def _show(self, show: dict[str, Any], result: Result) -> None:
        show_id = show.get("tvshowid")
        title = show.get("title") or f"#{show_id}"
        tags = [t for t in show.get("tag") or [] if isinstance(t, str)]
        try:
            listing = self.rpc(
                "VideoLibrary.GetEpisodes",
                {"tvshowid": show_id, "properties": ["streamdetails"]},
            )
        except RpcError as exc:
            self.log(f"{title}: cannot read the episodes: {exc}", WARNING)
            result.failed += 1
            return
        decision = decide(tags, listing.get("episodes") or [], self.rules)
        if not decision.classes:
            self.log(f"{title}: no episode has stream details, tags left unchanged")
            result.unknown += 1
            return
        self.log(f"{title}: {decision.counts} -> {decision.classes}", DEBUG)
        if decision.tags is None:
            return
        try:
            self.rpc("VideoLibrary.SetTVShowDetails", {"tvshowid": show_id, "tag": decision.tags})
        except RpcError as exc:
            self.log(f"{title}: cannot write the tags: {exc}", WARNING)
            result.failed += 1
            return
        result.changed += 1
        self.log(f"{title}: tags {tags} -> {decision.tags}", INFO)
