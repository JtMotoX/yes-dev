"""Let the first click in a background browser window reach the page (macOS, off by default).

macOS hands the first click on an inactive window to the app, and Chromium drops it
unless a debugger is attached to the tab. So stay attached to the tab each window
shows, through the held connection. Checked with version 159.
"""
from __future__ import annotations

import time

from websockets.exceptions import ConnectionClosed

from cdp_relay import LOGGER

# The tab itself, not the page in it. Nothing then runs in the page, and the browser
# may still unload the tab to save memory; attached to the page, it would not.
TABS = [{"type": "tab", "exclude": False}, {"exclude": True}]
RETRY_S = 30.0      # after the browser did not answer


class FirstClick:
    """Attach to the active tab of every window, and let go of the others.

    One tick() a second, because the browser does not announce a change of tab. Only
    active tabs: attaching to one that is not loaded would load it. Set enabled to turn it
    on or off over the connection that is already open.
    """

    def __init__(self, relay, enabled=True, clock=time.monotonic):
        self.relay = relay
        self.enabled = enabled
        self.clock = clock
        self.warned = False
        self.reported = None
        self.reset(None)

    def reset(self, upstream):
        self.upstream = upstream     # the sessions end with their connection
        self.sessions = {}           # tab -> our session
        self.refused = {}            # tab -> when to ask again
        self.retry_at = 0.0

    async def tick(self):
        relay = self.relay
        if relay.upstream is not self.upstream:
            self.reset(relay.upstream)
        if ((self.enabled or self.sessions) and relay.open and not relay.blocked()
                and self.clock() >= self.retry_at):
            try:
                await self.follow()
            except (TimeoutError, RuntimeError, ConnectionClosed) as exc:
                self.retry_at = self.clock() + RETRY_S
                LOGGER.warning("First click: %s", exc or type(exc).__name__)
        on = relay.open and bool(self.sessions)
        if on != self.reported:
            self.reported = on
            relay.status(first_click=on)

    async def call(self, method, params):
        if self.relay.upstream is not self.upstream:
            raise RuntimeError("the browser connection changed")
        return await self.relay.send_call(method, params)

    async def follow(self):
        tabs = {tab["targetId"]: tab for tab in
                (await self.call("Target.getTargets", {"filter": TABS})).get("targetInfos", ())}
        if tabs and self.enabled and not self.warned and not any("embedderData" in tab for tab in tabs.values()):
            self.warned = True
            LOGGER.warning("First click: this browser is too old to say which tabs are active")
        active = {target for target, tab in tabs.items()
                  if self.enabled and (tab.get("embedderData") or {}).get("tabActive")}
        now = self.clock()
        self.refused = {target: at for target, at in self.refused.items() if target in active and now < at}
        for target in active - self.refused.keys():
            if target in self.sessions and tabs[target].get("attached"):
                continue
            try:
                attached = await self.call("Target.attachToTarget", {"targetId": target, "flatten": True})
                self.sessions[target] = attached["sessionId"]
            except RuntimeError:
                self.sessions.pop(target, None)
                self.refused[target] = now + RETRY_S     # closed just now, or off limits
        for target in self.sessions.keys() - active:
            session = self.sessions.pop(target)
            if target in tabs:
                try:
                    await self.call("Target.detachFromTarget", {"sessionId": session})
                except RuntimeError:
                    pass                        # it closed just now
