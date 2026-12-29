"""Entry point of YesDev.app: the menu-bar app, or one of its helpers.

Run from source, each helper is a script given to Python. An app bundle has no
Python command to give it to, so the app starts itself again with --helper NAME.
macOS then counts every helper as YesDev, for permissions and in the menu bar
list, instead of as the Python that runs it.
"""
from __future__ import annotations

import importlib
import sys

HELPERS = ("watcher_mac", "relay_mac", "focus_guard_mac", "early_focus_guard_mac",
           "puffs_mac", "burst_dialog")


def main() -> int:
    name = "yes_dev_mac"
    if sys.argv[1:2] == ["--helper"]:
        name = sys.argv[2] if len(sys.argv) > 2 else ""
        if name not in HELPERS:
            print(f"unknown helper: {name!r}", file=sys.stderr)
            return 2
        sys.argv = [name, *sys.argv[3:]]
    return importlib.import_module(name).main() or 0


if __name__ == "__main__":
    sys.exit(main())
