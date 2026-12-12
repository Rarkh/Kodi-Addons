"""The video plugin: a "continue watching" widget for TV shows, filtered by the resolution tags.

The routes are in routes.py; this module talks to Kodi.
"""

from __future__ import annotations

import os
import time
from typing import Any, Callable, Mapping, Tuple

import xbmc
import xbmcaddon
import xbmcgui
import xbmcplugin
import xbmcvfs

from .cache import CACHE_FILE, Cache
from .config import Config, load_config
from .continuing import (
    Choice,
    Entry,
    by_lastplayed,
    is_candidate,
    matches,
    pick_episode,
    sort_entries,
    wanted_tags,
)
from .logger import DEBUG, WARNING, Log
from .routes import ACTION_CONTINUE, CONTENT_CONTINUE, CONTENT_ROOT, parse_request, root_folders
from .runtime import PROFILE
from .tagger import Batch, RpcError, make_batch

CHUNK = 10  # shows whose episodes are asked for in one batch
SHOW_PROPERTIES = [
    "tag",
    "lastplayed",
    "playcount",
    "episode",
    "watchedepisodes",
    "art",
    "title",
    "plot",
    "year",
    "rating",
    "genre",
    "studio",
    "mpaa",
    "premiered",
    "season",
    "sorttitle",
]
EPISODE_PROPERTIES = [
    "title",
    "showtitle",
    "season",
    "episode",
    "playcount",
    "lastplayed",
    "resume",
    "runtime",
    "firstaired",
    "plot",
    "rating",
    "art",
    "file",
    "streamdetails",
    "tvshowid",
    "dateadded",
]
IN_PROGRESS = {"field": "inprogress", "operator": "true", "value": ""}
SHOW_ART = ("poster", "fanart", "clearlogo", "banner", "landscape", "clearart", "characterart")

Item = Tuple[str, Any, bool]


def _started_shows(
    batch: Batch, choice: Choice, names: Mapping[str, str], log: Log
) -> list[dict[str, Any]]:
    """Shows of the filter that were started, played last first: shows and the episodes with a
    resume point in one batch."""
    shows, resuming = batch(
        [
            ("VideoLibrary.GetTVShows", {"properties": SHOW_PROPERTIES}),
            ("VideoLibrary.GetEpisodes", {"properties": ["tvshowid"], "filter": IN_PROGRESS}),
        ]
    )
    if isinstance(shows, RpcError):
        log(f"Widget: cannot read the TV shows: {shows}", WARNING)
        return []
    if isinstance(resuming, RpcError):
        log(f"Widget: cannot read episodes in progress: {resuming}", WARNING)
        resuming = {}
    episodes = [e for e in resuming.get("episodes") or [] if isinstance(e, dict)]
    resuming_ids = {e.get("tvshowid") for e in episodes}
    tags = wanted_tags(choice.filter, names)
    return by_lastplayed(
        s
        for s in shows.get("tvshows") or []
        if isinstance(s, dict) and matches(s, tags) and is_candidate(s, resuming_ids)
    )


def _entries_of(batch: Batch, chunk: list[dict[str, Any]], choice: Choice, log: Log) -> list[Entry]:
    """The entries of some shows, their episodes asked for in one batch."""
    answers = batch(
        [
            (
                "VideoLibrary.GetEpisodes",
                {"tvshowid": show.get("tvshowid"), "properties": EPISODE_PROPERTIES},
            )
            for show in chunk
        ]
    )
    entries: list[Entry] = []
    for show, answer in zip(chunk, answers):
        if isinstance(answer, RpcError):
            log(f"Widget: {show.get('title')}: {answer}", WARNING)
            continue
        episodes = answer.get("episodes") or []
        episode = pick_episode(episodes, choice.ignore_specials, choice.respect_gaps)
        if episode is not None:
            entries.append(Entry(show, episode))
    return entries


def collect(batch: Batch, choice: Choice, names: Mapping[str, str], log: Log) -> list[Entry]:
    """The entries of the widget with as few requests as possible: the episodes of the started
    shows are asked for in batches, the show played last first, until the limit is reached."""
    candidates = _started_shows(batch, choice, names, log)
    entries: list[Entry] = []
    for start in range(0, len(candidates), CHUNK):
        if len(entries) >= choice.limit:
            break
        entries += _entries_of(batch, candidates[start : start + CHUNK], choice, log)
    log(f"Widget {choice}: {len(candidates)} started shows, {len(entries)} entries", DEBUG)
    return sort_entries(entries, choice.limit)


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _float(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0


def _dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _strings(value: Any) -> list[str]:
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


def artwork(
    show: Mapping[str, Any], episode: Mapping[str, Any], thumb_as_fanart: bool = False
) -> dict[str, str]:
    """Episode thumb, the show's poster/fanart/clearlogo..., and the same as tvshow.*

    thumb_as_fanart puts the episode thumb into "fanart" (the show's stays in tvshow.fanart):
    skins like Aeon Nox offer only Poster/FanArt for add-on widgets, not Thumb."""
    show_art, episode_art = _dict(show.get("art")), _dict(episode.get("art"))
    art = {k: v for k, v in episode_art.items() if k.startswith(("tvshow.", "season."))}
    for key in SHOW_ART:
        value = show_art.get(key) or art.get(f"tvshow.{key}")
        if value:
            art[key] = art[f"tvshow.{key}"] = value
    art["thumb"] = episode_art.get("thumb") or show_art.get("landscape") or show_art.get("fanart")
    if thumb_as_fanart and episode_art.get("thumb"):
        art["fanart"] = episode_art["thumb"]
    return {k: v for k, v in art.items() if isinstance(v, str) and v}


def _describe(tag: Any, show: Mapping[str, Any], episode: Mapping[str, Any]) -> None:
    path = episode.get("file") or ""
    # dbid and media type keep Kodi's own context menu (mark watched, information, ...)
    tag.setMediaType("episode")
    tag.setDbId(_int(episode.get("episodeid")))
    tag.setTitle(episode.get("title") or "")
    tag.setTvShowTitle(episode.get("showtitle") or show.get("title") or "")
    tag.setSeason(_int(episode.get("season")))
    tag.setEpisode(_int(episode.get("episode")))
    tag.setPlaycount(_int(episode.get("playcount")))
    tag.setPlot(episode.get("plot") or show.get("plot") or "")
    tag.setRating(_float(episode.get("rating")))
    tag.setDuration(_int(episode.get("runtime")))
    tag.setFirstAired(episode.get("firstaired") or "")
    tag.setPremiered(episode.get("firstaired") or "")
    tag.setLastPlayed(episode.get("lastplayed") or "")
    tag.setDateAdded(episode.get("dateadded") or "")
    tag.setFilenameAndPath(path)
    tag.setYear(_int(show.get("year")))
    tag.setGenres(_strings(show.get("genre")))
    tag.setStudios(_strings(show.get("studio")))
    tag.setMpaa(show.get("mpaa") or "")
    resume = _dict(episode.get("resume"))
    if _float(resume.get("position")) > 0:
        tag.setResumePoint(_float(resume.get("position")), _float(resume.get("total")))


def _streams(tag: Any, details: Mapping[str, Any]) -> None:
    """The first video stream and all audio streams (skins show 4K/HDR/audio flags)."""
    videos = [v for v in details.get("video") or [] if isinstance(v, dict)]
    for video in videos[:1]:
        tag.addVideoStream(
            xbmc.VideoStreamDetail(
                width=_int(video.get("width")),
                height=_int(video.get("height")),
                aspect=_float(video.get("aspect")),
                duration=_int(video.get("duration")),
                codec=video.get("codec") or "",
                stereomode=video.get("stereomode") or "",
                language=video.get("language") or "",
                hdrtype=video.get("hdrtype") or "",
            )
        )
    for audio in [a for a in details.get("audio") or [] if isinstance(a, dict)]:
        tag.addAudioStream(
            xbmc.AudioStreamDetail(
                channels=_int(audio.get("channels")) or -1,
                codec=audio.get("codec") or "",
                language=audio.get("language") or "",
            )
        )


def make_item(entry: Entry, thumb_as_fanart: bool = False) -> Item:
    show, episode = entry.show, entry.episode
    path = episode.get("file") or ""
    season, number = _int(episode.get("season")), _int(episode.get("episode"))
    item = xbmcgui.ListItem(f"{season}x{number:02d}. {episode.get('title') or ''}", offscreen=True)
    item.setPath(path)
    tag = item.getVideoInfoTag()
    _describe(tag, show, episode)
    _streams(tag, _dict(episode.get("streamdetails")))
    item.setArt(artwork(show, episode, thumb_as_fanart))
    # A plain file path (not a plugin URL), so Kodi plays it like a library item and resumes
    return path, item, False


def continue_items(
    choice: Choice, config: Config, batch: Batch, cache: Cache, log: Log
) -> list[Item]:
    names = config.rules.names
    key = f"{choice}|{sorted(names.items())}"
    stored = cache.get(key)
    if isinstance(stored, list):
        entries = [Entry(_dict(e.get("show")), _dict(e.get("episode"))) for e in stored]
    else:
        entries = collect(batch, choice, names, log)
        cache.put(key, [{"show": e.show, "episode": e.episode} for e in entries])
    return [make_item(e, config.thumb_as_fanart) for e in entries if e.episode.get("file")]


def root_items(base: str, limit: int, addon_path: str, tr: Callable[[int], str]) -> list[Item]:
    """Folders (never playable links), so a skin's widget dialog can pick them."""
    items: list[Item] = []
    for folder in root_folders(base, limit, addon_path, tr):
        item = xbmcgui.ListItem(folder.label, offscreen=True)
        item.setArt({"icon": folder.icon, "thumb": folder.icon})
        item.getVideoInfoTag().setPlot(folder.description)
        items.append((folder.url, item, True))
    return items


def show(
    argv: list[str],
    config: Config,
    batch: Batch,
    cache: Cache,
    log: Log,
    tr: Callable[[int], str],
    addon_path: str,
) -> None:
    """One plugin call. action=continue works on its own (a widget path), the root only lists."""
    base, handle = argv[0], int(argv[1])
    query = argv[2] if len(argv) > 2 else ""
    request = parse_request(query, config.widget_limit, config.ignore_specials, config.respect_gaps)
    if request.action == ACTION_CONTINUE:
        xbmcplugin.setContent(handle, CONTENT_CONTINUE)
        items = continue_items(request.choice, config, batch, cache, log)
    else:
        xbmcplugin.setContent(handle, CONTENT_ROOT)
        items = root_items(base, config.widget_limit, addon_path, tr)
    # An empty list is a valid answer: an empty widget, no error dialog
    for url, item, is_folder in items:
        xbmcplugin.addDirectoryItem(handle, url, item, isFolder=is_folder, totalItems=len(items))
    xbmcplugin.endOfDirectory(handle, succeeded=True, cacheToDisc=False)


def run(argv: list[str]) -> None:
    addon = xbmcaddon.Addon()
    config = load_config(addon)
    cache = Cache(
        os.path.join(xbmcvfs.translatePath(PROFILE), CACHE_FILE), config.cache_seconds, time.time
    )
    log = Log(xbmc.log, config.debug)
    show(
        argv,
        config,
        make_batch(xbmc.executeJSONRPC),
        cache,
        log,
        addon.getLocalizedString,
        xbmcvfs.translatePath(addon.getAddonInfo("path")),
    )
