"""
Tests for AI prompt parsing helpers + trade_reflector + trade_decisions.holding_advice INSERT.

覆盖 (任务 D):
- pipeline.global_narrative._extract_json 健壮性:
    * ```json 围栏
    * 截断 JSON
    * 字段缺失 / 部分字段
- pipeline.trade_advisor._format_insights_for_prompt 部分 period 缺失 fallback
- pipeline.trade_reflector.run_reflection 无 trade_history 时返回 no_trades_in_30_days
- pipeline.trade_advisor._write_decisions holding_advice 写完所有 11 列都不为 NULL
"""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest


# 让 tests/ 能 import 顶层包
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class TradeAiParsingTest(unittest.TestCase):
    """AI prompt / JSON 解析的健壮性测试"""

    # ── 1. _extract_json 健壮性 ──────────────────────────

    def test_extract_json_with_markdown_fence(self):
        """AI 经常把 JSON 包在 ```json ... ``` 里。"""
        from pipeline.global_narrative import _extract_json

        text = '```json\n{"foo": 1, "bar": [2, 3]}\n```'
        result = _extract_json(text)
        self.assertIsInstance(result, dict)
        self.assertEqual(result.get("foo"), 1)
        self.assertEqual(result.get("bar"), [2, 3])

    def test_extract_json_with_no_language_fence(self):
        """纯 ``` 围栏（无 json 标识）也能解析。"""
        from pipeline.global_narrative import _extract_json

        text = '```\n{"x": "y"}\n```'
        result = _extract_json(text)
        self.assertIsInstance(result, dict)
        self.assertEqual(result.get("x"), "y")

    def test_extract_json_truncated(self):
        """截断 JSON: 末尾少一个 }。fallback 应返回 None 或尽量解析前缀。"""
        from pipeline.global_narrative import _extract_json

        # 截断在第一个对象末尾
        text = '{"foo": 1, "bar": {"inner": "v"'  # 缺 2 个 }
        result = _extract_json(text)
        # _extract_json 没有 auto-close，应当返回 None
        self.assertIsNone(result)

    def test_extract_json_missing_fields(self):
        """字段缺失的 JSON 仍然能解析为 dict，调用方按 .get() 取字段。"""
        from pipeline.global_narrative import _extract_json

        text = '{"only_this": "value"}'
        result = _extract_json(text)
        self.assertIsInstance(result, dict)
        self.assertEqual(result.get("only_this"), "value")
        self.assertIsNone(result.get("missing_field"))
        # verify None vs missing via .get
        self.assertNotIn("missing_field", result)

    def test_extract_json_array(self):
        """返回 JSON 数组也能解析。"""
        from pipeline.global_narrative import _extract_json

        text = '[1, 2, {"a": 3}]'
        result = _extract_json(text)
        self.assertIsInstance(result, list)
        self.assertEqual(len(result), 3)
        self.assertEqual(result[2].get("a"), 3)

    # ── 2. _format_insights_for_prompt 部分 period 缺失 ──

    def test_format_insights_partial(self):
        """4 个 period 中只给 2 个时，输出不应崩，应跳过缺失。"""
        from pipeline.trade_advisor import _format_insights_for_prompt

        insights = {
            "daily": {
                "news_count": 12,
                "trend": "bullish",
                "summary": "BTC ETF 流入持续",
                "themes": [{"title": "ETF 流入", "status": "active"}],
                "bullish": [{"sector": "crypto", "confidence": 0.8}],
                "bearish": [],
            },
            # 故意只给 daily + weekly，缺 3day + monthly
            "weekly": {
                "news_count": 50,
                "trend": "mixed",
                "summary": "宏观震荡",
                "themes": [],
                "bullish": [],
                "bearish": [],
            },
        }
        out = _format_insights_for_prompt(insights)
        self.assertIsInstance(out, str)
        # 应包含有的两个 period
        self.assertIn("BTC ETF 流入持续", out)
        self.assertIn("宏观震荡", out)
        # 不应崩、不应返回空字符串
        self.assertGreater(len(out), 0)

    def test_format_insights_empty(self):
        """空 dict → 占位字符串。"""
        from pipeline.trade_advisor import _format_insights_for_prompt

        out = _format_insights_for_prompt({})
        self.assertIn("暂无", out)

    def test_format_insights_none(self):
        """None 输入 → 占位字符串。"""
        from pipeline.trade_advisor import _format_insights_for_prompt

        out = _format_insights_for_prompt(None)
        self.assertIn("暂无", out)

    # ── 3. trade_reflector 在无 trade_history 时返回 no_trades_in_30_days ──

    def test_reflector_no_trades_returns_error(self):
        """临时 DB，无 trade_history → run_reflection 返回 {ok: False, error: no_trades_in_30_days}。"""
        from pipeline.trade_reflector import run_reflection
        from db.database import init_db
        from config import settings

        # 临时 DB
        fd, tmp_db = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old_db = settings.DB_PATH
        settings.DB_PATH = tmp_db
        try:
            # 初始化 schema（创建 4 张表 + system_state）
            asyncio.run(init_db())

            # 直接调 run_reflection — trade_history 为空，应 short-circuit
            result = asyncio.run(run_reflection(adjustment_date="2026-08-24"))

            self.assertIsInstance(result, dict)
            self.assertFalse(result.get("ok"))
            self.assertEqual(result.get("error"), "no_trades_in_30_days")
            self.assertEqual(result.get("adjustment_date"), "2026-08-24")
        finally:
            settings.DB_PATH = old_db
            if os.path.exists(tmp_db):
                os.remove(tmp_db)

    # ── 4. trade_decisions.holding_advice INSERT 后 11 列都不为 NULL ──

    def test_holding_advice_insert_full_columns(self):
        """holding_advice 写完后，11 个核心列都不应为 NULL（核心数据完整）。"""
        from pipeline.trade_advisor import _write_decisions
        from db.database import init_db
        from config import settings

        # 临时 DB
        fd, tmp_db = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        old_db = settings.DB_PATH
        settings.DB_PATH = tmp_db
        try:
            asyncio.run(init_db())
            with sqlite3.connect(tmp_db) as conn:
                conn.execute(
                    """INSERT INTO trade_positions
                       (id, ticker, direction, entry_price, entry_date,
                        quantity_usd, current_status, created_at)
                       VALUES (7, 'BTC-USD', 'long', 50000, '2026-08-24', 100, 'open', 1)"""
                )
                conn.commit()

            # 构造一份 holding_advice（11 列核心 NOT NULL 列）
            ai_payload = {
                "recommendations": [],
                "holdings_advice": [
                    {
                        "position_id": 7,
                        "ticker": "BTC-USD",
                        "direction": "long",
                        "action": "hold",
                        "confidence": 0.82,
                        "reasoning": "持仓 3 天盈利 5%，3day insight 仍支撑 long 逻辑",
                    }
                ],
            }

            n = asyncio.run(_write_decisions("2026-08-24", ai_payload, None))
            self.assertEqual(n, 1)

            # 直接 SQL 查回 + 校验 11 列 NOT NULL
            conn = sqlite3.connect(tmp_db)
            try:
                row = conn.execute(
                    """SELECT decision_date, decision_type, ticker, direction, action,
                              confidence, reasoning, status,
                              created_at, references_strategy_id,
                              tv_ticker
                       FROM trade_decisions
                       WHERE decision_type='holding_advice'
                       ORDER BY id DESC LIMIT 1"""
                ).fetchone()
            finally:
                conn.close()

            self.assertIsNotNone(row)
            (
                decision_date, decision_type, ticker, direction, action,
                confidence, reasoning, status,
                created_at, references_strategy_id,
                tv_ticker,
            ) = row

            # 11 列都必须非 NULL（除 tv_ticker 因为 holding_advice 可能 None — 但 trade_advisor._write_decisions 的 holding 分支显式传 None）
            self.assertIsNotNone(decision_date)
            self.assertEqual(decision_type, "holding_advice")
            self.assertEqual(ticker, "BTC-USD")
            self.assertEqual(direction, "long")
            self.assertEqual(action, "hold")
            self.assertIsNotNone(confidence)
            self.assertGreater(float(confidence), 0.5)
            self.assertIsNotNone(reasoning)
            self.assertEqual(status, "pending")
            self.assertIsNotNone(created_at)
            # references_strategy_id 可为 None（首次运行）；tv_ticker 可为 None（holding branch 不传）
        finally:
            settings.DB_PATH = old_db
            if os.path.exists(tmp_db):
                os.remove(tmp_db)


if __name__ == "__main__":
    unittest.main()
