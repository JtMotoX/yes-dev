"""The Stay on for countdown, with a fake clock and no tray or engine process."""
from datetime import datetime, timedelta
import importlib.machinery
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


@unittest.skipUnless(sys.platform == "win32", "Windows tray timer")
class DisarmTimerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        repo = Path(__file__).resolve().parents[1]
        loader = importlib.machinery.SourceFileLoader("yesdev_timer_test", str(repo / "yes_dev.pyw"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        cls.module = importlib.util.module_from_spec(spec)
        with patch.object(sys, "path", [str(repo), *sys.path]):
            loader.exec_module(cls.module)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="yesdev-timer-")
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.now = datetime(2026, 1, 1, 12)
        clock = Mock(wraps=datetime)
        clock.now.side_effect = lambda *_: self.now
        self.engines = []
        def launch(*args, **kwargs):
            process = Mock(pid=1000 + len(self.engines))
            process.poll.return_value = None
            self.engines.append(process)
            return process
        def kill(*args, **kwargs):
            self.engines[-1].poll.return_value = 1
            return Mock(returncode=0, stderr="")
        for patcher in (patch.multiple(self.module, DATA_DIR=root, CONFIG_PATH=root / "config.json",
                                       LOG_PATH=root / "watcher.log", TRAY_LOG=root / "tray.log",
                                       datetime=clock),
                        patch.object(self.module, "RelayManager"),
                        patch.object(self.module, "run_hidden", side_effect=kill),
                        patch.object(self.module.time, "sleep"),
                        patch.object(self.module.subprocess, "Popen", side_effect=launch)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.app = self.module.YesDev()
        self.app.cfg["arm_minutes"] = 60
        self.app._tick()
        self.deadline = self.now + timedelta(minutes=60)
        self.assertEqual(self.app.disarm_at, self.deadline)

    def later(self, minutes):
        self.now += timedelta(minutes=minutes)

    def test_changing_an_option_does_not_extend_the_time(self):
        self.later(50)
        self.app.set_value("poll_ms", 150, restart=True)()
        self.app.toggle("observe_only", restart=True)()
        self.assertEqual(len(self.engines), 3)
        self.assertEqual(self.app.disarm_at, self.deadline)

    def test_an_engine_that_died_does_not_extend_the_time(self):
        self.later(50)
        self.engines[-1].poll.return_value = 1
        self.app._tick()
        self.assertEqual(len(self.engines), 2)
        self.assertEqual(self.app.disarm_at, self.deadline)

    def test_a_burst_pause_does_not_extend_the_time(self):
        self.later(50)
        self.app._pause("burst guard", resume_after=60)
        self.later(2)
        self.app._tick()
        self.assertEqual(len(self.engines), 2)
        self.assertEqual(self.app.disarm_at, self.deadline)

    def test_time_that_ran_out_during_a_pause_starts_no_engine(self):
        self.later(59.5)
        self.app._pause("burst guard", resume_after=60)
        self.later(2)
        self.app._tick()
        self.assertEqual(self.app.paused_reason, "timer expired")
        self.assertEqual(len(self.engines), 1)

    def test_turning_on_again_starts_a_new_countdown(self):
        self.later(61)
        self.app._tick()
        self.assertEqual(self.app.paused_reason, "timer expired")
        self.app.toggle_enabled()
        self.assertIsNone(self.app.disarm_at)
        self.app.toggle_enabled()
        self.assertEqual(self.app.disarm_at, self.now + timedelta(minutes=60))
        self.app._tick()
        self.assertIsNone(self.app.paused_reason)

    def test_an_engine_that_will_not_stop_keeps_a_countdown(self):
        engine = self.engines[-1]
        expired = self.module.subprocess.TimeoutExpired("engine", 2)
        with patch.object(self.module, "run_hidden", return_value=Mock(returncode=1, stderr="")), \
             patch.object(engine, "wait", side_effect=expired):
            self.later(50)
            self.app.toggle("observe_only", restart=True)()
            self.assertEqual(self.app.disarm_at, self.deadline)
            self.app.toggle_enabled()
            self.assertIsNone(self.app.disarm_at)
            self.app.toggle_enabled()
            deadline = self.now + timedelta(minutes=60)
            self.assertEqual(self.app.disarm_at, deadline)
            self.app._tick()
            self.assertEqual(len(self.engines), 1)
        self.later(1)
        self.app._tick()                       # taskkill works again
        self.assertEqual(len(self.engines), 2)
        self.assertEqual(self.app.disarm_at, deadline)

    def test_choosing_a_time_starts_or_clears_the_countdown(self):
        self.later(50)
        self.app.set_value("arm_minutes", 15)()
        self.assertEqual(self.app.disarm_at, self.now + timedelta(minutes=15))
        self.app.set_value("arm_minutes", 0)()
        self.app.set_value("poll_ms", 750, restart=True)()
        self.assertIsNone(self.app.disarm_at)


if __name__ == "__main__":
    unittest.main()
