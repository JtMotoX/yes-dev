"""Stopping the approval engine, with owned stand-in processes and no tray."""
import importlib.machinery
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform == "win32", "Windows engine lifetime")
class EngineStopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        repo = Path(__file__).resolve().parents[1]
        loader = importlib.machinery.SourceFileLoader("yesdev_stop_test", str(repo / "yes_dev.pyw"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        cls.module = importlib.util.module_from_spec(spec)
        with patch.object(sys, "path", [str(repo), *sys.path]):
            loader.exec_module(cls.module)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="yesdev-stop-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for patcher in (patch.multiple(self.module, DATA_DIR=root, CONFIG_PATH=root / "config.json",
                                       LOG_PATH=root / "watcher.log", TRAY_LOG=root / "tray.log"),
                        patch.object(self.module, "RelayManager")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app = self.module.YesDev()
        self.app.icon = Mock()
        self.app.lifecycle = Mock()

    def engine(self):
        process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                   creationflags=subprocess.CREATE_NO_WINDOW)
        def end():
            if process.poll() is None:
                process.kill()
            process.wait()
        self.addCleanup(end)
        self.app.proc = process
        return process

    def refused(self):
        return patch.object(self.module, "run_hidden",
                            return_value=subprocess.CompletedProcess([], 1, "", "Access is denied."))

    def events(self):
        return [call.args[0] for call in self.app.lifecycle.event.call_args_list]

    def test_stop_waits_for_the_real_process_to_exit(self):
        process = self.engine()
        self.assertTrue(self.app.stop_engine())
        self.assertIsNotNone(process.poll())
        self.assertIsNone(self.app.proc)
        self.assertEqual(self.events(), ["engine_stop_requested", "engine_stopped"])

    def test_off_is_not_reported_until_the_engine_stops(self):
        process = self.engine()
        with self.refused(), patch.object(self.module.subprocess, "Popen") as launch:
            self.app.toggle_enabled()
            self.assertFalse(self.app.cfg["enabled"])
            self.assertIs(self.app.proc, process)
            self.assertIn("still approving", self.app.state())
            self.app._tick()
            self.assertIn("still approving", self.app.state())
        launch.assert_not_called()
        self.assertEqual(self.events(), ["engine_stop_requested", "engine_stop_failed"])
        self.app.icon.notify.assert_called_once()
        self.app._tick()                       # taskkill works again
        self.assertIsNotNone(process.poll())
        self.assertEqual(self.app.state(), "off")
        self.assertIsNone(self.app.proc)

    def test_option_change_never_leaves_two_engines_or_the_old_options(self):
        self.engine()
        with patch.object(self.app, "start_engine") as start:
            with self.refused():
                self.app.toggle("observe_only", restart=True)()
                self.app._tick()
                start.assert_not_called()
            self.app._tick()
            start.assert_called_once_with()

    def test_a_hung_or_missing_taskkill_is_a_failed_stop(self):
        for error in (subprocess.TimeoutExpired("taskkill", 5), OSError("not found")):
            with self.subTest(error=error):
                process = self.engine()
                with patch.object(self.module, "run_hidden", side_effect=error):
                    self.assertFalse(self.app.stop_engine())
                self.assertIs(self.app.proc, process)
                self.assertTrue(self.app.stop_engine())

    def test_an_engine_that_exits_by_itself_ends_the_retries(self):
        process = self.engine()
        with self.refused():
            self.assertFalse(self.app.stop_engine())
        process.kill()
        process.wait()
        self.app.cfg["enabled"] = False
        self.app._tick()
        self.assertEqual(self.app.state(), "off")
        self.assertIsNone(self.app.proc)


if __name__ == "__main__":
    unittest.main()
