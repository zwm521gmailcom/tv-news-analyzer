"""Tests for scenario expiry and outcome adjudication (P4 Task 13).

The review loop is what makes a forecast accountable: a scenario that reaches
its due date without resolution must be marked, and a human decision must be
recorded with its evidence rather than silently rewriting history.
"""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

BJT = timezone(timedelta(hours=8))
NOW = int(datetime(2026, 11, 26, 12, 0, tzinfo=BJT).timestamp())


def _seed(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """INSERT INTO intel_threads
               (thread_id, slug, title, status, first_run_id, last_run_id,
                created_at, updated_at, summary, mechanism)
               VALUES ('th_t','t','Thread','developing','r1','r1',?,?, 's','m')""",
            (NOW, NOW))
        rows = [
            ("past-due", "2026-11-01", "pending"),
            ("today-due", "2026-11-26", "pending"),
            ("future", "2026-12-31", "pending"),
            ("settled", "2026-11-01", "confirmed"),
        ]
        for label, due, outcome in rows:
            conn.execute(
                """INSERT INTO intel_scenarios
                   (thread_id, run_id, label, probability, narrative, trigger_conditions,
                    falsifiers, due_date, outcome, created_at)
                   VALUES ('th_t','r1',?,1.0,'n', ?, ?, ?, ?, ?)""",
                (label, json.dumps(["CPI 低于 3%"]), json.dumps(["CPI 高于 3.5%"]),
                 due, outcome, NOW))
        conn.commit()


class ExpirySweepTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        _seed(self.db_path)

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def _read_outcome(self, label):
        with sqlite3.connect(self.db_path) as conn:
            return conn.execute("SELECT outcome FROM intel_scenarios WHERE label=?",
                                (label,)).fetchone()[0]

    def test_past_due_pending_becomes_expired(self):
        from pipeline.intel_cycle import sweep_expired_scenarios

        out = sweep_expired_scenarios(today=date(2026, 11, 26))
        self.assertGreaterEqual(out["expired"], 1)
        self.assertEqual(self._read_outcome("past-due"), "expired")

    def test_today_due_is_not_expired(self):
        from pipeline.intel_cycle import sweep_expired_scenarios

        sweep_expired_scenarios(today=date(2026, 11, 26))
        self.assertEqual(self._read_outcome("today-due"), "pending")

    def test_future_due_untouched(self):
        from pipeline.intel_cycle import sweep_expired_scenarios

        sweep_expired_scenarios(today=date(2026, 11, 26))
        self.assertEqual(self._read_outcome("future"), "pending")

    def test_settled_outcome_never_overwritten(self):
        from pipeline.intel_cycle import sweep_expired_scenarios

        sweep_expired_scenarios(today=date(2026, 11, 26))
        self.assertEqual(self._read_outcome("settled"), "confirmed")

    def test_sweep_is_idempotent(self):
        from pipeline.intel_cycle import sweep_expired_scenarios

        sweep_expired_scenarios(today=date(2026, 11, 26))
        second = sweep_expired_scenarios(today=date(2026, 11, 26))
        self.assertEqual(second["expired"], 0)


class AdjudicationTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db
        import web.server as server

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        server._settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        _seed(self.db_path)
        self.server = server
        server.app.config["TESTING"] = True
        self.client = server.app.test_client()
        with sqlite3.connect(self.db_path) as conn:
            self.scenario_id = conn.execute(
                "SELECT scenario_id FROM intel_scenarios WHERE label='future'").fetchone()[0]

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        self.server._settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def _post(self, payload):
        return self.client.post(f"/api/intel/scenarios/{self.scenario_id}/outcome",
                                json=payload)

    def test_confirm_records_outcome_and_timestamp(self):
        r = self._post({"outcome": "confirmed", "note": "CPI 打印 2.8%"})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT outcome, outcome_note, resolved_at FROM intel_scenarios WHERE scenario_id=?",
                (self.scenario_id,)).fetchone()
        self.assertEqual(row[0], "confirmed")
        self.assertIn("2.8%", row[1])
        self.assertIsNotNone(row[2])

    def test_refute_accepted(self):
        r = self._post({"outcome": "refuted", "note": "CPI 打印 3.9%"})
        self.assertTrue(r.get_json()["ok"])

    def test_invalid_outcome_rejected(self):
        r = self._post({"outcome": "maybe"})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.get_json()["ok"])

    def test_note_required(self):
        """A verdict without a reason is not a review."""
        r = self._post({"outcome": "confirmed", "note": "  "})
        self.assertEqual(r.status_code, 400)

    def test_unknown_scenario_404(self):
        r = self.client.post("/api/intel/scenarios/999999/outcome",
                             json={"outcome": "confirmed", "note": "x"})
        self.assertEqual(r.status_code, 404)

    def test_history_rows_are_not_rewritten(self):
        with sqlite3.connect(self.db_path) as conn:
            before = conn.execute(
                "SELECT COUNT(*) FROM intel_scenarios").fetchone()[0]
        self._post({"outcome": "confirmed", "note": "evidence"})
        with sqlite3.connect(self.db_path) as conn:
            after = conn.execute("SELECT COUNT(*) FROM intel_scenarios").fetchone()[0]
        self.assertEqual(before, after, "adjudication updates in place, never adds/removes rows")

    def test_other_scenarios_untouched(self):
        self._post({"outcome": "confirmed", "note": "evidence"})
        with sqlite3.connect(self.db_path) as conn:
            others = conn.execute(
                "SELECT COUNT(*) FROM intel_scenarios WHERE outcome='pending'").fetchone()[0]
        self.assertEqual(others, 2)

    def test_review_summary_endpoint(self):
        d = self.client.get("/api/intel/review").get_json()
        self.assertTrue(d["ok"])
        self.assertIn("counts", d)
        self.assertIn("pending", d["counts"])


class SupersededScenarioTest(unittest.TestCase):
    """Only the current version of each thread belongs in the review ledger."""

    def setUp(self):
        from config import settings
        from db.database import init_db
        import web.server as server

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        server._settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """INSERT INTO intel_threads
                   (thread_id, slug, title, status, first_run_id, last_run_id,
                    created_at, updated_at, summary, mechanism)
                   VALUES ('th_a','a','A','developing','r1','r2',?,?, 's','m')""",
                (NOW, NOW))
            for run, outcome in (("r1", "pending"), ("r2", "pending")):
                conn.execute(
                    """INSERT INTO intel_scenarios
                       (thread_id, run_id, label, probability, narrative,
                        trigger_conditions, falsifiers, due_date, outcome, created_at)
                       VALUES ('th_a', ?, 'base', 1.0, 'n', ?, ?, '2026-12-15', ?, ?)""",
                    (run, json.dumps(["CPI 低于 3%"]), json.dumps(["CPI 高于 3.5%"]),
                     outcome, NOW))
            conn.commit()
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

    def test_old_run_excluded_from_awaiting(self):
        d = self.client.get("/api/intel/review").get_json()
        self.assertEqual(len(d["awaiting"]), 1)
        self.assertEqual(d["awaiting"][0]["scenario_id"] is not None, True)

    def test_superseded_count_reported(self):
        d = self.client.get("/api/intel/review").get_json()
        self.assertEqual(d["superseded"], 1)

    def test_counts_only_current(self):
        d = self.client.get("/api/intel/review").get_json()
        self.assertEqual(d["counts"]["pending"], 1)


if __name__ == "__main__":
    unittest.main()