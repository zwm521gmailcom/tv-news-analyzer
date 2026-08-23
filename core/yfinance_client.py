"""
YFinance client wrapper for AI 自主交易代理.

Fetches daily close prices with a 5-minute in-process cache.
Graceful fallback: if yfinance raises, returns None and caller handles.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)

# 5 minute cache TTL (seconds)
_CACHE_TTL_SECS = 5 * 60

# Lock for cache mutation (yfinance calls can run in thread pool)
_lock = threading.Lock()
_cache: dict[str, tuple[float, float]] = {}  # key -> (close_price, cached_at_ts)


def _key(ticker: str, date_str: str) -> str:
    return f"{ticker}|{date_str}"


def get_close(ticker: str, date_str: Optional[str] = None) -> Optional[float]:
    """
    Get daily close price for `ticker` on `date_str` (YYYY-MM-DD).
    If `date_str` is None, use the most recent trading day <= today.

    Returns None on failure (ticker invalid, network down, etc.).

    Cached for 5 minutes per (ticker, date).
    """
    if not ticker:
        return None

    # Resolve date_str: default to today (Asia/Shanghai)
    if not date_str:
        date_str = datetime.now().strftime("%Y-%m-%d")

    k = _key(ticker, date_str)
    now = time.time()

    # Cache check
    with _lock:
        cached = _cache.get(k)
        if cached and (now - cached[1]) < _CACHE_TTL_SECS:
            return cached[0]

    # Fetch from yfinance
    try:
        import yfinance as yf  # lazy import: avoid hard dep at module load

        t = yf.Ticker(ticker)
        # Try history first; fallback to fast_info
        end_date = (datetime.strptime(date_str, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        hist = t.history(start=date_str, end=end_date, auto_adjust=False)
        if hist is not None and not hist.empty:
            price = float(hist["Close"].iloc[-1])
        else:
            # Maybe date is in the future or weekend — fall back to latest
            hist = t.history(period="5d", auto_adjust=False)
            if hist is None or hist.empty:
                logger.warning("yfinance: no data for %s (date=%s)", ticker, date_str)
                return None
            price = float(hist["Close"].iloc[-1])
    except Exception as e:
        logger.warning("yfinance fetch failed for %s: %s", ticker, e)
        return None

    # Update cache
    with _lock:
        _cache[k] = (price, now)
    return price


def clear_cache() -> None:
    """For tests. Clears in-process cache."""
    with _lock:
        _cache.clear()
