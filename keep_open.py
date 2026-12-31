"""Keep the browser running, connected and out of the way (macOS, off by default).

One tick() a second decides the next step. Every probe is passed in, so the
decisions can be tested without a Mac, a browser or a prompt.
"""
from __future__ import annotations

import time

from cdp_relay import LOGGER, PRIME_IDLE_S

START_AFTER_S = 5.0      # after Yes, Dev starts, let macOS reopen the browser itself first
REOPEN_AFTER_S = 30.0    # after the browser quits; an update or a restart is back sooner
OPEN_AGAIN_S = 60.0      # between attempts to open a browser that does not appear
WINDOW_WAIT_S = 5.0      # for a running browser that shows no window to open one
HIDE_AFTER_S = 20.0      # hide a browser we opened even if it never offers an endpoint
RETRY_FIRST_S = 30.0     # after a failed connection, doubling up to ...
RETRY_MAX_S = 600.0
UNREACHABLE_S = 300.0    # without a connection for this long, tell the user


def _refused(exc):
    """Whether the browser answered no, which is what Cancel on the prompt does."""
    return getattr(getattr(exc, "response", None), "status_code", None) == 403


class ConnectionKeeper:
    """Open the browser, hold its connection, and put both back when they go.

    Nothing is opened or asked while blocked() gives a reason (a locked Mac), nor
    within PRIME_IDLE_S of keyboard or mouse input: the browser comes forward to
    ask, and a Space typed into the prompt presses Cancel. A cancelled prompt is
    not repeated until the browser restarts.

    The browser is hidden, never closed, after we opened it or when it was hidden
    before it asked: it needs a window to accept a connection. macOS reports no
    windows for one that is full screen on another desktop, so if asking for a
    window brings none, there is one we cannot see, and we connect. A hidden browser
    that an agent's new tab brings back is hidden again, unless you are in it.

    @param held - The relay's held connection.
    @param browser - pid(), hidden(), frontmost(), windows(), async open(), hide().
    @param endpoint - The browser's current debugging endpoint, or None.
    @param owner_pid - Async: the pid listening on that endpoint, or None.
    @param idle_seconds - Seconds since the last keyboard or mouse input.
    @param blocked - Why no connection can be approved now, or None.
    """

    def __init__(self, held, browser, endpoint, owner_pid, idle_seconds, blocked, clock=time.monotonic):
        self.held = held
        self.browser = browser
        self.endpoint = endpoint
        self.owner_pid = owner_pid
        self.idle_seconds = idle_seconds
        self.blocked = blocked
        self.clock = clock
        self.pid = None
        self.gone_since = clock() - REOPEN_AFTER_S + START_AFTER_S
        self.open_again_at = 0.0
        self.opened_at = None        # we opened it, and have not hidden it yet
        self.was_hidden = False
        self.said = None
        self.problem = ""            # for the user; see alerts.RELAY_PROBLEMS
        self.failing_since = None
        self.reset()

    def reset(self):
        """Forget what the previous browser process answered."""
        self.refused = False
        self.failures = 0
        self.retry_at = 0.0
        self.window_asked_at = None  # a window was asked for, since the last attempt to connect

    async def tick(self):
        """One look. Returns what it decided, for the log and the tests."""
        state = await self.step()
        if state != self.said and state in ("blocked", "opening", "refused", "connected"):
            LOGGER.info("Keep open: %s", {
                "blocked": "waiting for the Mac to be unlocked",
                "opening": "opening the browser",
                "refused": "the prompt was cancelled; not asking again until the browser restarts",
                "connected": "connected"}[state])
        self.said = state
        self.judge(state)
        return state

    def judge(self, state):
        """Decide whether the user should hear about it.

        Typing and retries keep the last answer. A locked Mac only stops the clock, or
        every unlock would report the same problem again.
        """
        if state in ("held", "connected", "closed", "opening"):
            self.problem = ""
        if state in ("held", "connected", "closed", "opening", "blocked"):
            self.failing_since = None
        elif state in ("failed", "starting") and self.failing_since is None:
            self.failing_since = self.clock()
        if state == "refused":
            self.problem = "cancelled"
        elif self.failing_since is not None and self.clock() - self.failing_since >= UNREACHABLE_S:
            self.problem = "unreachable"

    async def step(self):
        now = self.clock()
        pid = self.browser.pid()
        if pid != self.pid:
            if pid is None:
                self.gone_since = now
                self.was_hidden = False
            self.pid = pid
            self.reset()
        if pid is not None:
            self.keep_hidden()
        current = self.endpoint()
        if (pid is not None and self.held.open and self.held.endpoint == current
                and not getattr(self.held, "stale", False)):
            self.settle()            # a client may have connected first
            return "held"
        if self.blocked():
            return "blocked"
        if pid is None:
            return await self.reopen(now)
        if self.held.busy():
            return "busy"
        if current is None or await self.owner_pid(current) != pid:
            if self.opened_at is not None and now - self.opened_at >= HIDE_AFTER_S:
                self.settle()
            return "starting"
        if self.refused:
            return "refused"
        if now < self.retry_at:
            return "waiting"
        if self.idle_seconds() < PRIME_IDLE_S:
            return "input"
        asked = self.window_asked_at
        if self.browser.windows() == 0:
            if asked is None:
                self.window_asked_at = now
                await self.browser.open()
            if asked is None or now - asked < WINDOW_WAIT_S:
                return "opening-window"
        elif asked is not None and self.idle_seconds() >= now - asked:
            self.opened_at = now     # it opened for us; with input since, you went to it
        return await self.connect()

    async def reopen(self, now):
        if now - self.gone_since < REOPEN_AFTER_S or now < self.open_again_at:
            return "closed"
        if self.idle_seconds() < PRIME_IDLE_S:
            return "input"
        self.open_again_at = now + OPEN_AGAIN_S
        self.opened_at = now         # it comes forward
        await self.browser.open()
        return "opening"

    async def connect(self):
        self.window_asked_at = None
        if self.browser.hidden():
            self.opened_at = self.clock()        # the prompt shows it; hide it again
        try:
            opened = await self.held.prime()
        except Exception as exc:
            if self.blocked():
                return "blocked"
            self.settle()
            if _refused(exc):
                self.refused = True
                return "refused"
            self.retry_at = self.clock() + min(RETRY_FIRST_S * 2 ** self.failures, RETRY_MAX_S)
            self.failures += 1
            LOGGER.warning("Keep open: could not connect: %s", exc or type(exc).__name__)
            return "failed"
        self.failures = 0
        self.settle()
        return "connected" if opened else "busy"

    def settle(self):
        """Hide the browser if it is only on screen because of us."""
        if self.opened_at is not None:
            self.opened_at = None
            self.browser.hide()
            self.was_hidden = True

    def keep_hidden(self):
        hidden = self.browser.hidden()
        if hidden is None:
            return                   # no answer is not a change
        if self.was_hidden and not hidden and not self.browser.frontmost():
            self.browser.hide()
        else:
            self.was_hidden = hidden
