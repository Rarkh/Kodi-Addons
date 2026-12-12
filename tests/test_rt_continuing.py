"""ResolutionTagger widget: which shows qualify, which episode each offers, and the routes."""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

from resolutiontagger.continuing import (
    FILTER_ALL,
    FILTER_HD,
    FILTER_UHD,
    Entry,
    by_lastplayed,
    is_candidate,
    matches,
    pick_episode,
    resume_position,
    sort_entries,
    wanted_tags,
)
from resolutiontagger.logic import DEFAULT_NAMES, HD, SD, UHD
from resolutiontagger.routes import (
    ACTION_CONTINUE,
    ACTION_ROOT,
    CONTENT_CONTINUE,
    CONTENT_ROOT,
    MAX_LIMIT,
    continue_url,
    parse_request,
    root_folders,
)


def ep(season, number, playcount=0, position=0.0, lastplayed="", **extra):
    return {
        "episodeid": season * 100 + number,
        "season": season,
        "episode": number,
        "playcount": playcount,
        "resume": {"position": position, "total": 2700.0},
        "lastplayed": lastplayed,
        **extra,
    }


def numbers(episode):
    return (episode["season"], episode["episode"]) if episode else None


# ---- pick_episode: a) started episode ------------------------------------------------------


def test_started_episode_beats_next_episode():
    episodes = [ep(1, 1, 1), ep(1, 2, 1), ep(1, 3), ep(1, 5, position=600)]
    assert numbers(pick_episode(episodes)) == (1, 5)


def test_several_started_episodes_take_the_one_played_last():
    episodes = [
        ep(1, 1, position=100, lastplayed="2026-12-01 20:00:00"),
        ep(2, 4, position=900, lastplayed="2026-12-10 21:30:00"),
        ep(1, 7, position=300, lastplayed="2026-12-05 19:00:00"),
    ]
    assert numbers(pick_episode(episodes)) == (2, 4)


def test_a_watched_episode_with_a_resume_point_does_not_count_as_started():
    episodes = [ep(1, 1, 1, position=1200), ep(1, 2)]
    assert numbers(pick_episode(episodes)) == (1, 2)


def test_resume_position_of_odd_data():
    assert resume_position({"resume": None}) == 0
    assert resume_position({"resume": {"position": True}}) == 0
    assert resume_position({}) == 0


# ---- pick_episode: b) next episode ----------------------------------------------------------


def test_next_episode_after_the_last_watched():
    episodes = [ep(1, 3), ep(1, 1, 1), ep(1, 2, 1)]  # Kodi's order does not matter
    assert numbers(pick_episode(episodes)) == (1, 3)


def test_season_change():
    episodes = [ep(1, n, 1) for n in range(1, 11)] + [ep(2, 1), ep(2, 2)]
    assert numbers(pick_episode(episodes)) == (2, 1)


def test_next_after_the_last_watched_even_with_an_earlier_gap():
    episodes = [ep(1, 1, 1), ep(1, 2), ep(1, 3, 1), ep(1, 4)]
    assert numbers(pick_episode(episodes)) == (1, 4)


def test_only_gaps_left_skips_the_show_by_default():
    episodes = [ep(1, 1, 1), ep(1, 2), ep(1, 3, 1)]
    assert pick_episode(episodes) is None
    assert numbers(pick_episode(episodes, respect_gaps=True)) == (1, 2)


def test_specials_are_ignored_by_default():
    episodes = [ep(0, 1), ep(1, 1, 1), ep(1, 2, 1)]
    assert pick_episode(episodes) is None  # only the special is unwatched
    assert numbers(pick_episode([ep(0, 3, position=50), ep(1, 1, 1), ep(1, 2)])) == (1, 2)


def test_specials_count_when_switched_on():
    episodes = [ep(0, 1), ep(1, 1, 1), ep(1, 2, 1)]
    assert pick_episode(episodes, ignore_specials=False) is None  # a gap before the last watched
    assert numbers(pick_episode(episodes, ignore_specials=False, respect_gaps=True)) == (0, 1)
    started = [ep(0, 3, position=50), ep(1, 1, 1), ep(1, 2)]
    assert numbers(pick_episode(started, ignore_specials=False)) == (0, 3)


# ---- pick_episode: c) nothing to offer -------------------------------------------------------


def test_completely_watched_show():
    assert pick_episode([ep(1, 1, 1), ep(1, 2, 2), ep(2, 1, 1)]) is None


def test_nothing_watched_yet_and_no_episodes():
    assert pick_episode([ep(1, 1), ep(1, 2)]) is None
    assert pick_episode([]) is None
    assert pick_episode(["junk", None]) is None


# ---- filters and candidates ------------------------------------------------------------------


def test_wanted_tags_come_from_the_settings():
    names = {UHD: "UHD", HD: "1080p", SD: "Alt"}
    assert wanted_tags(FILTER_UHD, names) == ["UHD"]
    assert wanted_tags(FILTER_HD, names) == ["1080p", "Alt"]
    assert wanted_tags(FILTER_ALL, names) is None


def test_matches():
    assert matches({"tag": ["Anime", "4k "]}, ["4K"])
    assert matches({"tag": ["SD"]}, ["HD", "SD"])
    assert not matches({"tag": ["Anime"]}, ["4K"])


def test_show_without_a_tag():
    show = {"title": "Neu"}
    assert not matches(show, wanted_tags(FILTER_UHD, DEFAULT_NAMES))
    assert not matches({"tag": None}, wanted_tags(FILTER_HD, DEFAULT_NAMES))
    assert matches(show, wanted_tags(FILTER_ALL, DEFAULT_NAMES))


def test_is_candidate():
    assert is_candidate({"tvshowid": 1, "watchedepisodes": 3, "episode": 10}, set())
    assert not is_candidate({"tvshowid": 1, "watchedepisodes": 0, "episode": 10}, set())
    assert not is_candidate({"tvshowid": 1, "watchedepisodes": 10, "episode": 10}, set())
    # started only by a resume point, or watched completely but re-watching
    assert is_candidate({"tvshowid": 1, "watchedepisodes": 0, "episode": 10}, {1})
    assert is_candidate({"tvshowid": 1, "watchedepisodes": 10, "episode": 10}, [1])


# ---- sorting --------------------------------------------------------------------------------


def test_sorting_by_the_show_played_last_and_limit():
    a = Entry({"title": "A", "lastplayed": "2026-12-01 10:00:00"}, ep(1, 2))
    b = Entry({"title": "B", "lastplayed": "2026-12-03 10:00:00"}, ep(1, 2))
    c = Entry({"title": "C", "lastplayed": ""}, ep(1, 2, lastplayed="2026-12-02 10:00:00"))
    assert [e.show["title"] for e in sort_entries([a, b, c], 25)] == ["B", "C", "A"]
    assert [e.show["title"] for e in sort_entries([a, b, c], 2)] == ["B", "C"]
    assert sort_entries([a], 0) == []


def test_by_lastplayed():
    shows = [{"t": 1, "lastplayed": "2026-01-01"}, {"t": 2}, {"t": 3, "lastplayed": "2026-05-01"}]
    assert [s["t"] for s in by_lastplayed(shows)] == [3, 1, 2]


def test_empty_library():
    assert sort_entries([], 25) == []
    assert by_lastplayed([]) == []


# ---- routes ---------------------------------------------------------------------------------

BASE = "plugin://service.resolutiontagger/"


def tr(string_id: int) -> str:
    return f"#{string_id}"


def test_root_has_exactly_three_folders_with_the_right_urls():
    folders = root_folders(BASE, 25, "C:\\Kodi\\addons\\service.resolutiontagger\\", tr)
    assert [f.url for f in folders] == [
        BASE + "?action=continue&filter=4k&limit=25",
        BASE + "?action=continue&filter=hd&limit=25",
        BASE + "?action=continue&filter=all&limit=25",
    ]
    assert [f.label for f in folders] == ["#30040", "#30041", "#30042"]
    assert [f.description for f in folders] == ["#30048", "#30049", "#30050"]
    assert folders[0].icon == (
        "C:\\Kodi\\addons\\service.resolutiontagger/resources/media/continue_4k.png"
    )


def test_root_urls_lead_to_the_continue_route():
    for folder in root_folders(BASE, 40, "/addons/x", tr):
        query = urlsplit(folder.url).query
        request = parse_request(query, 25)
        assert request.action == ACTION_CONTINUE
        assert request.choice.limit == 40
        assert parse_qs(query)["filter"][0] == request.choice.filter


def test_parse_request():
    assert parse_request("", 25).action == ACTION_ROOT
    assert parse_request("?action=root", 25).action == ACTION_ROOT
    assert parse_request("?action=nonsense", 25).action == ACTION_ROOT
    request = parse_request("?action=continue&filter=4K&limit=10", 25, False, True)
    assert request.action == ACTION_CONTINUE
    assert request.choice.filter == FILTER_UHD
    assert request.choice.limit == 10
    assert (request.choice.ignore_specials, request.choice.respect_gaps) == (False, True)
    assert parse_request("action=continue&filter=hd", 25).choice.filter == FILTER_HD
    assert parse_request("action=continue&filter=xyz&limit=abc", 30).choice.limit == 30
    assert parse_request("action=continue&filter=xyz", 30).choice.filter == FILTER_ALL
    assert parse_request("action=continue&limit=0", 30).choice.limit == 1
    assert parse_request("action=continue&limit=99999", 30).choice.limit == MAX_LIMIT


def test_content_types():
    assert (CONTENT_ROOT, CONTENT_CONTINUE) == ("files", "episodes")


def test_continue_url():
    assert continue_url(BASE, "hd", 5) == BASE + "?action=continue&filter=hd&limit=5"
