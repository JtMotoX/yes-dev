"""Which input holds up a connection: keys, clicks and drags, never the pointer."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import Quartz
import early_focus_guard_mac
import relay_mac


class InputTests(unittest.TestCase):
    def ages(self, **recent):
        kinds = {getattr(Quartz, name): age for name, age in recent.items()}
        return patch.object(Quartz, "CGEventSourceSecondsSinceLastEventType",
                            side_effect=lambda _state, kind: kinds.get(kind, 0.0 if kind == 0xFFFFFFFF else 900.0))

    def test_pointer_and_scrolling_do_not_count(self):
        with self.ages(kCGEventMouseMoved=0.0, kCGEventScrollWheel=0.0):
            self.assertEqual(relay_mac.idle_seconds(), 900.0)

    def test_keys_clicks_and_drags_count(self):
        for name in ("kCGEventKeyDown", "kCGEventFlagsChanged", "kCGEventLeftMouseDown", "kCGEventRightMouseDown",
                     "kCGEventOtherMouseDown", "kCGEventLeftMouseDragged", "kCGEventRightMouseDragged",
                     "kCGEventOtherMouseDragged"):
            with self.subTest(name), self.ages(**{name: 0.4}):
                self.assertEqual(relay_mac.idle_seconds(), 0.4)

    def test_the_focus_helper_uses_the_same_measure(self):
        with self.ages(kCGEventMouseMoved=0.0, kCGEventKeyDown=7.0):
            self.assertEqual(early_focus_guard_mac.idle_age(), relay_mac.idle_seconds())


if __name__ == "__main__":
    unittest.main()
