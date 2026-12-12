"""default.py serves the plugin and RunScript: Kodi starts the library of the first extension
point (the plugin) for both, so the call itself says which one is meant."""

from __future__ import annotations

PLUGIN_PREFIX = "plugin://"


def is_plugin_call(argv: list[str]) -> bool:
    return bool(argv) and argv[0].startswith(PLUGIN_PREFIX)


def run(argv: list[str]) -> None:
    if is_plugin_call(argv):
        from . import widget

        widget.run(argv)
    else:
        from . import menu

        menu.run(argv)
