"""The early-focus helper sleeps until something happens: run-loop wiring checks.

These use a real run loop and real Unix sockets, but no browser, no app
activation and no input. The helper's old loop woke 200 times a second to poll
its control socket; these pin the event-driven replacement.
"""
import json
from pathlib import Path
import socket
import sys
import tempfile
import time
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import early_focus_guard_mac as early
from focus_protocol import AppIdentity, ArmGate
from Foundation import NSDate, NSDefaultRunLoopMode, NSRunLoop


def run_until(condition, seconds=1.0):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        NSRunLoop.currentRunLoop().runMode_beforeDate_(
            NSDefaultRunLoopMode, NSDate.dateWithTimeIntervalSinceNow_(0.05))
    return condition()


class Hooks:
    """The two watch hooks, wired to real run-loop sources as the helper does."""

    def __init__(self, server_ref):
        self.server_ref = server_ref
        self.opened, self.closing = [], []
        self.client_watch = None
        self.client_callbacks = 0

    def client_opened(self, sock):
        self.opened.append(sock.fileno())
        def read():
            self.client_callbacks += 1
            self.server_ref().read_pending()
        self.client_watch = early.FdWatch(sock.fileno(), read)

    def client_closing(self, sock):
        self.closing.append(sock.fileno())
        if self.client_watch is not None:
            self.client_watch.close()
            self.client_watch = None


class RunLoopControlTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="ydev-", dir="/tmp")
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "c.sock"
        self.messages, self.drops = [], []
        self.hooks = Hooks(lambda: self.server)
        self.server = early.ControlServer(self.path, "t", self.handle,
                                          lambda: self.drops.append(True), watch=self.hooks)
        self.listen_watch = early.FdWatch(self.server.listener.fileno(), self.server.accept_pending)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.listen_watch.close()
        self.server.close()

    def handle(self, message):
        self.messages.append(message["op"])
        return {"request_id": message["request_id"], "status": "ok"}

    def frame(self, op, request_id=None):
        return (json.dumps({"op": op, "token": "t", "request_id": request_id or str(uuid.uuid4())})
                + "\n").encode()

    def connect(self):
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(1)
        client.connect(str(self.path))
        self.addCleanup(client.close)
        return client

    def test_accept_and_message_are_serviced_by_the_run_loop_alone(self):
        client = self.connect()
        self.assertTrue(run_until(lambda: self.hooks.opened), "accept was not serviced")
        client.sendall(self.frame("ARM"))
        self.assertTrue(run_until(lambda: self.messages == ["ARM"]), "message was not serviced")
        self.assertEqual(json.loads(client.recv(4096))["status"], "ok")

    def test_two_lines_in_one_read_are_both_handled(self):
        client = self.connect()
        request_id = str(uuid.uuid4())
        client.sendall(self.frame("ARM", request_id) + self.frame("DONE", request_id))
        self.assertTrue(run_until(lambda: self.messages == ["ARM", "DONE"]))

    def test_disconnect_closes_the_watch_before_the_socket(self):
        client = self.connect()
        self.assertTrue(run_until(lambda: self.hooks.opened))
        client.close()
        self.assertTrue(run_until(lambda: self.drops == [True]))
        self.assertEqual(self.hooks.closing, self.hooks.opened)
        self.assertIsNone(self.hooks.client_watch)

    def test_a_message_waiting_at_accept_and_a_later_one_are_both_handled(self):
        """The 1.4.0 failure: the first message was handled, the next never was."""
        client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        client.settimeout(1)
        client.connect(str(self.path))
        self.addCleanup(client.close)
        request_id = str(uuid.uuid4())
        client.sendall(self.frame("ARM", request_id))           # already waiting when accepted
        self.assertTrue(run_until(lambda: self.messages == ["ARM"]))
        self.assertEqual(json.loads(client.recv(4096))["status"], "ok")
        run_until(lambda: False, 0.3)                            # a run-loop pass in between
        client.sendall(self.frame("DONE", request_id))
        self.assertTrue(run_until(lambda: self.messages == ["ARM", "DONE"]),
                        "the second message on the connection was never read")

    def test_back_to_back_connections_are_each_served(self):
        """Each relay request is its own connection: none may be refused as busy."""
        for round_ in range(4):
            client = self.connect()
            request_id = str(uuid.uuid4())
            client.sendall(self.frame("ARM", request_id))
            self.assertTrue(run_until(lambda: len(self.messages) == 2 * round_ + 1), f"ARM {round_}")
            client.recv(4096)
            client.sendall(self.frame("DONE", request_id))
            self.assertTrue(run_until(lambda: len(self.messages) == 2 * round_ + 2), f"DONE {round_}")
            self.assertTrue(run_until(lambda: self.server.client is None))
            client.close()
        self.assertEqual(self.messages, ["ARM", "DONE"] * 4)

    def test_a_second_connection_while_one_is_open_is_refused_and_the_first_still_works(self):
        first = self.connect()
        request_id = str(uuid.uuid4())
        first.sendall(self.frame("ARM", request_id))
        self.assertTrue(run_until(lambda: self.messages == ["ARM"]))
        first.recv(4096)
        second = self.connect()
        run_until(lambda: False, 0.3)            # let the listener's watch take and refuse it
        second.settimeout(0.5)
        try:
            refused = second.recv(1) == b""
        except ConnectionResetError:
            refused = True
        self.assertTrue(refused, "a second connection was accepted while one was open")
        first.sendall(self.frame("DONE", request_id))
        self.assertTrue(run_until(lambda: self.messages == ["ARM", "DONE"]))

    def test_the_client_watch_is_not_called_in_a_loop(self):
        """Re-arming a CFFileDescriptor at the wrong moment can make it fire
        endlessly with nothing to read; a quiet connection must stay quiet."""
        client = self.connect()
        client.sendall(self.frame("ARM"))
        self.assertTrue(run_until(lambda: self.messages == ["ARM"]))
        before = self.hooks.client_callbacks
        run_until(lambda: False, 0.5)
        self.assertLessEqual(self.hooks.client_callbacks - before, 1)

    def test_idle_run_loop_does_no_work(self):
        calls = []
        real = self.server.poll
        self.server.poll = lambda: (calls.append(1), real())
        for _ in range(3):
            NSRunLoop.currentRunLoop().runMode_beforeDate_(
                NSDefaultRunLoopMode, NSDate.dateWithTimeIntervalSinceNow_(0.1))
        self.assertEqual(calls, [])

    def test_hold_limit_drops_a_silent_client(self):
        self.connect()
        self.assertTrue(run_until(lambda: self.hooks.opened))
        with patch.object(early.time, "monotonic", return_value=time.monotonic() + early.HOLD_LIMIT_S + 1):
            self.server.expire_hold()
        self.assertEqual(self.drops, [True])
        self.assertIsNone(self.hooks.client_watch)


class PendingTimerTests(unittest.TestCase):
    """The fast tick exists only while a request is armed."""

    def setUp(self):
        self.guard = object.__new__(early.EarlyGuard)
        self.guard.gate = ArmGate(AppIdentity(101, 1.0))
        self.guard.bridge = object()
        self.guard.pending_timer = None
        self.guard.log = Mock()
        self.timers = []
        patcher = patch.object(early, "NSTimer")
        nstimer = patcher.start()
        self.addCleanup(patcher.stop)
        def schedule(*args):
            timer = Mock()
            self.timers.append((args, timer))
            return timer
        nstimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_.side_effect = schedule

    def arm(self, now=10.0):
        return self.guard.gate.arm("r", AppIdentity(202, 2.0), AppIdentity(101, 1.0), now, 5.0)

    def test_no_timer_while_idle(self):
        self.guard.sync_pending_timer()
        self.assertEqual(self.timers, [])

    def test_arming_starts_one_timer_and_finishing_stops_it(self):
        self.assertEqual(self.arm(), "armed")
        self.guard.sync_pending_timer()
        self.guard.sync_pending_timer()
        self.assertEqual(len(self.timers), 1)
        args, timer = self.timers[0]
        self.assertEqual(args[0], early.PENDING_TICK_S)
        self.assertEqual(args[2], "pendingTick:")
        self.guard.gate.finish("r")
        self.guard.sync_pending_timer()
        timer.invalidate.assert_called_once_with()
        self.assertIsNone(self.guard.pending_timer)

    def test_expiry_on_the_tick_stops_the_timer(self):
        self.arm(now=10.0)
        self.guard.sync_pending_timer()
        _, timer = self.timers[0]
        with patch.object(early.time, "monotonic", return_value=10.0 + 2.1), \
             patch.object(early, "idle_age", return_value=60.0):
            self.guard.pending_tick()
        self.assertIsNone(self.guard.gate.pending)
        timer.invalidate.assert_called_once_with()
        self.guard.log.assert_called_with("request expired", "AUDIT")

    def test_input_after_arm_on_the_tick_cancels_and_stops_the_timer(self):
        self.arm(now=10.0)
        self.guard.sync_pending_timer()
        _, timer = self.timers[0]
        with patch.object(early.time, "monotonic", return_value=10.3), \
             patch.object(early, "idle_age", return_value=0.1):
            self.guard.pending_tick()
        self.assertIsNone(self.guard.gate.pending)
        timer.invalidate.assert_called_once_with()


class IdentityTests(unittest.TestCase):
    def test_finder_counts_as_an_app_to_go_back_to(self):
        from AppKit import NSRunningApplication
        finder = NSRunningApplication.runningApplicationsWithBundleIdentifier_("com.apple.finder")[0]
        self.assertEqual(early.identity(finder), AppIdentity(finder.processIdentifier(), 0.0))

    def test_an_app_that_has_quit_does_not(self):
        self.assertIsNone(early.identity(None))
        self.assertIsNone(early.identity(Mock(isTerminated=lambda: True)))


class AnotherDesktopTests(unittest.TestCase):
    """A browser that is full screen elsewhere: return after the approval, not before it."""

    BROWSER, EDITOR = AppIdentity(101, 1.0), AppIdentity(202, 2.0)

    def setUp(self):
        self.guard = guard = object.__new__(early.EarlyGuard)
        guard.gate = ArmGate(self.BROWSER)
        guard.previous = guard.later = None
        guard.bundles = {"test.browser"}
        guard.log = Mock()
        guard._describe = Mock(return_value={"pid": 202})
        guard._restore = Mock(return_value="activate")
        self.now, self.idle, self.windows = 10.0, 60.0, []
        self.front = SimpleNamespace(identity=self.EDITOR, bundleIdentifier=lambda: "test.editor",
                                     activationPolicy=lambda: early.normal.NSApplicationActivationPolicyRegular)
        self.alive = {202: self.EDITOR, 101: self.BROWSER}
        workspace = Mock()
        workspace.sharedWorkspace().frontmostApplication.side_effect = lambda: self.front
        for patcher in (patch.object(early, "NSWorkspace", workspace),
                        patch.object(early, "identity", side_effect=lambda app: app and app.identity),
                        patch.object(early, "live_identity", side_effect=lambda pid: self.alive.get(pid)),
                        patch.object(early, "idle_age", side_effect=lambda: self.idle),
                        patch.object(early.time, "monotonic", side_effect=lambda: self.now),
                        patch.object(early, "AXUIElementSetMessagingTimeout"),
                        patch.object(early.normal.wm, "_attr", side_effect=lambda *_: self.windows)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def send(self, op):
        return self.guard.command({"op": op, "request_id": "r"})["status"]

    def approved(self, seconds=2.0):
        """The browser came forward to ask, and the prompt was answered."""
        self.front = SimpleNamespace(identity=self.BROWSER, bundleIdentifier=lambda: "test.browser")
        self.now += seconds
        self.idle += seconds

    def test_it_goes_back_once_the_prompt_has_been_answered(self):
        self.assertEqual(self.send("ARM"), "browser-on-another-desktop")
        self.assertIsNone(self.guard.gate.pending)       # nothing to restore on activation
        self.approved()
        self.guard._restore.assert_not_called()
        self.assertEqual(self.send("DONE"), "restored")
        self.guard._restore.assert_called_once_with({"pid": 202})
        self.assertEqual(self.send("DONE"), "unknown-request")

    def test_windows_in_reach_or_no_answer_keep_the_instant_return(self):
        for self.windows in ([object()], None):
            self.assertEqual(self.send("ARM"), "armed")
            self.assertEqual(self.send("DONE"), "finished")
        self.guard._restore.assert_not_called()

    def test_it_leaves_you_alone_after_input(self):
        self.send("ARM")
        self.approved()
        self.idle = 1.0
        self.assertEqual(self.send("DONE"), "input-after-arm")
        self.guard._restore.assert_not_called()

    def test_it_does_nothing_if_the_browser_is_not_in_front_or_the_app_has_gone(self):
        self.send("ARM")
        self.now += 2
        self.idle += 2
        self.assertEqual(self.send("DONE"), "browser-not-in-front")
        self.send("ARM")
        self.approved()
        del self.alive[202]
        self.assertEqual(self.send("DONE"), "previous-app-gone")
        self.guard._restore.assert_not_called()

    def test_a_client_that_leaves_cancels_it(self):
        self.send("ARM")
        self.guard.disconnected()
        self.approved()
        self.assertEqual(self.send("DONE"), "unknown-request")
        self.guard._restore.assert_not_called()

if __name__ == "__main__":
    unittest.main()
