"""Tests for the read-only intelligence events API (P1 Task 3)."""
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _seed(db_path, rows):
    with sqlite3.connect(db_path) as conn:
        for r in rows:
            conn.execute(
                """INSERT INTO raw_news
                   (id, title, published, fetched_at, lang, market, urgency,
                    provider, symbols, story_body, raw_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (r["id"], r["title"], r["published"], r["published"], r["lang"],
                 r["market"], r["urgency"], r["provider"], r["symbols"],
                 r["body"], json.dumps({"id": r["id"], "storyPath": r.get("path", "")})),
            )
        conn.commit()


def _row(nid, title, published, *, lang="en", market="index", urgency=2,
         provider="Reuters", symbols="[]", body="", path=""):
    return {"id": nid, "title": title, "published": published, "lang": lang,
            "market": market, "urgency": urgency, "provider": provider,
            "symbols": symbols, "body": body, "path": path}


class IntelEventsApiTest(unittest.TestCase):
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
        self.now = int(time.time())

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self._old_db
        self.server._settings.DB_PATH = self._old_db
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_returns_ok_shape_with_events(self):
        _seed(self.db_path, [
            _row("n1", "Federal Reserve delivers emergency rate cut", self.now - 600,
                 urgency=1, symbols='["SP:SPX"]', body="x" * 900),
            _row("n2", "Copper smelter outage in Chile", self.now - 900,
                 market="futures", symbols='["COMEX:HG1!"]', body="y" * 700),
        ])
        r = self.client.get("/api/intel/events?hours=48&limit=10")
        self.assertEqual(r.status_code, 200)
        d = r.get_json()
        self.assertTrue(d["ok"])
        self.assertIn("events", d)
        self.assertIn("data_gap", d)
        self.assertGreaterEqual(len(d["events"]), 1)

    def test_event_exposes_score_breakdown(self):
        _seed(self.db_path, [
            _row("n1", "Bank of Korea resumes rate hikes", self.now - 600,
                 urgency=1, body="z" * 1200),
        ])
        d = self.client.get("/api/intel/events?hours=48").get_json()
        ev = d["events"][0]
        self.assertIn("score", ev)
        self.assertIn("score_breakdown", ev)
        self.assertIsInstance(ev["score_breakdown"], dict)
        self.assertAlmostEqual(sum(ev["score_breakdown"].values()), ev["score"], places=5)

    def test_member_ids_are_present(self):
        _seed(self.db_path, [
            _row("n1", "Fed holds rates", self.now - 600),
            _row("n2", "Fed holds rates", self.now - 500, provider="Dow Jones Newswires"),
        ])
        d = self.client.get("/api/intel/events?hours=48").get_json()
        merged = [e for e in d["events"] if len(e["member_ids"]) > 1]
        self.assertTrue(merged)
        self.assertEqual(set(merged[0]["member_ids"]), {"n1", "n2"})

    def test_limit_is_respected(self):
        _seed(self.db_path, [
            _row(f"n{i}", f"Distinct commodity story number {i} about copper", self.now - 60 * i)
            for i in range(15)
        ])
        d = self.client.get("/api/intel/events?hours=48&limit=3").get_json()
        self.assertLessEqual(len(d["events"]), 3)

    def test_window_excludes_older_news(self):
        _seed(self.db_path, [
            _row("recent", "Recent tariff announcement", self.now - 600),
            _row("old", "Ancient tariff announcement", self.now - 40 * 86400),
        ])
        d = self.client.get("/api/intel/events?hours=24").get_json()
        ids = {m for e in d["events"] for m in e["member_ids"]}
        self.assertIn("recent", ids)
        self.assertNotIn("old", ids)

    def test_data_gap_reported(self):
        _seed(self.db_path, [_row("n1", "Old story only", self.now - 40 * 86400)])
        d = self.client.get("/api/intel/events?hours=2000").get_json()
        self.assertTrue(d["data_gap"]["is_stale"])
        self.assertIn("coverage_gaps", d["data_gap"])

    def test_empty_window_is_not_an_error(self):
        d = self.client.get("/api/intel/events?hours=1").get_json()
        self.assertTrue(d["ok"])
        self.assertEqual(d["events"], [])
        self.assertTrue(d["data_gap"]["is_stale"])

    def test_endpoint_does_not_write(self):
        _seed(self.db_path, [_row("n1", "Fed decision", self.now - 600)])
        with sqlite3.connect(self.db_path) as conn:
            before_news = conn.execute("SELECT COUNT(*) FROM raw_news").fetchone()[0]
            before_events = conn.execute("SELECT COUNT(*) FROM intel_events").fetchone()[0]
        self.client.get("/api/intel/events?hours=48")
        with sqlite3.connect(self.db_path) as conn:
            after_news = conn.execute("SELECT COUNT(*) FROM raw_news").fetchone()[0]
            after_events = conn.execute("SELECT COUNT(*) FROM intel_events").fetchone()[0]
        self.assertEqual(before_news, after_news)
        self.assertEqual(before_events, after_events, "read-only API must not persist events")

    def test_no_credentials_leak(self):
        _seed(self.db_path, [_row("n1", "Fed decision", self.now - 600)])
        raw = self.client.get("/api/intel/events?hours=48").get_data(as_text=True)
        for needle in ("DASHSCOPE", "MINIMAX_API_KEY", "sk-"):
            self.assertNotIn(needle, raw)

    def test_bad_hours_falls_back_safely(self):
        r = self.client.get("/api/intel/events?hours=notanumber")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])


if __name__ == "__main__":
    unittest.main()