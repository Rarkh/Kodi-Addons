"""ResolutionTagger: classification, choosing the tags of a show and merging them (pure logic)."""

from __future__ import annotations

import pytest
from resolutiontagger.logic import (
    ALL,
    HD,
    HIGHEST,
    MAJORITY,
    SD,
    UHD,
    Rules,
    Thresholds,
    choose,
    classify,
    count_classes,
    decide,
    format_names,
    merge_tags,
    parse_names,
    resolution,
)


def episode(width, height):
    return {"streamdetails": {"video": [{"width": width, "height": height}], "audio": []}}


NO_DETAILS = {"streamdetails": {"video": [], "audio": [], "subtitle": []}}


# ---- classify -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "width, height, expected",
    [
        (3840, 2160, UHD),
        (3840, 1600, UHD),  # cinemascope 4K
        (3840, 1608, UHD),
        (4096, 1716, UHD),  # DCI scope
        (3200, 1340, UHD),
        (2880, 2160, UHD),  # 4K cropped to 4:3: height decides
        (2560, 1440, HD),  # QHD is not 4K
        (1920, 1080, HD),
        (1920, 800, HD),  # cinemascope 1080p
        (1920, 804, HD),
        (1440, 1080, HD),  # anamorphic HDV
        (1280, 720, HD),
        (1280, 536, HD),  # cinemascope 720p
        (960, 720, HD),  # 720p cropped to 4:3
        (1024, 576, SD),  # widescreen PAL
        (720, 576, SD),
        (720, 480, SD),
        (640, 360, SD),
    ],
)
def test_classify(width, height, expected):
    assert classify(width, height) == expected


def test_classify_with_other_thresholds():
    strict = Thresholds(uhd_width=3800, uhd_height=2100, hd_width=1900, hd_height=1000)
    assert classify(3200, 1340, strict) == HD
    assert classify(1280, 720, strict) == SD
    assert classify(3840, 1600, strict) == UHD


# ---- resolution / stream details ----------------------------------------------------------


@pytest.mark.parametrize(
    "details",
    [
        None,
        "x",
        {},
        {"video": []},
        {"video": "x"},
        {"video": ["x"]},
        {"video": [{"width": 0, "height": 0}]},
        {"video": [{}]},
        {"video": [{"width": "abc", "height": None}]},
    ],
)
def test_missing_stream_details(details):
    assert resolution(details) is None


def test_resolution_uses_the_first_video_stream():
    details = {"video": [{"width": "1920", "height": 800}, {"width": 3840, "height": 2160}]}
    assert resolution(details) == (1920, 800)


def test_count_classes_skips_episodes_without_details():
    episodes = [episode(3840, 1600), episode(1920, 800), NO_DETAILS, {}, "junk", episode(720, 576)]
    assert count_classes(episodes) == {UHD: 1, HD: 1, SD: 1}


# ---- choose ---------------------------------------------------------------------------------


def test_choose_majority():
    assert choose({HD: 3, SD: 1}) == [HD]
    assert choose({UHD: 1, HD: 5}, MAJORITY) == [HD]
    assert choose({UHD: 2, HD: 2, SD: 1}, MAJORITY) == [UHD]  # tie: the higher class
    assert choose({HD: 2, SD: 2}) == [HD]


def test_choose_all_present():
    assert choose({SD: 1, UHD: 4, HD: 0}, ALL) == [UHD, SD]


def test_choose_highest():
    assert choose({HD: 20, SD: 3, UHD: 1}, HIGHEST) == [UHD]
    assert choose({SD: 3}, HIGHEST) == [SD]


def test_choose_nothing_known():
    assert choose({}, MAJORITY) == []
    assert choose({HD: 0}, ALL) == []


# ---- merge_tags -----------------------------------------------------------------------------

OWN = ["4K", "HD", "SD"]


def test_merge_keeps_foreign_tags():
    assert merge_tags(["Anime", "Favorit"], OWN, ["HD"]) == ["Anime", "Favorit", "HD"]


def test_merge_replaces_own_tags():
    assert merge_tags(["SD", "Anime"], OWN, ["HD"]) == ["Anime", "HD"]
    assert merge_tags(["hd ", "Anime"], OWN, ["4K"]) == ["Anime", "4K"]  # case and spaces


def test_merge_no_change_returns_none():
    assert merge_tags(["Anime", "HD"], OWN, ["HD"]) is None
    assert merge_tags(["HD", "Anime"], OWN, ["HD"]) is None  # order does not matter
    assert merge_tags(["4K", "HD"], OWN, ["HD", "4K"]) is None
    assert merge_tags([], OWN, []) is None


def test_merge_case_change_is_written():
    assert merge_tags(["hd"], OWN, ["HD"]) == ["HD"]


def test_merge_removes_all_own_tags_when_nothing_wanted():
    assert merge_tags(["4K", "Anime"], OWN, []) == ["Anime"]


def test_merge_removes_old_names_after_a_rename():
    owned = ["UHD", "HD", "SD", "4K"]  # "4K" was renamed to "UHD"
    assert merge_tags(["4K", "Anime"], owned, ["UHD"]) == ["Anime", "UHD"]


def test_merge_ignores_empty_names_and_duplicates():
    assert merge_tags(["Anime"], ["", "HD"], ["HD", "HD", " "]) == ["Anime", "HD"]


# ---- decide ---------------------------------------------------------------------------------


def test_decide_majority_series():
    episodes = [episode(1920, 1080)] * 8 + [episode(720, 576)] * 2
    decision = decide(["Anime", "SD"], episodes, Rules())
    assert decision.counts == {HD: 8, SD: 2}
    assert decision.classes == [HD]
    assert decision.tags == ["Anime", "HD"]


def test_decide_both_tags_for_mixed_series():
    episodes = [episode(3840, 1600), episode(1920, 800), episode(1920, 800)]
    decision = decide([], episodes, Rules(mode=ALL))
    assert decision.tags == ["4K", "HD"]


def test_decide_highest_for_mixed_series():
    episodes = [episode(3840, 1600), episode(1920, 800), episode(1920, 800)]
    assert decide(["HD"], episodes, Rules(mode=HIGHEST)).tags == ["4K"]


def test_decide_without_stream_details_changes_nothing():
    decision = decide(["SD", "Anime"], [NO_DETAILS, {}], Rules())
    assert decision.classes == []
    assert decision.tags is None


def test_decide_unchanged_show():
    assert decide(["HD"], [episode(1280, 720)], Rules()).tags is None


def test_decide_custom_names():
    rules = Rules(names={UHD: "UHD", HD: "1080", SD: "Alt"}, previous=["4K", "HD", "SD"])
    decision = decide(["HD", "Krimi"], [episode(3840, 2160)], rules)
    assert decision.tags == ["Krimi", "UHD"]


# ---- names setting --------------------------------------------------------------------------


def test_parse_and_format_names():
    assert parse_names(" 4K | HD||SD ") == ["4K", "HD", "SD"]
    assert parse_names("") == []
    assert format_names(["4K", " HD", "4K", ""]) == "4K|HD"
