"""Tests for the optional daily intelligence auto-run (v1.4).

The hard requirement: an inference failure must never disturb news polling.
Auto-run is OFF by default because each run costs real tokens (~58k measured).
"""
import asyncio
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BJT = timezone(timedelta(hours=8))


class DueLogicTest(unittest.TestCase):
    def test_disabled_by_default(self):
        from config import settings
        from pipeline.intel_auto import is_enabled

        with patch.object(settings, "INTEL_AUTO_RUN", False):
            self.assertFalse(is_enabled())

    def test_enabled_when_flag_set(self):
        from config import settings
        from pipeline.intel_auto import is_enabled

        with patch.object(settings, "INTEL_AUTO_RUN", True):
            self.assertTrue(is_enabled())

    def test_due_after_scheduled_time_when_never_run(self):
        from pipeline.intel_auto import is_due

        now = datetime(2026, 11, 26, 5, 0, tzinfo=BJT)
        self.assertTrue(is_due(now=now, last_run_date=None, hour=4, minute=10))

    def test_not_due_before_scheduled_time(self):
        from pipeline.intel_auto import is_due

        now = datetime(2026, 11, 26, 3, 0, tzinfo=BJT)
        self.assertFalse(is_due(now=now, last_run_date=None, hour=4, minute=10))

    def test_not_due_twice_same_day(self):
        from pipeline.intel_auto import is_due

        now = datetime(2026, 11, 26, 9, 0, tzinfo=BJT)
        self.assertFalse(is_due(now=now, last_run_date="2026-11-26", hour=4, minute=10))

    def test_due_next_day(self):
        from pipeline.intel_auto import is_due

        now = datetime(2026, 11, 27, 4, 30, tzinfo=BJT)
        self.assertTrue(is_due(now=now, last_run_date="2026-11-26", hour=4, minute=10))

    def test_missed_window_still_runs_later_that_day(self):
        """A restart at 20:00 should still run today's job, not skip to tomorrow."""
        from pipeline.intel_auto import is_due

        now = datetime(2026, 11, 26, 20, 0, tzinfo=BJT)
        self.assertTrue(is_due(now=now, last_run_date="2026-11-25", hour=4, minute=10))


class RunOnceTest(unittest.TestCase):
    def test_success_records_state_and_sweeps(self):
        from pipeline import intel_auto

        calls = []

        def fake_prepare(**kw):
            calls.append("prepare")
            return {"ok": True, "run_id": "r1"}

        def fake_reason(run_id):
            calls.append("reason")
            return {"ok": True, "run_id": run_id}

        def fake_commit(run_id, result_path=None):
            calls.append("commit")
            return {"ok": True, "run_id": run_id, "imported": {"threads": 2}}

        def fake_sweep(**kw):
            calls.append("sweep")
            return {"ok": True, "expired": 1}

        saved = {}
        with patch.object(intel_auto.intel_cycle, "prepare_run", side_effect=fake_prepare), \
             patch.object(intel_auto.intel_cycle, "reason_run", side_effect=fake_reason), \
             patch.object(intel_auto.intel_cycle, "commit_run", side_effect=fake_commit), \
             patch.object(intel_auto.intel_cycle, "sweep_expired_scenarios", side_effect=fake_sweep), \
             patch.object(intel_auto, "_save_state", side_effect=lambda k, v: saved.update({k: v})):
            out = intel_auto.run_once()

        self.assertTrue(out["ok"])
        self.assertEqual(calls, ["prepare", "reason", "commit", "sweep"])
        self.assertIn("intel_auto_last_date", saved)

    def test_inference_failure_is_recorded_not_raised(self):
        from pipeline import intel_auto

        saved = {}
        with patch.object(intel_auto.intel_cycle, "prepare_run",
                          return_value={"ok": True, "run_id": "r1"}), \
             patch.object(intel_auto.intel_cycle, "reason_run",
                          return_value={"ok": False, "error": "model reply is not valid JSON"}), \
             patch.object(intel_auto, "_save_state", side_effect=lambda k, v: saved.update({k: v})):
            out = intel_auto.run_once()

        self.assertFalse(out["ok"])
        self.assertEqual(out["stage"], "reason")
        self.assertIn("intel_auto_last_status", saved)
        self.assertEqual(saved["intel_auto_last_status"], "fail")

    def test_failure_still_marks_the_day_attempted(self):
        """Otherwise a broken model would retry every minute all day."""
        from pipeline import intel_auto

        saved = {}
        with patch.object(intel_auto.intel_cycle, "prepare_run",
                          return_value={"ok": False, "error": "no_news"}), \
             patch.object(intel_auto, "_save_state", side_effect=lambda k, v: saved.update({k: v})):
            intel_auto.run_once()
        self.assertIn("intel_auto_last_date", saved)

    def test_exception_is_contained(self):
        from pipeline import intel_auto

        with patch.object(intel_auto.intel_cycle, "prepare_run",
                          side_effect=RuntimeError("boom")), \
             patch.object(intel_auto, "_save_state"):
            out = intel_auto.run_once()
        self.assertFalse(out["ok"])
        self.assertIn("boom", out["error"])

    def test_commit_failure_reported(self):
        from pipeline import intel_auto

        with patch.object(intel_auto.intel_cycle, "prepare_run",
                          return_value={"ok": True, "run_id": "r1"}), \
             patch.object(intel_auto.intel_cycle, "reason_run", return_value={"ok": True}), \
             patch.object(intel_auto.intel_cycle, "commit_run",
                          return_value={"ok": False, "error": "hash mismatch"}), \
             patch.object(intel_auto, "_save_state"):
            out = intel_auto.run_once()
        self.assertFalse(out["ok"])
        self.assertEqual(out["stage"], "commit")


class SchedulerIntegrationTest(unittest.TestCase):
    def test_loop_not_started_when_disabled(self):
        from config import settings
        from pipeline.scheduler import Scheduler

        with patch.object(settings, "INTEL_AUTO_RUN", False):
            sched = Scheduler.__new__(Scheduler)
            sched._price_fetcher = None
            names = [c.__name__ for c in sched._build_coros()]
        self.assertIn("_poll_loop", names)
        self.assertNotIn("_intel_auto_loop", names)

    def test_loop_started_when_enabled(self):
        from config import settings
        from pipeline.scheduler import Scheduler

        with patch.object(settings, "INTEL_AUTO_RUN", True):
            sched = Scheduler.__new__(Scheduler)
            sched._price_fetcher = None
            names = [c.__name__ for c in sched._build_coros()]
        self.assertIn("_intel_auto_loop", names)

    def test_news_polling_survives_intel_failure(self):
        """The whole point: inference trouble must not stop the news feed."""
        from pipeline import scheduler as sched_mod

        sched = sched_mod.Scheduler.__new__(sched_mod.Scheduler)
        sched._stop_event = asyncio.Event()

        async def boom():
            raise RuntimeError("intel exploded")

        async def drive():
            with patch.object(sched_mod.intel_auto, "is_enabled", return_value=True), \
                 patch.object(sched_mod.intel_auto, "is_due", return_value=True), \
                 patch.object(sched_mod.intel_auto, "run_once", side_effect=boom), \
                 patch.object(sched_mod, "_load_intel_state", return_value={}), \
                 patch.object(sched_mod, "_persist_intel_state"):
                task = asyncio.create_task(sched._intel_auto_loop())
                await asyncio.sleep(0.05)
                alive = not task.done()
                sched._stop_event.set()
                try:
                    await asyncio.wait_for(task, timeout=2)
                except (asyncio.TimeoutError, RuntimeError):
                    task.cancel()
                return alive

        self.assertTrue(asyncio.run(drive()), "auto loop must swallow its own errors")


class AutoStatusApiTest(unittest.TestCase):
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

    def test_reports_configured_state(self):
        """Pin the flag: the developer's real .env must not decide the outcome."""
        from config import settings

        with patch.object(settings, "INTEL_AUTO_RUN", False):
            d = self.client.get("/api/intel/auto_status").get_json()
            self.assertTrue(d["ok"])
            self.assertFalse(d["enabled"])
            self.assertIn("schedule", d)
        with patch.object(settings, "INTEL_AUTO_RUN", True):
            self.assertTrue(self.client.get("/api/intel/auto_status").get_json()["enabled"])

    def test_reports_last_attempt(self):
        from pipeline import intel_auto

        intel_auto._save_state(intel_auto.STATE_LAST_DATE, "2026-11-26")
        intel_auto._save_state(intel_auto.STATE_LAST_STATUS, "fail")
        intel_auto._save_state(intel_auto.STATE_LAST_ERROR, "model reply is not valid JSON")
        d = self.client.get("/api/intel/auto_status").get_json()
        self.assertEqual(d["last_date"], "2026-11-26")
        self.assertEqual(d["last_status"], "fail")
        self.assertIn("not valid JSON", d["last_error"])

    def test_no_credentials_leak(self):
        raw = self.client.get("/api/intel/auto_status").get_data(as_text=True)
        for needle in ("DASHSCOPE_API_KEY", "sk-", "Bearer "):
            self.assertNotIn(needle, raw)


class SystemPanelTest(unittest.TestCase):
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def test_panel_elements_exist(self):
        html = open(os.path.join(self.ROOT, "web", "system.html"), encoding="utf-8").read()
        for el in ("intelAutoEnabled", "intelAutoLastAt", "intelAutoStatus", "intelAutoModel"):
            self.assertIn(el, html)

    def test_renderer_calls_endpoint(self):
        js = open(os.path.join(self.ROOT, "web", "system.js"), encoding="utf-8").read()
        self.assertIn("/api/intel/auto_status", js)
        self.assertIn("renderIntelAuto", js)

    def test_token_cost_is_disclosed(self):
        html = open(os.path.join(self.ROOT, "web", "system.html"), encoding="utf-8").read()
        self.assertIn("token", html)


class StateReconciliationTest(unittest.TestCase):
    """A manual commit must clear a stale auto-run failure for the same run."""

    def test_manual_commit_clears_failed_state(self):
        import asyncio
        import sqlite3
        import tempfile

        from config import settings
        from db.database import init_db
        from pipeline import intel_auto, intel_cycle

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        root = tempfile.mkdtemp(prefix="intel-recon-")
        old_db, old_root = settings.DB_PATH, getattr(settings, "INTEL_TASK_ROOT", "")
        settings.DB_PATH, settings.INTEL_TASK_ROOT = db_path, root
        try:
            asyncio.run(init_db())
            with sqlite3.connect(db_path) as conn:
                conn.execute("""INSERT INTO raw_news (id,title,published,fetched_at,lang,market)
                                VALUES ('n1','Story',1795600000,1795600000,'en','index')""")
                conn.commit()
            prepared = intel_cycle.prepare_run(business_date="2026-11-26",
                                               input_cutoff=1_795_600_000)
            run_id = prepared["run_id"]
            intel_auto._save_state(intel_auto.STATE_LAST_RUN_ID, run_id)
            intel_auto._save_state(intel_auto.STATE_LAST_STATUS, "fail")
            intel_auto._save_state(intel_auto.STATE_LAST_ERROR, "old failure")

            result = {
                "protocol": "tv-news-intel-narrative/v1", "run_id": run_id,
                "input_hash": prepared["input_hash"], "generated_at": 1_795_600_100,
                "threads": [{
                    "slug": "s", "title": "T", "status": "developing",
                    "summary": "s", "mechanism": "m", "affected_symbols": [],
                    "watch_points": [],
                    "links": [{"seq": 1, "kind": "trigger", "claim": "c",
                               "evidence_news_ids": ["n1"], "confidence": 0.7}],
                    "scenarios": [{"label": "base", "probability": 1.0, "narrative": "n",
                                   "trigger_conditions": ["CPI 低于 3%"],
                                   "falsifiers": ["CPI 高于 3.5%"],
                                   "due_date": "2026-12-15"}],
                }],
            }
            rpath = os.path.join(root, run_id, "result.json")
            with open(rpath, "w", encoding="utf-8") as f:
                json.dump(result, f)
            out = intel_cycle.commit_run(run_id)
            self.assertTrue(out["ok"])
            state = intel_auto.load_state()
            self.assertEqual(state.get(intel_auto.STATE_LAST_STATUS), "ok")
            self.assertEqual(state.get(intel_auto.STATE_LAST_ERROR), "")
        finally:
            import shutil

            settings.DB_PATH, settings.INTEL_TASK_ROOT = old_db, old_root
            for suffix in ("", "-journal", "-wal", "-shm"):
                try:
                    os.remove(db_path + suffix)
                except FileNotFoundError:
                    pass
            shutil.rmtree(root, ignore_errors=True)


class ClassifyBeforeReasonTest(unittest.TestCase):
    """The panorama fed to the model must come from THIS run's classification.

    Previously prepare ran first and read whatever labels already existed, so
    reasoning always used the previous run's panorama.
    """

    def test_classify_runs_before_prepare(self):
        from pipeline import intel_auto

        calls = []

        def track(name, result):
            def _fn(*a, **kw):
                calls.append(name)
                return result
            return _fn

        with patch.object(intel_auto.intel_classify_run, "run_once",
                          side_effect=track("classify", {"ok": True, "classified": 5})), \
             patch.object(intel_auto.intel_cycle, "prepare_run",
                          side_effect=track("prepare", {"ok": True, "run_id": "r1"})), \
             patch.object(intel_auto.intel_cycle, "reason_run",
                          side_effect=track("reason", {"ok": True})), \
             patch.object(intel_auto.intel_cycle, "commit_run",
                          side_effect=track("commit", {"ok": True,
                                                       "imported": {"threads": 1}})), \
             patch.object(intel_auto.intel_cycle, "sweep_expired_scenarios",
                          side_effect=track("sweep", {"ok": True, "expired": 0})), \
             patch.object(intel_auto.intel_schedule_run, "run_once",
                          side_effect=track("extract", {"ok": True})), \
             patch.object(intel_auto, "_save_state"):
            out = intel_auto.run_once()

        self.assertTrue(out["ok"])
        self.assertIn("classify", calls, "classification must run in the auto cycle")
        self.assertLess(calls.index("classify"), calls.index("prepare"),
                        "classify must precede prepare so the panorama is current")

    def test_classify_failure_does_not_abort_reasoning(self):
        from pipeline import intel_auto

        with patch.object(intel_auto.intel_classify_run, "run_once",
                          return_value={"ok": False, "error": "classify down"}), \
             patch.object(intel_auto.intel_cycle, "prepare_run",
                          return_value={"ok": True, "run_id": "r1"}), \
             patch.object(intel_auto.intel_cycle, "reason_run",
                          return_value={"ok": True}), \
             patch.object(intel_auto.intel_cycle, "commit_run",
                          return_value={"ok": True, "imported": {"threads": 1}}), \
             patch.object(intel_auto.intel_cycle, "sweep_expired_scenarios",
                          return_value={"ok": True, "expired": 0}), \
             patch.object(intel_auto.intel_schedule_run, "run_once",
                          return_value={"ok": True}), \
             patch.object(intel_auto, "_save_state"):
            out = intel_auto.run_once()
        self.assertTrue(out["ok"], "a stale panorama must not block reasoning")


if __name__ == "__main__":
    unittest.main()