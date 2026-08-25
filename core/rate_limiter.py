"""
Per-source HTTP rate limiter (v1.2.3+).

Public free APIs (CoinGecko, Frankfurter) have hard call-rate caps. Without
throttling, the v1.2.3 premium snapshot pipeline (94 tickers × 4 horizons ×
11 dates = 4136 fallback calls) triggers 429 Too Many Requests within the
first 30-60 seconds and silently drops most ``ma_300 / ma_400 / ma_500``
values.

This module is a minimal thread-safe per-source token bucket: each call
records ``now``, then the next call sleeps until ``min_interval`` has
elapsed since the previous call. Backed by a single lock per limiter (one
process, one global limiter per source — fine for our use case).

Usage::

    from core.rate_limiter import coingecko_throttle, binance_throttle

    def _fetch_coingecko(ticker, date_str):
        coingecko_throttle()
        # ... HTTP call ...
"""

from __future__ import annotations

import threading
import time
from typing import Dict


class _RateLimiter:
    """Thread-safe min-interval throttle. Each call sleeps if needed so that
    consecutive calls are at least ``min_interval_sec`` apart.
    """

    def __init__(self, min_interval_sec: float):
        self.min_interval = float(min_interval_sec)
        self._lock = threading.Lock()
        self._last_call_ts: float = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            wait_sec = self.min_interval - (now - self._last_call_ts)
            if wait_sec > 0:
                time.sleep(wait_sec)
            self._last_call_ts = time.monotonic()


# ── Per-source limiters ────────────────────────────────────────────────────
# Conservative intervals (lower than documented limits so we don't get 429
# during sustained runs). Tuned for ``build_premium_snapshot`` workload.
#
# CoinGecko public free tier: 10-30 calls/min (officially "no rate limit" but
# 429s kick in around 30/min sustained). 6.5s = ~9 calls/min — leaves room.
#
# Binance public REST: 1200 calls/min per IP (well above our ~100/min peak),
# but we still throttle lightly to be a good citizen.
#
# yfinance is a Python library, not an HTTP endpoint we control; if it
# rate-limits, the library's own retry/backoff handles it.
#
# Stooq / Frankfurter / Google Finance are unrestricted for our volume.
_LIMITERS: Dict[str, _RateLimiter] = {
    "coingecko": _RateLimiter(min_interval_sec=6.5),  # ~9 calls/min
    "binance":   _RateLimiter(min_interval_sec=0.10), # 600 calls/min cap
    "stooq":     _RateLimiter(min_interval_sec=1.0),  # 60 calls/min
    "frankfurter": _RateLimiter(min_interval_sec=1.0),
    "google":    _RateLimiter(min_interval_sec=2.0),  # be polite to scrape
}


def throttle(source: str) -> None:
    """Block until the next call to ``source`` is allowed.

    Cheap (single lock acquire) when no throttling is needed.
    """
    limiter = _LIMITERS.get(source)
    if limiter is not None:
        limiter.wait()


def coingecko_throttle() -> None:
    throttle("coingecko")


def binance_throttle() -> None:
    throttle("binance")


def stooq_throttle() -> None:
    throttle("stooq")


def frankfurter_throttle() -> None:
    throttle("frankfurter")


def google_throttle() -> None:
    throttle("google")


def reset_for_tests() -> None:
    """Reset all limiter clocks. Test-only — do not call from production code."""
    for lim in _LIMITERS.values():
        lim._last_call_ts = 0.0
