"""Tests for topic daily snapshots and the /intel background section (T6).

The snapshot makes "what dominated today" queryable over time, and the
background section tells a reader what else was happening while reading a
narrative thread — the context the reasoning no longer has to repeat.
"""
import asyncio
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CUTOFF = 1_795_600_000


class SnapshotTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        import sqlite3

        with sqlite3.connect(self.db_path) as conn:
            for i, topic in enumerate(("crypto", "crypto", "commodity", "central_bank")):
                conn.execute(
                    """INSERT INTO intel_event_labels
                       (event_id, title, topic, nature, gist, confidence, source, created_at)
                       VALUES (?, ?, ?, 'fact', 'g', 1.0, 'deterministic', ?)""",
                    (f"e{i}", f"Title {i}", topic, CUTOFF))
            conn.commit()

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_snapshot_written_per_topic(self):
        import sqlite3

        from pipeline.intel_panorama import write_daily_snapshot

        out = write_daily_snapshot("2026-11-27")
        self.assertEqual(out["topics"], 3)
        with sqlite3.connect(self.db_path) as conn:
            rows = dict(conn.execute(
                "SELECT topic, event_count FROM intel_topic_daily WHERE day='2026-11-27'"
            ).fetchall())
        self.assertEqual(rows["crypto"], 2)

    def test_snapshot_is_idempotent(self):
        import sqlite3

        from pipeline.intel_panorama import write_daily_snapshot

        write_daily_snapshot("2026-11-27")
        write_daily_snapshot("2026-11-27")
        with sqlite3.connect(self.db_path) as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM intel_topic_daily WHERE day='2026-11-27'"
            ).fetchone()[0]
        self.assertEqual(n, 3, "re-running must not duplicate rows")

    def test_snapshot_history_query(self):
        from pipeline.intel_panorama import load_topic_history, write_daily_snapshot

        write_daily_snapshot("2026-11-27")
        rows = load_topic_history(days=7)
        self.assertTrue(rows)
        self.assertEqual(rows[0]["topic"], "crypto")

    def test_empty_snapshot_is_safe(self):
        import sqlite3

        from pipeline.intel_panorama import write_daily_snapshot

        with sqlite3.connect(self.db_path) as conn:
            conn.execute("DELETE FROM intel_event_labels")
            conn.commit()
        out = write_daily_snapshot("2026-11-27")
        self.assertEqual(out["topics"], 0)


class BackgroundApiTest(unittest.TestCase):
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
        import sqlite3

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """INSERT INTO intel_event_labels
                   (event_id, title, topic, nature, gist, confidence, source, created_at)
                   VALUES ('bg1', 'Background story', 'crypto', 'fact',
                           '背景事件', 1.0, 'llm', ?)""", (CUTOFF,))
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

    def test_background_endpoint(self):
        r = self.client.get("/api/intel/background?topics=crypto")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertTrue(d["events"])
        self.assertEqual(d["events"][0]["gist"], "背景事件")

    def test_background_without_topics_returns_recent(self):
        d = self.client.get("/api/intel/background").get_json()
        self.assertTrue(d["ok"])

    def test_background_limit(self):
        d = self.client.get("/api/intel/background?limit=1").get_json()
        self.assertLessEqual(len(d["events"]), 1)

    def test_read_only(self):
        import sqlite3

        with sqlite3.connect(self.db_path) as conn:
            before = conn.execute("SELECT COUNT(*) FROM intel_event_labels").fetchone()[0]
        self.client.get("/api/intel/background")
        with sqlite3.connect(self.db_path) as conn:
            after = conn.execute("SELECT COUNT(*) FROM intel_event_labels").fetchone()[0]
        self.assertEqual(before, after)


class IntelFrontendBackgroundTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = open(os.path.join(ROOT, "web", "intel.js"), encoding="utf-8").read()

    def test_background_section_present(self):
        self.assertIn("/api/intel/background", self.js)
        self.assertIn("背景", self.js)

    def test_background_text_escaped(self):
        self.assertIn("escapeHtml", self.js)

    def test_background_failure_is_non_blocking(self):
        self.assertIn("never block", self.js)


if __name__ == "__main__":
    unittest.main()