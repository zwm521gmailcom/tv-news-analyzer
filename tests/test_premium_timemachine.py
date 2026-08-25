"""
Tests for time machine + events API (v1.2.3+ Phase 4b)
"""
import os
import sys
import time
import sqlite3
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _setup_temp_db():
    fd, path = tempfile.mkstemp(suffix=".db"); os.close(fd)
    import config.settings as s
    old = s.DB_PATH
    s.DB_PATH = path
    import asyncio
    from db.database import init_db
    asyncio.run(init_db())
    return path, old


def _teardown_temp_db(path, old_db_path):
    import config.settings as s
    s.DB_PATH = old_db_path
    if os.path.exists(path):
        os.remove(path)


def _seed_snapshots(db_path: str, rows: list[dict]) -> None:
    now = int(time.time())
    with sqlite3.connect(db_path) as conn:
        for r in rows:
            conn.execute(
                """INSERT INTO asset_premium
                   (snapshot_at, ticker, category, current_price, sma_200, premium_pct_sma200,
                    data_points, source, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'test', ?)""",
                (r["snapshot_at"], r["ticker"], r["category"], r["current_price"],
                 r.get("sma_200"), r.get("premium_pct_sma200"),
                 200, now),
            )
        conn.commit()


class AvailableSnapshotsTest(unittest.TestCase):
    """/api/premium/available_snapshots"""

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()
        import web.server as srv
        srv.app.config["TESTING"] = True
        self.client = srv.app.test_client()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_returns_distinct_snapshots(self):
        """返回 distinct snapshot_at 列表"""
        now = int(time.time())
        _seed_snapshots(self.db_path, [
            {"snapshot_at": now - 86400, "ticker": "BTC-USD", "category": "crypto", "current_price": 70000},
            {"snapshot_at": now - 86400, "ticker": "ETH-USD", "category": "crypto", "current_price": 3000},
            {"snapshot_at": now, "ticker": "BTC-USD", "category": "crypto", "current_price": 80000},
            {"snapshot_at": now, "ticker": "ETH-USD", "category": "crypto", "current_price": 3500},
        ])
        j = self.client.get("/api/premium/available_snapshots").get_json()
        self.assertEqual(j["count"], 2)  # 2 distinct ts
        # 倒序：最新的在前
        self.assertGreater(j["snapshots"][0]["snapshot_at"], j["snapshots"][1]["snapshot_at"])
        # 每条都有 ticker_count
        self.assertEqual(j["snapshots"][0]["ticker_count"], 2)

    def test_limit(self):
        now = int(time.time())
        for i in range(10):
            _seed_snapshots(self.db_path, [
                {"snapshot_at": now - i * 86400, "ticker": f"T{i}", "category": "stock", "current_price": 100}
            ])
        j = self.client.get("/api/premium/available_snapshots?limit=3").get_json()
        self.assertEqual(j["count"], 3)


class EventsApiTest(unittest.TestCase):
    """/api/premium/events/<ticker>"""

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()
        import web.server as srv
        srv.app.config["TESTING"] = True
        self.client = srv.app.test_client()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def _seed_event(self, news_id, tag, sentiment, tickers, reasoning=""):
        import time
        now = int(time.time())
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """INSERT INTO raw_news (id, title, provider, published, symbols, lang, market, fetched_at, raw_json, urgency, is_flash)
                   VALUES (?, ?, 'TestProvider', ?, '[]', 'en', 'crypto', ?, '{}', 0, 0)""",
                (news_id, f"Test {tag}", now, now),
            )
            conn.execute(
                """INSERT INTO news_event_tags (news_id, tag, sentiment, tickers_affected, confidence, reasoning, created_at)
                   VALUES (?, ?, ?, ?, 0.8, ?, ?)""",
                (news_id, tag, sentiment, str(tickers).replace("'", '"'), reasoning, now),
            )
            conn.commit()

    def test_returns_matching_events(self):
        self._seed_event("n1", "ETF-approval", "positive", ["BTC-USD"], "BTC ETF 通过")
        self._seed_event("n2", "hack", "negative", ["ETH-USD"], "ETH 桥被黑")
        j = self.client.get("/api/premium/events/BTC-USD?days=7").get_json()
        self.assertEqual(j["count"], 1)
        self.assertEqual(j["events"][0]["news_id"], "n1")
        self.assertEqual(j["events"][0]["tag"], "ETF-approval")

    def test_tv_to_yfinance_normalization(self):
        self._seed_event("n1", "macro", "neutral", ["BTC-USD"])
        # BTCUSD (TV 风格) 应匹配
        j = self.client.get("/api/premium/events/BTCUSD?days=7").get_json()
        self.assertEqual(j["ticker"], "BTC-USD")
        self.assertEqual(j["count"], 1)

    def test_empty_when_no_events(self):
        j = self.client.get("/api/premium/events/UNKNOWN?days=7").get_json()
        self.assertEqual(j["count"], 0)
        self.assertEqual(j["events"], [])

    def test_days_limit(self):
        import time
        # 事件在 30 天前
        self._seed_event("n1", "macro", "neutral", ["BTC-USD"])
        # 改 created_at 为 30 天前
        with sqlite3.connect(self.db_path) as conn:
            conn.execute("UPDATE news_event_tags SET created_at = ? WHERE news_id='n1'", (int(time.time()) - 30 * 86400,))
            conn.commit()
        # days=7 应该拿不到
        j = self.client.get("/api/premium/events/BTC-USD?days=7").get_json()
        self.assertEqual(j["count"], 0)
        # days=90 应该拿到
        j = self.client.get("/api/premium/events/BTC-USD?days=90").get_json()
        self.assertEqual(j["count"], 1)


if __name__ == "__main__":
    unittest.main()