"""Regression tests for Advisor-authoritative paper trading."""

import asyncio
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class DecisionFirstTradingTest(unittest.TestCase):
    def setUp(self):
        from config import settings
        from db.database import init_db

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.old_db_path = settings.DB_PATH
        settings.DB_PATH = self.db_path
        asyncio.run(init_db())

    def tearDown(self):
        from config import settings

        settings.DB_PATH = self.old_db_path
        for suffix in ("", "-journal", "-wal", "-shm"):
            try:
                os.remove(self.db_path + suffix)
            except FileNotFoundError:
                pass

    def _insert_position(self, ticker, entry_date="2026-08-27"):
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                """INSERT INTO trade_positions
                   (ticker, direction, entry_price, entry_date, quantity_usd,
                    current_status, created_at)
                   VALUES (?, 'long', 100, ?, 50, 'open', ?)""",
                (ticker, entry_date, int(time.time())),
            )
            conn.commit()
            return cur.lastrowid

    def test_daily_horizon_does_not_close_healthy_position(self):
        from pipeline.trade_closer import _should_force_close

        position = {
            "entry_date": "2026-08-27",
            "horizon": "daily",
            "direction": "long",
            "entry_price": 100.0,
        }
        force, reason = _should_force_close(
            position, 101.0, as_of_date="2026-08-28",
        )

        self.assertFalse(force)
        self.assertEqual(reason, "")

    def test_closer_does_not_close_from_its_own_ai_review(self):
        from pipeline import trade_closer

        position = {
            "id": 41,
            "decision_id": 7,
            "ticker": "ETH-USD",
            "direction": "long",
            "entry_price": 2400.0,
            "entry_date": "2026-08-27",
            "quantity_usd": 58.0,
            "horizon": "daily",
        }
        with patch.object(trade_closer, "is_ai_paused", return_value=False), \
             patch.object(trade_closer, "_read_open_positions_with_horizon", new=AsyncMock(return_value=[position])), \
             patch.object(trade_closer, "get_close", return_value=2410.0), \
             patch.object(trade_closer, "_ai_review", new=AsyncMock(return_value={
                 "reviews": [{"position_id": 41, "action": "close", "reasoning": "AI close"}]
             })) as ai_review, \
             patch.object(trade_closer, "_close_position", new=AsyncMock()) as close_position:
            result = asyncio.run(trade_closer.run_review_cycle(review_date="2026-08-28"))

        self.assertTrue(result["ok"])
        self.assertEqual(result["closed"], 0)
        ai_review.assert_not_awaited()
        close_position.assert_not_awaited()

    def test_latest_holding_advice_only_closes_its_target_position(self):
        from pipeline import trade_advisor, trade_reconciler

        hold_id = self._insert_position("HOLD-USD")
        close_id = self._insert_position("CLOSE-USD")
        advice = [
            {"position_id": hold_id, "ticker": "HOLD-USD", "action": "hold"},
            {
                "position_id": close_id,
                "ticker": "CLOSE-USD",
                "action": "close",
                "reasoning": "最新 Advisor 判断转弱",
            },
        ]
        asyncio.run(trade_advisor._write_decisions(
            "2026-08-28",
            {"recommendations": [], "holdings_advice": advice},
            None,
            position_origin_decision={hold_id: None, close_id: None},
        ))
        with patch.object(trade_reconciler, "get_close", return_value=95.0), \
             patch.object(trade_reconciler, "summarize_position", new=AsyncMock()):
            result = asyncio.run(
                trade_reconciler.reconcile_holding_advice(
                    advice, decision_date="2026-08-28"
                )
            )

        self.assertTrue(result["ok"])
        self.assertEqual(result["closed"], 1)
        with sqlite3.connect(self.db_path) as conn:
            statuses = dict(conn.execute(
                "SELECT id, current_status FROM trade_positions"
            ).fetchall())
            history_count = conn.execute(
                "SELECT COUNT(*) FROM trade_history"
            ).fetchone()[0]
            reason = conn.execute(
                "SELECT exit_reason FROM trade_positions WHERE id = ?",
                (close_id,),
            ).fetchone()[0]
            decision_states = dict(conn.execute(
                "SELECT executed_position_id, status FROM trade_decisions"
            ).fetchall())
        self.assertEqual(statuses[hold_id], "open")
        self.assertEqual(statuses[close_id], "closed")
        self.assertEqual(history_count, 1)
        self.assertIn("advisor_decision", reason)
        self.assertEqual(decision_states, {
            hold_id: "executed",
            close_id: "executed",
        })

    def test_empty_or_unknown_advice_does_not_close_positions(self):
        from pipeline import trade_reconciler

        position_id = self._insert_position("KEEP-USD")
        with patch.object(trade_reconciler, "get_close") as get_close:
            result = asyncio.run(
                trade_reconciler.reconcile_holding_advice([
                    {"position_id": position_id, "ticker": "KEEP-USD", "action": "trim"},
                ], decision_date="2026-08-28")
            )
            empty_result = asyncio.run(
                trade_reconciler.reconcile_holding_advice([], decision_date="2026-08-28")
            )

        self.assertTrue(result["ok"])
        self.assertTrue(empty_result["ok"])
        self.assertEqual(result["closed"], 0)
        self.assertEqual(empty_result["closed"], 0)
        get_close.assert_not_called()
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(
                conn.execute(
                    "SELECT current_status FROM trade_positions WHERE id = ?",
                    (position_id,),
                ).fetchone()[0],
                "open",
            )

    def test_close_advice_is_idempotent(self):
        from pipeline import trade_reconciler

        position_id = self._insert_position("ONCE-USD")
        advice = [{"position_id": position_id, "ticker": "ONCE-USD", "action": "close"}]
        with patch.object(trade_reconciler, "get_close", return_value=95.0), \
             patch.object(trade_reconciler, "summarize_position", new=AsyncMock()):
            first = asyncio.run(
                trade_reconciler.reconcile_holding_advice(advice, decision_date="2026-08-28")
            )
            second = asyncio.run(
                trade_reconciler.reconcile_holding_advice(advice, decision_date="2026-08-28")
            )

        self.assertEqual(first["closed"], 1)
        self.assertEqual(second["closed"], 0)
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trade_history").fetchone()[0], 1)

    def test_daily_cycle_orders_advisor_reconciler_before_executor(self):
        from pipeline import trade_orchestrator

        calls = []

        async def fake_advisor(*, decision_date=None):
            calls.append("advisor")
            return {
                "ok": True,
                "wrote": 1,
                "decision_date": decision_date,
                "recommendations": [],
                "holdings_advice": [{"position_id": 1, "action": "hold"}],
            }

        async def fake_reconciler(holdings_advice, decision_date=None, event_timestamp=None):
            calls.append(("reconciler", decision_date, holdings_advice))
            return {"ok": True, "closed": 0, "details": []}

        async def fake_executor(*, decision_date=None):
            calls.append(("executor", decision_date))
            return {"ok": True, "total": 0, "executed": 0, "skipped": 0, "failed": 0}

        with patch.object(trade_orchestrator, "is_ai_paused", return_value=False), \
             patch.object(trade_orchestrator.trade_advisor, "run_advisor", new=fake_advisor), \
             patch.object(trade_orchestrator.trade_reconciler, "reconcile_holding_advice", new=fake_reconciler), \
             patch.object(trade_orchestrator.trade_executor, "run_executor", new=fake_executor):
            result = asyncio.run(
                trade_orchestrator._run_daily_cycle_unlocked("2026-08-28")
            )

        self.assertTrue(result["ok"])
        self.assertEqual([item if isinstance(item, str) else item[0] for item in calls], [
            "advisor", "reconciler", "executor"
        ])
        self.assertEqual(calls[2][1], "2026-08-28")


if __name__ == "__main__":
    unittest.main()
