"""
Ticker mapping: TradingView ticker → yfinance ticker.

TradingView uses symbols like SPX, DXY, BRN1! that yfinance cannot parse.
This module provides a static mapping + helpers to translate both directions.
Unknown tickers are passed through (yfinance will raise if invalid).
"""
from __future__ import annotations

# Static mapping TV → yfinance
# Source: well-known indices/futures/pairs commonly used in TradingView news
_TV_TO_YF: dict[str, str] = {
    # US indices
    "SPX": "^GSPC",          # S&P 500
    "IXIC": "^IXIC",         # NASDAQ Composite
    "DJI": "^DJI",           # Dow Jones Industrial
    # Crypto
    "BTCUSD": "BTC-USD",
    "ETHUSD": "ETH-USD",
    # Commodities futures
    "GOLD": "GC=F",          # Gold futures
    "CL1!": "CL=F",          # WTI Crude
    "BRN1!": "BZ=F",         # Brent Crude
    # FX / indices
    "DXY": "DX-Y.NYB",       # US Dollar Index
    "US10Y": "^TNX",          # 10Y Treasury yield
    "USDJPY": "JPY=X",
    "EURUSD": "EURUSD=X",
    # Asia
    "NI225": "^N225",         # Nikkei
    "HSI": "^HSI",            # Hang Seng
}

# Build reverse map (yfinance → TV) once
_YF_TO_TV: dict[str, str] = {v: k for k, v in _TV_TO_YF.items()}

_CRYPTO_BASES: frozenset[str] = frozenset({
    "BTC", "ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "AVAX", "MATIC",
    "DOT", "TRX", "LINK", "UNI", "LTC", "ATOM", "ETC", "BCH", "XLM",
    "NEAR", "APT", "FIL", "ARB", "OP", "TON", "SHIB", "PEPE", "ICP",
})


def tv_to_yfinance(tv_ticker: str) -> str:
    """Map TradingView ticker → yfinance ticker. Unknown → pass-through."""
    if not tv_ticker:
        return ""
    return _TV_TO_YF.get(tv_ticker.strip().upper(), tv_ticker.strip())


def canonical_ticker(ticker: str) -> str:
    """Collapse equivalent TradingView/yfinance symbols to one identity."""
    if not ticker:
        return ""
    raw = ticker.strip().upper()
    mapped = _TV_TO_YF.get(raw, raw)
    if mapped in _YF_TO_TV:
        return mapped
    if raw in _CRYPTO_BASES:
        return f"{raw}-USD"
    if raw.endswith("-USD") and raw[:-4] in _CRYPTO_BASES:
        return raw
    if raw.endswith("USD") and raw[:-3] in _CRYPTO_BASES:
        return f"{raw[:-3]}-USD"
    return mapped


def yfinance_to_tv(yf_ticker: str) -> str:
    """Map yfinance ticker → TradingView original. Unknown → pass-through."""
    if not yf_ticker:
        return ""
    return _YF_TO_TV.get(yf_ticker.strip(), yf_ticker.strip())


def known_tv_tickers() -> list[str]:
    """Sorted list of all known TV tickers. Used for AI prompt hint."""
    return sorted(_TV_TO_YF.keys())


def is_known_tv(tv_ticker: str) -> bool:
    """True if TV ticker is in static mapping table."""
    return bool(tv_ticker) and tv_ticker.strip().upper() in _TV_TO_YF
