"""
Trade Advisor — AI 角色 1 (每日 04:01)

读 4 period insight + 历史总结 + 策略调整 + 当前持仓
→ AI 返回 {recommendations, holdings_advice}
→ 写 trade_decisions
"""
from __future__ import annotations

import json
import logging
import time
from typing import Optional

from pipeline.global_narrative import _minimax_request, _extract_json
from pipeline.period_insights import get_period_insight, PERIODS
from db.database import get_db
from config import settings
from core.ticker_mapping import known_tv_tickers
from core.risk_guard import get_status

logger = logging.getLogger(__name__)

# Limits per plan
_RECENT_HISTORY = 5           # 最近 N 笔 trade_history.summary
_LOOKBACK_DAYS = 30           # 看多长历史


# ── 收集 context ──────────────────────────────────────────

async def _gather_insights_context() -> dict:
    """读 4 period 各自 latest insight (从 period_insights 表)"""
    out = {}
    for period in ["daily", "3day", "weekly", "monthly"]:
        try:
            ins = await get_period_insight(period, force_regenerate=False)
            if ins.get("ok"):
                out[period] = {
                    "summary": ins.get("summary", "")[:600],
                    "themes": (ins.get("ai_themes") or [])[:7],   # 最多 7 themes
                    "bullish": (ins.get("bullish_sectors") or [])[:3],
                    "bearish": (ins.get("bearish_sectors") or [])[:3],
                    "trend": ins.get("trend", "mixed"),
                    "news_count": ins.get("news_count", 0),
                }
        except Exception as e:
            logger.warning("_gather_insights_context %s failed: %s", period, e)
    return out


async def _gather_open_positions() -> list[dict]:
    """读所有 open positions (含最新 yfinance 价格)"""
    try:
        async with get_db() as db:
            db.row_factory = lambda c, r: [dict(zip([col[0] for col in c.description], row)) for row in r.fetchall()][0] if False else None
        # Simpler: use plain SQL
        async with get_db() as db:
            cur = await db.execute(
                """SELECT id, decision_id, ticker, tv_ticker, direction, entry_price, entry_date,
                          quantity_usd, created_at
                   FROM trade_positions WHERE current_status='open' ORDER BY created_at ASC"""
            )
            cols = [d[0] for d in cur.description]
            rows = await cur.fetchall()
        return [dict(zip(cols, r)) for r in rows]
    except Exception as e:
        logger.warning("_gather_open_positions failed: %s", e)
        return []


async def _gather_recent_summaries(limit: int = _RECENT_HISTORY) -> list[dict]:
    """读最近 N 条 trade_history (含 what_worked / what_didnt / tags)"""
    try:
        async with get_db() as db:
            cur = await db.execute(
                """SELECT position_id, ticker, direction, entry_date, exit_date, held_days,
                          realized_pnl, realized_pnl_pct, summary, what_worked, what_didnt,
                          logic_accuracy, tags
                   FROM trade_history ORDER BY exit_date DESC LIMIT ?""",
                (limit,),
            )
            cols = [d[0] for d in cur.description]
            rows = await cur.fetchall()
        result = []
        for r in rows:
            d = dict(zip(cols, r))
            # parse JSON
            for jk in ("what_worked", "what_didnt", "tags", "related_news_ids"):
                if d.get(jk):
                    try:
                        d[jk] = json.loads(d[jk])
                    except Exception:
                        d[jk] = []
            result.append(d)
        return result
    except Exception as e:
        logger.warning("_gather_recent_summaries failed: %s", e)
        return []


async def _gather_latest_strategy() -> Optional[dict]:
    """读最近 1 条 strategy_adjustments (昨日反思)"""
    try:
        async with get_db() as db:
            cur = await db.execute(
                """SELECT id, adjustment_date, total_trades, win_rate, avg_pnl,
                          best_tag, worst_tag, adjustments, confidence_in_patterns, reasoning
                   FROM strategy_adjustments ORDER BY adjustment_date DESC LIMIT 1"""
            )
            cols = [d[0] for d in cur.description]
            row = await cur.fetchone()
        if not row:
            return None
        d = dict(zip(cols, row))
        for jk in ("adjustments", "confidence_in_patterns"):
            if d.get(jk):
                try:
                    d[jk] = json.loads(d[jk])
                except Exception:
                    d[jk] = []
        return d
    except Exception as e:
        logger.warning("_gather_latest_strategy failed: %s", e)
        return None


# ── 构造 prompt ─────────────────────────────────────────────

def _format_insights_for_prompt(insights: dict) -> str:
    if not insights:
        return "（暂无 4 period insight 数据）"
    lines = []
    for period in ["daily", "3day", "weekly", "monthly"]:
        if period not in insights:
            continue
        d = insights[period]
        lines.append(f"\n### {PERIODS[period]['label']} ({d['news_count']} 条新闻, 趋势={d['trend']})")
        lines.append(f"摘要: {d['summary']}")
        if d.get("themes"):
            themes_str = "; ".join(
                f"{t.get('title', '')} ({t.get('status', '')})" for t in d["themes"][:5]
            )
            lines.append(f"主题: {themes_str}")
        if d.get("bullish"):
            bull_str = "; ".join(
                f"{s.get('sector', '')} ({s.get('confidence', 0)})" for s in d["bullish"]
            )
            lines.append(f"看多: {bull_str}")
        if d.get("bearish"):
            bear_str = "; ".join(
                f"{s.get('sector', '')} ({s.get('confidence', 0)})" for s in d["bearish"]
            )
            lines.append(f"看空: {bear_str}")
    return "\n".join(lines)


def _format_history_for_prompt(summaries: list[dict]) -> str:
    if not summaries:
        return "（暂无历史交易总结）"
    lines = []
    for s in summaries:
        pnl = s.get("realized_pnl", 0)
        lines.append(
            f"- {s.get('ticker', '')} {s.get('direction', '')} | pnl={pnl:+.0f} | "
            f"held={s.get('held_days', 0)}d | logic_acc={s.get('logic_accuracy', 0):.2f}"
        )
        if s.get("what_worked"):
            lines.append(f"  ✓ worked: {'; '.join(s['what_worked'][:2])}")
        if s.get("what_didnt"):
            lines.append(f"  ✗ failed: {'; '.join(s['what_didnt'][:2])}")
        if s.get("tags"):
            lines.append(f"  tags: {', '.join(s['tags'][:3])}")
    return "\n".join(lines)


def _format_strategy_for_prompt(s: Optional[dict]) -> str:
    if not s:
        return "（首次运行，暂无昨日反思）"
    lines = [
        f"统计 (过去 30 天): {s.get('total_trades', 0)} 笔, "
        f"胜率={s.get('win_rate', 0):.0%}, 均 pnl={s.get('avg_pnl', 0):+.0f}, "
        f"best_tag={s.get('best_tag', 'N/A')}, worst_tag={s.get('worst_tag', 'N/A')}",
        f"调整建议:",
    ]
    for adj in s.get("adjustments", [])[:6]:
        lines.append(
            f"  - {adj.get('type', '')} | {adj.get('tag', '')} | weight={adj.get('weight', 0):.1f} | "
            f"{adj.get('description', '')[:80]}"
        )
    lines.append(f"理由: {s.get('reasoning', '')[:200]}")
    return "\n".join(lines)


def _format_open_positions_for_prompt(positions: list[dict]) -> str:
    if not positions:
        return "（无当前持仓）"
    lines = ["当前 open positions:"]
    for p in positions:
        lines.append(
            f"- id={p['id']} | {p['ticker']} {p['direction']} | "
            f"entry=${p['entry_price']:.2f} @ {p['entry_date']} | "
            f"qty=${p['quantity_usd']:.0f}"
        )
    return "\n".join(lines)


def _build_advisor_prompt(
    insights_ctx: dict,
    open_positions: list[dict],
    summaries: list[dict],
    strategy: Optional[dict],
    risk_status: dict,
) -> str:
    ticker_list_str = ", ".join(known_tv_tickers())

    return f"""你是 AI 自主交易代理的 Advisor。读 4 period insight + 历史总结 + 策略调整 + 当前持仓，输出 JSON 决策。

【硬规则】
1. 推荐标的 ticker 必须在【允许的 ticker 列表】内（见下）
2. 引用具体数字/价格时，标注新闻时间戳（已在 4 period insight 中提供）
3. 自我学习：参考"昨日策略调整"和"最近 5 笔历史"——避免重复 what_didnt
4. 避免 24h 内重复推同一 ticker（除非逻辑完全反转）
5. 信心度 0-1，<0.5 不推
6. 推荐仓位大小 $50-200，不要超 MAX_POSITION_USD={risk_status['max_position_usd']}
7. 持仓建议：每 open position 必须给 action (hold / close) + reasoning

【允许的 ticker 列表】(TradingView → yfinance 自动映射)
{ticker_list_str}

【4 Period Insight】(今日 04:00 已生成)
{_format_insights_for_prompt(insights_ctx)}

【最近 5 笔交易总结】(AI 自学)
{_format_history_for_prompt(summaries)}

【昨日策略调整】(23:00 Reflector 产出)
{_format_strategy_for_prompt(strategy)}

{_format_open_positions_for_prompt(open_positions)}

【风险状态】(实时)
- AI_PAUSED: {risk_status['ai_paused']}
- 当前持仓: {risk_status['current_open_positions']}/{risk_status['max_positions']}
- 今日 P&L: ${risk_status['today_realized_pnl']:.2f}
- 单笔上限: ${risk_status['max_position_usd']}
- 单 ticker 累计上限: ${risk_status['max_ticker_usd']}

【输出格式】严格 JSON（无任何其他文字）：
{{
  "recommendations": [
    {{
      "ticker": "BTC-USD",                  // yfinance 格式（必须在允许列表内）
      "tv_ticker": "BTCUSD",                  // TradingView 原始名
      "direction": "long" | "short",
      "action": "open",
      "confidence": 0.78,
      "horizon": "daily" | "3day" | "weekly" | "monthly",
      "quantity_usd_suggested": 100,           // 建议仓位
      "reasoning": "ETF 流入 + 美联储鸽派 + 3day 主题 'BTC 突破 8 万'",
      "supporting_themes": ["BTC 突破 8 万", "美联储鸽派"],
      "supporting_news_ids": [123, 456],       // 引用了哪些 news
      "risks": ["监管风险", "巨鲸抛压"]
    }}
  ],
  "holdings_advice": [
    {{
      "position_id": 42,                      // 必须匹配上面 open positions 的 id
      "ticker": "BTC-USD",
      "direction": "long",
      "action": "hold" | "close" | "trim",
      "confidence": 0.82,
      "reasoning": "持仓 3 天盈利 5%，3day insight 仍支撑 long 逻辑"
    }}
  ]
}}

【要求】
- recommendations: 0-8 条（AI 自主决定是否推荐）
- holdings_advice: 每 open position 必须有 1 条（即使 action=hold）
- 全部 confidence < 0.5 → recommendations 可以为空
- 只输出 JSON，不要任何其他文字"""


# ── 写 DB ────────────────────────────────────────────────

async def _write_decisions(decision_date: str, result: dict, strategy_id: Optional[int]) -> int:
    """写 trade_decisions 表。返回写入行数。"""
    n = 0
    try:
        async with get_db() as db:
            now = int(time.time())

            # Recommendations
            for rec in result.get("recommendations", []):
                await db.execute(
                    """INSERT INTO trade_decisions
                       (decision_date, decision_type, ticker, tv_ticker, direction, action,
                        confidence, horizon, reasoning, supporting_themes, supporting_news_ids, risks,
                        status, references_strategy_id, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                    (
                        decision_date,
                        "recommendation",
                        rec.get("ticker", ""),
                        rec.get("tv_ticker"),
                        rec.get("direction", "long"),
                        "open",
                        float(rec.get("confidence", 0.5)),
                        rec.get("horizon", "daily"),
                        rec.get("reasoning", ""),
                        json.dumps(rec.get("supporting_themes", []), ensure_ascii=False),
                        json.dumps(rec.get("supporting_news_ids", [])),
                        json.dumps(rec.get("risks", []), ensure_ascii=False),
                        strategy_id,
                        now,
                    ),
                )
                n += 1

            # Holdings advice
            for h in result.get("holdings_advice", []):
                pos_id = h.get("position_id")
                if pos_id is None:
                    continue
                await db.execute(
                    """INSERT INTO trade_decisions
                       (decision_date, decision_type, ticker, tv_ticker, direction, action,
                        confidence, reasoning, status, references_strategy_id, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)""",
                    (
                        decision_date,
                        "holding_advice",
                        h.get("ticker", ""),
                        None,
                        h.get("direction", "long"),
                        h.get("action", "hold"),
                        float(h.get("confidence", 0.5)),
                        h.get("reasoning", ""),
                        strategy_id,
                        now,
                    ),
                )
                n += 1

            await db.commit()
    except Exception as e:
        logger.error("_write_decisions failed: %s", e)
        raise
    return n


# ── 主入口 ────────────────────────────────────────────────

async def run_advisor(decision_date: Optional[str] = None) -> dict:
    """
    AI Advisor 主入口。
    1. 收集 context
    2. 构造 prompt
    3. 调 AI
    4. 解析返回
    5. 写 trade_decisions

    Returns: {"ok": bool, "recommendations": [...], "holdings_advice": [...], "wrote": N}
    """
    if not decision_date:
        decision_date = time.strftime("%Y-%m-%d", time.localtime(time.time() + 8 * 3600))

    # 1. 收集
    insights_ctx = await _gather_insights_context()
    open_positions = await _gather_open_positions()
    summaries = await _gather_recent_summaries()
    strategy = await _gather_latest_strategy()
    risk_status = get_status()

    if not insights_ctx:
        return {"ok": False, "error": "no_period_insights", "wrote": 0}

    # 2. 构造 prompt
    prompt = _build_advisor_prompt(insights_ctx, open_positions, summaries, strategy, risk_status)

    # 3. 调 AI
    try:
        raw = await _minimax_request(prompt, max_tokens=4096, temperature=0.3, timeout=180)
    except Exception as e:
        logger.error("Advisor AI call failed: %s", e)
        return {"ok": False, "error": f"ai_call_failed: {e}", "wrote": 0}

    # 4. 解析
    parsed = _extract_json(raw)
    if not parsed or not isinstance(parsed, dict):
        logger.warning("Advisor parse failed. raw preview: %s", raw[:300])
        return {"ok": False, "error": "json_parse_failed", "wrote": 0}

    # 规范化
    recs = parsed.get("recommendations", [])
    if not isinstance(recs, list):
        recs = []
    holdings = parsed.get("holdings_advice", [])
    if not isinstance(holdings, list):
        holdings = []

    # 5. 写 DB
    strategy_id = strategy.get("id") if strategy else None
    try:
        wrote = await _write_decisions(decision_date, parsed, strategy_id)
    except Exception as e:
        logger.error("Write decisions failed: %s", e)
        return {"ok": False, "error": f"db_write_failed: {e}", "wrote": 0}

    return {
        "ok": True,
        "decision_date": decision_date,
        "recommendations": recs,
        "holdings_advice": holdings,
        "wrote": wrote,
        "strategy_id": strategy_id,
    }
