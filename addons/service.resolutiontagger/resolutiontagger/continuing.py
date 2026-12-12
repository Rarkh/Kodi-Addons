"""Pure logic of the "continue watching" widget: which shows qualify and which episode each one
offers. No Kodi imports here, so all of it is tested directly."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from .logic import HD, SD, UHD

FILTER_UHD, FILTER_HD, FILTER_ALL = "4k", "hd", "all"
FILTERS = (FILTER_UHD, FILTER_HD, FILTER_ALL)


@dataclass(frozen=True)
class Choice:
    """The options of one widget call."""

    filter: str = FILTER_ALL
    limit: int = 25
    ignore_specials: bool = True
    respect_gaps: bool = False


@dataclass(frozen=True)
class Entry:
    show: dict[str, Any]
    episode: dict[str, Any]

    @property
    def lastplayed(self) -> str:
        return max(_text(self.show, "lastplayed"), _text(self.episode, "lastplayed"))


def _text(item: Mapping[str, Any], key: str) -> str:
    value = item.get(key)
    return value if isinstance(value, str) else ""


def _number(item: Mapping[str, Any], key: str) -> float:
    value = item.get(key)
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0


def wanted_tags(filter_name: str, names: Mapping[str, str]) -> list[str] | None:
    """The tags a show needs for a filter (one of them is enough); None: no filter."""
    if filter_name == FILTER_UHD:
        return [names[UHD]]
    if filter_name == FILTER_HD:
        return [names[HD], names[SD]]
    return None


def matches(show: Mapping[str, Any], tags: Sequence[str] | None) -> bool:
    if tags is None:
        return True
    have = {t.strip().casefold() for t in show.get("tag") or [] if isinstance(t, str)}
    return any(t.strip().casefold() in have for t in tags)


def is_candidate(show: Mapping[str, Any], resuming_shows: Iterable[Any]) -> bool:
    """Started (an episode watched or one with a resume point) and not obviously finished.
    Only candidates cost a request for their episodes."""
    resuming = show.get("tvshowid") in set(resuming_shows)
    watched, total = _number(show, "watchedepisodes"), _number(show, "episode")
    return resuming or 0 < watched < total


def season_episode(episode: Mapping[str, Any]) -> tuple[float, float]:
    return _number(episode, "season"), _number(episode, "episode")


def is_watched(episode: Mapping[str, Any]) -> bool:
    return _number(episode, "playcount") > 0


def resume_position(episode: Mapping[str, Any]) -> float:
    resume = episode.get("resume")
    return _number(resume, "position") if isinstance(resume, dict) else 0


def pick_episode(
    episodes: Iterable[Any], ignore_specials: bool = True, respect_gaps: bool = False
) -> dict[str, Any] | None:
    """The one episode a show offers, or None.

    a) An unwatched episode with a resume point wins; of several the one played last.
    b) Else the first unwatched episode after the last watched one (by season and episode).
       If there is none but unwatched episodes before it (gaps), the show is left out unless
       respect_gaps is on; then the first gap is offered.
    c) Everything watched (or nothing watched yet): None.
    Specials (season 0) do not count when ignore_specials is on."""
    usable = [
        e
        for e in episodes
        if isinstance(e, dict) and not (ignore_specials and _number(e, "season") == 0)
    ]
    resuming = [e for e in usable if not is_watched(e) and resume_position(e) > 0]
    if resuming:
        return max(resuming, key=lambda e: (_text(e, "lastplayed"), season_episode(e)))
    ordered = sorted(usable, key=season_episode)
    watched = [i for i, e in enumerate(ordered) if is_watched(e)]
    if not watched:
        return None
    last = watched[-1]
    following = next((e for e in ordered[last + 1 :] if not is_watched(e)), None)
    if following is not None or not respect_gaps:
        return following
    return next((e for e in ordered[:last] if not is_watched(e)), None)


def by_lastplayed(shows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Shows, the one played last first (the order the episodes are asked for)."""
    return sorted(shows, key=lambda s: _text(s, "lastplayed"), reverse=True)


def sort_entries(entries: Iterable[Entry], limit: int) -> list[Entry]:
    """Show played last first, cut to limit."""
    return sorted(entries, key=lambda e: e.lastplayed, reverse=True)[: max(0, limit)]
