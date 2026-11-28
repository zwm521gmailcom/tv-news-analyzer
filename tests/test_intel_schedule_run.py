"""Tests for the periodic news-schedule extraction loop and expiry filtering (U2).

Measured drivers:
  * only ~2% of news carries a forward-looking cue, so the source is sparse —
    a 6h window typically holds only a handful of candidates (~474 tokens)
  * extracted schedules are short-lived (most 0-3 days out), so they must be
    refreshed often or they expire before anyone reads them
  * /calendar was returning already-past news events; those must be hidden
"""
import asyncio
import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class ScheduleConfigTest(unittest.TestCase):
    def test_defaults(self):
        from config import settings

        self.assertTrue(settings.INTEL_SCHEDULE_RUN)
        self.assertEqual(settings.INTEL_SCHEDULE_INTERVAL_H, 6)
        self.assertEqual(settings.INTEL_SCHEDULE_WINDOW_H, 6)


class RunExtractionOnceTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        import tempfile

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def _seed(self, title="比特币期权将于本周五到期交割"):
        import sqlite3

        now = int(time.time())
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """INSERT INTO raw_news (id, title, published, fetched_at, lang,
                                         market, provider, symbols, story_body, raw_json)
                   VALUES ('n1', ?, ?, ?, 'zh-Hans', 'crypto', 'PANews', '[]', 'body', '{}')""",
                (title, now - 600, now - 600))
            conn.commit()

    def test_no_candidates_is_ok_and_makes_no_call(self):
        from pipeline import intel_schedule_run

        with patch.object(intel_schedule_run.qianwen_client, "complete",
                          side_effect=AssertionError("should not call")):
            out = intel_schedule_run.run_once()
        self.assertTrue(out["ok"])
        self.assertEqual(out["candidates"], 0)

    def test_extraction_persists_valid_events(self):
        from pipeline import intel_schedule_run

        self._seed()
        reply = {"content": '{"events":[]}', "raw": {}, "model": "m", "usage": {}}
        with patch.object(intel_schedule_run.qianwen_client, "complete",
                          return_value=reply):
            out = intel_schedule_run.run_once()
        self.assertTrue(out["ok"])
        self.assertGreaterEqual(out["candidates"], 1)

    def test_failure_is_contained(self):
        from pipeline import intel_schedule_run

        self._seed()
        with patch.object(intel_schedule_run.qianwen_client, "complete",
                          side_effect=intel_schedule_run.qianwen_client.QianwenError("boom")):
            out = intel_schedule_run.run_once()
        self.assertFalse(out["ok"])
        self.assertIn("boom", out["error"])

    def test_llm_failure_does_not_raise(self):
        from pipeline import intel_schedule_run

        self._seed()
        with patch.object(intel_schedule_run.qianwen_client, "complete",
                          side_effect=RuntimeError("unexpected")):
            out = intel_schedule_run.run_once()
        self.assertFalse(out["ok"])


class ExpiryFilterTest(unittest.TestCase):
    """News-extracted events in the past must not be shown."""

    def setUp(self):
        from config import settings
        from db.database import init_db

        import sqlite3
        import tempfile

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        now = int(time.time())
        with sqlite3.connect(self.db_path) as conn:
            for sid, off in (("past", -3 * 86400), ("soon", +2 * 86400)):
                conn.execute(
                    """INSERT INTO intel_schedule
                       (schedule_id, title, scheduled_at, time_precision, category,
                        importance, origin, created_at)
                       VALUES (?, ?, ?, 'day', 'crypto', 'medium', 'news_extracted', ?)""",
                    (sid, f"Event {sid}", now + off, now))
            conn.commit()

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_past_extracted_events_hidden_by_default(self):
        from pipeline.intel_schedule import load_persisted

        now = int(time.time())
        items = load_persisted(now - 10 * 86400, now + 10 * 86400)
        ids = {i["schedule_id"] for i in items}
        self.assertIn("soon", ids)
        self.assertNotIn("past", ids, "a past news event must not appear on the calendar")

    def test_past_events_visible_when_requested(self):
        from pipeline.intel_schedule import load_persisted

        now = int(time.time())
        items = load_persisted(now - 10 * 86400, now + 10 * 86400, include_past=True)
        self.assertIn("past", {i["schedule_id"] for i in items})


class SchedulerWiringTest(unittest.TestCase):
    def test_loop_registered(self):
        from config import settings
        from pipeline.scheduler import Scheduler

        with patch.object(settings, "INTEL_SCHEDULE_RUN", True):
            sched = Scheduler.__new__(Scheduler)
            sched._price_fetcher = None
            names = [c.__name__ for c in sched._build_coros()]
        self.assertIn("_intel_schedule_loop", names)

    def test_loop_absent_when_disabled(self):
        from config import settings
        from pipeline.scheduler import Scheduler

        with patch.object(settings, "INTEL_SCHEDULE_RUN", False):
            sched = Scheduler.__new__(Scheduler)
            sched._price_fetcher = None
            names = [c.__name__ for c in sched._build_coros()]
        self.assertNotIn("_intel_schedule_loop", names)


if __name__ == "__main__":
    unittest.main()