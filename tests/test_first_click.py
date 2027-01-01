"""Staying attached to the tab each window shows, over a real loopback connection."""
import unittest
from unittest.mock import patch

from test_cdp_relay_hold import HeldRelayFixture
import test_cdp_relay_hold
from cdp_multiplex import MultiplexRelay
from first_click import RETRY_S, FirstClick


class FirstClickTests(HeldRelayFixture):
    async def asyncSetUp(self):
        with patch.object(test_cdp_relay_hold, "Relay", MultiplexRelay):
            await super().asyncSetUp()
        self.now = 1000.0
        self.clicks = FirstClick(self.relay, clock=lambda: self.now)
        self.tabs = {}               # tab -> active, as the browser would report them
        self.attached = {}           # session -> tab
        send_call = self.relay.send_call

        async def browser(method, params, *args, **kwargs):
            result = await send_call(method, params, *args, **kwargs)
            if method == "Target.getTargets":
                return {"targetInfos": [
                    {"targetId": tab, "type": "tab", "attached": tab in self.attached.values(),
                     **({} if active is None else {"embedderData": {"tabActive": active}})}
                    for tab, active in self.tabs.items()]}
            if method == "Target.attachToTarget":
                self.attached[result["sessionId"]] = params["targetId"]
            elif method == "Target.detachFromTarget":
                self.attached.pop(params["sessionId"], None)
            return result
        patcher = patch.object(self.relay, "send_call", browser)
        patcher.start()
        self.addCleanup(patcher.stop)

    def count(self, method):
        return sum(called == method for _, called, _ in self.chrome.received)

    def reports(self):
        return [status["first_click"] for status in self.statuses if "first_click" in status]

    async def test_only_the_active_tab_of_each_window_is_attached(self):
        await self.relay.prime()
        self.tabs = {"front": True, "unloaded": False, "other window": True}
        await self.clicks.tick()
        self.assertEqual(set(self.attached.values()), {"front", "other window"})
        await self.clicks.tick()
        self.assertEqual(self.count("Target.attachToTarget"), 2)     # once each
        request = next(params for _, method, params in self.chrome.received if method == "Target.getTargets")
        self.assertEqual(request["filter"][0], {"type": "tab", "exclude": False})

    async def test_it_follows_a_switch_of_tabs_and_lets_go_of_the_old_one(self):
        await self.relay.prime()
        self.tabs = {"a": True, "b": False}
        await self.clicks.tick()
        self.tabs = {"a": False, "b": True}
        await self.clicks.tick()
        self.assertEqual(list(self.attached.values()), ["b"])

    async def test_turning_it_off_and_on_works_over_the_same_connection(self):
        await self.relay.prime()
        self.tabs = {"a": True}
        await self.clicks.tick()
        self.clicks.enabled = False
        await self.clicks.tick()
        self.assertEqual(self.attached, {})
        asked = self.count("Target.getTargets")
        await self.clicks.tick()
        self.assertEqual(self.count("Target.getTargets"), asked)     # off costs nothing
        self.clicks.enabled = True
        await self.clicks.tick()
        self.assertEqual(list(self.attached.values()), ["a"])
        self.assertEqual((self.reports(), self.chrome.connections), ([True, False, True], 1))

    async def test_a_closed_tab_is_forgotten_without_asking(self):
        await self.relay.prime()
        self.tabs = {"a": True}
        await self.clicks.tick()
        self.tabs = {}
        await self.clicks.tick()
        self.assertEqual((self.clicks.sessions, self.count("Target.detachFromTarget")), ({}, 0))
        self.assertEqual(self.reports(), [True, False])

    async def test_a_session_the_browser_ended_is_replaced(self):
        await self.relay.prime()
        self.tabs = {"a": True}
        await self.clicks.tick()
        self.attached.clear()
        await self.clicks.tick()
        self.assertEqual(list(self.attached.values()), ["a"])

    async def test_a_tab_that_is_off_limits_is_not_asked_every_second(self):
        await self.relay.prime()
        self.chrome.refuse = lambda method, params: (
            {"code": -32000, "message": "Not allowed"} if params.get("targetId") == "private" else None)
        self.tabs = {"private": True, "a": True}
        for _ in range(3):
            await self.clicks.tick()
        self.assertEqual(list(self.attached.values()), ["a"])
        self.assertEqual(self.count("Target.attachToTarget"), 2)
        self.now += RETRY_S
        await self.clicks.tick()
        self.assertEqual(self.count("Target.attachToTarget"), 3)

    async def test_it_never_opens_a_connection_and_does_nothing_while_locked(self):
        self.tabs = {"a": True}
        await self.clicks.tick()
        self.assertEqual((self.chrome.connections, self.reports()), (0, [False]))
        await self.relay.prime()
        self.relay.blocked = lambda: "locked"
        await self.clicks.tick()
        self.assertEqual(self.attached, {})

    async def test_a_new_connection_starts_over(self):
        await self.relay.prime()
        self.tabs = {"a": True}
        await self.clicks.tick()
        await self.relay.retire()
        self.attached.clear()
        await self.clicks.tick()
        await self.relay.prime()
        await self.clicks.tick()
        self.assertEqual(list(self.attached.values()), ["a"])
        self.assertEqual(self.reports(), [True, False, True])

    async def test_a_browser_that_does_not_answer_is_left_alone_for_a_while(self):
        await self.relay.prime()
        with patch.object(self.relay, "send_call", side_effect=TimeoutError) as asked, \
             self.assertLogs("yesdev.relay", "WARNING"):
            await self.clicks.tick()
            await self.clicks.tick()
            self.assertEqual(asked.call_count, 1)
            self.now += RETRY_S
            await self.clicks.tick()
            self.assertEqual(asked.call_count, 2)

    async def test_a_browser_that_does_not_say_which_tabs_are_active_is_logged_once(self):
        await self.relay.prime()
        self.tabs = {"a": None}
        with self.assertLogs("yesdev.relay", "WARNING") as logged:
            await self.clicks.tick()
            await self.clicks.tick()
        self.assertEqual((len(logged.output), self.attached), (1, {}))

    async def test_clients_keep_working_and_never_see_it(self):
        client = await self.client()
        await self.call(client, "Test.echo")
        self.tabs = {"a": True}
        await self.clicks.tick()
        ours = next(iter(self.attached))
        self.assertIn("error", await self.call(client, "Target.detachFromTarget", {"sessionId": ours}))
        reply = await self.call(client, "Test.echo", {"value": 1})       # the very next message
        self.assertEqual(reply["result"]["echo"], {"value": 1})
        await client.close()
        await self.eventually(lambda: not self.relay.clients)
        await self.clicks.tick()
        self.assertEqual((list(self.attached), self.chrome.connections), ([ours], 1))


if __name__ == "__main__":
    unittest.main()
