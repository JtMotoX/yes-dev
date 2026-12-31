"""Closing the automation banner, on a stand-in for the browser's tree."""
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import watcher_mac as watcher

PID = 101
MESSAGE = "Brave is being controlled by automated test software"


class Node:
    def __init__(self, role="AXGroup", *children, title="", value="", subrole=None):
        self.attributes = {"AXRole": role, "AXSubrole": subrole, "AXTitle": title, "AXValue": value,
                           "AXChildren": list(children)}


def button(title):
    return Node("AXButton", title=title)


def infobar(message=MESSAGE, buttons=("Turn off in settings",), close="Close"):
    """The shape read from Brave 159 on macOS 27.3."""
    return Node("AXGroup", Node(), Node("AXGroup", Node("AXStaticText", value=message), *map(button, buttons)),
                Node("AXGroup", button(close)), title="Infobar", subrole="AXApplicationAlertDialog")


def window(*bars):
    page = Node("AXWebArea", infobar())      # a page that imitates the banner
    container = Node("AXGroup", *bars, title="Infobar Container", subrole="AXApplicationGroup")
    return Node("AXWindow", Node("AXToolbar", button("Close")),
                Node("AXGroup", Node("AXGroup", container, page)))


class BannerTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.windows = []
        self.pressed = []
        self.works = True
        self.alive = True
        self.hidden = False
        self.reads = set()
        self.engine = watcher.Engine()
        self.engine.log = Mock()
        for target, name, value in (
                (watcher, "_attr", self.read), (watcher, "AXUIElementCreateApplication", lambda pid: pid),
                (watcher, "AXUIElementPerformAction", self.press), (watcher.os, "kill", self.kill),
                (watcher.time, "monotonic", lambda: self.now), (watcher.time, "sleep", self.sleep)):
            patcher = patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def read(self, element, name):
        if element == PID:
            return {"AXWindows": self.windows, "AXHidden": self.hidden}.get(name)
        self.reads.add(id(element))
        return element.attributes.get(name)

    def press(self, element, action):
        self.pressed.append((element.attributes["AXTitle"], action, round(self.now - 100, 2)))
        if self.works:
            self.windows = [window() for _ in self.windows]   # one press closes it everywhere
        return 0

    def kill(self, pid, signal):
        self.assertEqual((pid, signal), (PID, 0), "only asks whether the browser runs")
        if not self.alive:
            raise ProcessLookupError

    def sleep(self, seconds):
        self.assertGreater(seconds, 0)
        self.now += seconds

    def approve(self):
        self.engine._banners[PID] = watcher._BannerWatch(self.now)

    def logged(self, text):
        return [call for call in self.engine.log.call_args_list if text in call.args[0]]

    def test_closes_with_the_close_button_only(self):
        self.windows = [window(infobar()), window(infobar())]
        self.approve()
        self.engine._pause(0.5)
        self.assertEqual(self.pressed, [("Close", "AXPress", 0.0)])
        self.assertEqual(len(self.logged("banner closed")), 1)
        self.assertFalse([c for c in self.engine.log.call_args_list if "ACTION" in c.args],
                         "a closed banner is not an approval")

    def test_late_banner_is_closed_within_one_check(self):
        self.windows = [window()]
        self.approve()
        self.engine._pause(1.02)
        self.windows = [window(infobar())]
        self.engine._pause(0.1)
        self.assertEqual(len(self.pressed), 1)
        self.assertLessEqual(self.pressed[0][2], 1.02 + watcher.BANNER_POLL_S + 0.01)

    def test_hidden_browser_loses_its_banner_when_it_is_shown(self):
        """Keep open hides the browser right after the approval, maybe for hours."""
        self.windows = [window()]                # what a hidden browser keeps reporting
        self.approve()
        self.engine._pause(0.2)
        self.hidden = True
        self.engine._pause(3600)
        self.assertEqual(self.pressed, [])
        self.hidden = False
        self.engine._pause(0.3)
        self.windows = [window(infobar())]       # it catches up just after
        shown = self.now
        self.engine._pause(0.2)
        self.assertEqual(len(self.pressed), 1)
        self.assertLessEqual(self.pressed[0][2] - (shown - 100), 0.07)

    def test_hidden_browser_is_not_searched(self):
        self.windows, self.hidden = [window(infobar())], True
        self.approve()
        self.reads.clear()
        self.engine._pause(5)
        inside = self.windows[0].attributes["AXChildren"][1]
        self.assertNotIn(id(inside), self.reads)
        self.assertEqual(self.pressed, [])

    def test_banner_that_comes_back_much_later_is_closed_within_a_second(self):
        self.windows = [window(infobar())]
        self.approve()
        self.engine._pause(600)
        self.windows = [window(infobar())]       # another direct connection ended
        self.engine._pause(1.1)
        self.assertEqual(len(self.pressed), 2)
        self.assertEqual(len(self.logged("banner closed")), 2)

    def test_other_messages_and_imitations_in_a_page_are_left_alone(self):
        self.windows = [window(infobar("Restore pages?", ("Restore",)),
                               infobar("Is Brave being controlled by automated test software"))]
        self.approve()
        self.engine._pause(11)
        self.assertEqual(self.pressed, [])

    def test_never_presses_another_button_when_close_is_missing(self):
        self.windows = [window(infobar(close="Schliessen"))]
        self.approve()
        self.engine._pause(60)
        self.assertEqual(self.pressed, [])
        self.assertEqual(len(self.logged("could not be closed")), 1)

    def test_an_ignored_press_is_repeated_ever_less_often(self):
        self.works = False
        self.windows = [window(infobar())]
        self.approve()
        self.engine._pause(1.2)
        self.assertEqual(len(self.pressed), 3)
        self.engine._pause(10)
        tried = len(self.pressed)
        self.assertLessEqual(tried, 21)
        self.engine._pause(300)
        self.assertLessEqual(len(self.pressed) - tried, 5)
        self.assertEqual(len(self.logged("could not be closed")), 1)

    def test_waits_for_a_browser_that_cannot_be_read(self):
        self.windows = [Node("AXWindow")]        # full screen on another desktop
        self.approve()
        self.engine._pause(60)
        self.windows = [window(infobar())]
        self.engine._pause(0.3)
        self.assertEqual(len(self.pressed), 1)

    def test_stops_when_the_browser_quits(self):
        self.approve()
        self.alive = False
        self.engine._pause(0.1)
        self.assertFalse(self.engine._banners)

    def test_a_quiet_browser_is_looked_at_once_a_second(self):
        self.windows = [window()]
        self.approve()
        self.engine._pause(12)
        with patch.object(watcher, "_find_banner", return_value=None) as look:
            self.engine._pause(60)
        self.assertLessEqual(look.call_count, 61)

    def test_a_restarted_engine_looks_again_unless_it_only_observes(self):
        for observe in (False, True):
            with self.subTest(observe=observe), patch.object(watcher, "is_trusted", return_value=True):
                engine = watcher.Engine(observe=observe)
                engine.log, engine.chrome_pids = Mock(), lambda: [PID]
                engine.sweep = Mock(side_effect=SystemExit)
                with self.assertRaises(SystemExit):
                    engine.run()
                self.assertEqual(PID in engine._banners, not observe)
    def test_nothing_is_read_without_an_approval(self):
        self.windows = [window(infobar())]
        self.engine._pause(5)
        self.assertEqual((self.reads, self.pressed, self.now), (set(), [], 105.0))

    def test_pages_are_not_searched(self):
        self.windows = [window()]
        page = self.windows[0].attributes["AXChildren"][1].attributes["AXChildren"][0].attributes["AXChildren"][1]
        self.approve()
        self.engine._pause(0.1)
        self.assertIn(id(page), self.reads)
        self.assertNotIn(id(page.attributes["AXChildren"][0]), self.reads)

    def test_an_error_ends_the_search_and_not_the_engine(self):
        self.engine._check_banner = Mock(side_effect=RuntimeError("AX"))
        self.approve()
        self.engine._pause(0.1)
        self.assertFalse(self.engine._banners)


if __name__ == "__main__":
    unittest.main()
