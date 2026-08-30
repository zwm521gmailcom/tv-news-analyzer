import asyncio
import os
import sqlite3
import tempfile
import unittest

from config import settings
from db.database import init_db


class AIJobStoreTest(unittest.TestCase):
    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.old_db_path = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())

    def tearDown(self):
        settings.DB_PATH = self.old_db_path
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_init_db_creates_durable_job_run_table(self):
        with sqlite3.connect(self.db_path) as conn:
            columns = {row[1] for row in conn.execute("PRAGMA table_info(ai_job_runs)")}
            unique_indexes = conn.execute("PRAGMA index_list(ai_job_runs)").fetchall()

        self.assertIn("run_id", columns)
        self.assertIn("input_hash", columns)
        self.assertIn("error_message", columns)
        self.assertTrue(any(row[2] for row in unique_indexes))

    def test_acquire_is_idempotent_and_blocks_concurrent_run(self):
        from pipeline.ai_job_store import AIJobStore

        store = AIJobStore(self.db_path)
        first = store.acquire(
            job_type="daily_ai",
            business_date="2026-08-30",
            input_cutoff=1788105900,
            owner="codex:test-1",
            model="gpt-5.6-luna",
            reasoning_effort="high",
        )
        second = store.acquire(
            job_type="daily_ai",
            business_date="2026-08-30",
            input_cutoff=1788105900,
            owner="codex:test-2",
            model="gpt-5.6-luna",
            reasoning_effort="high",
        )

        self.assertEqual(first["status"], "queued")
        self.assertEqual(second["status"], "already_running")
        self.assertEqual(first["run_id"], second["run_id"])

    def test_completed_run_cannot_be_replayed(self):
        from pipeline.ai_job_store import AIJobStore

        store = AIJobStore(self.db_path)
        first = store.acquire(
            job_type="daily_ai",
            business_date="2026-08-30",
            input_cutoff=1788105900,
            owner="codex:test",
        )
        store.transition(first["run_id"], "preparing")
        store.transition(first["run_id"], "reasoning")
        store.transition(first["run_id"], "validating")
        store.transition(first["run_id"], "committing")
        store.succeed(first["run_id"], output_hash="out-hash", metrics={"decisions": 2})

        replay = store.acquire(
            job_type="daily_ai",
            business_date="2026-08-30",
            input_cutoff=1788105900,
            owner="codex:replay",
        )

        self.assertEqual(replay["status"], "already_completed")
        self.assertEqual(replay["run_id"], first["run_id"])

    def test_illegal_transition_is_rejected(self):
        from pipeline.ai_job_store import AIJobStore

        store = AIJobStore(self.db_path)
        first = store.acquire(
            job_type="daily_ai",
            business_date="2026-08-30",
            input_cutoff=1788105900,
            owner="codex:test",
        )

        with self.assertRaises(ValueError):
            store.transition(first["run_id"], "succeeded")


if __name__ == "__main__":
    unittest.main()
