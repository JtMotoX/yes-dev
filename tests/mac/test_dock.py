"""Opening YesDev again shows Settings, and the Dock icon follows the window."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from AppKit import NSApplicationActivationPolicyAccessory as BACKGROUND
from AppKit import NSApplicationActivationPolicyRegular as IN_DOCK
import dock_mac
import settings_mac
from settings_model import DEFAULTS, normalize
import yes_dev_mac as tray


def bare_tray(**cfg):
    app = tray.YesDev.__new__(tray.YesDev)
    app.cfg = {**DEFAULTS, **cfg}
    app._settings = None
    app.paused_reason = app.resume_at = app.disarm_at = app.allow_until = None
    app.recent = []
    app.refresh = Mock()
    return app


class LaunchTests(unittest.TestCase):
    def launched_at_login(self, start_at_login, mark=None, event_id="oapp", finder_age=None):
        event = Mock()
        event.eventID.return_value = dock_mac._code(event_id)
        event.paramDescriptorForKeyword_.return_value = (
            Mock(enumCodeValue=Mock(return_value=dock_mac._code(mark))) if mark else None)
        with patch.object(dock_mac, "NSAppleEventManager") as events, \
             patch.object(dock_mac, "running_s", return_value=finder_age):
            events.sharedAppleEventManager().currentAppleEvent.return_value = event
            return dock_mac.launched_at_login(start_at_login)

    def test_macos_says_it_was_login(self):
        self.assertTrue(self.launched_at_login(False, mark="lgit", finder_age=9999))

    def test_an_unmarked_start_soon_after_login_counts_only_with_start_at_login(self):
        self.assertTrue(self.launched_at_login(True, finder_age=90))
        self.assertFalse(self.launched_at_login(False, finder_age=90))

    def test_a_later_start_is_the_user(self):
        self.assertFalse(self.launched_at_login(True, finder_age=3600))
        self.assertFalse(self.launched_at_login(True, finder_age=None))

    def test_how_long_finder_has_run_is_read_from_the_real_one(self):
        self.assertGreater(dock_mac.running_s("com.apple.finder"), 0)
        self.assertIsNone(dock_mac.running_s("com.example.not-running"))

    def test_every_form_of_running_time_is_understood(self):
        for text, seconds in (("00:07", 7), ("02:05", 125), ("01:00:00", 3600), ("01-01:36:17", 92177), ("", None)):
            with self.subTest(text), patch.object(dock_mac, "NSRunningApplication") as apps, \
                 patch.object(dock_mac.subprocess, "run", return_value=Mock(stdout=f"   {text}\n")):
                apps.runningApplicationsWithBundleIdentifier_.return_value = [Mock()]
                self.assertEqual(dock_mac.running_s("com.apple.finder"), seconds)

    def test_only_a_start_by_the_user_shows_settings(self):
        for in_app, at_login, shown in ((True, False, True), (True, True, False), (False, False, False)):
            with self.subTest(in_app=in_app, at_login=at_login), \
                 patch.object(tray.platform_mac, "in_app", return_value=in_app), \
                 patch.object(tray.platform_mac, "autostart_enabled", return_value=True), \
                 patch.object(dock_mac, "launched_at_login", return_value=at_login):
                app = bare_tray()
                app.on_settings = Mock()
                app.on_launched()
                self.assertEqual(app.on_settings.called, shown)

    def test_a_second_copy_asks_the_first_and_exits(self):
        with patch.object(sys, "argv", ["YesDev"]), patch.object(tray, "log"), \
             patch.object(tray.platform_mac, "acquire_single_instance", return_value=False), \
             patch.object(tray, "YesDev") as started, \
             patch.object(dock_mac, "request_settings") as asked:
            self.assertEqual(tray.main(), 0)
        asked.assert_called_once_with()
        started.assert_not_called()


class DelegateTests(unittest.TestCase):
    def setUp(self):
        # Not a Mock: PyObjC turns a callable class attribute into a method.
        self.tray = SimpleNamespace(on_settings=Mock(), shutdown=Mock(), start_menu_bar=Mock())
        with patch.object(dock_mac, "NSApplication") as self.application, \
             patch.object(dock_mac.rumps.rumps, "NSApp", dock_mac.rumps.rumps.NSApp), \
             patch.object(dock_mac.rumps.events.before_start, "register") as self.on_start, \
             patch.object(dock_mac.rumps.events.before_quit, "register") as self.on_quit:
            dock_mac.install(self.tray)
            self.assertIs(dock_mac.rumps.rumps.NSApp, dock_mac.AppDelegate)
        self.addCleanup(setattr, dock_mac.AppDelegate, "tray", None)

    def test_opening_the_running_app_shows_settings(self):
        delegate = dock_mac.AppDelegate.alloc().init()
        for visible in (False, True):
            self.assertFalse(delegate.applicationShouldHandleReopen_hasVisibleWindows_(None, visible))
        self.assertEqual(self.tray.on_settings.call_count, 2)

    def test_every_way_of_quitting_stops_the_helpers(self):
        self.on_quit.assert_called_once_with(self.tray.shutdown)

    def test_the_menu_bar_choice_applies_from_the_start(self):
        self.on_start.assert_called_once_with(self.tray.start_menu_bar)

    def test_the_menus_provide_the_usual_shortcuts(self):
        bar = self.application.sharedApplication().setMainMenu_.call_args.args[0]
        found = {}
        for holder in bar.itemArray():
            for item in holder.submenu().itemArray():
                if item.keyEquivalent():
                    found[str(item.keyEquivalent())] = item.action()
        for key, action in ((",", "showSettings:"), ("w", "performClose:"), ("q", "terminate:"),
                            ("h", "hide:"), ("c", "copy:"), ("v", "paste:")):
            self.assertIn(found[key], (action, action.encode()))


class DockIconTests(unittest.TestCase):
    def policy(self, now, is_open, keep):
        app = bare_tray(keep_in_dock=keep)
        app._settings = None if is_open is None else Mock(is_open=is_open)
        with patch.object(tray, "NSApplication") as application:
            shared = application.sharedApplication()
            shared.activationPolicy.return_value = now
            app.sync_dock()
            return [call.args[0] for call in shared.setActivationPolicy_.call_args_list]

    def test_the_icon_follows_settings_unless_it_is_kept(self):
        self.assertEqual(self.policy(BACKGROUND, None, False), [])
        self.assertEqual(self.policy(BACKGROUND, True, False), [IN_DOCK])
        self.assertEqual(self.policy(IN_DOCK, False, False), [BACKGROUND])
        self.assertEqual(self.policy(BACKGROUND, None, True), [IN_DOCK])
        self.assertEqual(self.policy(IN_DOCK, False, True), [])

    def test_it_is_off_by_default(self):
        self.assertIs(DEFAULTS["keep_in_dock"], False)


class MenuBarIconTests(unittest.TestCase):
    def test_it_is_shown_by_default_also_for_settings_saved_before_the_option(self):
        self.assertIs(DEFAULTS["keep_in_menu_bar"], True)
        self.assertIs(normalize({"enabled": True})["keep_in_menu_bar"], True)

    def test_saving_shows_or_hides_it_and_leaves_the_helpers_alone(self):
        for shown in (False, True):
            app = bare_tray(keep_in_menu_bar=not shown)
            app._nsapp = Mock()
            app.engine_running = Mock(return_value=True)
            app.start_engine, app.stop_engine, app.stop_relay, app.sync_guard = Mock(), Mock(), Mock(), Mock()
            with self.subTest(shown=shown), patch.object(tray, "save_atomic"), \
                 patch.object(tray.platform_mac, "autostart_enabled", return_value=False):
                app.apply_settings({**app.cfg, "keep_in_menu_bar": shown}, False)
                app._nsapp.nsstatusitem.setVisible_.assert_called_once_with(shown)
                for helper in (app.start_engine, app.stop_engine, app.stop_relay):
                    helper.assert_not_called()

    def test_before_the_icon_exists_nothing_happens(self):
        for step in ("sync_menu_bar", "start_menu_bar", "follow_menu_bar"):
            app = bare_tray()
            getattr(app, step)()
            self.assertIs(app.cfg["keep_in_menu_bar"], True)

    def with_icon(self, visible, keep):
        class Saved(dict):
            save = Mock()
        app = bare_tray()
        app.cfg = Saved(DEFAULTS, keep_in_menu_bar=keep)
        app._nsapp = Mock()
        self.icon = app._nsapp.nsstatusitem
        self.icon.isVisible.return_value = visible
        self.icon.setVisible_.side_effect = lambda shown: setattr(self.icon.isVisible, "return_value", shown)
        app._settings = Mock()
        return app

    def test_removing_it_or_bringing_it_back_elsewhere_changes_the_setting(self):
        for visible in (False, True):
            app = self.with_icon(visible, keep=not visible)
            with self.subTest(visible=visible), patch.object(tray, "log"):
                app.follow_menu_bar()
                app.follow_menu_bar()
                self.assertIs(app.cfg["keep_in_menu_bar"], visible)
                app.cfg.save.assert_called_once_with()
                app._settings.menu_bar_changed.assert_called_once_with(visible)
                self.icon.setVisible_.assert_not_called()

    def test_at_launch_a_removal_counts_and_a_hidden_icon_stays_hidden(self):
        for visible, keep, result in ((False, True, False), (True, False, False), (True, True, True)):
            app = self.with_icon(visible, keep)
            with self.subTest(visible=visible, keep=keep), patch.object(tray, "log"):
                app.start_menu_bar()
                self.icon.setBehavior_.assert_called_once_with(tray.NSStatusItemBehaviorRemovalAllowed)
                self.assertIs(app.cfg["keep_in_menu_bar"], result)
                self.assertIs(self.icon.isVisible(), result)

    def test_the_icon_is_followed_while_running(self):
        app = self.with_icon(False, keep=True)
        for name in ("_poll_burst_dialog", "engine_running", "sync_guard", "sync_dock", "_read_log"):
            setattr(app, name, Mock())
        app.cfg.unreadable = False
        with patch.object(tray, "log"):
            app._tick()
        self.assertIs(app.cfg["keep_in_menu_bar"], False)


class SettingsWindowTests(unittest.TestCase):
    def setUp(self):
        self.owner = Mock(cfg={**DEFAULTS, "relay_profile": "/tmp"}, paused_reason=None)
        self.owner.status_line.return_value = "Status: on"
        self.owner.relay_status_text.return_value = ""
        for patcher in (patch.object(settings_mac, "NSApplication"),
                        patch.object(settings_mac.platform_mac, "autostart_enabled", return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.settings = settings_mac.SettingsWindow(self.owner)
        # A stand-in that closes as NSWindow does, so nothing appears on screen.
        self.settings.window = Mock()
        self.settings.window.close.side_effect = lambda: self.settings.actions.windowWillClose_(None)
        self.settings.show()

    def test_the_dock_icon_comes_before_the_window(self):
        self.assertTrue(self.settings.is_open)
        self.owner.sync_dock.assert_called_once_with()

    def test_save_and_cancel_both_leave_the_dock(self):
        for close in (self.settings.save, lambda: self.settings.actions.cancel_(None)):
            self.settings.show()
            self.owner.sync_dock.reset_mock()
            close()
            self.assertFalse(self.settings.is_open)
            self.owner.sync_dock.assert_called_once_with()

    def test_a_rejected_value_keeps_the_window_open(self):
        self.settings.fields["poll_ms"].setStringValue_("5")
        self.settings.save()
        self.assertTrue(self.settings.is_open)
        self.settings.window.close.assert_not_called()

    def test_removing_the_menu_bar_icon_unticks_its_box_and_keeps_other_edits(self):
        self.settings.fields["poll_ms"].setStringValue_("777")
        self.settings.menu_bar_changed(False)
        self.assertFalse(self.settings.fields["keep_in_menu_bar"].state())
        self.assertEqual(self.settings.fields["poll_ms"].stringValue(), "777")
        self.settings.save()
        self.assertIs(self.owner.apply_settings.call_args.args[0]["keep_in_menu_bar"], False)

    def test_icon_missing_opens_the_menu_bar_page(self):
        with patch("subprocess.run") as run:
            self.settings.actions.menuBar_(None)
        command = run.call_args.args[0]
        self.assertEqual(command[0], "open")
        self.assertIn("ControlCenter-Settings", command[1])

    def test_opening_again_keeps_unsaved_edits_until_it_is_closed(self):
        self.settings.fields["poll_ms"].setStringValue_("777")
        self.settings.window.isVisible.return_value = False      # hidden with Cmd-H
        self.settings.show()
        self.assertEqual(self.settings.fields["poll_ms"].stringValue(), "777")
        self.settings.actions.cancel_(None)
        self.settings.show()
        self.assertEqual(self.settings.fields["poll_ms"].stringValue(), "250")

    def test_resume_is_offered_only_while_paused(self):
        self.assertTrue(self.settings.resume_button.isHidden())
        self.owner.paused_reason = "timer expired"
        self.owner.status_line.return_value = "Status: paused (timer expired)"
        self.settings.refresh_status()
        self.assertFalse(self.settings.resume_button.isHidden())
        self.assertEqual(self.settings.status.stringValue(), "Status: paused (timer expired)")
        self.settings.actions.resume_(None)
        self.owner.resume.assert_called_once_with()


class ResumeTests(unittest.TestCase):
    def test_resume_clears_the_pause_and_starts_the_engine(self):
        app = bare_tray()
        app.paused_reason, app.resume_at, app.disarm_at, app.recent = "timer expired", 1, 2, [1, 2]
        app.start_engine = Mock()
        app.resume()
        self.assertEqual((app.paused_reason, app.resume_at, app.disarm_at, app.recent), (None, None, None, []))
        app.start_engine.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
