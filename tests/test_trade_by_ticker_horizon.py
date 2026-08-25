"""
Tests for /api/trade/by_ticker + /api/trade/by_horizon 聚合 API。

覆盖:
- by_ticker: 按 ticker+direction 聚合 (总交易数/胜率/总 P&L/平均 P&L/平均持仓天数)
- by_horizon: 通过 JOIN trade_positions + trade_decisions 拿 horizon
- 0 条数据时返回 items: []，不崩
- DB 错误兜底返回 500
"""
import os
import sys
import time
import sqlite3
import tempfile
import unittest

# 让 tests 目录能找到顶层包
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.database import init_db
import web.server as web_server


class ByTickerHorizonApiTest(unittest.TestCase):
    """按 ticker + 按 horizon 聚合 API 测试"""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old_db_path = web_server._settings.DB_PATH
        web_server._settings.DB_PATH = self.db_path
        import asyncio
        asyncio.run(init_db())
        web_server.app.config["TESTING"] = True
        self.client = web_server.app.test_client()

    def tearDown(self):
        web_server._settings.DB_PATH = self._old_db_path
        from core.risk_guard import set_ai_paused
        try:
            set_ai_paused(False)
        except Exception:
            pass
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    # ── 工具: 写 trade_history + trade_positions + trade_decisions ──

    def _insert_history(self, position_id, ticker, direction, realized_pnl,
                        realized_pnl_pct, held_days, horizon=None, decision_id=None):
        """写 trade_history (1:1 with trade_positions) + 可选关联 decision。"""
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO trade_history
                   (position_id, ticker, direction, entry_price, exit_price,
                    entry_date, exit_date, quantity_usd, realized_pnl, realized_pnl_pct,
                    held_days, summary, generated_at, summary_generated_at)
                   VALUES (?, ?, ?, 100, 110,
                           '2026-08-20', '2026-08-23', 100, ?, ?,
                           ?, 'test', ?, ?)""",
                (position_id, ticker, direction, realized_pnl, realized_pnl_pct,
                 held_days, int(time.time()), int(time.time())),
            )
            conn.commit()

    def _insert_decision_and_position(self, position_id, decision_id, ticker,
                                      direction, horizon):
        """写 trade_decisions + trade_positions 用于 by_horizon JOIN。"""
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO trade_decisions
                   (id, decision_date, decision_type, ticker, direction, action,
                    confidence, horizon, reasoning, status, created_at)
                   VALUES (?, '2026-08-20', 'recommendation', ?, ?, 'open',
                    0.8, ?, 'test', 'executed', ?)""",
                (decision_id, ticker, direction, horizon, int(time.time())),
            )
            conn.execute(
                """INSERT INTO trade_positions
                   (id, decision_id, ticker, direction, entry_price, entry_date,
                    quantity_usd, current_status, exit_price, exit_date,
                    realized_pnl, realized_pnl_pct, created_at, closed_at)
                   VALUES (?, ?, ?, ?, 100, '2026-08-20', 100, 'closed',
                    110, '2026-08-23', 10, 10.0, ?, ?)""",
                (position_id, decision_id, ticker, direction,
                 int(time.time()), int(time.time())),
            )
            conn.commit()

    # ── /api/trade/by_ticker ──

    def test_by_ticker_empty(self):
        """0 条数据时返回 items: []"""
        resp = self.client.get("/api/trade/by_ticker")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["items"], [])
        self.assertEqual(j["count"], 0)

    def test_by_ticker_aggregate_same_ticker_different_direction(self):
        """同 ticker 不同 direction 各自聚合。"""
        # BTC-USD long: 2 胜 (50, 30) = 80, 2 总, 100%, +40 avg, 5d avg
        self._insert_history(1, "BTC-USD", "long", 50, 5.0, 4)
        self._insert_history(2, "BTC-USD", "long", 30, 3.0, 6)
        # BTC-USD short: 1 胜 (-20), 1 亏 (-30) = -50, 2 总, 0%, -25 avg, 3d avg
        self._insert_history(3, "BTC-USD", "short", -20, -2.0, 2)
        self._insert_history(4, "BTC-USD", "short", -30, -3.0, 4)
        # ETH-USD long: 1 胜 (40), 0 亏, 1 总, 100%, +40 avg, 2d avg
        self._insert_history(5, "ETH-USD", "long", 40, 4.0, 2)

        resp = self.client.get("/api/trade/by_ticker")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["count"], 3)  # 3 个 (ticker, direction) 组

        items_by_key = {(it["ticker"], it["direction"]): it for it in j["items"]}

        # BTC-USD long: 2 胜 0 亏, total_pnl=80, avg=40, win_rate=100
        btc_long = items_by_key[("BTC-USD", "long")]
        self.assertEqual(btc_long["total"], 2)
        self.assertEqual(btc_long["wins"], 2)
        self.assertEqual(btc_long["losses"], 0)
        self.assertEqual(btc_long["total_pnl"], 80.0)
        self.assertEqual(btc_long["avg_pnl"], 40.0)
        self.assertEqual(btc_long["avg_held_days"], 5.0)

        # BTC-USD short: 0 胜 2 亏, total_pnl=-50, avg=-25
        btc_short = items_by_key[("BTC-USD", "short")]
        self.assertEqual(btc_short["total"], 2)
        self.assertEqual(btc_short["wins"], 0)
        self.assertEqual(btc_short["losses"], 2)
        self.assertEqual(btc_short["total_pnl"], -50.0)
        self.assertEqual(btc_short["avg_pnl"], -25.0)
        self.assertEqual(btc_short["avg_held_days"], 3.0)

        # ETH-USD long: 1 胜 0 亏
        eth_long = items_by_key[("ETH-USD", "long")]
        self.assertEqual(eth_long["total"], 1)
        self.assertEqual(eth_long["wins"], 1)
        self.assertEqual(eth_long["total_pnl"], 40.0)

        # 验证 ORDER BY total_pnl DESC: BTC-USD long (+80) 第一
        self.assertEqual(j["items"][0]["ticker"], "BTC-USD")
        self.assertEqual(j["items"][0]["direction"], "long")

    def test_by_ticker_zero_pnl_counts_as_loss(self):
        """realized_pnl = 0 算 loss (不 > 0)"""
        self._insert_history(1, "X-USD", "long", 0, 0.0, 1)
        self._insert_history(2, "X-USD", "long", 10, 1.0, 1)

        resp = self.client.get("/api/trade/by_ticker")
        j = resp.get_json()
        item = j["items"][0]
        self.assertEqual(item["total"], 2)
        self.assertEqual(item["wins"], 1)
        self.assertEqual(item["losses"], 1)

    # ── /api/trade/by_horizon ──

    def test_by_horizon_empty(self):
        """0 条数据时返回 items: []"""
        resp = self.client.get("/api/trade/by_horizon")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["items"], [])
        self.assertEqual(j["count"], 0)

    def test_by_horizon_aggregate_same_horizon_different_ticker(self):
        """同 horizon 不同 ticker 聚合。"""
        # daily: 2 笔都来自 BTC-USD, +50 +30 = 80, 100% win
        self._insert_decision_and_position(1, 1, "BTC-USD", "long", "daily")
        self._insert_history(1, "BTC-USD", "long", 50, 5.0, 1)
        self._insert_decision_and_position(2, 2, "BTC-USD", "long", "daily")
        self._insert_history(2, "BTC-USD", "long", 30, 3.0, 1)

        # weekly: 2 笔 ETH + AAPL, +40 -20 = 20, 50% win
        self._insert_decision_and_position(3, 3, "ETH-USD", "long", "weekly")
        self._insert_history(3, "ETH-USD", "long", 40, 4.0, 7)
        self._insert_decision_and_position(4, 4, "AAPL", "long", "weekly")
        self._insert_history(4, "AAPL", "long", -20, -2.0, 5)

        # monthly: 1 笔 GOLD, +100, 100% win
        self._insert_decision_and_position(5, 5, "GC=F", "long", "monthly")
        self._insert_history(5, "GC=F", "long", 100, 10.0, 30)

        resp = self.client.get("/api/trade/by_horizon")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["count"], 3)

        by_horizon = {it["horizon"]: it for it in j["items"]}

        # daily
        self.assertIn("daily", by_horizon)
        d = by_horizon["daily"]
        self.assertEqual(d["total"], 2)
        self.assertEqual(d["wins"], 2)
        self.assertEqual(d["losses"], 0)
        self.assertEqual(d["total_pnl"], 80.0)
        self.assertEqual(d["avg_pnl"], 40.0)

        # weekly
        self.assertIn("weekly", by_horizon)
        w = by_horizon["weekly"]
        self.assertEqual(w["total"], 2)
        self.assertEqual(w["wins"], 1)
        self.assertEqual(w["losses"], 1)
        self.assertEqual(w["total_pnl"], 20.0)

        # monthly
        self.assertIn("monthly", by_horizon)
        m = by_horizon["monthly"]
        self.assertEqual(m["total"], 1)
        self.assertEqual(m["total_pnl"], 100.0)

        # ORDER BY total_pnl DESC: monthly > daily > weekly
        self.assertEqual(j["items"][0]["horizon"], "monthly")
        self.assertEqual(j["items"][1]["horizon"], "daily")
        self.assertEqual(j["items"][2]["horizon"], "weekly")

    def test_by_horizon_no_decision_is_unknown(self):
        """trade_history 没有关联 decision_id 时 horizon='unknown'。"""
        self._insert_history(1, "BTC-USD", "long", 10, 1.0, 1)
        resp = self.client.get("/api/trade/by_horizon")
        j = resp.get_json()
        self.assertEqual(j["count"], 1)
        self.assertEqual(j["items"][0]["horizon"], "unknown")

    def test_by_horizon_response_shape(self):
        """响应字段完整"""
        self._insert_decision_and_position(1, 1, "BTC-USD", "long", "3day")
        self._insert_history(1, "BTC-USD", "long", 25, 2.5, 3)

        resp = self.client.get("/api/trade/by_horizon")
        j = resp.get_json()
        item = j["items"][0]
        for field in ("horizon", "total", "wins", "losses",
                      "avg_pnl", "avg_pnl_pct", "total_pnl", "avg_held_days"):
            self.assertIn(field, item, f"missing field: {field}")

    # ── DB 错误兜底 ──

    def test_by_ticker_db_error_returns_500(self):
        """DB 错误时 by_ticker 兜底返回 500。"""
        # 强制 get_db() 抛异常
        original_get_db = web_server.get_db
        def broken_db():
            raise RuntimeError("simulated DB failure")
        web_server.get_db = broken_db
        try:
            resp = self.client.get("/api/trade/by_ticker")
            self.assertEqual(resp.status_code, 500)
            j = resp.get_json()
            self.assertIn("error", j)
            self.assertIn("simulated DB failure", j["error"])
        finally:
            web_server.get_db = original_get_db

    def test_by_horizon_db_error_returns_500(self):
        """DB 错误时 by_horizon 兜底返回 500。"""
        original_get_db = web_server.get_db
        def broken_db():
            raise RuntimeError("simulated DB failure")
        web_server.get_db = broken_db
        try:
            resp = self.client.get("/api/trade/by_horizon")
            self.assertEqual(resp.status_code, 500)
            j = resp.get_json()
            self.assertIn("error", j)
            self.assertIn("simulated DB failure", j["error"])
        finally:
            web_server.get_db = original_get_db


if __name__ == "__main__":
    unittest.main()
