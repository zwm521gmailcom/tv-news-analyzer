"""
Trade Executor — AI 角色 2 (04:01-04:02)

读 trade_decisions WHERE status='pending' AND action='open'
→ 对每条 risk_guard.check + yfinance.get_close
→ 写 trade_positions + UPDATE decision status='executed'
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Optional

from db.database import get_db
from core.price_client import get_close
from core.risk_guard import check_recommendation, is_ai_paused
from core.ticker_mapping import canonical_ticker, yfinance_to_tv, tv_to_yfinance

logger = logging.getLogger(__name__)


def _now_date() -> str:
    """Asia/Shanghai 当前日期 (YYYY-MM-DD)"""
    return time.strftime("%Y-%m-%d", time.localtime(time.time() + 8 * 3600))


def _clamp_quantity(suggested: float, ticker_cumulative_open: float) -> float:
    """根据 risk limit clamp 推荐仓位"""
    from config import settings
    max_pos = float(getattr(settings, "MAX_POSITION_USD", 100))
    max_tic = float(getattr(settings, "MAX_TICKER_USD", 500))
    # 1. 单笔上限
    q = min(suggested, max_pos)
    # 2. ticker 累计上限（预留空间）
    room = max(0, max_tic - ticker_cumulative_open)
    q = min(q, room)
    # 3. 至少 $20 (避免太小)
    return max(20, q) if q >= 20 else 0.0


async def _read_pending_recommendations() -> list[dict]:
    """读 status='pending' AND action='open' 的 recommendations"""
    try:
        async with get_db() as db:
            cur = await db.execute(
                """SELECT id, decision_date, ticker, tv_ticker, direction, confidence,
                          horizon, reasoning, supporting_themes, supporting_news_ids, risks,
                          quantity_usd
                   FROM trade_decisions
                   WHERE decision_type='recommendation'
                     AND action='open'
                     AND direction IN ('long', 'short')
                     AND status='pending'
                   ORDER BY confidence DESC, id ASC"""
            )
            cols = [d[0] for d in cur.description]
            rows = await cur.fetchall()
        return [dict(zip(cols, r)) for r in rows]
    except Exception as e:
        logger.error("_read_pending_recommendations failed: %s", e)
        return []


async def _ticker_cumulative_open_usd(ticker: str) -> float:
    """某 ticker 当前 open positions 累计 USD"""
    try:
        target = canonical_ticker(ticker)
        async with get_db() as db:
            cur = await db.execute(
                """SELECT ticker, quantity_usd FROM trade_positions
                   WHERE current_status='open'"""
            )
            rows = await cur.fetchall()
        return sum(
            float(quantity or 0)
            for row_ticker, quantity in rows
            if canonical_ticker(row_ticker) == target
        )
    except Exception as e:
        logger.warning("_ticker_cumulative_open_usd failed: %s", e)
        return 0.0


async def _write_position(
    decision_id: int, ticker: str, tv_ticker: Optional[str],
    direction: str, entry_price: float, entry_date: str, quantity_usd: float,
) -> int:
    """写 trade_positions 返回 position_id"""
    async with get_db() as db:
        cur = await db.execute(
            """INSERT INTO trade_positions
               (decision_id, ticker, tv_ticker, direction, entry_price, entry_date,
                quantity_usd, current_status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'open', ?)""",
            (
                decision_id, ticker, tv_ticker, direction, entry_price, entry_date,
                quantity_usd, int(time.time()),
            ),
        )
        await db.commit()
        return cur.lastrowid


async def _update_decision_status(decision_id: int, status: str, position_id: Optional[int] = None, error: Optional[str] = None) -> None:
    async with get_db() as db:
        if position_id is not None and status == "executed":
            await db.execute(
                """UPDATE trade_decisions
                   SET status=?, executed_position_id=?, execution_error=NULL
                   WHERE id=?""",
                (status, position_id, decision_id),
            )
        else:
            await db.execute(
                """UPDATE trade_decisions
                   SET status=?, execution_error=?
                   WHERE id=?""",
                (status, error, decision_id),
            )
        await db.commit()


async def execute_one(decision_row: dict) -> dict:
    """
    执行单条 recommendation。
    Returns: {"decision_id", "status", "position_id"?, "error"?}
    """
    decision_id = decision_row["id"]
    ticker = canonical_ticker(decision_row["ticker"])
    direction = decision_row["direction"]
    tv_ticker = decision_row.get("tv_ticker") or yfinance_to_tv(ticker)
    horizon = decision_row.get("horizon", "daily")

    # 1. AI paused?
    if is_ai_paused():
        await _update_decision_status(decision_id, "skipped", error="AI_PAUSED")
        return {"decision_id": decision_id, "status": "skipped", "error": "AI_PAUSED"}

    # 2. 计算 quantity (clamp by risk guard)
    suggested = float(decision_row.get("quantity_usd") or 0)
    if suggested <= 0:
        # fallback from decision JSON: 解析 supporting_themes 等 (不直接含 qty)
        # 默认 $100
        suggested = 100.0

    cum = await _ticker_cumulative_open_usd(ticker)
    qty = _clamp_quantity(suggested, cum)
    if qty <= 0:
        await _update_decision_status(decision_id, "skipped", error=f"仓位太小 ${suggested} < 20")
        return {"decision_id": decision_id, "status": "skipped", "error": "quantity_too_small"}

    # 3. Risk guard check
    allow, reason = check_recommendation(ticker, qty, horizon)
    if not allow:
        await _update_decision_status(decision_id, "skipped", error=reason)
        return {"decision_id": decision_id, "status": "skipped", "error": reason}

    # 4. yfinance get close
    #    AI 有时返回 TV 风格 ticker (US10Y/BTCUSD)，加一个 TV→yfinance fallback
    entry_date = _now_date()
    entry_price = get_close(ticker, entry_date)
    if (entry_price is None or entry_price <= 0) and ticker != tv_to_yfinance(ticker):
        # AI 给了 TV 风格，尝试映射到 yfinance 风格
        mapped = tv_to_yfinance(ticker)
        if mapped and mapped != ticker:
            logger.info("executor: retry yfinance with mapped ticker %s → %s", ticker, mapped)
            entry_price = get_close(mapped, entry_date)
            if entry_price is not None and entry_price > 0:
                # 用 yfinance 风格的 ticker 写库
                ticker = mapped
                tv_ticker = tv_ticker or yfinance_to_tv(mapped)
    if entry_price is None or entry_price <= 0:
        await _update_decision_status(decision_id, "failed", error=f"yfinance_no_price:{ticker}")
        return {"decision_id": decision_id, "status": "failed", "error": f"yfinance_no_price:{ticker}"}

    # 5. 写 position
    try:
        position_id = await _write_position(
            decision_id, ticker, tv_ticker, direction, entry_price, entry_date, qty
        )
    except Exception as e:
        await _update_decision_status(decision_id, "failed", error=f"db_write_failed:{e}")
        return {"decision_id": decision_id, "status": "failed", "error": str(e)}

    # 6. UPDATE decision
    await _update_decision_status(decision_id, "executed", position_id=position_id)

    return {
        "decision_id": decision_id,
        "status": "executed",
        "position_id": position_id,
        "ticker": ticker,
        "direction": direction,
        "entry_price": entry_price,
        "quantity_usd": qty,
    }


async def run_executor() -> dict:
    """
    Executor 主入口。
    Returns: {"ok": bool, "total": N, "executed": M, "skipped": K, "failed": F, "details": [...]}
    """
    if is_ai_paused():
        return {"ok": False, "error": "AI_PAUSED", "total": 0, "executed": 0, "skipped": 0, "failed": 0}

    recs = await _read_pending_recommendations()
    if not recs:
        return {"ok": True, "total": 0, "executed": 0, "skipped": 0, "failed": 0, "details": []}

    results = []
    n_exec = n_skip = n_fail = 0
    for rec in recs:
        r = await execute_one(rec)
        results.append(r)
        if r["status"] == "executed":
            n_exec += 1
        elif r["status"] == "skipped":
            n_skip += 1
        else:
            n_fail += 1

    return {
        "ok": True,
        "total": len(recs),
        "executed": n_exec,
        "skipped": n_skip,
        "failed": n_fail,
        "details": results,
    }
