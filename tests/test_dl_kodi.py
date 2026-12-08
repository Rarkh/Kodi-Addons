"""DownloadToLocal: playback redirection, the service, dialogs, context menu, menu, entry points."""

from __future__ import annotations

import os
import runpy
import sys
from pathlib import Path
from typing import Any

import pytest
import xbmc
from dl_fakes import Clock, FakeAddon, FakeLibrary, FakeUi, FakeVfs
from downloadtolocal import client, context, menu, runtime, ui
from downloadtolocal.copier import Copier
from downloadtolocal.logger import WARNING, Log
from downloadtolocal.player import IGNORE_START_S, PlayerMonitor, Redirector
from downloadtolocal.runtime import Env, Service, ServiceMonitor
from downloadtolocal.store import DONE, FAILED, QUEUED, Entry, Index, write_json

ADDONS = Path(__file__).resolve().parent.parent / "addons"
MOVIE = "smb://nas/Filme/A.mkv"

# ---- playback redirection ---------------------------------------------------------------


class Play:
    def __init__(self, tmp_path: Path, dbid: int = 1) -> None:
        self.local = tmp_path / "A.mkv"
        self.local.write_bytes(b"x")
        self.index = Index(str(tmp_path / "index.json"))
        self.index.put(Entry(MOVIE, str(self.local), "A", "movie" if dbid else "", dbid, DONE))
        self.lib = FakeLibrary()
        self.lib.add_movie(1, MOVIE, "A")
        self.played: list[tuple[str, str]] = []
        self.seeks: list[float] = []
        self.focus = MOVIE
        self.answer: bool | None = True
        self.asked: list[float] = []
        self.lines: list[tuple[str, int]] = []
        self.redirector = Redirector(
            self.index,
            self.lib,
            lambda path, title: self.played.append((path, title)),
            self.seeks.append,
            lambda: self.focus,
            self.ask,
            Log(lambda message, level: self.lines.append((message, level))),
        )

    def ask(self, position: float) -> bool | None:
        self.asked.append(position)
        return self.answer

    def state(self) -> tuple[int, float]:
        movie = self.lib.movies[1]
        return movie["playcount"], movie["resume"]["position"]


def test_network_file_with_a_copy_is_played_locally(tmp_path):
    play = Play(tmp_path)
    red = play.redirector
    red.av_started(MOVIE, 30.0, 100.0)
    assert play.played == [(str(play.local), "A")]
    red.stopped()  # the network file stops for the local copy: not counted
    red.av_started(str(play.local), 0.0, 5000.0)
    red.av_started(str(play.local), 31.0, 5000.0)  # a second notice: no second seek
    assert play.seeks == [30.0]
    red.tick(4600.0, 0.0)
    red.stopped()
    assert play.state() == (1, 0.0) and red.session is None


def test_resume_point_of_a_local_playback(tmp_path):
    play = Play(tmp_path)
    red = play.redirector
    red.av_started(MOVIE, 0.0, 100.0)
    red.av_started(str(play.local), 0.0, 5000.0)
    assert play.seeks == []
    red.tick(600.0, 5000.0)
    red.stopped()
    assert play.state() == (0, 600.0)
    red.av_started(MOVIE, 0.0, 100.0)
    red.av_started(str(play.local), 0.0, 5000.0)
    red.tick(IGNORE_START_S - 1, 5000.0)
    red.stopped()
    assert play.state() == (0, 0.0)
    red.av_started(MOVIE, 0.0, 100.0)
    red.av_started(str(play.local), 0.0, 0.0)
    red.ended()
    assert play.state() == (1, 0.0)


def test_next_file_without_stop_saves_the_previous_one(tmp_path):
    play = Play(tmp_path)
    red = play.redirector
    red.av_started(MOVIE, 0.0, 100.0)
    red.av_started(str(play.local), 0.0, 5000.0)
    red.tick(900.0, 5000.0)
    red.av_started("smb://nas/other.mkv", 0.0, 100.0)
    assert play.state() == (0, 900.0) and red.session is None
    red.tick(1.0, 1.0)  # nothing playing locally: ignored
    red.ended()


def test_no_redirection_when_switched_off_or_without_copy(tmp_path):
    play = Play(tmp_path)
    red = play.redirector
    red.av_started("smb://nas/none.mkv", 0.0, 1.0)
    red.enabled = False
    red.av_started(MOVIE, 0.0, 1.0)
    red.failed()
    assert play.played == []


def test_a_local_copy_played_directly_keeps_the_watch_state(tmp_path):
    play = Play(tmp_path)
    red = play.redirector
    red.enabled = False  # also without redirection
    red.av_started(str(play.local), 600.0, 5000.0)
    assert play.played == []
    red.tick(900.0, 5000.0)
    red.stopped()
    assert play.state() == (0, 900.0)
    red.av_started("", 0.0, 0.0)
    assert red.session is None


def test_index_finds_a_copy_by_its_local_path(tmp_path):
    play = Play(tmp_path)
    found = play.index.by_local(str(tmp_path / "x" / ".." / "A.mkv"))
    assert found and found.remote == MOVIE
    assert play.index.by_local(str(tmp_path / "B.mkv")) is None


def test_debug_log_says_why_there_is_no_redirection(tmp_path):
    play = Play(tmp_path)
    red = play.redirector
    red.log.debug = True
    red.av_started("smb://nas/none.mkv", 0.0, 1.0)
    red.av_started("smb://user@nas/Filme/A.mkv", 0.0, 1.0)  # the same file, named otherwise
    play.local.unlink()
    red.av_started(MOVIE, 0.0, 1.0)
    texts = [message for message, _ in play.lines]
    assert "No local copy of smb://nas/none.mkv" in texts[0]
    assert "same name: " + MOVIE in texts[1]
    assert "not usable" in texts[2] and play.played == []


def test_unreachable_share_plays_the_local_copy(tmp_path):
    play = Play(tmp_path)
    red = play.redirector
    play.lib.movies[1]["resume"] = {"position": 600.0, "total": 5000.0}
    red.failed()
    assert play.asked == [600.0] and play.played == [(str(play.local), "A")]
    red.failed()  # the copy has not started yet: no second attempt
    assert len(play.played) == 1
    red.av_started(str(play.local), 0.0, 5000.0)
    assert play.seeks == [600.0]
    red.stopped()
    play.answer = False
    red.failed()
    red.av_started(str(play.local), 0.0, 5000.0)
    assert play.seeks == [600.0]  # from the start
    red.stopped()
    play.lib.movies[1]["resume"] = {"position": 600.0, "total": 5000.0}
    play.answer = None
    red.failed()
    assert len(play.played) == 2
    play.focus = "smb://nas/none.mkv"
    red.failed()
    assert len(play.played) == 2


def test_unreachable_share_without_library_item_or_resume_point(tmp_path):
    play = Play(tmp_path, dbid=0)
    play.redirector.failed()
    assert play.asked == [] and len(play.played) == 1
    play.redirector.av_started(str(play.local), 0.0, 10.0)
    play.redirector.stopped()  # not in the library: nothing to save
    (tmp_path / "b").mkdir()
    other = Play(tmp_path / "b")
    other.lib.fail.add("VideoLibrary.GetMovieDetails")
    other.redirector.failed()
    assert other.asked == [] and len(other.played) == 1
    other.redirector.av_started(str(other.local), 0.0, 10.0)
    other.redirector.stopped()
    assert [m for m, level in other.lines if level == WARNING]


class StubPlayer(PlayerMonitor):
    def __init__(self, playing: str = "", video: bool = True) -> None:
        super().__init__()
        self.file, self.video = playing, video

    def getPlayingFile(self) -> str:  # noqa: N802
        if not self.file:
            raise RuntimeError("nothing plays")
        return self.file

    def getTime(self) -> float:  # noqa: N802
        return 12.0

    def getTotalTime(self) -> float:  # noqa: N802
        return 100.0

    def isPlayingVideo(self) -> bool:  # noqa: N802
        return self.video


class SwitchingPlayer(StubPlayer):
    def __init__(self, stops_after: int) -> None:
        super().__init__("smb://nas/a.mkv")
        self.stops_after = stops_after
        self.calls: list[Any] = []

    def stop(self) -> None:
        self.calls.append("stop")

    def isPlaying(self) -> bool:  # noqa: N802
        self.stops_after -= 1
        return self.stops_after >= 0

    def play(
        self, item: Any = "", listitem: Any = None, windowed: bool = False, startpos: int = -1
    ) -> None:
        self.calls.append(("play", item))


@pytest.mark.parametrize(
    ("stops_after", "abort_at", "waits", "played"),
    [
        (2, None, [0.1, 0.1, 0.5], True),  # stopped after two looks, then the decoder pause
        (1000, None, [0.1] * 50 + [0.5], True),  # does not stop: played after the longest wait
        (2, 1, [0.1, 0.1], False),  # Kodi shuts down while waiting for the stop
        (0, 0, [0.5], False),  # Kodi shuts down during the decoder pause
    ],
)
def test_switch_stops_and_waits_before_playing(stops_after, abort_at, waits, played):
    player = SwitchingPlayer(stops_after)
    seen: list[float] = []

    def wait(seconds: float) -> bool:
        seen.append(seconds)
        return len(seen) - 1 == abort_at

    player.switch_to("/local/a.mkv", "A", wait)
    assert player.calls[0] == "stop" and seen == waits
    assert (("play", "/local/a.mkv") in player.calls) == played


class RecordingRedirector:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []
        self.log = lambda message, level=1: self.calls.append(("log", level))

    def __getattr__(self, name: str):
        return lambda *args: self.calls.append((name, *args))


def test_player_monitor_hands_callbacks_on():
    player = StubPlayer("smb://nas/a.mkv")
    player.onAVStarted()  # no redirector yet: ignored
    red = RecordingRedirector()
    player.redirector = red  # type: ignore[assignment]
    player.onAVStarted()
    player.onPlayBackError()
    player.onPlayBackStopped()
    player.onPlayBackEnded()
    player.poll()
    assert red.calls == [
        ("av_started", "smb://nas/a.mkv", 12.0, 100.0),
        ("failed",),
        ("stopped",),
        ("ended",),
        ("tick", 12.0, 100.0),
    ]
    player.video = False
    player.poll()
    player.file = ""
    player.onAVStarted()  # getPlayingFile fails: logged, not raised
    assert red.calls[-1] == ("log", WARNING)


def test_playing_file():
    assert StubPlayer("smb://a.mkv").playing_file() == "smb://a.mkv"
    assert StubPlayer("smb://a.mkv", video=False).playing_file() == ""
    assert StubPlayer("").playing_file() == ""


# ---- service ----------------------------------------------------------------------------


class ScriptedMonitor(ServiceMonitor):
    def __init__(self, steps: int = 0, aborted: bool = False) -> None:
        super().__init__()
        self.steps = steps
        self.aborted = aborted

    def abortRequested(self) -> bool:  # noqa: N802
        return self.aborted

    def waitForAbort(self, timeout: float = 0) -> bool:  # noqa: N802
        self.steps -= 1
        return self.steps < 0


class Setup:
    def __init__(self, tmp_path: Path, monitor: ServiceMonitor | None = None, **settings) -> None:
        self.addon = FakeAddon(**settings)
        self.root = tmp_path / "dl"
        self.lines: list[tuple[str, int]] = []
        self.player = StubPlayer()
        self.monitor = monitor or ScriptedMonitor()
        self.env = Env(
            addon=self.addon,
            translate=lambda path: str(self.root) if path == "special://downloads/" else path,
            sink=lambda message, level: self.lines.append((message, level)),
            rpc=FakeLibrary(),
            vfs=FakeVfs(),
            mono=Clock(),
            pil=None,
            profile=str(tmp_path / "profile"),
            play=lambda path, title: None,
            seek=lambda position: None,
            focused=lambda: "",
            ask_resume=lambda position: None,
            ui=FakeUi(),
            copier=Copier(FakeVfs()),
        )
        self.service = Service(self.env, self.monitor, self.player)


def test_monitor_wakes_the_worker(tmp_path):
    setup = Setup(tmp_path, ServiceMonitor())
    monitor, worker = setup.monitor, setup.service.worker
    worker.reconcile_due = False
    monitor.onNotification("xbmc", runtime.METHOD_SCAN_FINISHED, "{}")
    assert worker.reconcile_due and worker.wake.is_set()
    worker.wake.clear()
    monitor.onNotification("other.addon", runtime.METHOD_WAKE, "")
    assert not worker.wake.is_set()
    monitor.onNotification(runtime.ADDON_ID, runtime.METHOD_WAKE, "")
    assert worker.wake.is_set()
    monitor.onSettingsChanged()
    assert monitor.settings_changed
    monitor.worker = None
    monitor.onNotification(runtime.ADDON_ID, runtime.METHOD_WAKE, "")


def test_settings_and_pausing(tmp_path):
    setup = Setup(tmp_path)
    service, worker = setup.service, setup.service.worker
    assert service.worker.config.download_root == str(setup.root)
    setup.addon.values.update(download_path="", redirect=False)
    setup.monitor.settings_changed = True
    service.step()
    assert service.config.download_root == "" and not service.redirector.enabled
    assert any("No download folder" in message for message, _ in setup.lines)
    setup.player.file = "smb://nas/a.mkv"
    service.step()
    assert worker.paused
    worker.wake.clear()
    setup.player.file = ""
    service.step()
    assert not worker.paused and worker.wake.is_set()


def test_run_starts_and_stops_the_worker(tmp_path):
    setup = Setup(tmp_path, ScriptedMonitor(steps=2))
    setup.service.run()
    assert setup.service.worker.stop.is_set()
    assert [m for m, _ in setup.lines][-1] == "[DownloadToLocal] Service stopped"
    monitor = ScriptedMonitor(aborted=True)
    Setup(tmp_path, monitor).service.run()
    assert monitor.steps == 0


def test_load_pil(monkeypatch):
    assert runtime.load_pil() is not None
    monkeypatch.setitem(sys.modules, "PIL", None)
    assert runtime.load_pil() is None


def test_run_service_wires_real_objects(monkeypatch):
    seen: list[Service] = []
    monkeypatch.setattr(runtime.Service, "run", lambda self: seen.append(self))
    runtime.run_service()
    env = seen[0].env
    env.play("/a.mkv", "A")
    assert env.focused() == xbmc.getInfoLabel("ListItem.FileNameAndPath")
    assert env.vfs is runtime.xbmcvfs and isinstance(env.ui, ui.KodiUi)


# ---- dialogs ----------------------------------------------------------------------------


class FakeDialog:
    """Scripted answers; everything shown is recorded."""

    answers: dict[str, list[Any]] = {}
    shown: list[tuple[Any, ...]] = []

    def __getattr__(self, name: str):
        def call(*args: Any, **kwargs: Any) -> Any:
            FakeDialog.shown.append((name, *args))
            queue = FakeDialog.answers.get(name)
            return queue.pop(0) if queue else None

        return call


@pytest.fixture
def dialog(monkeypatch):
    FakeDialog.answers = {}
    FakeDialog.shown = []
    monkeypatch.setattr(ui.xbmcgui, "Dialog", FakeDialog)
    return FakeDialog


def shown(name: str) -> list[tuple[Any, ...]]:
    return [entry for entry in FakeDialog.shown if entry[0] == name]


def test_tr_and_ask_resume(dialog):
    tr = ui.make_tr(FakeAddon())
    assert tr(30201) == "#30201 {0}"
    assert tr(30200, 3) == "#30200 3"
    ask = ui.make_ask_resume(tr)
    dialog.answers["contextmenu"] = [0, 1, -1]
    assert ask(3723.0) is True
    assert ask(5.0) is False
    assert ask(5.0) is None
    assert shown("contextmenu")[0][1] == ["#30217 1:02:03", "#30218 {0}"]


class FakeProgress:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def create(self, *args: Any) -> None:
        self.calls.append(("create", *args))

    def update(self, *args: Any) -> None:
        self.calls.append(("update", *args))

    def close(self) -> None:
        self.calls.append(("close",))


def test_kodi_ui(dialog, monkeypatch):
    progress = FakeProgress()
    monkeypatch.setattr(ui.xbmcgui, "DialogProgressBG", lambda: progress)
    kodi = ui.KodiUi("H", "icon.png")
    kodi.start("A", False)
    kodi.progress(5, "x")
    kodi.finish()
    assert progress.calls == []
    kodi.start("A", True)
    kodi.progress(5, "x")
    kodi.finish()
    assert progress.calls == [("create", "H", "A"), ("update", 5, "H", "x"), ("close",)]
    kodi.notify("done")
    assert shown("notification") == [("notification", "H", "done", "icon.png", ui.NOTIFY_MS)]


def test_client_send(tmp_path, monkeypatch):
    built: list[str] = []
    monkeypatch.setattr(client.xbmcvfs, "translatePath", lambda path: str(tmp_path))
    monkeypatch.setattr(client.xbmc, "executebuiltin", lambda cmd, wait=False: built.append(cmd))
    client.send({"action": "scan"})
    assert client.profile() == str(tmp_path)
    assert len(os.listdir(tmp_path / "requests")) == 1
    assert built == [runtime.NOTIFY_WAKE]


# ---- context menu -----------------------------------------------------------------------


class FakeTag:
    def __init__(self, dbtype: str, dbid: int) -> None:
        self.dbtype, self.dbid = dbtype, dbid

    def getMediaType(self) -> str:  # noqa: N802
        return self.dbtype

    def getDbId(self) -> int:  # noqa: N802
        return self.dbid


class FakeListItem:
    def __init__(self, dbtype: str = "", dbid: int = -1, path: str = "", label: str = "") -> None:
        self.tag = FakeTag(dbtype, dbid)
        self.path, self.label = path, label

    def getVideoInfoTag(self) -> FakeTag:  # noqa: N802
        return self.tag

    def getPath(self) -> str:  # noqa: N802
        return self.path

    def getLabel(self) -> str:  # noqa: N802
        return self.label


@pytest.fixture
def ctx(dialog, monkeypatch, tmp_path):
    addon = FakeAddon()
    lib = FakeLibrary()
    lib.add_movie(1, MOVIE, "A")
    lib.add_episode(10, "smb://nas/Serien/S/e1.mkv", tvshowid=5)
    lib.tvshows[5] = {"file": "smb://nas/Serien/S"}
    sent: list[dict[str, Any]] = []
    monkeypatch.setattr(context, "ADDON", addon)
    monkeypatch.setattr(context, "make_rpc", lambda execute: lib)
    monkeypatch.setattr(context, "send", sent.append)
    monkeypatch.setattr(context.xbmcvfs, "translatePath", lambda path: str(tmp_path))
    return addon, lib, sent


def test_context_download(ctx):
    addon, lib, sent = ctx
    context.run("download", FakeListItem("movie", 1))
    assert sent[0]["action"] == "download" and sent[0]["items"][0]["remote"] == MOVIE
    assert shown("notification")[-1][2] == "#30200 1"
    context.run("download", FakeListItem(path="smb://nas/x/b.mkv", label="b"))
    item = {"remote": "smb://nas/x/b.mkv", "dbtype": "", "dbid": 0, "title": "b"}
    assert sent[1]["items"] == [item]
    context.run("download", FakeListItem(path="smb://nas/x/"))
    assert len(sent) == 2 and shown("notification")[-1][2] == "#30201 {0}"
    addon.values["download_path"] = ""
    context.run("download", FakeListItem("movie", 1))
    assert len(sent) == 2 and shown("ok") and addon.opened_settings == 1


def test_context_remove(ctx):
    _, _, sent = ctx
    FakeDialog.answers["yesno"] = [False, True]
    context.run("remove", FakeListItem("tvshow", 5))
    assert sent == []
    context.run("remove", FakeListItem("tvshow", 5))
    assert sent[0]["action"] == "remove" and len(sent[0]["items"]) == 1
    context.run("remove", FakeListItem(path="/storage/a.mkv"))
    assert len(shown("yesno")) == 2


def test_context_watch(ctx):
    addon, _, sent = ctx
    FakeDialog.answers["yesno"] = [True, False]
    context.run("watch", FakeListItem("tvshow", 5))
    context.run("watch", FakeListItem("tvshow", 5))
    assert addon.values["watchfolders"] == "smb://nas/Serien/S/"
    assert sent == [{"action": "fetch", "folder": "smb://nas/Serien/S/"}]
    assert shown("notification")[-1][2] == "#30208 smb://nas/Serien/S/"


def test_context_errors_and_missing_item(ctx, monkeypatch):
    _, lib, sent = ctx
    lib.fail.add("VideoLibrary.GetMovieDetails")
    logged: list[str] = []
    monkeypatch.setattr(context.xbmc, "log", lambda message, level=0: logged.append(message))
    context.run("download", FakeListItem("movie", 1))
    assert shown("ok") and logged
    monkeypatch.delattr(sys, "listitem", raising=False)
    context.run("download")  # no item: nothing
    monkeypatch.setattr(sys, "listitem", FakeListItem(path="smb://nas/c.mkv"), raising=False)
    context.run("download")
    assert sent[-1]["items"][0]["remote"] == "smb://nas/c.mkv"


class PlayedItem:
    def __init__(self, label: str, path: str) -> None:
        self.label, self.path = label, path
        self.props: dict[str, str] = {}

    def setProperty(self, key: str, value: str) -> None:  # noqa: N802
        self.props[key] = value


def test_context_plays_the_local_copy(ctx, monkeypatch, tmp_path):
    _, lib, _ = ctx
    local = tmp_path / "A.mkv"
    local.write_bytes(b"x")
    index = Index(str(tmp_path / "index.json"))
    index.put(Entry(MOVIE, str(local), "A", "movie", 1, DONE))
    index.put(Entry("smb://nas/x/b.mkv", str(local), "b", state=DONE))
    index.save()
    played: list[PlayedItem] = []

    class RecordingPlayer:
        def play(self, path: str, item: PlayedItem) -> None:
            assert path == item.path
            played.append(item)

    monkeypatch.setattr(context.xbmc, "Player", RecordingPlayer)
    monkeypatch.setattr(context.xbmcgui, "ListItem", PlayedItem)
    lib.movies[1]["resume"] = {"position": 600.0, "total": 5000.0}
    FakeDialog.answers["contextmenu"] = [-1, 0, 1]
    context.run("play", FakeListItem("movie", 1))  # resume question cancelled
    assert played == []
    context.run("play", FakeListItem("movie", 1))
    assert played[-1].props == {"StartOffset": "600.0"} and played[-1].path == str(local)
    context.run("play", FakeListItem("movie", 1))
    assert played[-1].props == {}
    context.run("play", FakeListItem(path="smb://nas/x/b.mkv"))  # not in the library: no question
    assert len(played) == 3 and len(shown("contextmenu")) == 3
    context.run("play", FakeListItem("episode", 10))
    assert len(played) == 3 and shown("notification")[-1][2] == "#30222 {0}"


# ---- menu -------------------------------------------------------------------------------


@pytest.fixture
def men(dialog, monkeypatch, tmp_path):
    addon = FakeAddon(watchfolders="smb://nas/Serien/")
    sent: list[dict[str, Any]] = []
    profile = tmp_path / "profile"
    root = tmp_path / "dl"
    monkeypatch.setattr(menu, "ADDON", addon)
    monkeypatch.setattr(menu, "send", sent.append)
    monkeypatch.setattr(menu, "profile", lambda: str(profile))
    monkeypatch.setattr(menu.xbmcvfs, "translatePath", lambda path: str(root))
    monkeypatch.setattr(menu, "load_pil", lambda: None)
    return addon, sent, profile, root


def recorder(captured: list[tuple[Any, ...]], answer: str):
    def tr(string_id: int, *args: Any) -> str:
        captured.append((string_id, *args))
        return answer

    return tr


def write_index(profile: Path) -> None:
    index = Index(str(profile / "index.json"))
    index.put(Entry("smb://a", "/a", "A", state=DONE, size=2048))
    index.put(Entry("smb://b", "/b", "B", state=FAILED))
    index.put(Entry("smb://c", "/c", "C", state=QUEUED))
    index.save()


def test_status(men, monkeypatch):
    addon, _, profile, root = men
    menu.show_status()
    text = shown("textviewer")[-1][2]
    assert text.startswith("#30214 ")
    write_index(profile)
    write_json(str(profile / "status.json"), {"current": "C", "percent": 40})
    root.mkdir()
    captured: list[tuple[Any, ...]] = []
    monkeypatch.setattr(menu, "tr", recorder(captured, "t"))
    menu.show_status()
    addon.values["download_path"] = ""
    menu.show_status()
    first, second = captured[0], captured[-1]
    assert first[0] == menu.MSG_STATUS and first[1] == str(root) and first[2] != "-"
    assert first[3:9] == ("C (40 %)", 1, 1, "2.0 KB", "B", "\n    smb://nas/Serien/")
    assert first[9] == "Python"
    assert second[1] == "t" and second[2] == "-"


def test_status_without_anything(men, monkeypatch):
    addon, _, _, _ = men
    addon.values["watchfolders"] = ""
    captured: list[tuple[Any, ...]] = []
    monkeypatch.setattr(menu, "tr", recorder(captured, ""))
    monkeypatch.setattr(menu, "load_pil", lambda: object())
    menu.show_status()
    status = captured[-1]
    assert status[0] == menu.MSG_STATUS and status[-1] == "Pillow"


def test_copies(men):
    _, sent, profile, _ = men
    menu.show_copies()
    assert shown("ok")
    write_index(profile)
    FakeDialog.answers.update(select=[-1, 0, 0], yesno=[False, True])
    menu.show_copies()
    menu.show_copies()
    assert sent == []
    menu.show_copies()
    assert sent == [{"action": "remove", "items": [{"remote": "smb://a"}]}]
    assert shown("select")[0][2] == ["A  (2.0 KB)"]


def test_watchfolders(men):
    addon, sent, _, _ = men
    FakeDialog.answers.update(
        select=[1, 1, 1, 1, 0, 0, -1],
        browseSingle=["", "/storage/x/", "smb://nas/Serien", "smb://nas/Filme", "smb://nas/Neu/"],
        yesno=[True, False, True],
    )
    menu.edit_watchfolders()
    assert addon.values["watchfolders"] == "smb://nas/Filme/"
    assert sent == [{"action": "fetch", "folder": "smb://nas/Filme/"}]


def test_watchfolder_without_fetching(men):
    addon, sent, _, _ = men
    FakeDialog.answers.update(select=[1, -1], browseSingle=["smb://nas/X"], yesno=[False])
    menu.edit_watchfolders()
    assert addon.values["watchfolders"] == "smb://nas/Serien/|smb://nas/X/" and sent == []


def test_scan_and_run(men, monkeypatch):
    _, sent, _, _ = men
    menu.run(["default.py", "scan"])
    assert sent == [{"action": "scan"}] and shown("notification")
    called: list[str] = []
    monkeypatch.setitem(menu.ACTIONS, "status", (30011, lambda: called.append("status")))
    FakeDialog.answers["select"] = [0, -1]
    menu.run(["default.py"])
    menu.run(["default.py", "unknown"])
    assert called == ["status"]


# ---- entry points -----------------------------------------------------------------------


def test_entry_points(monkeypatch):
    calls: list[Any] = []
    monkeypatch.setattr(runtime, "run_service", lambda: calls.append("service"))
    monkeypatch.setattr(menu, "run", lambda argv: calls.append("menu"))
    monkeypatch.setattr(context, "run", lambda action: calls.append(action))
    folder = ADDONS / "service.downloadtolocal"
    actions = ("download", "remove", "watch", "play")
    names = ["service", "default"] + [f"context_{a}" for a in actions]
    for name in names:
        runpy.run_path(str(folder / f"{name}.py"), run_name="__main__")
        runpy.run_path(str(folder / f"{name}.py"), run_name=name)
    assert calls == ["service", "menu", "download", "remove", "watch", "play"]


def test_manifest_lists_the_entry_points():
    text = (ADDONS / "service.downloadtolocal" / "addon.xml").read_text(encoding="utf-8")
    for name in ("service.py", "default.py", "context_download.py", "context_play.py"):
        assert f'library="{name}"' in text
    assert 'name="DownloadToLocal"' in text
