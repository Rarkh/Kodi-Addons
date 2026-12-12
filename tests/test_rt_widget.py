"""ResolutionTagger widget: batch JSON-RPC, collecting the entries, list items, cache, plugin."""

from __future__ import annotations

import copy
import json
import os
from typing import Any

import pytest
from resolutiontagger import widget
from resolutiontagger.cache import Cache
from resolutiontagger.config import load_config
from resolutiontagger.continuing import FILTER_ALL, FILTER_HD, FILTER_UHD, Choice, Entry
from resolutiontagger.logger import Log
from resolutiontagger.tagger import RpcError, make_batch
from test_rt_service import FakeAddon

BASE = "plugin://service.resolutiontagger/"


def ep(show_id, season, number, playcount=0, position=0.0, lastplayed="", **extra):
    return {
        "episodeid": show_id * 1000 + season * 100 + number,
        "tvshowid": show_id,
        "title": f"Folge {number}",
        "showtitle": f"Show {show_id}",
        "season": season,
        "episode": number,
        "playcount": playcount,
        "resume": {"position": position, "total": 2700.0},
        "lastplayed": lastplayed,
        "file": f"nfs://nas/Serien/{show_id}/S{season:02d}E{number:02d}.mkv",
        **extra,
    }


class Library:
    """Kodi's JSON-RPC as a batch function; counts the batches and the episode requests."""

    def __init__(self) -> None:
        self.shows: dict[int, dict[str, Any]] = {}
        self.episodes: dict[int, list[dict[str, Any]]] = {}
        self.fail: set[str] = set()
        self.batches = 0
        self.episode_requests: list[int] = []

    def add(self, show_id, tags, lastplayed, episodes, title=None):
        watched = sum(1 for e in episodes if e["playcount"] > 0 and e["season"] > 0)
        self.shows[show_id] = {
            "tvshowid": show_id,
            "title": title or f"Show {show_id}",
            "tag": tags,
            "lastplayed": lastplayed,
            "episode": sum(1 for e in episodes if e["season"] > 0),
            "watchedepisodes": watched,
            "art": {"poster": f"poster{show_id}", "fanart": f"fanart{show_id}"},
        }
        self.episodes[show_id] = episodes

    def answer(self, method: str, params: dict[str, Any]) -> dict[str, Any] | RpcError:
        show_id: int = params.get("tvshowid", 0)
        if method in self.fail or f"{method}:{show_id}" in self.fail:
            return RpcError(f"{method}: failed")
        if method == "VideoLibrary.GetTVShows":
            assert params["properties"] == widget.SHOW_PROPERTIES
            if not self.shows:
                return {"limits": {"total": 0}}
            return {"tvshows": copy.deepcopy(list(self.shows.values()))}
        assert method == "VideoLibrary.GetEpisodes"
        if "filter" in params:
            assert params["filter"] == widget.IN_PROGRESS
            if "inprogress" in self.fail:
                return RpcError("inprogress: failed")
            started = [
                {"episodeid": e["episodeid"], "tvshowid": e["tvshowid"]}
                for eps in self.episodes.values()
                for e in eps
                if e["resume"]["position"] > 0
            ]
            return {"episodes": started + ["junk"]} if started else {}
        assert params["properties"] == widget.EPISODE_PROPERTIES
        self.episode_requests.append(show_id)
        return {"episodes": copy.deepcopy(self.episodes[show_id])}

    def __call__(self, calls):
        self.batches += 1
        return [self.answer(method, params) for method, params in calls]


def collect(library, choice=None, names=None):
    lines: list[str] = []
    log = Log(lambda message, level: lines.append(message), debug=True)
    entries = widget.collect(
        library, choice or Choice(), names or load_config(FakeAddon()).rules.names, log
    )
    return entries, lines


def titles(entries):
    return [(e.show["title"], e.episode["season"], e.episode["episode"]) for e in entries]


# ---- batch JSON-RPC -------------------------------------------------------------------------


def test_batch_sends_one_array_and_maps_the_answers_by_id():
    sent: list[Any] = []

    def execute(text: str) -> str:
        request = json.loads(text)
        sent.append(request)
        return json.dumps(
            [
                {"id": 1, "error": {"message": "Invalid params."}},
                {"id": 0, "result": {"tvshows": []}},
                "junk",
            ]
        )

    answers = make_batch(execute)([("A", {"x": 1}), ("B", {}), ("C", {})])
    assert len(sent) == 1 and [r["method"] for r in sent[0]] == ["A", "B", "C"]
    assert answers[0] == {"tvshows": []}
    assert isinstance(answers[1], RpcError) and "Invalid params." in str(answers[1])
    assert isinstance(answers[2], RpcError) and "invalid response" in str(answers[2])


def test_batch_falls_back_to_single_requests():
    sent: list[Any] = []

    def execute(text: str) -> str:
        request = json.loads(text)
        sent.append(request)
        if isinstance(request, list):
            return json.dumps({"error": {"message": "batch not supported"}})
        if request["method"] == "B":
            return json.dumps({"id": request["id"], "error": {"message": "nope"}})
        return json.dumps({"id": request["id"], "result": {"ok": request["method"]}})

    answers = make_batch(execute)([("A", {}), ("B", {})])
    assert answers[0] == {"ok": "A"}
    assert isinstance(answers[1], RpcError)
    assert len(sent) == 3


def test_batch_without_calls_sends_nothing():
    assert make_batch(lambda text: pytest.fail("no request expected"))([]) == []


# ---- collecting the entries -----------------------------------------------------------------


def library_with_three_shows() -> Library:
    lib = Library()
    lib.add(1, ["4K", "Sci-Fi"], "2026-12-10 20:00:00", [ep(1, 1, 1, 1), ep(1, 1, 2)])
    lib.add(2, ["HD"], "2026-12-11 20:00:00", [ep(2, 1, 1, 1), ep(2, 1, 2, position=300)])
    lib.add(3, ["SD"], "2026-12-09 20:00:00", [ep(3, 1, 10, 1), ep(3, 2, 1)])
    lib.add(4, [], "2026-12-12 20:00:00", [ep(4, 1, 1, 1), ep(4, 1, 2)], title="Ohne Tag")
    lib.add(5, ["HD"], "2026-12-12 21:00:00", [ep(5, 1, 1, 1), ep(5, 1, 2, 1)])  # finished
    lib.add(6, ["4K"], "", [ep(6, 1, 1), ep(6, 1, 2)])  # not started
    return lib


def test_filter_4k():
    entries, _ = collect(library_with_three_shows(), Choice(filter=FILTER_UHD))
    assert titles(entries) == [("Show 1", 1, 2)]


def test_filter_hd_takes_hd_and_sd():
    entries, _ = collect(library_with_three_shows(), Choice(filter=FILTER_HD))
    assert titles(entries) == [("Show 2", 1, 2), ("Show 3", 2, 1)]


def test_filter_all_sorted_by_the_show_played_last():
    lib = library_with_three_shows()
    entries, lines = collect(lib, Choice(filter=FILTER_ALL))
    assert titles(entries) == [
        ("Ohne Tag", 1, 2),
        ("Show 2", 1, 2),
        ("Show 1", 1, 2),
        ("Show 3", 2, 1),
    ]
    assert sorted(lib.episode_requests) == [1, 2, 3, 4]  # finished and new shows cost nothing
    assert lib.batches == 2
    assert any("4 started shows, 4 entries" in line for line in lines)


def test_tag_names_come_from_the_settings():
    lib = Library()
    lib.add(1, ["UHD"], "2026-12-10", [ep(1, 1, 1, 1), ep(1, 1, 2)])
    lib.add(2, ["4K"], "2026-12-10", [ep(2, 1, 1, 1), ep(2, 1, 2)])
    names = load_config(FakeAddon(tag_uhd="UHD")).rules.names
    entries, _ = collect(lib, Choice(filter=FILTER_UHD), names)
    assert [e.show["tvshowid"] for e in entries] == [1]


def test_show_started_only_by_a_resume_point():
    lib = Library()
    lib.add(1, ["HD"], "2026-12-10", [ep(1, 1, 1, position=120), ep(1, 1, 2)])
    entries, _ = collect(lib)
    assert titles(entries) == [("Show 1", 1, 1)]


def test_stops_asking_once_the_limit_is_reached():
    lib = Library()
    for show_id in range(1, 36):
        lib.add(
            show_id, ["HD"], f"2026-12-{show_id:02d}", [ep(show_id, 1, 1, 1), ep(show_id, 1, 2)]
        )
    entries, _ = collect(lib, Choice(limit=12))
    assert len(entries) == 12
    assert entries[0].show["tvshowid"] == 35
    assert len(lib.episode_requests) == 20  # two batches of 10, not all 35 shows
    assert lib.batches == 3


def test_empty_library():
    lib = Library()
    entries, _ = collect(lib)
    assert entries == []
    assert lib.batches == 1


def test_library_errors():
    lib = library_with_three_shows()
    lib.fail.add("VideoLibrary.GetTVShows")
    entries, lines = collect(lib)
    assert entries == []
    assert any("cannot read the TV shows" in line for line in lines)

    lib = library_with_three_shows()
    lib.fail |= {"inprogress", "VideoLibrary.GetEpisodes:4"}
    entries, lines = collect(lib)
    # show 2 still counts (one episode watched); its resume point comes with its episodes
    assert titles(entries) == [("Show 2", 1, 2), ("Show 1", 1, 2), ("Show 3", 2, 1)]
    assert any("cannot read episodes in progress" in line for line in lines)
    assert any("Ohne Tag" in line and "failed" in line for line in lines)


def test_junk_shows_are_ignored():
    def batch(calls):
        return [{"tvshows": ["junk", None]} for _ in calls]

    entries, _ = collect(batch)
    assert entries == []


# ---- list items -----------------------------------------------------------------------------


class FakeTag:
    def __init__(self) -> None:
        self.calls: dict[str, tuple[Any, ...]] = {}
        self.streams: list[Any] = []

    def __getattr__(self, name: str):
        if name.startswith("add"):
            return self.streams.append
        return lambda *args: self.calls.__setitem__(name, args)


class FakeItem:
    def __init__(self, label: str = "", offscreen: bool = False) -> None:
        self.label = label
        self.offscreen = offscreen
        self.path = ""
        self.art: dict[str, str] = {}
        self.tag = FakeTag()

    def setPath(self, path):  # noqa: N802
        self.path = path

    def setArt(self, art):  # noqa: N802
        self.art = art

    def getVideoInfoTag(self):  # noqa: N802
        return self.tag


@pytest.fixture
def fake_gui(monkeypatch):
    monkeypatch.setattr(widget.xbmcgui, "ListItem", FakeItem)
    monkeypatch.setattr(widget.xbmc, "VideoStreamDetail", lambda **kw: ("video", kw))
    monkeypatch.setattr(widget.xbmc, "AudioStreamDetail", lambda **kw: ("audio", kw))


SHOW = {
    "tvshowid": 7,
    "title": "Foundation",
    "year": 2021,
    "genre": ["Sci-Fi", 3],
    "studio": "not a list",
    "mpaa": "FSK 12",
    "plot": "Show plot",
    "art": {"poster": "p.jpg", "fanart": "f.jpg", "clearlogo": "l.png"},
}


def test_make_item(fake_gui):
    episode = ep(
        7,
        2,
        3,
        position=754.5,
        lastplayed="2026-12-10 20:00:00",
        runtime=3120,
        rating="7.9",
        plot="",
        firstaired="2023-07-14",
        dateadded="2023-08-01 10:00:00",
        art={"thumb": "t.jpg", "season.poster": "s2.jpg", "tvshow.banner": "b.jpg"},
        streamdetails={
            "video": [{"width": 3840, "height": 1600, "codec": "hevc", "hdrtype": "dolbyvision"}],
            "audio": [{"channels": 6, "codec": "eac3", "language": "ger"}, "junk"],
        },
    )
    url, item, is_folder = widget.make_item(Entry(SHOW, episode))
    assert (url, is_folder) == (episode["file"], False)
    assert item.path == episode["file"] and item.offscreen
    assert item.label == "2x03. Folge 3"
    calls = item.tag.calls
    assert calls["setMediaType"] == ("episode",)
    assert calls["setDbId"] == (7203,)
    assert calls["setTvShowTitle"] == ("Show 7",)
    assert (calls["setSeason"], calls["setEpisode"]) == ((2,), (3,))
    assert calls["setResumePoint"] == (754.5, 2700.0)
    assert calls["setRating"] == (7.9,)
    assert calls["setDuration"] == (3120,)
    assert calls["setPlot"] == ("Show plot",)
    assert calls["setGenres"] == (["Sci-Fi"],)
    assert calls["setStudios"] == ([],)
    assert calls["setYear"] == (2021,)
    assert item.tag.streams[0][0] == "video"
    assert item.tag.streams[0][1]["width"] == 3840
    assert item.tag.streams[0][1]["hdrtype"] == "dolbyvision"
    assert item.tag.streams[1][1] == {"channels": 6, "codec": "eac3", "language": "ger"}
    assert item.art == {
        "thumb": "t.jpg",
        "poster": "p.jpg",
        "tvshow.poster": "p.jpg",
        "fanart": "f.jpg",
        "tvshow.fanart": "f.jpg",
        "clearlogo": "l.png",
        "tvshow.clearlogo": "l.png",
        "banner": "b.jpg",
        "tvshow.banner": "b.jpg",
        "season.poster": "s2.jpg",
    }


def test_make_item_with_little_data(fake_gui):
    episode = {"file": "x.mkv", "season": "?", "rating": "n/a", "resume": None}
    _, item, _ = widget.make_item(Entry({"art": {"landscape": "land.jpg"}}, episode))
    assert "setResumePoint" not in item.tag.calls
    assert item.tag.calls["setRating"] == (0.0,)
    assert item.label == "0x00. "
    assert item.tag.streams == []
    assert item.art["thumb"] == "land.jpg"
    _, item, _ = widget.make_item(Entry({}, {"file": "y.mkv"}))
    assert item.art == {}


# ---- cache ----------------------------------------------------------------------------------


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_cache_keeps_values_for_its_time(tmp_path):
    clock = Clock()
    cache = Cache(str(tmp_path / "sub" / "cache.json"), 30, clock)
    assert cache.get("a") is None
    cache.put("a", [1, 2])
    clock.now += 10
    cache.put("b", {"x": 1})
    assert cache.get("a") == [1, 2]
    clock.now += 25
    assert cache.get("a") is None  # 35 s old
    assert cache.get("b") == {"x": 1}
    cache.put("c", 3)  # drops the old "a"
    data = json.loads((tmp_path / "sub" / "cache.json").read_text(encoding="utf-8"))
    assert sorted(data) == ["b", "c"]
    cache.clear()
    assert not (tmp_path / "sub" / "cache.json").exists()
    cache.clear()  # nothing there: no error


def test_cache_switched_off(tmp_path):
    cache = Cache(str(tmp_path / "cache.json"), 0, Clock())
    cache.put("a", 1)
    assert cache.get("a") is None
    assert not (tmp_path / "cache.json").exists()


def test_cache_survives_broken_files(tmp_path):
    path = tmp_path / "cache.json"
    cache = Cache(str(path), 30, Clock())
    path.write_text("{broken", encoding="utf-8")
    assert cache.get("a") is None
    path.write_text("[1]", encoding="utf-8")
    assert cache.get("a") is None
    path.write_text('{"a": {"time": "x", "value": 1}, "b": 5}', encoding="utf-8")
    assert cache.get("a") is None
    cache.put("c", 1)
    assert sorted(json.loads(path.read_text(encoding="utf-8"))) == ["c"]


def test_cache_that_cannot_be_written(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    cache = Cache(str(blocker / "cache.json"), 30, Clock())  # a folder below a file
    cache.put("a", 1)
    assert cache.get("a") is None


def test_continue_items_use_the_cache(tmp_path, fake_gui):
    lib = library_with_three_shows()
    lib.episodes[1][1]["file"] = ""  # an entry without a file is not shown
    config = load_config(FakeAddon())
    cache = Cache(str(tmp_path / "c.json"), 30, Clock())
    log = Log(lambda message, level: None)
    first = widget.continue_items(Choice(), config, lib, cache, log)
    batches = lib.batches
    second = widget.continue_items(Choice(), config, lib, cache, log)
    assert lib.batches == batches  # from the cache
    assert [u for u, _, _ in first] == [u for u, _, _ in second]
    assert len(first) == 3
    widget.continue_items(Choice(limit=2), config, lib, cache, log)
    assert lib.batches > batches  # other options, other key


# ---- the plugin call ------------------------------------------------------------------------


class Directory:
    def __init__(self) -> None:
        self.content = ""
        self.items: list[tuple[str, Any, bool, int]] = []
        self.ended: dict[str, Any] = {}


@pytest.fixture
def directory(monkeypatch, fake_gui):
    result = Directory()
    monkeypatch.setattr(widget.xbmcplugin, "setContent", lambda h, c: setattr(result, "content", c))
    monkeypatch.setattr(
        widget.xbmcplugin,
        "addDirectoryItem",
        lambda h, url, item, isFolder=False, totalItems=0: result.items.append(  # noqa: N803
            (url, item, isFolder, totalItems)
        ),
    )
    monkeypatch.setattr(
        widget.xbmcplugin, "endOfDirectory", lambda h, **kw: result.ended.update(kw)
    )
    return result


def call(argv, lib, tmp_path, **settings):
    config = load_config(FakeAddon(**settings))
    cache = Cache(str(tmp_path / "c.json"), 30, Clock())
    widget.show(
        argv, config, lib, cache, Log(lambda message, level: None), lambda i: f"#{i}", "/addons/rt"
    )


def test_root_route_lists_three_folders(directory, tmp_path):
    lib = Library()
    call([BASE, "3", "?action=root"], lib, tmp_path, widget_limit=30)
    assert directory.content == "files"
    assert [(url, folder) for url, _, folder, _ in directory.items] == [
        (BASE + "?action=continue&filter=4k&limit=30", True),
        (BASE + "?action=continue&filter=hd&limit=30", True),
        (BASE + "?action=continue&filter=all&limit=30", True),
    ]
    first = directory.items[0][1]
    assert first.label == "#30040"
    assert first.art["icon"] == "/addons/rt/resources/media/continue_4k.png"
    assert first.tag.calls["setPlot"] == ("#30048",)
    assert directory.ended == {"succeeded": True, "cacheToDisc": False}
    assert lib.batches == 0  # the root asks the library nothing


def test_root_is_the_default_route(directory, tmp_path):
    call([BASE, "3"], Library(), tmp_path)
    assert directory.content == "files"
    assert len(directory.items) == 3


def test_continue_route_works_directly_as_a_widget_path(directory, tmp_path):
    call([BASE, "5", "?action=continue&filter=hd&limit=1"], library_with_three_shows(), tmp_path)
    assert directory.content == "episodes"
    assert [(url, folder, total) for url, _, folder, total in directory.items] == [
        ("nfs://nas/Serien/2/S01E02.mkv", False, 1)
    ]


def test_continue_route_with_an_empty_result(directory, tmp_path):
    call([BASE, "5", "?action=continue&filter=4k"], Library(), tmp_path)
    assert directory.content == "episodes"
    assert directory.items == []
    assert directory.ended["succeeded"] is True


def test_run_wires_kodi(monkeypatch):
    captured: list[Any] = []
    monkeypatch.setattr(widget, "show", lambda *args: captured.append(args))
    widget.run([BASE, "1", ""])
    argv, config, batch, cache, log, tr, path = captured[0]
    assert argv == [BASE, "1", ""]
    assert cache.path.endswith("widget_cache.json")
    assert os.path.basename(cache.path) == "widget_cache.json"
    assert callable(batch) and callable(tr) and isinstance(path, str)
    assert log.debug is config.debug


def test_started_show_with_only_gaps_left_is_skipped():
    lib = Library()
    lib.add(1, ["HD"], "2026-12-10", [ep(1, 1, 1, 1), ep(1, 1, 2), ep(1, 1, 3, 1)])
    entries, _ = collect(lib)
    assert entries == []
    assert lib.episode_requests == [1]
    entries, _ = collect(lib, Choice(respect_gaps=True))
    assert titles(entries) == [("Show 1", 1, 2)]


def test_episode_thumb_as_fanart(fake_gui):
    episode = {"file": "x.mkv", "art": {"thumb": "t.jpg"}}
    show = {"art": {"fanart": "f.jpg", "poster": "p.jpg"}}
    _, item, _ = widget.make_item(Entry(show, episode), thumb_as_fanart=True)
    assert item.art["fanart"] == "t.jpg"
    assert item.art["tvshow.fanart"] == "f.jpg"
    assert item.art["thumb"] == "t.jpg"
    _, item, _ = widget.make_item(Entry(show, {"file": "x.mkv"}), thumb_as_fanart=True)
    assert item.art["fanart"] == "f.jpg"  # no episode thumb: the show's fanart stays


def test_continue_route_uses_the_fanart_setting(directory, tmp_path):
    lib = library_with_three_shows()
    lib.episodes[2][1]["art"] = {"thumb": "ep.jpg"}
    call([BASE, "5", "?action=continue&filter=hd&limit=1"], lib, tmp_path, thumb_as_fanart=True)
    assert directory.items[0][1].art["fanart"] == "ep.jpg"
