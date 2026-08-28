"""Shared timezone helpers for date-based trading state."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Optional


SHANGHAI_TZ = timezone(timedelta(hours=8))


def today_shanghai(timestamp: Optional[float] = None) -> str:
    """Return the calendar date in Asia/Shanghai (YYYY-MM-DD).

    ``timestamp`` is injectable for boundary tests.  The conversion is
    explicit, so it remains correct whether the host process runs in UTC or
    already uses Asia/Shanghai; no second manual ``+8h`` is applied.
    """
    value = time.time() if timestamp is None else timestamp
    return datetime.fromtimestamp(value, tz=SHANGHAI_TZ).strftime("%Y-%m-%d")


def timestamp_shanghai(date_str: str, hour: int = 0, minute: int = 0,
                       second: int = 0) -> int:
    """Convert an Asia/Shanghai calendar date/time to a Unix timestamp."""
    value = datetime.strptime(date_str, "%Y-%m-%d").replace(
        hour=hour, minute=minute, second=second, microsecond=0, tzinfo=SHANGHAI_TZ,
    )
    return int(value.timestamp())
