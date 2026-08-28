"""
Trade Reflector — AI 角色 5 (每日 23:00)

读过去 30 天所有 trade_history.summary
→ 计算胜率/平均 pnl/best_tag/worst_tag
→ AI 写 adjustments (avoid_tag / prefer_tag / increase_size / decrease_size / tighten_stop / widen_stop)
→ INSERT strategy_adjustments
"""
from __future__ import annotations

import json
import logging
import threading
import time
from collections import defaultdict
from typing import Optional

from db.database import get_db
from pipeline.global_narrative import _minimax_request, _extract_json
from core.time_utils import today_shanghai

logger = logging.getLogger(__name__)

_LOOKBACK_DAYS = 30
_reflection_lock = threading.Lock()


async def _read_recent_trades(days: int = _LOOKBACK_DAYS,
                              as_of_date: Optional[str] = None) -> list[dict]:
    """读过去 N 天所有 trade_history (含 summary)"""
    try:
        async with get_db() as db:
            if as_of_date:
                cur = await db.execute(
                    """SELECT position_id, ticker, direction, entry_date, exit_date,
                              held_days, realized_pnl, realized_pnl_pct,
                              summary, what_worked, what_didnt, logic_accuracy, tags
                       FROM trade_history
                       WHERE exit_date >= date(?, '-{} days') AND exit_date <= ?
                       ORDER BY exit_date DESC""".format(days),
                    (as_of_date, as_of_date),
                )
            else:
                cur = await db.execute(
                    """SELECT position_id, ticker, direction, entry_date, exit_date,
                              held_days, realized_pnl, realized_pnl_pct,
                              summary, what_worked, what_didnt, logic_accuracy, tags
                       FROM trade_history
                       WHERE exit_date >= date('now', '-{} days')
                       ORDER BY exit_date DESC""".format(days)
                )
            cols = [d[0] for d in cur.description]
            rows = await cur.fetchall()
        result = []
        for r in rows:
            d = dict(zip(cols, r))
            for jk in ("what_worked", "what_didnt", "tags"):
                if d.get(jk):
                    try:
                        d[jk] = json.loads(d[jk])
                    except Exception:
                        d[jk] = []
            result.append(d)
        return result
    except Exception as e:
        logger.error("_read_recent_trades failed: %s", e)
        return []


def _compute_stats(trades: list[dict]) -> dict:
    """算胜率/平均 pnl/best_tag/worst_tag"""
    if not trades:
        return {
            "total": 0, "win_rate": 0.0, "avg_pnl": 0.0, "avg_pnl_pct": 0.0,
            "best_tag": None, "worst_tag": None,
        }

    n = len(trades)
    wins = sum(1 for t in trades if t.get("realized_pnl", 0) > 0)
    avg_pnl = sum(t.get("realized_pnl", 0) for t in trades) / n
    avg_pnl_pct = sum(t.get("realized_pnl_pct", 0) for t in trades) / n

    # 按 tag 统计胜率
    tag_pnl: dict[str, list[float]] = defaultdict(list)
    for t in trades:
        for tag in t.get("tags") or []:
            tag_pnl[tag].append(t.get("realized_pnl", 0))

    tag_win_rate = {}
    for tag, pnls in tag_pnl.items():
        if len(pnls) < 2:
            continue  # 样本太少
        wins_t = sum(1 for p in pnls if p > 0)
        tag_win_rate[tag] = wins_t / len(pnls)

    best_tag = max(tag_win_rate.items(), key=lambda x: x[1], default=(None, 0))[0] if tag_win_rate else None
    worst_tag = min(tag_win_rate.items(), key=lambda x: x[1], default=(None, 0))[0] if tag_win_rate else None

    return {
        "total": n,
        "win_rate": wins / n,
        "avg_pnl": avg_pnl,
        "avg_pnl_pct": avg_pnl_pct,
        "best_tag": best_tag,
        "worst_tag": worst_tag,
        "tag_stats": {t: {"count": len(pnls), "win_rate": sum(1 for p in pnls if p > 0) / len(pnls), "avg_pnl": sum(pnls) / len(pnls)} for t, pnls in tag_pnl.items() if len(pnls) >= 2},
    }


def _build_reflector_prompt(stats: dict, trades: list[dict]) -> str:
    recent = trades[:8]  # 最多 8 笔详情
    lines = []
    for t in recent:
        themes = ", ".join(t.get("tags") or [])
        lines.append(
            f"- {t.get('ticker', '')} {t.get('direction', '')} | "
            f"pnl={t.get('realized_pnl', 0):+.0f} | tags=[{themes}]"
        )

    tag_lines = []
    for tag, st in stats.get("tag_stats", {}).items():
        tag_lines.append(
            f"  - {tag}: count={st['count']}, win_rate={st['win_rate']:.0%}, avg_pnl=${st['avg_pnl']:+.0f}"
        )

    return f"""你是 AI 自主交易代理的 Reflector。读过去 30 天所有交易，写自我反思 + 调整建议。

【统计】
- 总交易: {stats['total']} 笔
- 胜率: {stats['win_rate']:.0%}
- 平均 pnl: ${stats['avg_pnl']:+.0f}
- 平均 pnl%: {stats['avg_pnl_pct']:+.1f}%
- best_tag (胜率最高): {stats['best_tag'] or 'N/A'}
- worst_tag (胜率最低): {stats['worst_tag'] or 'N/A'}

【按 tag 细分】(样本 >= 2)
{chr(10).join(tag_lines) if tag_lines else '（样本不足）'}

【最近 8 笔明细】
{chr(10).join(lines) if lines else '（无）'}

【输出 JSON】
{{
  "adjustments": [
    {{
      "type": "prefer_tag" | "avoid_tag" | "increase_size" | "decrease_size" | "tighten_stop" | "widen_stop",
      "tag": "btc-3day",                  // avoid_tag/prefer_tag 必填；其他可空
      "weight": 0.8,                       // 0-1，调整力度
      "description": "BTC 3天 period 胜率 75%，下次加重推荐"
    }}
  ],
  "confidence_in_patterns": {{
    "btc-3day": 0.85,
    "fed-policy": 0.72,
    "meme-short": 0.1
  }},
  "reasoning": "过去 30 天发现 BTC 3day period 准确率最高（75%），Meme 做空全部亏损（0%）。建议下次 Advisor 加重 BTC 3day 权重，完全放弃 meme-short。"
}}

【硬规则】
- adjustments: 1-6 条
- type ∈ ['prefer_tag', 'avoid_tag', 'increase_size', 'decrease_size', 'tighten_stop', 'widen_stop']
- weight 0-1
- description: 10-60 字，具体到 tag 或维度
- confidence_in_patterns: 至少 3 个 tag 的 confidence 0-1
- reasoning: 3-5 句话总结，给 Advisor 看的

只输出 JSON，不要其他文字"""


async def _run_reflection_unlocked(
    adjustment_date: Optional[str] = None,
    as_of_date: Optional[str] = None,
    created_at: Optional[int] = None,
) -> dict:
    """
    主入口：每日 23:00 跑。
    Returns: {"ok", "adjustment_id", "stats", "adjustments"}
    """
    if not adjustment_date:
        adjustment_date = today_shanghai()

    trades = await _read_recent_trades(as_of_date=as_of_date)
    if not trades:
        return {"ok": False, "error": "no_trades_in_30_days", "adjustment_date": adjustment_date}

    stats = _compute_stats(trades)
    prompt = _build_reflector_prompt(stats, trades)

    try:
        raw = await _minimax_request(prompt, max_tokens=3000, temperature=0.3, timeout=120)
    except Exception as e:
        logger.error("Reflector AI call failed: %s", e)
        return {"ok": False, "error": f"ai_call_failed:{e}", "adjustment_date": adjustment_date}

    parsed = _extract_json(raw)
    if not isinstance(parsed, dict):
        logger.warning("Reflector parse failed. raw: %s", raw[:200])
        return {"ok": False, "error": "parse_failed", "adjustment_date": adjustment_date}

    adjustments = parsed.get("adjustments", [])
    if not isinstance(adjustments, list):
        adjustments = []
    confidence_in_patterns = parsed.get("confidence_in_patterns", {})
    if not isinstance(confidence_in_patterns, dict):
        confidence_in_patterns = {}
    reasoning = parsed.get("reasoning", "")

    # 写 strategy_adjustments
    try:
        async with get_db() as db:
            cur = await db.execute(
                """INSERT INTO strategy_adjustments
                   (adjustment_date, total_trades, win_rate, avg_pnl, avg_pnl_pct,
                    best_tag, worst_tag, adjustments, confidence_in_patterns, reasoning,
                    applied_count, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?)""",
                (
                    adjustment_date,
                    stats["total"],
                    stats["win_rate"],
                    stats["avg_pnl"],
                    stats["avg_pnl_pct"],
                    stats["best_tag"],
                    stats["worst_tag"],
                    json.dumps(adjustments, ensure_ascii=False),
                    json.dumps(confidence_in_patterns, ensure_ascii=False),
                    reasoning,
                    int(created_at if created_at is not None else time.time()),
                ),
            )
            await db.commit()
            aid = cur.lastrowid
    except Exception as e:
        logger.error("Write strategy_adjustments failed: %s", e)
        return {"ok": False, "error": f"db_write_failed:{e}", "adjustment_date": adjustment_date}

    return {
        "ok": True,
        "adjustment_id": aid,
        "adjustment_date": adjustment_date,
        "stats": stats,
        "adjustments": adjustments,
        "reasoning": reasoning,
    }


async def run_reflection(adjustment_date: Optional[str] = None,
                         as_of_date: Optional[str] = None,
                         created_at: Optional[int] = None) -> dict:
    if not _reflection_lock.acquire(blocking=False):
        return {"ok": False, "error": "already_running", "adjustment_date": adjustment_date}
    try:
        return await _run_reflection_unlocked(
            adjustment_date=adjustment_date,
            as_of_date=as_of_date,
            created_at=created_at,
        )
    finally:
        _reflection_lock.release()
