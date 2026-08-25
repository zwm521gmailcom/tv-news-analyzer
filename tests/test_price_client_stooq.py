"""
Unit tests for the Stooq fallback in ``core.price_client``.

These tests DO NOT touch the network. They cover:
  - ``_STOOQ_TICKER_MAP`` coverage for the indices/futures/FX we actually
    fall back to (DX-Y.NYB / ^TNX / BZ=F / ^GSPC / GC=F).
  - ``_should_use_stooq`` routing decisions (allowlist hit / miss / crypto).
  - ``_fetch_stooq`` graceful failure paths (unmapped ticker, empty CSV, HTTP
    error) — no real network calls.
  - ``_fetch_stooq`` happy path with a mocked ``urlopen`` returning a real
    Stooq-shaped CSV body.
"""
from __future__ import annotations

import csv
import io
import os
import sys
import unittest
from unittest.mock import patch, MagicMock

# Make `core` importable when running this file directly.
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _make_urlopen_mock(body: str):
    """Return a context-manager-friendly mock for urllib.request.urlopen."""
    resp = MagicMock()
    resp.read.return_value = body.encode("utf-8")
    cm = MagicMock()
    cm.__enter__.return_value = resp
    cm.__exit__.return_value = False
    return cm


# ── 1. Ticker mapping ──────────────────────────────────────────────────────
class StooqTickerMapTest(unittest.TestCase):
    """The Stooq allowlist must cover the tickers we know yfinance misses."""

    def _map(self):
        from core.price_client import _STOOQ_TICKER_MAP
        return _STOOQ_TICKER_MAP

    def test_dxy_is_mapped(self):
        # DXY via TradingView → DX-Y.NYB → stooq dx.y.nyb
        self.assertEqual(self._map()["DX-Y.NYB"], "dx.y.nyb")

    def test_us10y_is_mapped(self):
        # US 10Y yield → ^TNX → ^tnx
        self.assertEqual(self._map()["^TNX"], "^tnx")

    def test_brent_is_mapped(self):
        # BRN1! → BZ=F → bz.f
        self.assertEqual(self._map()["BZ=F"], "bz.f")

    def test_sp500_is_mapped(self):
        # ^GSPC → ^spx
        self.assertEqual(self._map()["^GSPC"], "^spx")

    def test_gold_is_mapped(self):
        # GC=F → gc.f
        self.assertEqual(self._map()["GC=F"], "gc.f")

    def test_stooq_ticker_returns_value(self):
        from core.price_client import _stooq_ticker
        self.assertEqual(_stooq_ticker("DX-Y.NYB"), "dx.y.nyb")
        self.assertEqual(_stooq_ticker("^TNX"), "^tnx")
        self.assertEqual(_stooq_ticker("BZ=F"), "bz.f")
        self.assertEqual(_stooq_ticker("^GSPC"), "^spx")
        self.assertEqual(_stooq_ticker("GC=F"), "gc.f")

    def test_stooq_ticker_unknown_returns_none(self):
        from core.price_client import _stooq_ticker
        self.assertIsNone(_stooq_ticker("AAPL"))
        self.assertIsNone(_stooq_ticker(""))
        self.assertIsNone(_stooq_ticker(None))  # type: ignore[arg-type]


# ── 2. Routing decisions ──────────────────────────────────────────────────
class ShouldUseStooqTest(unittest.TestCase):
    """_should_use_stooq picks Stooq for allowlist hits, skips crypto."""

    def test_known_indices_routes_to_stooq(self):
        from core.price_client import _should_use_stooq
        self.assertTrue(_should_use_stooq("DX-Y.NYB"))
        self.assertTrue(_should_use_stooq("^TNX"))
        self.assertTrue(_should_use_stooq("BZ=F"))
        self.assertTrue(_should_use_stooq("^GSPC"))
        self.assertTrue(_should_use_stooq("GC=F"))

    def test_unknown_ticker_returns_false(self):
        from core.price_client import _should_use_stooq
        # AAPL / EURUSD=X etc. are NOT in the Stooq map → False.
        self.assertFalse(_should_use_stooq("AAPL"))
        self.assertFalse(_should_use_stooq("FOOBAR"))

    def test_crypto_never_routes_to_stooq(self):
        """Crypto tickers stay on Binance; we don't double-fetch."""
        from core.price_client import _should_use_stooq
        self.assertFalse(_should_use_stooq("BTC-USD"))
        self.assertFalse(_should_use_stooq("ETH-USD"))


# ── 3. _fetch_stooq graceful failure paths ────────────────────────────────
class FetchStooqGracefulFailureTest(unittest.TestCase):
    """_fetch_stooq returns None (never raises) on bad inputs / errors."""

    def test_unmapped_ticker_returns_none_without_raising(self):
        from core.price_client import _fetch_stooq
        # Ticker not in allowlist → short-circuits to None, no HTTP call.
        result = _fetch_stooq("INVALID", "2026-08-24")
        self.assertIsNone(result)

    def test_empty_ticker_returns_none(self):
        from core.price_client import _fetch_stooq
        self.assertIsNone(_fetch_stooq("", "2026-08-24"))

    def test_empty_date_returns_none(self):
        from core.price_client import _fetch_stooq
        self.assertIsNone(_fetch_stooq("^TNX", ""))

    def test_none_inputs_return_none(self):
        from core.price_client import _fetch_stooq
        self.assertIsNone(_fetch_stooq(None, "2026-08-24"))  # type: ignore[arg-type]
        self.assertIsNone(_fetch_stooq("^TNX", None))         # type: ignore[arg-type]

    def test_http_error_returns_none(self):
        """urlopen raising (e.g. URLError / HTTPError) → None, not raised."""
        from core import price_client
        from urllib.error import URLError

        with patch.object(
            price_client.urllib.request, "urlopen",
            side_effect=URLError("boom"),
        ):
            result = price_client._fetch_stooq("^TNX", "2026-08-24")
        self.assertIsNone(result)

    def test_empty_csv_body_returns_none(self):
        """Stooq returns an empty body (rate-limited / 204) → None."""
        from core import price_client

        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(""),
        ):
            result = price_client._fetch_stooq("^TNX", "2026-08-24")
        self.assertIsNone(result)

    def test_header_only_csv_returns_none(self):
        """Stooq returns just the header (no rows for this date) → None."""
        from core import price_client

        header_only = "Date,Open,High,Low,Close,Volume\n"
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(header_only),
        ):
            result = price_client._fetch_stooq("^TNX", "2026-08-24")
        self.assertIsNone(result)

    def test_csv_without_target_date_returns_none(self):
        """CSV has rows but not for the requested date → None."""
        from core import price_client

        rows = [
            "Date,Open,High,Low,Close,Volume",
            "2026-08-22,4.20,4.25,4.18,4.22,1000",
            "2026-08-21,4.15,4.20,4.12,4.18,1500",
        ]
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock("\n".join(rows)),
        ):
            result = price_client._fetch_stooq("^TNX", "2026-08-24")
        self.assertIsNone(result)


# ── 4. _fetch_stooq happy path ────────────────────────────────────────────
class FetchStooqSuccessTest(unittest.TestCase):
    """_fetch_stooq returns the matching Close column as float."""

    def test_matching_row_returns_close(self):
        from core import price_client

        rows = [
            "Date,Open,High,Low,Close,Volume",
            "2026-08-22,4.20,4.25,4.18,4.22,1000",
            "2026-08-21,4.15,4.20,4.12,4.18,1500",
        ]
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock("\n".join(rows)),
        ):
            result = price_client._fetch_stooq("^TNX", "2026-08-22")
        self.assertEqual(result, 4.22)
        self.assertIsInstance(result, float)

    def test_matching_row_first_in_list(self):
        from core import price_client

        rows = [
            "Date,Open,High,Low,Close,Volume",
            "2026-08-24,100.0,101.0,99.5,100.5,2000",
            "2026-08-23,99.0,99.5,98.5,99.2,3000",
        ]
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock("\n".join(rows)),
        ):
            result = price_client._fetch_stooq("DX-Y.NYB", "2026-08-24")
        self.assertEqual(result, 100.5)

    def test_url_includes_stooq_symbol(self):
        """urlopen should be called with a URL that has the mapped Stooq symbol."""
        from core import price_client

        captured: list[str] = []

        def fake_urlopen(req, timeout=None):  # noqa: ARG001
            captured.append(req.full_url if hasattr(req, "full_url") else str(req))
            # Return the context manager (not __enter__); the production code
            # uses `with urlopen(...) as resp:` so it needs __enter__/__exit__.
            return _make_urlopen_mock(
                "Date,Open,High,Low,Close,Volume\n2026-08-24,1,2,0.5,1.5,10\n"
            )

        with patch.object(price_client.urllib.request, "urlopen", side_effect=fake_urlopen):
            price_client._fetch_stooq("BZ=F", "2026-08-24")

        self.assertEqual(len(captured), 1)
        self.assertIn("s=bz.f", captured[0])
        self.assertIn("i=d", captured[0])

    def test_non_numeric_close_returns_none(self):
        from core import price_client

        # Stooq sometimes returns "-" for missing values; we should not crash.
        rows = [
            "Date,Open,High,Low,Close,Volume",
            "2026-08-24,-,-,-,-,0",
        ]
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock("\n".join(rows)),
        ):
            result = price_client._fetch_stooq("^TNX", "2026-08-24")
        self.assertIsNone(result)


# ── 5. Public get_close fallback wiring ───────────────────────────────────
class GetCloseFallsBackToStooqTest(unittest.TestCase):
    """When yfinance returns None and ticker is in Stooq allowlist, we hit Stooq."""

    def setUp(self):
        from core.price_client import clear_cache
        clear_cache()

    def tearDown(self):
        from core.price_client import clear_cache
        clear_cache()

    def test_yfinance_none_stooq_success(self):
        from core import price_client

        csv_body = (
            "Date,Open,High,Low,Close,Volume\n"
            "2026-08-24,4400.0,4410.0,4395.0,4405.25,1234\n"
        )
        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(
                 price_client.urllib.request, "urlopen",
                 return_value=_make_urlopen_mock(csv_body),
             ):
            result = price_client.get_close("^GSPC", "2026-08-24")
        self.assertEqual(result, 4405.25)

    def test_yfinance_success_short_circuits_stooq(self):
        """If yfinance returns a price, Stooq must not be called."""
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=999.99), \
             patch.object(
                 price_client.urllib.request, "urlopen",
                 side_effect=AssertionError("stooq should not be called"),
             ):
            result = price_client.get_close("^GSPC", "2026-08-24")
        self.assertEqual(result, 999.99)

    def test_crypto_skips_stooq_even_on_yfinance_failure(self):
        """BTC-USD: yfinance miss must NOT route to Stooq."""
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_binance", return_value=60000.0), \
             patch.object(
                 price_client.urllib.request, "urlopen",
                 side_effect=AssertionError("stooq should not be called"),
             ):
            result = price_client.get_close("BTC-USD", "2026-08-24")
        self.assertEqual(result, 60000.0)

    def test_unknown_ticker_returns_none_without_hitting_stooq(self):
        """AAPL is NOT in Stooq map → Stooq not called, just None."""
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(
                 price_client.urllib.request, "urlopen",
                 side_effect=AssertionError("stooq should not be called"),
             ):
            result = price_client.get_close("AAPL", "2026-08-24")
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()