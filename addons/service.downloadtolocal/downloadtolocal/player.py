"""Playing the local copy instead of the network file.

When a network file with a local copy starts, the local copy is played from the same position.
When the network file cannot be opened (the NAS is not reachable) the focused item is played
from its local copy. Kodi does not know the local file as a library item, so its watch state is
written to the library item here.
"""

from __future__ import annotations

import functools
from dataclasses import dataclass
from typing import Any, Callable

import xbmc
import xbmcgui

from .library import Rpc, RpcError, get_playstate, set_playstate
from .logger import DEBUG, WARNING, Log
from .paths import split
from .store import Entry, Index

WATCHED_RATIO = 0.9  # Kodi's default for "watched"
IGNORE_START_S = 180.0  # Kodi's default: no resume point in the first minutes
SEEK_MIN_S = 1.0
STOP_WAIT_S = 5.0  # longest wait for the network file to stop
STOP_STEP_S = 0.1
RELEASE_S = 0.5  # Android needs a moment to free the video decoder after the stop


@dataclass
class Session:
    entry: Entry
    start: float  # where the local playback should begin
    started: bool = False
    position: float = 0.0
    total: float = 0.0


class Redirector:
    def __init__(
        self,
        index: Index,
        rpc: Rpc,
        play: Callable[[str, str], None],
        seek: Callable[[float], None],
        focused: Callable[[], str],
        ask_resume: Callable[[float], bool | None],
        log: Log,
    ) -> None:
        self.index = index
        self.rpc = rpc
        self.play = play
        self.seek = seek
        self.focused = focused
        self.ask_resume = ask_resume  # True: resume, False: from the start, None: cancelled
        self.log = log
        self.enabled = True
        self.session: Session | None = None

    def av_started(self, path: str, position: float, total: float) -> None:
        session = self.session
        if session and path == session.entry.local:
            if not session.started:
                session.started = True
                if session.start >= SEEK_MIN_S:
                    self.seek(session.start)
            session.position, session.total = session.start, total
            return
        if session and session.started:
            self._save(session, ended=False)  # another file followed without a stop
        self.session = None
        direct = self.index.by_local(path) if path else None
        if direct:  # the local copy itself was started: its watch state goes to the library
            self.session = Session(direct, position, True, position, total)
            return
        if not self.enabled:
            return
        entry = self.index.local_copy(path)
        if entry:
            self._play(entry, position)
        else:
            self._explain(path)

    def _explain(self, path: str) -> None:
        """Debug: why a started file is not played from a local copy."""
        name = split(path)[1]
        alike = [e.remote for e in self.index.all() if split(e.remote)[1] == name]
        found = self.index.get(path)
        if found:
            self.log(f"{path}: {found.state}, local copy {found.local} not usable", DEBUG)
        elif alike:
            self.log(f"{path} is not in the index; same name: {', '.join(alike)}", DEBUG)
        else:
            self.log(f"No local copy of {path}", DEBUG)

    def failed(self) -> None:
        """Playback could not start: maybe the share is not reachable."""
        if not self.enabled or (self.session and not self.session.started):
            return
        entry = self.index.local_copy(self.focused())
        if entry is None:
            return
        start = 0.0
        if entry.dbid:
            try:
                start = get_playstate(self.rpc, entry.dbtype, entry.dbid)[1]
            except RpcError as exc:
                self.log(f"Resume point unknown: {exc}", WARNING)
        if start >= SEEK_MIN_S:
            answer = self.ask_resume(start)
            if answer is None:
                return
            start = start if answer else 0.0
        self._play(entry, start)

    def _play(self, entry: Entry, start: float) -> None:
        self.session = Session(entry, start)
        self.log(f"Playing the local copy {entry.local}")
        self.play(entry.local, entry.title)

    def tick(self, position: float, total: float) -> None:
        session = self.session
        if session and session.started:
            session.position = position
            session.total = total or session.total

    def stopped(self) -> None:
        self._end(ended=False)

    def ended(self) -> None:
        self._end(ended=True)

    def _end(self, ended: bool) -> None:
        session = self.session
        if not session or not session.started:
            return  # the network file stopped because the local copy takes over
        self.session = None
        self._save(session, ended)

    def _save(self, session: Session, ended: bool) -> None:
        entry = session.entry
        if not entry.dbid or entry.dbtype not in ("movie", "episode"):
            return
        try:
            playcount, _ = get_playstate(self.rpc, entry.dbtype, entry.dbid)
            ratio = session.position / session.total if session.total > 0 else 0.0
            if ended or ratio >= WATCHED_RATIO:
                set_playstate(self.rpc, entry.dbtype, entry.dbid, playcount + 1, 0.0, 0.0)
            else:
                position = session.position if session.position >= IGNORE_START_S else 0.0
                set_playstate(
                    self.rpc, entry.dbtype, entry.dbid, playcount, position, session.total
                )
        except RpcError as exc:
            self.log(f"Watch state of {entry.title} not saved: {exc}", WARNING)


def _guard(method: Callable[..., None]) -> Callable[..., None]:
    """A failure in a Kodi callback must never stop the service."""

    @functools.wraps(method)
    def wrapper(self: PlayerMonitor, *args: Any) -> None:
        if self.redirector is None:
            return
        try:
            method(self, *args)
        except Exception as exc:  # noqa: BLE001
            self.redirector.log(f"{method.__name__} failed: {exc!r}", WARNING)

    return wrapper


class PlayerMonitor(xbmc.Player):
    """Thin adapter: hands Kodi's player callbacks to the Redirector."""

    def __init__(self) -> None:
        super().__init__()
        self.redirector: Redirector | None = None

    @_guard
    def onAVStarted(self) -> None:  # noqa: N802
        assert self.redirector
        self.redirector.av_started(self.getPlayingFile(), self.getTime(), self.getTotalTime())

    @_guard
    def onPlayBackError(self) -> None:  # noqa: N802
        assert self.redirector
        self.redirector.failed()

    @_guard
    def onPlayBackStopped(self) -> None:  # noqa: N802
        assert self.redirector
        self.redirector.stopped()

    @_guard
    def onPlayBackEnded(self) -> None:  # noqa: N802
        assert self.redirector
        self.redirector.ended()

    @_guard
    def poll(self) -> None:
        assert self.redirector
        if self.isPlayingVideo():
            self.redirector.tick(self.getTime(), self.getTotalTime())

    def switch_to(self, path: str, title: str, wait: Callable[[float], bool]) -> None:
        """Play another file. The current one is stopped first and the decoder gets time to be
        freed: on Android the new file plays without picture otherwise ("InstanceGuard locked").
        wait(seconds) returns True when Kodi shuts down."""
        self.stop()
        for _ in range(round(STOP_WAIT_S / STOP_STEP_S)):
            if not self.isPlaying():
                break
            if wait(STOP_STEP_S):
                return
        if not wait(RELEASE_S):
            self.play(path, xbmcgui.ListItem(title, path=path))

    def playing_file(self) -> str:
        """The video file playing now, or ""."""
        try:
            return self.getPlayingFile() if self.isPlayingVideo() else ""
        except RuntimeError:
            return ""
