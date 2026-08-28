"""Historical replay for the AI paper-trading loop.

The replay uses stored period-insight snapshots as the information boundary
for each day.  It never deletes raw news or insight history; only the derived
trade-result tables are reset when the caller explicitly requests it.
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import Optional

from core.time_utils import timestamp_shanghai
from db.database import get_db


REPLAY_PERIODS = frozenset(("daily", "3day", "weekly", "monthly"))
TRADE_RESULT_TABLES = (
    "trade_history",
    "trade_positions",
    "trade_decisions",
    "strategy_adjustments",
)


def select_replay_dates(
    available_by_date: dict[str, set[str]],
    start: Optional[str] = None,
    end: Optional[str] = None,
) -> list[str]:
    """Select dates with all four insight periods.

    Without an explicit range, use the latest contiguous complete run.  This
    avoids silently jumping over a missing calendar day while still replaying
    the most recent usable history.  Explicit ranges keep every complete date
    in the range and may contain gaps, which mirrors a day with no scheduled
    decision.
    """
    complete = sorted(
        day for day, periods in available_by_date.items()
        if REPLAY_PERIODS.issubset(set(periods))
    )
    if start or end:
        return [
            day for day in complete
            if (not start or day >= start) and (not end or day <= end)
        ]
    if not complete:
        return []

    selected = [complete[-1]]
    cursor = date.fromisoformat(complete[-1])
    for day in reversed(complete[:-1]):
        candidate = date.fromisoformat(day)
        if candidate != cursor - timedelta(days=1):
            break
        selected.append(day)
        cursor = candidate
    return list(reversed(selected))


async def available_replay_dates() -> dict[str, set[str]]:
    """Return period-insight coverage grouped by Asia/Shanghai news date."""
    grouped: dict[str, set[str]] = {}
    async with get_db() as db:
        cur = await db.execute(
            """SELECT period, date(period_end, 'unixepoch', '+8 hours') AS news_date
               FROM period_insights_history
               WHERE period IN ('daily', '3day', 'weekly', 'monthly')"""
        )
        for period, news_date in await cur.fetchall():
            if news_date:
                grouped.setdefault(news_date, set()).add(period)
    return grouped


async def reset_trade_state() -> dict:
    """Delete only derived trade-result rows, in child-to-parent order.

    This is intentionally separate from normal runtime code and is called by
    the replay command only after the user explicitly confirms the reset.
    Raw news and period-insight history are never touched.
    """
    deleted = {}
    async with get_db() as db:
        for table in TRADE_RESULT_TABLES:
            cur = await db.execute(f"DELETE FROM {table}")
            deleted[table] = cur.rowcount
        await db.commit()
    return {"deleted": deleted}


async def _trade_counts() -> dict[str, int]:
    counts = {}
    async with get_db() as db:
        for table in TRADE_RESULT_TABLES:
            cur = await db.execute(f"SELECT COUNT(*) FROM {table}")
            counts[table] = int((await cur.fetchone())[0])
    return counts


async def replay_trade_history(
    start: Optional[str] = None,
    end: Optional[str] = None,
    reset: bool = False,
    include_reflection: bool = True,
) -> dict:
    """Replay daily AI trading against historical snapshots and prices."""
    coverage = await available_replay_dates()
    dates = select_replay_dates(coverage, start=start, end=end)
    if not dates:
        return {
            "ok": False,
            "error": "no_complete_replay_dates",
            "available_dates": sorted(coverage),
        }

    reset_result = None
    if reset:
        reset_result = await reset_trade_state()

    from pipeline.trade_orchestrator import run_daily_cycle, run_review_cycle
    from pipeline.trade_reflector import run_reflection

    daily_results = []
    for replay_date in dates:
        daily_timestamp = timestamp_shanghai(replay_date, 4, 1)
        daily = await run_daily_cycle(
            decision_date=replay_date,
            as_of_date=replay_date,
            event_timestamp=daily_timestamp,
        )

        review_timestamp = timestamp_shanghai(replay_date, 23, 0)
        review = await run_review_cycle(
            review_date=replay_date,
            as_of_date=replay_date,
            event_timestamp=review_timestamp,
        )

        reflection = None
        if include_reflection:
            reflection = await run_reflection(
                adjustment_date=replay_date,
                as_of_date=replay_date,
                created_at=review_timestamp,
            )

        daily_results.append({
            "date": replay_date,
            "daily": daily,
            "review": review,
            "reflection": reflection,
        })

    counts = await _trade_counts()
    return {
        "ok": all(item["daily"].get("ok") for item in daily_results),
        "start": dates[0],
        "end": dates[-1],
        "dates": dates,
        "reset": reset_result,
        "days": daily_results,
        "counts": counts,
    }
