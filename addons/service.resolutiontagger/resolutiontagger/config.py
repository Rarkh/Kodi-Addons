"""Settings of the add-on as one value object."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .logic import (
    ALL,
    DEFAULT_NAMES,
    HD,
    HIGHEST,
    MAJORITY,
    SD,
    UHD,
    Rules,
    Thresholds,
    parse_names,
)

SETTING_HISTORY = "tag_history"  # hidden: tag names used before, removed after a rename
NAME_SETTINGS = {UHD: "tag_uhd", HD: "tag_hd", SD: "tag_sd"}


@dataclass(frozen=True)
class Config:
    rules: Rules
    run_at_startup: bool
    startup_delay: int
    notify: bool
    debug: bool
    widget_limit: int = 25
    ignore_specials: bool = True
    respect_gaps: bool = False
    cache_seconds: int = 30
    thumb_as_fanart: bool = True


def _positive(addon: Any, key: str, fallback: int) -> int:
    value = addon.getSettingInt(key)
    return value if value > 0 else fallback


def load_config(addon: Any) -> Config:
    names = {
        cls: addon.getSettingString(key).strip() or DEFAULT_NAMES[cls]
        for cls, key in NAME_SETTINGS.items()
    }
    mode = addon.getSettingInt("mixed_mode")
    defaults = Thresholds()
    thresholds = Thresholds(
        uhd_width=_positive(addon, "uhd_width", defaults.uhd_width),
        uhd_height=_positive(addon, "uhd_height", defaults.uhd_height),
        hd_width=_positive(addon, "hd_width", defaults.hd_width),
        hd_height=_positive(addon, "hd_height", defaults.hd_height),
    )
    return Config(
        rules=Rules(
            thresholds=thresholds,
            names=names,
            mode=mode if mode in (MAJORITY, ALL, HIGHEST) else MAJORITY,
            previous=parse_names(addon.getSettingString(SETTING_HISTORY)),
        ),
        run_at_startup=addon.getSettingBool("run_at_startup"),
        startup_delay=max(0, addon.getSettingInt("startup_delay")),
        notify=addon.getSettingBool("notify"),
        debug=addon.getSettingBool("debug"),
        widget_limit=_positive(addon, "widget_limit", 25),
        ignore_specials=addon.getSettingBool("ignore_specials"),
        respect_gaps=addon.getSettingBool("respect_gaps"),
        cache_seconds=max(0, addon.getSettingInt("cache_seconds")),
        thumb_as_fanart=addon.getSettingBool("thumb_as_fanart"),
    )
