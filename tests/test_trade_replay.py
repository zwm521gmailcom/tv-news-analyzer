"""Regression tests for historical AI-trading replay."""

import asyncio
import json
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, patch


class ReplayDatePolicyTest(unittest.TestCase):
    def test_selects_latest_contiguous_complete_period_window(self):
        from pipeline.trade_replay import select_replay_dates

        available = {
            "2026-08-20": {"daily", "3day", "weekly", "monthly"},
            "2026-08-21": {"daily", "3day", "weekly", "monthly"},
            "2026-08-23": {"daily", "3day", "weekly", "monthly"},
            "2026-08-24": {"daily", "3day", "weekly", "monthly"},
            "2026-08-25": {"daily", "3day", "weekly", "monthly"},
            "2026-08-26": {"daily", "3day", "weekly", "monthly"},
            "2026-08-27": {"daily", "3day", "weekly", "monthly"},
            "2026-08-28": {"daily", "3day", "weekly", "monthly"},
        }

        self.assertEqual(
            select_replay_dates(available),
            [
                "2026-08-23", "2026-08-24", "2026-08-25",
                "2026-08-26", "2026-08-27", "2026-08-28",
            ],
        )

    def test_explicit_range_filters_complete_dates(self):
        from pipeline.trade_replay import select_replay_dates

        available = {
            "2026-08-23": {"daily", "3day", "weekly", "monthly"},
            "2026-08-24": {"daily", "3day", "weekly", "monthly"},
            "2026-08-25": {"daily", "3day", "weekly"},
            "2026-08-26": {"daily", "3day", "weekly", "monthly"},
        }
        self.assertEqual(
            select_replay_dates(available, start="2026-08-23", end="2026-08-26"),
            ["2026-08-23", "2026-08-24", "2026-08-26"],
        )


class ReplayStateResetTest(unittest.TestCase):
    def setUp(self):
        from config import settings

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)
        self.old_path = settings.DB_PATH
        settings.DB_PATH = self.db_path

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self.old_path
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_reset_only_clears_trade_result_tables(self):
        from db.database import init_db
        from pipeline.trade_replay import reset_trade_state

        asyncio.run(init_db())
        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                "INSERT INTO raw_news (id, title, published, fetched_at) VALUES ('n1', 'news', 1, 1)"
            )
            conn.execute(
                """INSERT INTO period_insights_history
                   (period, period_start, period_end, news_count, ai_summary, generated_at)
                   VALUES ('daily', 1, 2, 1, 'insight', 2)"""
            )
            conn.execute(
                """INSERT INTO trade_decisions
                   (decision_date, decision_type, ticker, direction, action,
                    confidence, reasoning, created_at)
                   VALUES ('2026-08-23', 'recommendation', 'BTC-USD', 'long', 'open',
                           0.7, 'old', 3)"""
            )
            conn.execute(
                """INSERT INTO trade_positions
                   (decision_id, ticker, direction, entry_price, entry_date,
                    quantity_usd, current_status, created_at)
                   VALUES (1, 'BTC-USD', 'long', 100, '2026-08-23', 70, 'open', 4)"""
            )
            conn.execute(
                """INSERT INTO trade_history
                   (position_id, ticker, direction, entry_price, exit_price,
                    entry_date, exit_date, quantity_usd, realized_pnl,
                    realized_pnl_pct, held_days, generated_at)
                   VALUES (1, 'BTC-USD', 'long', 100, 110, '2026-08-23',
                           '2026-08-24', 70, 7, 10, 1, 5)"""
            )
            conn.execute(
                """INSERT INTO strategy_adjustments
                   (adjustment_date, total_trades, adjustments, reasoning, created_at)
                   VALUES ('2026-08-24', 1, '[]', 'old', 6)"""
            )
            conn.commit()

        result = asyncio.run(reset_trade_state())
        self.assertEqual(result["deleted"], {
            "trade_history": 1,
            "trade_positions": 1,
            "trade_decisions": 1,
            "strategy_adjustments": 1,
        })
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM raw_news").fetchone()[0], 1)
            self.assertEqual(
                conn.execute("SELECT COUNT(*) FROM period_insights_history").fetchone()[0], 1
            )
            for table in ("trade_history", "trade_positions", "trade_decisions", "strategy_adjustments"):
                self.assertEqual(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)


class HistoricalContextTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)
        self.old_path = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self.old_path
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_advisor_reads_latest_insight_not_after_as_of_date(self):
        from pipeline import trade_advisor

        with sqlite3.connect(self.db_path) as conn:
            rows = []
            for period in ("daily", "3day", "weekly", "monthly"):
                rows.extend([
                    (period, 1, 86400, f"old-{period}", 1000),
                    (period, 2, 172800, f"future-{period}", 2000),
                ])
            conn.executemany(
                """INSERT INTO period_insights_history
                   (period, period_start, period_end, news_count, ai_summary, ai_themes,
                    bullish_sectors, bearish_sectors, generated_at, trend)
                   VALUES (?, ?, ?, 1, ?, '[]', '[]', '[]', ?, 'mixed')""",
                rows,
            )
            conn.commit()

        result = asyncio.run(
            trade_advisor._gather_insights_context(as_of_date="1970-01-02")
        )
        self.assertEqual(result["daily"]["summary"], "old-daily")
        self.assertEqual(result["monthly"]["summary"], "old-monthly")


class HistoricalExecutorTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        os.remove(self.db_path)
        self.old_path = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self.old_path
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def test_executor_uses_replay_date_for_entry(self):
        from pipeline import trade_executor

        with sqlite3.connect(self.db_path) as conn:
            conn.execute(
                """INSERT INTO trade_decisions
                   (decision_date, decision_type, ticker, direction, action,
                    confidence, reasoning, quantity_usd, created_at)
                   VALUES ('2026-08-23', 'recommendation', 'BTC-USD', 'long', 'open',
                           0.7, 'replay', 70, 10)"""
            )
            conn.commit()

        with patch.object(trade_executor, "get_close", return_value=100.0), \
             patch.object(trade_executor, "check_recommendation", return_value=(True, "ok")), \
             patch.object(trade_executor, "is_ai_paused", return_value=False):
            result = asyncio.run(trade_executor.run_executor(decision_date="2026-08-23"))

        self.assertEqual(result["executed"], 1)
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(
                conn.execute("SELECT entry_date FROM trade_positions").fetchone()[0],
                "2026-08-23",
            )


class HistoricalCloserDateTest(unittest.TestCase):
    def test_days_held_uses_replay_date(self):
        from pipeline.trade_closer import _days_held

        self.assertEqual(_days_held("2026-08-23", as_of_date="2026-08-24"), 1)


if __name__ == "__main__":
    unittest.main()
