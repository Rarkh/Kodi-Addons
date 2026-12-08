"""DownloadToLocal: the worker (requests, downloads, badges, watch folders, reconcile)."""

from __future__ import annotations

from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

from dl_fakes import Clock, FakeLibrary, FakeUi, FakeVfs, png_bytes, tr
from downloadtolocal import inbox
from downloadtolocal.config import Config
from downloadtolocal.copier import Copier
from downloadtolocal.library import Item
from downloadtolocal.logger import WARNING, Log
from downloadtolocal.store import DONE, FAILED, QUEUED, Entry, Index, read_json
from downloadtolocal.watch import Watcher
from downloadtolocal.worker import (
    MSG_DOWNLOADED,
    MSG_FAILED,
    MSG_NEW_FILES,
    RECONCILE_S,
    RETRY_S,
    SETTLE_S,
    STATUS_FILE,
    Worker,
    WorkerEnv,
    to_item,
)

PROFILE_URL = "special://profile/addon_data/service.downloadtolocal/"
MOVIE = "smb://nas/Filme/A/A.mkv"
POSTER = "http://img/a.png"
SHOW = "smb://nas/Serien/S/"
VIDEO = b"video-data" * 30


class Rig:
    def __init__(self, tmp_path: Path, **settings: Any) -> None:
        self.tmp = tmp_path
        self.vfs = FakeVfs(
            {
                MOVIE: VIDEO,
                "smb://nas/Filme/A/A.de.srt": b"1\n00:00 --> 00:01\nHallo\n",
                "smb://nas/Filme/A/A.nfo": b"<movie/>",
                POSTER: png_bytes(),
            }
        )
        self.lib = FakeLibrary()
        self.lib.add_movie(1, MOVIE, "A", poster=POSTER, fanart="http://img/f.jpg")
        self.lib.sources = [{"file": "smb://nas/Filme/"}, {"file": "smb://nas/Serien/"}]
        self.ui = FakeUi()
        self.clock = Clock()
        self.lines: list[tuple[str, int]] = []
        self.profile = tmp_path / "profile"
        self.root = tmp_path / "dl"
        self.index = Index(str(self.profile / "index.json"))
        self.watcher = Watcher(self.vfs, str(self.profile / "watch.json"))
        env = WorkerEnv(
            index=self.index,
            watcher=self.watcher,
            copier=Copier(self.vfs, lambda folder: 10**12, chunk=64),
            rpc=self.lib,
            vfs=self.vfs,
            ui=self.ui,
            tr=tr,
            log=Log(lambda message, level: self.lines.append((message, level)), True),
            mono=self.clock,
            profile=str(self.profile),
            profile_url=PROFILE_URL,
        )
        self.worker = Worker(env, self.config(**settings))

    def config(self, **settings: Any) -> Config:
        base = Config(
            download_root=str(self.root),
            watchfolders=(),
            scan_interval=900.0,
            redirect=True,
            badge=True,
            pause_while_playing=True,
            show_progress=True,
            debug=True,
        )
        return replace(base, **settings)

    def request(self, **payload: Any) -> None:
        inbox.send(self.worker.inbox, payload)

    def download_movie(self) -> Entry:
        self.request(action="download", items=[asdict(Item(MOVIE, "movie", 1, "A"))])
        assert self.worker.work_once()
        entry = self.index.get(MOVIE)
        assert entry
        return entry

    def warnings(self) -> list[str]:
        return [message for message, level in self.lines if level == WARNING]

    def local(self, *parts: str) -> Path:
        return self.root.joinpath(*parts)


def test_download_copies_the_file_and_subtitles_and_sets_a_badge(tmp_path):
    rig = Rig(tmp_path)
    entry = rig.download_movie()
    local = rig.local("Filme", "A", "A.mkv")
    assert entry.state == DONE and entry.local == str(local) and entry.size == len(VIDEO)
    assert local.read_bytes() == VIDEO
    assert entry.sidecars == [str(rig.local("Filme", "A", "A.de.srt"))]
    assert not rig.local("Filme", "A", "A.nfo").exists()
    poster = rig.lib.movies[1]["art"]["poster"]
    assert poster == entry.art_badge and poster.startswith(PROFILE_URL + "badges/movie-1-")
    assert (entry.art_key, entry.art_orig) == ("poster", POSTER)
    assert (rig.profile / "badges" / poster.rsplit("/", 1)[1]).is_file()
    assert rig.ui.kinds()[:2] == ["start", "progress"]
    assert rig.ui.events[-2:] == [("finish",), ("notify", tr(MSG_DOWNLOADED, "A"))]
    assert rig.ui.events[0] == ("start", "A", True)
    saved = Index(str(rig.profile / "index.json"))
    saved.load()
    assert getattr(saved.get(MOVIE), "state", None) == DONE
    assert not rig.worker.work_once()  # nothing left to do
    status = read_json(str(rig.profile / STATUS_FILE), {})
    assert status == {"current": "", "percent": 0, "paused": False, "waiting_for_network": False}


def test_badge_is_made_from_kodis_cached_texture(tmp_path):
    rig = Rig(tmp_path)
    rig.lib.textures[POSTER] = "a/abc.png"
    rig.vfs.files["special://thumbnails/a/abc.png"] = png_bytes(10, 15)
    rig.download_movie()
    assert "special://thumbnails/a/abc.png" in rig.vfs.opened
    assert POSTER not in rig.vfs.opened


def test_remove_deletes_files_restores_artwork_and_empty_folders(tmp_path):
    rig = Rig(tmp_path)
    entry = rig.download_movie()
    badge_file = rig.profile / "badges" / entry.art_badge.rsplit("/", 1)[1]
    rig.request(action="remove", items=[{"remote": MOVIE}, {"remote": "smb://nas/none.mkv"}])
    assert not rig.worker.work_once()
    assert rig.index.get(MOVIE) is None
    assert rig.lib.movies[1]["art"]["poster"] == POSTER
    assert not badge_file.exists()
    assert not rig.local("Filme").exists() and rig.root.is_dir()


def test_remove_keeps_folders_that_hold_other_files(tmp_path):
    rig = Rig(tmp_path)
    rig.download_movie()
    other = rig.local("Filme", "A", "mine.txt")
    other.write_text("x", encoding="utf-8")
    rig.request(action="remove", items=[{"remote": MOVIE}])
    rig.worker.work_once()
    assert other.is_file() and not rig.local("Filme", "A", "A.mkv").exists()


def test_what_is_queued_and_what_not(tmp_path):
    rig = Rig(tmp_path)
    worker = rig.worker
    roots = ["smb://nas/Filme/"]
    assert not worker.enqueue(Item("/storage/a.mkv"), roots)
    assert worker.enqueue(Item(MOVIE), roots)
    assert not worker.enqueue(Item(MOVIE), roots)  # already queued
    entry = rig.index.get(MOVIE)
    assert entry and entry.title == "A.mkv"
    entry.state = FAILED
    worker.retry_at = 5000.0
    assert worker.enqueue(Item(MOVIE, title="Again"), roots)
    assert getattr(rig.index.get(MOVIE), "title", None) == "Again" and worker.retry_at == 0.0
    worker.config = rig.config(download_root="")
    assert not worker.enqueue(Item("smb://nas/Filme/B.mkv"), roots)


def test_to_item():
    assert to_item("x") is None
    assert to_item({"remote": 5}) is None
    assert to_item({"remote": "smb://a", "dbid": None}) == Item("smb://a")
    assert to_item({"remote": "smb://a", "dbtype": "movie", "dbid": "3", "title": "T"}) == Item(
        "smb://a", "movie", 3, "T"
    )


def test_a_failed_download_is_reported(tmp_path):
    rig = Rig(tmp_path)
    rig.worker.env.copier = Copier(rig.vfs, lambda folder: 0)
    entry = rig.download_movie()
    assert entry.state == FAILED and "free space" in entry.error
    assert rig.ui.events[-1] == ("notify", tr(MSG_FAILED, "A", entry.error))
    assert rig.warnings()


def test_an_unreachable_share_is_tried_again_later(tmp_path):
    rig = Rig(tmp_path)
    rig.vfs.down = True
    entry = rig.download_movie()
    assert entry.state == QUEUED and rig.worker.retry_at == rig.clock.now + RETRY_S
    assert not rig.worker.work_once()  # waits
    assert read_json(str(rig.profile / STATUS_FILE), {})["waiting_for_network"]
    rig.vfs.down = False
    rig.clock.now += RETRY_S
    assert rig.worker.work_once()
    assert getattr(rig.index.get(MOVIE), "state", None) == DONE


def test_interruptions(tmp_path):
    rig = Rig(tmp_path)
    worker = rig.worker
    assert not worker.interrupted()
    rig.request(action="scan")
    assert not worker.interrupted()  # looks for requests only every PEEK_S
    rig.clock.now += 5
    assert worker.interrupted()
    worker.paused = True
    assert worker.interrupted() and worker.next_download(rig.clock.now) is None
    worker.paused = False
    worker.stop.set()
    assert worker.interrupted()


class PausingUi(FakeUi):
    """Pauses the worker at the first progress (a video starts playing from the share)."""

    def __init__(self) -> None:
        super().__init__()
        self.worker: Worker | None = None

    def progress(self, percent: int, text: str) -> None:
        super().progress(percent, text)
        if self.worker and percent < 100:
            self.worker.paused = True


def test_a_paused_download_goes_on_where_it_stopped(tmp_path):
    rig = Rig(tmp_path)
    ui = PausingUi()
    ui.worker = rig.worker
    rig.worker.env.ui = ui
    entry = rig.download_movie()
    assert entry.state == QUEUED
    assert rig.local("Filme", "A", "A.mkv.part").stat().st_size == 64
    assert not rig.worker.work_once()  # paused
    ui.worker = None
    rig.worker.paused = False
    assert rig.worker.work_once()
    assert rig.local("Filme", "A", "A.mkv").read_bytes() == VIDEO


def test_progress_and_status(tmp_path):
    rig = Rig(tmp_path)
    worker = rig.worker
    worker.progress(1, 2)  # no download running: ignored
    assert rig.ui.events == []
    worker.current = Entry(MOVIE, "/x", "A")
    worker.progress(5, 0)
    worker.progress(6, 0)  # same percentage: no update
    assert rig.ui.events == [("progress", 0, "A  5 B / 0 B")]
    assert read_json(str(rig.profile / STATUS_FILE), {})["current"] == "A"
    worker.env.profile = str(tmp_path / "file")
    (tmp_path / "file").write_text("x", encoding="utf-8")
    worker.current = None
    worker.write_status()  # cannot be written: no error


def test_subtitle_that_cannot_be_copied_is_skipped(tmp_path):
    rig = Rig(tmp_path)
    rig.vfs.cut["smb://nas/Filme/A/A.de.srt"] = 3
    entry = rig.download_movie()
    assert entry.state == DONE and entry.sidecars == []
    assert any("Subtitle" in line for line in rig.warnings())


def test_fetch_scan_reconcile_and_unknown_requests(tmp_path):
    rig = Rig(tmp_path)
    rig.vfs.files[SHOW + "S1/e1.mkv"] = b"e1"
    rig.vfs.files[SHOW + "S1/e2.mkv"] = b"e2"
    worker = rig.worker
    worker.reconcile_due = False
    worker.next_reconcile = rig.clock.now + 100
    worker.next_scan = 99999.0
    rig.request(action="fetch", folder=SHOW[:-1])
    rig.request(action="fetch", folder="")
    rig.request(action="fetch", folder="smb://other/x/")
    rig.request(action="scan")
    rig.request(action="reconcile")
    rig.request(action="dance")
    worker.paused = True
    worker.work_once()
    queued = [e.remote for e in rig.index.with_state(QUEUED)]
    assert queued == [SHOW + "S1/e1.mkv", SHOW + "S1/e2.mkv"]
    first = rig.index.get(SHOW + "S1/e1.mkv")
    assert first and first.local == str(rig.local("Serien", "S", "S1", "e1.mkv"))
    assert rig.watcher.known[SHOW] == [SHOW + "S1/e1.mkv", SHOW + "S1/e2.mkv"]
    assert worker.next_scan == 0.0 and worker.next_reconcile == rig.clock.now + RECONCILE_S
    assert any("not reachable" in line for line in rig.warnings())


def test_new_files_in_watch_folders_are_downloaded(tmp_path):
    rig = Rig(tmp_path, watchfolders=(SHOW,))
    rig.vfs.files[SHOW + "e1.mkv"] = b"old"
    worker = rig.worker
    assert not worker.work_once()  # first look: e1 is only noted
    assert worker.next_scan == rig.clock.now + 900.0
    rig.vfs.files[SHOW + "e2.mkv"] = b"new episode"
    rig.clock.now += 900.0
    assert not worker.work_once()  # e2 may still be copied to the share
    assert worker.next_scan == rig.clock.now + SETTLE_S
    rig.clock.now += SETTLE_S
    assert worker.work_once()
    entry = rig.index.get(SHOW + "e2.mkv")
    assert entry and entry.state == DONE and entry.dbid == 0
    assert ("notify", tr(MSG_NEW_FILES, 1)) in rig.ui.events
    assert rig.index.get(SHOW + "e1.mkv") is None


def test_watch_folders_wait_for_a_download_folder(tmp_path):
    rig = Rig(tmp_path, watchfolders=(SHOW,), download_root="")
    rig.vfs.files[SHOW + "e1.mkv"] = b"old"
    assert not rig.worker.work_once()
    assert rig.watcher.known == {}


def test_reconcile_forgets_deleted_copies_and_badges_new_library_items(tmp_path):
    rig = Rig(tmp_path)
    gone = Entry("smb://nas/x.mkv", str(tmp_path / "gone.mkv"), "X", "movie", 1, DONE)
    gone.art_badge, gone.art_key, gone.art_orig = PROFILE_URL + "badges/x.png", "poster", POSTER
    rig.lib.movies[1]["art"]["poster"] = gone.art_badge
    found = tmp_path / "A.mkv"
    found.write_bytes(VIDEO)
    rig.index.put(gone)
    rig.index.put(Entry(MOVIE, str(found), "A.mkv", state=DONE))
    rig.worker.reconcile()
    assert rig.index.get("smb://nas/x.mkv") is None
    entry = rig.index.get(MOVIE)
    assert entry and (entry.dbtype, entry.dbid, entry.title) == ("movie", 1, "A")
    assert rig.lib.movies[1]["art"]["poster"] == entry.art_badge != ""


def test_switching_the_badge_off_restores_the_artwork(tmp_path):
    rig = Rig(tmp_path)
    entry = rig.download_movie()
    rig.worker.config = rig.config(badge=False)
    rig.worker.reconcile()
    assert rig.lib.movies[1]["art"]["poster"] == POSTER and entry.art_badge == ""
    rig.worker.add_badge(entry)  # switched off: nothing happens
    assert rig.lib.movies[1]["art"]["poster"] == POSTER


def test_badge_is_set_again_after_a_library_refresh(tmp_path):
    rig = Rig(tmp_path)
    entry = rig.download_movie()
    first = entry.art_badge
    rig.worker.add_badge(entry)  # still there: nothing to do
    assert entry.art_badge == first
    rig.lib.movies[1]["art"]["poster"] = POSTER  # a refresh brought the same poster back
    rig.worker.add_badge(entry)
    assert entry.art_badge == first and rig.lib.movies[1]["art"]["poster"] == first
    rig.vfs.files["http://img/new.png"] = png_bytes(8, 12)
    rig.lib.movies[1]["art"]["poster"] = "http://img/new.png"  # a new poster
    rig.worker.add_badge(entry)
    assert entry.art_badge != first and entry.art_orig == "http://img/new.png"
    assert not (rig.profile / "badges" / first.rsplit("/", 1)[1]).exists()


def test_badge_problems_are_logged(tmp_path):
    rig = Rig(tmp_path)
    worker = rig.worker
    no_poster = Entry(MOVIE, "/x", "A", "movie", 1, DONE)
    del rig.lib.movies[1]["art"]["poster"]
    worker.add_badge(no_poster)
    assert no_poster.art_badge == ""
    rig.lib.movies[1]["art"]["poster"] = "http://img/broken.jpg"
    rig.vfs.files["http://img/broken.jpg"] = b"not an image"
    worker.add_badge(no_poster)
    rig.lib.fail.add("VideoLibrary.GetMovieDetails")
    worker.add_badge(no_poster)
    assert len(rig.warnings()) == 2 and no_poster.art_badge == ""
    worker.add_badge(Entry("smb://nas/b.mkv", "/b", "B"))  # not in the library
    worker.add_badge(Entry("smb://nas/b.mkv", "/b", "B", "tvshow", 3))  # no artwork kind


def test_restore_art_cases(tmp_path):
    rig = Rig(tmp_path)
    worker = rig.worker
    plain = Entry(MOVIE, "/x", "A", "movie", 1)
    worker.restore_art(plain)  # no badge: nothing to do
    assert rig.lib.calls == []
    loose = Entry("smb://nas/b.mkv", "/b", "B", art_badge=PROFILE_URL + "badges/b.png")
    (rig.profile / "badges").mkdir(parents=True)
    (rig.profile / "badges" / "b.png").write_bytes(b"x")
    worker.restore_art(loose)  # not in the library: only the image goes
    assert not (rig.profile / "badges" / "b.png").exists() and loose.art_badge == ""
    changed = Entry(MOVIE, "/x", "A", "movie", 1, art_key="poster", art_badge="special://old.png")
    worker.restore_art(changed)  # the user chose another poster: kept
    assert rig.lib.movies[1]["art"]["poster"] == POSTER
    rig.lib.fail.add("VideoLibrary.GetMovieDetails")
    changed.art_badge = "special://old.png"
    worker.restore_art(changed)
    assert any("not restored" in line for line in rig.warnings())


def test_library_errors_are_logged(tmp_path):
    rig = Rig(tmp_path)
    rig.lib.fail.update({"Files.GetSources", "VideoLibrary.GetMovies"})
    assert rig.worker.roots() == []
    entry = Entry(MOVIE, "/x", "A.mkv")
    rig.worker.find_in_library(entry)
    assert entry.dbid == 0
    assert len(rig.warnings()) == 2


def test_prune_needs_a_download_folder(tmp_path):
    rig = Rig(tmp_path, download_root="")
    folder = tmp_path / "keep"
    folder.mkdir()
    rig.worker.prune(str(folder))
    assert folder.is_dir()


def test_loop_survives_errors_and_stops(tmp_path):
    rig = Rig(tmp_path)
    worker = rig.worker
    calls: list[int] = []

    def work_once() -> bool:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        if len(calls) == 2:
            return True
        worker.stop.set()
        worker.wake.set()
        return False

    worker.work_once = work_once  # type: ignore[method-assign]
    worker.wake.set()
    worker.loop()
    assert len(calls) == 3
    assert any("boom" in line for line in rig.warnings())
