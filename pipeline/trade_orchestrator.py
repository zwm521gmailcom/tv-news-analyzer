"""
Trade Orchestrator — 串接 Advisor + Executor + Closer + Summarizer
"""
from __future__ import annotations

import logging
import threading

from pipeline import trade_advisor, trade_executor, trade_closer, trade_summarizer, trade_reconciler
from core.risk_guard import is_ai_paused

logger = logging.getLogger(__name__)


async def _run_with_lock(lock: threading.Lock, runner, *args, **kwargs) -> dict:
    """Run one cycle at a time across scheduler and Flask event loops."""
    if not lock.acquire(blocking=False):
        return {"ok": False, "error": "already_running"}
    try:
        return await runner(*args, **kwargs)
    finally:
        lock.release()


_daily_lock = threading.Lock()
_review_lock = threading.Lock()


async def _run_daily_cycle_unlocked(
    decision_date: str = None,
    as_of_date: str = None,
    event_timestamp: int = None,
) -> dict:
    """
    04:01 跑：Advisor → 决策同步 → Executor
    """
    if is_ai_paused():
        return {"ok": False, "error": "AI_PAUSED", "phase": "advisor"}

    # 1. Advisor
    if as_of_date or event_timestamp is not None:
        advisor_result = await trade_advisor.run_advisor(
            decision_date=decision_date,
            as_of_date=as_of_date,
            decision_timestamp=event_timestamp,
        )
    else:
        advisor_result = await trade_advisor.run_advisor(decision_date=decision_date)
    if not advisor_result.get("ok"):
        return {
            "ok": False, "phase": "advisor",
            "error": advisor_result.get("error", "advisor_failed"),
        }

    # 2. 先按 Advisor 本轮持仓建议同步 close。hold 是 no-op，不能被
    # horizon 或其他周期的自动判断覆盖。关闭旧仓后再执行新开仓，避免
    # 同一 ticker 在同一轮形成错误的重复暴露。
    execution_date = advisor_result.get("decision_date") or decision_date
    reconcile_result = await trade_reconciler.reconcile_holding_advice(
        advisor_result.get("holdings_advice", []),
        decision_date=execution_date,
        event_timestamp=event_timestamp,
    )

    # 3. Executor (紧跟决策同步)。必须复用 Advisor 本轮日期，防止服务重启
    # 时把历史 pending recommendation 当成新交易。
    if event_timestamp is not None:
        executor_result = await trade_executor.run_executor(
            decision_date=execution_date,
            execution_timestamp=event_timestamp,
        )
    else:
        executor_result = await trade_executor.run_executor(decision_date=execution_date)
    if not executor_result.get("ok"):
        return {
            "ok": False, "phase": "executor",
            "error": executor_result.get("error", "executor_failed"),
            "advisor_wrote": advisor_result.get("wrote"),
        }

    return {
        "ok": bool(reconcile_result.get("ok", False) and executor_result.get("ok", False)),
        "phase": "daily_cycle",
        "advisor": {
            "wrote": advisor_result.get("wrote", 0),
            "recommendations": len(advisor_result.get("recommendations", [])),
            "holdings_advice": len(advisor_result.get("holdings_advice", [])),
        },
        "executor": {
            "total": executor_result.get("total", 0),
            "executed": executor_result.get("executed", 0),
            "skipped": executor_result.get("skipped", 0),
            "failed": executor_result.get("failed", 0),
        },
        "reconciliation": {
            "received": reconcile_result.get("received", 0),
            "held": reconcile_result.get("held", 0),
            "closed": reconcile_result.get("closed", 0),
            "ignored": reconcile_result.get("ignored", 0),
            "skipped": reconcile_result.get("skipped", 0),
            "errors": reconcile_result.get("errors", 0),
            "details": reconcile_result.get("details", []),
        },
    }


async def run_daily_cycle(decision_date: str = None, as_of_date: str = None,
                          event_timestamp: int = None) -> dict:
    return await _run_with_lock(
        _daily_lock,
        _run_daily_cycle_unlocked,
        decision_date=decision_date,
        as_of_date=as_of_date,
        event_timestamp=event_timestamp,
    )


async def _run_review_cycle_unlocked(
    decision_date: str = None,
    review_date: str = None,
    as_of_date: str = None,
    event_timestamp: int = None,
) -> dict:
    """
    每 6h 跑：Closer (含 Review)
    """
    if review_date or as_of_date or event_timestamp is not None:
        result = await trade_closer.run_review_cycle(
            review_date=review_date,
            insights_as_of_date=as_of_date,
            event_timestamp=event_timestamp,
        )
    else:
        result = await trade_closer.run_review_cycle()
    return result


async def run_review_cycle(decision_date: str = None, review_date: str = None,
                           as_of_date: str = None, event_timestamp: int = None) -> dict:
    return await _run_with_lock(
        _review_lock,
        _run_review_cycle_unlocked,
        decision_date=decision_date,
        review_date=review_date,
        as_of_date=as_of_date,
        event_timestamp=event_timestamp,
    )
