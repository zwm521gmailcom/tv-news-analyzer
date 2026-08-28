"""
Tests for v1.2.2+ per-instrument AI decision architecture.

覆盖：
- _normalize_ticker（TV 风格 → yfinance 风格 post-processing）
- _size_from_confidence（confidence 加权仓位）
- _build_ticker_universe（候选 ticker 池构造）
- _dedup_decisions（同 ticker 去重 + 反向冲突检测）
- _evaluate_ticker_open（per-ticker AI 调用 + normalize + size + confidence gate）
- _extract_symbols_from_insights（从 insights 提取 ticker）
"""
import os
import sys
import json
import time
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.database import init_db


def _setup_temp_db():
    """返回临时 DB 路径，并 monkey-patch settings.DB_PATH。"""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    import config.settings as s
    old = s.DB_PATH
    s.DB_PATH = path
    import asyncio
    asyncio.run(init_db())
    return path, old


def _teardown_temp_db(path, old_db_path):
    import config.settings as s
    s.DB_PATH = old_db_path
    if os.path.exists(path):
        os.remove(path)


class NormalizeTickerTest(unittest.TestCase):
    """AI 返回 ticker → 规范化（TV → yfinance）。"""

    def test_tv_to_yfinance_mappings(self):
        from pipeline.trade_advisor import _normalize_ticker
        cases = [
            ("BTCUSD", "BTC-USD"),
            ("ETHUSD", "ETH-USD"),
            ("DXY", "DX-Y.NYB"),
            ("US10Y", "^TNX"),
            ("BRN1!", "BZ=F"),
            ("CL1!", "CL=F"),
            ("SPX", "^GSPC"),
            ("IXIC", "^IXIC"),
            ("DJI", "^DJI"),
            ("NI225", "^N225"),
            ("HSI", "^HSI"),
            ("GOLD", "GC=F"),
            ("EURUSD", "EURUSD=X"),
            ("USDJPY", "JPY=X"),
        ]
        for tv, expected in cases:
            self.assertEqual(_normalize_ticker(tv), expected, f"{tv} → {expected}")

    def test_already_yfinance_unchanged(self):
        from pipeline.trade_advisor import _normalize_ticker
        for yf in ("BTC-USD", "^GSPC", "GC=F", "EURUSD=X", "DX-Y.NYB", "^TNX"):
            self.assertEqual(_normalize_ticker(yf), yf, f"{yf} should be unchanged")

    def test_unknown_ticker_passthrough(self):
        from pipeline.trade_advisor import _normalize_ticker
        # 未知 ticker（不在 ticker_mapping 表里）原样返回
        self.assertEqual(_normalize_ticker("XYZ123"), "XYZ123")
        self.assertEqual(_normalize_ticker("AAPL"), "AAPL")

    def test_empty_string(self):
        from pipeline.trade_advisor import _normalize_ticker
        self.assertEqual(_normalize_ticker(""), "")

    def test_lowercase_normalized(self):
        from pipeline.trade_advisor import _normalize_ticker
        # ticker_mapping.tv_to_yfinance 已经 strip().upper()，大小写无关
        self.assertEqual(_normalize_ticker("btcusd"), "BTC-USD")
        self.assertEqual(_normalize_ticker("spx"), "^GSPC")


class SizeFromConfidenceTest(unittest.TestCase):
    """Confidence 加权仓位计算。"""

    def test_full_confidence(self):
        from pipeline.trade_advisor import _size_from_confidence
        self.assertEqual(_size_from_confidence(1.0, 100), 100.0)

    def test_half_confidence(self):
        from pipeline.trade_advisor import _size_from_confidence
        self.assertEqual(_size_from_confidence(0.5, 100), 50.0)

    def test_zero_confidence_returns_zero(self):
        from pipeline.trade_advisor import _size_from_confidence
        self.assertEqual(_size_from_confidence(0.0, 100), 0.0)

    def test_below_floor_returns_zero(self):
        """floor 默认 20，conf=0.1 → 10 < 20 → 返回 0。"""
        from pipeline.trade_advisor import _size_from_confidence
        self.assertEqual(_size_from_confidence(0.1, 100), 0.0)

    def test_above_floor_keeps(self):
        from pipeline.trade_advisor import _size_from_confidence
        # conf=0.3 → 30 > 20 floor → 返回 30
        self.assertEqual(_size_from_confidence(0.3, 100), 30.0)

    def test_custom_floor(self):
        from pipeline.trade_advisor import _size_from_confidence
        # conf=0.8 → raw=80 > min_qty=60 → returns 80 (kept, not floored up)
        self.assertEqual(_size_from_confidence(0.8, 100, min_qty=60), 80.0)
        # conf=0.5 → raw=50 < min_qty=60 → returns 0 (below floor)
        self.assertEqual(_size_from_confidence(0.5, 100, min_qty=60), 0.0)

    def test_clamped_to_max(self):
        from pipeline.trade_advisor import _size_from_confidence
        # conf > 1 → clamp 到 1.0
        self.assertEqual(_size_from_confidence(1.5, 100), 100.0)
        # conf < 0 → clamp 到 0
        self.assertEqual(_size_from_confidence(-0.5, 100), 0.0)

    def test_invalid_confidence_handled(self):
        from pipeline.trade_advisor import _size_from_confidence
        self.assertEqual(_size_from_confidence("invalid", 100), 50.0)  # fallback to 0.5


class BuildTickerUniverseTest(unittest.TestCase):
    """Universe 构造：静态 + insights 提到的 + 当前持仓 + 历史成交过的。"""

    def test_static_universe_nonempty(self):
        """即使无 insights/positions，静态 known_tv_tickers 也要覆盖。"""
        from pipeline.trade_advisor import _build_ticker_universe
        import asyncio
        u = asyncio.run(_build_ticker_universe({}, [], []))
        self.assertGreater(len(u), 10, "静态 ticker pool 应至少 10 个")

    def test_yfinance_normalization(self):
        """universe 里所有 ticker 都应是 yfinance 风格（不包含 BTCUSD 这种 TV 风格）。"""
        from pipeline.trade_advisor import _build_ticker_universe
        import asyncio
        u = asyncio.run(_build_ticker_universe({}, [], []))
        for t in u:
            self.assertNotIn("USD", t.replace("-USD", "").replace("USD", ""),  # -USD 是合法的
                            f"{t} 看起来不是 yfinance 风格")
            # BTCUSD/DXY/US10Y 这种 TV 风格不应出现
            self.assertFalse(t in ("BTCUSD", "DXY", "US10Y", "BRN1!", "CL1!"),
                             f"{t} 是 TV 风格，不应在 universe 里")

    def test_includes_open_positions(self):
        from pipeline.trade_advisor import _build_ticker_universe
        import asyncio
        open_pos = [{"ticker": "BTC-USD", "direction": "long",
                     "entry_price": 50000, "entry_date": "2026-08-20",
                     "quantity_usd": 100, "id": 1, "decision_id": 1,
                     "tv_ticker": "BTCUSD", "created_at": 1234567890}]
        u = asyncio.run(_build_ticker_universe({}, open_pos, []))
        self.assertIn("BTC-USD", u)

    def test_includes_history_tickers(self):
        from pipeline.trade_advisor import _build_ticker_universe
        import asyncio
        summaries = [{"ticker": "ETH-USD", "position_id": 1, "realized_pnl": 50}]
        u = asyncio.run(_build_ticker_universe({}, [], summaries))
        self.assertIn("ETH-USD", u)

    def test_includes_insights_symbols(self):
        from pipeline.trade_advisor import _build_ticker_universe
        import asyncio
        insights_ctx = {
            "daily": {
                "summary": "x", "themes": [{"title": "BTC 突破 8 万"}],
                "bullish": [], "bearish": [], "trend": "up", "news_count": 100,
                "symbol_top": '["BTC-USD", "GOLD"]',
            },
        }
        u = asyncio.run(_build_ticker_universe(insights_ctx, [], []))
        # BTC-USD 应被识别（symbol_top 直接给）
        self.assertIn("BTC-USD", u)
        # GOLD 应该被规范化成 GC=F
        self.assertIn("GC=F", u)


class ExtractSymbolsFromInsightsTest(unittest.TestCase):
    """从 4 period insights 提取 ticker 符号。"""

    def test_from_symbol_top_string(self):
        from pipeline.trade_advisor import _extract_symbols_from_insights
        ctx = {"daily": {"symbol_top": '["BTC-USD", "ETH-USD"]'}}
        out = _extract_symbols_from_insights(ctx)
        self.assertIn("BTC-USD", out)
        self.assertIn("ETH-USD", out)

    def test_from_symbol_top_list(self):
        from pipeline.trade_advisor import _extract_symbols_from_insights
        ctx = {"daily": {"symbol_top": [{"symbol": "BTC-USD"}, {"ticker": "ETH-USD"}]}}
        out = _extract_symbols_from_insights(ctx)
        self.assertIn("BTC-USD", out)
        self.assertIn("ETH-USD", out)

    def test_from_theme_keywords(self):
        from pipeline.trade_advisor import _extract_symbols_from_insights
        ctx = {"daily": {"themes": [{"title": "BTC 突破 8 万"}, {"title": "黄金看至 4900"}]}}
        out = _extract_symbols_from_insights(ctx)
        # BTC 关键字 → 包含 "BTC"；"黄金" 不在 keywords 列表里
        self.assertIn("BTC", out)

    def test_empty_insights(self):
        from pipeline.trade_advisor import _extract_symbols_from_insights
        out = _extract_symbols_from_insights({})
        self.assertEqual(out, set())


class DedupDecisionsTest(unittest.TestCase):
    """同 ticker 多 decision 去重 + 反向冲突检测。"""

    def test_single_decision_passthrough(self):
        from pipeline.trade_advisor import _dedup_decisions
        ds = [{"ticker": "BTC-USD", "direction": "long", "confidence": 0.7}]
        out = _dedup_decisions(ds)
        self.assertEqual(out, ds)

    def test_same_direction_keeps_highest_confidence(self):
        from pipeline.trade_advisor import _dedup_decisions
        ds = [
            {"ticker": "BTC-USD", "direction": "long", "confidence": 0.7, "reasoning": "A"},
            {"ticker": "BTC-USD", "direction": "long", "confidence": 0.9, "reasoning": "B"},
        ]
        out = _dedup_decisions(ds)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["reasoning"], "B")
        self.assertEqual(out[0]["confidence"], 0.9)

    def test_opposite_direction_marks_conflict(self):
        from pipeline.trade_advisor import _dedup_decisions
        ds = [
            {"ticker": "ETH-USD", "direction": "long", "confidence": 0.5, "reasoning": "long"},
            {"ticker": "ETH-USD", "direction": "short", "confidence": 0.7, "reasoning": "short"},
        ]
        out = _dedup_decisions(ds)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["direction"], "short")  # 高 conf 胜
        self.assertIn("反向冲突", out[0]["reasoning"])   # 标记 conflict

    def test_different_tickers_independent(self):
        from pipeline.trade_advisor import _dedup_decisions
        ds = [
            {"ticker": "BTC-USD", "direction": "long", "confidence": 0.7},
            {"ticker": "ETH-USD", "direction": "long", "confidence": 0.7},
        ]
        out = _dedup_decisions(ds)
        self.assertEqual(len(out), 2)


class EvaluateTickerOpenTest(unittest.TestCase):
    """Per-ticker AI 调用 + post-processing。"""

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_low_confidence_becomes_skip(self):
        """AI 返回 confidence=0.3 (< MIN_CONFIDENCE=0.5) → action 自动转 skip。"""
        from pipeline import trade_advisor
        # mock AI 返回低 conf
        trade_advisor._minimax_request = AsyncMock(return_value=json.dumps({
            "action": "open",
            "ticker": "BTC-USD",
            "tv_ticker": "BTCUSD",
            "direction": "long",
            "confidence": 0.3,  # < 0.5
            "horizon": "daily",
            "quantity_usd": 100,
            "reasoning": "weak signal",
            "supporting_themes": [],
            "supporting_news_ids": [],
            "risks": [],
        }))
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_ticker_open(
            ticker="BTC-USD",
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            open_positions=[],
            summaries_all=[],
            strategy=None,
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 0, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
            universe_size=5,
        ))
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "skip")
        self.assertIn("confidence", result["skip_reason"].lower())

    def test_quantity_is_confidence_weighted(self):
        """AI 返回 conf=0.8 → quantity 应是 80% × max_pos=80。"""
        from pipeline import trade_advisor
        trade_advisor._minimax_request = AsyncMock(return_value=json.dumps({
            "action": "open",
            "ticker": "BTC-USD",
            "direction": "long",
            "confidence": 0.8,
            "horizon": "daily",
            "reasoning": "strong",
            "supporting_themes": [],
            "supporting_news_ids": [],
            "risks": [],
        }))
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_ticker_open(
            ticker="BTC-USD",
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            open_positions=[],
            summaries_all=[],
            strategy=None,
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 0, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
            universe_size=5,
        ))
        self.assertEqual(result["action"], "open")
        self.assertEqual(result["quantity_usd"], 80.0)  # 0.8 × 100

    def test_wrong_ticker_returns_rejected(self):
        """AI 返回了不同的 ticker（如 BTC-USD prompt 但 AI 答 ETH-USD）→ reject。"""
        from pipeline import trade_advisor
        trade_advisor._minimax_request = AsyncMock(return_value=json.dumps({
            "action": "open",
            "ticker": "ETH-USD",  # 错的：prompt 给的是 BTC-USD
            "direction": "long",
            "confidence": 0.8,
            "horizon": "daily",
            "reasoning": "x",
            "supporting_themes": [],
            "supporting_news_ids": [],
            "risks": [],
        }))
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_ticker_open(
            ticker="BTC-USD",
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            open_positions=[],
            summaries_all=[],
            strategy=None,
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 0, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
            universe_size=5,
        ))
        self.assertEqual(result["action"], "skip")
        self.assertIn("wrong ticker", result["skip_reason"].lower())

    def test_tv_style_ticker_normalized_to_skip(self):
        """AI 返回 TV 风格 ticker (BTCUSD) → 规范化后不等于 prompt ticker → reject。"""
        from pipeline import trade_advisor
        trade_advisor._minimax_request = AsyncMock(return_value=json.dumps({
            "action": "open",
            "ticker": "BTCUSD",  # TV 风格
            "direction": "long",
            "confidence": 0.8,
            "horizon": "daily",
            "reasoning": "x",
            "supporting_themes": [],
            "supporting_news_ids": [],
            "risks": [],
        }))
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_ticker_open(
            ticker="BTC-USD",  # 期望 yfinance 风格
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            open_positions=[],
            summaries_all=[],
            strategy=None,
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 0, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
            universe_size=5,
        ))
        # BTCUSD → 规范化成 BTC-USD → 等于 prompt ticker → OK（不 skip）
        self.assertEqual(result["action"], "open")
        self.assertEqual(result["ticker"], "BTC-USD")

    def test_invalid_ai_action_becomes_skip(self):
        from pipeline import trade_advisor
        trade_advisor._minimax_request = AsyncMock(return_value=json.dumps({
            "action": "hold",  # open prompt 不能返回 hold
            "ticker": "BTC-USD",
            "direction": "long",
            "confidence": 0.7,
            "reasoning": "x",
        }))
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_ticker_open(
            ticker="BTC-USD",
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            open_positions=[],
            summaries_all=[],
            strategy=None,
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 0, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
            universe_size=5,
        ))
        self.assertEqual(result["action"], "skip")

    def test_ai_call_failure_returns_error(self):
        from pipeline import trade_advisor
        trade_advisor._minimax_request = AsyncMock(side_effect=Exception("network down"))
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_ticker_open(
            ticker="BTC-USD",
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            open_positions=[],
            summaries_all=[],
            strategy=None,
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 0, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
            universe_size=5,
        ))
        self.assertFalse(result["ok"])
        self.assertIn("ai_call_failed", result["error"])

    def test_malformed_json_returns_error(self):
        from pipeline import trade_advisor
        trade_advisor._minimax_request = AsyncMock(return_value="not valid json")
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_ticker_open(
            ticker="BTC-USD",
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            open_positions=[],
            summaries_all=[],
            strategy=None,
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 0, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
            universe_size=5,
        ))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "json_parse_failed")


class EvaluatePositionHoldTest(unittest.TestCase):
    """Per-position AI 调用。"""

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_hold_action_normalized(self):
        from pipeline import trade_advisor
        trade_advisor._minimax_request = AsyncMock(return_value=json.dumps({
            "position_id": 42,
            "action": "hold",
            "confidence": 0.8,
            "reasoning": "trend intact",
        }))
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_position_hold(
            position={"id": 42, "ticker": "BTC-USD", "direction": "long",
                      "entry_price": 50000, "entry_date": "2026-08-20",
                      "quantity_usd": 100},
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 1, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
        ))
        self.assertTrue(result["ok"])
        self.assertEqual(result["action"], "hold")
        self.assertEqual(result["position_id"], 42)
        self.assertEqual(result["ticker"], "BTC-USD")

    def test_close_action_accepted(self):
        from pipeline import trade_advisor
        trade_advisor._minimax_request = AsyncMock(return_value=json.dumps({
            "position_id": 42,
            "action": "close",
            "confidence": 0.9,
            "reasoning": "trend reversal",
        }))
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_position_hold(
            position={"id": 42, "ticker": "BTC-USD", "direction": "long",
                      "entry_price": 50000, "entry_date": "2026-08-20",
                      "quantity_usd": 100},
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 1, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
        ))
        self.assertEqual(result["action"], "close")

    def test_trim_action_normalized_to_hold(self):
        """正常持仓调整只允许 Advisor 输出 hold 或 close。"""
        from pipeline import trade_advisor
        trade_advisor._minimax_request = AsyncMock(return_value=json.dumps({
            "position_id": 42,
            "action": "trim",
            "confidence": 0.75,
            "reasoning": "reduce half",
        }))
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_position_hold(
            position={"id": 42, "ticker": "BTC-USD", "direction": "long",
                      "entry_price": 50000, "entry_date": "2026-08-20",
                      "quantity_usd": 100},
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 1, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
        ))
        self.assertEqual(result["action"], "hold")

    def test_unknown_action_normalized_to_hold(self):
        from pipeline import trade_advisor
        trade_advisor._minimax_request = AsyncMock(return_value=json.dumps({
            "position_id": 42,
            "action": "explode",  # 非法 action
            "confidence": 0.5,
        }))
        import asyncio
        result = asyncio.run(trade_advisor._evaluate_position_hold(
            position={"id": 42, "ticker": "BTC-USD", "direction": "long",
                      "entry_price": 50000, "entry_date": "2026-08-20",
                      "quantity_usd": 100},
            insights_ctx={"daily": {"summary": "x", "themes": [], "bullish": [],
                                     "bearish": [], "trend": "up", "news_count": 1}},
            risk_status={"ai_paused": False, "max_position_usd": 100,
                         "current_open_positions": 1, "today_realized_pnl": 0,
                         "max_daily_loss": -300, "max_ticker_usd": 500},
        ))
        self.assertEqual(result["action"], "hold")  # fallback


class BuildPerTickerContextTest(unittest.TestCase):
    """_format_4_periods_for_ticker 应该 ticker-specific 过滤主题。"""

    def test_filters_themes_by_ticker_keyword(self):
        from pipeline.trade_advisor import _format_4_periods_for_ticker
        insights = {
            "daily": {
                "summary": "global summary", "news_count": 100, "trend": "up",
                "themes": [
                    {"title": "BTC 突破 8 万", "detail": "x"},
                    {"title": "ETH 大跟出货", "detail": "y"},
                ],
                "bullish": [{"sector": "BTC ETF", "confidence": 0.8}],
                "bearish": [{"sector": "DXY 走弱", "confidence": 0.7}],
            },
        }
        # BTC-USD prompt：应只显示 BTC 相关主题
        out = _format_4_periods_for_ticker("BTC-USD", insights)
        self.assertIn("BTC 突破 8 万", out)
        self.assertNotIn("ETH", out)  # ETH 不在 BTC 视图里
        self.assertIn("BTC ETF", out)  # bullish 包含 BTC
        self.assertNotIn("DXY", out)  # bearish DXY 不相关

    def test_no_ticker_specific_themes_falls_back_to_summary(self):
        from pipeline.trade_advisor import _format_4_periods_for_ticker
        insights = {
            "daily": {
                "summary": "宏观震荡，全球分化",
                "themes": [{"title": "美联储 9 月按兵不动"}],
                "bullish": [], "bearish": [],
                "trend": "mixed", "news_count": 100,
            },
        }
        out = _format_4_periods_for_ticker("BTC-USD", insights)
        self.assertIn("宏观震荡", out)  # fallback 到全 summary


if __name__ == "__main__":
    unittest.main()
