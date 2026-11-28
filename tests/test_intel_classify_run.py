"""Tests for the periodic topic-classification loop (U1).

Measured driver: event lifecycle is a median 1.3 hours, so a daily refresh means
events reach /topics already ~20h stale. A 6h window run every 2 hours costs
almost nothing — at 6h only ~1 event per run needs the LLM, the rest are covered
by deterministic rules.
"""
import asyncio
import os
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CUTOFF = 1_795_600_000


class ClassifyCycleTest(unittest.TestCase):
    def test_disabled_by_default_is_false(self):
        """Cost is near zero, so classification defaults ON."""
        from config import settings

        self.assertTrue(hasattr(settings, "INTEL_CLASSIFY_RUN"))
        self.assertTrue(settings.INTEL_CLASSIFY_RUN)

    def test_interval_default_is_two_hours(self):
        from config import settings

        self.assertEqual(settings.INTEL_CLASSIFY_INTERVAL_H, 2)

    def test_window_is_six_hours(self):
        from config import settings

        self.assertEqual(settings.INTEL_CLASSIFY_WINDOW_H, 6)


class RunClassifyOnceTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        import tempfile

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        import sqlite3

        with sqlite3.connect(self.db_path) as conn:
            for i, title in enumerate((
                    "Bitcoin slides to $57,300", "Crude oil inventories rise",
                    "Fed holds rates steady", "Something vague happened")):
                conn.execute(
                    """INSERT INTO raw_news
                       (id, title, published, fetched_at, lang, market,
                        urgency, provider, symbols, story_body, raw_json)
                       VALUES (?, ?, ?, ?, 'en', 'crypto', 2, 'Reuters', '[]', ?, '{}')""",
                    (f"n{i}", title, int(time.time()) - 600 * i,
                     int(time.time()) - 600 * i, "body " * 50))
            conn.commit()

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_classifies_new_events(self):
        from pipeline import intel_classify_run

        with patch.object(intel_classify_run.intel_digest, "generate_once",
                          return_value={"ok": True, "topics": 0}):
            out = intel_classify_run.run_once(use_llm=False)
        self.assertTrue(out["ok"])
        self.assertGreater(out["classified"], 0)
        self.assertGreater(out["events"], 0)

    def test_second_run_processes_nothing_new(self):
        from pipeline import intel_classify_run

        with patch.object(intel_classify_run.intel_digest, "generate_once",
                          return_value={"ok": True, "topics": 0}):
            intel_classify_run.run_once(use_llm=False)
            second = intel_classify_run.run_once(use_llm=False)
        self.assertEqual(second["classified"], 0, "known events must not repeat")

    def test_failure_is_contained(self):
        from pipeline import intel_classify_run

        with patch.object(intel_classify_run, "classify_all",
                          side_effect=RuntimeError("boom")):
            out = intel_classify_run.run_once(use_llm=False)
        self.assertFalse(out["ok"])
        self.assertIn("boom", out["error"])

    def test_empty_window_is_ok(self):
        import sqlite3

        from pipeline import intel_classify_run

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE raw_news SET published = published - 86400 * 30")
            conn.commit()
        with patch.object(intel_classify_run.intel_digest, "generate_once",
                          return_value={"ok": True, "topics": 0}):
            out = intel_classify_run.run_once(use_llm=False)
        self.assertTrue(out["ok"])
        self.assertEqual(out["events"], 0)


class SchedulerWiringTest(unittest.TestCase):
    def test_loop_registered_when_enabled(self):
        from config import settings
        from pipeline.scheduler import Scheduler

        with patch.object(settings, "INTEL_CLASSIFY_RUN", True):
            sched = Scheduler.__new__(Scheduler)
            sched._price_fetcher = None
            names = [c.__name__ for c in sched._build_coros()]
        self.assertIn("_intel_classify_loop", names)

    def test_loop_absent_when_disabled(self):
        from config import settings
        from pipeline.scheduler import Scheduler

        with patch.object(settings, "INTEL_CLASSIFY_RUN", False):
            sched = Scheduler.__new__(Scheduler)
            sched._price_fetcher = None
            names = [c.__name__ for c in sched._build_coros()]
        self.assertNotIn("_intel_classify_loop", names)

    def test_news_polling_survives_classify_crash(self):
        from pipeline import scheduler as sched_mod

        sched = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
        sched._stop_event = asyncio.Event()

        async def boom(*a, **kw):
            raise RuntimeError("classify exploded")

        async def drive():
            with patch.object(sched_mod.intel_classify_run, "run_once", side_effect=boom):
                task = asyncio.create_task(sched._intel_classify_loop())
                await asyncio.sleep(0.05)
                alive = not task.done()
                sched._stop_event.set()
                try:
                    await asyncio.wait_for(task, timeout=2)
                except (asyncio.TimeoutError, RuntimeError):
                    task.cancel()
                return alive

        self.assertTrue(asyncio.run(drive()), "loop must swallow its own errors")


if __name__ == "__main__":
    unittest.main()