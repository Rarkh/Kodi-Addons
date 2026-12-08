"""Kodi's video library over JSON-RPC: which files belong to an item, artwork, watch state."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable, Dict
from urllib.parse import unquote

from .paths import split

Rpc = Callable[[str, Dict[str, Any]], Dict[str, Any]]

# dbtype -> (get method, id parameter, result key, set method)
KINDS = {
    "movie": (
        "VideoLibrary.GetMovieDetails", "movieid", "moviedetails", "VideoLibrary.SetMovieDetails"
    ),
    "episode": (
        "VideoLibrary.GetEpisodeDetails", "episodeid", "episodedetails",
        "VideoLibrary.SetEpisodeDetails",
    ),
}  # fmt: skip
MOVIE_PROPS = ["file", "title"]
EPISODE_PROPS = ["file", "title", "showtitle", "season", "episode"]


class RpcError(Exception):
    """Kodi answered a JSON-RPC call with an error."""


def make_rpc(execute: Callable[[str], str]) -> Rpc:
    counter = [0]

    def rpc(method: str, params: dict[str, Any]) -> dict[str, Any]:
        counter[0] += 1
        request = {"jsonrpc": "2.0", "id": counter[0], "method": method, "params": params}
        try:
            response = json.loads(execute(json.dumps(request)))
        except ValueError as exc:
            raise RpcError(f"{method}: invalid response") from exc
        if "error" in response:
            error = response["error"]
            message = error.get("message", error) if isinstance(error, dict) else error
            raise RpcError(f"{method}: {message}")
        return response.get("result") or {}

    return rpc


@dataclass(frozen=True)
class Item:
    remote: str
    dbtype: str = ""
    dbid: int = 0
    title: str = ""


def episode_title(details: dict[str, Any]) -> str:
    code = f"S{details.get('season', 0):02d}E{details.get('episode', 0):02d}"
    return " ".join(p for p in (details.get("showtitle", ""), code, details.get("title", "")) if p)


def _episodes(rpc: Rpc, params: dict[str, Any]) -> list[Item]:
    result = rpc("VideoLibrary.GetEpisodes", {**params, "properties": EPISODE_PROPS})
    return [
        Item(e["file"], "episode", e["episodeid"], episode_title(e))
        for e in result.get("episodes") or []
    ]


def items_for(rpc: Rpc, dbtype: str, dbid: int) -> list[Item]:
    """The files of a library item: a movie, an episode, a season or a whole show."""
    if dbtype == "movie":
        movie = rpc(KINDS["movie"][0], {"movieid": dbid, "properties": MOVIE_PROPS})
        details = movie["moviedetails"]
        return [Item(details["file"], "movie", dbid, details.get("title", ""))]
    if dbtype == "episode":
        episode = rpc(KINDS["episode"][0], {"episodeid": dbid, "properties": EPISODE_PROPS})
        details = episode["episodedetails"]
        return [Item(details["file"], "episode", dbid, episode_title(details))]
    if dbtype == "tvshow":
        return _episodes(rpc, {"tvshowid": dbid})
    if dbtype == "season":
        params = {"seasonid": dbid, "properties": ["tvshowid", "season"]}
        season = rpc("VideoLibrary.GetSeasonDetails", params)["seasondetails"]
        return _episodes(rpc, {"tvshowid": season["tvshowid"], "season": season["season"]})
    return []


def find_by_file(rpc: Rpc, remote: str) -> Item | None:
    """The movie or episode that plays this file."""
    folder, name = split(remote)
    rule = {
        "and": [
            {"field": "path", "operator": "is", "value": folder},
            {"field": "filename", "operator": "is", "value": name},
        ]
    }
    movies = rpc("VideoLibrary.GetMovies", {"filter": rule, "properties": MOVIE_PROPS})
    for movie in movies.get("movies") or []:
        if movie.get("file") == remote:
            return Item(remote, "movie", movie["movieid"], movie.get("title", ""))
    episodes = rpc("VideoLibrary.GetEpisodes", {"filter": rule, "properties": EPISODE_PROPS})
    for episode in episodes.get("episodes") or []:
        if episode.get("file") == remote:
            return Item(remote, "episode", episode["episodeid"], episode_title(episode))
    return None


def show_folder(rpc: Rpc, dbtype: str, dbid: int) -> str:
    """The folder of a show (also asked for one of its seasons)."""
    if dbtype == "season":
        dbid = rpc("VideoLibrary.GetSeasonDetails", {"seasonid": dbid, "properties": ["tvshowid"]})[
            "seasondetails"
        ]["tvshowid"]
    details = rpc("VideoLibrary.GetTVShowDetails", {"tvshowid": dbid, "properties": ["file"]})
    return details["tvshowdetails"]["file"]


def unwrap(url: str) -> str:
    """Kodi hands out artwork as image://<quoted url>/; the texture cache knows the plain url."""
    if url.startswith("image://"):
        return unquote(url[len("image://") :].rstrip("/"))
    return url


def _details(rpc: Rpc, dbtype: str, dbid: int, properties: list[str]) -> dict[str, Any]:
    method, id_key, result_key, _ = KINDS[dbtype]
    return rpc(method, {id_key: dbid, "properties": properties})[result_key]


def _set(rpc: Rpc, dbtype: str, dbid: int, values: dict[str, Any]) -> None:
    _, id_key, _, method = KINDS[dbtype]
    rpc(method, {id_key: dbid, **values})


def get_art(rpc: Rpc, dbtype: str, dbid: int) -> dict[str, str]:
    art = _details(rpc, dbtype, dbid, ["art"]).get("art") or {}
    return {key: unwrap(value) for key, value in art.items()}


def set_art(rpc: Rpc, dbtype: str, dbid: int, art: dict[str, str | None]) -> None:
    _set(rpc, dbtype, dbid, {"art": art})


def get_playstate(rpc: Rpc, dbtype: str, dbid: int) -> tuple[int, float]:
    """(play count, resume position in seconds)."""
    details = _details(rpc, dbtype, dbid, ["playcount", "resume"])
    resume = details.get("resume") or {}
    return int(details.get("playcount") or 0), float(resume.get("position") or 0)


def set_playstate(
    rpc: Rpc, dbtype: str, dbid: int, playcount: int, position: float, total: float
) -> None:
    resume = {"position": position, "total": total}
    _set(rpc, dbtype, dbid, {"playcount": playcount, "resume": resume})


def sources(rpc: Rpc) -> list[str]:
    """The folders of the video sources (a source with several folders gives all of them)."""
    folders: list[str] = []
    for source in rpc("Files.GetSources", {"media": "video"}).get("sources") or []:
        path = source.get("file", "")
        if path.startswith("multipath://"):
            folders += [unquote(part) for part in path[len("multipath://") :].split("/") if part]
        elif path:
            folders.append(path)
    return folders


def cached_texture(rpc: Rpc, url: str) -> str | None:
    """Kodi's cached copy of an image (special://thumbnails/...), if there is one."""
    rule = {"field": "url", "operator": "is", "value": url}
    found = rpc("Textures.GetTextures", {"filter": rule, "properties": ["cachedurl"]})
    for texture in found.get("textures") or []:
        if texture.get("cachedurl"):
            return "special://thumbnails/" + texture["cachedurl"]
    return None
