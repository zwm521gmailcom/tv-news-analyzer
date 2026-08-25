"""
Trade Closer — AI 角色 3 (每 6h 跑)

读 open positions + 最新 4 period insight
→ AI 评估每个 position (hold / close)
→ 持仓到期 / 强平条件 → 强制 close
→ 写 trade_history + UPDATE position
→ 触发 Summarizer
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Optional

from db.database import get_db
from core.price_client import get_close
from core.risk_guard import is_ai_paused
from core.ticker_mapping import canonical_ticker
from pipeline.global_narrative import _minimax_request, _extract_json
from pipeline.period_insights import get_period_insight, PERIODS
from pipeline.trade_summarizer import summarize_position

logger = logging.getLogger(__name__)


# ── 强制平仓条件 ──────────────────────────────────────────

HORIZON_DAYS = {"daily": 1, "3day": 3, "weekly": 7, "monthly": 30}
# 注意: 浮盈/止损阈值已改为 horizon-aware (v1.2.2+), 见 config.settings.PROFIT_LOCK_BY_HORIZON / STOP_LOSS_BY_HORIZON


def _horizon_thresholds(horizon: str) -> tuple[float, float]:
    """Returns (profit_lock_pct, stop_loss_pct) for the given horizon.
    Falls back to (20.0, -10.0) for unknown horizon.
    """
    from config import settings
    profit_map = getattr(settings, "PROFIT_LOCK_BY_HORIZON", {}) or {}
    loss_map = getattr(settings, "STOP_LOSS_BY_HORIZON", {}) or {}
    profit_lock = float(profit_map.get(horizon, 20.0))
    stop_loss = float(loss_map.get(horizon, -10.0))
    return profit_lock, stop_loss


def _now_date() -> str:
    return time.strftime("%Y-%m-%d", time.localtime(time.time() + 8 * 3600))


def _days_held(entry_date: str) -> int:
    try:
        d1 = datetime.strptime(entry_date, "%Y-%m-%d")
        d2 = datetime.strptime(_now_date(), "%Y-%m-%d")
        return (d2 - d1).days
    except Exception:
        return 0


def _unrealized_pnl_pct(direction: str, entry_price: float, current_price: float) -> float:
    if entry_price <= 0:
        return 0.0
    if direction == "long":
        return (current_price - entry_price) / entry_price * 100
    else:  # short
        return (entry_price - current_price) / entry_price * 100


def _should_force_close(position: dict, current_price: float) -> tuple[bool, str]:
    """硬条件: 不需要 AI 决定，直接 close (v1.2.2+: horizon-aware)"""
    horizon = position.get("horizon") or "daily"
    days = _days_held(position["entry_date"])
    if days >= HORIZON_DAYS.get(horizon, 1):
        return True, f"持仓 {days}d ≥ horizon={horizon} ({HORIZON_DAYS.get(horizon, 1)}d)"

    profit_lock, stop_loss = _horizon_thresholds(horizon)
    pnl_pct = _unrealized_pnl_pct(position["direction"], position["entry_price"], current_price)
    if pnl_pct >= profit_lock:
        return True, f"浮盈 {pnl_pct:.1f}% ≥ {profit_lock}%（{horizon}锁利），锁利"
    if pnl_pct <= stop_loss:
        return True, f"浮亏 {pnl_pct:.1f}% ≤ {stop_loss}%（{horizon}止损），止损"

    return False, ""


# ── 读 open positions ───────────────────────────────────────

async def _read_open_positions_with_horizon() -> list[dict]:
    """读 open positions + 推断 horizon (从 decision 或默认值)"""
    try:
        async with get_db() as db:
            cur = await db.execute(
                """SELECT p.id, p.decision_id, p.ticker, p.tv_ticker, p.direction,
                          p.entry_price, p.entry_date, p.quantity_usd, p.created_at,
                          d.horizon
                   FROM trade_positions p
                   LEFT JOIN trade_decisions d ON d.id = p.decision_id
                   WHERE p.current_status='open'
                   ORDER BY p.created_at ASC"""
            )
            cols = [d[0] for d in cur.description]
            rows = await cur.fetchall()
        return [dict(zip(cols, r)) for r in rows]
    except Exception as e:
        logger.error("_read_open_positions_with_horizon failed: %s", e)
        return []


# ── AI 评估 ─────────────────────────────────────────────

def _build_closer_prompt(positions_with_price: list[dict], insights_ctx: dict) -> str:
    pos_lines = []
    for p in positions_with_price:
        pnl_pct = _unrealized_pnl_pct(p["direction"], p["entry_price"], p["current_price"])
        pos_lines.append(
            f"- id={p['id']} | {p['ticker']} {p['direction']} | "
            f"entry=${p['entry_price']:.2f} @ {p['entry_date']} | "
            f"now=${p['current_price']:.2f} | pnl_pct={pnl_pct:+.1f}% | "
            f"horizon={p.get('horizon', 'daily')}"
        )

    ins_lines = []
    for period in ["daily", "3day", "weekly", "monthly"]:
        if period not in insights_ctx:
            continue
        d = insights_ctx[period]
        ins_lines.append(f"- {PERIODS[period]['label']} ({d['news_count']} 条, {d['trend']}): {d['summary'][:200]}")

    return f"""你是 AI 自主交易代理的 Closer。对每个 open position 评估：hold / close / trim。

【硬规则】
1. AI 看到的是最新 4 period insight（已经包含时间戳）
2. 引用具体数字/价格时，锚定到具体新闻时间
3. 持仓 <= 2 天：除非有强反转信号，否则 hold
4. 持仓接近 horizon（如 daily=1d, 3day=3d, weekly=7d, monthly=30d）：倾向 close
5. 浮盈 > 20% 或 浮亏 < -10%：自动 close（无需你决定）
6. close 决策需要明确"为什么"，什么事件触发了逻辑反转

【当前 Open Positions】
{chr(10).join(pos_lines) if pos_lines else '（无）'}

【最新 4 Period Insight 摘要】
{chr(10).join(ins_lines) if ins_lines else '（暂无）'}

【输出格式】严格 JSON：
{{
  "reviews": [
    {{
      "position_id": 42,
      "ticker": "BTC-USD",
      "current_price": 78200,
      "unrealized_pnl_pct": 5.2,
      "action": "hold" | "close" | "trim",
      "confidence": 0.85,
      "reasoning": "持仓 3 天盈利 5%，3day insight 仍支撑 long 逻辑"
    }}
  ]
}}

【要求】
- 每个 open position 必须有 1 条 review
- action='close' 必须有具体理由（什么事件触发了反转）
- 只输出 JSON，不要其他文字"""


async def _ai_review(positions_with_price: list[dict], insights_ctx: dict) -> dict:
    """AI 评估每个 open position"""
    prompt = _build_closer_prompt(positions_with_price, insights_ctx)
    try:
        raw = await _minimax_request(prompt, max_tokens=3000, temperature=0.3, timeout=120)
    except Exception as e:
        logger.error("Closer AI call failed: %s", e)
        return {}
    parsed = _extract_json(raw)
    if not isinstance(parsed, dict):
        logger.warning("Closer parse failed. raw preview: %s", raw[:200])
        return {}
    return parsed


# ── 平仓执行 ─────────────────────────────────────────────

async def _close_position(
    position: dict, current_price: float, reason: str
) -> int:
    """写 trade_history + UPDATE trade_positions → closed。返回 history position_id (= position_id)"""
    direction = position["direction"]
    entry_price = float(position["entry_price"])
    qty = float(position["quantity_usd"])
    if direction == "long":
        pnl = (current_price - entry_price) * (qty / entry_price)
    else:
        pnl = (entry_price - current_price) * (qty / entry_price)
    pnl_pct = _unrealized_pnl_pct(direction, entry_price, current_price)
    held_days = _days_held(position["entry_date"])
    exit_date = _now_date()

    async with get_db() as db:
        # 1. 写 trade_history
        await db.execute(
            """INSERT OR REPLACE INTO trade_history
               (position_id, ticker, direction, entry_price, exit_price,
                entry_date, exit_date, quantity_usd, realized_pnl, realized_pnl_pct,
                held_days, generated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                position["id"], position["ticker"], direction, entry_price, current_price,
                position["entry_date"], exit_date, qty, pnl, pnl_pct, held_days,
                int(time.time()),
            ),
        )
        # 2. UPDATE trade_positions
        await db.execute(
            """UPDATE trade_positions
               SET current_status='closed', exit_price=?, exit_date=?, exit_reason=?,
                   realized_pnl=?, realized_pnl_pct=?, closed_at=?
               WHERE id=?""",
            (current_price, exit_date, reason, pnl, pnl_pct, int(time.time()), position["id"]),
        )
        # 3. 找最近一条对应 decision 标 executed 已平仓
        if position.get("decision_id"):
            # 不修改 decision 状态（它已经是 executed）
            pass
        await db.commit()
    return position["id"]


# ── 主入口 ────────────────────────────────────────────────

async def run_review_cycle() -> dict:
    """
    每 6h 跑的 review + close cycle。
    Returns: {"ok", "open_count", "reviewed", "closed", "details"}
    """
    if is_ai_paused():
        return {"ok": False, "error": "AI_PAUSED", "open_count": 0, "reviewed": 0, "closed": 0}

    positions = await _read_open_positions_with_horizon()
    if not positions:
        return {"ok": True, "open_count": 0, "reviewed": 0, "closed": 0, "details": []}

    # 1. 拉当前价
    positions_with_price = []
    skipped_position_ids = []
    for p in positions:
        # Legacy positions may still contain ETH / ETHUSD.  Normalize before
        # routing to price_client so crypto fallback sources can resolve them.
        lookup_ticker = canonical_ticker(p["ticker"])
        cur_price = get_close(lookup_ticker, _now_date())
        if cur_price is None or cur_price <= 0:
            # 缺价时保留 open，但必须让调度器和 UI 看见降级状态。
            logger.warning("Closer: no price for %s, skip", p["ticker"])
            skipped_position_ids.append(p["id"])
            continue
        p["current_price"] = cur_price
        positions_with_price.append(p)

    if not positions_with_price:
        return {
            "ok": False,
            "error": "price_unavailable",
            "open_count": len(positions),
            "reviewed": 0,
            "closed": 0,
            "skipped_position_ids": skipped_position_ids,
            "details": [],
        }

    # 2. 拉最新 4 period insight (advisor 已经用过缓存)
    insights_ctx = {}
    for period in ["daily", "3day", "weekly", "monthly"]:
        try:
            ins = await get_period_insight(period, force_regenerate=False)
            if ins.get("ok"):
                insights_ctx[period] = {
                    "summary": ins.get("summary", "")[:400],
                    "trend": ins.get("trend", "mixed"),
                    "news_count": ins.get("news_count", 0),
                }
        except Exception:
            pass

    # 3. AI 评估
    ai_result = await _ai_review(positions_with_price, insights_ctx)
    ai_review_failed = (
        not isinstance(ai_result, dict)
        or not isinstance(ai_result.get("reviews"), list)
        or not ai_result.get("reviews")
    )
    reviews_by_id = {
        r.get("position_id"): r
        for r in (ai_result.get("reviews", []) if isinstance(ai_result, dict) else [])
        if isinstance(r, dict)
    }

    # 4. 合并: AI 评估 + 硬条件 + 写 trade_history
    results = []
    n_closed = 0
    for p in positions_with_price:
        pid = p["id"]
        ai_review = reviews_by_id.get(pid, {})
        ai_action = ai_review.get("action", "hold")
        ai_reason = ai_review.get("reasoning", "")

        # 检查硬条件（更优先）
        force, force_reason = _should_force_close(p, p["current_price"])
        if force:
            final_action = "close"
            final_reason = force_reason
        elif ai_action == "close":
            final_action = "close"
            final_reason = ai_reason or "AI 评估"
        else:
            final_action = "hold"  # 不需要任何操作
            results.append({
                "position_id": pid, "ticker": p["ticker"],
                "action": "hold", "reason": ai_reason[:80],
            })
            continue

        # 执行 close
        if final_action == "close":
            try:
                history_pid = await _close_position(p, p["current_price"], final_reason[:100])
                n_closed += 1
                results.append({
                    "position_id": pid, "ticker": p["ticker"],
                    "action": "closed", "reason": final_reason[:80],
                    "history_id": history_pid,
                })
                # 异步触发 Summarizer (不 await 阻塞)
                try:
                    await summarize_position(history_pid)
                except Exception as e:
                    logger.warning("Summarizer failed for position %d: %s", history_pid, e)
            except Exception as e:
                logger.error("Close position %d failed: %s", pid, e)
                results.append({
                    "position_id": pid, "ticker": p["ticker"],
                    "action": "error", "error": str(e),
                })

    degraded_error = "ai_review_failed" if ai_review_failed else ("price_unavailable" if skipped_position_ids else None)
    return {
        "ok": not skipped_position_ids and not ai_review_failed,
        **({"error": degraded_error} if degraded_error else {}),
        **({"skipped_position_ids": skipped_position_ids} if skipped_position_ids else {}),
        "open_count": len(positions),
        "reviewed": len(positions_with_price),
        "closed": n_closed,
        "details": results,
    }
