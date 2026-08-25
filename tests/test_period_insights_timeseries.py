import asyncio
import inspect
import time
import unittest
from unittest.mock import patch

from pipeline import global_narrative, period_insights


class _Cursor:
    def __init__(self, rows):
        self.rows = rows

    async def fetchall(self):
        return self.rows


class _Db:
    def __init__(self, rows):
        self.rows = rows
        self.sql = ""

    async def execute(self, sql, params=()):
        self.sql = sql
        return _Cursor(self.rows)


class _DbContext:
    def __init__(self, db):
        self.db = db

    async def __aenter__(self):
        return self.db

    async def __aexit__(self, *args):
        return False


class PeriodInsightsTimeseriesTests(unittest.TestCase):
    def test_data_quality_uses_requested_window_not_database_total_span(self):
        now = 1_000_000
        quality = period_insights._calculate_data_quality(
            period_start=now - 86400,
            period_end=now,
            earliest_published=now - 12 * 86400,
            latest_published=now - 300,
            now=now,
        )

        self.assertEqual(quality["coverage_ratio"], 1.0)
        self.assertEqual(quality["data_as_of"], now - 300)
        self.assertEqual(quality["missing_start_secs"], 0)
        self.assertEqual(quality["missing_end_secs"], 300)
        self.assertFalse(quality["insufficient"])

    def test_period_prompt_does_not_warn_when_window_is_covered(self):
        quality = {
            "coverage_ratio": 1.0,
            "data_as_of": 999700,
            "missing_start_secs": 0,
            "missing_end_secs": 300,
            "insufficient": False,
        }
        prompt = period_insights._build_period_prompt(
            "daily",
            {"market": {}, "provider": [], "top_symbols": [], "urgency_avg": 1.0},
            "- [08-25 10:00 · 5分钟前] [Reuters/stock] test",
            1,
            12,
            "（暂无历史洞察，这是首次生成）",
            data_quality=quality,
        )
        self.assertNotIn("DB 实际只有", prompt)

    def test_cached_summary_drops_legacy_total_span_warning_only(self):
        summary = "⚠️DB覆盖12.0天非严格1天。上期主线继续，黄金回吐。"
        cleaned = period_insights._clean_legacy_data_warning(summary)
        self.assertEqual(cleaned, "上期主线继续，黄金回吐。")

        modern = "【数据说明：本期要求3天数据，实际可用约12.0天】上期主线继续。"
        self.assertEqual(period_insights._clean_legacy_data_warning(modern), "上期主线继续。")

        weekly = "⚠️本期数据覆盖约12天，超出7天要求。上期主线继续。"
        self.assertEqual(period_insights._clean_legacy_data_warning(weekly), "上期主线继续。")

    def test_history_query_orders_by_news_period_end(self):
        rows = [
            (1, "daily", 10, 20, 1, "s", "[]", "[]", "[]", 999, None, "up"),
        ]
        db = _Db(rows)
        with patch.object(period_insights, "get_db", return_value=_DbContext(db)):
            asyncio.run(period_insights._fetch_history("daily"))
        self.assertIn("ORDER BY period_end DESC, generated_at DESC", db.sql)

    def test_balanced_sample_keeps_urgent_recent_and_market_diversity(self):
        now = int(time.time())
        rows = [
            ("r1", "recent urgent", "", 3, "Reuters", now - 60, "stock"),
            ("r2", "recent crypto", "", 1, "CoinDesk", now - 120, "crypto"),
            ("r3", "old urgent", "", 3, "Reuters", now - 6 * 3600, "commodity"),
            ("r4", "old stock", "", 1, "Reuters", now - 7 * 3600, "stock"),
        ]
        selected = period_insights._select_news_rows(rows, limit=3, now=now)
        ids = [row[0] for row in selected]
        markets = {row[6] for row in selected}
        self.assertIn("r1", ids)
        self.assertGreaterEqual(len(markets), 2)

    def test_news_prompt_uses_provider_and_market_columns(self):
        rows = [(7, "title", "summary", 2, "Reuters", 999400, "stock")]
        db = _Db(rows)
        with patch.object(period_insights, "get_db", return_value=_DbContext(db)):
            text = asyncio.run(period_insights._fetch_news_text(999000, 1000000, limit=1))
        self.assertIn("[Reuters/stock] title", text)
        self.assertNotIn("[7/stock]", text)

    def test_global_24h_news_lines_include_absolute_and_relative_time(self):
        now = 1_000_000
        text = global_narrative._make_news_text_24h(
            [{"published": now - 600, "market": "crypto", "title": "BTC event"}],
            limit=1,
            now=now,
        )
        self.assertRegex(text, r"\[\d{2}-\d{2} \d{2}:\d{2} · 10分钟前\]")

    def test_global_precheck_uses_actual_coverage_hours(self):
        source = inspect.getsource(global_narrative._generate_with_scoring)
        self.assertNotIn("_agent_pre_check(news_count, symbol_count, 24)", source)


if __name__ == "__main__":
    unittest.main()
