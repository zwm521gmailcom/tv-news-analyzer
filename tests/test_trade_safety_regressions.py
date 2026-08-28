"""Regression tests for AI trading safety boundaries."""

import asyncio
import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TradeSafetyRegressionTest(unittest.TestCase):
    def test_trade_date_does_not_double_apply_utc_offset(self):
        """Asia/Shanghai 主机在下午也不能被再次加 8 小时推进到次日。"""
        from core.time_utils import today_shanghai

        shanghai = timezone(timedelta(hours=8))
        before_boundary = datetime(2026, 8, 28, 15, 59, tzinfo=shanghai).timestamp()
        after_boundary = datetime(2026, 8, 28, 16, 1, tzinfo=shanghai).timestamp()
        self.assertEqual(today_shanghai(before_boundary), "2026-08-28")
        self.assertEqual(today_shanghai(after_boundary), "2026-08-28")

    def test_missing_risk_tables_denies_recommendation(self):
        from config import settings
        from core import risk_guard

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old_path = settings.DB_PATH
        settings.DB_PATH = db_path
        try:
            allowed, reason = risk_guard.check_recommendation("ETH-USD", 50, "daily")
            self.assertFalse(allowed)
            self.assertIn("风险状态", reason)
        finally:
            settings.DB_PATH = old_path
            os.remove(db_path)

    def test_crypto_aliases_share_one_canonical_ticker(self):
        from core.ticker_mapping import canonical_ticker

        self.assertEqual(canonical_ticker("ETH"), "ETH-USD")
        self.assertEqual(canonical_ticker("ETHUSD"), "ETH-USD")
        self.assertEqual(canonical_ticker("ETH-USD"), "ETH-USD")

    def test_advisor_persists_confidence_sized_quantity(self):
        from config import settings
        from db.database import init_db
        from pipeline.trade_advisor import _write_decisions

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old_path = settings.DB_PATH
        settings.DB_PATH = db_path
        try:
            asyncio.run(init_db())
            payload = {
                "recommendations": [{
                    "ticker": "ETH-USD",
                    "direction": "long",
                    "confidence": 0.58,
                    "quantity_usd": 58.0,
                    "reasoning": "test",
                }],
                "holdings_advice": [],
            }
            self.assertEqual(asyncio.run(_write_decisions("2026-08-25", payload, None)), 1)
            with sqlite3.connect(db_path) as conn:
                row = conn.execute("SELECT quantity_usd FROM trade_decisions").fetchone()
            self.assertEqual(row[0], 58.0)
        finally:
            settings.DB_PATH = old_path
            os.remove(db_path)

    def test_holding_advice_persists_canonical_ticker(self):
        from config import settings
        from db.database import init_db
        from pipeline.trade_advisor import _write_decisions

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old_path = settings.DB_PATH
        settings.DB_PATH = db_path
        try:
            asyncio.run(init_db())
            with sqlite3.connect(db_path) as conn:
                conn.execute(
                    """INSERT INTO trade_positions
                       (id, decision_id, ticker, direction, entry_price, entry_date,
                        quantity_usd, current_status, created_at)
                       VALUES (9, 100, 'ETH-USD', 'long', 2400, '2026-08-25', 100, 'open', 1)"""
                )
                conn.commit()
            payload = {
                "recommendations": [],
                "holdings_advice": [{
                    "position_id": 9,
                    "ticker": "ETH",
                    "direction": "long",
                    "action": "hold",
                    "confidence": 0.7,
                    "reasoning": "test",
                }],
            }
            asyncio.run(_write_decisions("2026-08-25", payload, None))
            with sqlite3.connect(db_path) as conn:
                ticker = conn.execute("SELECT ticker FROM trade_decisions").fetchone()[0]
            self.assertEqual(ticker, "ETH-USD")
        finally:
            settings.DB_PATH = old_path
            os.remove(db_path)

    def test_executor_reads_quantity_from_pending_decision(self):
        from config import settings
        from db.database import init_db
        from pipeline import trade_executor

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old_path = settings.DB_PATH
        settings.DB_PATH = db_path
        try:
            asyncio.run(init_db())
            with sqlite3.connect(db_path) as conn:
                conn.execute(
                    """INSERT INTO trade_decisions
                       (decision_date, decision_type, ticker, direction, action,
                        confidence, reasoning, quantity_usd, created_at)
                       VALUES (?, 'recommendation', ?, 'long', 'open', ?, ?, ?, ?)""",
                    ("2026-08-25", "ETH-USD", 0.58, "test", 58.0, 1),
                )
                conn.commit()
            with patch.object(trade_executor, "_now_date", return_value="2026-08-25"):
                rows = asyncio.run(trade_executor._read_pending_recommendations())
            self.assertEqual(rows[0]["quantity_usd"], 58.0)
        finally:
            settings.DB_PATH = old_path
            os.remove(db_path)

    def test_executor_reads_only_latest_same_day_recommendation(self):
        """执行器不能把历史日期或同 ticker 的旧 pending 建成新持仓。"""
        from config import settings
        from db.database import init_db
        from pipeline import trade_executor

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old_path = settings.DB_PATH
        settings.DB_PATH = db_path
        try:
            asyncio.run(init_db())
            with sqlite3.connect(db_path) as conn:
                conn.executemany(
                    """INSERT INTO trade_decisions
                       (decision_date, decision_type, ticker, direction, action,
                        confidence, reasoning, status, created_at)
                       VALUES (?, 'recommendation', ?, 'long', 'open', ?, ?, 'pending', ?)""",
                    [
                        ("2026-08-27", "OLD-USD", 0.99, "stale", 1),
                        ("2026-08-28", "BTC-USD", 0.61, "old same-day", 2),
                        ("2026-08-28", "BTC-USD", 0.82, "latest same-day", 3),
                    ],
                )
                conn.commit()

            with patch.object(trade_executor, "_now_date", return_value="2026-08-28"):
                rows = asyncio.run(trade_executor._read_pending_recommendations())

            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["ticker"], "BTC-USD")
            self.assertEqual(rows[0]["reasoning"], "latest same-day")
        finally:
            settings.DB_PATH = old_path
            os.remove(db_path)

    def test_daily_cycle_passes_advisor_date_to_executor(self):
        """同一轮 Advisor 产生的日期必须成为 Executor 的唯一执行范围。"""
        from pipeline import trade_orchestrator

        seen = []

        async def fake_advisor(*, decision_date=None):
            return {
                "ok": True,
                "wrote": 1,
                "recommendations": [{"ticker": "BTC-USD"}],
                "holdings_advice": [],
            }

        async def fake_executor(*, decision_date=None):
            seen.append(decision_date)
            return {"ok": True, "total": 1, "executed": 1, "skipped": 0, "failed": 0}

        with patch.object(trade_orchestrator, "is_ai_paused", return_value=False), \
             patch.object(trade_orchestrator.trade_advisor, "run_advisor", new=fake_advisor), \
             patch.object(trade_orchestrator.trade_executor, "run_executor", new=fake_executor):
            result = asyncio.run(
                trade_orchestrator._run_daily_cycle_unlocked("2026-08-28")
            )

        self.assertTrue(result["ok"])
        self.assertEqual(seen, ["2026-08-28"])

    def test_advisor_supersedes_same_day_pending_recommendations(self):
        """新一轮 Advisor 结果应使同日旧待执行开仓单失效，但不删除记录。"""
        from config import settings
        from db.database import init_db
        from pipeline import trade_advisor

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old_path = settings.DB_PATH
        settings.DB_PATH = db_path
        try:
            asyncio.run(init_db())
            with sqlite3.connect(db_path) as conn:
                conn.execute(
                    """INSERT INTO trade_decisions
                       (decision_date, decision_type, ticker, direction, action,
                        confidence, reasoning, status, created_at)
                       VALUES ('2026-08-28', 'recommendation', 'BTC-USD', 'long', 'open',
                               0.8, 'old', 'pending', 1)"""
                )
                conn.commit()

            self.assertEqual(
                asyncio.run(trade_advisor._supersede_pending_recommendations("2026-08-28")),
                1,
            )
            with sqlite3.connect(db_path) as conn:
                status, error = conn.execute(
                    "SELECT status, execution_error FROM trade_decisions"
                ).fetchone()
            self.assertEqual(status, "cancelled")
            self.assertEqual(error, "superseded_by_latest_advisor")
        finally:
            settings.DB_PATH = old_path
            os.remove(db_path)

    def test_quantity_column_belongs_to_trade_decisions_schema(self):
        from db.database import DDL

        decisions_section = DDL.split("-- trade_positions:", 1)[0]
        strategy_section = DDL.split("-- strategy_adjustments:", 1)[1]
        self.assertIn("quantity_usd", decisions_section)
        self.assertNotIn("quantity_usd           REAL", strategy_section)

    def test_risk_limit_counts_legacy_crypto_alias_positions(self):
        from config import settings
        from core.risk_guard import check_recommendation, set_ai_paused
        from db.database import init_db

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old_path = settings.DB_PATH
        settings.DB_PATH = db_path
        try:
            asyncio.run(init_db())
            set_ai_paused(False)
            with sqlite3.connect(db_path) as conn:
                conn.execute(
                    """INSERT INTO trade_positions
                       (ticker, direction, entry_price, entry_date, quantity_usd, current_status, created_at)
                       VALUES ('ETH', 'long', 2400, '2026-08-25', 480, 'open', 1)"""
                )
                conn.commit()
            allowed, reason = check_recommendation("ETHUSD", 50, "daily")
            self.assertFalse(allowed)
            self.assertIn("上限", reason)
            from pipeline.trade_executor import _ticker_cumulative_open_usd
            self.assertEqual(asyncio.run(_ticker_cumulative_open_usd("ETH-USD")), 480.0)
        finally:
            settings.DB_PATH = old_path
            os.remove(db_path)

    def test_closer_uses_unified_price_client(self):
        from core import price_client
        from pipeline import trade_closer

        self.assertIs(trade_closer.get_close, price_client.get_close)

    def test_closer_normalizes_legacy_crypto_alias_before_price_lookup(self):
        from pipeline import trade_closer

        position = {
            "id": 44,
            "decision_id": 10,
            "ticker": "ETH",
            "direction": "long",
            "entry_price": 2400.0,
            "entry_date": "2026-08-25",
            "quantity_usd": 58.0,
            "horizon": "daily",
        }
        with patch.object(trade_closer, "is_ai_paused", return_value=False), \
             patch.object(trade_closer, "_read_open_positions_with_horizon", new=AsyncMock(return_value=[position])), \
             patch.object(trade_closer, "get_close", return_value=2410.0) as get_close, \
             patch.object(trade_closer, "get_period_insight", new=AsyncMock(return_value={"ok": False})), \
             patch.object(trade_closer, "_ai_review", new=AsyncMock(return_value={"reviews": [{"position_id": 44, "action": "hold", "reasoning": "test"}]})):
            result = asyncio.run(trade_closer.run_review_cycle())
        self.assertTrue(result["ok"])
        get_close.assert_called_once_with("ETH-USD", unittest.mock.ANY)

    def test_scheduler_uses_returned_cycle_status(self):
        from pipeline.scheduler import _result_status

        self.assertEqual(_result_status({"ok": False, "error": "AI_PAUSED"}), ("fail", "AI_PAUSED"))
        self.assertEqual(_result_status({"ok": True}), ("ok", ""))

    def test_record_run_clears_recovered_error_and_alert(self):
        from config import settings
        from db.database import init_db
        from pipeline.scheduler import _record_run

        fd, db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old_path = settings.DB_PATH
        settings.DB_PATH = db_path
        try:
            asyncio.run(init_db())
            _record_run("review", "fail", "temporary failure")
            _record_run("review", "ok")
            with sqlite3.connect(db_path) as conn:
                rows = dict(conn.execute(
                    "SELECT key, value FROM system_state WHERE key IN (?, ?, ?)",
                    ("last_run_review_error_msg", "last_run_review_fail_count", "last_run_alert"),
                ).fetchall())
            self.assertEqual(rows.get("last_run_review_error_msg"), "")
            self.assertEqual(rows.get("last_run_review_fail_count"), "0")
            self.assertEqual(rows.get("last_run_alert"), "0")
        finally:
            settings.DB_PATH = old_path
            os.remove(db_path)

    def test_closer_reports_missing_price_as_degraded_cycle(self):
        from pipeline import trade_closer

        position = {
            "id": 41,
            "decision_id": 7,
            "ticker": "ETH-USD",
            "direction": "long",
            "entry_price": 2400.0,
            "entry_date": "2026-08-25",
            "quantity_usd": 58.0,
            "horizon": "daily",
        }
        with patch.object(trade_closer, "is_ai_paused", return_value=False), \
             patch.object(trade_closer, "_read_open_positions_with_horizon", new=AsyncMock(return_value=[position])), \
             patch.object(trade_closer, "get_close", return_value=None):
            result = asyncio.run(trade_closer.run_review_cycle())
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "price_unavailable")
        self.assertEqual(result["skipped_position_ids"], [41])

    def test_closer_does_not_depend_on_ai_review(self):
        from pipeline import trade_closer

        position = {
            "id": 42,
            "decision_id": 8,
            "ticker": "ETH-USD",
            "direction": "long",
            "entry_price": 2400.0,
            "entry_date": "2026-08-25",
            "quantity_usd": 58.0,
            "horizon": "daily",
        }
        with patch.object(trade_closer, "is_ai_paused", return_value=False), \
             patch.object(trade_closer, "_read_open_positions_with_horizon", new=AsyncMock(return_value=[position])), \
             patch.object(trade_closer, "get_close", return_value=2410.0), \
             patch.object(trade_closer, "_ai_review", new=AsyncMock(return_value={} )):
            result = asyncio.run(trade_closer.run_review_cycle())
        self.assertTrue(result["ok"])
        self.assertNotIn("error", result)

    def test_hard_risk_close_still_runs_without_ai_review(self):
        from pipeline import trade_closer

        position = {
            "id": 43,
            "decision_id": 9,
            "ticker": "ETH-USD",
            "direction": "long",
            "entry_price": 2400.0,
            "entry_date": "2026-08-20",
            "quantity_usd": 58.0,
            "horizon": "daily",
        }
        with patch.object(trade_closer, "is_ai_paused", return_value=False), \
             patch.object(trade_closer, "_read_open_positions_with_horizon", new=AsyncMock(return_value=[position])), \
             patch.object(trade_closer, "get_close", return_value=2800.0), \
             patch.object(trade_closer, "_close_position", new=AsyncMock(return_value=43)), \
             patch.object(trade_closer, "summarize_position", new=AsyncMock(return_value={"ok": True})):
            result = asyncio.run(trade_closer.run_review_cycle())
        self.assertTrue(result["ok"])
        self.assertEqual(result["closed"], 1)

    def test_cycle_lock_rejects_second_runner(self):
        import threading
        from pipeline.trade_orchestrator import _run_with_lock

        async def scenario():
            lock = threading.Lock()
            started = asyncio.Event()
            release = asyncio.Event()

            async def runner():
                started.set()
                await release.wait()
                return {"ok": True}

            first = asyncio.create_task(_run_with_lock(lock, runner))
            await started.wait()
            second = await _run_with_lock(lock, runner)
            release.set()
            first_result = await first
            return first_result, second

        first_result, second_result = asyncio.run(scenario())
        self.assertTrue(first_result["ok"])
        self.assertFalse(second_result["ok"])
        self.assertEqual(second_result["error"], "already_running")

    def test_reflection_cycle_lock_rejects_duplicate(self):
        from pipeline import trade_reflector

        with trade_reflector._reflection_lock:
            result = asyncio.run(trade_reflector.run_reflection("2026-08-25"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "already_running")


if __name__ == "__main__":
    unittest.main()
