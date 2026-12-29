"""Which browser a data folder belongs to, and which of its processes is the browser."""
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import AppKit
import relay_mac

SUPPORT = Path.home() / "Library/Application Support"


class BrowserFolderTests(unittest.TestCase):
    def test_standard_folders_name_their_browser(self):
        for folder, bundle in relay_mac.BROWSERS.items():
            self.assertEqual(relay_mac.browser_for(SUPPORT / folder).bundle, bundle)

    def test_any_other_folder_is_never_opened(self):
        for folder in ("/tmp", SUPPORT, SUPPORT / "Google/Chrome/Default", SUPPORT / "Google"):
            self.assertIsNone(relay_mac.browser_for(folder))


class BrowserProcessTests(unittest.TestCase):
    def setUp(self):
        self.process = subprocess.Popen(["/bin/sleep", "60"])
        self.addCleanup(self.stop)
        self.listed = [self.process.pid]
        app = Mock()
        app.runningApplicationsWithBundleIdentifier_ = lambda _: [
            Mock(processIdentifier=Mock(return_value=pid)) for pid in self.listed]
        patcher = patch.object(AppKit, "NSRunningApplication", app)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.browser = relay_mac.MacBrowser("com.example.browser")

    def stop(self):
        self.process.kill()
        self.process.wait()

    def test_a_live_browser_is_never_mistaken_for_one_that_quit(self):
        self.assertEqual(self.browser.pid(), self.process.pid)
        for listed in ([], [999999], [999999, self.process.pid]):
            self.listed = listed
            self.assertEqual(self.browser.pid(), self.process.pid)

    def test_a_browser_that_quit_is_gone_and_its_successor_is_found(self):
        self.browser.pid()
        self.stop()
        self.listed = []
        self.assertIsNone(self.browser.pid())
        self.listed = [999999]
        self.assertEqual(self.browser.pid(), 999999)


if __name__ == "__main__":
    unittest.main()
