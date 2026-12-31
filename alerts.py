"""What needs the user, and how urgently. The macOS menu-bar app shows it.

Gold: YesDev is paused, or something is worth a look. Red: it cannot do its job until
the user fixes something. Whatever recovers by itself, such as one failed connection,
is no alert: each one has to last, or repeat, before it counts.
"""
from __future__ import annotations

from collections import deque
import time
from typing import NamedTuple

GOLD, RED = "gold", "red"

REPEATS = 3              # an engine or relay has stopped by itself this often ...
REPEAT_WINDOW_S = 60.0   # ... within this time
PROMPT_STUCK_S = 30.0    # the engine has failed on a prompt for this long
PROMPT_GONE_S = 15.0     # and has not mentioned one for this long, so it is gone
SETTLE_S = 5.0           # a permission has been missing for this long


class Alert(NamedTuple):
    key: str
    level: str
    text: str            # one line in Settings and in the menu
    fix: str = ""        # what the button in Settings does; see YesDev.on_fix


PAUSED = Alert("paused", GOLD, "Paused")         # the app words this one itself
SETTINGS_LOST = Alert("settings-lost", RED, "Settings could not be read, so approval is off")
UNTRUSTED = Alert("untrusted", RED, "Permission missing: nothing can be approved")
ENGINE = Alert("engine", RED, "The approval engine keeps stopping", "log")
RELAY = Alert("relay", RED, "Fast focus cannot start", "relay-log")
FOLDER = Alert("folder", RED, "macOS blocks access to the browser's data", "folder")
PROMPT = Alert("prompt", GOLD, "A browser prompt is waiting for your answer")
CANCELLED = Alert("cancelled", GOLD, "Connection cancelled: restart the browser to retry")
UNREACHABLE = Alert("unreachable", GOLD, "Cannot connect: is Remote Debugging on?", "relay-log")
UNSAVED = Alert("unsaved", GOLD, "Settings could not be saved")

# What the relay reports in its status file; see relay_mac.run.
RELAY_PROBLEMS = {alert.key: alert for alert in (FOLDER, CANCELLED, UNREACHABLE)}


class Health:
    """Collects what went wrong, and turns it into the alerts that apply now."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.stops = {"engine": deque(), "relay": deque()}
        self.prompt_since = self.prompt_last = None
        self.untrusted_since = None
        self.settings_lost = self.unsaved = False

    def stopped(self, helper: str) -> None:
        """A helper stopped, or did not start, without being told to."""
        self.stops[helper].append(self.clock())

    def forget(self, helper: str) -> None:
        self.stops[helper].clear()

    def keeps_stopping(self, helper: str) -> bool:
        stops = self.stops[helper]
        while stops and self.clock() - stops[0] > REPEAT_WINDOW_S:
            stops.popleft()
        return len(stops) >= REPEATS

    def read_log(self, lines) -> None:
        """The engine retries a prompt it cannot approve, and logs each attempt."""
        for line in lines:
            if "[ACTION]" in line:
                self.prompt_since = None
            elif ("[ERROR]" in line and "FAILED: sheet" in line) or ("[WARN]" in line and "no button matched" in line):
                now = self.clock()
                if self.prompt_since is None or now - self.prompt_last > PROMPT_GONE_S:
                    self.prompt_since = now
                self.prompt_last = now

    def prompt_stuck(self) -> bool:
        return (self.prompt_since is not None and self.clock() - self.prompt_last <= PROMPT_GONE_S
                and self.prompt_last - self.prompt_since >= PROMPT_STUCK_S)

    def alerts(self, paused: bool, enabled: bool, trusted: bool, relay_problem: str = "") -> list[Alert]:
        """Everything that applies now, the most urgent first."""
        approving = enabled and not paused
        if trusted or not approving:
            self.untrusted_since = None
        elif self.untrusted_since is None:
            self.untrusted_since = self.clock()
        if enabled:
            self.settings_lost = False       # the user has turned approval back on
        found = []
        if self.settings_lost:
            found.append(SETTINGS_LOST)
        if paused:
            found.append(PAUSED)
        if approving:
            if self.untrusted_since is not None and self.clock() - self.untrusted_since >= SETTLE_S:
                found.append(UNTRUSTED)
            if self.keeps_stopping("engine"):
                found.append(ENGINE)
            if self.keeps_stopping("relay"):
                found.append(RELAY)
            if relay_problem in RELAY_PROBLEMS:
                found.append(RELAY_PROBLEMS[relay_problem])
            if self.prompt_stuck():
                found.append(PROMPT)
        if self.unsaved:
            found.append(UNSAVED)
        return sorted(found, key=lambda alert: alert.level != RED)
