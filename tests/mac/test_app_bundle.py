"""YesDev.app: helpers start through the app, and start at login belongs to it."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import mac_app
import platform_mac


class HelperTests(unittest.TestCase):
    def test_from_source_a_helper_is_a_script_for_this_python(self):
        self.assertEqual(platform_mac.helper_command("/x/relay_mac.py"), [sys.executable, "/x/relay_mac.py"])

    def test_in_the_app_a_helper_is_the_app_itself(self):
        with patch.object(sys, "frozen", True, create=True):
            self.assertEqual(platform_mac.helper_command("/x/relay_mac.py"), [sys.executable, "--helper", "relay_mac"])

    def test_every_script_the_app_starts_is_a_known_helper_with_a_main(self):
        used = set()
        for name in ("yes_dev_mac.py", "relay_mac.py"):
            source = (ROOT / name).read_text()
            self.assertNotIn("[sys.executable", source, name)
        import yes_dev_mac as tray
        for script in (tray.WATCHER, tray.OVERLAY, tray.FOCUS_GUARD, tray.BURST_DIALOG, tray.RELAY,
                       ROOT / "early_focus_guard_mac.py"):
            used.add(Path(script).stem)
            self.assertIn("\ndef main(", Path(script).read_text(), script)
        self.assertEqual(used, set(mac_app.HELPERS))

    def run_app(self, *args):
        module = Mock()
        module.main.return_value = None
        with patch.object(sys, "argv", ["YesDev", *args]), \
             patch.object(mac_app.importlib, "import_module", return_value=module) as imported:
            code = mac_app.main()
            return code, [call.args[0] for call in imported.call_args_list], list(sys.argv)

    def test_the_helper_sees_only_its_own_arguments(self):
        self.assertEqual(self.run_app("--helper", "relay_mac", "--port", "9333"),
                         (0, ["relay_mac"], ["relay_mac", "--port", "9333"]))

    def test_without_a_helper_it_is_the_menu_bar_app(self):
        self.assertEqual(self.run_app("--settings"), (0, ["yes_dev_mac"], ["YesDev", "--settings"]))

    def test_nothing_else_can_be_started(self):
        for args in (("--helper",), ("--helper", "os"), ("--helper", "yes_dev_mac")):
            with self.subTest(args), patch("sys.stderr"):
                code, imported, _ = self.run_app(*args)
                self.assertEqual((code, imported), (2, []))


class StartAtLoginTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.plist = Path(self.temp.name) / "agent.plist"
        self.item = Mock()
        self.enabled = False
        def register(_):
            self.enabled = True
            return True, None
        def unregister(_):
            self.enabled = False
            return True, None
        self.item.registerAndReturnError_ = Mock(side_effect=register)
        self.item.unregisterAndReturnError_ = Mock(side_effect=unregister)
        environment = {k: v for k, v in os.environ.items() if k != "YESDEV_DATA_DIR"}
        for patcher in (patch.object(sys, "frozen", True, create=True),
                        patch.object(platform_mac, "PLIST_PATH", self.plist),
                        patch.object(platform_mac, "_login_item", return_value=self.item),
                        patch.object(platform_mac, "_login_item_enabled", side_effect=lambda: self.enabled),
                        patch.dict(os.environ, environment, clear=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_app_is_its_own_login_item(self):
        platform_mac.enable_autostart(Path("ignored"))
        self.assertTrue(platform_mac.autostart_enabled())
        self.assertFalse(self.plist.exists())
        platform_mac.disable_autostart()
        self.assertFalse(platform_mac.autostart_enabled())

    def test_a_refusal_is_reported(self):
        self.item.registerAndReturnError_ = Mock(return_value=(False, "not allowed"))
        with self.assertRaisesRegex(RuntimeError, "not allowed"):
            platform_mac.enable_autostart(Path("ignored"))

    def test_it_takes_over_from_the_script_once(self):
        self.plist.write_text("agent")
        self.assertTrue(platform_mac.adopt_script_autostart())
        self.assertTrue(self.enabled)
        self.assertFalse(self.plist.exists())
        self.assertFalse(platform_mac.adopt_script_autostart())
        self.item.registerAndReturnError_.assert_called_once()

    def test_it_does_not_turn_start_at_login_on_by_itself(self):
        self.assertFalse(platform_mac.adopt_script_autostart())
        self.assertFalse(self.enabled)

    def test_a_failed_takeover_keeps_the_scripts_agent(self):
        self.plist.write_text("agent")
        self.item.registerAndReturnError_ = Mock(return_value=(False, "not allowed"))
        with self.assertRaises(RuntimeError):
            platform_mac.adopt_script_autostart()
        self.assertTrue(self.plist.exists())

    def test_a_test_run_leaves_login_items_alone(self):
        self.plist.write_text("agent")
        with patch.dict(os.environ, {"YESDEV_DATA_DIR": self.temp.name}):
            self.assertFalse(platform_mac.adopt_script_autostart())
        self.assertTrue(self.plist.exists())
        self.item.registerAndReturnError_.assert_not_called()


if __name__ == "__main__":
    unittest.main()
