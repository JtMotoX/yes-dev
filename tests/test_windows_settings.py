"""Settings file faults, with a private folder and no tray, engine, or relay."""
import importlib.machinery
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform == "win32", "Windows tray settings")
class WindowsSettingsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        repo = Path(__file__).resolve().parents[1]
        loader = importlib.machinery.SourceFileLoader("yesdev_settings_test", str(repo / "yes_dev.pyw"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        cls.module = importlib.util.module_from_spec(spec)
        with patch.object(sys, "path", [str(repo), *sys.path]):
            loader.exec_module(cls.module)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="yesdev-settings-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.path = self.root / "config.json"
        self.kept = self.root / "config.invalid.json"
        for patcher in (patch.multiple(self.module, DATA_DIR=self.root, CONFIG_PATH=self.path,
                                       INVALID_CONFIG_PATH=self.kept, LOG_PATH=self.root / "watcher.log",
                                       TRAY_LOG=self.root / "tray.log"),
                        patch.object(self.module, "RelayManager")):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_first_run_uses_the_normal_defaults(self):
        cfg = self.module.Config()
        self.assertEqual(dict(cfg), self.module.DEFAULTS)
        self.assertFalse(cfg.unreadable)

    def test_unreadable_settings_start_off_and_are_kept(self):
        for damaged in (b"{", b"", b"[]", b'"on"', b"\xff\xfe\x00", b'{"enabled": false'):
            with self.subTest(damaged=damaged):
                self.path.write_bytes(damaged)
                cfg = self.module.Config()
                self.assertFalse(cfg["enabled"])
                self.assertTrue(cfg.unreadable)
                self.assertEqual(self.kept.read_bytes(), damaged)
                # Off must survive the save at startup and the next launch.
                self.assertTrue(cfg.save())
                again = self.module.Config()
                self.assertFalse(again["enabled"])
                self.assertFalse(again.unreadable)

    def test_unreadable_settings_do_not_start_approving_and_say_so_once(self):
        self.path.write_bytes(b"{")
        app = self.module.YesDev()
        app.icon = Mock(visible=False)
        with patch.object(self.module.subprocess, "Popen") as launch:
            app._tick()
            app.icon.notify.assert_not_called()
            app.icon.visible = True
            app._tick()
            app._tick()
        launch.assert_not_called()
        app.icon.notify.assert_called_once()

    def test_wrong_types_fall_back_instead_of_preventing_startup(self):
        for value in ([], {}, None, 1):
            with self.subTest(value=value):
                self.path.write_text(json.dumps({"enabled": False, "notify_style": value, "burst_action": value}))
                cfg = self.module.Config()
                self.assertEqual((cfg["notify_style"], cfg["burst_action"]), ("puffs", "ask"))
                self.assertFalse(cfg["enabled"])

    def test_failed_save_keeps_the_old_file_and_is_reported(self):
        app = self.module.YesDev()
        app.icon = Mock()
        app.cfg["enabled"] = False
        self.assertTrue(app.cfg.save())
        before = self.path.read_bytes()
        app.cfg["notify_style"] = object()          # cannot be written as JSON
        app.save_config()
        self.assertEqual(self.path.read_bytes(), before)
        app.cfg["notify_style"] = "none"
        with patch.object(Path, "replace", side_effect=OSError("disk error")):
            app.save_config()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(app.icon.notify.call_count, 2)
        app.save_config()
        self.assertEqual(json.loads(self.path.read_text())["notify_style"], "none")
        self.assertEqual(app.icon.notify.call_count, 2)

    def test_byte_order_mark_and_unknown_keys_are_accepted(self):
        self.path.write_text(json.dumps({"enabled": False, "future": 1}), encoding="utf-8-sig")
        cfg = self.module.Config()
        self.assertFalse(cfg.unreadable)
        self.assertFalse(cfg["enabled"])
        self.assertTrue(cfg.save())
        self.assertEqual(json.loads(self.path.read_text())["future"], 1)


if __name__ == "__main__":
    unittest.main()
