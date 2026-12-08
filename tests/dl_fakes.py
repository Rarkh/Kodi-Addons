"""Fakes for the DownloadToLocal tests: a share (xbmcvfs), the video library, settings, dialogs."""

from __future__ import annotations

import copy
from typing import Any
from urllib.parse import quote

from downloadtolocal.library import RpcError
from downloadtolocal.png import encode


def png_bytes(width: int = 30, height: int = 45, colour: bytes = b"\x10\x20\x30") -> bytes:
    return encode(width, height, colour * (width * height))


class FakeFile:
    def __init__(self, vfs: FakeVfs, path: str) -> None:
        self.vfs = vfs
        self.path = path
        self.data = vfs.files.get(path, b"")
        self.pos = 0
        self.closed = False
        vfs.opened.append(path)

    def size(self) -> int:
        return self.vfs.sizes.get(self.path, len(self.data))

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = offset
        return offset

    def readBytes(self, count: int = 0) -> bytearray:  # noqa: N802
        limit = self.vfs.cut.get(self.path, len(self.data))
        chunk = self.data[self.pos : min(self.pos + count, limit)]
        self.pos += len(chunk)
        return bytearray(chunk)

    def close(self) -> None:
        self.closed = True


class FakeStat:
    def __init__(self, size: int) -> None:
        self.size = size

    def st_size(self) -> int:
        return self.size


class FakeVfs:
    """A share with files; folders exist when a file is below them. down=True: unreachable."""

    def __init__(self, files: dict[str, bytes] | None = None) -> None:
        self.files: dict[str, bytes] = dict(files or {})
        self.sizes: dict[str, int] = {}  # a size File.size() reports instead of the real one
        self.cut: dict[str, int] = {}  # reading stops at this byte (a broken connection)
        self.down = False
        self.opened: list[str] = []

    def File(self, path: str) -> FakeFile:  # noqa: N802
        return FakeFile(self, path)

    def Stat(self, path: str) -> FakeStat:  # noqa: N802
        if path not in self.files:
            raise OSError("no such file")
        return FakeStat(len(self.files[path]))

    def exists(self, path: str) -> bool:
        return not self.down and any(p == path or p.startswith(path) for p in self.files)

    def listdir(self, path: str) -> tuple[list[str], list[str]]:
        if self.down:
            return [], []
        dirs: set[str] = set()
        files: list[str] = []
        for name in self.files:
            if name.startswith(path):
                rest = name[len(path) :]
                if "/" in rest:
                    dirs.add(rest.split("/", 1)[0])
                else:
                    files.append(rest)
        return sorted(dirs), sorted(files)


def wrap(url: str) -> str:
    return f"image://{quote(url, safe='')}/"


class FakeLibrary:
    """Just enough of Kodi's JSON-RPC video library; every call is recorded."""

    def __init__(self) -> None:
        self.movies: dict[int, dict[str, Any]] = {}
        self.episodes: dict[int, dict[str, Any]] = {}
        self.seasons: dict[int, dict[str, Any]] = {}
        self.tvshows: dict[int, dict[str, Any]] = {}
        self.sources: list[dict[str, str]] = []
        self.textures: dict[str, str] = {}  # url -> cachedurl
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.fail: set[str] = set()

    def add_movie(self, movieid: int, file: str, title: str = "", **art: str) -> None:
        self.movies[movieid] = {
            "movieid": movieid, "file": file, "title": title, "art": art,
            "playcount": 0, "resume": {"position": 0, "total": 0},
        }  # fmt: skip

    def add_episode(
        self, episodeid: int, file: str, tvshowid: int = 1, season: int = 1, **art: str
    ) -> None:
        self.episodes[episodeid] = {
            "episodeid": episodeid, "file": file, "title": f"Ep{episodeid}", "showtitle": "Show",
            "season": season, "episode": episodeid, "tvshowid": tvshowid, "art": art,
            "playcount": 0, "resume": {"position": 0, "total": 0},
        }  # fmt: skip

    def __call__(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((method, params))
        if method in self.fail:
            raise RpcError(f"{method}: failed")
        return getattr(self, method.replace(".", "_"))(params)

    def methods(self) -> list[str]:
        return [method for method, _ in self.calls]

    @staticmethod
    def _out(item: dict[str, Any]) -> dict[str, Any]:
        result = copy.deepcopy(item)
        result["art"] = {key: wrap(value) for key, value in (item["art"] or {}).items()}
        return result

    @staticmethod
    def _matches(item: dict[str, Any], params: dict[str, Any]) -> bool:
        rule = params.get("filter")
        if not rule:
            return True
        folder, name = (part["value"] for part in rule["and"])
        return item["file"] == folder + name

    def VideoLibrary_GetMovieDetails(self, params):  # noqa: N802
        return {"moviedetails": self._out(self.movies[params["movieid"]])}

    def VideoLibrary_GetEpisodeDetails(self, params):  # noqa: N802
        return {"episodedetails": self._out(self.episodes[params["episodeid"]])}

    def VideoLibrary_GetMovies(self, params):  # noqa: N802
        return {"movies": [self._out(m) for m in self.movies.values() if self._matches(m, params)]}

    def VideoLibrary_GetEpisodes(self, params):  # noqa: N802
        found = [
            self._out(e)
            for e in self.episodes.values()
            if self._matches(e, params)
            and e["tvshowid"] == params.get("tvshowid", e["tvshowid"])
            and e["season"] == params.get("season", e["season"])
        ]
        return {"episodes": found} if found else {}

    def VideoLibrary_GetSeasonDetails(self, params):  # noqa: N802
        return {"seasondetails": dict(self.seasons[params["seasonid"]])}

    def VideoLibrary_GetTVShowDetails(self, params):  # noqa: N802
        return {"tvshowdetails": dict(self.tvshows[params["tvshowid"]])}

    def _set(self, item: dict[str, Any], params: dict[str, Any]) -> dict[str, Any]:
        for key, value in (params.get("art") or {}).items():
            if value is None:
                item["art"].pop(key, None)
            else:
                item["art"][key] = value
        for key in ("playcount", "resume"):
            if key in params:
                item[key] = params[key]
        return {}

    def VideoLibrary_SetMovieDetails(self, params):  # noqa: N802
        return self._set(self.movies[params["movieid"]], params)

    def VideoLibrary_SetEpisodeDetails(self, params):  # noqa: N802
        return self._set(self.episodes[params["episodeid"]], params)

    def Files_GetSources(self, params):  # noqa: N802
        return {"sources": list(self.sources)}

    def Textures_GetTextures(self, params):  # noqa: N802
        url = params["filter"]["value"]
        return {"textures": [{"cachedurl": self.textures[url]}] if url in self.textures else []}


class FakeAddon:
    def __init__(self, **values: Any) -> None:
        self.values: dict[str, Any] = {
            "download_path": "special://downloads/",
            "watchfolders": "",
            "scan_interval": 15,
            "redirect": True,
            "badge": True,
            "pause_while_playing": True,
            "show_progress": True,
            "debug": True,
            **values,
        }
        self.opened_settings = 0

    def getSettingString(self, key: str) -> Any:  # noqa: N802
        return self.values[key]

    getSettingInt = getSettingBool = getSettingString  # noqa: N815

    def setSettingString(self, key: str, value: str) -> None:  # noqa: N802
        self.values[key] = value

    def getLocalizedString(self, string_id: int) -> str:  # noqa: N802
        return f"#{string_id} {{0}}"  # formatting uses the first argument only

    def getAddonInfo(self, key: str) -> str:  # noqa: N802
        return {"name": "DownloadToLocal", "icon": "icon.png"}.get(key, "")

    def openSettings(self) -> None:  # noqa: N802
        self.opened_settings += 1


class FakeUi:
    def __init__(self) -> None:
        self.events: list[tuple[Any, ...]] = []

    def start(self, title: str, show: bool) -> None:
        self.events.append(("start", title, show))

    def progress(self, percent: int, text: str) -> None:
        self.events.append(("progress", percent, text))

    def finish(self) -> None:
        self.events.append(("finish",))

    def notify(self, text: str) -> None:
        self.events.append(("notify", text))

    def kinds(self) -> list[str]:
        return [event[0] for event in self.events]


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def tr(string_id: int, *args: Any) -> str:
    return " ".join([f"#{string_id}", *map(str, args)])
