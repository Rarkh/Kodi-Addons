"""Pure logic: classify a resolution, decide the tags of a show, merge them with foreign tags.

No Kodi imports here, so all of it is tested directly.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping, Sequence

UHD, HD, SD = "4k", "hd", "sd"
CLASSES = (UHD, HD, SD)  # highest first
DEFAULT_NAMES = {UHD: "4K", HD: "HD", SD: "SD"}

# Values of the setting "mixed shows"
MAJORITY, ALL, HIGHEST = 0, 1, 2


@dataclass(frozen=True)
class Thresholds:
    """A video is 4K if its width or height reaches the 4K value, else HD if it reaches the HD
    value, else SD. Width and height both count, so cinemascope (3840x1600, 1920x800, 1280x536)
    is judged by its width and lands in the right class."""

    uhd_width: int = 3200
    uhd_height: int = 2000
    hd_width: int = 1200
    hd_height: int = 720


DEFAULT_THRESHOLDS = Thresholds()


@dataclass(frozen=True)
class Rules:
    thresholds: Thresholds = DEFAULT_THRESHOLDS
    names: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_NAMES))
    mode: int = MAJORITY
    # Tag names that belong to this add-on (the current ones plus names used before a rename)
    previous: Sequence[str] = ()

    def owned(self) -> list[str]:
        return [*self.names.values(), *self.previous]


@dataclass(frozen=True)
class Decision:
    counts: dict[str, int]
    classes: list[str]  # empty: no episode with stream details, nothing is changed
    tags: list[str] | None  # the new tag list, None if nothing changes


def classify(width: int, height: int, thresholds: Thresholds = DEFAULT_THRESHOLDS) -> str:
    if width >= thresholds.uhd_width or height >= thresholds.uhd_height:
        return UHD
    if width >= thresholds.hd_width or height >= thresholds.hd_height:
        return HD
    return SD


def _size(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def resolution(streamdetails: Any) -> tuple[int, int] | None:
    """Width and height of the first video stream; None if Kodi knows none (not scanned yet,
    stream details off, or a file Kodi could not open)."""
    if not isinstance(streamdetails, dict):
        return None
    video = streamdetails.get("video")
    if not isinstance(video, list) or not video or not isinstance(video[0], dict):
        return None
    width, height = _size(video[0].get("width")), _size(video[0].get("height"))
    if width <= 0 and height <= 0:
        return None
    return width, height


def count_classes(episodes: Iterable[Any], thresholds: Thresholds = DEFAULT_THRESHOLDS) -> Counter:
    """How many episodes fall into each class; episodes without stream details are skipped."""
    counts: Counter = Counter()
    for episode in episodes:
        if not isinstance(episode, dict):
            continue
        size = resolution(episode.get("streamdetails"))
        if size:
            counts[classify(size[0], size[1], thresholds)] += 1
    return counts


def choose(counts: Mapping[str, int], mode: int = MAJORITY) -> list[str]:
    """The classes a show is tagged with. Majority: a tie goes to the higher class."""
    present = [c for c in CLASSES if counts.get(c, 0) > 0]
    if not present or mode == ALL:
        return present
    if mode == HIGHEST:
        return present[:1]
    best = max(counts[c] for c in present)
    return [next(c for c in present if counts[c] == best)]


def _key(tag: str) -> str:
    return tag.strip().casefold()


def merge_tags(
    existing: Sequence[str], owned: Iterable[str], wanted: Sequence[str]
) -> list[str] | None:
    """Replace the add-on's own tags in `existing` by `wanted` and keep all others.

    Own tags are recognised case-insensitively. Returns None if the result has the same tags
    as `existing` (order does not matter), so nothing has to be written."""
    own = {_key(t) for t in owned if _key(t)}
    kept = [t for t in existing if _key(t) not in own]
    added = [t for t in dict.fromkeys(wanted) if t.strip()]
    result = kept + added
    if sorted(result) == sorted(existing):
        return None
    return result


def decide(tags: Sequence[str], episodes: Iterable[Any], rules: Rules) -> Decision:
    """Everything that is decided for one show."""
    counts = count_classes(episodes, rules.thresholds)
    classes = choose(counts, rules.mode)
    if not classes:
        return Decision(dict(counts), [], None)
    wanted = [rules.names[c] for c in classes]
    return Decision(dict(counts), classes, merge_tags(tags, rules.owned(), wanted))


def parse_names(text: str) -> list[str]:
    """Tag names stored as one setting, separated by |."""
    return [part.strip() for part in text.split("|") if part.strip()]


def format_names(names: Iterable[str]) -> str:
    return "|".join(dict.fromkeys(n.strip() for n in names if n.strip()))
