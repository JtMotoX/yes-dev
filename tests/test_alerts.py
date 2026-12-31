"""What counts as a problem for the user, with a fake clock and no Mac."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import alerts

FAILED = "2026-12-30 23:00:00 [ERROR]   FAILED: sheet not verified gone after AXPress"
NO_BUTTON = "2026-12-30 23:00:00 [WARN]   no button matched /^Allow$/ - left alone"
APPROVED = "2026-12-30 23:00:00 [ACTION]   APPROVED via AXPress"


class AlertTests(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        self.health = alerts.Health(clock=lambda: self.now)

    def found(self, paused=False, enabled=True, trusted=True, relay_problem=""):
        return [a.key for a in self.health.alerts(paused, enabled, trusted, relay_problem)]

    def test_nothing_is_wrong_while_on_or_off(self):
        self.assertEqual((self.found(), self.found(enabled=False, trusted=False)), ([], []))

    def test_a_pause_is_gold_and_hides_what_only_matters_while_approving(self):
        self.assertEqual(self.found(paused=True, trusted=False, relay_problem="folder"), ["paused"])
        self.assertEqual(alerts.PAUSED.level, alerts.GOLD)

    def test_a_missing_permission_counts_after_a_moment(self):
        self.assertEqual(self.found(trusted=False), [])
        self.now += alerts.SETTLE_S
        self.assertEqual(self.found(trusted=False), ["untrusted"])
        self.assertEqual(self.found(), [])
        self.assertEqual(self.found(trusted=False), [])

    def test_a_helper_counts_after_three_stops_within_a_minute(self):
        for helper in ("engine", "relay"):
            with self.subTest(helper):
                for _ in range(2):
                    self.health.stopped(helper)
                    self.now += 10
                self.assertEqual(self.found(), [])
                self.health.stopped(helper)
                self.assertEqual(self.found(), [helper])
                self.now += alerts.REPEAT_WINDOW_S - 10       # it has kept running since
                self.assertEqual(self.found(), [])
                self.health.stopped(helper)
                self.health.stopped(helper)
                self.health.stopped(helper)
                self.health.forget(helper)                    # told to stop, or changed
                self.assertEqual(self.found(), [])

    def test_stops_far_apart_never_count(self):
        for _ in range(10):
            self.health.stopped("engine")
            self.now += 31
            self.assertEqual(self.found(), [])

    def attempts(self, line, seconds, every=2):
        for _ in range(0, seconds, every):
            self.health.read_log([line])
            self.now += every

    def test_a_prompt_counts_when_it_cannot_be_approved_for_a_while(self):
        for line in (FAILED, NO_BUTTON):
            with self.subTest(line):
                self.attempts(line, 28)
                self.assertEqual(self.found(), [])
                self.attempts(line, 6)
                self.assertEqual(self.found(), ["prompt"])
                self.health.read_log([APPROVED])
                self.assertEqual(self.found(), [])

    def test_a_prompt_that_went_away_no_longer_counts(self):
        self.attempts(FAILED, 40)
        self.now += alerts.PROMPT_GONE_S
        self.assertEqual(self.found(), [])
        self.health.read_log([FAILED])
        self.assertEqual(self.found(), [])                    # a new one starts over

    def test_what_a_web_page_puts_in_the_log_is_not_a_problem(self):
        self.attempts("2026-12-30 23:00:00 [INFO] dialog found buttons: 'FAILED: sheet', 'no button matched'", 60)
        self.assertEqual(self.found(), [])

    def test_the_relay_reports_its_own_problems(self):
        for problem in ("folder", "cancelled", "unreachable"):
            self.assertEqual(self.found(relay_problem=problem), [problem])
        self.assertEqual(self.found(relay_problem="from a newer version"), [])

    def test_unreadable_settings_count_until_approval_is_on_again(self):
        self.health.settings_lost = True
        self.assertEqual(self.found(enabled=False), ["settings-lost"])
        self.assertEqual(self.found(), [])
        self.assertEqual(self.found(enabled=False), [])

    def test_red_comes_first(self):
        self.health.unsaved = True
        self.assertEqual(self.found(relay_problem="folder"), ["folder", "unsaved"])
        self.assertEqual(self.found(relay_problem="cancelled"), ["cancelled", "unsaved"])


if __name__ == "__main__":
    unittest.main()
