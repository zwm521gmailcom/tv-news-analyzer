"""Helpers for rebuilding missing premium snapshots from historical closes."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Mapping

from core.premium_calculator import compute_premium_snapshot_v2


PREMIUM_HORIZONS = (200, 300, 365, 400, 500)
PREMIUM_WINDOW = 5
MIN_WINDOW_POINTS = 5  # 40% of the 11-calendar-day window, rounded up


def _as_date(value) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value)[:10], "%Y-%m-%d").date()


def normalize_closes(closes: Mapping | list[tuple[object, float]]) -> dict[date, float]:
    """Normalize a date-to-close mapping or pair list and discard invalid values."""
    pairs = closes.items() if isinstance(closes, Mapping) else closes
    normalized: dict[date, float] = {}
    for raw_date, raw_price in pairs:
        try:
            price = float(raw_price)
            if price > 0:
                normalized[_as_date(raw_date)] = price
        except (TypeError, ValueError):
            continue
    return normalized


def compute_horizon_means(
    closes: Mapping | list[tuple[object, float]],
    end_date: date,
    horizons: tuple[int, ...] = PREMIUM_HORIZONS,
    window: int = PREMIUM_WINDOW,
) -> dict[int, float]:
    """Compute ±window calendar-day means for each requested horizon.

    A horizon is returned only when at least five valid daily closes exist in
    its window. This mirrors the existing premium calculator's 40% coverage
    rule without inventing prices for non-trading or unavailable dates.
    """
    normalized = normalize_closes(closes)
    result: dict[int, float] = {}
    for horizon in horizons:
        target = end_date - timedelta(days=horizon)
        values = [
            price for day, price in normalized.items()
            if target - timedelta(days=window) <= day <= target + timedelta(days=window)
        ]
        if len(values) >= max(MIN_WINDOW_POINTS, int((2 * window + 1) * 0.4) + 1):
            result[horizon] = sum(values) / len(values)
    return result


def build_snapshot_from_closes(
    ticker: str,
    category: str,
    closes: Mapping | list[tuple[object, float]],
    end_date: date,
    source: str,
) -> dict | None:
    """Build a premium row from one source's daily closes.

    Current price is the latest close on or before ``end_date``. Newer assets
    may produce a partial snapshot when only a shorter horizon is available.
    """
    normalized = normalize_closes(closes)
    current_days = [day for day in normalized if day <= end_date]
    if not current_days:
        return None
    current_price = normalized[max(current_days)]
    mas = compute_horizon_means(normalized, end_date=end_date)
    if not mas:
        return None
    return compute_premium_snapshot_v2(
        ticker=ticker,
        category=category,
        current_price=current_price,
        mas=mas,
        source=source,
    )
