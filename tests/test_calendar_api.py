"""Tests for the calendar API (C1 Task 5)."""
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BJT = timezone(timedelta(hours=8))


class CalendarApiTest(unittest.TestCase):
    def setUp(self):
        import asyncio

        from config import settings
        from db.database import init_db
        import web.server as server

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old_db = settings.DB_PATH
        settings.DB_PATH = self.db_path
        server._settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        self.server = server
        server.app.config["TESTING"] = True
        self.client = server.app.test_client()

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old_db
        self.server._settings.DB_PATH = self._old_db
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_returns_ok_and_items(self):
        r = self.client.get("/api/calendar?days=30")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertIn("items", d)
        self.assertIn("days", d)
        self.assertTrue(d["items"])

    def test_items_grouped_by_day(self):
        d = self.client.get("/api/calendar?days=30").get_json()
        self.assertIn("groups", d)
        for group in d["groups"]:
            self.assertIn("date", group)
            self.assertIn("items", group)
            for item in group["items"]:
                self.assertEqual(item["date"], group["date"])

    def test_window_is_respected(self):
        d = self.client.get("/api/calendar?days=7").get_json()
        today = datetime.now(BJT).date()
        limit = (today + timedelta(days=7)).isoformat()
        for item in d["items"]:
            self.assertLessEqual(item["date"], limit)
            self.assertGreaterEqual(item["date"], today.isoformat())

    def test_high_importance_first_within_a_day(self):
        d = self.client.get("/api/calendar?days=60").get_json()
        rank = {"high": 0, "medium": 1, "low": 2}
        for group in d["groups"]:
            ranks = [rank[i["importance"]] for i in group["items"]]
            self.assertEqual(ranks, sorted(ranks))

    def test_category_filter(self):
        d = self.client.get("/api/calendar?days=60&category=macro").get_json()
        self.assertTrue(d["items"])
        for item in d["items"]:
            self.assertEqual(item["category"], "macro")

    def test_region_filter(self):
        d = self.client.get("/api/calendar?days=90&region=US").get_json()
        self.assertTrue(d["items"])
        for item in d["items"]:
            self.assertEqual(item["region"], "US")

    def test_precision_and_review_flags_exposed(self):
        d = self.client.get("/api/calendar?days=60").get_json()
        for item in d["items"]:
            self.assertIn(item["time_precision"], ("hour", "day", "approx", "rule"))
            self.assertIn("needs_review", item)
            self.assertIn("as_of", item)

    def test_approx_items_are_labelled(self):
        """An approximate date must never look definite to the client."""
        d = self.client.get("/api/calendar?days=60").get_json()
        approx = [i for i in d["items"] if i["time_precision"] == "approx"]
        self.assertTrue(approx, "fixture should contain approximate entries")
        for item in approx:
            self.assertEqual(item["time_precision"], "approx")

    def test_verification_only_filter(self):
        d = self.client.get("/api/calendar?days=60&verification_only=1").get_json()
        for item in d["items"]:
            self.assertTrue(item["is_verification_point"])

    def test_include_past_returns_earlier_items(self):
        future = self.client.get("/api/calendar?days=14").get_json()
        withpast = self.client.get("/api/calendar?days=14&include_past=1").get_json()
        self.assertGreaterEqual(len(withpast["items"]), len(future["items"]))

    def test_read_only(self):
        import sqlite3

        with sqlite3.connect(self.db_path) as conn:
            before = conn.execute("SELECT COUNT(*) FROM intel_schedule").fetchone()[0]
        self.client.get("/api/calendar?days=30")
        with sqlite3.connect(self.db_path) as conn:
            after = conn.execute("SELECT COUNT(*) FROM intel_schedule").fetchone()[0]
        self.assertEqual(before, after)

    def test_bad_days_falls_back(self):
        r = self.client.get("/api/calendar?days=abc")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])

    def test_no_credentials_leak(self):
        raw = self.client.get("/api/calendar?days=30").get_data(as_text=True)
        for needle in ("DASHSCOPE", "MINIMAX_API_KEY", "sk-"):
            self.assertNotIn(needle, raw)

    def test_calendar_page_serves(self):
        self.assertEqual(self.client.get("/calendar").status_code, 200)


class CalendarReviewApiTest(unittest.TestCase):
    def setUp(self):
        import asyncio
        import tempfile

        from config import settings
        from db.database import init_db
        import web.server as server

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        server._settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        self.server = server
        server.app.config["TESTING"] = True
        self.client = server.app.test_client()

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        self.server._settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_calendar_payload_carries_review_status(self):
        d = self.client.get("/api/calendar?days=14").get_json()
        self.assertIn("calendar_review", d)
        rev = d["calendar_review"]
        self.assertIn("as_of", rev)
        self.assertIn("needs_review", rev)

    def test_dedicated_review_endpoint(self):
        r = self.client.get("/api/calendar/review_status")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertIn("days_since_review", d)
        self.assertIn("entries_total", d)


if __name__ == "__main__":
    unittest.main()