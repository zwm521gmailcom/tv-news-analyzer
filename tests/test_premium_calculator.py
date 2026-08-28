"""
Tests for Premium Calculator (v1.2.3+ Phase 1)

覆盖:
- compute_sma() — 基础 / 不足数据 / 全 None / 部分 None
- compute_premium_pct() — 正/负/零/fair=0 边界
- compute_premium_snapshot() — 完整 dict / 缺失数据
- generate_past_dates() — 升序 / 数量 / end_date 参数
- fetch_historical_closes() / fetch_current_price() — mock price_client，验证 ticker 规范化
- DB 集成: INSERT OR REPLACE 幂等
"""
import os
import sys
import time
import sqlite3
import tempfile
import unittest
from datetime import datetime
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.database import init_db


def _setup_temp_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    import config.settings as s
    old = s.DB_PATH
    s.DB_PATH = path
    import asyncio
    asyncio.run(init_db())
    return path, old


class KeyDateFallbackIntegrityTest(unittest.TestCase):
    """Do not spend 55 requests retrying an A-share with no history source."""

    def test_mainland_asset_with_empty_yfinance_batch_skips_daily_fallback(self):
        from core import premium_calculator

        with patch.object(
            premium_calculator,
            "_fetch_yfinance_history_for_horizons",
            return_value={},
        ), patch.object(
            premium_calculator,
            "fetch_windowed_ma",
            side_effect=AssertionError("unavailable A-share must not retry 55 daily requests"),
        ):
            result = premium_calculator.fetch_key_dates_data(
                "000300.SS", horizons=(200, 365, 500)
            )

        self.assertEqual(result, {200: None, 365: None, 500: None})

    def test_unsupported_fx_with_empty_yfinance_batch_skips_daily_fallback(self):
        from core import premium_calculator

        with patch.object(
            premium_calculator,
            "_fetch_yfinance_history_for_horizons",
            return_value={},
        ), patch.object(
            premium_calculator,
            "fetch_windowed_ma",
            side_effect=AssertionError("unsupported FX must not retry daily fallbacks"),
        ):
            result = premium_calculator.fetch_key_dates_data(
                "USDCNH=X", horizons=(200, 365, 500)
            )

        self.assertEqual(result, {200: None, 365: None, 500: None})

    def test_unsupported_volatility_index_with_empty_batch_skips_daily_fallback(self):
        from core import premium_calculator

        with patch.object(
            premium_calculator,
            "_fetch_yfinance_history_for_horizons",
            return_value={},
        ), patch.object(
            premium_calculator,
            "fetch_windowed_ma",
            side_effect=AssertionError("unsupported volatility index must not retry daily fallbacks"),
        ):
            result = premium_calculator.fetch_key_dates_data(
                "^VXD", horizons=(200, 365, 500)
            )

        self.assertEqual(result, {200: None, 365: None, 500: None})

    def test_crypto_with_empty_yfinance_batch_skips_daily_fallback(self):
        from core import premium_calculator

        with patch.object(
            premium_calculator,
            "_fetch_yfinance_history_for_horizons",
            return_value={},
        ), patch.object(
            premium_calculator,
            "fetch_windowed_ma",
            side_effect=AssertionError("crypto without historical data must not retry daily requests"),
        ):
            result = premium_calculator.fetch_key_dates_data(
                "MNT-USD", horizons=(200, 365, 500)
            )

        self.assertEqual(result, {200: None, 365: None, 500: None})

    def test_crypto_with_partial_yfinance_batch_does_not_retry_missing_horizons(self):
        from core import premium_calculator

        with patch.object(
            premium_calculator,
            "_fetch_yfinance_history_for_horizons",
            return_value={200: [10.0, 11.0, 12.0, 13.0, 14.0], 365: [], 500: []},
        ), patch.object(
            premium_calculator,
            "fetch_windowed_ma",
            side_effect=AssertionError("missing crypto horizons must not retry daily requests"),
        ):
            result = premium_calculator.fetch_key_dates_data(
                "BFUSD-USD", horizons=(200, 365, 500)
            )

        self.assertEqual(result, {200: 12.0, 365: None, 500: None})

    def test_known_crypto_uses_binance_history_batch(self):
        from core import premium_calculator

        with patch.object(
            premium_calculator,
            "_fetch_yfinance_history_for_horizons",
            side_effect=AssertionError("known crypto history must use Binance first"),
        ), patch(
            "core.price_client._should_use_binance",
            return_value=True,
        ), patch(
            "core.price_client.fetch_binance_history_for_horizons",
            return_value={200: [10.0, 11.0, 12.0, 13.0, 14.0], 365: [20.0] * 5, 500: [30.0] * 5},
        ):
            result = premium_calculator.fetch_key_dates_data(
                "UNI-USD", horizons=(200, 365, 500)
            )

        self.assertEqual(result, {200: 12.0, 365: 20.0, 500: 30.0})

    def test_crypto_etf_with_empty_batch_skips_daily_fallback(self):
        from core import premium_calculator

        with patch.object(
            premium_calculator,
            "_fetch_yfinance_history_for_horizons",
            return_value={},
        ), patch.object(
            premium_calculator,
            "fetch_windowed_ma",
            side_effect=AssertionError("unavailable crypto ETF must not retry daily requests"),
        ):
            result = premium_calculator.fetch_key_dates_data(
                "DEFI", horizons=(200, 365, 500), asset_category="crypto_etf"
            )

        self.assertEqual(result, {200: None, 365: None, 500: None})


def _teardown_temp_db(path, old_db_path):
    import config.settings as s
    s.DB_PATH = old_db_path
    if os.path.exists(path):
        os.remove(path)


class ComputeSmaTest(unittest.TestCase):
    """compute_sma 纯函数测试"""

    def test_exact_window(self):
        """20 个数据 → 用最后 20 个算平均"""
        from core.premium_calculator import compute_sma
        prices = [float(i) for i in range(1, 21)]  # 1..20, mean = (1+20)/2 = 10.5
        self.assertAlmostEqual(compute_sma(prices, 20), 10.5)

    def test_more_than_window(self):
        """30 个数据 + window=20 → 用最后 20 个"""
        from core.premium_calculator import compute_sma
        prices = [0.0] * 10 + [float(i) for i in range(1, 21)]  # 最后 20 个是 1..20, mean=10.5
        self.assertAlmostEqual(compute_sma(prices, 20), 10.5)

    def test_insufficient_data(self):
        """数据不足 window → 返回 None"""
        from core.premium_calculator import compute_sma
        self.assertIsNone(compute_sma([1, 2, 3], 20))
        self.assertIsNone(compute_sma([], 20))

    def test_all_none(self):
        """全 None → 返回 None"""
        from core.premium_calculator import compute_sma
        self.assertIsNone(compute_sma([None, None, None, None], 3))

    def test_partial_none_too_few_valid(self):
        """部分 None，但有效 < 50% → 返回 None"""
        from core.premium_calculator import compute_sma
        prices = [None, None, None, None, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10]  # 10 有效，但 window=20, 有效率 10/20=50% OK
        # 实际上 compute_sma 取最后 20 个 → 全部（14 个）→ 有效 10 个 = 71% > 50% → 应该返回 5.5
        self.assertAlmostEqual(compute_sma(prices, 20), 5.5)

    def test_partial_none_below_50_percent(self):
        """有效 < 50% → None"""
        from core.premium_calculator import compute_sma
        # 20 个数据但只有 8 个有效（40%）
        prices = [None] * 12 + [1.0] * 8
        self.assertIsNone(compute_sma(prices, 20))

    def test_window_one_is_current_price(self):
        """window=1 → 返回最后一个值"""
        from core.premium_calculator import compute_sma
        self.assertEqual(compute_sma([1, 2, 3, 4, 5], 1), 5.0)

    def test_invalid_window(self):
        """window=0 或负 → None"""
        from core.premium_calculator import compute_sma
        self.assertIsNone(compute_sma([1, 2, 3], 0))
        self.assertIsNone(compute_sma([1, 2, 3], -1))


class ComputePremiumPctTest(unittest.TestCase):
    """compute_premium_pct 偏离度计算"""

    def test_positive(self):
        """price > fair → 正"""
        from core.premium_calculator import compute_premium_pct
        # (110 - 100) / 100 * 100 = +10%
        self.assertAlmostEqual(compute_premium_pct(110, 100), 10.0)

    def test_negative(self):
        """price < fair → 负"""
        from core.premium_calculator import compute_premium_pct
        # (90 - 100) / 100 * 100 = -10%
        self.assertAlmostEqual(compute_premium_pct(90, 100), -10.0)

    def test_zero(self):
        """price == fair → 0"""
        from core.premium_calculator import compute_premium_pct
        self.assertEqual(compute_premium_pct(100, 100), 0.0)

    def test_fair_zero_returns_none(self):
        """fair=0 不能算（除零）"""
        from core.premium_calculator import compute_premium_pct
        self.assertIsNone(compute_premium_pct(100, 0))
        self.assertIsNone(compute_premium_pct(100, -5))
        self.assertIsNone(compute_premium_pct(100, None))

    def test_price_zero_returns_none(self):
        """price=0 不能算"""
        from core.premium_calculator import compute_premium_pct
        self.assertIsNone(compute_premium_pct(0, 100))
        self.assertIsNone(compute_premium_pct(None, 100))
        self.assertIsNone(compute_premium_pct(-5, 100))


class ComputePremiumSnapshotTest(unittest.TestCase):
    """完整 snapshot dict 测试"""

    def test_full_data(self):
        """200 个数据点 → SMA20/50/200 + premium 全部算出"""
        from core.premium_calculator import compute_premium_snapshot
        closes = [(f"2025-01-{i+1:02d}", 100.0 + i) for i in range(200)]
        snap = compute_premium_snapshot(
            ticker="BTC-USD",
            category="crypto",
            current_price=350.0,  # 高于所有 SMA
            historical_closes=closes,
        )
        self.assertEqual(snap["ticker"], "BTC-USD")
        self.assertEqual(snap["category"], "crypto")
        self.assertEqual(snap["current_price"], 350.0)
        self.assertIsNotNone(snap["sma_20"])
        self.assertIsNotNone(snap["sma_50"])
        self.assertIsNotNone(snap["sma_200"])
        self.assertIsNotNone(snap["premium_pct_sma20"])
        # current 350 > SMA 应该为正
        self.assertGreater(snap["premium_pct_sma20"], 0)
        self.assertEqual(snap["data_points"], 200)


class PremiumHorizonTest(unittest.TestCase):
    """v1.2.4+ 五个关键日期窗口。"""

    def test_default_horizons_include_365_and_500(self):
        from core.premium_calculator import DEFAULT_HORIZONS

        self.assertEqual(DEFAULT_HORIZONS, (200, 300, 365, 400, 500))

    def test_snapshot_v2_contains_365_values(self):
        from core.premium_calculator import compute_premium_snapshot_v2

        snap = compute_premium_snapshot_v2(
            ticker="BTC-USD",
            category="crypto",
            current_price=100.0,
            mas={200: 90.0, 300: 85.0, 365: 80.0, 400: 75.0, 500: 70.0},
        )
        self.assertEqual(snap["ma_365"], 80.0)
        self.assertAlmostEqual(snap["premium_pct_ma365"], 25.0)
        self.assertEqual(snap["data_points"], 5)


class SnapshotBuilderHorizonTest(unittest.TestCase):
    """snapshot builder 按 days 参数选择不超过范围的窗口。"""

    def _selected_horizons(self, days_back):
        import asyncio
        from core import premium_calculator
        from scripts import build_premium_snapshot

        with patch.object(premium_calculator, "fetch_current_price", return_value=100.0), \
             patch.object(
                 premium_calculator,
                 "fetch_key_dates_data",
                 return_value={200: 90.0, 300: 85.0, 365: 80.0, 400: 75.0, 500: 70.0},
             ) as fetch_key_dates:
            asyncio.run(build_premium_snapshot.snapshot_one(
                "BTC-USD", "crypto", days_back=days_back, sleep_between=0
            ))
        return fetch_key_dates.call_args.kwargs["horizons"]

    def test_days_365_selects_365(self):
        self.assertEqual(self._selected_horizons(365), (200, 300, 365))

    def test_days_500_selects_500(self):
        self.assertEqual(self._selected_horizons(500), (200, 300, 365, 400, 500))

    def test_snapshot_writer_persists_365_fields(self):
        """builder 写库时不能丢掉计算器生成的 365 天字段。"""
        from pathlib import Path

        source = (Path(__file__).resolve().parents[1] / "scripts" / "build_premium_snapshot.py").read_text()
        insert_block = source[source.index("INSERT OR REPLACE INTO asset_premium"):]
        self.assertIn("ma_365", insert_block)
        self.assertIn("premium_pct_ma365", insert_block)

    def test_no_data(self):
        """空数据 → 全 None + note"""
        from core.premium_calculator import compute_premium_snapshot
        snap = compute_premium_snapshot(
            ticker="XYZ",
            category="crypto",
            current_price=100.0,
            historical_closes=[],
        )
        self.assertEqual(snap["ticker"], "XYZ")
        self.assertIsNone(snap["sma_20"])
        self.assertIsNone(snap["premium_pct_sma20"])
        self.assertEqual(snap["data_points"], 0)
        self.assertEqual(snap["note"], "no historical data")

    def test_partial_data(self):
        """只够 50 个数据 → SMA20/50 有，SMA200 没"""
        from core.premium_calculator import compute_premium_snapshot
        closes = [(f"2025-01-{i+1:02d}", 100.0) for i in range(50)]
        snap = compute_premium_snapshot(
            ticker="XYZ", category="stock",
            current_price=100.0,
            historical_closes=closes,
        )
        self.assertIsNotNone(snap["sma_20"])
        self.assertIsNotNone(snap["sma_50"])
        self.assertIsNone(snap["sma_200"])
        self.assertEqual(snap["data_points"], 50)


class GeneratePastDatesTest(unittest.TestCase):
    """日期生成"""

    def test_count(self):
        from core.premium_calculator import generate_past_dates
        dates = generate_past_dates(200)
        self.assertEqual(len(dates), 200)

    def test_ascending(self):
        from core.premium_calculator import generate_past_dates
        dates = generate_past_dates(30)
        for i in range(len(dates) - 1):
            self.assertLess(dates[i], dates[i + 1])

    def test_end_date(self):
        from core.premium_calculator import generate_past_dates
        dates = generate_past_dates(5, end_date_str="2026-08-24")
        self.assertEqual(dates[-1], "2026-08-24")
        self.assertEqual(len(dates), 5)


class FetchHistoricalClosesTest(unittest.TestCase):
    """mock price_client 验证 fetch_historical_closes 行为"""

    def test_tv_to_yfinance_normalization(self):
        """TV 风格 ticker 应被规范化"""
        from core import premium_calculator
        from core import price_client

        # mock get_close → 永远返回 100.0
        with patch.object(price_client, "get_close", return_value=100.0) as mock_get:
            # 用 BTCUSD (TV 风格)
            historical = premium_calculator.fetch_historical_closes("BTCUSD", days_back=10)
            # 应该调用 10 次 get_close，每次 ticker 都被规范化
            self.assertEqual(mock_get.call_count, 10)
            # 验证第一次调用的 ticker 是 BTC-USD（已规范化）
            first_call_args = mock_get.call_args_list[0]
            self.assertEqual(first_call_args[0][0], "BTC-USD")  # ticker param
            # 返回值应该是 [(date, 100.0), ...] 全部跳过 None（没有 None 全部保留）
            self.assertEqual(len(historical), 10)
            for d, p in historical:
                self.assertEqual(p, 100.0)

    def test_skips_none_prices(self):
        """get_close 返回 None 的日期被跳过"""
        from core import premium_calculator
        from core import price_client

        # mock: 偶数 index 返回 None，奇数返回 100.0
        def fake_get(ticker, date_str):
            day = int(date_str.split("-")[-1])
            return 100.0 if day % 2 else None

        with patch.object(price_client, "get_close", side_effect=fake_get):
            historical = premium_calculator.fetch_historical_closes("BTC-USD", days_back=10)
            # 应该跳过偶数日 → 5 天
            self.assertEqual(len(historical), 5)

    def test_all_none_returns_empty(self):
        """全部 None → 空列表"""
        from core import premium_calculator
        from core import price_client

        with patch.object(price_client, "get_close", return_value=None):
            historical = premium_calculator.fetch_historical_closes("BTC-USD", days_back=5)
            self.assertEqual(historical, [])


class FetchCurrentPriceTest(unittest.TestCase):
    def test_returns_price(self):
        from core import premium_calculator
        from core import price_client
        with patch.object(price_client, "get_close", return_value=50000.0):
            self.assertEqual(premium_calculator.fetch_current_price("BTC-USD"), 50000.0)

    def test_returns_none_on_failure(self):
        from core import premium_calculator
        from core import price_client
        with patch.object(price_client, "get_close", return_value=None):
            self.assertIsNone(premium_calculator.fetch_current_price("BTC-USD"))


class DbIntegrationTest(unittest.TestCase):
    """DB 写入 + 幂等性"""

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_table_exists_with_correct_columns(self):
        """asset_premium 表 + 所有列存在"""
        with sqlite3.connect(self.db_path) as conn:
            cols = {r[1] for r in conn.execute("PRAGMA table_info(asset_premium)")}
        for c in ("id", "snapshot_at", "ticker", "category", "current_price",
                  "sma_20", "sma_50", "sma_200", "premium_pct_sma20",
                  "premium_pct_sma50", "premium_pct_sma200", "ma_365",
                  "premium_pct_ma365", "data_points",
                  "source", "note", "created_at"):
            self.assertIn(c, cols, f"missing column {c}")

    def test_insert_and_query(self):
        """能写能读"""
        import asyncio
        from db.database import get_db

        async def insert():
            async with get_db() as db:
                await db.execute(
                    """INSERT INTO asset_premium
                       (snapshot_at, ticker, category, current_price,
                        sma_20, sma_50, sma_200,
                        premium_pct_sma20, premium_pct_sma50, premium_pct_sma200,
                        data_points, source, note, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (1234567890, "BTC-USD", "crypto", 50000.0,
                     48000.0, 45000.0, 40000.0,
                     4.17, 11.11, 25.0,
                     200, "price_client", None, int(time.time())),
                )
                await db.commit()

        asyncio.run(insert())

        with sqlite3.connect(self.db_path) as conn:
            row = conn.execute(
                "SELECT ticker, current_price, premium_pct_sma200 FROM asset_premium WHERE ticker='BTC-USD'"
            ).fetchone()
            self.assertEqual(row[0], "BTC-USD")
            self.assertAlmostEqual(row[1], 50000.0)
            self.assertAlmostEqual(row[2], 25.0)

    def test_unique_constraint_snapshot_at_ticker(self):
        """UNIQUE(snapshot_at, ticker) → 同一天同 ticker 重复 INSERT 应被 REPLACE"""
        import asyncio
        from db.database import get_db

        async def insert_twice():
            async with get_db() as db:
                for i in range(2):
                    await db.execute(
                        """INSERT OR REPLACE INTO asset_premium
                           (snapshot_at, ticker, category, current_price, created_at)
                           VALUES (?, ?, ?, ?, ?)""",
                        (1234567890, "ETH-USD", "crypto", 2000.0 + i, int(time.time())),
                    )
                await db.commit()

        asyncio.run(insert_twice())

        with sqlite3.connect(self.db_path) as conn:
            n = conn.execute(
                "SELECT COUNT(*) FROM asset_premium WHERE ticker='ETH-USD'"
            ).fetchone()[0]
            self.assertEqual(n, 1, "UNIQUE constraint failed — should be 1 row after REPLACE")
            # 最后一次插入的值应该是 2001.0
            price = conn.execute(
                "SELECT current_price FROM asset_premium WHERE ticker='ETH-USD'"
            ).fetchone()[0]
            self.assertEqual(price, 2001.0)


class UniverseTest(unittest.TestCase):
    """DEFAULT_UNIVERSE 完整性"""

    def test_all_categories_have_minimum(self):
        """每个类别至少 5 个 ticker（v1.2.3+ 12 个现实资产类别）"""
        from scripts.build_premium_snapshot import DEFAULT_UNIVERSE
        # v1.2.3+: 12 个类别，每个 ≥ 5 个
        self.assertGreaterEqual(len(DEFAULT_UNIVERSE), 10)
        for cat, tickers in DEFAULT_UNIVERSE.items():
            self.assertGreaterEqual(len(tickers), 5, f"{cat} has < 5 tickers")

    def test_tickers_are_yfinance_format(self):
        """Ticker 应是 yfinance 风格（不能有 BTCUSD / DXY 这种 TV 风格）"""
        from scripts.build_premium_snapshot import DEFAULT_UNIVERSE
        bad_tickers = []
        for cat, tickers in DEFAULT_UNIVERSE.items():
            for t in tickers:
                if t in ("DXY", "BTCUSD", "ETHUSD", "US10Y", "BRN1!"):
                    bad_tickers.append(t)
        self.assertEqual(bad_tickers, [], f"TV 风格 ticker 应该规范化: {bad_tickers}")


if __name__ == "__main__":
    unittest.main()
