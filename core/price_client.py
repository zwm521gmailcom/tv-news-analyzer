"""
Multi-source daily-close price client for AI 自主交易代理 (v1.2.x).

Sources:
  1. yfinance (primary) — covers stocks, indices, futures, FX.
  2. Binance public REST API (fallback for crypto) — `https://api.binance.com/api/v3/klines`.
  3. Stooq public CSV (fallback for indices/futures/FX yfinance can't resolve,
     e.g. ``DX-Y.NYB``, ``^TNX``, ``BZ=F``) — `https://stooq.com/q/d/l/?s=...&i=d`.
  4. CoinGecko public REST (fallback for crypto not on Binance) — `https://api.coingecko.com/api/v3/simple/price`.
  5. Frankfurter public REST (fallback for FX pairs not covered by yfinance/Stooq)
     — `https://api.frankfurter.app/latest`.
  6. Google Finance non-official scrape (last resort for any ticker that nothing
     else resolved, but ONLY for today's date — no historical support)
     — `https://www.google.com/finance/quote/{SYMBOL}:{EXCHANGE}`.

Routing rules:
  - Ticker ends with ``-USD`` (case-insensitive) → Binance, then CoinGecko on Binance miss.
  - Ticker is in the Stooq allowlist → Stooq (indices/futures/FX).
  - Ticker is a yfinance ``=X`` forex pair → Frankfurter on yfinance/Stooq miss.
  - Otherwise → yfinance first.
  - If everything above returned ``None`` and ``date_str`` is today → Google Finance.

Exposes the unified :func:`get_close(ticker, date_str)` returning
``Optional[float]`` (None on any failure — never raises).
"""
from __future__ import annotations

import csv
import html
import io
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Optional

logger = logging.getLogger(__name__)

# ── Cache (5-min TTL, in-process, thread-safe) ────────────────────────────
_CACHE_TTL_SECS = 5 * 60
_lock = threading.Lock()
_cache: dict[str, tuple[float, float]] = {}  # key -> (close_price, cached_at_ts)


def _key(ticker: str, date_str: str, source: str) -> str:
    """Build a source-scoped cache key so yfinance and Binance don't collide.

    v1.2.3+: prefix ``v2`` to invalidate any stale entries from older
    versions (specifically Google Finance false positives like 5.0 BTC that
    were cached under the old key format).
    """
    return f"v2|{source}|{ticker}|{date_str}"


# ── Ticker → source routing ───────────────────────────────────────────────
# Crypto tickers supported by Binance via USDT pairs.
_BINANCE_USDT_TICKERS: frozenset[str] = frozenset({
    "BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "AVAX", "MATIC",
    "DOT", "TRX", "LINK", "UNI", "LTC", "ATOM", "ETC", "BCH", "XLM",
    "NEAR", "APT", "FIL", "ARB", "OP", "TON", "SHIB", "PEPE", "ICP",
})


def _binance_ticker(yfinance_ticker: str) -> Optional[str]:
    """
    Convert yfinance-style crypto ticker to Binance USDT pair.

    Examples:
        BTC-USD  -> BTCUSDT
        ETH-USD  -> ETHUSDT
        SOL-USD  -> SOLUSDT
        DOGE-USD -> DOGEUSDT

    Returns ``None`` if the base symbol is not in our known Binance set.
    """
    if not yfinance_ticker:
        return None
    t = yfinance_ticker.strip().upper()
    if not t.endswith("-USD"):
        return None
    base = t[: -len("-USD")]
    if base not in _BINANCE_USDT_TICKERS:
        return None
    return f"{base}USDT"


def _should_use_binance(ticker: str) -> bool:
    """True iff ``ticker`` looks like a crypto -USD pair we can fetch from Binance."""
    return _binance_ticker(ticker) is not None


# ── Stooq fallback (indices / futures / FX) ────────────────────────────────
# yfinance-style ticker → Stooq symbol. Stooq uses lowercase + a slightly
# different convention for indices/futures/FX. Only tickers in this map can be
# fetched from Stooq; everything else short-circuits to ``None`` so we don't
# waste an HTTP round-trip on something Stooq definitely doesn't have.
_STOOQ_TICKER_MAP: dict[str, str] = {
    # US equity indices
    "^GSPC": "^spx",            # S&P 500
    "^IXIC": "^ndq",            # NASDAQ Composite
    "^DJI":  "^dji",            # Dow Jones Industrial
    # US macro
    "DX-Y.NYB": "dx.y.nyb",     # US Dollar Index (DXY)
    "^TNX":    "^tnx",          # CBOE 10Y Treasury yield
    # Asia
    "^N225":   "^nikkei225",    # Nikkei 225
    "^HSI":    "^hsi",          # Hang Seng
    # Commodity futures (continuous front-month contracts)
    "GC=F": "gc.f",             # Gold
    "CL=F": "cl.f",             # WTI Crude
    "BZ=F": "bz.f",             # Brent Crude
    # FX (Yahoo's ``=X`` form is dropped for Stooq)
    "JPY=X":    "jpy",
    "EURUSD=X": "eurusd",
}


def _stooq_ticker(yfinance_ticker: str) -> Optional[str]:
    """
    Convert a yfinance-style ticker to its Stooq equivalent.

    Returns ``None`` if the ticker isn't in our Stooq allowlist. The check is
    case-insensitive on the input (we normalize) so callers can pass whatever
    they happen to have.
    """
    if not yfinance_ticker:
        return None
    return _STOOQ_TICKER_MAP.get(yfinance_ticker.strip())


def _should_use_stooq(ticker: str) -> bool:
    """True iff ``ticker`` is in the Stooq allowlist (and not a crypto)."""
    if _should_use_binance(ticker):
        return False
    return _stooq_ticker(ticker) is not None


# ── Date helpers ──────────────────────────────────────────────────────────
def _resolve_date(date_str: Optional[str]) -> str:
    """Return YYYY-MM-DD. None / empty → today (Asia/Shanghai, UTC+8)."""
    if date_str:
        return date_str
    # Asia/Shanghai (UTC+8) calendar day
    return datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")


# ── Source: yfinance ──────────────────────────────────────────────────────
def _fetch_yfinance(ticker: str, date_str: str) -> Optional[float]:
    """
    Fetch daily close from yfinance. Returns ``None`` on any failure.

    For a recent weekend/holiday request, fetch a bounded window and select
    the latest close on or before the requested date.  Never fall back to a
    current quote for a historical date; that would leak future information
    into replay and long-horizon calculations.
    """
    try:
        import yfinance as yf  # lazy: keep yfinance as optional dep
    except Exception as e:
        logger.warning("price_client: yfinance import failed (%s); cannot fetch %s", e, ticker)
        return None

    try:
        t = yf.Ticker(ticker)
        requested_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        today = datetime.now(timezone(timedelta(hours=8))).date()
        is_recent = today - timedelta(days=7) <= requested_date <= today
        start_date = requested_date - timedelta(days=7) if is_recent else requested_date
        end_date = (requested_date + timedelta(days=1)).strftime("%Y-%m-%d")
        hist = t.history(
            start=start_date.strftime("%Y-%m-%d"),
            end=end_date,
            auto_adjust=False,
        )
        if hist is None or hist.empty:
            logger.warning("price_client: yfinance no data for %s (date=%s)", ticker, date_str)
            return None

        eligible = []
        for index, close in hist["Close"].items():
            try:
                index_date = index.date() if hasattr(index, "date") else datetime.strptime(
                    str(index)[:10], "%Y-%m-%d"
                ).date()
                value = float(close)
            except (TypeError, ValueError):
                continue
            if index_date <= requested_date and value > 0:
                eligible.append(value)
        if not eligible:
            logger.warning(
                "price_client: yfinance no close on or before %s for %s",
                date_str,
                ticker,
            )
            return None
        price = eligible[-1]
    except Exception as e:
        logger.warning("price_client: yfinance fetch failed for %s: %s", ticker, e)
        return None

    return price


# ── Source: Binance public REST ───────────────────────────────────────────
_BINANCE_BASE = "https://api.binance.com"
_BINANCE_TIMEOUT_SECS = 8


def _binance_klines(symbol: str, start_ms: int, end_ms: int) -> Optional[list]:
    """
    GET ``/api/v3/klines?symbol=BTCUSDT&interval=1d&startTime=...&endTime=...&limit=1``.

    Returns the parsed JSON list (each element is an array) or ``None`` on
    network/JSON/HTTP error. Never raises.
    """
    qs = urllib.parse.urlencode({
        "symbol": symbol,
        "interval": "1d",
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": 1,
    })
    url = f"{_BINANCE_BASE}/api/v3/klines?{qs}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tv-news-analyzer/1.2"})
        with urllib.request.urlopen(req, timeout=_BINANCE_TIMEOUT_SECS) as resp:
            raw = resp.read().decode("utf-8")
        data = json.loads(raw)
        if not isinstance(data, list) or not data:
            return None
        return data
    except Exception as e:
        logger.warning("price_client: binance fetch failed for %s: %s", symbol, e)
        return None


def _fetch_binance(yfinance_ticker: str, date_str: str) -> Optional[float]:
    """
    Fetch daily close from Binance for a yfinance-style crypto ticker
    (e.g. ``BTC-USD``). Returns ``None`` on any failure.

    The day is interpreted as ``[00:00, 24:00) UTC`` of ``date_str``. Binance
    emits the daily candle at 00:00 UTC. If the requested day is today and
    the candle hasn't closed yet, we walk back one day to grab the last
    fully closed daily candle.
    """
    symbol = _binance_ticker(yfinance_ticker)
    if symbol is None:
        return None
    from core.rate_limiter import binance_throttle
    binance_throttle()

    # Reject obviously future dates before we waste a request.
    # Use max(UTC, Asia/Shanghai) so a request for "today" in Asia/Shanghai
    # (where it may already be 8-25) is not rejected because UTC is still
    # 8-24. Previously this caused every Asia/Shanghai 0-8 AM request to
    # fall through to CoinGecko → 429 storm in snapshot pipelines.
    from datetime import datetime as _dt, timezone as _tz, timedelta as _td
    today_utc = _dt.now(_tz.utc).strftime("%Y-%m-%d")
    today_shanghai = _dt.now(_tz(_td(hours=8))).strftime("%Y-%m-%d")
    today_max = max(today_utc, today_shanghai)
    if date_str > today_max:
        logger.info("price_client: binance skipping future date %s for %s", date_str, yfinance_ticker)
        return None

    try:
        day_utc = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        logger.warning("price_client: binance invalid date %s", date_str)
        return None

    start_ms = int(day_utc.timestamp() * 1000)
    end_ms = int((day_utc + timedelta(days=1)).timestamp() * 1000)

    klines = _binance_klines(symbol, start_ms, end_ms)
    if klines is None:
        return None

    try:
        # kline[4] = close price (string)
        return float(klines[0][4])
    except (IndexError, TypeError, ValueError):
        logger.warning("price_client: binance malformed kline for %s on %s", symbol, date_str)
        return None


def fetch_binance_history_for_horizons(
    yfinance_ticker: str,
    horizons: tuple[int, ...],
    window: int = 5,
    end_date_str: Optional[str] = None,
) -> dict[int, list[float]]:
    """Fetch one Binance daily-candle range and split it into MA windows.

    This is the historical counterpart to :func:`_fetch_binance`.  A single
    range request avoids both yfinance's occasional crypto symbol corruption
    and 11 individual HTTP requests per horizon during a 500D rebuild.
    """
    symbol = _binance_ticker(yfinance_ticker)
    if symbol is None or not horizons:
        return {}

    from datetime import datetime as _dt, timezone as _tz, timedelta as _td

    try:
        if end_date_str is None:
            end_dt = _dt.now(_tz(_td(hours=8)))
        else:
            end_dt = _dt.strptime(end_date_str, "%Y-%m-%d").replace(
                tzinfo=_tz(_td(hours=8))
            )
        earliest = end_dt - _td(days=max(horizons) + window)
        latest = end_dt - _td(days=min(horizons) - window)
        start_ms = int(earliest.astimezone(_tz.utc).timestamp() * 1000)
        end_ms = int((latest + _td(days=1)).astimezone(_tz.utc).timestamp() * 1000)
    except (TypeError, ValueError, OverflowError):
        return {}

    from core.rate_limiter import binance_throttle
    binance_throttle()

    qs = urllib.parse.urlencode({
        "symbol": symbol,
        "interval": "1d",
        "startTime": start_ms,
        "endTime": end_ms,
        "limit": 1000,
    })
    url = f"{_BINANCE_BASE}/api/v3/klines?{qs}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tv-news-analyzer/1.2"})
        with urllib.request.urlopen(req, timeout=_BINANCE_TIMEOUT_SECS) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logger.warning("price_client: binance history failed for %s: %s", symbol, e)
        return {}

    if not isinstance(data, list):
        return {}

    closes_by_date: dict[str, float] = {}
    for kline in data:
        try:
            day = _dt.fromtimestamp(float(kline[0]) / 1000, tz=_tz.utc).date().isoformat()
            close = float(kline[4])
        except (IndexError, TypeError, ValueError, OverflowError):
            continue
        if close > 0:
            closes_by_date[day] = close

    result: dict[int, list[float]] = {}
    for horizon in horizons:
        target = end_dt.date() - _td(days=horizon)
        values: list[float] = []
        for offset in range(-window, window + 1):
            day = (target + _td(days=offset)).isoformat()
            if day in closes_by_date:
                values.append(closes_by_date[day])
        result[horizon] = values
    return result


# ── Source: Stooq public CSV ──────────────────────────────────────────────
_STOOQ_BASE = "https://stooq.com"
_STOOQ_TIMEOUT_SECS = 10


def _fetch_stooq(ticker: str, date_str: Optional[str]) -> Optional[float]:
    """
    Fetch daily close from Stooq for a yfinance-style ticker that yfinance
    can't resolve (e.g. ``DX-Y.NYB``, ``^TNX``, ``BZ=F``).

    Stooq's CSV endpoint returns daily history:
        ``https://stooq.com/q/d/l/?s={symbol}&i=d``
    with header ``Date,Open,High,Low,Close,Volume`` and date format
    ``YYYY-MM-DD``. We locate the row matching ``date_str`` and return its
    ``Close`` column as a float. ``None`` is returned (never raised) for:
      - tickers not in our Stooq allowlist
      - network / HTTP / decode errors
      - empty CSV (no rows, or only the header)
      - no row matching the requested date
      - malformed ``Close`` cell
    """
    if not ticker or not date_str:
        return None

    symbol = _stooq_ticker(ticker)
    if symbol is None:
        return None
    from core.rate_limiter import stooq_throttle
    stooq_throttle()

    qs = urllib.parse.urlencode({"s": symbol, "i": "d"})
    url = f"{_STOOQ_BASE}/q/d/l/?{qs}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tv-news-analyzer/1.2"})
        with urllib.request.urlopen(req, timeout=_STOOQ_TIMEOUT_SECS) as resp:
            raw = resp.read().decode("utf-8")
    except Exception as e:
        logger.warning("price_client: stooq fetch failed for %s (%s): %s", ticker, symbol, e)
        return None

    if not raw or not raw.strip():
        logger.warning("price_client: stooq empty body for %s (%s)", ticker, symbol)
        return None

    reader = csv.DictReader(io.StringIO(raw))
    for row in reader:
        # csv.DictReader keys are case-sensitive; Stooq ships them capitalized.
        if row.get("Date") == date_str:
            close_raw = row.get("Close")
            if close_raw is None or close_raw == "":
                return None
            try:
                return float(close_raw)
            except ValueError:
                logger.warning(
                    "price_client: stooq non-numeric close for %s on %s: %r",
                    ticker, date_str, close_raw,
                )
                return None

    # No row matched — caller will treat as a miss, not an error.
    logger.info("price_client: stooq no row for %s on %s", ticker, date_str)
    return None


# ── Source: CoinGecko public REST ─────────────────────────────────────────
# Free, no API key. Used as a fallback for crypto tickers we don't have on
# Binance (or when Binance fails). CoinGecko identifies coins by slug id
# (e.g. ``bitcoin``), NOT by the ticker symbol — we keep a small allowlist.
_COINGECKO_ID_MAP: dict[str, str] = {
    "BTC-USD":   "bitcoin",
    "ETH-USD":   "ethereum",
    "SOL-USD":   "solana",
    "BNB-USD":   "binancecoin",
    "XRP-USD":   "ripple",
    "ADA-USD":   "cardano",
    "DOGE-USD":  "dogecoin",
    "AVAX-USD":  "avalanche-2",
    "MATIC-USD": "matic-network",
    "DOT-USD":   "polkadot",
    "LINK-USD":  "chainlink",
    "UNI-USD":   "uniswap",
    "LTC-USD":   "litecoin",
    "ATOM-USD":  "cosmos",
}

_COINGECKO_BASE = "https://api.coingecko.com/api/v3"
_COINGECKO_TIMEOUT_SECS = 10


def _coingecko_id(yfinance_ticker: str) -> Optional[str]:
    """Map a yfinance-style crypto ticker to its CoinGecko coin id.

    Returns ``None`` for non-crypto or unknown tickers (the caller should
    short-circuit so we don't waste an HTTP request).
    """
    if not yfinance_ticker:
        return None
    return _COINGECKO_ID_MAP.get(yfinance_ticker.strip().upper())


def _should_use_coingecko(ticker: str) -> bool:
    """True iff ``ticker`` is a crypto -USD pair we know how to ask CoinGecko for."""
    return _coingecko_id(ticker) is not None


def _fetch_coingecko(yfinance_ticker: str, date_str: str) -> Optional[float]:
    """
    Fetch USD price from CoinGecko's ``/simple/price`` endpoint.

    This endpoint always returns the *current* price (no date param) — we use
    it as a graceful last-resort for crypto when Binance is also down. We
    still require ``date_str`` so the cache key is consistent with the other
    fetchers; we just ignore it (the price we get back is "now").

    Returns ``None`` (never raises) on:
      - unknown ticker (not in ``_COINGECKO_ID_MAP``)
      - network / HTTP / JSON errors
      - malformed response
    """
    coin_id = _coingecko_id(yfinance_ticker)
    if coin_id is None:
        return None
    from core.rate_limiter import coingecko_throttle
    coingecko_throttle()

    qs = urllib.parse.urlencode({"ids": coin_id, "vs_currencies": "usd"})
    url = f"{_COINGECKO_BASE}/simple/price?{qs}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tv-news-analyzer/1.2"})
        with urllib.request.urlopen(req, timeout=_COINGECKO_TIMEOUT_SECS) as resp:
            raw = resp.read().decode("utf-8")
    except Exception as e:
        logger.warning("price_client: coingecko fetch failed for %s (%s): %s",
                       yfinance_ticker, coin_id, e)
        return None

    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as e:
        logger.warning("price_client: coingecko non-JSON for %s: %s", yfinance_ticker, e)
        return None

    if not isinstance(data, dict):
        return None

    payload = data.get(coin_id)
    if not isinstance(payload, dict):
        logger.info("price_client: coingecko no payload for %s on %s",
                    yfinance_ticker, date_str)
        return None

    usd = payload.get("usd")
    if usd is None:
        return None
    try:
        return float(usd)
    except (TypeError, ValueError):
        logger.warning("price_client: coingecko non-numeric usd for %s: %r",
                       yfinance_ticker, usd)
        return None


# ── Source: Frankfurter (forex fallback) ──────────────────────────────────
# Free, no API key, ECB reference rates. Frankfurter does NOT support USD as
# the *base* currency (ECB publishes USD as the quote, not the base), so for
# ``USDJPY=X`` we ask for ``JPY→USD`` and invert.
_FRANKFURTER_SUPPORTED_BASES: frozenset[str] = frozenset({
    "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "CNY", "HKD", "SGD",
    "NZD", "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "RON", "TRY",
    "ZAR", "MXN", "BRL", "INR", "KRW", "IDR", "PHP", "MYR", "THB",
    "ISK", "BGN", "ILS",
})

_FRANKFURTER_BASE = "https://api.frankfurter.app"
_FRANKFURTER_TIMEOUT_SECS = 10

# Match a yfinance-style FX pair like ``EURUSD=X`` / ``USDJPY=X``.
_FX_PAIR_RE = re.compile(r"^([A-Z]{3})([A-Z]{3})=X$")


def _frankfurter_supported(base: str) -> bool:
    """True iff Frankfurter can quote ``base`` as the base currency.

    USD is intentionally NOT in the set — we work around that by inverting.
    """
    return bool(base) and base.upper() in _FRANKFURTER_SUPPORTED_BASES


def _should_use_frankfurter(ticker: str) -> bool:
    """True iff ``ticker`` is a yfinance FX pair (``BASEQUOTE=X``).

    Either side may be USD; if USD is the base we flip the pair.
    """
    if not ticker:
        return False
    m = _FX_PAIR_RE.match(ticker.strip().upper())
    return m is not None


def _fetch_frankfurter(yfinance_ticker: str, date_str: str) -> Optional[float]:
    """
    Fetch a forex rate from Frankfurter's ``/latest`` endpoint.

    For ``EURUSD=X`` we call ``/latest?from=EUR&to=USD`` and return the rate.
    For ``USDJPY=X`` we call ``/latest?from=JPY&to=USD`` (USD isn't a valid
    base in Frankfurter/ECB) and return ``1 / rate``.

    Returns ``None`` on any failure (network, HTTP, malformed JSON, rate==0).
    """
    if not yfinance_ticker or not date_str:
        return None

    m = _FX_PAIR_RE.match(yfinance_ticker.strip().upper())
    if m is None:
        return None
    from core.rate_limiter import frankfurter_throttle
    frankfurter_throttle()
    base, quote = m.group(1), m.group(2)

    # Frankfurter does not support USD as a base. Flip the pair so the base
    # is non-USD, then we'll invert the result.
    flip = base == "USD"
    if flip:
        if not _frankfurter_supported(quote):
            logger.info("price_client: frankfurter unsupported pair %s", yfinance_ticker)
            return None
        ask_base, ask_quote = quote, "USD"
    else:
        if not _frankfurter_supported(base):
            logger.info("price_client: frankfurter unsupported pair %s", yfinance_ticker)
            return None
        ask_base, ask_quote = base, quote

    qs = urllib.parse.urlencode({"from": ask_base, "to": ask_quote})
    url = f"{_FRANKFURTER_BASE}/latest?{qs}"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "tv-news-analyzer/1.2"})
        with urllib.request.urlopen(req, timeout=_FRANKFURTER_TIMEOUT_SECS) as resp:
            raw = resp.read().decode("utf-8")
    except Exception as e:
        logger.warning("price_client: frankfurter fetch failed for %s: %s",
                       yfinance_ticker, e)
        return None

    try:
        data = json.loads(raw)
    except (ValueError, TypeError) as e:
        logger.warning("price_client: frankfurter non-JSON for %s: %s", yfinance_ticker, e)
        return None

    if not isinstance(data, dict):
        return None

    rates = data.get("rates")
    if not isinstance(rates, dict):
        return None

    try:
        rate = float(rates[ask_quote])
    except (KeyError, TypeError, ValueError):
        logger.warning("price_client: frankfurter missing/malformed rate for %s",
                       yfinance_ticker)
        return None

    if rate <= 0:
        logger.warning("price_client: frankfurter non-positive rate for %s: %r",
                       yfinance_ticker, rate)
        return None

    if flip:
        return 1.0 / rate
    return rate


# ── Source: Google Finance (non-official scrape, last resort) ──────────────
# Google's HTML changes frequently and the class names for the price span
# rotate ("YMlKec fxKbKc" today, something else tomorrow). This source is
# treated as a last-resort: only invoked when ALL other sources failed AND
# the caller is asking for today's date. It cannot return historical closes.
_GOOGLE_FINANCE_TIMEOUT_SECS = 10
_GOOGLE_FINANCE_BASE = "https://www.google.com/finance"

# Exchanges we know how to construct a Google Finance URL for. Everything
# else short-circuits so we don't waste an HTTP request.
#   key: yfinance ticker → value: (symbol, exchange) for google URL
# Examples:
#   GC=F         → ("GCW00", "COMEX")      (front-month gold futures)
#   CL=F         → ("CLW00", "NYMEX")      (front-month WTI futures)
#   ^GSPC        → (".INX",  "INDEXCBOE")  (S&P 500)
#   BTC-USD      → ("BTC-USD", "CURRENCIES")
#   EURUSD=X     → ("EURUSD",   "CURRENCIES")
_GOOGLE_FINANCE_URL_MAP: dict[str, tuple[str, str]] = {
    # Crypto — Google Finance uses the yfinance-style symbol as the URL slug.
    "BTC-USD":   ("BTC-USD",   "CURRENCIES"),
    "ETH-USD":   ("ETH-USD",   "CURRENCIES"),
    "SOL-USD":   ("SOL-USD",   "CURRENCIES"),
    # Equities / indices
    "AAPL":      ("AAPL",      "NASDAQ"),
    "^GSPC":     (".INX",      "INDEXCBOE"),
    "^IXIC":     ("IXIC",      "NASDAQ"),
    "^DJI":      ("DJI",       "INDEXDJX"),
    # Futures (continuous front-month)
    "GC=F":      ("GCW00",     "COMEX"),
    "CL=F":      ("CLW00",     "NYMEX"),
    "BZ=F":      ("BZ=F",      "ICE"),
    # FX
    "EURUSD=X":  ("EURUSD",    "CURRENCIES"),
    "USDJPY=X":  ("USDJPY",    "CURRENCIES"),
    "GBPUSD=X":  ("GBPUSD",    "CURRENCIES"),
}


def _google_finance_url(yfinance_ticker: str) -> Optional[str]:
    """Build a Google Finance URL for the given yfinance-style ticker.

    Returns ``None`` for tickers we don't have a mapping for (so we don't
    waste an HTTP request on something we know won't work).
    """
    if not yfinance_ticker:
        return None
    pair = _GOOGLE_FINANCE_URL_MAP.get(yfinance_ticker.strip())
    if pair is None:
        return None
    symbol, exchange = pair
    return f"{_GOOGLE_FINANCE_BASE}/quote/{symbol}:{exchange}"


def _should_use_google_finance(ticker: str, date_str: str) -> bool:
    """True iff Google Finance can be tried as a last-resort for today only.

    Note: we *also* require ``date_str`` to be today — Google Finance has no
    historical daily-close API, so for past dates we'd just be lying.
    """
    if _google_finance_url(ticker) is None:
        return False
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    return date_str == today


def _fetch_google_finance(yfinance_ticker: str, date_str: str) -> Optional[float]:
    """
    Best-effort scrape of Google Finance for the current price.

    CRITICAL: this can ONLY return *today's* price. If ``date_str`` is anything
    else, we short-circuit to ``None`` with a log line so callers don't
    accidentally substitute a current quote for a historical close.

    HTML parsing is fragile — the class names Google uses for the price span
    change regularly. We try a small set of regexes and return the first
    match that looks like a USD price (digits + optional decimal).
    """
    url = _google_finance_url(yfinance_ticker)
    if url is None:
        return None
    from core.rate_limiter import google_throttle
    google_throttle()

    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    if date_str != today:
        logger.info("price_client: google_finance only supports today's date; "
                    "skipping %s for %s", yfinance_ticker, date_str)
        return None

    try:
        req = urllib.request.Request(
            url,
            headers={"User-Agent": "Mozilla/5.0 (tv-news-analyzer/1.2)"},
        )
        with urllib.request.urlopen(req, timeout=_GOOGLE_FINANCE_TIMEOUT_SECS) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except Exception as e:
        logger.warning("price_client: google_finance fetch failed for %s: %s",
                       yfinance_ticker, e)
        return None

    # Strip HTML tags and decode entities. We're left with plain-ish text
    # where we look for the first plausible USD price (e.g. "3,450.50").
    text = re.sub(r"<[^>]+>", " ", raw)
    text = html.unescape(text)

    # Patterns to try, in order of specificity:
    #   1. "$1,234.56" (USD with currency symbol)
    #   2. "1,234.56" (bare number with thousands separator)
    #   3. "1234.56"   (bare decimal)
    #   4. "1234,56"   (European decimal comma — rare for US tickers)
    patterns = [
        r"\$\s*([0-9]{1,3}(?:,[0-9]{3})*(?:\.[0-9]+)?)",
        r"\b([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?)\b",
        r"\b([0-9]{3,7}\.[0-9]+)\b",
        r"\b([0-9]{3,7},[0-9]{2})\b",
    ]

    for pat in patterns:
        m = re.search(pat, text)
        if m:
            raw_price = m.group(1).replace(",", "")
            try:
                price = float(raw_price)
                # v1.2.3+: Google Finance HTML is too noisy to reliably
                # parse. The loose patterns above also match 24h volume
                # ($26,115,232), change % (5.0), P/E ratios, etc. We
                # restrict to the "$" prefix pattern + a $1-$1B plausibility
                # window, then sanity-check against typical price ranges for
                # the asset class. For tickers in our universe the current
                # price is always < $10M. Anything outside that window is
                # almost certainly a false positive.
                if pat.startswith(r"\$") and 1.0 <= price <= 10_000_000:
                    return price
            except ValueError:
                continue

    logger.warning("price_client: google_finance no parseable price for %s", yfinance_ticker)
    return None


# ── Public API ────────────────────────────────────────────────────────────
def get_close(ticker: str, date_str: Optional[str] = None) -> Optional[float]:
    """
    Unified daily close fetch.

    Tries each source in order until one returns a price:
      1. yfinance — stocks / indices / futures / FX it can resolve.
      2. Binance  — for ``-USD`` crypto pairs we know.
      3. Stooq    — for the indices/futures/FX in our Stooq allowlist.
      4. CoinGecko — for ``-USD`` crypto pairs when Binance misses (same set
                     of tickers as Binance; runs second-chance after Binance).
      5. Frankfurter — for ``=X`` forex pairs yfinance/Stooq couldn't resolve.
      6. Google Finance — last-resort scrape. Only today (no historical).

    Crypto is never routed to Stooq/Frankfurter/Google Finance in a way that
    duplicates a successful Binance/CoinGecko fetch (each step only runs
    when the previous step returned ``None``).

    Returns ``None`` on any failure (network, invalid ticker, future date).
    Never raises.
    """
    if not ticker:
        return None

    date_str = _resolve_date(date_str)

    # CoinGecko only supplies a current spot price, so it may fill a recent
    # missing quote but must never be used for an old historical observation.
    try:
        requested_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        today = datetime.now(timezone(timedelta(hours=8))).date()
        allow_recent_fallback = requested_date >= today - timedelta(days=7)
    except ValueError:
        allow_recent_fallback = False

    # Known crypto pairs have a reliable historical source in Binance. Try it
    # before yfinance so a yfinance miss cannot trigger 55 slow retries per
    # ticker during long-horizon snapshot generation.
    if _should_use_binance(ticker):
        bn_key = _key(ticker, date_str, "binance")
        now = time.time()
        with _lock:
            cached = _cache.get(bn_key)
            if cached and (now - cached[1]) < _CACHE_TTL_SECS:
                return cached[0]
        price = _fetch_binance(ticker, date_str)
        if price is not None:
            with _lock:
                _cache[bn_key] = (price, now)
            return price

    # Try yfinance for stocks, indices, futures, FX, and as a fallback for
    # crypto pairs Binance does not cover.
    yf_key = _key(ticker, date_str, "yfinance")
    now = time.time()
    with _lock:
        cached = _cache.get(yf_key)
        if cached and (now - cached[1]) < _CACHE_TTL_SECS:
            return cached[0]

    price = _fetch_yfinance(ticker, date_str)

    if price is None:
        # Binance failed for a known crypto, or yfinance failed for a crypto
        # that Binance does not cover → CoinGecko is current-only.
        if allow_recent_fallback and _should_use_coingecko(ticker):
            cg_key = _key(ticker, date_str, "coingecko")
            with _lock:
                cached = _cache.get(cg_key)
                if cached and (now - cached[1]) < _CACHE_TTL_SECS:
                    return cached[0]
            cg_price = _fetch_coingecko(ticker, date_str)
            if cg_price is not None:
                with _lock:
                    _cache[cg_key] = (cg_price, now)
                return cg_price

        # ── 3. Stooq (indices / futures / FX allowlist) ────────────────────
        if _should_use_stooq(ticker):
            stooq_key = _key(ticker, date_str, "stooq")
            with _lock:
                cached = _cache.get(stooq_key)
                if cached and (now - cached[1]) < _CACHE_TTL_SECS:
                    return cached[0]
            stooq_price = _fetch_stooq(ticker, date_str)
            if stooq_price is not None:
                with _lock:
                    _cache[stooq_key] = (stooq_price, now)
                return stooq_price

        # ── 4. Frankfurter (FX pairs yfinance/Stooq couldn't resolve) ──────
        if _should_use_frankfurter(ticker):
            ff_key = _key(ticker, date_str, "frankfurter")
            with _lock:
                cached = _cache.get(ff_key)
                if cached and (now - cached[1]) < _CACHE_TTL_SECS:
                    return cached[0]
            ff_price = _fetch_frankfurter(ticker, date_str)
            if ff_price is not None:
                with _lock:
                    _cache[ff_key] = (ff_price, now)
                return ff_price

        # ── 5. Google Finance (last-resort scrape, today only) ────────────
        if _should_use_google_finance(ticker, date_str):
            gf_key = _key(ticker, date_str, "google_finance")
            with _lock:
                cached = _cache.get(gf_key)
                if cached and (now - cached[1]) < _CACHE_TTL_SECS:
                    return cached[0]
            gf_price = _fetch_google_finance(ticker, date_str)
            if gf_price is not None:
                with _lock:
                    _cache[gf_key] = (gf_price, now)
                return gf_price

        return None

    with _lock:
        _cache[yf_key] = (price, now)
    return price


def clear_cache() -> None:
    """For tests. Clears in-process cache."""
    with _lock:
        _cache.clear()
