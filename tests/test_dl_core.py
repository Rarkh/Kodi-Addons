"""DownloadToLocal: paths, settings, index, requests, logger, copier, watch folders, library."""

from __future__ import annotations

import json
import os

import pytest
from dl_fakes import FakeAddon, FakeLibrary, FakeVfs, wrap
from downloadtolocal import copier as copier_mod
from downloadtolocal import inbox, watch
from downloadtolocal.config import format_folders, load_config, parse_folders
from downloadtolocal.copier import Copier, DownloadError, free_space, read_all
from downloadtolocal.library import (
    Item,
    RpcError,
    cached_texture,
    episode_title,
    find_by_file,
    get_art,
    get_playstate,
    items_for,
    make_rpc,
    set_art,
    set_playstate,
    show_folder,
    sources,
    unwrap,
)
from downloadtolocal.logger import DEBUG, WARNING, Log
from downloadtolocal.paths import (
    clock,
    folder_slash,
    human_size,
    is_remote,
    is_sidecar,
    is_video,
    local_target,
    safe,
    split,
)
from downloadtolocal.store import DONE, QUEUED, Entry, Index, read_json, to_entry, write_json
from downloadtolocal.watch import Watcher, file_size, list_videos

# ---- paths ------------------------------------------------------------------------------


def test_remote_and_video_paths():
    assert is_remote("smb://nas/Filme/a.mkv")
    assert not is_remote("stack://smb://nas/a.mkv , smb://nas/b.mkv")
    assert not is_remote("/storage/emulated/0/a.mkv")
    assert is_video("smb://nas/A.MKV") and not is_video("smb://nas/a.nfo")
    assert folder_slash("smb://nas/x") == "smb://nas/x/" == folder_slash("smb://nas/x/")
    assert split("smb://nas/a/b.mkv") == ("smb://nas/a/", "b.mkv")


def test_sidecars_share_the_name_stem():
    assert is_sidecar("Film.mkv", "film.de.srt")
    assert not is_sidecar("Film.mkv", "Film.nfo")
    assert not is_sidecar("Film.mkv", "Other.srt")


def test_local_target_keeps_the_folders_below_the_longest_root():
    roots = ["smb://nas/Media", "smb://nas/Media/Serien/"]
    target = local_target("smb://nas/Media/Serien/Show//S01:E1.mkv", roots, "/dl")
    assert target == os.path.join("/dl", "Serien", "Show", "S01_E1.mkv")
    other = local_target("nfs://box/x/y.mkv", roots, "/dl")
    assert other == os.path.join("/dl", "x", "y.mkv")


def test_safe_names_and_sizes():
    assert safe(' a<b>?. ') == "a_b__"
    assert safe("...") == "_"
    assert human_size(10) == "10 B"
    assert human_size(2048) == "2.0 KB"
    assert human_size(3 * 1024**3) == "3.0 GB"
    assert human_size(5 * 1024**4) == "5.0 TB"
    assert clock(3723.9) == "1:02:03"


# ---- settings ---------------------------------------------------------------------------


def test_watch_folders_are_parsed_and_formatted():
    folders = parse_folders(" smb://nas/a | |smb://nas/a/|nfs://b/c/")
    assert folders == ["smb://nas/a/", "nfs://b/c/"]
    assert format_folders(folders) == "smb://nas/a/|nfs://b/c/"


def test_load_config():
    addon = FakeAddon(watchfolders="smb://nas/a", scan_interval=1, debug=False)
    config = load_config(addon, lambda path: "/translated/" + path[-3:])
    assert config.download_root == "/translated/ds/"
    assert config.watchfolders == ("smb://nas/a/",)
    assert config.scan_interval == 300.0
    assert config.redirect and config.badge and not config.debug


def test_download_root_must_be_on_this_device():
    assert load_config(FakeAddon(download_path=" "), str).download_root == ""
    assert load_config(FakeAddon(download_path="smb://nas/x/"), str).download_root == ""


# ---- index ------------------------------------------------------------------------------


def test_json_helpers(tmp_path, monkeypatch):
    assert read_json(str(tmp_path / "missing.json"), 7) == 7
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    assert read_json(str(tmp_path / "bad.json"), 7) == 7
    write_json(str(tmp_path / "sub" / "a.json"), {"x": "ä"})
    assert read_json(str(tmp_path / "sub" / "a.json"), None) == {"x": "ä"}
    monkeypatch.chdir(tmp_path)
    write_json("plain.json", [1])
    assert read_json("plain.json", None) == [1]


def test_to_entry_skips_broken_items():
    assert to_entry("x") is None
    assert to_entry({"remote": "smb://a"}) is None
    entry = to_entry({"remote": "smb://a", "local": "/a", "unknown": 1})
    assert entry and entry.state == QUEUED


def test_index_round_trip_and_queue_order(tmp_path):
    path = str(tmp_path / "index.json")
    index = Index(path)
    index.put(Entry("smb://b", "/b"))
    index.put(Entry("smb://a", "/a", seq=7))
    index.put(Entry("smb://c", "/c", state=DONE))
    assert [e.remote for e in index.with_state(QUEUED)] == ["smb://b", "smb://a"]
    index.save()
    again = Index(path)
    again.load()
    assert [e.remote for e in again.all()] == ["smb://b", "smb://a", "smb://c"]
    assert getattr(again.get("smb://c"), "state", None) == DONE
    again.drop("smb://c")
    again.drop("smb://none")
    assert again.get("smb://c") is None


def test_index_load_tolerates_other_content(tmp_path):
    path = tmp_path / "index.json"
    path.write_text("[1, 2]", encoding="utf-8")
    index = Index(str(path))
    index.load()
    assert index.all() == []


def test_local_copy_needs_a_finished_existing_file(tmp_path):
    index = Index(str(tmp_path / "i.json"))
    local = tmp_path / "a.mkv"
    index.put(Entry("smb://a", str(local), state=DONE))
    index.put(Entry("smb://q", str(local)))
    assert index.local_copy("smb://a") is None  # file missing
    local.write_bytes(b"x")
    assert getattr(index.local_copy("smb://a"), "remote", None) == "smb://a"
    assert index.local_copy("smb://q") is None
    assert index.local_copy("smb://none") is None


# ---- requests ---------------------------------------------------------------------------


def test_requests_are_taken_in_order_and_removed(tmp_path):
    folder = str(tmp_path / "requests")
    assert inbox.take(folder) == [] and not inbox.waiting(folder)
    inbox.send(folder, {"n": 1})
    inbox.send(folder, {"n": 2})
    (tmp_path / "requests" / "junk.json").write_text("[]", encoding="utf-8")
    (tmp_path / "requests" / "note.txt").write_text("x", encoding="utf-8")
    assert inbox.waiting(folder)
    assert inbox.take(folder) == [{"n": 1}, {"n": 2}]
    assert os.listdir(folder) == ["note.txt"]


def test_request_that_cannot_be_removed_is_still_handed_out(tmp_path, monkeypatch):
    folder = str(tmp_path)
    inbox.send(folder, {"n": 1})

    def refuse(path):
        raise OSError("locked")

    monkeypatch.setattr(inbox.os, "remove", refuse)
    assert inbox.take(folder) == [{"n": 1}]


# ---- logger -----------------------------------------------------------------------------


def test_debug_lines_only_when_switched_on():
    lines: list[tuple[str, int]] = []
    log = Log(lambda message, level: lines.append((message, level)))
    log("hidden", DEBUG)
    log("shown", WARNING)
    log.debug = True
    log("now", DEBUG)
    assert lines == [("[DownloadToLocal] shown", WARNING), ("[DownloadToLocal] now", 1)]


# ---- copier -----------------------------------------------------------------------------

DATA = bytes(range(256)) * 4


def make_copier(vfs: FakeVfs, space: int = 10**12) -> Copier:
    return Copier(vfs, lambda folder: space, chunk=100)


def test_free_space_and_read_all(tmp_path):
    assert free_space(str(tmp_path)) > 0
    vfs = FakeVfs({"smb://a": DATA})
    assert read_all(vfs, "smb://a") == DATA
    assert vfs.opened == ["smb://a"]


def test_copy_complete_file(tmp_path):
    vfs = FakeVfs({"smb://nas/a.mkv": DATA})
    target = tmp_path / "x" / "a.mkv"
    seen: list[tuple[int, int]] = []
    done = make_copier(vfs).copy(
        "smb://nas/a.mkv", str(target), lambda d, t: seen.append((d, t)), lambda: False
    )
    assert done and target.read_bytes() == DATA
    assert seen[-1] == (1024, 1024) and len(seen) == 11
    assert not (tmp_path / "x" / "a.mkv.part").exists()


def test_copy_goes_on_where_it_stopped(tmp_path):
    vfs = FakeVfs({"smb://a": DATA})
    target = tmp_path / "a"
    (tmp_path / "a.part").write_bytes(DATA[:300])
    assert make_copier(vfs).copy("smb://a", str(target), lambda d, t: None, lambda: False)
    assert target.read_bytes() == DATA


def test_copy_starts_again_when_the_part_is_too_long_or_the_size_unknown(tmp_path):
    vfs = FakeVfs({"smb://a": DATA})
    (tmp_path / "a.part").write_bytes(DATA + b"more")
    assert make_copier(vfs).copy("smb://a", str(tmp_path / "a"), lambda d, t: None, lambda: False)
    assert (tmp_path / "a").read_bytes() == DATA
    vfs.sizes["smb://a"] = 0
    (tmp_path / "b.part").write_bytes(b"old")
    assert make_copier(vfs).copy("smb://a", str(tmp_path / "b"), lambda d, t: None, lambda: False)
    assert (tmp_path / "b").read_bytes() == DATA


def test_copy_pauses_on_request(tmp_path):
    vfs = FakeVfs({"smb://a": DATA})
    calls = []

    def stop() -> bool:
        calls.append(1)
        return len(calls) > 2

    assert not make_copier(vfs).copy("smb://a", str(tmp_path / "a"), lambda d, t: None, stop)
    assert (tmp_path / "a.part").read_bytes() == DATA[:200]
    assert not (tmp_path / "a").exists()


def test_copy_errors(tmp_path):
    vfs = FakeVfs({"smb://a": DATA})
    with pytest.raises(DownloadError) as missing:
        make_copier(vfs).copy("smb://none", str(tmp_path / "n"), lambda d, t: None, lambda: False)
    assert missing.value.retry
    with pytest.raises(DownloadError, match="free space") as full:
        make_copier(vfs, space=copier_mod.RESERVE).copy(
            "smb://a", str(tmp_path / "a"), lambda d, t: None, lambda: False
        )
    assert not full.value.retry
    vfs.cut["smb://a"] = 500
    with pytest.raises(DownloadError, match="incomplete") as cut:
        make_copier(vfs).copy("smb://a", str(tmp_path / "a"), lambda d, t: None, lambda: False)
    assert cut.value.retry
    assert (tmp_path / "a.part").stat().st_size == 500


# ---- watch folders ----------------------------------------------------------------------

ROOT = "smb://nas/Serien/"


def test_list_videos_walks_sub_folders(monkeypatch):
    vfs = FakeVfs({ROOT + "a.mkv": b"1", ROOT + "a.nfo": b"1", ROOT + "S1/b.mp4": b"1"})
    assert list_videos(vfs, ROOT) == [ROOT + "a.mkv", ROOT + "S1/b.mp4"]
    monkeypatch.setattr(watch, "MAX_DEPTH", 0)
    assert list_videos(vfs, ROOT) == [ROOT + "a.mkv"]


def test_file_size():
    vfs = FakeVfs({ROOT + "a.mkv": b"123"})
    size = file_size(vfs)
    assert size(ROOT + "a.mkv") == 3
    assert size(ROOT + "none.mkv") == -1


def test_new_files_are_reported_once_their_size_is_stable(tmp_path):
    vfs = FakeVfs({ROOT + "old.mkv": b"1"})
    watcher = Watcher(vfs, str(tmp_path / "watch.json"))
    assert watcher.scan([ROOT[:-1]]) == []  # first look: only noted
    vfs.files[ROOT + "S1/new.mkv"] = b"12"
    vfs.files[ROOT + "S1/empty.mkv"] = b""
    assert watcher.scan([ROOT]) == []
    vfs.files[ROOT + "S1/new.mkv"] = b"123"  # still growing
    assert watcher.scan([ROOT]) == []
    assert watcher.scan([ROOT]) == [ROOT + "S1/new.mkv"]
    assert watcher.pending == {ROOT + "S1/empty.mkv": 0}
    assert watcher.scan([ROOT]) == []  # known now
    watcher.save()
    again = Watcher(vfs, str(tmp_path / "watch.json"))
    again.load()
    assert again.known == watcher.known and again.pending == watcher.pending


def test_unreachable_and_removed_folders(tmp_path):
    vfs = FakeVfs({ROOT + "a.mkv": b"1", "smb://nas/Filme/b.mkv": b"1"})
    watcher = Watcher(vfs, str(tmp_path / "watch.json"), size=lambda path: 5)
    watcher.scan([ROOT, "smb://nas/Filme/"])
    vfs.files[ROOT + "new.mkv"] = b"1"
    vfs.down = True
    assert watcher.scan([ROOT]) == []  # nothing seen, nothing forgotten
    assert list(watcher.known) == [ROOT]
    vfs.down = False
    watcher.scan([ROOT])
    del vfs.files[ROOT + "a.mkv"]
    watcher.pending["smb://elsewhere/x.mkv"] = 1
    assert watcher.scan([ROOT]) == [ROOT + "new.mkv"]
    assert watcher.known[ROOT] == [ROOT + "new.mkv"]
    assert watcher.pending == {}


def test_watcher_load_tolerates_other_content(tmp_path):
    path = tmp_path / "watch.json"
    path.write_text("[]", encoding="utf-8")
    watcher = Watcher(FakeVfs(), str(path))
    watcher.load()
    assert watcher.known == {} and watcher.pending == {}
    watcher.remember(ROOT[:-1], [ROOT + "a.mkv"])
    watcher.remember(ROOT, [ROOT + "b.mkv"])
    assert watcher.known == {ROOT: [ROOT + "a.mkv", ROOT + "b.mkv"]}
    assert not watcher.reachable(ROOT)


# ---- library ----------------------------------------------------------------------------


def test_make_rpc():
    def execute(text: str) -> str:
        method = json.loads(text)["method"]
        return {
            "bad": "no json",
            "error": json.dumps({"error": {"message": "nope"}}),
            "plain": json.dumps({"error": "plain"}),
            "empty": json.dumps({"result": None}),
        }.get(method, json.dumps({"result": {"ok": 1}}))

    rpc = make_rpc(execute)
    assert rpc("x", {}) == {"ok": 1}
    assert rpc("empty", {}) == {}
    for method, text in (("bad", "invalid"), ("error", "nope"), ("plain", "plain")):
        with pytest.raises(RpcError, match=text):
            rpc(method, {})


def make_library() -> FakeLibrary:
    lib = FakeLibrary()
    lib.add_movie(1, "smb://nas/Filme/A.mkv", "A", poster="http://img/a.jpg")
    lib.add_episode(10, "smb://nas/Serien/S/S1/e1.mkv", tvshowid=5, season=1, thumb="t1")
    lib.add_episode(11, "smb://nas/Serien/S/S2/e2.mkv", tvshowid=5, season=2)
    lib.seasons[20] = {"seasonid": 20, "tvshowid": 5, "season": 2}
    lib.tvshows[5] = {"file": "smb://nas/Serien/S/"}
    return lib


def test_items_for_every_kind():
    lib = make_library()
    assert items_for(lib, "movie", 1) == [Item("smb://nas/Filme/A.mkv", "movie", 1, "A")]
    assert items_for(lib, "episode", 10)[0].title == "Show S01E10 Ep10"
    assert [i.dbid for i in items_for(lib, "tvshow", 5)] == [10, 11]
    assert [i.dbid for i in items_for(lib, "season", 20)] == [11]
    assert items_for(lib, "tvshow", 99) == []
    assert items_for(lib, "artist", 1) == []
    assert episode_title({}) == "S00E00"


def test_find_by_file():
    lib = make_library()
    lib.add_movie(2, "smb://nas/Filme/B.mkv")
    lib.movies[2]["file"] = "smb://nas/Filme/A.mkv"  # a filter hit with another file name
    assert find_by_file(lib, "smb://nas/Filme/A.mkv") == Item(
        "smb://nas/Filme/A.mkv", "movie", 1, "A"
    )
    found = find_by_file(lib, "smb://nas/Serien/S/S2/e2.mkv")
    assert found and (found.dbtype, found.dbid) == ("episode", 11)
    assert find_by_file(lib, "smb://nas/none.mkv") is None


def test_find_by_file_ignores_wrong_hits():
    lib = FakeLibrary()
    lib.VideoLibrary_GetMovies = lambda params: {"movies": [{"file": "x", "movieid": 1}]}
    lib.VideoLibrary_GetEpisodes = lambda params: {"episodes": [{"file": "y", "episodeid": 1}]}
    assert find_by_file(lib, "smb://nas/a.mkv") is None


def test_show_folder_of_show_and_season():
    lib = make_library()
    assert show_folder(lib, "tvshow", 5) == "smb://nas/Serien/S/"
    assert show_folder(lib, "season", 20) == "smb://nas/Serien/S/"


def test_art_and_play_state():
    lib = make_library()
    assert unwrap(wrap("http://img/a b.jpg")) == "http://img/a b.jpg"
    assert unwrap("/plain.jpg") == "/plain.jpg"
    assert get_art(lib, "movie", 1) == {"poster": "http://img/a.jpg"}
    set_art(lib, "movie", 1, {"poster": None, "fanart": "f"})
    assert lib.movies[1]["art"] == {"fanart": "f"}
    lib.episodes[11]["art"] = None
    assert get_art(lib, "episode", 11) == {}
    set_playstate(lib, "episode", 10, 2, 30.0, 100.0)
    assert get_playstate(lib, "episode", 10) == (2, 30.0)
    lib.episodes[10]["resume"] = None
    assert get_playstate(lib, "episode", 10) == (2, 0.0)


def test_sources_and_cached_textures():
    lib = FakeLibrary()
    lib.sources = [
        {"file": "smb://nas/Filme/"},
        {"file": "multipath://smb%3a%2f%2fnas%2fA%2f/nfs%3a%2f%2fb%2fB%2f/"},
        {"file": ""},
    ]
    assert sources(lib) == ["smb://nas/Filme/", "smb://nas/A/", "nfs://b/B/"]
    lib.textures = {"http://img/a.jpg": "a/abc.jpg", "http://img/b.jpg": ""}
    assert cached_texture(lib, "http://img/a.jpg") == "special://thumbnails/a/abc.jpg"
    assert cached_texture(lib, "http://img/b.jpg") is None
    assert cached_texture(lib, "http://img/c.jpg") is None
