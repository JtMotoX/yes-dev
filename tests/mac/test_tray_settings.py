"""Settings application and helper ownership without starting native UI."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import yes_dev_mac as tray
from settings_model import DEFAULTS


class TraySettingsTests(unittest.TestCase):
    def setUp(self):
        self.app = tray.YesDev.__new__(tray.YesDev)
        self.app.cfg = dict(DEFAULTS)
        self.app.proc = self.app.guard = self.app.relay = None
        self.app._relay_retry_at = 0
        self.app.paused_reason = self.app.resume_at = self.app.allow_until = None
        self.app.disarm_at = self.app._settings = None
        self.app.recent = []
        self.app.health, self.app.alerts = tray.alerts.Health(), []
        self.app.refresh = Mock()
        self.app.announce_alerts = Mock()
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "config.json"
        # No test here may start a real helper. One that slipped through on
        # 2026-10-02 launched real engines that wrote to the user's own log and
        # watched their Chrome until stopped by hand. A test that needs to see
        # the launch patches Popen itself, inside this guard.
        # The tray catches launch errors, so raising alone would be swallowed:
        # record the attempt and fail the test at cleanup.
        self.real_launches = []
        def no_real_processes(*args, **kwargs):
            self.real_launches.append(args[0] if args else kwargs)
            raise AssertionError("test tried to start a real process")
        self.addCleanup(lambda: self.assertEqual(
            self.real_launches, [], "a test started a real helper process"))
        for patcher in (patch.object(tray, "CONFIG_PATH", self.path),
                        patch.object(tray.platform_mac, "autostart_enabled", return_value=False),
                        patch.object(tray, "log"),
                        patch.object(tray.subprocess, "Popen", side_effect=no_real_processes)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_save_failure_does_not_change_config_or_helpers(self):
        original = dict(self.app.cfg)
        with patch.object(tray, "save_atomic", side_effect=OSError("Disk full")), \
             patch.object(self.app, "stop_engine") as stopped:
            with self.assertRaises(OSError):
                self.app.apply_settings({**original, "enabled": False}, False)
        self.assertEqual(self.app.cfg, original)
        stopped.assert_not_called()

    def test_off_stops_all_helpers(self):
        watcher, guard, relay = Mock(), Mock(), Mock()
        for process in (watcher, guard, relay):
            process.poll.return_value = None
        self.app.proc, self.app.guard, self.app.relay = watcher, guard, relay
        self.app.apply_settings({**self.app.cfg, "enabled": False}, False)
        for process in (watcher, guard, relay):
            process.terminate.assert_called_once()
        self.assertIsNone(self.app.proc)
        self.assertIsNone(self.app.guard)
        self.assertIsNone(self.app.relay)

    def test_relay_and_normal_guard_never_run_together(self):
        self.app.cfg.update(quiet_focus=True, relay_enabled=True)
        self.app.proc = Mock()
        self.app.proc.poll.return_value = None
        self.app.guard = Mock()
        self.app.guard.poll.return_value = None
        old_guard = self.app.guard
        with patch.object(self.app, "start_relay") as start:
            self.app.sync_guard()
        old_guard.terminate.assert_called_once()
        start.assert_called_once()
        self.assertIsNone(self.app.guard)

    def test_observe_mode_does_not_restore_focus_or_start_relay(self):
        self.app.cfg.update(quiet_focus=True, relay_enabled=True, observe_only=True)
        self.app.proc = Mock()
        self.app.proc.poll.return_value = None
        with patch.object(self.app, "start_relay") as relay, patch.object(self.app, "start_guard") as guard:
            self.app.sync_guard()
        relay.assert_not_called()
        guard.assert_not_called()

    def test_cosmetic_change_does_not_restart_engine_or_extend_timer(self):
        self.app.proc = Mock()
        self.app.proc.poll.return_value = None
        timer = object()
        self.app.disarm_at = timer
        with patch.object(self.app, "start_engine") as start, patch.object(self.app, "stop_engine") as stop:
            self.app.apply_settings({**self.app.cfg, "notify_style": "none"}, False)
        start.assert_not_called()
        stop.assert_not_called()
        self.assertIs(self.app.disarm_at, timer)

    def armed(self):
        """An hour set 50 minutes ago, with an engine running."""
        class Settings(dict):
            unreadable = False
            save = Mock()
        self.app.cfg = Settings(self.app.cfg, arm_minutes=60)
        self.app.proc = Mock()
        self.app.proc.poll.return_value = None
        self.app.disarm_at = tray.datetime.now() + tray.timedelta(minutes=10)
        self.app._poll_burst_dialog = self.app._read_log = self.app.notify = Mock()
        return self.app.disarm_at

    def test_restarting_the_engine_does_not_extend_the_timer(self):
        deadline = self.armed()
        with patch.object(tray.subprocess, "Popen", return_value=Mock(pid=1)) as launch, \
             patch.object(self.app, "sync_guard"):
            self.app.apply_settings({**self.app.cfg, "poll_ms": 500}, False)
            self.assertEqual(launch.call_count, 1)
            self.assertEqual(self.app.disarm_at, deadline)
            self.app.proc.poll.return_value = 1        # the engine died
            self.app._tick()
            self.assertEqual(launch.call_count, 2)
            self.assertEqual(self.app.disarm_at, deadline)
            self.app._pause("burst guard", resume_after=0.001)
            tray.time.sleep(0.01)
            self.app._tick()
            self.assertEqual(launch.call_count, 3)
            self.assertEqual(self.app.disarm_at, deadline)

    def test_time_that_ran_out_starts_no_engine(self):
        self.armed()
        self.app.proc = None
        self.app.disarm_at = tray.datetime.now()
        with patch.object(self.app, "start_engine") as start, patch.object(self.app, "sync_guard"):
            self.app._tick()
        start.assert_not_called()
        self.assertEqual(self.app.paused_reason, "timer expired")

    def test_turning_on_or_choosing_a_time_starts_a_new_countdown(self):
        deadline = self.armed()
        with patch.object(tray.subprocess, "Popen", return_value=Mock(pid=1)), \
             patch.object(self.app, "sync_guard"):
            self.app.on_toggle_enabled(None)
            self.assertIsNone(self.app.disarm_at)
            self.app.on_toggle_enabled(None)
            self.assertGreater(self.app.disarm_at, deadline)
            self.app.apply_settings({**self.app.cfg, "arm_minutes": 0}, False)
            self.assertIsNone(self.app.disarm_at)
            self.app.apply_settings({**self.app.cfg, "arm_minutes": 5}, False)
            self.assertLess(self.app.disarm_at, deadline)

    def test_hold_is_passed_to_the_relay_only_when_set(self):
        for hold in (False, True):
            with self.subTest(hold=hold):
                self.app.relay = None
                self.app._relay_retry_at = 0
                self.app.cfg.update(relay_hold=hold)
                with patch.object(tray.subprocess, "Popen") as popen:
                    self.app.start_relay()
                args = popen.call_args.args[0]
                self.assertEqual("--hold" in args, hold)
                self.assertEqual("--prime" in args, hold, "connect at launch goes with hold")

    def test_changing_hold_restarts_the_relay(self):
        engine, relay = Mock(), Mock()
        for process in (engine, relay):
            process.poll.return_value = None
        self.app.proc, self.app.relay = engine, relay
        with patch.object(self.app, "sync_guard"), patch.object(self.app, "start_engine") as start:
            self.app.apply_settings({**self.app.cfg, "relay_hold": True}, False)
        relay.terminate.assert_called_once()
        self.assertIsNone(self.app.relay)
        start.assert_not_called()      # hold is a relay setting; the engine keeps running

    def test_each_browser_is_passed_only_when_included(self):
        for start in (self.app.start_engine, self.app.start_guard):
            for edge, brave in ((False, False), (True, False), (False, True), (True, True)):
                with self.subTest(helper=start.__name__, edge=edge, brave=brave), \
                     patch.object(tray.subprocess, "Popen") as popen, patch.object(self.app, "sync_guard"):
                    self.app.proc = self.app.guard = None
                    self.app.cfg.update(include_edge=edge, include_brave=brave)
                    start()
                    args = popen.call_args.args[0]
                    self.assertEqual(("--include-edge" in args, "--include-brave" in args), (edge, brave))

    def test_including_brave_restarts_the_engine(self):
        self.app.proc = Mock()
        self.app.proc.poll.return_value = None
        with patch.object(self.app, "start_engine") as start, patch.object(self.app, "sync_guard"):
            self.app.apply_settings({**self.app.cfg, "include_brave": True}, False)
        start.assert_called_once_with()

    def test_restarting_the_engine_keeps_the_relay_and_its_clients(self):
        for key, value in (("poll_ms", 500), ("diagnostics", True), ("include_edge", True), ("include_brave", True)):
            with self.subTest(key=key):
                self.app.cfg.update(quiet_focus=True, relay_enabled=True)
                engine, relay = Mock(), Mock()
                engine.poll.return_value = relay.poll.return_value = None
                self.app.proc, self.app.relay = engine, relay
                started = Mock(pid=1)
                started.poll.return_value = None
                with patch.object(tray.subprocess, "Popen", return_value=started) as launch:
                    self.app.apply_settings({**self.app.cfg, key: value}, False)
                engine.terminate.assert_called_once_with()
                relay.terminate.assert_not_called()
                self.assertEqual(launch.call_count, 1)

    def test_observing_still_stops_the_relay(self):
        self.app.cfg.update(quiet_focus=True, relay_enabled=True)
        relay, running = Mock(), Mock(pid=1)
        relay.poll.return_value = running.poll.return_value = None
        self.app.proc, self.app.relay = running, relay
        with patch.object(tray.subprocess, "Popen", return_value=running):
            self.app.apply_settings({**self.app.cfg, "observe_only": True}, False)
        relay.terminate.assert_called_once_with()

    def test_switching_from_the_menu_shows_in_settings(self):
        self.armed()
        self.app._settings = Mock()
        with patch.object(self.app, "stop_engine"):
            self.app.on_toggle_enabled(None)
        self.app._settings.load.assert_called_once_with({"enabled"})

    def test_quitting_applies_what_was_being_typed(self):
        order = Mock()
        self.app._settings, self.app._asking, self.app._puffs = order.settings, None, None
        with patch.object(self.app, "stop_engine", order.stop):
            self.app.shutdown()
        self.assertEqual([call[0] for call in order.mock_calls], ["settings.commit", "stop"])

    def test_every_helper_is_told_the_trays_own_pid(self):
        self.app.cfg.update(relay_enabled=True, quiet_focus=True)
        for start in (self.app.start_engine, self.app.start_guard, self.app.start_relay):
            with self.subTest(helper=start.__name__), patch.object(tray.subprocess, "Popen") as popen:
                self.app.proc = self.app.guard = self.app.relay = None
                self.app._relay_retry_at = 0
                start()
                args = popen.call_args.args[0]
                self.assertIn("--exit-with-parent", args)
                self.assertEqual(args[args.index("--parent-pid") + 1], str(tray.os.getpid()))

    def test_unreadable_settings_start_off_and_are_kept(self):
        kept = self.path.with_name("config.invalid.json")
        with patch.object(tray, "INVALID_CONFIG_PATH", kept):
            self.assertTrue(tray.Config()["enabled"])          # first run
            for damaged in (b"{", b"", b"[]", b"\xff\xfe\x00", b'{"enabled": false'):
                with self.subTest(damaged=damaged):
                    self.path.write_bytes(damaged)
                    cfg = tray.Config()
                    self.assertFalse(cfg["enabled"])
                    self.assertTrue(cfg.unreadable)
                    self.assertEqual(kept.read_bytes(), damaged)
                    cfg.save()
                    again = tray.Config()
                    self.assertFalse(again["enabled"])
                    self.assertFalse(again.unreadable)

    def test_keep_open_reaches_the_relay_only_with_a_held_connection(self):
        for hold, keep, expected in ((True, True, True), (True, False, False), (False, True, False)):
            with self.subTest(hold=hold, keep=keep), patch.object(tray.subprocess, "Popen") as started:
                self.app.relay, self.app._relay_retry_at = None, 0
                self.app.cfg.update(relay_hold=hold, relay_keep_open=keep)
                self.app.start_relay()
                self.assertEqual("--keep-open" in started.call_args.args[0], expected)

    def test_first_click_reaches_the_relay_only_with_a_held_connection(self):
        for hold, first, expected in ((True, True, True), (True, False, False), (False, True, False)):
            with self.subTest(hold=hold, first=first), patch.object(tray.subprocess, "Popen") as started:
                self.app.relay, self.app._relay_retry_at = None, 0
                self.app.cfg.update(relay_hold=hold, relay_first_click=first)
                self.app.start_relay()
                self.assertEqual("--first-click" in started.call_args.args[0], expected)

    def test_changing_keep_open_restarts_the_relay(self):
        self.app.proc = Mock()
        self.app.proc.poll.return_value = None
        with patch.object(self.app, "stop_relay") as stopped, patch.object(self.app, "sync_guard"):
            self.app.apply_settings({**self.app.cfg, "relay_keep_open": True}, False)
        stopped.assert_called_once()

    def test_changing_first_click_tells_the_running_relay_and_keeps_its_connection(self):
        self.app.proc, self.app.relay = Mock(), Mock()
        self.app.proc.poll.return_value = self.app.relay.poll.return_value = None
        with patch.object(self.app, "stop_relay") as stopped, patch.object(self.app, "sync_guard"):
            for on, order in ((True, b"first-click on\n"), (False, b"first-click off\n")):
                self.app.relay.stdin.write.reset_mock()
                self.app.apply_settings({**self.app.cfg, "relay_first_click": on}, False)
                self.app.relay.stdin.write.assert_called_once_with(order)
            self.app.relay.stdin.write.side_effect = BrokenPipeError     # it is just quitting
            self.app.apply_settings({**self.app.cfg, "relay_first_click": True}, False)
        stopped.assert_not_called()

    def test_the_status_says_when_the_first_click_works(self):
        self.app.cfg.update(relay_enabled=True)
        self.app.relay = Mock()
        self.app.relay.poll.return_value = None
        for on in (True, False):
            report = {"state": "listening", "held": True, "first_click": on, "connections": 0}
            with patch.object(self.app, "guard_wanted", return_value=True), \
                 patch.object(self.app, "relay_report", return_value=report):
                self.assertEqual("first click on" in self.app.relay_status_text(), on)

    def test_an_engine_that_keeps_dying_needs_the_user_and_one_told_to_stop_does_not(self):
        died = Mock(pid=1)
        died.poll.return_value = 1
        with patch.object(tray.subprocess, "Popen", return_value=died), patch.object(self.app, "sync_guard"):
            for _ in range(3):
                self.app.start_engine()
            self.assertFalse(self.app.health.keeps_stopping("engine"))    # started three times, died twice
            self.app.start_engine()
            self.assertTrue(self.app.health.keeps_stopping("engine"))
            for _ in range(5):
                self.app.stop_watcher()
                self.app.start_engine()
            self.assertFalse(self.app.health.keeps_stopping("engine"))

    def test_a_relay_that_keeps_dying_needs_the_user(self):
        died = Mock(pid=1)
        died.poll.return_value = 1
        with patch.object(tray.subprocess, "Popen", return_value=died):
            for _ in range(4):
                self.app._relay_retry_at = 0
                self.app.start_relay()
        self.assertTrue(self.app.health.keeps_stopping("relay"))

    def test_settings_that_cannot_be_saved_need_the_user_until_they_are(self):
        self.app.cfg = tray.Config()
        with patch.object(tray, "save_atomic", side_effect=OSError("Disk full")):
            self.app.save_config()
        self.assertTrue(self.app.health.unsaved)
        self.app.save_config()
        self.assertFalse(self.app.health.unsaved)


if __name__ == "__main__":
    unittest.main()
