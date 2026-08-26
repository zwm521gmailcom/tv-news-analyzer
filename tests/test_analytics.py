import os
import sqlite3
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import web.server as server


def _make_db(rows):
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute(
        """CREATE TABLE raw_news (
            id TEXT PRIMARY KEY, title TEXT, short_desc TEXT, urgency INTEGER,
            provider TEXT, published INTEGER NOT NULL, symbols TEXT,
            story_body TEXT, is_flash INTEGER NOT NULL DEFAULT 0,
            lang TEXT NOT NULL DEFAULT 'en', market TEXT NOT NULL DEFAULT 'unknown',
            fetched_at INTEGER NOT NULL, raw_json TEXT
        )"""
    )
    db.executemany(
        """INSERT INTO raw_news
           (id, title, urgency, provider, published, symbols, is_flash, lang, market, fetched_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        rows,
    )
    db.commit()
    return db


class AnalyticsApiTest(unittest.TestCase):
    def setUp(self):
        self.client = server.app.test_client()
        self.now = 1_700_000_000
        self.db = _make_db([
            ("current-1", "BTC event", 3, "Provider A", self.now - 3600, '["BTC-USD"]', 1, "en", "crypto", self.now),
            ("current-2", "Stock event", 2, "Provider A", self.now - 7200, '["NYSE:SPY"]', 0, "zh-Hans", "stock", self.now),
            ("future", "Future event", 3, "Provider F", self.now + 60, '["FUTURE"]', 0, "en", "stock", self.now),
            ("previous-1", "Previous event", 3, "Provider B", self.now - 100000, '["DXY"]', 0, "en", "forex", self.now),
            ("outside", "Outside event", 1, "Provider C", self.now - 200000, '[]', 0, "en", "economic", self.now),
        ])

    def tearDown(self):
        self.db.close()

    def test_analytics_returns_window_quality_and_comparison_fields(self):
        with patch.object(server.time, "time", return_value=self.now), patch.object(server, "get_db", return_value=self.db):
            response = self.client.get("/api/analytics?hours=24")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        for key in (
            "window", "data_as_of", "total", "coverage_hours", "avg_per_hour",
            "high_urgency_rate", "previous_total", "previous_high_urgency_rate",
            "market_hour_series", "top_source_share",
        ):
            self.assertIn(key, payload)
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["coverage_hours"], 2)
        self.assertEqual(payload["previous_total"], 1)
        self.assertEqual(payload["data_as_of"], self.now - 3600)
        self.assertEqual(payload["window"]["timezone"], "Asia/Shanghai")
        self.assertEqual(payload["high_urgency_rate"], 0.5)
        self.assertEqual(payload["previous_high_urgency_rate"], 1.0)
        self.assertEqual(len(payload["market_hour_series"]), 2)
        self.assertEqual(payload["top_source_share"], 1.0)

    def test_hour_series_keeps_date_when_window_crosses_midnight(self):
        local_midnight = ((self.now + 8 * 3600) // 86400) * 86400 - 8 * 3600
        window_now = local_midnight + 30
        db = _make_db([
            ("midnight-1", "Before midnight", 1, "Provider A", window_now - 3599, '[]', 0, "en", "stock", window_now),
            ("midnight-2", "After midnight", 1, "Provider A", window_now - 1, '[]', 0, "en", "stock", window_now),
        ])
        try:
            with patch.object(server.time, "time", return_value=window_now), patch.object(server, "get_db", return_value=db):
                response = self.client.get("/api/analytics?hours=2")
        finally:
            db.close()

        self.assertEqual(response.status_code, 200)
        hours = [row["hour"] for row in response.get_json()["hour_series"]]
        self.assertEqual(len(hours), 2)
        self.assertTrue(hours[0].endswith("23:00"))
        self.assertTrue(hours[1].endswith("00:00"))

    def test_empty_window_does_not_silently_expand_or_fabricate_data(self):
        with patch.object(server.time, "time", return_value=self.now + 500000), patch.object(server, "get_db", return_value=self.db):
            response = self.client.get("/api/analytics?hours=24")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["total"], 0)
        self.assertIsNone(payload["data_as_of"])
        self.assertEqual(payload["market_hour_series"], [])
        self.assertIsNone(payload["previous_total"])

    def test_coverage_hours_never_exceeds_selected_window(self):
        window_now = ((self.now + 8 * 3600) // 3600) * 3600 - 8 * 3600 + 30
        db = _make_db([
            ("edge-1", "Window edge one", 1, "Provider A", window_now - 3599, '[]', 0, "en", "stock", window_now),
            ("edge-2", "Window edge two", 1, "Provider A", window_now - 1, '[]', 0, "en", "stock", window_now),
        ])
        try:
            with patch.object(server.time, "time", return_value=window_now), patch.object(server, "get_db", return_value=db):
                response = self.client.get("/api/analytics?hours=1")
        finally:
            db.close()

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["total"], 2)
        self.assertEqual(payload["coverage_hours"], 1)

    def test_period_endpoint_declares_full_history_scope_and_timezone(self):
        with patch.object(server, "get_db", return_value=self.db):
            response = self.client.get("/api/analytics/period?type=day&limit=10")

        self.assertEqual(response.status_code, 200)
        payload = response.get_json()
        self.assertEqual(payload["scope"], "all_history")
        self.assertEqual(payload["timezone"], "Asia/Shanghai")
        self.assertIn("periods", payload)


if __name__ == "__main__":
    unittest.main()
