"""Regression tests for AI trading safety boundaries."""

import asyncio
import os
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TradeSafetyRegressionTest(unittest.TestCase):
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
        from pipeline.trade_executor import _read_pending_recommendations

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
            rows = asyncio.run(_read_pending_recommendations())
            self.assertEqual(rows[0]["quantity_usd"], 58.0)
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

    def test_closer_reports_ai_review_failure(self):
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
             patch.object(trade_closer, "get_period_insight", new=AsyncMock(return_value={"ok": False})), \
             patch.object(trade_closer, "_ai_review", new=AsyncMock(return_value={} )):
            result = asyncio.run(trade_closer.run_review_cycle())
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "ai_review_failed")

    def test_hard_close_still_runs_when_ai_review_fails(self):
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
             patch.object(trade_closer, "get_close", return_value=2410.0), \
             patch.object(trade_closer, "get_period_insight", new=AsyncMock(return_value={"ok": False})), \
             patch.object(trade_closer, "_ai_review", new=AsyncMock(return_value={})), \
             patch.object(trade_closer, "_close_position", new=AsyncMock(return_value=43)), \
             patch.object(trade_closer, "summarize_position", new=AsyncMock(return_value={"ok": True})):
            result = asyncio.run(trade_closer.run_review_cycle())
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "ai_review_failed")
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
