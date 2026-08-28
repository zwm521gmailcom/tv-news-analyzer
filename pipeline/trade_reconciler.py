"""Reconcile the latest Advisor holding decisions with paper positions."""

from __future__ import annotations

import logging
from typing import Optional

from core.price_client import get_close
from core.ticker_mapping import canonical_ticker
from core.time_utils import today_shanghai
from db.database import get_db
from pipeline.trade_closer import _close_position
from pipeline.trade_summarizer import summarize_position

logger = logging.getLogger(__name__)


async def _read_open_position(position_id: object) -> Optional[dict]:
    """Read exactly one open position; never fall back to ticker matching."""
    try:
        position_id = int(position_id)
    except (TypeError, ValueError):
        return None

    async with get_db() as db:
        cur = await db.execute(
            """SELECT id, decision_id, ticker, tv_ticker, direction,
                      entry_price, entry_date, quantity_usd, created_at
               FROM trade_positions
               WHERE id = ? AND current_status = 'open'""",
            (position_id,),
        )
        row = await cur.fetchone()
    return dict(row) if row else None


async def _mark_holding_decision(
    advice: dict,
    decision_date: str,
    status: str,
    position_id: object = None,
    error: Optional[str] = None,
) -> bool:
    """Mark the exact holding decision after its state transition.

    New rows carry their linked position in ``executed_position_id`` and the
    in-memory Advisor result carries the inserted decision id.  The fallback
    query keeps this compatible with callers that construct advice directly.
    """
    try:
        decision_id = advice.get("decision_id")
        try:
            decision_id = int(decision_id) if decision_id is not None else None
        except (TypeError, ValueError):
            decision_id = None

        async with get_db() as db:
            if decision_id is not None:
                cur = await db.execute(
                    """UPDATE trade_decisions
                       SET status=?, executed_position_id=?, execution_error=?
                       WHERE id=? AND decision_type='holding_advice'""",
                    (status, position_id, error, decision_id),
                )
            else:
                cur = await db.execute(
                    """UPDATE trade_decisions
                       SET status=?, execution_error=?
                       WHERE id = (
                           SELECT id FROM trade_decisions
                           WHERE decision_date=?
                             AND decision_type='holding_advice'
                             AND executed_position_id=?
                           ORDER BY created_at DESC, id DESC
                           LIMIT 1
                       )""",
                    (status, error, decision_date, position_id),
                )
            await db.commit()
            return cur.rowcount == 1
    except Exception as exc:
        logger.warning("mark holding decision failed: %s", exc)
        return False


async def reconcile_holding_advice(
    holdings_advice: list[dict] | None,
    decision_date: Optional[str] = None,
    event_timestamp: Optional[int] = None,
) -> dict:
    """Apply Advisor hold/close advice without inventing a new order.

    ``hold`` is deliberately a no-op. Only an explicit ``close`` for an
    existing position id can change state. Unknown actions and missing
    positions are recorded as skipped so malformed AI output cannot close a
    different position.
    """
    advice_rows = holdings_advice or []
    close_date = decision_date or today_shanghai()
    details: list[dict] = []
    closed = held = ignored = skipped = errors = 0

    for advice in advice_rows:
        if not isinstance(advice, dict):
            ignored += 1
            details.append({"action": "ignored", "reason": "invalid_advice"})
            continue

        action = str(advice.get("action") or "hold").strip().lower()
        position_id = advice.get("position_id")
        if action == "hold":
            position = await _read_open_position(position_id)
            if not position:
                skipped += 1
                await _mark_holding_decision(
                    advice, close_date, "skipped", position_id,
                    "position_not_open_or_not_found",
                )
                details.append({
                    "position_id": position_id,
                    "ticker": advice.get("ticker"),
                    "action": "skipped",
                    "reason": "position_not_open_or_not_found",
                })
                continue
            held += 1
            await _mark_holding_decision(advice, close_date, "executed", position_id)
            details.append({
                "position_id": position_id,
                "ticker": advice.get("ticker"),
                "action": "hold",
            })
            continue
        if action != "close":
            ignored += 1
            await _mark_holding_decision(
                advice, close_date, "skipped", position_id,
                f"unsupported_action:{action}",
            )
            details.append({
                "position_id": position_id,
                "ticker": advice.get("ticker"),
                "action": "ignored",
                "reason": f"unsupported_action:{action}",
            })
            continue

        position = await _read_open_position(position_id)
        if not position:
            skipped += 1
            await _mark_holding_decision(
                advice, close_date, "skipped", position_id,
                "position_not_open_or_not_found",
            )
            details.append({
                "position_id": position_id,
                "ticker": advice.get("ticker"),
                "action": "skipped",
                "reason": "position_not_open_or_not_found",
            })
            continue

        ticker = canonical_ticker(position["ticker"])
        try:
            current_price = get_close(ticker, close_date)
        except Exception as exc:
            current_price = None
            logger.warning("Advisor close price failed for position #%s: %s", position["id"], exc)
        if current_price is None or current_price <= 0:
            errors += 1
            await _mark_holding_decision(
                advice, close_date, "failed", position_id,
                "price_unavailable",
            )
            details.append({
                "position_id": position["id"],
                "ticker": ticker,
                "action": "error",
                "reason": "price_unavailable",
            })
            continue

        reasoning = str(advice.get("reasoning") or "Advisor 明确要求平仓")
        reason = f"advisor_decision: {reasoning}"[:200]
        try:
            history_id = await _close_position(
                position,
                current_price,
                reason,
                exit_date=close_date,
                event_timestamp=event_timestamp,
            )
        except Exception as exc:
            errors += 1
            logger.error("Advisor close failed for position #%s: %s", position["id"], exc)
            await _mark_holding_decision(
                advice, close_date, "failed", position_id, str(exc),
            )
            details.append({
                "position_id": position["id"],
                "ticker": ticker,
                "action": "error",
                "reason": str(exc),
            })
            continue

        if history_id is None:
            skipped += 1
            await _mark_holding_decision(
                advice, close_date, "skipped", position_id,
                "position_closed_concurrently",
            )
            details.append({
                "position_id": position["id"],
                "ticker": ticker,
                "action": "skipped",
                "reason": "position_closed_concurrently",
            })
            continue

        closed += 1
        await _mark_holding_decision(advice, close_date, "executed", position_id)
        details.append({
            "position_id": position["id"],
            "ticker": ticker,
            "action": "closed",
            "reason": reason,
            "history_id": history_id,
        })
        try:
            await summarize_position(history_id)
        except Exception as exc:
            # Summary is enrichment; the Advisor close is already committed.
            logger.warning("Summarizer failed for Advisor close #%s: %s", history_id, exc)

    return {
        "ok": errors == 0,
        "received": len(advice_rows),
        "held": held,
        "closed": closed,
        "ignored": ignored,
        "skipped": skipped,
        "errors": errors,
        "details": details,
    }
