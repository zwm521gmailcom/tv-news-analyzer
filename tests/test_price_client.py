"""
Unit tests for ``core.price_client``.

These tests DO NOT touch the network. They cover:
  - Ticker → Binance symbol mapping (`_binance_ticker`)
  - Source routing decision (`_should_use_binance`)
  - Source-scoped cache key format (`_key`)
  - Cache clearing (`clear_cache`)
  - Public `get_close` graceful-failure paths (None ticker / invalid ticker)
"""
from __future__ import annotations

import os
import sys
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

# Make `core` importable when running this file directly.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class BinanceTickerMappingTest(unittest.TestCase):
    """_binance_ticker: yfinance-style → Binance USDT pair."""

    def test_btc_usd(self):
        from core.price_client import _binance_ticker
        self.assertEqual(_binance_ticker("BTC-USD"), "BTCUSDT")

    def test_eth_usd(self):
        from core.price_client import _binance_ticker
        self.assertEqual(_binance_ticker("ETH-USD"), "ETHUSDT")

    def test_sol_usd(self):
        from core.price_client import _binance_ticker
        self.assertEqual(_binance_ticker("SOL-USD"), "SOLUSDT")

    def test_doge_usd(self):
        from core.price_client import _binance_ticker
        self.assertEqual(_binance_ticker("DOGE-USD"), "DOGEUSDT")

    def test_link_usd(self):
        from core.price_client import _binance_ticker
        self.assertEqual(_binance_ticker("LINK-USD"), "LINKUSDT")

    def test_lowercase_input_uppercased(self):
        from core.price_client import _binance_ticker
        self.assertEqual(_binance_ticker("btc-usd"), "BTCUSDT")

    def test_unknown_base_returns_none(self):
        from core.price_client import _binance_ticker
        # Not in our supported Binance set
        self.assertIsNone(_binance_ticker("FOOBAR-USD"))

    def test_non_usd_returns_none(self):
        from core.price_client import _binance_ticker
        self.assertIsNone(_binance_ticker("AAPL"))
        self.assertIsNone(_binance_ticker("^GSPC"))
        self.assertIsNone(_binance_ticker("GC=F"))

    def test_empty_returns_none(self):
        from core.price_client import _binance_ticker
        self.assertIsNone(_binance_ticker(""))
        self.assertIsNone(_binance_ticker(None))


class SourceRoutingTest(unittest.TestCase):
    """_should_use_binance picks Binance for known crypto, else yfinance."""

    def test_crypto_routes_to_binance(self):
        from core.price_client import _should_use_binance
        self.assertTrue(_should_use_binance("BTC-USD"))
        self.assertTrue(_should_use_binance("ETH-USD"))
        self.assertTrue(_should_use_binance("SOL-USD"))

    def test_unknown_crypto_routes_to_yfinance(self):
        """A crypto-like ticker that Binance doesn't support falls back to yfinance."""
        from core.price_client import _should_use_binance
        # FOOBAR-USD ends with -USD but base not in our allowlist
        self.assertFalse(_should_use_binance("FOOBAR-USD"))

    def test_non_crypto_routes_to_yfinance(self):
        from core.price_client import _should_use_binance
        self.assertFalse(_should_use_binance("AAPL"))
        self.assertFalse(_should_use_binance("^GSPC"))
        self.assertFalse(_should_use_binance("GC=F"))
        self.assertFalse(_should_use_binance("EURUSD=X"))


class CacheKeyTest(unittest.TestCase):
    """_key includes source so yfinance / Binance can't collide."""

    def test_yfinance_key(self):
        from core.price_client import _key
        self.assertEqual(_key("AAPL", "2026-08-24", "yfinance"), "v2|yfinance|AAPL|2026-08-24")

    def test_binance_key(self):
        from core.price_client import _key
        self.assertEqual(_key("BTC-USD", "2026-08-24", "binance"), "v2|binance|BTC-USD|2026-08-24")

    def test_same_ticker_different_sources_produce_different_keys(self):
        from core.price_client import _key
        yf = _key("BTC-USD", "2026-08-24", "yfinance")
        bn = _key("BTC-USD", "2026-08-24", "binance")
        self.assertNotEqual(yf, bn)


class ClearCacheTest(unittest.TestCase):
    """clear_cache empties the in-process cache."""

    def test_clear_empties_cache(self):
        from core.price_client import _cache, clear_cache
        _cache["FAKE|TICKET|2026-01-01|yfinance"] = (1.0, time.time())
        _cache["BTC-USD|2026-08-24|binance"] = (60000.0, time.time())
        self.assertGreater(len(_cache), 0)
        clear_cache()
        self.assertEqual(len(_cache), 0)


class GetCloseGracefulFailureTest(unittest.TestCase):
    """get_close returns None (never raises) on invalid inputs."""

    def test_empty_ticker_returns_none(self):
        from core.price_client import get_close
        self.assertIsNone(get_close(""))

    def test_none_ticker_returns_none(self):
        from core.price_client import get_close
        self.assertIsNone(get_close(None))  # type: ignore[arg-type]

    def test_invalid_ticker_returns_none_without_raising(self):
        """A garbage ticker should not raise; it should return None."""
        from core.price_client import get_close
        # Does not raise (the function swallows network / yfinance errors)
        result = get_close("TOTALLY_INVALID_TICKER_XYZ123!!")
        self.assertIsNone(result)


class DateResolveTest(unittest.TestCase):
    """_resolve_date defaults to today (Asia/Shanghai, UTC+8)."""

    def test_explicit_date_passes_through(self):
        from core.price_client import _resolve_date
        self.assertEqual(_resolve_date("2026-08-24"), "2026-08-24")

    def test_none_returns_today_format(self):
        from core.price_client import _resolve_date
        import re
        result = _resolve_date(None)
        self.assertRegex(result, r"^\d{4}-\d{2}-\d{2}$")

    def test_empty_returns_today_format(self):
        from core.price_client import _resolve_date
        import re
        result = _resolve_date("")
        self.assertRegex(result, r"^\d{4}-\d{2}-\d{2}$")


class BinanceFetchFailureTest(unittest.TestCase):
    """_fetch_binance returns None on errors / future dates, never raises."""

    def test_unsupported_base_returns_none(self):
        from core.price_client import _fetch_binance
        # FOOBAR not in allowlist → _binance_ticker returns None → fetch short-circuits
        self.assertIsNone(_fetch_binance("FOOBAR-USD", "2026-08-20"))

    def test_future_date_returns_none(self):
        from core.price_client import _fetch_binance
        self.assertIsNone(_fetch_binance("BTC-USD", "2099-12-31"))

    def test_invalid_date_returns_none(self):
        from core.price_client import _fetch_binance
        self.assertIsNone(_fetch_binance("BTC-USD", "not-a-date"))


class YfinanceHistoricalIntegrityTest(unittest.TestCase):
    """Historical misses must not be replaced with a current quote."""

    def test_old_missing_date_does_not_use_recent_fallback(self):
        from core import price_client

        calls = []

        class EmptyHistory:
            empty = True

        class FakeTicker:
            def history(self, **kwargs):
                calls.append(kwargs)
                if "period" in kwargs:
                    raise AssertionError("recent fallback must not run for an old date")
                return EmptyHistory()

        fake_yfinance = SimpleNamespace(Ticker=lambda ticker: FakeTicker())
        with patch.dict(sys.modules, {"yfinance": fake_yfinance}):
            result = price_client._fetch_yfinance("000300.SS", "2025-04-09")

        self.assertIsNone(result)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["start"], "2025-04-09")

    def test_weekend_date_uses_prior_trading_close_without_current_fallback(self):
        from core import price_client
        import pandas as pd
        from datetime import datetime, timedelta, timezone

        # _fetch_yfinance widens the request window only for a "recent"
        # (<= 7 days) date, so every fixture date must be relative to today;
        # hard-coded dates silently age out and start exercising the
        # historical branch instead.
        today = datetime.now(timezone(timedelta(hours=8))).date()
        requested = today - timedelta(days=2)          # weekend / no bar
        requested_str = requested.strftime("%Y-%m-%d")
        prior = [requested - timedelta(days=2), requested - timedelta(days=1)]

        calls = []

        class FakeTicker:
            def history(self, **kwargs):
                calls.append(kwargs)
                if "period" in kwargs or kwargs.get("start") == requested_str:
                    return SimpleNamespace(empty=True)
                return pd.DataFrame(
                    {"Close": [101.0, 102.0]},
                    index=pd.to_datetime([d.strftime("%Y-%m-%d") for d in prior]),
                )

        fake_yfinance = SimpleNamespace(Ticker=lambda ticker: FakeTicker())
        with patch.dict(sys.modules, {"yfinance": fake_yfinance}):
            result = price_client._fetch_yfinance("000300.SS", requested_str)

        self.assertEqual(result, 102.0)
        self.assertEqual(len(calls), 1)
        self.assertNotIn("period", calls[0])


if __name__ == "__main__":
    unittest.main()
