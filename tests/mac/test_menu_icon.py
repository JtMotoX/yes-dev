"""The menu bar icon: plain by default, one symbol per state, colour as a choice."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from PIL import Image
import yes_dev_mac as tray
from settings_model import DEFAULTS

import alerts

CALM = ("on", "off", "observing")
STATES = CALM + tray.NEEDS_USER


class MenuIconTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = patch.object(tray, "DATA_DIR", Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app = tray.YesDev.__new__(tray.YesDev)
        self.app.cfg = dict(DEFAULTS)
        self.app._icon_shown = self.app._icon = None
        self.app._template = True

    def test_the_plain_icon_is_only_transparency(self):
        for state in CALM:
            image = Image.open(tray.plain_icon_path(state))
            self.assertEqual(image.height, tray.PLAIN_H_PT * tray.ICON_SCALE)
            red, green, blue, alpha = image.split()
            self.assertEqual([c.getextrema() for c in (red, green, blue)], [(0, 0)] * 3)
            self.assertGreater(alpha.getextrema()[1], 100)

    def test_every_state_looks_different_without_colour(self):
        self.assertEqual(len({Path(tray.plain_icon_path(s)).read_bytes() for s in STATES}), len(STATES))
        self.assertEqual(len({Image.open(tray.plain_icon_path(s)).size for s in STATES}), 1)

    def test_what_needs_the_user_is_gold_or_red_also_on_the_plain_icon(self):
        for state, colour in (("paused", tray.GOLD), ("warning", tray.GOLD), ("fatal", tray.RED)):
            with self.subTest(state):
                self.app._show_icon("on")
                self.app._show_icon(state)
                self.assertFalse(self.app._icon_nsimage.isTemplate())
                red, green, blue, _ = Image.open(tray.plain_icon_path(state)).split()
                self.assertEqual([c.getextrema() for c in (red, green, blue)], [(v, v) for v in colour])
        self.app._show_icon("on")
        self.assertTrue(self.app._icon_nsimage.isTemplate())

    def test_the_most_urgent_problem_decides_the_icon(self):
        self.app.paused_reason = None
        for found, paused, expected in (([], None, "on"), ([alerts.PROMPT], None, "warning"),
                                        ([alerts.ENGINE, alerts.PROMPT], None, "fatal"),
                                        ([alerts.PAUSED], "burst guard", "paused")):
            self.app.alerts, self.app.paused_reason = found, paused
            self.assertEqual(self.app.icon_state(), expected)

    def test_plain_is_the_default_and_follows_the_menu_bar(self):
        self.app._show_icon("on")
        self.assertEqual(self.app.icon, tray.plain_icon_path("on"))
        self.assertTrue(self.app.template)
        self.assertTrue(self.app._icon_nsimage.isTemplate())

    def test_changing_the_setting_changes_the_icon_at_once_and_back(self):
        self.app._show_icon("on")
        self.app.cfg["color_icon"] = True
        self.app._show_icon("on")
        self.assertEqual(self.app.icon, tray.icon_path("on"))
        self.assertFalse(self.app._icon_nsimage.isTemplate())
        self.app.cfg["color_icon"] = False
        self.app._show_icon("on")
        self.assertEqual(self.app.icon, tray.plain_icon_path("on"))
        self.assertTrue(self.app._icon_nsimage.isTemplate())

    def test_it_is_drawn_only_when_something_changed(self):
        with patch.object(self.app, "_size_icon") as sized:
            for state in ("on", "on", "paused", "paused"):
                self.app._show_icon(state)
        self.assertEqual(sized.call_count, 2)


if __name__ == "__main__":
    unittest.main()
