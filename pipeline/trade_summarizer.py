"""
Trade Summarizer — AI 角色 4 (平仓后立即)

读 trade_history (position_id) + decision + 持仓期间 4 period insight
→ AI 生成 {summary, what_worked, what_didnt, logic_accuracy, key_turning_point, tags}
→ UPDATE trade_history
"""
from __future__ import annotations

import json
import logging
import time
from typing import Optional

from db.database import get_db
from pipeline.global_narrative import _minimax_request, _extract_json
from pipeline.period_insights import get_period_insight, PERIODS

logger = logging.getLogger(__name__)


async def _read_position_and_decision(position_id: int) -> Optional[dict]:
    """读 position + decision (entry 时) + 4 period insight 在持仓期间"""
    try:
        async with get_db() as db:
            cur = await db.execute(
                """SELECT p.id AS position_id, p.ticker, p.tv_ticker, p.direction, p.entry_price,
                          p.entry_date, p.quantity_usd,
                          h.exit_price, h.exit_date, h.held_days, h.realized_pnl,
                          d.id AS decision_id, d.reasoning, d.supporting_themes, d.horizon
                   FROM trade_history h
                   JOIN trade_positions p ON p.id = h.position_id
                   LEFT JOIN trade_decisions d ON d.id = p.decision_id
                   WHERE h.position_id = ?""",
                (position_id,),
            )
            cols = [d[0] for d in cur.description]
            row = await cur.fetchone()
        if not row:
            return None
        d = dict(zip(cols, row))
        for jk in ("supporting_themes",):
            if d.get(jk):
                try:
                    d[jk] = json.loads(d[jk])
                except Exception:
                    d[jk] = []
        return d
    except Exception as e:
        logger.error("_read_position_and_decision failed: %s", e)
        return None


def _build_summary_prompt(ctx: dict) -> str:
    themes_str = "; ".join(ctx.get("supporting_themes") or []) or "（无）"
    return f"""你是 AI 自主交易代理的 Summarizer。分析这笔平仓交易，写一段简洁总结。

【输入】
- ticker: {ctx.get('ticker', '')} {ctx.get('direction', '')}
- 持仓期: {ctx.get('entry_date', '')} → {ctx.get('exit_date', '')} ({ctx.get('held_days', 0)} 天)
- 入场价: ${ctx.get('entry_price', 0):.2f} → 出场价: ${ctx.get('exit_price', 0):.2f}
- realized_pnl: {ctx.get('realized_pnl', 0):+.2f} USD
- 入场理由: {ctx.get('reasoning', '')}
- 入场主题: {themes_str}
- horizon: {ctx.get('horizon', 'daily')}

【输出 JSON】
{{
  "summary": "BTC 持仓 7 天，盈利 +12.3%。入场逻辑正确（ETF 流入），但未预料 8/19 巨鲸抛压 + 美债收益率倒挂。Lesson: 多空因子对冲应配置反向 ETF。",
  "what_worked": ["ETF 流入判断", "3day period 主题捕捉"],
  "what_didnt": ["忽视宏观利率风险", "止损位未设"],
  "logic_accuracy": 0.75,
  "key_turning_point": "8/19 20:00 鲍威尔讲话",
  "tags": ["btc", "rate-sensitive", "macro-miss"],
  "related_news_ids": ["news-id-1", "news-id-2"]
}}

【硬规则】
- summary: 2-3 句话，含数字
- what_worked/what_didnt: 1-3 条每条 5-15 字
- logic_accuracy: 0-1，根据入场逻辑 vs 实际结果
- tags: 2-4 个关键词（小写 + dash）
- key_turning_point: 一句话描述关键转折事件
- related_news_ids: 如果能回忆起持仓期间触发了反转/盈利的具体新闻 id，列出；记不起来用 []

只输出 JSON，不要其他文字"""


async def summarize_position(position_id: int) -> dict:
    """
    主入口：平仓后立刻调用。
    Returns: {"ok", "position_id", "summary_id"}
    """
    ctx = await _read_position_and_decision(position_id)
    if not ctx:
        return {"ok": False, "error": "position_not_found", "position_id": position_id}

    prompt = _build_summary_prompt(ctx)
    try:
        raw = await _minimax_request(prompt, max_tokens=1500, temperature=0.3, timeout=60)
    except Exception as e:
        logger.error("Summarizer AI call failed: %s", e)
        # 失败不阻塞：history 仍 close，只是没 summary
        return {"ok": False, "error": f"ai_call_failed:{e}", "position_id": position_id}

    parsed = _extract_json(raw)
    if not isinstance(parsed, dict) or not parsed.get("summary"):
        logger.warning("Summarizer parse failed. raw: %s", raw[:200])
        return {"ok": False, "error": "parse_failed", "position_id": position_id}

    # 写 trade_history
    try:
        async with get_db() as db:
            await db.execute(
                """UPDATE trade_history
                   SET summary=?, what_worked=?, what_didnt=?, logic_accuracy=?,
                       key_turning_point=?, tags=?, related_news_ids=?, summary_generated_at=?
                   WHERE position_id=?""",
                (
                    parsed.get("summary", ""),
                    json.dumps(parsed.get("what_worked", []), ensure_ascii=False),
                    json.dumps(parsed.get("what_didnt", []), ensure_ascii=False),
                    float(parsed.get("logic_accuracy", 0.5)),
                    parsed.get("key_turning_point", ""),
                    json.dumps(parsed.get("tags", []), ensure_ascii=False),
                    json.dumps(parsed.get("related_news_ids", []), ensure_ascii=False),
                    int(time.time()),
                    position_id,
                ),
            )
            await db.commit()
    except Exception as e:
        logger.error("Write summary failed: %s", e)
        return {"ok": False, "error": f"db_write_failed:{e}", "position_id": position_id}

    # UPDATE applied_count 不需要（这是 strategy_adjustments 的字段）
    return {
        "ok": True,
        "position_id": position_id,
        "summary_preview": parsed.get("summary", "")[:80],
        "tags": parsed.get("tags", []),
    }
