"""Keep the browser open and connected: every decision, with stub probes and a fake clock."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import keep_open
from cdp_relay import Endpoint, PRIME_IDLE_S
from keep_open import ConnectionKeeper

FIRST, SECOND = Endpoint(9222, "/devtools/browser/first"), Endpoint(9222, "/devtools/browser/second")


class Refused(Exception):
    response = Mock(status_code=403)


class FakeBrowser:
    """Comes forward when opened or asked, as Chrome and Brave do."""

    def __init__(self, test):
        self.test = test
        self.running = None
        self.is_hidden = self.is_front = False
        self.window_count = 1
        self.opens = self.hides = 0

    def pid(self):
        return self.running

    def hidden(self):
        return self.is_hidden if self.running else None

    def frontmost(self):
        return self.is_front

    def windows(self):
        return self.window_count

    async def open(self):
        self.opens += 1
        if self.running is None:
            self.start()
        self.window_count = max(self.window_count, 1)
        self.is_hidden, self.is_front = False, True

    def hide(self):
        self.hides += 1
        self.is_hidden, self.is_front = True, False

    def start(self, pid=101, endpoint=FIRST):
        self.running, self.test.endpoint = pid, endpoint
        self.is_hidden = False

    def quit(self):
        self.running = None
        self.is_hidden = self.is_front = False
        self.test.held.open = False


class FakeHeld:
    def __init__(self, test):
        self.test = test
        self.open, self.endpoint, self.stale = False, None, False
        self.is_busy = False
        self.asked = 0
        self.error = None

    def busy(self):
        return self.is_busy

    async def prime(self):
        self.asked += 1
        self.test.browser.is_hidden, self.test.browser.is_front = False, True
        if self.error:
            raise self.error
        self.open, self.endpoint, self.stale = True, self.test.endpoint, False
        return True


class KeeperCase(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now, self.idle, self.reason, self.endpoint = 1000.0, 60.0, None, None
        self.held, self.browser = FakeHeld(self), FakeBrowser(self)
        self.keeper = self.new_keeper()

    def new_keeper(self):
        async def owner(endpoint):
            return self.browser.running
        return ConnectionKeeper(self.held, self.browser, lambda: self.endpoint, owner,
                                lambda: self.idle, lambda: self.reason, clock=lambda: self.now)

    async def ticks(self, *expected, step=1.0):
        for state in expected:
            self.assertEqual(await self.keeper.tick(), state)
            self.now += step

    async def connected(self):
        self.browser.start()
        await self.ticks("connected", "held")


class KeeperTests(KeeperCase):
    async def test_at_start_it_opens_connects_and_hides_the_browser(self):
        await self.ticks("closed")
        self.now += keep_open.START_AFTER_S
        await self.ticks("opening", "connected", "held")
        self.assertEqual((self.browser.opens, self.held.asked), (1, 1))
        self.assertTrue(self.browser.is_hidden)

    async def test_a_browser_you_have_open_is_connected_but_never_hidden(self):
        await self.connected()
        self.assertEqual((self.browser.opens, self.browser.hides, self.held.asked), (0, 0, 1))

    async def test_a_hidden_browser_is_hidden_again_after_the_prompt(self):
        self.browser.start()
        self.browser.is_hidden = True
        await self.ticks("connected", "held")
        self.assertTrue(self.browser.is_hidden)

    async def test_it_reopens_the_browser_after_you_quit_it(self):
        await self.connected()
        self.browser.quit()
        await self.ticks("closed")
        self.now += keep_open.REOPEN_AFTER_S - 2
        await self.ticks("closed", "opening", "connected")
        self.assertTrue(self.browser.is_hidden)

    async def test_a_browser_that_restarts_by_itself_is_not_opened_twice(self):
        await self.connected()
        self.browser.quit()
        await self.ticks("closed", "closed")
        self.browser.start(pid=202, endpoint=SECOND)
        await self.ticks("connected", "held")
        self.assertEqual((self.browser.opens, self.browser.hides), (0, 0))

    async def test_it_reconnects_after_a_drop(self):
        await self.connected()
        self.held.open = False
        await self.ticks("connected", "held")
        self.assertEqual(self.held.asked, 2)

    async def test_it_replaces_a_connection_marked_stale(self):
        await self.connected()
        self.held.stale = True
        await self.ticks("connected", "held")

    async def test_nothing_is_opened_or_asked_while_locked(self):
        self.reason = "locked"
        self.now += 100
        await self.ticks("blocked", "blocked")
        self.browser.start()
        await self.ticks("blocked", "blocked")
        self.assertEqual((self.browser.opens, self.held.asked), (0, 0))
        self.reason = None
        await self.ticks("connected")

    async def test_an_open_connection_is_left_alone_while_locked(self):
        await self.connected()
        self.reason = "locked"
        await self.ticks("held", "held")
        self.assertEqual(self.held.asked, 1)

    async def test_locking_during_the_prompt_is_not_a_failure(self):
        self.browser.start()
        async def prime():
            self.reason = "locked"
            raise TimeoutError
        self.held.prime = prime
        await self.ticks("blocked")
        self.assertEqual(self.keeper.failures, 0)

    async def test_it_waits_while_you_are_typing(self):
        self.now += 100
        self.idle = PRIME_IDLE_S - 0.1
        await self.ticks("input")
        self.browser.start()
        await self.ticks("input")
        self.assertEqual((self.browser.opens, self.held.asked), (0, 0))
        self.idle = PRIME_IDLE_S
        await self.ticks("connected")

    async def test_a_cancelled_prompt_is_not_repeated_until_the_browser_restarts(self):
        self.browser.start()
        self.held.error = Refused()
        await self.ticks("refused")
        self.now += 10000
        await self.ticks("refused", "refused")
        self.assertEqual(self.held.asked, 1)
        self.held.error = None
        self.browser.start(pid=202, endpoint=SECOND)
        await self.ticks("connected")

    async def test_other_failures_are_retried_less_and_less_often(self):
        self.browser.start()
        self.held.error = TimeoutError()
        waits, last = [], None
        for _ in range(4000):
            if await self.keeper.tick() == "failed":
                waits.append(self.now - last if last else 0)
                last = self.now
            self.now += 1
        self.assertEqual(waits[:6], [0, 30, 60, 120, 240, 480])
        self.assertEqual(waits[6:], [600] * len(waits[6:]))

    async def test_a_browser_without_a_window_gets_one_first(self):
        self.browser.start()
        self.browser.window_count = 0
        await self.ticks("opening-window", "connected")
        self.assertEqual(self.browser.opens, 1)
        self.assertTrue(self.browser.is_hidden)

    def on_another_desktop(self, hidden):
        """Full screen on a desktop that is not showing: no windows, and open() changes nothing."""
        self.browser.start()
        self.browser.is_hidden, self.browser.window_count = hidden, 0
        async def open():
            self.browser.opens += 1
        self.browser.open = open

    async def test_a_browser_on_another_desktop_is_connected_after_one_request_for_a_window(self):
        for hidden in (True, False):
            with self.subTest(hidden=hidden):
                self.setUp()
                self.on_another_desktop(hidden)
                await self.ticks("opening-window")
                self.now += keep_open.WINDOW_WAIT_S - 2
                await self.ticks("opening-window", "connected", "held")
                self.assertEqual((self.browser.opens, self.held.asked), (1, 1))
                self.assertEqual(self.browser.is_hidden, hidden)     # as you left it

    async def test_going_to_the_browsers_desktop_meanwhile_does_not_hide_it(self):
        self.on_another_desktop(hidden=False)
        await self.ticks("opening-window", "opening-window")
        self.browser.window_count, self.browser.is_front, self.idle = 1, True, 0.1
        await self.ticks("input", "input")
        self.idle = PRIME_IDLE_S
        await self.ticks("connected", "held")
        self.assertEqual(self.browser.hides, 0)

    async def test_a_failure_without_a_window_asks_for_one_again_before_the_retry(self):
        self.on_another_desktop(hidden=False)
        self.held.error = TimeoutError()
        await self.ticks("opening-window")
        self.now += keep_open.WINDOW_WAIT_S
        await self.ticks("failed", "waiting")
        self.now += keep_open.RETRY_FIRST_S
        await self.ticks("opening-window", "opening-window")
        self.assertEqual((self.browser.opens, self.held.asked), (2, 1))

    async def test_a_tab_opened_by_an_agent_does_not_leave_the_browser_on_screen(self):
        await self.connected()
        self.browser.hide()
        await self.ticks("held")
        self.browser.is_hidden = False
        self.reason = "locked"                   # hiding works while locked too
        await self.ticks("held")
        self.assertTrue(self.browser.is_hidden)

    async def test_a_browser_you_bring_back_stays(self):
        await self.connected()
        self.browser.hide()
        await self.ticks("held")
        self.browser.is_hidden, self.browser.is_front = False, True
        await self.ticks("held")
        self.browser.is_front = False            # you switch to another app
        await self.ticks("held", "held")
        self.assertFalse(self.browser.is_hidden)

    async def test_no_answer_about_hidden_changes_nothing(self):
        await self.connected()
        self.browser.hide()
        await self.ticks("held")
        hides = self.browser.hides
        self.browser.hidden = lambda: None
        await self.ticks("held")
        self.assertEqual(self.browser.hides, hides)

    async def test_a_browser_that_does_not_appear_is_not_opened_every_second(self):
        async def nothing():
            self.browser.opens += 1
        self.browser.open = nothing
        self.now += 100
        await self.ticks("opening", "closed", "closed")
        self.now += keep_open.OPEN_AGAIN_S
        await self.ticks("opening")
        self.assertEqual(self.browser.opens, 2)

    async def test_without_an_endpoint_the_browser_is_still_hidden(self):
        self.now += 100
        await self.ticks("opening")
        self.endpoint = None                     # Remote Debugging is off
        await self.ticks("starting")
        self.now += keep_open.HIDE_AFTER_S
        await self.ticks("starting")
        self.assertTrue(self.browser.is_hidden)
        self.assertEqual(self.held.asked, 0)

    async def test_a_client_that_connected_first_is_not_competed_with(self):
        self.browser.start()
        self.held.is_busy = True
        await self.ticks("busy")
        self.held.open, self.held.endpoint = True, FIRST
        await self.ticks("held")
        self.assertEqual(self.held.asked, 0)


class ProblemTests(KeeperCase):
    """When the user should hear about it; see alerts.RELAY_PROBLEMS."""

    async def test_a_cancelled_prompt_is_reported_at_once_until_the_browser_restarts(self):
        self.browser.start()
        self.held.error = Refused()
        await self.ticks("refused")
        self.assertEqual(self.keeper.problem, "cancelled")
        self.reason = "locked"
        await self.ticks("blocked")
        self.assertEqual(self.keeper.problem, "cancelled")
        self.reason = self.held.error = None
        self.browser.quit()
        await self.ticks("closed")
        self.assertEqual(self.keeper.problem, "")

    async def test_a_connection_that_keeps_failing_is_reported_after_five_minutes(self):
        self.browser.start()
        self.held.error = OSError("no")
        await self.keeper.tick()
        self.now += keep_open.UNREACHABLE_S - 1
        await self.keeper.tick()
        self.assertEqual(self.keeper.problem, "")
        self.now += 1
        await self.keeper.tick()
        self.assertEqual(self.keeper.problem, "unreachable")
        self.held.error = None
        self.now += keep_open.RETRY_MAX_S
        await self.ticks("connected")
        self.assertEqual(self.keeper.problem, "")

    async def test_remote_debugging_that_is_off_is_reported_too(self):
        self.browser.start(endpoint=None)
        await self.ticks("starting")
        self.now += keep_open.UNREACHABLE_S
        await self.ticks("starting")
        self.assertEqual(self.keeper.problem, "unreachable")

    async def test_time_spent_locked_does_not_count(self):
        self.browser.start(endpoint=None)
        await self.ticks("starting")
        self.reason = "locked"
        await self.ticks("blocked", step=keep_open.UNREACHABLE_S * 3)
        self.reason = None
        await self.ticks("starting")
        self.assertEqual(self.keeper.problem, "")


if __name__ == "__main__":
    unittest.main()
