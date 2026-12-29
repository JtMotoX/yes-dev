"""No new browser connection while nothing can approve it, such as on a locked Mac."""
import asyncio
import unittest
from unittest.mock import patch

import test_cdp_relay_hold
from test_cdp_relay_hold import HeldRelayFixture
from cdp_multiplex import MultiplexRelay
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

REASON = "The Mac is locked"


class BlockedTests(HeldRelayFixture):
    relay_class = MultiplexRelay

    async def asyncSetUp(self):
        with patch.object(test_cdp_relay_hold, "Relay", self.relay_class):
            await super().asyncSetUp()
        self.reason = None
        self.relay.blocked = lambda: self.reason

    async def discovery(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.relay.port)
        writer.write(f"GET /json/version HTTP/1.1\r\nHost: 127.0.0.1:{self.relay.port}\r\n\r\n".encode())
        await writer.drain()
        line = (await asyncio.wait_for(reader.readline(), 2)).decode().strip()
        writer.close()
        return line

    async def test_a_new_connection_is_refused_at_once_and_never_reaches_the_browser(self):
        self.reason = REASON
        self.assertEqual(await self.discovery(), f"HTTP/1.1 503 {REASON}")
        with self.assertRaises(InvalidStatus) as refused:
            await connect(self.url, proxy=None)
        self.assertEqual(refused.exception.response.reason_phrase, REASON)
        with self.assertRaisesRegex(RuntimeError, REASON):
            await self.relay.establish()
        self.assertEqual((self.chrome.connections, self.focus.calls), (0, 0))

    async def test_it_connects_again_once_unblocked(self):
        self.reason = REASON
        await self.discovery()
        self.reason = None
        self.assertEqual(await self.discovery(), "HTTP/1.1 200 OK")
        ws = await self.client()
        self.assertIn("result", await self.call(ws, "Test.echo"))


class SharedWhileBlockedTests(BlockedTests):
    async def test_new_clients_share_a_connection_that_is_already_open(self):
        a = await self.client()
        await self.call(a, "Test.echo")
        self.reason = REASON
        self.assertEqual(await self.discovery(), "HTTP/1.1 200 OK")
        b = await self.client()
        self.assertEqual((await self.call(b, "Test.echo", {"v": 1}))["result"]["echo"], {"v": 1})
        self.assertEqual(self.chrome.connections, 1)

    async def test_failed_cleanup_keeps_the_connection_until_unblocked(self):
        a = await self.client()
        await self.call(a, "Test.echo")
        self.reason = REASON
        self.chrome.refuse = lambda m, p: {"code": -1, "message": "no"} if m == "Target.detachFromTarget" else None
        await a.close()
        await self.eventually(lambda: self.relay.stale)
        self.assertTrue(self.relay.open)
        self.chrome.refuse = lambda m, p: None
        b = await self.client()
        self.assertIn("result", await self.call(b, "Test.echo"))
        self.assertEqual(self.chrome.connections, 1)
        # Unblocked, it is replaced as soon as no client is using it.
        self.reason = None
        c = await self.client()
        self.assertIn("result", await self.call(c, "Test.echo"))
        self.assertEqual(self.chrome.connections, 1)
        await b.close()
        await c.close()
        await self.eventually(lambda: not self.relay.clients)
        d = await self.client()
        self.assertIn("result", await self.call(d, "Test.echo"))
        self.assertEqual(self.chrome.connections, 2)
        self.assertFalse(self.relay.stale)

    async def test_a_lost_attachment_does_not_cut_off_the_other_client(self):
        a = await self.client()
        await self.call(a, "Test.echo")
        self.reason = REASON
        self.chrome.ignore = lambda m, p: m == "Target.attachToBrowserTarget"
        b = await self.client()
        await asyncio.wait_for(b.wait_closed(), 7)
        self.chrome.ignore = lambda m, p: False
        self.assertIn("result", await self.call(a, "Test.echo"))
        self.assertEqual(self.chrome.connections, 1)

    async def test_failed_cleanup_still_retires_it_when_nothing_is_blocked(self):
        a = await self.client()
        await self.call(a, "Test.echo")
        self.chrome.refuse = lambda m, p: {"code": -1, "message": "no"} if m == "Target.detachFromTarget" else None
        await a.close()
        await self.eventually(lambda: self.relay.upstream is None)


class SequentialBlockedTests(BlockedTests):
    """The relay without sharing at the same time, used before Python 3.11."""
    relay_class = test_cdp_relay_hold.Relay

    async def test_a_held_connection_is_lent_but_no_second_one_is_opened(self):
        await self.relay.held.prime()
        self.reason = REASON
        self.assertEqual(await self.discovery(), "HTTP/1.1 200 OK")
        a = await self.client()
        self.assertIn("result", await self.call(a, "Test.echo"))
        self.assertEqual(await self.discovery(), f"HTTP/1.1 503 {REASON}")
        self.assertEqual(self.chrome.connections, 1)


if __name__ == "__main__":
    unittest.main()
