"""
Tests for news event tagger (v1.2.3+ Phase 4a)

覆盖:
- 校验 ALLOWED_TAGS / ALLOWED_SENTIMENTS
- tag_news_batch 处理 LLM 返回值（mock）
- get_untagged_news LEFT JOIN
- write_tags 写 DB + UNIQUE 冲突
- run_tagger 端到端（mock LLM）
"""
import os
import sys
import time
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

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


def _seed_raw_news(db_path: str, items: list[dict]) -> None:
    with sqlite3.connect(db_path) as conn:
        for n in items:
            conn.execute(
                """INSERT OR IGNORE INTO raw_news
                   (id, title, short_desc, urgency, provider, published, symbols,
                    is_flash, lang, market, fetched_at, raw_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (n["id"], n["title"], "", 0, n.get("provider", ""),
                 n.get("published", int(time.time())), "[]", 0,
                 n.get("lang", "en"), "unknown", int(time.time()), "{}"),
            )
        conn.commit()


class AllowedTagsTest(unittest.TestCase):
    """受控词表"""

    def test_allowed_tags_non_empty(self):
        from pipeline.news_event_tagger import ALLOWED_TAGS
        self.assertGreater(len(ALLOWED_TAGS), 10)

    def test_allowed_sentiments_exact_three(self):
        from pipeline.news_event_tagger import ALLOWED_SENTIMENTS
        self.assertEqual(set(ALLOWED_SENTIMENTS), {"positive", "negative", "neutral"})


class TagNewsBatchTest(unittest.TestCase):
    """LLM 调用结果处理"""

    def test_parses_valid_results(self):
        from pipeline import news_event_tagger as net

        async def fake_request(prompt, **kw):
            return """{"results": [
                {"news_id": "n1", "tag": "ETF-approval", "sentiment": "positive",
                 "tickers_affected": ["BTC-USD"], "confidence": 0.9, "reasoning": "BTC ETF 通过"},
                {"news_id": "n2", "tag": "hack", "sentiment": "negative",
                 "tickers_affected": ["ETH-USD"], "confidence": 0.85, "reasoning": "ETH 桥被黑"}
            ]}"""
        net._minimax_request = fake_request

        import asyncio
        items = [
            {"id": "n1", "title": "BTC ETF", "provider": "Reuters", "lang": "en"},
            {"id": "n2", "title": "ETH Hack", "provider": "CoinDesk", "lang": "en"},
        ]
        results = asyncio.run(net.tag_news_batch(items, batch_size=10))
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["tag"], "ETF-approval")
        self.assertEqual(results[1]["sentiment"], "negative")

    def test_filters_invalid_tag(self):
        from pipeline import news_event_tagger as net

        async def fake_request(prompt, **kw):
            return """{"results": [
                {"news_id": "n1", "tag": "INVALID-TAG", "sentiment": "positive", "tickers_affected": [], "confidence": 0.5, "reasoning": "x"},
                {"news_id": "n2", "tag": "macro", "sentiment": "neutral", "tickers_affected": [], "confidence": 0.5, "reasoning": "x"}
            ]}"""
        net._minimax_request = fake_request

        import asyncio
        items = [{"id": "n1"}, {"id": "n2"}]
        results = asyncio.run(net.tag_news_batch(items, batch_size=10))
        # 只有 n2 应该通过
        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["news_id"], "n2")

    def test_normalizes_invalid_sentiment(self):
        from pipeline import news_event_tagger as net

        async def fake_request(prompt, **kw):
            return """{"results": [
                {"news_id": "n1", "tag": "macro", "sentiment": "GIBBERISH", "tickers_affected": [], "confidence": 0.5}
            ]}"""
        net._minimax_request = fake_request

        import asyncio
        results = asyncio.run(net.tag_news_batch([{"id": "n1"}]))
        self.assertEqual(results[0]["sentiment"], "neutral")  # fallback

    def test_handles_parse_failure_gracefully(self):
        from pipeline import news_event_tagger as net

        async def fake_request(prompt, **kw):
            return "not json at all"
        net._minimax_request = fake_request

        import asyncio
        results = asyncio.run(net.tag_news_batch([{"id": "n1"}]))
        self.assertEqual(results, [])

    def test_handles_llm_call_failure(self):
        from pipeline import news_event_tagger as net

        async def fake_request(prompt, **kw):
            raise Exception("network error")
        net._minimax_request = fake_request

        import asyncio
        results = asyncio.run(net.tag_news_batch([{"id": "n1"}]))
        self.assertEqual(results, [])

    def test_clamps_confidence(self):
        from pipeline import news_event_tagger as net

        async def fake_request(prompt, **kw):
            return """{"results": [
                {"news_id": "n1", "tag": "macro", "sentiment": "neutral", "tickers_affected": [], "confidence": 1.5},
                {"news_id": "n2", "tag": "macro", "sentiment": "neutral", "tickers_affected": [], "confidence": -0.3}
            ]}"""
        net._minimax_request = fake_request

        import asyncio
        results = asyncio.run(net.tag_news_batch([{"id": "n1"}, {"id": "n2"}]))
        self.assertEqual(results[0]["confidence"], 1.0)
        self.assertEqual(results[1]["confidence"], 0.0)


class WriteTagsTest(unittest.TestCase):
    """写 DB + UNIQUE 冲突"""

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_write_and_read(self):
        import asyncio
        from pipeline.news_event_tagger import write_tags
        asyncio.run(write_tags([
            {"news_id": "n1", "tag": "ETF-approval", "sentiment": "positive",
             "tickers_affected": ["BTC-USD"], "confidence": 0.9, "reasoning": "test"},
        ]))
        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT news_id, tag, sentiment, tickers_affected FROM news_event_tags"
            ).fetchone()
            self.assertEqual(row[0], "n1")
            self.assertEqual(row[1], "ETF-approval")
            self.assertEqual(row[2], "positive")
            import json
            self.assertEqual(json.loads(row[3]), ["BTC-USD"])

    def test_unique_constraint_prevents_duplicate(self):
        """同 news_id + tag 不重复（UNIQUE 约束）"""
        import asyncio
        from pipeline.news_event_tagger import write_tags
        # 同 news_id + tag 写两次
        asyncio.run(write_tags([
            {"news_id": "n1", "tag": "ETF-approval", "sentiment": "positive", "tickers_affected": [], "confidence": 0.9, "reasoning": "v1"},
        ]))
        asyncio.run(write_tags([
            {"news_id": "n1", "tag": "ETF-approval", "sentiment": "neutral", "tickers_affected": [], "confidence": 0.5, "reasoning": "v2"},
        ]))
        with sqlite3.connect(self.db_path) as conn:
            n = conn.execute("SELECT COUNT(*) FROM news_event_tags WHERE news_id='n1'").fetchone()[0]
            self.assertEqual(n, 1, "UNIQUE 约束失效")

    def test_allows_multiple_tags_per_news(self):
        """一条新闻可以有多个不同 tag"""
        import asyncio
        from pipeline.news_event_tagger import write_tags
        asyncio.run(write_tags([
            {"news_id": "n1", "tag": "regulation", "sentiment": "negative", "tickers_affected": [], "confidence": 0.8, "reasoning": "x"},
            {"news_id": "n1", "tag": "central-bank", "sentiment": "negative", "tickers_affected": [], "confidence": 0.7, "reasoning": "y"},
        ]))
        with sqlite3.connect(self.db_path) as conn:
            n = conn.execute("SELECT COUNT(*) FROM news_event_tags WHERE news_id='n1'").fetchone()[0]
            self.assertEqual(n, 2)


class GetUntaggedNewsTest(unittest.TestCase):
    """LEFT JOIN 找未标注新闻"""

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_returns_only_untagged(self):
        import time
        _seed_raw_news(self.db_path, [
            {"id": "n1", "title": "News 1"},
            {"id": "n2", "title": "News 2"},
            {"id": "n3", "title": "News 3"},
        ])
        # n1 已标
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO news_event_tags (news_id, tag, sentiment, tickers_affected, confidence, created_at) VALUES (?, 'macro', 'neutral', '[]', 0.5, ?)",
                ("n1", int(time.time())),
            )
            conn.commit()
        import asyncio
        from pipeline.news_event_tagger import get_untagged_news
        untagged = asyncio.run(get_untagged_news(limit=10))
        ids = [n["id"] for n in untagged]
        self.assertIn("n2", ids)
        self.assertIn("n3", ids)
        self.assertNotIn("n1", ids)

    def test_empty_when_all_tagged(self):
        import time
        _seed_raw_news(self.db_path, [{"id": "n1", "title": "x"}])
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO news_event_tags (news_id, tag, sentiment, tickers_affected, confidence, created_at) VALUES ('n1', 'macro', 'neutral', '[]', 0.5, ?)",
                (int(time.time()),),
            )
            conn.commit()
        import asyncio
        from pipeline.news_event_tagger import get_untagged_news
        untagged = asyncio.run(get_untagged_news(limit=10))
        self.assertEqual(untagged, [])


class GetEventsForTickerTest(unittest.TestCase):
    """查 ticker 的事件"""

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_filters_by_ticker(self):
        import time
        _seed_raw_news(self.db_path, [
            {"id": "n1", "title": "BTC ETF", "published": int(time.time()) - 86400},
            {"id": "n2", "title": "ETH hack", "published": int(time.time()) - 86400},
        ])
        now = int(time.time())
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO news_event_tags (news_id, tag, sentiment, tickers_affected, confidence, reasoning, created_at) VALUES ('n1', 'ETF-approval', 'positive', '[\"BTC-USD\"]', 0.9, 'BTC ETF', ?)",
                (now,),
            )
            conn.execute(
                "INSERT INTO news_event_tags (news_id, tag, sentiment, tickers_affected, confidence, reasoning, created_at) VALUES ('n2', 'hack', 'negative', '[\"ETH-USD\"]', 0.9, 'ETH hack', ?)",
                (now,),
            )
            conn.commit()
        import asyncio
        from pipeline.news_event_tagger import get_events_for_ticker
        events = asyncio.run(get_events_for_ticker("BTC-USD", days=7))
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["news_id"], "n1")


if __name__ == "__main__":
    unittest.main()