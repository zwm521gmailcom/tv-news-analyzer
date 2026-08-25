import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


class TimelineFrontendTimeseriesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (ROOT / "web" / "timeline.html").read_text(encoding="utf-8")

    def test_period_view_has_data_status_and_change_regions(self):
        self.assertIn('class="period-data-status"', self.html)
        self.assertIn('class="period-change-strip"', self.html)
        self.assertIn("data_as_of", self.html)
        self.assertIn("coverage_ratio", self.html)
        self.assertIn("trend", self.html)

    def test_global_narrative_is_separate_from_period_insight(self):
        self.assertIn("global-narrative-section", self.html)
        self.assertIn("AI 全局叙事 · 过去 24h", self.html)

    def test_api_failures_are_not_rendered_as_successful_empty_data(self):
        self.assertIn("if (!resp.ok)", self.html)
        self.assertIn("resp.ok", self.html)

    def test_dynamic_global_content_uses_html_escaping(self):
        self.assertIn("escapeHtml(first.theme", self.html)
        self.assertIn("escapeHtml(ins.title", self.html)


if __name__ == "__main__":
    unittest.main()
