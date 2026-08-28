"""
Tests for AI 自主交易代理 (v1.2).

覆盖：
- core/ticker_mapping: TV↔yfinance 双向映射
- core/risk_guard: 4 个硬限额 + AI_PAUSED
- core/yfinance_client: 5min 缓存
- db 4 新表: 写读 + 幂等
- web/server.py 11 个 trade API: 端点 + 响应
- pipeline/trade_orchestrator: 串联逻辑（无 AI 调用）
"""
import os
import sys
import json
import time
import sqlite3
import tempfile
import unittest
import shutil
from unittest.mock import patch

# 让 tests 目录能找到顶层包
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.database import init_db
import web.server as web_server


# ── 1. Ticker Mapping ───────────────────────────────────

class TickerMappingTest(unittest.TestCase):
    """TV → yfinance 双向映射"""

    def test_known_tv_to_yfinance(self):
        from core.ticker_mapping import tv_to_yfinance, is_known_tv, known_tv_tickers
        # 已知 ticker
        self.assertEqual(tv_to_yfinance("SPX"), "^GSPC")
        self.assertEqual(tv_to_yfinance("BTCUSD"), "BTC-USD")
        self.assertEqual(tv_to_yfinance("GOLD"), "GC=F")
        self.assertEqual(tv_to_yfinance("BRN1!"), "BZ=F")
        self.assertTrue(is_known_tv("SPX"))
        # 大小写无关
        self.assertEqual(tv_to_yfinance("spx"), "^GSPC")
        # 至少 14 个
        self.assertGreaterEqual(len(known_tv_tickers()), 14)

    def test_unknown_passthrough(self):
        from core.ticker_mapping import tv_to_yfinance, is_known_tv
        # 未知 ticker 直接透传
        self.assertEqual(tv_to_yfinance("XYZ123"), "XYZ123")
        self.assertEqual(tv_to_yfinance("AAPL"), "AAPL")  # 不在表里
        self.assertFalse(is_known_tv("XYZ123"))

    def test_yfinance_to_tv_roundtrip(self):
        from core.ticker_mapping import tv_to_yfinance, yfinance_to_tv
        # 已知的能转回来
        for tv in ("SPX", "BTCUSD", "GOLD", "DXY"):
            yf = tv_to_yfinance(tv)
            self.assertEqual(yfinance_to_tv(yf), tv)
        # 未知透传
        self.assertEqual(yfinance_to_tv("UNKNOWN"), "UNKNOWN")

    def test_empty_input(self):
        from core.ticker_mapping import tv_to_yfinance, yfinance_to_tv
        self.assertEqual(tv_to_yfinance(""), "")
        self.assertEqual(tv_to_yfinance(None), "")
        self.assertEqual(yfinance_to_tv(""), "")


# ── 2. Risk Guard ───────────────────────────────────────

class RiskGuardTest(unittest.TestCase):
    """4 个硬限额 + AI_PAUSED 状态"""

    def setUp(self):
        from core import risk_guard
        # 用临时 DB
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        from config import settings
        self._old_db_path = settings.DB_PATH
        settings.DB_PATH = self.db_path
        # 初始化 DB
        import asyncio
        asyncio.run(init_db())
        # 注入 risk_guard 内部 _db_path
        self._orig_db_path = risk_guard._db_path
        risk_guard._db_path = lambda: self.db_path

    def tearDown(self):
        from core import risk_guard
        from config import settings
        risk_guard._db_path = self._orig_db_path
        settings.DB_PATH = self._old_db_path
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_paused_blocks_recommendation(self):
        from core.risk_guard import set_ai_paused, check_recommendation
        set_ai_paused(True)
        allow, reason = check_recommendation("BTC-USD", 50, "daily")
        self.assertFalse(allow)
        self.assertIn("暂停", reason)
        set_ai_paused(False)

    def test_per_trade_limit(self):
        from core.risk_guard import check_recommendation, set_ai_paused
        set_ai_paused(False)
        # 超 MAX_POSITION_USD (默认 100)
        allow, reason = check_recommendation("BTC-USD", 500, "daily")
        self.assertFalse(allow)
        self.assertIn("单笔", reason)

    def test_per_ticker_limit(self):
        from core.risk_guard import check_recommendation, set_ai_paused
        from config import settings
        set_ai_paused(False)
        # 模拟已有 400 USD 的 BTC-USD open
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO trade_positions
                   (decision_id, ticker, tv_ticker, direction, entry_price,
                    entry_date, quantity_usd, current_status, created_at)
                   VALUES (NULL, 'BTC-USD', 'BTCUSD', 'long', 50000.0,
                           '2026-01-01', 400.0, 'open', ?)""",
                (int(time.time()),),
            )
            conn.commit()
        # 再想开 200 → 累计 600 > MAX_TICKER_USD (默认 500)
        allow, reason = check_recommendation("BTC-USD", 200, "daily")
        self.assertFalse(allow)
        self.assertIn("累计", reason)

    def test_position_count_unlimited(self):
        """v1.2.1: 移除持仓数量上限。模拟已有 10 个 open，新开第 11 个仍允许。"""
        from core.risk_guard import check_recommendation, set_ai_paused
        set_ai_paused(False)
        # 模拟已有 10 个 open
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            for i, t in enumerate(["A", "B", "C", "D", "E", "F", "G", "H", "I", "J"]):
                conn.execute(
                    """INSERT INTO trade_positions
                       (decision_id, ticker, tv_ticker, direction, entry_price,
                        entry_date, quantity_usd, current_status, created_at)
                       VALUES (NULL, ?, ?, 'long', 100.0, '2026-01-01', 50.0, 'open', ?)""",
                    (t, t, int(time.time()) + i),
                )
            conn.commit()
        # 第 11 个 → 不应被持仓数量限制（v1.2.1 移除此检查）
        allow, reason = check_recommendation("NEW-USD", 50, "daily")
        self.assertTrue(allow, f"应允许无限持仓，但被拒绝: {reason}")

    def test_daily_loss_halt(self):
        from core.risk_guard import check_recommendation, set_ai_paused
        from config import settings
        set_ai_paused(False)
        # 模拟今日 -400 亏损 (超 MAX_DAILY_LOSS=-300)
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO trade_history
                   (position_id, ticker, direction, entry_price, exit_price,
                    entry_date, exit_date, quantity_usd, realized_pnl, realized_pnl_pct,
                    held_days, generated_at)
                   VALUES (1, 'BTC-USD', 'long', 50000, 49000,
                           '2026-01-01', strftime('%Y-%m-%d', 'now', '+8 hours'),
                           100, -400, -2.0, 1, ?)""",
                (int(time.time()),),
            )
            conn.commit()
        allow, reason = check_recommendation("BTC-USD", 50, "daily")
        self.assertFalse(allow)
        self.assertIn("亏损", reason)

    def test_ok_path(self):
        from core.risk_guard import check_recommendation, set_ai_paused
        set_ai_paused(False)
        allow, reason = check_recommendation("BTC-USD", 50, "daily")
        self.assertTrue(allow)
        self.assertEqual(reason, "ok")

    def test_status_snapshot(self):
        from core.risk_guard import get_status, set_ai_paused
        set_ai_paused(False)
        st = get_status()
        self.assertIn("ai_paused", st)
        self.assertIn("max_position_usd", st)
        self.assertIn("current_open_positions", st)
        self.assertEqual(st["current_open_positions"], 0)
        self.assertEqual(st["ai_paused"], False)


# ── 3. yfinance Client (cache only) ────────────────────

class YFinanceCacheTest(unittest.TestCase):
    """5min 缓存逻辑（不调真实网络）"""

    def test_cache_key_format(self):
        from core.yfinance_client import _key
        self.assertEqual(_key("BTC-USD", "2026-08-24"), "BTC-USD|2026-08-24")
        self.assertEqual(_key("^GSPC", "2026-01-01"), "^GSPC|2026-01-01")

    def test_clear_cache(self):
        from core.yfinance_client import _cache, clear_cache
        _cache["TEST|2026-01-01"] = (100.0, time.time())
        self.assertIn("TEST|2026-01-01", _cache)
        clear_cache()
        self.assertEqual(len(_cache), 0)


# ── 4. DB 4 张新表 ─────────────────────────────────────

class TradeTablesTest(unittest.TestCase):
    """4 张新表 DDL 幂等 + 写读"""

    def setUp(self):
        fd, tmp_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self.db_path = tmp_path
        # 必须把 init_db 指向这个临时 db
        import config.settings as _s
        self._old_db_path = _s.DB_PATH
        _s.DB_PATH = tmp_path
        import asyncio
        asyncio.run(init_db())

    def tearDown(self):
        import config.settings as _s
        _s.DB_PATH = self._old_db_path
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_init_db_creates_trade_tables(self):
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            cur = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'trade_%' OR name='strategy_adjustments'"
            )
            tables = {row[0] for row in cur.fetchall()}
        self.assertIn("trade_decisions", tables)
        self.assertIn("trade_positions", tables)
        self.assertIn("trade_history", tables)
        self.assertIn("strategy_adjustments", tables)

    def test_idempotent_init(self):
        """多次调用 init_db 不应报错"""
        from db.database import init_db
        import asyncio
        asyncio.run(init_db())  # 第二次
        asyncio.run(init_db())  # 第三次
        # 表依然在
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            cur = conn.execute("SELECT COUNT(*) FROM trade_positions")
            count = cur.fetchone()[0]
        self.assertEqual(count, 0)

    def test_trade_decisions_schema(self):
        """关键列存在"""
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(trade_decisions)")}
        for col in ("id", "decision_date", "decision_type", "ticker", "direction",
                    "action", "confidence", "status", "created_at"):
            self.assertIn(col, cols, f"trade_decisions 缺列 {col}")

    def test_trade_positions_schema(self):
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(trade_positions)")}
        for col in ("id", "ticker", "direction", "entry_price", "entry_date",
                    "quantity_usd", "current_status", "created_at"):
            self.assertIn(col, cols)

    def test_trade_history_schema(self):
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(trade_history)")}
        for col in ("position_id", "ticker", "entry_price", "exit_price",
                    "realized_pnl", "held_days", "summary"):
            self.assertIn(col, cols)

    def test_strategy_adjustments_schema(self):
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(strategy_adjustments)")}
        for col in ("id", "adjustment_date", "total_trades", "win_rate",
                    "avg_pnl", "adjustments", "reasoning", "created_at"):
            self.assertIn(col, cols)


# ── 5. Web Server 11 个 trade API ──────────────────────

class TradeApiTest(unittest.TestCase):
    """测试 v1.2 11 个 trade API"""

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
        # 重置 AI_PAUSED
        from core.risk_guard import set_ai_paused
        try:
            set_ai_paused(False)
        except Exception:
            pass
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    # ── 路由 ──
    def test_trade_page(self):
        resp = self.client.get("/trade")
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b"AI \xe8\x87\xaa\xe4\xb8\xbb\xe4\xba\xa4\xe6\x98\x93", resp.data)  # AI 自主交易

    # ── /api/trade/status ──
    def test_api_trade_status(self):
        resp = self.client.get("/api/trade/status")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertTrue(j["ok"])
        self.assertIn("risk", j)
        self.assertIn("limits", j)
        self.assertEqual(j["risk"]["ai_paused"], False)
        self.assertEqual(j["risk"]["current_open_positions"], 0)
        self.assertEqual(j["limits"]["max_position_usd"], 100.0)
        self.assertEqual(j["limits"]["max_positions"], None)  # v1.2.1: None = 无限制

    # ── /api/trade/decisions ──
    def test_api_trade_decisions_empty(self):
        resp = self.client.get("/api/trade/decisions")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["count"], 0)
        self.assertEqual(j["decisions"], [])

    def test_api_trade_decisions_with_data(self):
        # 写一条
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO trade_decisions
                   (decision_date, decision_type, ticker, tv_ticker, direction, action,
                    confidence, horizon, reasoning, supporting_themes, supporting_news_ids,
                    risks, status, created_at)
                   VALUES ('2026-08-24', 'recommendation', 'BTC-USD', 'BTCUSD', 'long', 'open',
                    0.85, 'daily', 'ETF 流入', '[]', '[]', '[]', 'pending', ?)""",
                (int(time.time()),),
            )
            conn.commit()
        resp = self.client.get("/api/trade/decisions?limit=10")
        j = resp.get_json()
        self.assertEqual(j["count"], 1)
        d = j["decisions"][0]
        self.assertEqual(d["ticker"], "BTC-USD")
        self.assertEqual(d["direction"], "long")
        self.assertEqual(d["confidence"], 0.85)
        self.assertEqual(d["status"], "pending")

    def test_api_trade_decisions_filter_by_date(self):
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO trade_decisions
                   (decision_date, decision_type, ticker, direction, action,
                    confidence, reasoning, status, created_at)
                   VALUES ('2026-08-23', 'recommendation', 'BTC-USD', 'long', 'open',
                    0.7, 'x', 'pending', ?),
                          ('2026-08-24', 'recommendation', 'ETH-USD', 'long', 'open',
                    0.8, 'y', 'pending', ?)""",
                (int(time.time()), int(time.time())),
            )
            conn.commit()
        resp = self.client.get("/api/trade/decisions?date=2026-08-24")
        j = resp.get_json()
        self.assertEqual(j["count"], 1)
        self.assertEqual(j["decisions"][0]["ticker"], "ETH-USD")

    def test_api_trade_decisions_marks_stale_pending_as_non_executable(self):
        """历史 pending 决策只保留审计，不应显示为当前执行待办。"""
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.executemany(
                """INSERT INTO trade_decisions
                   (decision_date, decision_type, ticker, direction, action,
                    confidence, reasoning, status, created_at)
                   VALUES (?, 'recommendation', ?, 'long', 'open', ?, ?, 'pending', ?)""",
                [
                    ("2026-08-27", "OLD-USD", 0.9, "stale", 1),
                    ("2026-08-28", "BTC-USD", 0.8, "current", 2),
                ],
            )
            conn.commit()

        with patch.object(web_server, "_trade_today", return_value="2026-08-28"):
            response = self.client.get("/api/trade/decisions?limit=10")
        payload = response.get_json()
        by_ticker = {d["ticker"]: d for d in payload["decisions"]}

        self.assertFalse(by_ticker["OLD-USD"]["execution_current"])
        self.assertEqual(by_ticker["OLD-USD"]["execution_state"], "stale")
        self.assertTrue(by_ticker["BTC-USD"]["execution_current"])
        self.assertEqual(by_ticker["BTC-USD"]["execution_state"], "ready")
        self.assertEqual(payload["summary"]["pending_executable"], 1)
        self.assertEqual(payload["summary"]["stale_pending"], 1)

    # ── /api/trade/positions ──
    def test_api_trade_positions(self):
        # 写 1 open + 1 closed
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO trade_positions
                   (decision_id, ticker, direction, entry_price, entry_date,
                    quantity_usd, current_status, created_at)
                   VALUES (1, 'BTC-USD', 'long', 50000, '2026-08-20', 100, 'open', ?),
                          (2, 'ETH-USD', 'short', 3000, '2026-08-15', 80, 'closed', ?)""",
                (int(time.time()), int(time.time())),
            )
            conn.commit()
        resp = self.client.get("/api/trade/positions")
        j = resp.get_json()
        self.assertEqual(j["count"], 2)

    def test_api_trade_positions_filter_open(self):
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO trade_positions
                   (decision_id, ticker, direction, entry_price, entry_date,
                    quantity_usd, current_status, created_at)
                   VALUES (1, 'BTC-USD', 'long', 50000, '2026-08-20', 100, 'open', ?),
                          (2, 'ETH-USD', 'short', 3000, '2026-08-15', 80, 'closed', ?)""",
                (int(time.time()), int(time.time())),
            )
            conn.commit()
        resp = self.client.get("/api/trade/positions?status=open")
        j = resp.get_json()
        self.assertEqual(j["count"], 1)
        self.assertEqual(j["positions"][0]["ticker"], "BTC-USD")

    def test_api_trade_positions_exposes_decision_source(self):
        """持仓必须能追溯到实际执行的开仓决策，而不是直接连历史建议。"""
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO trade_decisions
                   (id, decision_date, decision_type, ticker, direction, action,
                    confidence, reasoning, status, executed_position_id, created_at)
                   VALUES (101, '2026-08-28', 'recommendation', 'BTC-USD', 'long', 'open',
                           0.8, 'latest decision', 'executed', 1, ?)""",
                (int(time.time()),),
            )
            conn.execute(
                """INSERT INTO trade_positions
                   (id, decision_id, ticker, direction, entry_price, entry_date,
                    quantity_usd, current_status, created_at)
                   VALUES (1, 101, 'BTC-USD', 'long', 50000, '2026-08-28', 100, 'open', ?)""",
                (int(time.time()),),
            )
            conn.commit()

        payload = self.client.get("/api/trade/positions?status=open").get_json()
        position = payload["positions"][0]
        self.assertEqual(position["source_decision_date"], "2026-08-28")
        self.assertEqual(position["source_decision_status"], "executed")
        self.assertEqual(position["simulation_source"], "decision_execution")

    # ── /api/trade/positions/close (POST) ──
    def test_api_trade_positions_close_missing_id(self):
        resp = self.client.post("/api/trade/positions/close", json={})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("position_id", resp.get_json()["error"])

    def test_api_trade_positions_close_not_found(self):
        resp = self.client.post("/api/trade/positions/close", json={"position_id": 9999})
        self.assertEqual(resp.status_code, 404)

    # ── /api/trade/history ──
    def test_api_trade_history_empty(self):
        resp = self.client.get("/api/trade/history")
        j = resp.get_json()
        self.assertEqual(j["count"], 0)
        self.assertEqual(j["history"], [])

    def test_api_trade_history_with_data(self):
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO trade_history
                   (position_id, ticker, direction, entry_price, exit_price,
                    entry_date, exit_date, quantity_usd, realized_pnl, realized_pnl_pct,
                    held_days, summary, what_worked, what_didnt, tags,
                    generated_at, summary_generated_at)
                   VALUES (1, 'BTC-USD', 'long', 50000, 51000,
                           '2026-08-20', '2026-08-23', 100, 20, 2.0,
                           3, '盈利平仓', '["timing good"]', '["sizing too small"]',
                           '["btc-daily"]', ?, ?)""",
                (int(time.time()), int(time.time())),
            )
            conn.commit()
        resp = self.client.get("/api/trade/history?limit=5")
        j = resp.get_json()
        self.assertEqual(j["count"], 1)
        h = j["history"][0]
        self.assertEqual(h["ticker"], "BTC-USD")
        self.assertEqual(h["summary"], "盈利平仓")
        self.assertEqual(h["what_worked"], ["timing good"])
        self.assertEqual(h["tags"], ["btc-daily"])

    # ── /api/trade/reflections ──
    def test_api_trade_reflections_empty(self):
        resp = self.client.get("/api/trade/reflections")
        j = resp.get_json()
        self.assertEqual(j["count"], 0)

    def test_api_trade_reflections_with_data(self):
        with sqlite3.connect(self.db_path, timeout=5) as conn:
            conn.execute(
                """INSERT INTO strategy_adjustments
                   (adjustment_date, total_trades, win_rate, avg_pnl, avg_pnl_pct,
                    best_tag, worst_tag, adjustments, confidence_in_patterns, reasoning,
                    applied_count, created_at)
                   VALUES ('2026-08-23', 10, 0.7, 50.0, 1.5,
                           'btc-daily', 'meme-short',
                           '[{"type":"prefer_tag","tag":"btc-daily","weight":0.8,"description":"加重"}]',
                           '{"btc-daily":0.85}', 'BTC 3day 胜率 70%',
                           0, ?)""",
                (int(time.time()),),
            )
            conn.commit()
        resp = self.client.get("/api/trade/reflections?limit=5")
        j = resp.get_json()
        self.assertEqual(j["count"], 1)
        r = j["reflections"][0]
        self.assertEqual(r["total_trades"], 10)
        self.assertEqual(r["best_tag"], "btc-daily")
        self.assertEqual(r["adjustments"][0]["type"], "prefer_tag")
        self.assertEqual(r["confidence_in_patterns"]["btc-daily"], 0.85)

    # ── /api/trade/pause / resume ──
    def test_api_trade_pause_resume(self):
        from core.risk_guard import is_ai_paused

        resp = self.client.post("/api/trade/pause")
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.get_json()["ai_paused"])
        self.assertTrue(is_ai_paused())

        resp = self.client.post("/api/trade/resume")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.get_json()["ai_paused"])
        self.assertFalse(is_ai_paused())

    # ── /api/trade/run/* (只检查不崩溃，不实际跑 AI) ──
    def test_api_trade_run_daily_no_insights(self):
        """没有 4 period insight 时，run_daily 应返回 ok=False no_period_insights"""
        resp = self.client.post("/api/trade/run/daily")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertFalse(j.get("ok", True))  # 应该失败
        # advisor 阶段会因无 insights 失败
        self.assertEqual(j.get("error", ""), "no_period_insights")

    def test_api_trade_run_review_empty(self):
        """无 open positions 时 run_review 应返回 ok=True + 全 0"""
        resp = self.client.post("/api/trade/run/review")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["open_count"], 0)

    def test_api_trade_run_reflect_no_trades(self):
        """无 trade_history 时 run_reflect 应返回 ok=False no_trades"""
        resp = self.client.post("/api/trade/run/reflect")
        self.assertEqual(resp.status_code, 200)
        j = resp.get_json()
        self.assertFalse(j.get("ok", True))


# ── 6. Trade Orchestrator (无 AI) ──────────────────────

class TradeOrchestratorTest(unittest.TestCase):
    """orchestrator 在 AI_PAUSED 时的短路逻辑"""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._old_db_path = web_server._settings.DB_PATH
        web_server._settings.DB_PATH = self.db_path
        import asyncio
        asyncio.run(init_db())

    def tearDown(self):
        web_server._settings.DB_PATH = self._old_db_path
        from core.risk_guard import set_ai_paused
        try:
            set_ai_paused(False)
        except Exception:
            pass
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def test_daily_cycle_paused_short_circuit(self):
        from core.risk_guard import set_ai_paused
        from pipeline.trade_orchestrator import run_daily_cycle
        set_ai_paused(True)
        result = asyncio.run(run_daily_cycle("2026-08-24")) if False else None
        # 改用 import
        import asyncio as _aio
        result = _aio.run(run_daily_cycle("2026-08-24"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "AI_PAUSED")
        self.assertEqual(result["phase"], "advisor")

    def test_review_cycle_paused_short_circuit(self):
        from core.risk_guard import set_ai_paused
        from pipeline.trade_orchestrator import run_review_cycle
        set_ai_paused(True)
        import asyncio as _aio
        result = _aio.run(run_review_cycle())
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "AI_PAUSED")


import asyncio  # 放最下面 import 让上面干净


if __name__ == "__main__":
    unittest.main()
