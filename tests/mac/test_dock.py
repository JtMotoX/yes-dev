"""Opening YesDev again shows Settings, and the Dock icon follows the window."""
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from AppKit import NSApplicationActivationPolicyAccessory as BACKGROUND
from AppKit import NSApplicationActivationPolicyRegular as IN_DOCK
from AppKit import NSBitmapImageRep
import alerts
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
    app.health, app.alerts = tray.alerts.Health(), []
    app._announced, app._bouncing = set(), None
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

    def test_changing_it_shows_or_hides_it_and_leaves_the_helpers_alone(self):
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
                app._settings.load.assert_called_once_with({"keep_in_menu_bar"})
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
        for name in ("_poll_burst_dialog", "engine_running", "sync_guard", "sync_dock", "_read_log", "announce_alerts"):
            setattr(app, name, Mock())
        app.cfg.unreadable = False
        with patch.object(tray, "log"):
            app._tick()
        self.assertIs(app.cfg["keep_in_menu_bar"], False)


class DockAlertTests(unittest.TestCase):
    """One bounce per problem, and a badge for as long as there is one."""

    def setUp(self):
        self.app = bare_tray()
        self.locked = False
        for name, value in (("bounce", Mock(return_value=0)), ("stop_bouncing", Mock()), ("set_badge", Mock())):
            patcher = patch.object(dock_mac, name, value)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        for patcher in (patch.object(tray, "log"),
                        patch.object(tray.platform_mac, "is_locked", side_effect=lambda: self.locked)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def show(self, *found):
        self.app.alerts = list(found)
        self.app.announce_alerts()
        self.app.announce_alerts()

    def test_gold_bounces_once_and_red_until_clicked(self):
        self.show(alerts.PAUSED)
        self.bounce.assert_called_once_with(until_clicked=False)
        self.show(alerts.FOLDER, alerts.PAUSED)
        self.assertEqual([call.kwargs["until_clicked"] for call in self.bounce.call_args_list], [False, True])
        self.stop_bouncing.assert_not_called()

    def test_a_red_bounce_ends_with_its_problem(self):
        self.show(alerts.ENGINE)
        self.show(alerts.PAUSED)
        self.stop_bouncing.assert_called_once_with(0)

    def test_a_problem_that_comes_back_bounces_again(self):
        for found in ([alerts.PAUSED], [], [alerts.PAUSED]):
            self.show(*found)
        self.assertEqual(self.bounce.call_count, 2)

    def test_the_badge_stays_until_nothing_is_wrong(self):
        for found, badge in (([alerts.PAUSED], tray.GOLD), ([alerts.FOLDER, alerts.PAUSED], tray.RED), ([], None)):
            self.show(*found)
            self.set_badge.assert_called_with(badge)

    def test_a_locked_mac_bounces_after_the_unlock(self):
        self.locked = True
        self.show(alerts.PAUSED)
        self.bounce.assert_not_called()
        self.set_badge.assert_called_with(tray.GOLD)
        self.locked = False
        self.show(alerts.PAUSED)
        self.bounce.assert_called_once_with(until_clicked=False)


class DockBadgeTests(unittest.TestCase):
    def test_the_mark_is_drawn_once_and_the_own_icon_comes_back(self):
        app = dock_mac.NSApplication.sharedApplication()
        self.addCleanup(app.setApplicationIconImage_, None)
        self.addCleanup(setattr, dock_mac, "_badge", None)
        with patch.object(dock_mac, "badged", wraps=dock_mac.badged) as drawn:
            for colour in (tray.GOLD, tray.GOLD, tray.RED, None, None):
                dock_mac.set_badge(colour)
        self.assertEqual([call.args[1] for call in drawn.call_args_list], [tray.GOLD, tray.RED])

    def test_the_dot_is_gold_or_red(self):
        icon = dock_mac.NSApplication.sharedApplication().applicationIconImage()
        green = {}                               # tells the two apart; the display shifts exact values
        for colour in (tray.GOLD, tray.RED):
            bitmap = NSBitmapImageRep.imageRepWithData_(dock_mac.badged(icon, colour).TIFFRepresentation())
            at = bitmap.pixelsWide() / 256
            pixel = bitmap.colorAtX_y_(int(165 * at), int(56 * at))      # left in the dot; y counts from the top
            self.assertGreater(pixel.redComponent(), .75)
            green[colour] = pixel.greenComponent()
        self.assertGreater(green[tray.GOLD], .5)
        self.assertLess(green[tray.RED], .4)


class SettingsWindowTests(unittest.TestCase):
    def setUp(self):
        self.owner = Mock(cfg={**DEFAULTS, "relay_profile": "/private/tmp"}, paused_reason=None, alerts=[])
        self.owner.status_line.return_value = "Status: on"
        self.owner.relay_status_text.return_value = ""
        self.owner.apply_settings.side_effect = lambda values, _login: setattr(self.owner, "cfg", values)
        for patcher in (patch.object(settings_mac, "NSApplication"),
                        patch.object(settings_mac.platform_mac, "autostart_enabled", return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.settings = settings_mac.SettingsWindow(self.owner)
        # A stand-in that closes as NSWindow does, so nothing appears on screen.
        self.real, self.settings.window = self.settings.window, Mock()
        self.settings.window.makeFirstResponder_.side_effect = self.real.makeFirstResponder_
        self.settings.window.close.side_effect = lambda: self.settings.actions.windowWillClose_(None)
        self.settings.show()

    def test_the_dock_icon_comes_before_the_window(self):
        self.assertTrue(self.settings.is_open)
        self.owner.sync_dock.assert_called_once_with()

    def click(self, key, state=None, index=None):
        """What a click does: the control changes, then sends its action."""
        field = self.settings.fields[key]
        field.setState_(state) if index is None else field.selectItemAtIndex_(index)
        self.assertEqual(field.action(), "changed:")
        self.settings.actions.changed_(field)

    def type(self, key, text):
        self.assertTrue(self.real.makeFirstResponder_(self.settings.fields[key]))
        self.settings.fields[key].currentEditor().insertText_(text)

    def test_closing_leaves_the_dock(self):
        self.owner.sync_dock.reset_mock()
        self.settings.window.close()
        self.assertFalse(self.settings.is_open)
        self.owner.sync_dock.assert_called_once_with()

    def test_every_control_applies_its_own_change_at_once(self):
        values = {"notify_style": "none", "burst_action": "stop"}
        for key in self.settings.fields:
            if key in ("poll_ms", "arm_minutes", "burst_limit", "relay_port", "relay_profile",
                       "relay_keep_open", "relay_first_click", "focus_mode", "start_at_login"):
                continue
            with self.subTest(key=key):
                before = dict(self.owner.cfg)
                expected = values.get(key, not before[key])
                if key in values:
                    self.click(key, index=self.settings.choices[key].index(expected))
                else:
                    self.click(key, int(expected))
                self.assertEqual(self.owner.cfg, {**before, key: expected})
        self.assertTrue(self.settings.is_open)

    def test_focus_and_login_choices_apply_at_once(self):
        self.click("focus_mode", index=2)
        self.assertTrue(self.owner.cfg["quiet_focus"] and self.owner.cfg["relay_enabled"])
        self.assertTrue(self.settings.fields["relay_port"].isEnabled())
        self.click("focus_mode", index=0)
        self.assertFalse(self.owner.cfg["quiet_focus"] or self.owner.cfg["relay_enabled"])
        self.assertFalse(self.settings.fields["relay_port"].isEnabled())
        self.click("start_at_login", 1)
        self.assertIs(self.owner.apply_settings.call_args.args[1], True)

    def test_no_longer_holding_the_connection_unticks_what_needs_it(self):
        self.owner.cfg.update(quiet_focus=True, relay_enabled=True, relay_hold=True, relay_keep_open=True)
        self.settings.load(self.settings.fields)
        self.click("relay_first_click", 1)
        self.assertTrue(self.owner.cfg["relay_first_click"])
        self.click("relay_hold", 0)
        for key in ("relay_keep_open", "relay_first_click"):
            self.assertFalse(self.owner.cfg[key])
            self.assertFalse(self.settings.fields[key].state())
            self.assertFalse(self.settings.fields[key].isEnabled())

    def test_typing_applies_when_it_is_finished(self):
        for finish in (lambda: self.real.makeFirstResponder_(self.settings.fields["burst_limit"]),    # Tab
                       lambda: self.settings.actions.windowDidResignKey_(None),
                       lambda: self.click("diagnostics", 1),
                       self.settings.window.close):
            self.settings.show()
            self.owner.cfg["poll_ms"] = 250
            self.settings.load(self.settings.fields)
            self.owner.apply_settings.reset_mock()
            self.type("poll_ms", "777")
            self.owner.apply_settings.assert_not_called()
            finish()
            self.assertEqual(self.owner.cfg["poll_ms"], 777)

    def test_leaving_a_field_unchanged_applies_nothing(self):
        self.type("poll_ms", "250")
        self.settings.commit()
        self.owner.apply_settings.assert_not_called()

    def test_esc_undoes_typing_and_then_closes(self):
        editor = self.settings.actions.control_textView_doCommandBySelector_
        field = self.settings.fields["poll_ms"]
        self.type("poll_ms", "777")
        self.assertTrue(editor(field, None, "cancelOperation:"))
        self.assertEqual(field.stringValue(), "250")
        self.settings.window.performClose_.assert_not_called()
        self.assertTrue(editor(field, None, "cancelOperation:"))
        self.settings.window.performClose_.assert_called_once_with(None)
        self.assertFalse(editor(field, None, "insertNewline:"))
        self.owner.apply_settings.assert_not_called()

    def test_a_rejected_number_stays_for_correction_and_holds_nothing_else_back(self):
        self.type("poll_ms", "5")
        self.settings.commit()
        self.assertIn("Check interval", self.settings.error.stringValue())
        self.click("color_icon", 1)
        self.assertEqual((self.owner.cfg["color_icon"], self.owner.cfg["poll_ms"]), (True, 250))
        self.assertEqual(self.settings.fields["poll_ms"].stringValue(), "5")
        self.assertIn("Check interval", self.settings.error.stringValue())
        self.type("poll_ms", "500")
        self.settings.commit()
        self.assertEqual(self.owner.cfg["poll_ms"], 500)
        self.assertEqual(self.settings.error.stringValue(), "")

    def test_choosing_a_folder_completes_fast_focus(self):
        self.owner.cfg["relay_profile"] = "/no/such/folder"
        self.settings.load(self.settings.fields)
        self.click("focus_mode", index=2)
        self.assertFalse(self.owner.cfg["relay_enabled"])
        self.assertIn("folder does not exist", self.settings.error.stringValue())
        self.assertTrue(self.settings.browse_button.isEnabled())
        self.settings.fields["relay_profile"].setStringValue_("/tmp")
        self.settings.text_ended("relay_profile")
        self.assertTrue(self.owner.cfg["relay_enabled"])
        self.assertEqual(self.settings.error.stringValue(), "")

    def test_a_change_that_fails_shows_why_and_what_is_in_effect(self):
        self.owner.apply_settings.side_effect = OSError("Disk full")
        self.click("color_icon", 1)
        self.assertEqual(self.settings.error.stringValue(), "Disk full")
        self.assertFalse(self.settings.fields["color_icon"].state())

    def test_a_change_made_elsewhere_shows_and_leaves_typing_alone(self):
        self.settings.fields["poll_ms"].setStringValue_("777")
        self.owner.cfg["keep_in_menu_bar"] = False
        self.settings.load({"keep_in_menu_bar"})
        self.assertFalse(self.settings.fields["keep_in_menu_bar"].state())
        self.assertEqual(self.settings.fields["poll_ms"].stringValue(), "777")

    def test_restoring_defaults_asks_first(self):
        self.owner.cfg.update(enabled=False, include_brave=True, poll_ms=500, color_icon=True, from_a_newer_version=1)
        self.settings.load(self.settings.fields)
        self.type("poll_ms", "5")
        with patch.object(settings_mac, "NSAlert") as alerts:
            alert = alerts.alloc().init()
            self.settings.actions.restore_(None)
            answered = alert.beginSheetModalForWindow_completionHandler_.call_args.args[1]
            answered(settings_mac.NSAlertFirstButtonReturn + 1)
            self.owner.apply_settings.assert_not_called()
            answered(settings_mac.NSAlertFirstButtonReturn)
        self.assertEqual(self.owner.cfg, {**DEFAULTS, "from_a_newer_version": 1})
        self.assertIs(self.owner.apply_settings.call_args.args[1], False)
        self.assertEqual(self.settings.fields["poll_ms"].stringValue(), "250")
        self.assertEqual(self.settings.error.stringValue(), "")

    def test_icon_missing_opens_the_menu_bar_page(self):
        with patch("subprocess.run") as run:
            self.settings.actions.menuBar_(None)
        command = run.call_args.args[0]
        self.assertEqual(command[0], "open")
        self.assertIn("ControlCenter-Settings", command[1])

    def test_opening_again_keeps_typing_until_it_is_closed(self):
        self.settings.fields["poll_ms"].setStringValue_("5")
        self.settings.window.isVisible.return_value = False      # hidden with Cmd-H
        self.settings.show()
        self.assertEqual(self.settings.fields["poll_ms"].stringValue(), "5")
        self.settings.window.close()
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


    def test_a_problem_shows_in_its_colour_with_a_button_where_one_helps(self):
        for alert, colour, title in ((alerts.FOLDER, "systemRedColor", "Fix…"),
                                     (alerts.ENGINE, "systemRedColor", "Open log"),
                                     (alerts.PROMPT, "systemOrangeColor", None)):
            with self.subTest(alert.key):
                self.owner.alerts = [alert]
                self.settings.refresh_status()
                self.assertEqual(self.settings.status.textColor(), getattr(settings_mac.NSColor, colour)())
                self.assertEqual(self.settings.fix_button.isHidden(), title is None)
                if title:
                    self.assertEqual(self.settings.fix_button.title(), title)
        self.settings.actions.fix_(None)
        self.owner.on_fix.assert_called_once_with()
        self.owner.alerts = []
        self.settings.refresh_status()
        self.assertTrue(self.settings.fix_button.isHidden())
        self.assertEqual(self.settings.status.textColor(), settings_mac.NSColor.secondaryLabelColor())

    def test_every_problem_fits_on_its_line(self):
        for alert in vars(alerts).values():
            if isinstance(alert, alerts.Alert):
                with self.subTest(alert.key):
                    self.settings.status.setStringValue_(alert.text)
                    needed = self.settings.status.cell().cellSize().width
                    self.assertLessEqual(needed, self.settings.status.frame().size.width)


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
