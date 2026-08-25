"""
YFinance client wrapper for AI 自主交易代理 (v1.2.x).

Thin compatibility shim around :mod:`core.price_client`, which now multiplexes
yfinance + Binance public REST. All routing / caching / fallback lives in
``core.price_client``; this module keeps the legacy public symbols
(``get_close``, ``_key``, ``_cache``, ``clear_cache``) so existing imports
and tests keep working unchanged.

Cache note: ``_cache`` / ``_lock`` here are aliased to the price-client cache,
so legacy callers (and ``tests/test_trade.py``'s ``YFinanceCacheTest``) share
the same in-process cache as the new multi-source client.
"""
from __future__ import annotations

import logging

from core import price_client

logger = logging.getLogger(__name__)

# Re-export the unified cache so legacy code (and tests) that touch
# ``core.yfinance_client._cache`` see the same dict the new client mutates.
_cache = price_client._cache
_lock = price_client._lock


def _key(ticker: str, date_str: str) -> str:
    """
    Legacy 2-arg cache key (kept for backward compatibility with
    ``tests/test_trade.py::YFinanceCacheTest``).

    The new :func:`core.price_client._key` adds a source suffix; this version
    stays unchanged for the existing assertions:
        ``_key("BTC-USD", "2026-08-24") == "BTC-USD|2026-08-24"``.
    """
    return f"{ticker}|{date_str}"


def get_close(ticker: str, date_str=None) -> "float | None":
    """
    Daily close via the multi-source :mod:`core.price_client`.

    Behavior is identical to the original implementation: returns the daily
    close for ``ticker`` on ``date_str`` (default = today, Asia/Shanghai),
    falling back to the most recent trading day for future / weekend dates.
    Returns ``None`` on any failure (invalid ticker, network down, etc.).
    """
    return price_client.get_close(ticker, date_str)


def clear_cache() -> None:
    """For tests. Clears the shared in-process cache."""
    price_client.clear_cache()


__all__ = ["get_close", "_key", "_cache", "clear_cache"]
