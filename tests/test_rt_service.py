"""ResolutionTagger: JSON-RPC, the run over the library, settings, service loop and entry points."""

from __future__ import annotations

import copy
import json
import re
import runpy
from pathlib import Path
from typing import Any

import pytest
import xbmc
from resolutiontagger import entry, menu, runtime, widget
from resolutiontagger.config import load_config
from resolutiontagger.logger import DEBUG, INFO, WARNING, Log
from resolutiontagger.logic import ALL, HIGHEST, MAJORITY, Thresholds
from resolutiontagger.routes import ROOT_FOLDERS
from resolutiontagger.runtime import Env, Service, ServiceMonitor
from resolutiontagger.tagger import Result, RpcError, Tagger, make_rpc

ADDONS = Path(__file__).resolve().parent.parent / "addons"
FOLDER = ADDONS / "service.resolutiontagger"


def episode(width: int, height: int) -> dict[str, Any]:
    return {"episodeid": 1, "streamdetails": {"video": [{"width": width, "height": height}]}}


NO_DETAILS = {"episodeid": 2, "streamdetails": {"video": [], "audio": [], "subtitle": []}}


class FakeLibrary:
    """Kodi's JSON-RPC for shows and episodes. fail holds methods (or "method:id") that fail."""

    def __init__(self) -> None:
        self.shows: dict[int, dict[str, Any]] = {}
        self.episodes: dict[int, list[Any]] = {}
        self.fail: set[str] = set()
        self.writes: list[tuple[int, list[str]]] = []

    def add(self, show_id: int, title: str, tags: list[str], episodes: list[Any]) -> None:
        self.shows[show_id] = {"tvshowid": show_id, "title": title, "tag": list(tags)}
        self.episodes[show_id] = episodes

    def tags(self, show_id: int) -> list[str]:
        return self.shows[show_id]["tag"]

    def __call__(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        show_id: int = params.get("tvshowid", 0)
        if method in self.fail or f"{method}:{show_id}" in self.fail:
            raise RpcError(f"{method}: failed")
        if method == "VideoLibrary.GetTVShows":
            assert params["properties"] == ["title", "tag"]
            if not self.shows:
                return {"limits": {"total": 0}}
            return {"tvshows": copy.deepcopy(list(self.shows.values()))}
        if method == "VideoLibrary.GetEpisodes":
            assert params["properties"] == ["streamdetails"]
            return {"episodes": self.episodes[show_id]} if self.episodes[show_id] else {}
        assert method == "VideoLibrary.SetTVShowDetails"
        self.writes.append((show_id, params["tag"]))
        self.shows[show_id]["tag"] = list(params["tag"])
        return {}


class FakeAddon:
    def __init__(self, **values: Any) -> None:
        self.values: dict[str, Any] = {
            "tag_uhd": "4K",
            "tag_hd": "HD",
            "tag_sd": "SD",
            "mixed_mode": MAJORITY,
            "run_at_startup": True,
            "startup_delay": 60,
            "notify": True,
            "debug": False,
            "uhd_width": 3200,
            "uhd_height": 2000,
            "hd_width": 1200,
            "hd_height": 720,
            "tag_history": "",
            "widget_limit": 25,
            "ignore_specials": True,
            "respect_gaps": False,
            "cache_seconds": 30,
            "thumb_as_fanart": False,
        }
        self.values.update(values)

    def getSettingBool(self, key):  # noqa: N802
        return self.values[key]

    getSettingInt = getSettingString = getSettingBool  # noqa: N815

    def setSettingString(self, key, value):  # noqa: N802
        self.values[key] = value

    def getLocalizedString(self, string_id):  # noqa: N802
        return {30030: "{0} changed", 30031: "library error", 30033: "{0} changed, {1} errors"}[
            string_id
        ]


class ScriptedMonitor(ServiceMonitor):
    """Runs the service loop for a fixed number of steps; pauses inside a run abort on demand."""

    def __init__(self, steps: int = 0, pauses: int | None = None) -> None:
        super().__init__()
        self.steps = steps
        self.pauses = pauses  # None: pauses never abort; n: the (n+1)th pause aborts
        self.aborted = False
        self.on_step: list[Any] = []

    def abortRequested(self) -> bool:  # noqa: N802
        return self.aborted

    def waitForAbort(self, timeout: float = 0) -> bool:  # noqa: N802
        if timeout == runtime.STEP_S:
            self.steps -= 1
            if self.on_step:
                self.on_step.pop(0)(self)
            return self.steps < 0
        if self.pauses is None:
            return False
        self.pauses -= 1
        return self.pauses < 0


class Rig:
    def __init__(self, monitor: ScriptedMonitor | None = None, **settings: Any) -> None:
        self.library = FakeLibrary()
        self.addon = FakeAddon(**settings)
        self.lines: list[tuple[str, int]] = []
        self.notes: list[str] = []
        self.cleared = 0
        self.clock = 0.0
        self.monitor = monitor or ScriptedMonitor()
        env = Env(
            addon=self.addon,
            sink=self.sink,
            rpc=self.library,
            mono=lambda: self.clock,
            notify=self.notes.append,
            clear_cache=self.clear,
        )
        self.service = Service(env, self.monitor)

    def clear(self) -> None:
        self.cleared += 1

    def sink(self, message: str, level: int) -> None:
        self.lines.append((message, level))

    def logged(self, part: str) -> bool:
        return any(part in line for line, _ in self.lines)


def tagger(rig: Rig) -> Tagger:
    config = load_config(rig.addon)
    return Tagger(rig.library, config.rules, Log(rig.sink), rig.monitor.waitForAbort)


# ---- JSON-RPC -----------------------------------------------------------------------------


def test_rpc_sends_a_request_and_returns_the_result():
    sent: list[dict[str, Any]] = []

    def execute(text: str) -> str:
        sent.append(json.loads(text))
        return json.dumps({"id": 1, "result": {"tvshows": []}})

    rpc = make_rpc(execute)
    assert rpc("VideoLibrary.GetTVShows", {"properties": ["tag"]}) == {"tvshows": []}
    rpc("X", {})
    assert sent[0]["method"] == "VideoLibrary.GetTVShows"
    assert sent[0]["params"] == {"properties": ["tag"]}
    assert [r["id"] for r in sent] == [1, 2]


@pytest.mark.parametrize(
    "answer, message",
    [
        ("", "invalid response"),
        (None, "invalid response"),
        ("[1]", "invalid response"),
        ('{"error": {"code": -32602, "message": "Invalid params."}}', "Invalid params."),
        ('{"error": {"code": -1}}', "code"),
        ('{"error": "database is locked"}', "database is locked"),
    ],
)
def test_rpc_errors(answer, message):
    rpc = make_rpc(lambda text: answer)  # type: ignore[arg-type, return-value]
    with pytest.raises(RpcError, match=message):
        rpc("VideoLibrary.GetTVShows", {})


def test_rpc_result_that_is_not_an_object():
    assert make_rpc(lambda text: '{"result": "OK"}')("VideoLibrary.SetTVShowDetails", {}) == {}


# ---- one run ------------------------------------------------------------------------------


def test_run_tags_shows_and_keeps_foreign_tags():
    rig = Rig()
    lib = rig.library
    lib.add(1, "Foundation", ["Sci-Fi"], [episode(3840, 1600)] * 3)
    lib.add(2, "Dark", ["SD", "Netflix"], [episode(1920, 800), episode(1920, 1080), NO_DETAILS])
    lib.add(3, "Columbo", ["SD"], [episode(720, 576)])  # already right
    result = tagger(rig).run()
    assert lib.tags(1) == ["Sci-Fi", "4K"]
    assert lib.tags(2) == ["Netflix", "HD"]
    assert lib.tags(3) == ["SD"]
    assert [show for show, _ in lib.writes] == [1, 2]  # only changes are written
    assert (result.shows, result.changed, result.unknown, result.failed) == (3, 2, 0, 0)
    assert result.complete


def test_second_run_writes_nothing():
    rig = Rig()
    rig.library.add(1, "Dark", [], [episode(1920, 1080)])
    tagger(rig).run()
    assert tagger(rig).run().changed == 0
    assert len(rig.library.writes) == 1


def test_show_without_stream_details_is_left_alone():
    rig = Rig()
    rig.library.add(1, "Neu", ["HD", "Anime"], [NO_DETAILS, NO_DETAILS])
    rig.library.add(2, "Leer", ["SD"], [])
    result = tagger(rig).run()
    assert rig.library.tags(1) == ["HD", "Anime"]
    assert rig.library.writes == []
    assert result.unknown == 2
    assert result.complete
    assert rig.logged("Neu: no episode has stream details")


def test_empty_library():
    rig = Rig()
    result = tagger(rig).run()
    assert result == Result()
    assert result.complete
    assert rig.logged("no TV shows")


def test_library_cannot_be_read():
    rig = Rig()
    rig.library.fail.add("VideoLibrary.GetTVShows")  # e.g. MySQL server not reachable
    result = tagger(rig).run()
    assert result.library_error
    assert not result.complete


def test_errors_of_one_show_do_not_stop_the_run():
    rig = Rig()
    lib = rig.library
    lib.add(1, "A", [], [episode(1920, 1080)])
    lib.add(2, "B", [], [episode(1920, 1080)])
    lib.add(3, "C", [], [episode(1920, 1080)])
    lib.fail |= {"VideoLibrary.GetEpisodes:1", "VideoLibrary.SetTVShowDetails:2"}
    result = tagger(rig).run()
    assert lib.tags(3) == ["HD"]
    assert (result.changed, result.failed) == (1, 2)
    assert not result.complete
    assert rig.logged("A: cannot read the episodes")
    assert rig.logged("B: cannot write the tags")


def test_odd_entries_from_kodi():
    rig = Rig()
    rig.library.shows[7] = {"tvshowid": 7}  # no title, no tags
    rig.library.episodes[7] = [episode(1280, 720)]
    rig.library.shows[8] = {"tvshowid": 8, "title": "X", "tag": ["Krimi", 5, None]}
    rig.library.episodes[8] = [episode(1280, 720)]
    result = tagger(rig).run()
    assert rig.library.writes == [(7, ["HD"]), (8, ["Krimi", "HD"])]
    assert rig.logged("#7: tags [] -> ['HD']")
    assert result.changed == 2


def test_list_with_junk_entries():
    rig = Rig()
    rig.library.add(1, "A", [], [episode(1280, 720)])
    real = rig.library.__call__

    def rpc(method, params):
        answer = real(method, params)
        if method == "VideoLibrary.GetTVShows":
            answer["tvshows"].append("junk")
        return answer

    run = Tagger(rpc, load_config(rig.addon).rules, Log(rig.sink), lambda s: False).run()
    assert run.shows == 1


def test_shutdown_stops_the_run():
    rig = Rig(ScriptedMonitor(pauses=1))
    for show_id in range(1, 5):
        rig.library.add(show_id, f"S{show_id}", [], [episode(1920, 1080)])
    result = tagger(rig).run()
    assert result.aborted
    assert result.shows == 1
    assert [show for show, _ in rig.library.writes] == [1]
    assert not result.complete


def test_many_shows_pause_between_each():
    rig = Rig()
    pauses: list[float] = []
    for show_id in range(1500):
        rig.library.add(show_id, f"S{show_id}", [], [episode(1920, 1080)])

    def wait(seconds: float) -> bool:
        pauses.append(seconds)
        return False

    run = Tagger(rig.library, load_config(rig.addon).rules, Log(rig.sink), wait).run()
    assert run.changed == 1500
    assert len(pauses) == 1500
    assert all(0 < p <= 0.1 for p in pauses)


# ---- settings -----------------------------------------------------------------------------


def test_load_config_defaults():
    config = load_config(FakeAddon())
    assert config.rules.names == {"4k": "4K", "hd": "HD", "sd": "SD"}
    assert config.rules.thresholds == Thresholds()
    assert config.rules.mode == MAJORITY
    assert config.rules.previous == []
    assert (config.run_at_startup, config.startup_delay, config.notify, config.debug) == (
        True,
        60,
        True,
        False,
    )


def test_load_config_values_and_fallbacks():
    addon = FakeAddon(
        tag_uhd=" UHD ",
        tag_hd="",
        mixed_mode=7,
        uhd_width=0,
        hd_height=1000,
        startup_delay=-5,
        tag_history="4K|HD",
    )
    config = load_config(addon)
    assert config.rules.names == {"4k": "UHD", "hd": "HD", "sd": "SD"}
    assert config.rules.mode == MAJORITY
    assert config.rules.thresholds == Thresholds(uhd_width=3200, hd_height=1000)
    assert config.startup_delay == 0
    assert config.rules.owned() == ["UHD", "HD", "SD", "4K", "HD"]
    assert load_config(FakeAddon(mixed_mode=ALL)).rules.mode == ALL
    assert load_config(FakeAddon(mixed_mode=HIGHEST)).rules.mode == HIGHEST


# ---- logging ------------------------------------------------------------------------------


def test_log_prefix_and_debug():
    lines: list[tuple[str, int]] = []
    log = Log(lambda msg, level: lines.append((msg, level)))
    log("hello")
    log("hidden", DEBUG)
    log.debug = True
    log("shown", DEBUG)
    log("careful", WARNING)
    assert lines == [
        ("[service.resolutiontagger] hello", INFO),
        ("[service.resolutiontagger] shown", INFO),
        ("[service.resolutiontagger] careful", WARNING),
    ]


# ---- the service --------------------------------------------------------------------------


def test_tag_remembers_names_after_a_complete_run():
    rig = Rig(tag_uhd="UHD", tag_history="4K|HD|SD")
    rig.library.add(1, "Foundation", ["4K"], [episode(3840, 2160)])
    rig.service.tag(manual=False)
    assert rig.library.tags(1) == ["UHD"]
    assert rig.addon.values["tag_history"] == "UHD|HD|SD"


def test_tag_keeps_old_names_after_an_incomplete_run():
    rig = Rig(tag_uhd="UHD", tag_history="4K|HD|SD")
    rig.library.add(1, "Foundation", ["4K"], [episode(3840, 2160)])
    rig.library.fail.add("VideoLibrary.SetTVShowDetails")
    rig.service.tag(manual=False)
    assert rig.addon.values["tag_history"] == "4K|HD|SD"


def test_notifications():
    rig = Rig()
    rig.service.tag(manual=False)  # nothing changed, automatic: quiet
    rig.service.tag(manual=True)  # by request: always a message
    rig.library.add(1, "A", [], [episode(1920, 1080)])
    rig.service.tag(manual=False)
    rig.library.add(2, "B", [], [episode(1920, 1080)])
    rig.library.fail.add("VideoLibrary.GetEpisodes:2")
    rig.service.tag(manual=False)
    rig.library.fail.add("VideoLibrary.GetTVShows")
    rig.service.tag(manual=False)
    assert rig.notes == ["0 changed", "1 changed", "0 changed, 1 errors", "library error"]


def test_no_notification_when_switched_off_or_aborted():
    rig = Rig(notify=False)
    rig.library.add(1, "A", [], [episode(1920, 1080)])
    rig.service.tag(manual=True)
    assert rig.notes == []
    rig = Rig(ScriptedMonitor(pauses=0))
    rig.library.add(1, "A", [], [episode(1920, 1080)])
    rig.service.tag(manual=True)
    assert rig.notes == []


def test_debug_setting_is_used_by_a_run():
    rig = Rig(debug=True)
    rig.library.add(1, "A", [], [episode(1920, 1080)])
    rig.service.tag(manual=False)
    assert rig.logged("A: {'hd': 1} -> ['hd']")


def test_monitor_notifications():
    monitor = ServiceMonitor()
    monitor.onNotification("xbmc", "VideoLibrary.OnUpdate", "{}")
    monitor.onNotification("xbmc", runtime.METHOD_RUN, "")  # not from us: ignored
    assert not monitor.pending
    monitor.onNotification("xbmc", runtime.SCAN_FINISHED, "")
    assert monitor.pending and not monitor.manual
    monitor.pending = False
    monitor.onNotification("xbmc", runtime.CLEAN_FINISHED, "")
    assert monitor.pending and not monitor.manual
    monitor.onNotification(runtime.ADDON_ID, runtime.METHOD_RUN, "")
    monitor.request(manual=False)  # a scan after the request keeps it "by request"
    assert monitor.manual
    monitor.onSettingsChanged()
    assert monitor.settings_changed


def test_service_runs_at_startup_after_the_delay():
    monitor = ScriptedMonitor(steps=3)
    rig = Rig(monitor)
    rig.library.add(1, "A", [], [episode(1920, 1080)])

    def later(m: ScriptedMonitor) -> None:
        assert rig.library.writes == []  # not yet: the delay is not over
        rig.clock = 60.0

    monitor.on_step = [lambda m: None, later]
    rig.service.run()
    assert rig.library.writes == [(1, ["HD"])]
    assert rig.logged("Run started (automatic)")
    assert rig.logged("Service stopped")


def test_service_without_startup_run_waits_for_a_scan():
    monitor = ScriptedMonitor(steps=3)
    rig = Rig(monitor, run_at_startup=False)
    rig.clock = 1000.0
    rig.library.add(1, "A", [], [episode(1920, 1080)])

    def scan(m: ScriptedMonitor) -> None:
        assert rig.library.writes == []
        m.onNotification("xbmc", runtime.SCAN_FINISHED, "")

    monitor.on_step = [lambda m: None, scan]
    rig.service.run()
    assert rig.library.writes == [(1, ["HD"])]


def test_service_manual_request_and_settings_change():
    monitor = ScriptedMonitor(steps=2)
    rig = Rig(monitor, run_at_startup=False)

    def request(m: ScriptedMonitor) -> None:
        rig.addon.values["debug"] = True
        m.onSettingsChanged()
        m.onNotification(runtime.ADDON_ID, runtime.METHOD_RUN, "")

    monitor.on_step = [request]
    rig.service.run()
    assert rig.service.log.debug
    assert not monitor.pending and not monitor.manual and not monitor.settings_changed
    assert rig.notes == ["0 changed"]


def test_service_survives_an_unexpected_error():
    monitor = ScriptedMonitor(steps=3)
    rig = Rig(monitor, run_at_startup=False)
    rig.library.add(1, "A", [], [episode(1920, 1080)])
    monitor.on_step = [lambda m: m.request(manual=False)]

    def boom(method: str, params: dict[str, Any]) -> dict[str, Any]:
        raise KeyError("boom")

    rig.service.env.rpc = boom
    rig.service.run()
    assert rig.logged("Run failed: KeyError('boom')")
    assert rig.logged("Service stopped")


def test_service_stops_at_once_when_kodi_quits():
    monitor = ScriptedMonitor(steps=5)
    monitor.aborted = True
    rig = Rig(monitor)
    rig.service.run()
    assert monitor.steps == 5
    assert rig.lines[-1][0].endswith("Service stopped")


def test_run_service_wires_real_objects(monkeypatch):
    captured: dict[str, Any] = {}

    class Capture:
        def __init__(self, env, monitor):
            captured["env"] = env
            captured["monitor"] = monitor

        def run(self):
            captured["ran"] = True

    shown: list[tuple[Any, ...]] = []
    monkeypatch.setattr(runtime, "Service", Capture)
    monkeypatch.setattr(
        runtime.xbmcgui.Dialog,
        "notification",
        lambda self, *args, **kwargs: shown.append(args),
    )
    runtime.run_service()
    env = captured["env"]
    assert captured["ran"]
    assert isinstance(captured["monitor"], ServiceMonitor)
    assert env.mono() >= 0
    assert env.sink is xbmc.log
    env.notify("3 changed")
    assert shown[0][1] == "3 changed"
    with pytest.raises(RpcError):
        env.rpc("VideoLibrary.GetTVShows", {})  # the Kodi stub answers nothing


# ---- menu and entry points ----------------------------------------------------------------


def test_menu_asks_the_service_for_a_run(monkeypatch):
    builtins: list[str] = []
    shown: list[tuple[Any, ...]] = []
    monkeypatch.setattr(menu.xbmc, "executebuiltin", builtins.append)
    monkeypatch.setattr(
        menu.xbmcgui.Dialog, "notification", lambda self, *args, **kwargs: shown.append(args)
    )
    menu.run(["default.py", "run"])
    assert builtins == ["NotifyAll(service.resolutiontagger,RunNow)"]
    assert len(shown) == 1


def test_entry_points(monkeypatch):
    calls: list[Any] = []
    monkeypatch.setattr(runtime, "run_service", lambda: calls.append("service"))
    monkeypatch.setattr(menu, "run", lambda argv: calls.append("menu"))
    monkeypatch.setattr(widget, "run", lambda argv: calls.append("widget"))
    monkeypatch.setattr(entry, "run", lambda argv: calls.append("entry"))
    for name in ("service", "default"):
        runpy.run_path(str(FOLDER / f"{name}.py"), run_name="__main__")
        runpy.run_path(str(FOLDER / f"{name}.py"), run_name=name)
    assert calls == ["service", "entry"]


def test_default_py_serves_plugin_and_script(monkeypatch):
    calls: list[tuple[str, list[str]]] = []
    monkeypatch.setattr(widget, "run", lambda argv: calls.append(("widget", argv)))
    monkeypatch.setattr(menu, "run", lambda argv: calls.append(("menu", argv)))
    plugin_call = ["plugin://service.resolutiontagger/", "1", "?action=root"]
    entry.run(plugin_call)
    entry.run(["default.py", "run"])  # RunScript(service.resolutiontagger,run)
    entry.run([])
    assert calls == [("widget", plugin_call), ("menu", ["default.py", "run"]), ("menu", [])]


def test_manifest_and_settings_fit_together():
    manifest = (FOLDER / "addon.xml").read_text(encoding="utf-8")
    assert 'id="service.resolutiontagger"' in manifest
    for name in ("service.py", "default.py"):
        assert f'library="{name}"' in manifest
    # Kodi lists a video add-on only by its first extension point
    points = re.findall(r'<extension point="([^"]+)"', manifest)
    assert points[0] == "xbmc.python.pluginsource"
    assert set(points) >= {"xbmc.python.script", "xbmc.service", "xbmc.addon.metadata"}
    assert "<provides>video</provides>" in manifest
    settings = (FOLDER / "resources" / "settings.xml").read_text(encoding="utf-8")
    assert "RunScript(service.resolutiontagger,run)" in settings
    addon = FakeAddon()
    for key in addon.values:
        assert f'id="{key}"' in settings
    labels = {int(x) for x in re.findall(r'label="(\d+)"', settings)}
    used = labels | {runtime.MSG_CHANGED, runtime.MSG_LIBRARY_ERROR, runtime.MSG_FAILED}
    used.add(menu.MSG_STARTED)
    for _, label, description, icon in ROOT_FOLDERS:
        used |= {label, description}
        assert (FOLDER / "resources" / "media" / icon).is_file()
    for lang in ("de_de", "en_gb"):
        po = (
            FOLDER / "resources" / "language" / f"resource.language.{lang}" / "strings.po"
        ).read_text(encoding="utf-8")
        for string_id in used:
            assert f'msgctxt "#{string_id}"' in po, (lang, string_id)


# ---- widget cache -------------------------------------------------------------------------


def test_service_clears_the_widget_cache_when_the_library_changes():
    monitor = ScriptedMonitor(steps=4)
    rig = Rig(monitor, run_at_startup=False)
    rig.library.add(1, "A", [], [episode(1920, 1080)])

    def watched(m: ScriptedMonitor) -> None:
        m.onNotification("xbmc", runtime.LIBRARY_UPDATE, "{}")

    def settings(m: ScriptedMonitor) -> None:
        assert rig.cleared == 1
        m.onSettingsChanged()

    def scan(m: ScriptedMonitor) -> None:
        assert rig.cleared == 2
        m.onNotification("xbmc", runtime.SCAN_FINISHED, "")

    monitor.on_step = [watched, settings, scan]
    rig.service.run()
    assert rig.cleared == 4  # the scan itself, then the run that changed tags
    assert not monitor.pending


def test_a_run_without_changes_keeps_the_widget_cache():
    rig = Rig()
    rig.service.tag(manual=False)
    assert rig.cleared == 0
