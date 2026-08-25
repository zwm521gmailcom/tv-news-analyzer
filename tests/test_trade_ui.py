"""Static regression checks for the AI trading dashboard layout."""

from pathlib import Path
import re
import unittest


ROOT = Path(__file__).resolve().parents[1]


class TradeUiRegressionTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "web" / "trade.html").read_text(encoding="utf-8")
        cls.js = (ROOT / "web" / "trade.js").read_text(encoding="utf-8")
        cls.i18n = (ROOT / "web" / "i18n.js").read_text(encoding="utf-8")

    def test_dashboard_has_clear_first_screen_regions(self):
        for element_id in (
            "systemBanner",
            "coreMetrics",
            "scheduleList",
            "riskSummary",
            "controlPanel",
        ):
            self.assertIn(f'id="{element_id}"', self.html)

    def test_existing_detail_tabs_and_actions_are_preserved(self):
        for element_id in (
            "panel-decisions",
            "panel-positions",
            "panel-history",
            "panel-reflection",
            "btnPause",
            "btnResume",
            "btnRunDaily",
            "btnRunReview",
            "btnRunReflect",
        ):
            self.assertIn(f'id="{element_id}"', self.html)

    def test_schedule_renderer_exposes_next_run_and_failure_state(self):
        for function_name in ("renderSystemBanner", "renderScheduleList", "nextRunLabel"):
            self.assertRegex(self.js, rf"function\s+{function_name}\s*\(")
        self.assertIn("fail_count", self.js)
        self.assertIn("alert.active", self.js)
        self.assertIn("nextRunLabel", self.js)

    def test_new_copy_exists_in_both_languages(self):
        for key in ("system_banner", "next_run", "schedule_title", "risk_title"):
            # Each new label must be present in both locale objects. The
            # existing file contains other `zh`/`en` keys, so count the
            # locale-independent key occurrences instead of splitting on a
            # nested translation key.
            self.assertGreaterEqual(self.i18n.count(key), 2, key)

    def test_responsive_styles_prevent_dashboard_overflow(self):
        self.assertIn("@media (max-width: 720px)", self.html)
        self.assertRegex(self.html, r"\.schedule-list\s*\{[^}]*display:\s*flex")


if __name__ == "__main__":
    unittest.main()
