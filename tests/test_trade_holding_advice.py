"""Regression tests for non-executable holding advice decisions."""

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class HoldingAdviceTest(unittest.TestCase):
    def setUp(self):
        from db.database import init_db
        import web.server as web_server

        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.web_server = web_server
        self.old_db_path = web_server._settings.DB_PATH
        web_server._settings.DB_PATH = self.db_path
        asyncio.run(init_db())
        web_server.app.config["TESTING"] = True
        self.client = web_server.app.test_client()

    def tearDown(self):
        self.web_server._settings.DB_PATH = self.old_db_path
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _insert_position(self, decision_id, status):
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                """INSERT INTO trade_positions
                   (decision_id, ticker, direction, entry_price, entry_date,
                    quantity_usd, current_status, created_at)
                   VALUES (?, 'ETH-USD', 'long', 2400, '2026-08-25', 100, ?, ?)""",
                (decision_id, status, int(time.time())),
            )
            conn.commit()
            return cur.lastrowid

    def test_closed_position_does_not_create_holding_advice(self):
        """持仓已平仓时，Advisor 不能写入新的持有建议。"""
        from pipeline.trade_advisor import _write_decisions

        position_id = self._insert_position(decision_id=100, status="closed")
        payload = {
            "recommendations": [],
            "holdings_advice": [{
                "position_id": position_id,
                "ticker": "ETH",
                "direction": "long",
                "action": "hold",
                "confidence": 0.78,
                "reasoning": "test",
            }],
        }

        wrote = asyncio.run(_write_decisions(
            "2026-08-27", payload, None,
            position_origin_decision={position_id: 100},
        ))

        self.assertEqual(wrote, 0)
        with sqlite3.connect(self.db_path) as conn:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM trade_decisions").fetchone()[0], 0)

    def test_open_position_creates_non_executable_holding_advice(self):
        """当前持仓可以生成持有建议，但该建议不应被标记为可执行。"""
        from pipeline.trade_advisor import _write_decisions

        position_id = self._insert_position(decision_id=101, status="open")
        payload = {
            "recommendations": [],
            "holdings_advice": [{
                "position_id": position_id,
                "ticker": "ETH",
                "direction": "long",
                "action": "hold",
                "confidence": 0.78,
                "reasoning": "test",
            }],
        }

        wrote = asyncio.run(_write_decisions(
            "2026-08-27", payload, None,
            position_origin_decision={position_id: 101},
        ))

        self.assertEqual(wrote, 1)
        response = self.client.get("/api/trade/decisions").get_json()
        decision = response["decisions"][0]
        self.assertFalse(decision["execution_eligible"])
        self.assertEqual(decision["linked_position"]["status"], "open")
        self.assertEqual(response["summary"]["current_open_positions"], 1)
        self.assertEqual(response["summary"]["active_holding_advice"], 1)

    def test_historical_holding_advice_is_marked_as_closed(self):
        """历史持有建议对应的仓位平仓后，API 应返回明确关联状态。"""
        with sqlite3.connect(self.db_path) as conn:
            cur = conn.execute(
                """INSERT INTO trade_decisions
                   (decision_date, decision_type, ticker, direction, action,
                    confidence, reasoning, status, references_decision_ids, created_at)
                   VALUES ('2026-08-25', 'recommendation', 'ETH-USD', 'long', 'open',
                    0.7, 'origin', 'executed', '[]', ?)""",
                (int(time.time()),),
            )
            origin_id = cur.lastrowid
            conn.execute(
                """INSERT INTO trade_positions
                   (decision_id, ticker, direction, entry_price, entry_date,
                    quantity_usd, current_status, created_at)
                   VALUES (?, 'ETH-USD', 'long', 2400, '2026-08-25', 100, 'closed', ?)""",
                (origin_id, int(time.time())),
            )
            conn.execute(
                """INSERT INTO trade_decisions
                   (decision_date, decision_type, ticker, direction, action,
                    confidence, reasoning, status, references_decision_ids, created_at)
                   VALUES ('2026-08-25', 'holding_advice', 'ETH-USD', 'long', 'hold',
                    0.78, 'hold it', 'pending', ?, ?)""",
                (json.dumps([origin_id]), int(time.time())),
            )
            conn.commit()

        response = self.client.get("/api/trade/decisions").get_json()
        advice = next(d for d in response["decisions"] if d["decision_type"] == "holding_advice")
        self.assertFalse(advice["execution_eligible"])
        self.assertEqual(advice["linked_position"]["status"], "closed")
        self.assertEqual(response["summary"]["current_open_positions"], 0)
        self.assertEqual(response["summary"]["historical_holding_advice"], 1)

    def test_trade_ui_distinguishes_holding_advice_from_pending_execution(self):
        """前端必须有持仓建议专用状态和执行待办过滤。"""
        js_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "web", "trade.js")
        with open(js_path, encoding="utf-8") as fh:
            js = fh.read()
        self.assertIn("execution_eligible", js)
        self.assertIn("linked_position", js)
        self.assertIn("isExecutionPending", js)
        self.assertIn("decisionStatusKey", js)
        self.assertIn("execution_current", js)
        self.assertIn("stale_pending", js)
        self.assertIn("source_decision_date", js)
        self.assertIn("current_open_positions", js)
        self.assertIn("historical_holding_advice", js)


if __name__ == "__main__":
    unittest.main()
