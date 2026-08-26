import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web.server as server


class AnalyticsFrontendTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server.app.config["TESTING"] = True
        with open(os.path.join(os.path.dirname(__file__), "..", "web", "analytics.html"), encoding="utf-8") as page:
            cls.html = page.read()
        with open(os.path.join(os.path.dirname(__file__), "..", "web", "analytics.js"), encoding="utf-8") as script:
            cls.js = script.read()

    def test_page_has_information_evaluation_controls_and_kpis(self):
        for element_id in (
            "hoursSelect", "refreshAnalytics", "analysisStatus", "dataAsOf",
            "k-total", "k-coverage", "k-avg", "k-high", "k-dominant", "k-concentration",
        ):
            self.assertIn(f'id="{element_id}"', self.html)

    def test_page_has_current_and_historical_time_series(self):
        for canvas_id in (
            "chartTimeline", "chartMarketHour", "chartMarket", "chartUrgency",
            "chartLangMarket", "chartDaily", "chartWeekly", "chartMonthly",
        ):
            self.assertIn(f'id="{canvas_id}"', self.html)
        self.assertIn("全历史", self.html)
        self.assertIn("market_hour_series", self.js)
        self.assertIn("未分类信息占比最高", self.js)
        self.assertIn("占比最高分类", self.html)

    def test_page_handles_error_empty_state_and_refresh_without_silent_fallback(self):
        for marker in ("analyticsError", "analyticsEmpty", "loadAll", "refreshAnalytics"):
            self.assertIn(marker, self.html + self.js)
        self.assertIn("response.ok", self.js)
        self.assertNotIn("fallbackExpanded", self.js)
        self.assertNotIn("已自动切换到近7天", self.html + self.js)


if __name__ == "__main__":
    unittest.main()
