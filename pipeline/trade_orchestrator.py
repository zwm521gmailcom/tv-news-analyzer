"""
Trade Orchestrator — 串接 Advisor + Executor + Closer + Summarizer
"""
from __future__ import annotations

import logging
import threading

from pipeline import trade_advisor, trade_executor, trade_closer, trade_summarizer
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


async def _run_daily_cycle_unlocked(decision_date: str = None) -> dict:
    """
    04:01 跑：Advisor → Executor
    """
    if is_ai_paused():
        return {"ok": False, "error": "AI_PAUSED", "phase": "advisor"}

    # 1. Advisor
    advisor_result = await trade_advisor.run_advisor(decision_date=decision_date)
    if not advisor_result.get("ok"):
        return {
            "ok": False, "phase": "advisor",
            "error": advisor_result.get("error", "advisor_failed"),
        }

    # 2. Executor (紧跟 Advisor)
    executor_result = await trade_executor.run_executor()
    if not executor_result.get("ok"):
        return {
            "ok": False, "phase": "executor",
            "error": executor_result.get("error", "executor_failed"),
            "advisor_wrote": advisor_result.get("wrote"),
        }

    return {
        "ok": True,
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
    }


async def run_daily_cycle(decision_date: str = None) -> dict:
    return await _run_with_lock(_daily_lock, _run_daily_cycle_unlocked, decision_date=decision_date)


async def _run_review_cycle_unlocked(decision_date: str = None) -> dict:
    """
    每 6h 跑：Closer (含 Review)
    """
    result = await trade_closer.run_review_cycle()
    return result


async def run_review_cycle(decision_date: str = None) -> dict:
    return await _run_with_lock(_review_lock, _run_review_cycle_unlocked, decision_date=decision_date)
