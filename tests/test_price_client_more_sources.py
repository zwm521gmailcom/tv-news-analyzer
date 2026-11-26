"""
Unit tests for the additional fallback sources in ``core.price_client``:
CoinGecko, Frankfurter, and Google Finance.

These tests DO NOT touch the network. They cover:
  - ``_coingecko_id`` mapping (allowlist hit / miss / non-crypto / empty)
  - ``_should_use_coingecko`` routing
  - ``_fetch_coingecko`` happy path with mocked ``urlopen``, JSON-parsing,
    and graceful failure on network / non-numeric / missing payload.
  - ``_frankfurter_supported`` / ``_should_use_frankfurter`` routing.
  - ``_fetch_frankfurter`` direct fetch (``EURUSD=X``) and inverted fetch
    (``USDJPY=X`` → ``JPY→USD`` then ``1/rate``).
  - ``_google_finance_url`` URL generation for known tickers, ``None``
    for unknown.
  - ``_should_use_google_finance`` only-for-today semantics.
  - ``_fetch_google_finance`` historical-date short-circuit and HTML
    parse via mock.
  - Full ``get_close`` flow with all fetchers mocked:
        - yfinance fail → Binance fail → CoinGecko success → return CoinGecko price.
        - All fail → None.
"""
from __future__ import annotations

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


# ── CoinGecko ──────────────────────────────────────────────────────────────
class CoinGeckoIdMapTest(unittest.TestCase):
    """_coingecko_id maps yfinance crypto tickers to CoinGecko coin ids."""

    def _lookup(self, ticker):
        from core.price_client import _coingecko_id
        return _coingecko_id(ticker)

    def test_btc_usd(self):
        self.assertEqual(self._lookup("BTC-USD"), "bitcoin")

    def test_eth_usd(self):
        self.assertEqual(self._lookup("ETH-USD"), "ethereum")

    def test_sol_usd(self):
        self.assertEqual(self._lookup("SOL-USD"), "solana")

    def test_lowercase_input_uppercased(self):
        self.assertEqual(self._lookup("btc-usd"), "bitcoin")
        self.assertEqual(self._lookup("doge-usd"), "dogecoin")

    def test_all_documented_tickers_resolve(self):
        from core.price_client import _COINGECKO_ID_MAP
        for ticker in _COINGECKO_ID_MAP:
            self.assertEqual(self._lookup(ticker), _COINGECKO_ID_MAP[ticker])

    def test_unknown_crypto_returns_none(self):
        # Crypto-shaped but not in our map
        self.assertIsNone(self._lookup("FOOBAR-USD"))

    def test_non_crypto_returns_none(self):
        self.assertIsNone(self._lookup("AAPL"))
        self.assertIsNone(self._lookup("^GSPC"))
        self.assertIsNone(self._lookup("EURUSD=X"))
        self.assertIsNone(self._lookup("BTCUSDT"))

    def test_empty_returns_none(self):
        self.assertIsNone(self._lookup(""))
        self.assertIsNone(self._lookup(None))  # type: ignore[arg-type]


class ShouldUseCoinGeckoTest(unittest.TestCase):
    def test_known_crypto_true(self):
        from core.price_client import _should_use_coingecko
        self.assertTrue(_should_use_coingecko("BTC-USD"))
        self.assertTrue(_should_use_coingecko("ETH-USD"))

    def test_unknown_or_non_crypto_false(self):
        from core.price_client import _should_use_coingecko
        self.assertFalse(_should_use_coingecko("FOOBAR-USD"))
        self.assertFalse(_should_use_coingecko("AAPL"))
        self.assertFalse(_should_use_coingecko(""))


class FetchCoinGeckoTest(unittest.TestCase):
    """_fetch_coingecko: parses /simple/price JSON, swallows errors."""

    def setUp(self):
        from core.price_client import clear_cache
        clear_cache()

    def tearDown(self):
        from core.price_client import clear_cache
        clear_cache()

    def test_happy_path(self):
        from core import price_client

        body = '{"bitcoin": {"usd": 65000.5}}'
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(body),
        ):
            result = price_client._fetch_coingecko("BTC-USD", "2026-08-24")
        self.assertEqual(result, 65000.5)
        self.assertIsInstance(result, float)

    def test_happy_path_different_coin(self):
        from core import price_client

        body = '{"solana": {"usd": 142.75}}'
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(body),
        ):
            result = price_client._fetch_coingecko("SOL-USD", "2026-08-24")
        self.assertEqual(result, 142.75)

    def test_url_includes_coin_id_and_usd(self):
        from core import price_client

        captured: list[str] = []

        def fake_urlopen(req, timeout=None):  # noqa: ARG001
            captured.append(req.full_url if hasattr(req, "full_url") else str(req))
            return _make_urlopen_mock('{"bitcoin": {"usd": 65000.0}}')

        with patch.object(price_client.urllib.request, "urlopen", side_effect=fake_urlopen):
            price_client._fetch_coingecko("BTC-USD", "2026-08-24")

        self.assertEqual(len(captured), 1)
        self.assertIn("ids=bitcoin", captured[0])
        self.assertIn("vs_currencies=usd", captured[0])

    def test_unknown_ticker_short_circuits(self):
        """No HTTP call for tickers we don't have a CoinGecko id for."""
        from core import price_client

        with patch.object(
            price_client.urllib.request, "urlopen",
            side_effect=AssertionError("urlopen should not be called"),
        ):
            result = price_client._fetch_coingecko("FOOBAR-USD", "2026-08-24")
        self.assertIsNone(result)

    def test_http_error_returns_none(self):
        from core import price_client
        from urllib.error import URLError

        with patch.object(
            price_client.urllib.request, "urlopen",
            side_effect=URLError("boom"),
        ):
            result = price_client._fetch_coingecko("BTC-USD", "2026-08-24")
        self.assertIsNone(result)

    def test_non_json_returns_none(self):
        from core import price_client

        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock("<html>not json</html>"),
        ):
            result = price_client._fetch_coingecko("BTC-USD", "2026-08-24")
        self.assertIsNone(result)

    def test_missing_coin_payload_returns_none(self):
        """CoinGecko returns dict but doesn't have the requested coin."""
        from core import price_client

        body = '{"ethereum": {"usd": 3500.0}}'  # bitcoin missing
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(body),
        ):
            result = price_client._fetch_coingecko("BTC-USD", "2026-08-24")
        self.assertIsNone(result)

    def test_missing_usd_field_returns_none(self):
        from core import price_client

        body = '{"bitcoin": {"eur": 60000.0}}'  # usd missing
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(body),
        ):
            result = price_client._fetch_coingecko("BTC-USD", "2026-08-24")
        self.assertIsNone(result)

    def test_non_numeric_usd_returns_none(self):
        from core import price_client

        body = '{"bitcoin": {"usd": "not a number"}}'
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(body),
        ):
            result = price_client._fetch_coingecko("BTC-USD", "2026-08-24")
        self.assertIsNone(result)

    def test_empty_body_returns_none(self):
        from core import price_client

        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(""),
        ):
            result = price_client._fetch_coingecko("BTC-USD", "2026-08-24")
        self.assertIsNone(result)


# ── Frankfurter ────────────────────────────────────────────────────────────
class FrankfurterSupportedTest(unittest.TestCase):
    def test_major_pairs_supported(self):
        from core.price_client import _frankfurter_supported
        self.assertTrue(_frankfurter_supported("EUR"))
        self.assertTrue(_frankfurter_supported("GBP"))
        self.assertTrue(_frankfurter_supported("JPY"))
        self.assertTrue(_frankfurter_supported("CNY"))

    def test_lowercase_normalized(self):
        from core.price_client import _frankfurter_supported
        self.assertTrue(_frankfurter_supported("eur"))

    def test_usd_not_a_supported_base(self):
        """USD-base pairs must be flipped, not sent directly."""
        from core.price_client import _frankfurter_supported
        self.assertFalse(_frankfurter_supported("USD"))

    def test_unknown_returns_false(self):
        from core.price_client import _frankfurter_supported
        self.assertFalse(_frankfurter_supported("XYZ"))
        self.assertFalse(_frankfurter_supported(""))
        self.assertFalse(_frankfurter_supported(None))  # type: ignore[arg-type]


class ShouldUseFrankfurterTest(unittest.TestCase):
    def test_fx_pair_true(self):
        from core.price_client import _should_use_frankfurter
        self.assertTrue(_should_use_frankfurter("EURUSD=X"))
        self.assertTrue(_should_use_frankfurter("USDJPY=X"))
        self.assertTrue(_should_use_frankfurter("GBPJPY=X"))

    def test_non_fx_false(self):
        from core.price_client import _should_use_frankfurter
        self.assertFalse(_should_use_frankfurter("AAPL"))
        self.assertFalse(_should_use_frankfurter("BTC-USD"))
        self.assertFalse(_should_use_frankfurter("^GSPC"))
        self.assertFalse(_should_use_frankfurter("GC=F"))

    def test_malformed_fx_string_false(self):
        from core.price_client import _should_use_frankfurter
        self.assertFalse(_should_use_frankfurter("EURUSD"))     # missing =X
        self.assertFalse(_should_use_frankfurter("EUUSD=X"))    # too short
        self.assertFalse(_should_use_frankfurter("EURUSDXX=X")) # too long
        self.assertFalse(_should_use_frankfurter("eurusd"))     # lowercase no =X
        self.assertFalse(_should_use_frankfurter("123456=X"))   # digits not letters

    def test_lowercase_input_works(self):
        from core.price_client import _should_use_frankfurter
        self.assertTrue(_should_use_frankfurter("eurusd=x"))


class FetchFrankfurterTest(unittest.TestCase):
    """_fetch_frankfurter: direct fetch, USD-base inversion, error paths."""

    def setUp(self):
        from core.price_client import clear_cache
        clear_cache()

    def tearDown(self):
        from core.price_client import clear_cache
        clear_cache()

    def test_direct_pair_eurusd(self):
        """EURUSD=X: from=EUR, to=USD → return the rate directly."""
        from core import price_client

        body = '{"amount": 1.0, "base": "EUR", "date": "2026-08-22", "rates": {"USD": 1.0843}}'
        captured: list[str] = []

        def fake_urlopen(req, timeout=None):  # noqa: ARG001
            captured.append(req.full_url if hasattr(req, "full_url") else str(req))
            return _make_urlopen_mock(body)

        with patch.object(price_client.urllib.request, "urlopen", side_effect=fake_urlopen):
            result = price_client._fetch_frankfurter("EURUSD=X", "2026-08-22")

        self.assertAlmostEqual(result, 1.0843, places=4)
        self.assertEqual(len(captured), 1)
        self.assertIn("from=EUR", captured[0])
        self.assertIn("to=USD", captured[0])

    def test_usd_base_pair_is_inverted(self):
        """USDJPY=X: USD isn't a valid base → ask JPY→USD and invert."""
        from core import price_client

        # JPY→USD = 0.0067, so USDJPY = 1 / 0.0067 ≈ 149.25
        body = '{"amount": 1.0, "base": "JPY", "date": "2026-08-22", "rates": {"USD": 0.0067}}'
        captured: list[str] = []

        def fake_urlopen(req, timeout=None):  # noqa: ARG001
            captured.append(req.full_url if hasattr(req, "full_url") else str(req))
            return _make_urlopen_mock(body)

        with patch.object(price_client.urllib.request, "urlopen", side_effect=fake_urlopen):
            result = price_client._fetch_frankfurter("USDJPY=X", "2026-08-22")

        self.assertIsNotNone(result)
        self.assertAlmostEqual(result, 1.0 / 0.0067, places=4)
        self.assertAlmostEqual(result, 149.2537, places=3)
        self.assertEqual(len(captured), 1)
        # Must NOT use USD as the base.
        self.assertIn("from=JPY", captured[0])
        self.assertIn("to=USD", captured[0])
        self.assertNotIn("from=USD", captured[0])

    def test_http_error_returns_none(self):
        from core import price_client
        from urllib.error import URLError

        with patch.object(
            price_client.urllib.request, "urlopen",
            side_effect=URLError("boom"),
        ):
            result = price_client._fetch_frankfurter("EURUSD=X", "2026-08-22")
        self.assertIsNone(result)

    def test_non_json_returns_none(self):
        from core import price_client

        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock("<html>oops</html>"),
        ):
            result = price_client._fetch_frankfurter("EURUSD=X", "2026-08-22")
        self.assertIsNone(result)

    def test_missing_rates_returns_none(self):
        from core import price_client

        body = '{"amount": 1.0, "base": "EUR", "date": "2026-08-22"}'  # no "rates"
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(body),
        ):
            result = price_client._fetch_frankfurter("EURUSD=X", "2026-08-22")
        self.assertIsNone(result)

    def test_missing_target_currency_returns_none(self):
        from core import price_client

        body = '{"amount": 1.0, "base": "EUR", "rates": {"GBP": 0.85}}'
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(body),
        ):
            result = price_client._fetch_frankfurter("EURUSD=X", "2026-08-22")
        self.assertIsNone(result)

    def test_zero_rate_returns_none(self):
        from core import price_client

        body = '{"rates": {"USD": 0.0}}'
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(body),
        ):
            result = price_client._fetch_frankfurter("EURUSD=X", "2026-08-22")
        self.assertIsNone(result)

    def test_non_numeric_rate_returns_none(self):
        from core import price_client

        body = '{"rates": {"USD": "not-a-number"}}'
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(body),
        ):
            result = price_client._fetch_frankfurter("EURUSD=X", "2026-08-22")
        self.assertIsNone(result)

    def test_unsupported_pair_short_circuits(self):
        """Ticker shape valid but base not in our Frankfurter allowlist → None, no HTTP."""
        from core import price_client

        # ABCXYZ=X — neither side is in our supported set as base/quote fall-through
        with patch.object(
            price_client.urllib.request, "urlopen",
            side_effect=AssertionError("urlopen should not be called"),
        ):
            result = price_client._fetch_frankfurter("ABCXYZ=X", "2026-08-22")
        self.assertIsNone(result)

    def test_empty_inputs_return_none(self):
        from core import price_client

        with patch.object(
            price_client.urllib.request, "urlopen",
            side_effect=AssertionError("urlopen should not be called"),
        ):
            self.assertIsNone(price_client._fetch_frankfurter("", "2026-08-22"))
            self.assertIsNone(price_client._fetch_frankfurter("EURUSD=X", ""))

        # Malformed ticker (no =X) returns None without HTTP.
        with patch.object(
            price_client.urllib.request, "urlopen",
            side_effect=AssertionError("urlopen should not be called"),
        ):
            self.assertIsNone(price_client._fetch_frankfurter("EURUSD", "2026-08-22"))


# ── Google Finance ─────────────────────────────────────────────────────────
class GoogleFinanceUrlTest(unittest.TestCase):
    def test_btc_url(self):
        from core.price_client import _google_finance_url
        url = _google_finance_url("BTC-USD")
        self.assertEqual(url, "https://www.google.com/finance/quote/BTC-USD:CURRENCIES")

    def test_gold_url(self):
        from core.price_client import _google_finance_url
        url = _google_finance_url("GC=F")
        self.assertEqual(url, "https://www.google.com/finance/quote/GCW00:COMEX")

    def test_sp500_url(self):
        from core.price_client import _google_finance_url
        url = _google_finance_url("^GSPC")
        self.assertEqual(url, "https://www.google.com/finance/quote/.INX:INDEXCBOE")

    def test_fx_url(self):
        from core.price_client import _google_finance_url
        url = _google_finance_url("EURUSD=X")
        self.assertEqual(url, "https://www.google.com/finance/quote/EURUSD:CURRENCIES")

    def test_unknown_returns_none(self):
        from core.price_client import _google_finance_url
        self.assertIsNone(_google_finance_url("NOT_A_REAL_TICKER_XYZ"))
        self.assertIsNone(_google_finance_url(""))
        self.assertIsNone(_google_finance_url(None))  # type: ignore[arg-type]


class ShouldUseGoogleFinanceTest(unittest.TestCase):
    def test_today_for_known_ticker(self):
        from datetime import datetime, timezone, timedelta
        from core.price_client import _should_use_google_finance
        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        self.assertTrue(_should_use_google_finance("BTC-USD", today))
        self.assertTrue(_should_use_google_finance("AAPL", today))

    def test_historical_date_is_false(self):
        from core.price_client import _should_use_google_finance
        self.assertFalse(_should_use_google_finance("BTC-USD", "2020-01-01"))

    def test_unknown_ticker_is_false(self):
        from datetime import datetime, timezone, timedelta
        from core.price_client import _should_use_google_finance
        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        self.assertFalse(_should_use_google_finance("MYSTERY_TICKER", today))


class FetchGoogleFinanceTest(unittest.TestCase):
    """_fetch_google_finance: today-only, HTML scrape."""

    def setUp(self):
        from core.price_client import clear_cache
        clear_cache()

    def tearDown(self):
        from core.price_client import clear_cache
        clear_cache()

    def test_historical_date_returns_none(self):
        """Historical date must short-circuit to None (no historical API)."""
        from core import price_client

        with patch.object(
            price_client.urllib.request, "urlopen",
            side_effect=AssertionError("urlopen should not be called for historical dates"),
        ):
            result = price_client._fetch_google_finance("BTC-USD", "2020-01-01")
        self.assertIsNone(result)

    def test_unknown_ticker_returns_none(self):
        from core import price_client

        with patch.object(
            price_client.urllib.request, "urlopen",
            side_effect=AssertionError("urlopen should not be called"),
        ):
            result = price_client._fetch_google_finance("MYSTERY", "2026-08-24")
        self.assertIsNone(result)

    def test_dollar_sign_price_extracted(self):
        from datetime import datetime, timezone, timedelta
        from core import price_client

        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        html_body = """
        <html><body>
            <div class="some-class">Bitcoin USD</div>
            <div class="YMlKec fxKbKc">$65,000.50</div>
        </body></html>
        """

        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(html_body),
        ):
            result = price_client._fetch_google_finance("BTC-USD", today)
        self.assertEqual(result, 65000.5)
        self.assertIsInstance(result, float)

    def test_bare_thousands_separator_price(self):
        from datetime import datetime, timezone, timedelta
        from core import price_client

        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        # v1.2.3+ only accepts the "$"-prefixed form: the loose bare-number
        # patterns also match volume, change %, and P/E values, so a bare
        # "3,450.50" is intentionally NOT trusted.
        html_body = "<html>price is $3,450.50 today</html>"

        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(html_body),
        ):
            result = price_client._fetch_google_finance("AAPL", today)
        self.assertEqual(result, 3450.50)

    def test_bare_number_without_dollar_sign_is_rejected(self):
        """A bare number must not be accepted as a price (noise hardening)."""
        from datetime import datetime, timezone, timedelta
        from core import price_client

        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        html_body = "<html>price is 3,450.50 today, volume 26,115,232</html>"

        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock(html_body),
        ):
            result = price_client._fetch_google_finance("AAPL", today)
        self.assertIsNone(result)

    def test_http_error_returns_none(self):
        from datetime import datetime, timezone, timedelta
        from core import price_client
        from urllib.error import URLError

        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        with patch.object(
            price_client.urllib.request, "urlopen",
            side_effect=URLError("boom"),
        ):
            result = price_client._fetch_google_finance("BTC-USD", today)
        self.assertIsNone(result)

    def test_unparseable_html_returns_none(self):
        from datetime import datetime, timezone, timedelta
        from core import price_client

        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        with patch.object(
            price_client.urllib.request, "urlopen",
            return_value=_make_urlopen_mock("<html>no price here</html>"),
        ):
            result = price_client._fetch_google_finance("BTC-USD", today)
        self.assertIsNone(result)

    def test_url_includes_exchange(self):
        from datetime import datetime, timezone, timedelta
        from core import price_client

        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
        captured: list[str] = []

        def fake_urlopen(req, timeout=None):  # noqa: ARG001
            captured.append(req.full_url if hasattr(req, "full_url") else str(req))
            return _make_urlopen_mock("<html>$1,234.56</html>")

        with patch.object(price_client.urllib.request, "urlopen", side_effect=fake_urlopen):
            price_client._fetch_google_finance("BTC-USD", today)

        self.assertEqual(len(captured), 1)
        self.assertIn("/quote/BTC-USD:CURRENCIES", captured[0])


# ── Full get_close flow ────────────────────────────────────────────────────
class GetCloseFullFlowTest(unittest.TestCase):
    """End-to-end get_close with all fetchers mocked."""

    @staticmethod
    def _recent_date():
        """A date inside get_close's 7-day current-price fallback window.

        CoinGecko is current-spot only, so get_close skips it for anything
        older than ``today - 7d``.  Hard-coded dates silently leave that
        window as the calendar advances, so the fallback tests must stay
        relative to today.
        """
        from datetime import datetime, timezone, timedelta
        return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")

    def setUp(self):
        from core.price_client import clear_cache
        clear_cache()

    def tearDown(self):
        from core.price_client import clear_cache
        clear_cache()

    def test_yfinance_success_short_circuits(self):
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=123.45), \
             patch.object(price_client, "_fetch_binance", side_effect=AssertionError()), \
             patch.object(price_client, "_fetch_stooq", side_effect=AssertionError()), \
             patch.object(price_client, "_fetch_coingecko", side_effect=AssertionError()), \
             patch.object(price_client, "_fetch_frankfurter", side_effect=AssertionError()), \
             patch.object(price_client, "_fetch_google_finance", side_effect=AssertionError()):
            result = price_client.get_close("AAPL", "2026-08-24")
        self.assertEqual(result, 123.45)

    def test_yfinance_fail_binance_success(self):
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_binance", return_value=60000.0), \
             patch.object(price_client, "_fetch_coingecko", side_effect=AssertionError("CG not called")):
            result = price_client.get_close("BTC-USD", "2026-08-24")
        self.assertEqual(result, 60000.0)

    def test_yfinance_fail_binance_fail_coingecko_success(self):
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_binance", return_value=None), \
             patch.object(price_client, "_fetch_coingecko", return_value=65234.7):
            result = price_client.get_close("BTC-USD", self._recent_date())
        self.assertEqual(result, 65234.7)

    def test_yfinance_fail_stooq_success(self):
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_stooq", return_value=4405.25), \
             patch.object(price_client, "_fetch_frankfurter", side_effect=AssertionError()):
            result = price_client.get_close("^GSPC", "2026-08-24")
        self.assertEqual(result, 4405.25)

    def test_yfinance_fail_stooq_fail_frankfurter_success(self):
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_stooq", return_value=None), \
             patch.object(price_client, "_fetch_frankfurter", return_value=1.0843):
            result = price_client.get_close("EURUSD=X", "2026-08-22")
        self.assertEqual(result, 1.0843)

    def test_yfinance_fail_frankfurter_success_for_unknown_fx(self):
        """Frankfurter path also works for FX pairs NOT in Stooq allowlist."""
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_stooq", return_value=None), \
             patch.object(price_client, "_fetch_frankfurter", return_value=149.25):
            result = price_client.get_close("USDJPY=X", "2026-08-22")
        self.assertEqual(result, 149.25)

    def test_all_fail_returns_none(self):
        from core import price_client
        from datetime import datetime, timezone, timedelta

        # Use today's date so Google Finance WOULD be attempted — we want it to fail too.
        today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_binance", return_value=None), \
             patch.object(price_client, "_fetch_stooq", return_value=None), \
             patch.object(price_client, "_fetch_coingecko", return_value=None), \
             patch.object(price_client, "_fetch_frankfurter", return_value=None), \
             patch.object(price_client, "_fetch_google_finance", return_value=None):
            result = price_client.get_close("BTC-USD", today)
        self.assertIsNone(result)

    def test_all_fail_returns_none_historical_date(self):
        """For historical dates, Google Finance must NOT be attempted."""
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_binance", return_value=None), \
             patch.object(price_client, "_fetch_stooq", return_value=None), \
             patch.object(price_client, "_fetch_coingecko", return_value=None), \
             patch.object(price_client, "_fetch_frankfurter", return_value=None), \
             patch.object(price_client, "_fetch_google_finance",
                         side_effect=AssertionError("GF must not run for historical dates")):
            result = price_client.get_close("BTC-USD", "2020-01-01")
        self.assertIsNone(result)

    def test_crypto_never_routes_to_stooq_or_frankfurter(self):
        """BTC-USD: yfinance + Binance fail → CoinGecko must be tried, but
        Stooq/Frankfurter MUST NOT."""
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_binance", return_value=None), \
             patch.object(price_client, "_fetch_stooq",
                         side_effect=AssertionError("stooq must not run for crypto")), \
             patch.object(price_client, "_fetch_coingecko", return_value=65000.0), \
             patch.object(price_client, "_fetch_frankfurter",
                         side_effect=AssertionError("frankfurter must not run for crypto")):
            result = price_client.get_close("BTC-USD", self._recent_date())
        self.assertEqual(result, 65000.0)

    def test_unknown_ticker_no_google_finance_for_historical_date(self):
        """A ticker with no mapping should return None for a historical date
        and MUST NOT call Google Finance (since GF requires today)."""
        from core import price_client

        with patch.object(price_client, "_fetch_yfinance", return_value=None), \
             patch.object(price_client, "_fetch_binance", return_value=None), \
             patch.object(price_client, "_fetch_stooq", return_value=None), \
             patch.object(price_client, "_fetch_coingecko", return_value=None), \
             patch.object(price_client, "_fetch_frankfurter", return_value=None), \
             patch.object(price_client, "_fetch_google_finance",
                         side_effect=AssertionError("GF must not run for non-today dates")):
            result = price_client.get_close("MYSTERY_TICKER_XYZ", "2020-01-01")
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()