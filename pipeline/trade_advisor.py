"""
Trade Advisor — AI 角色 1 (每日 04:01)

v1.2.2+: 单品种独立 AI 决策 (per-instrument orchestration)

工作流：
1. 共享 context 一次（4 period insights / 全 open positions / 全 history / strategy / risk）
2. 构造 candidate ticker universe
3. 遍历 universe：每个 ticker 一次 AI call（聚焦单标的 + 4 周期对齐验证）
4. 遍历 open positions：每个 position 一次 AI call（hold/close/trim 评估）
5. 去重 + 反向冲突检测
6. 写 trade_decisions + bump strategy.applied_count

设计动机（v1.2.1 教训）：
- 旧版 1 次 AI call 输出最多 8 条 recs → ticker 注意力分散、4/7 因 ticker 格式失败
- 实际交易员是"单品种聚焦"——本版本每次只看 1 个 ticker，让 AI 给出明确判断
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
from core.ticker_mapping import (
    known_tv_tickers,
    tv_to_yfinance,
    yfinance_to_tv,
)
from core.risk_guard import get_status
from core.price_client import get_close

logger = logging.getLogger(__name__)

# Limits per plan
_RECENT_HISTORY = 5
_PER_TICKER_HISTORY = 5      # 单 ticker 在 prompt 里最多展示多少笔历史
_MIN_CONFIDENCE = 0.50       # 低于这个不开仓
_MIN_QTY_FLOOR = 20.0        # 最小仓位


# ═════════════════════════════════════════════════════════
# 共享 context 收集（只跑一次）
# ═════════════════════════════════════════════════════════

async def _gather_insights_context() -> dict:
    """读 4 period 各自 latest insight (从 period_insights 表)"""
    out = {}
    for period in ["daily", "3day", "weekly", "monthly"]:
        try:
            ins = await get_period_insight(period, force_regenerate=False)
            if ins.get("ok"):
                out[period] = {
                    "summary": ins.get("summary", "")[:600],
                    "themes": (ins.get("ai_themes") or [])[:7],
                    "bullish": (ins.get("bullish_sectors") or [])[:3],
                    "bearish": (ins.get("bearish_sectors") or [])[:3],
                    "trend": ins.get("trend", "mixed"),
                    "news_count": ins.get("news_count", 0),
                    "symbol_top": ins.get("symbol_top", "[]") if isinstance(ins.get("symbol_top"), str)
                                   else (ins.get("symbol_top") or []),
                }
        except Exception as e:
            logger.warning("_gather_insights_context %s failed: %s", period, e)
    return out


async def _gather_open_positions() -> list[dict]:
    try:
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
    """读最近 N 条 trade_history（不区分 ticker）"""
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


async def _gather_history_for_ticker(ticker: str, limit: int = _PER_TICKER_HISTORY) -> list[dict]:
    """读某 ticker 最近 N 笔平仓历史（per-ticker 上下文）"""
    try:
        async with get_db() as db:
            cur = await db.execute(
                """SELECT position_id, ticker, direction, entry_date, exit_date, held_days,
                          realized_pnl, realized_pnl_pct, summary, what_worked, what_didnt,
                          logic_accuracy, tags
                   FROM trade_history
                   WHERE ticker = ?
                   ORDER BY exit_date DESC LIMIT ?""",
                (ticker, limit),
            )
            cols = [d[0] for d in cur.description]
            rows = await cur.fetchall()
        result = []
        for r in rows:
            d = dict(zip(cols, r))
            for jk in ("what_worked", "what_didnt", "tags", "related_news_ids"):
                if d.get(jk):
                    try:
                        d[jk] = json.loads(d[jk])
                    except Exception:
                        d[jk] = []
            result.append(d)
        return result
    except Exception as e:
        logger.warning("_gather_history_for_ticker(%s) failed: %s", ticker, e)
        return []


async def _gather_latest_strategy() -> Optional[dict]:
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


# ═════════════════════════════════════════════════════════
# Universe 构造（候选 ticker 池）
# ═════════════════════════════════════════════════════════

def _normalize_ticker(ticker: str) -> str:
    """Post-process AI 返回的 ticker：TV 风格 → yfinance 风格。

    实际数据显示 v1.2.1 时 AI 返回 'BTCUSD' / 'DXY' / 'US10Y' 等 TV 风格 ticker，
    导致 4/7 决策在 executor 阶段 yfinance_no_price 失败。
    这里做规范化；无法映射则原样返回（让后续 reject）。
    """
    if not ticker:
        return ""
    t = ticker.strip()
    # 如果已是 yfinance 风格（含 = / ^ / . / - 非 -USD 之外的 dash），返回原样
    if any(c in t for c in ("=", "^", ".", "-")) and not t.upper().startswith("DXY"):
        # 排除 DXY 这种"看上去是 yfinance 但其实是 TV"
        if t.upper() != "DXY":
            return t
    # 尝试 TV → yfinance 映射
    mapped = tv_to_yfinance(t)
    if mapped and mapped != t:
        return mapped
    return t


def _extract_symbols_from_insights(insights_ctx: dict) -> set[str]:
    """从 4 period insights 提取 ticker 符号。

    主要来源：
    - ai_themes.title 里含 ticker 关键字（如"BTC 突破 8 万"）
    - symbol_top（DB 里 period_insights.symbol_top 字段）
    - bullish/bearish sectors 里 ticker 字样
    """
    out: set[str] = set()
    # symbol_top 直接来源（可能是 JSON 字符串或 list）
    for period, d in insights_ctx.items():
        st = d.get("symbol_top")
        if isinstance(st, str):
            try:
                st = json.loads(st)
            except Exception:
                st = []
        if isinstance(st, list):
            for item in st:
                if isinstance(item, str):
                    out.add(item)
                elif isinstance(item, dict):
                    sym = item.get("symbol") or item.get("ticker") or ""
                    if sym:
                        out.add(sym)
    # 从 themes 标题里粗提取（如 "BTC 突破 8 万"）
    keywords = ["BTC", "ETH", "SOL", "GOLD", "DXY", "US10Y", "EURUSD", "USDJPY", "SPX", "BRN", "WTI"]
    for period, d in insights_ctx.items():
        for t in d.get("themes", []) or []:
            title = (t.get("title", "") if isinstance(t, dict) else "")
            for kw in keywords:
                if kw in title.upper():
                    out.add(kw)
    return out


def _extract_tickers_from_positions(positions: list[dict], summaries: list[dict]) -> set[str]:
    out: set[str] = set()
    for p in positions:
        t = p.get("ticker")
        if t:
            out.add(t)
    for s in summaries:
        t = s.get("ticker")
        if t:
            out.add(t)
    return out


async def _build_ticker_universe(
    insights_ctx: dict,
    open_positions: list[dict],
    summaries: list[dict],
) -> list[str]:
    """构造候选 ticker 池：
    1. 静态已知 ticker（known_tv_tickers）
    2. 4 period insights 里提到的 symbol
    3. 当前 open positions 的 ticker（不能漏）
    4. 最近平仓历史里的 ticker（避免冷启动忽略熟悉品种）
    """
    static_set = set(known_tv_tickers())
    insight_set = _extract_symbols_from_insights(insights_ctx)
    history_set = _extract_tickers_from_positions(open_positions, summaries)

    # 静态 → yfinance 规范化（用于 AI prompt）
    universe_static = {tv_to_yfinance(t) for t in static_set}
    universe_insight = {tv_to_yfinance(t) for t in insight_set}
    universe_history = {tv_to_yfinance(t) for t in history_set if t}

    # open positions 的 ticker 已是 yfinance 风格（executor 写入时规范过）
    universe_open = {p.get("ticker") for p in open_positions if p.get("ticker")}

    all_set = universe_static | universe_insight | universe_history | universe_open
    return sorted(all_set)


# ═════════════════════════════════════════════════════════
# 仓位大小（confidence 加权）
# ═════════════════════════════════════════════════════════

def _size_from_confidence(confidence: float, max_pos: float, min_qty: float = _MIN_QTY_FLOOR) -> float:
    """Confidence 加权仓位：
    - conf=0.5 → 50% × max_pos
    - conf=0.8 → 80% × max_pos
    - conf=1.0 → 100% × max_pos
    下限 floor（$20 默认），上限 max_pos。
    """
    try:
        c = max(0.0, min(1.0, float(confidence)))
    except Exception:
        c = 0.5
    raw = float(max_pos) * c
    if raw < min_qty:
        return 0.0   # 信号太弱，连最小仓位都不下
    return min(raw, float(max_pos))


# ═════════════════════════════════════════════════════════
# 单 ticker prompt 构造
# ═════════════════════════════════════════════════════════

def _format_per_ticker_history(history: list[dict]) -> str:
    if not history:
        return "（此 ticker 暂无历史成交）"
    lines = []
    for h in history:
        pnl = h.get("realized_pnl", 0)
        lines.append(
            f"- {h.get('exit_date', '')} | {h.get('direction', '')} | "
            f"pnl={pnl:+.0f} ({h.get('realized_pnl_pct', 0):+.1f}%) | "
            f"held={h.get('held_days', 0)}d"
        )
        if h.get("what_worked"):
            lines.append(f"  ✓ {'; '.join(h['what_worked'][:2])}")
        if h.get("what_didnt"):
            lines.append(f"  ✗ {'; '.join(h['what_didnt'][:2])}")
        if h.get("tags"):
            lines.append(f"  tags: {', '.join(h['tags'][:3])}")
    return "\n".join(lines)


def _format_4_periods_for_ticker(ticker: str, insights_ctx: dict) -> str:
    """只展示 ticker 相关的 period 主题；空 period 显示全 summary 缩略。"""
    lines = []
    for period in ["daily", "3day", "weekly", "monthly"]:
        if period not in insights_ctx:
            continue
        d = insights_ctx[period]
        lines.append(f"\n### {PERIODS[period]['label']} ({d['news_count']} 条新闻, 趋势={d['trend']})")
        # ticker 关键字粗筛（保留 ticker 在 themes/bullish/bearish 中的提及）
        ticker_keyword = ticker.split("-")[0].split("=")[0].lstrip("^")[:4].upper()
        themes_hit = []
        for t in d.get("themes", []) or []:
            title = t.get("title", "") if isinstance(t, dict) else ""
            if ticker_keyword in title.upper() or ticker.upper() in title.upper():
                themes_hit.append(t)
        if themes_hit:
            themes_str = "; ".join(
                f"{t.get('title', '')} ({t.get('status', '')})" for t in themes_hit[:5]
            )
            lines.append(f"🎯 ticker 相关主题: {themes_str}")
        else:
            # 无 ticker-specific 主题，给全局 summary
            lines.append(f"摘要: {d.get('summary', '')[:300]}")
        # bullish / bearish sectors
        for sec_name, sec_list in [("看多", d.get("bullish")), ("看空", d.get("bearish"))]:
            if not sec_list:
                continue
            relevant = [s for s in sec_list
                        if ticker_keyword in (s.get('sector', '') if isinstance(s, dict) else '').upper()
                        or ticker.upper() in (s.get('sector', '') if isinstance(s, dict) else '').upper()]
            if relevant:
                sec_str = "; ".join(
                    f"{s.get('sector', '')} ({s.get('confidence', 0)})" for s in relevant
                )
                lines.append(f"{sec_name}: {sec_str}")
    return "\n".join(lines) if lines else "（暂无 4 period data）"


def _format_insights_for_prompt(insights) -> str:
    """向后兼容的 v1.2.1 整批 insights 展示（无 ticker 过滤）。

    v1.2.2+ 主流程已改为 per-ticker（用 _format_4_periods_for_ticker），
    但保留这个函数供 tests/test_trade_ai_parsing.py 等已有调用方。
    它会把 4 个 period 完整列出（themes + bullish + bearish 全部）。
    """
    if not insights:
        return "（暂无 4 period insight 数据）"
    lines = []
    for period in ["daily", "3day", "weekly", "monthly"]:
        if period not in insights:
            continue
        d = insights[period]
        lines.append(f"\n### {PERIODS[period]['label']} ({d['news_count']} 条新闻, 趋势={d['trend']})")
        lines.append(f"摘要: {d.get('summary', '')[:300]}")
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


def _build_per_ticker_prompt(
    ticker: str,
    insights_ctx: dict,
    ticker_history: list[dict],
    open_positions_for_ticker: list[dict],
    strategy: Optional[dict],
    risk_status: dict,
    universe_size: int,
) -> str:
    """单 ticker 独立 prompt。强制 yfinance 格式 ticker + 4 周期对齐验证。"""
    tv_equiv = yfinance_to_tv(ticker) or ""
    current_pos_lines = []
    for p in open_positions_for_ticker:
        current_pos_lines.append(
            f"- id={p['id']} | {p['ticker']} {p['direction']} | entry=${p['entry_price']:.2f} @ {p['entry_date']} | qty=${p['quantity_usd']:.0f}"
        )
    current_pos_block = "\n".join(current_pos_lines) if current_pos_lines else "（无）"

    # strategy 摘要（per-ticker）
    strategy_block = "（首次运行，无昨日反思）"
    if strategy:
        conf = strategy.get("confidence_in_patterns") or {}
        ticker_conf = None
        ticker_keyword = ticker.split("-")[0].split("=")[0].lstrip("^")[:4].upper()
        for tag, score in conf.items():
            if ticker_keyword in tag.upper():
                ticker_conf = score
                break
        if ticker_conf is not None:
            strategy_block = f"此 ticker 昨日 confidence: {ticker_conf:.0%}\n" + _format_strategy_for_prompt(strategy)[:300]
        else:
            strategy_block = _format_strategy_for_prompt(strategy)[:300]

    return f"""你是 AI 自主交易代理的 Advisor。本次任务：评估【单品种 {ticker}】是否应该在今日开仓。

【标的】
- yfinance ticker: {ticker}
- TradingView ticker: {tv_equiv or "（无映射）"}

【硬规则 — 不可违反】
1. ticker 格式：用 yfinance 风格（见上"标的"行），禁止返回 TV 风格或自己编造的 ticker
2. 4 周期对齐：4 个 period 必须至少 2 个同向才能开仓（如 daily+3day 看多可，weekly 看空则冲突）
3. 引用具体数字/价格时，标注新闻时间戳
4. confidence 0-1，< {_MIN_CONFIDENCE} 必须返回 action='skip'
5. 仓位大小：max_position_usd × confidence（如 0.7 confidence → 70% × ${risk_status['max_position_usd']}）
6. horizon：daily(<2d) / 3day(<5d) / weekly(<10d) / monthly(<35d)
7. supporting_news_ids 必填（尽量从 4 period themes 里引用）

【4 周期数据 — ticker 视角】
{_format_4_periods_for_ticker(ticker, insights_ctx)}

【此 ticker 历史成交】（最近 {_PER_TICKER_HISTORY} 笔）
{_format_per_ticker_history(ticker_history)}

【此 ticker 当前持仓】
{current_pos_block}

【昨日反思 (Reflector)】
{strategy_block}

【风险状态】
- AI_PAUSED: {risk_status['ai_paused']}
- 今日 P&L: ${risk_status['today_realized_pnl']:.2f} (熔断线 ${risk_status['max_daily_loss']})
- 单笔上限: ${risk_status['max_position_usd']} / 单 ticker 累计上限: ${risk_status['max_ticker_usd']}
- 当前 open 总数: {risk_status['current_open_positions']} (本 universe 评估了 {universe_size} 个候选)

【输出 — 严格 JSON，无任何其他文字】
{{
  "action": "open" | "skip",
  "ticker": "{ticker}",
  "tv_ticker": "{tv_equiv}",
  "direction": "long" | "short",
  "confidence": 0.72,
  "horizon": "daily",
  "quantity_usd": {risk_status['max_position_usd']:.0f} × confidence 计算后,
  "reasoning": "4 周期对齐：daily+3day 看多 BTC ETF 流入...",
  "supporting_themes": ["BTC ETF 流入", "美联储鸽派"],
  "supporting_news_ids": [123, 456],
  "risks": ["监管风险", "巨鲸抛压"],
  "skip_reason": null  // 仅 action=skip 时填
}}"""


def _build_per_position_prompt(
    position: dict,
    insights_ctx: dict,
    ticker_history: list[dict],
    risk_status: dict,
) -> str:
    """单 position 独立 prompt（hold/close/trim 决策）。"""
    ticker = position.get("ticker", "")
    held = (int(time.time() - time.mktime(time.strptime(position.get("entry_date", "1970-01-01"), "%Y-%m-%d"))) // 86400
            if position.get("entry_date") else 0)
    return f"""你是 AI 自主交易代理的 Advisor。本次任务：对【单持仓 #{position.get('id', '?')} {ticker} {position.get('direction', '')}】决定 hold / close / trim。

【持仓】
- id: {position.get('id')}
- ticker: {ticker}
- direction: {position.get('direction')}
- entry_price: ${position.get('entry_price', 0):.2f}
- entry_date: {position.get('entry_date')}
- qty: ${position.get('quantity_usd', 0):.0f}
- 已持有: {held} 天

【4 周期 — 持仓视角】
{_format_4_periods_for_ticker(ticker, insights_ctx)}

【此 ticker 历史成交】
{_format_per_ticker_history(ticker_history)}

【风险状态】
- AI_PAUSED: {risk_status['ai_paused']}
- 今日 P&L: ${risk_status['today_realized_pnl']:.2f}

【硬规则】
1. 持仓 <= 2 天：除非强反转信号，否则 hold
2. 4 周期对齐反转（≥2 period 转反向）→ close
3. confidence 0-1
4. 只输出 JSON

{{
  "position_id": {position.get('id')},
  "ticker": "{ticker}",
  "direction": "{position.get('direction')}",
  "action": "hold" | "close" | "trim",
  "confidence": 0.85,
  "reasoning": "持仓 3 天盈利 5%，3day insight 仍支撑 long 逻辑"
}}"""


def _format_strategy_for_prompt(s: Optional[dict]) -> str:
    if not s:
        return "（首次运行，暂无昨日反思）"
    return (
        f"统计(过去30天): {s.get('total_trades', 0)}笔 胜率={s.get('win_rate', 0):.0%} "
        f"均pnl=${s.get('avg_pnl', 0):+.0f} best={s.get('best_tag', 'N/A')} worst={s.get('worst_tag', 'N/A')}"
    )


# ═════════════════════════════════════════════════════════
# 单 ticker AI 评估 + 去重
# ═════════════════════════════════════════════════════════

async def _evaluate_ticker_open(
    ticker: str,
    insights_ctx: dict,
    open_positions: list[dict],
    summaries_all: list[dict],
    strategy: Optional[dict],
    risk_status: dict,
    universe_size: int,
) -> dict:
    """单 ticker 独立 AI 调用，返回 open / skip 决策。

    Returns: {ok, action, ticker, tv_ticker, direction, confidence, horizon,
             quantity_usd, reasoning, supporting_themes, supporting_news_ids, risks,
             skip_reason?, raw?}
    """
    # 1. per-ticker context
    ticker_history = await _gather_history_for_ticker(ticker, _PER_TICKER_HISTORY)
    open_positions_for_ticker = [p for p in open_positions if p.get("ticker") == ticker]

    # 2. 构造 prompt
    prompt = _build_per_ticker_prompt(
        ticker, insights_ctx, ticker_history, open_positions_for_ticker,
        strategy, risk_status, universe_size,
    )

    # 3. 调 AI（per-ticker timeout）
    try:
        raw = await _minimax_request(prompt, max_tokens=1500, temperature=0.3, timeout=90)
    except Exception as e:
        logger.warning("advisor[%s] AI call failed: %s", ticker, e)
        return {"ok": False, "ticker": ticker, "error": f"ai_call_failed:{e}"}

    # 4. 解析
    parsed = _extract_json(raw)
    if not isinstance(parsed, dict):
        logger.warning("advisor[%s] parse failed. raw preview: %s", ticker, (raw or "")[:200])
        return {"ok": False, "ticker": ticker, "error": "json_parse_failed"}

    # 5. 规范化 ticker
    parsed_ticker = _normalize_ticker(parsed.get("ticker", ticker))
    parsed["ticker"] = parsed_ticker
    if parsed_ticker.upper() != ticker.upper():
        logger.info("advisor[%s] AI returned different ticker '%s', overriding", ticker, parsed_ticker)
        # AI 返回了不同的 ticker → reject（保证每 ticker 独立决策）
        parsed["action"] = "skip"
        parsed["skip_reason"] = f"AI returned wrong ticker {parsed_ticker}, expected {ticker}"
        parsed["ticker"] = ticker  # 保留原 ticker 用于记账

    action = parsed.get("action", "skip")
    if action not in ("open", "skip"):
        action = "skip"
        parsed["action"] = "skip"
        parsed["skip_reason"] = f"invalid action: {action}"

    # 6. confidence 检查
    try:
        conf = float(parsed.get("confidence", 0))
    except Exception:
        conf = 0
    if action == "open" and conf < _MIN_CONFIDENCE:
        parsed["action"] = "skip"
        parsed["skip_reason"] = f"confidence {conf:.2f} < {_MIN_CONFIDENCE}"

    # 7. confidence 加权仓位
    if parsed.get("action") == "open":
        try:
            conf = float(parsed.get("confidence", 0.5))
        except Exception:
            conf = 0.5
        parsed["quantity_usd"] = _size_from_confidence(conf, risk_status.get("max_position_usd", 100))
        if parsed["quantity_usd"] <= 0:
            parsed["action"] = "skip"
            parsed["skip_reason"] = "computed size below floor"

    parsed["ok"] = True
    parsed["raw"] = raw[:200] if raw else ""
    return parsed


async def _evaluate_position_hold(
    position: dict,
    insights_ctx: dict,
    risk_status: dict,
) -> dict:
    """单 position 独立 AI 调用，返回 hold/close/trim 决策。"""
    ticker = position.get("ticker", "")
    ticker_history = await _gather_history_for_ticker(ticker, _PER_TICKER_HISTORY)
    prompt = _build_per_position_prompt(position, insights_ctx, ticker_history, risk_status)

    try:
        raw = await _minimax_request(prompt, max_tokens=800, temperature=0.3, timeout=60)
    except Exception as e:
        logger.warning("advisor[position#%s] AI call failed: %s", position.get("id"), e)
        return {"ok": False, "position_id": position.get("id"), "error": f"ai_call_failed:{e}"}

    parsed = _extract_json(raw)
    if not isinstance(parsed, dict):
        logger.warning("advisor[position#%s] parse failed: %s", position.get("id"), (raw or "")[:200])
        return {"ok": False, "position_id": position.get("id"), "error": "json_parse_failed"}

    action = parsed.get("action", "hold")
    if action not in ("hold", "close", "trim"):
        action = "hold"
        parsed["action"] = "hold"

    parsed["ticker"] = ticker
    parsed["direction"] = position.get("direction")
    parsed["position_id"] = position.get("id")
    parsed["ok"] = True
    return parsed


def _dedup_decisions(decisions: list[dict]) -> list[dict]:
    """同 ticker 多个 decision → 取 confidence 最高的（反向冲突记 conflict）。"""
    by_ticker: dict[str, list[dict]] = {}
    for d in decisions:
        tk = d.get("ticker", "")
        by_ticker.setdefault(tk, []).append(d)

    out: list[dict] = []
    for tk, group in by_ticker.items():
        if len(group) == 1:
            out.append(group[0])
            continue
        # 多个：检测方向冲突
        directions = {g.get("direction") for g in group if g.get("direction")}
        if len(directions) > 1:
            # 反向冲突：取 confidence 最高，并在 reasoning 里记 conflict
            best = max(group, key=lambda x: float(x.get("confidence", 0)))
            losers = [g for g in group if g is not best]
            best["reasoning"] = (
                f"⚠️ 同 ticker {tk} 反向冲突 ({len(group)} 个候选), "
                f"取 confidence={best.get('confidence'):.2f} 的方向 {best.get('direction')}. "
                + best.get("reasoning", "")
            )
            out.append(best)
        else:
            # 同方向多份（如 AI 重复推）→ 取 confidence 最高的
            best = max(group, key=lambda x: float(x.get("confidence", 0)))
            out.append(best)
    return out


# ═════════════════════════════════════════════════════════
# 写 DB（与 v1.2.1 兼容）
# ═════════════════════════════════════════════════════════

async def _write_decisions(
    decision_date: str,
    result: dict,
    strategy_id: Optional[int],
    recent_summary_position_ids: list[int] = None,
    position_origin_decision: dict[int, int] = None,
    universe_size: int = 0,
    candidate_tickers: list[str] = None,
) -> int:
    recent_summary_position_ids = recent_summary_position_ids or []
    position_origin_decision = position_origin_decision or {}
    candidate_tickers = candidate_tickers or []
    candidate_tickers_json = json.dumps(candidate_tickers, ensure_ascii=False)
    n = 0
    try:
        async with get_db() as db:
            now = int(time.time())
            recent_summary_ids_json = json.dumps(recent_summary_position_ids, ensure_ascii=False)

            # Recommendations
            for rec in result.get("recommendations", []):
                # ticker post-processing（最后兜底）
                tk = _normalize_ticker(rec.get("ticker", ""))
                await db.execute(
                    """INSERT INTO trade_decisions
                       (decision_date, decision_type, ticker, tv_ticker, direction, action,
                        confidence, horizon, reasoning, supporting_themes, supporting_news_ids, risks,
                        status, references_decision_ids, references_summary_ids, references_strategy_id,
                        universe_size, candidate_tickers, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?,
                               ?, ?, ?)""",
                    (
                        decision_date,
                        "recommendation",
                        tk,
                        rec.get("tv_ticker") or yfinance_to_tv(tk),
                        rec.get("direction", "long"),
                        "open",
                        float(rec.get("confidence", 0.5)),
                        rec.get("horizon", "daily"),
                        rec.get("reasoning", ""),
                        json.dumps(rec.get("supporting_themes", []), ensure_ascii=False),
                        json.dumps(rec.get("supporting_news_ids", [])),
                        json.dumps(rec.get("risks", []), ensure_ascii=False),
                        "[]",
                        recent_summary_ids_json,
                        strategy_id,
                        int(universe_size) if universe_size else 0,
                        candidate_tickers_json,
                        now,
                    ),
                )
                n += 1

            # Holdings advice
            for h in result.get("holdings_advice", []):
                pos_id = h.get("position_id")
                if pos_id is None:
                    continue
                origin_decision_id = position_origin_decision.get(pos_id)
                refs_decisions_json = json.dumps([origin_decision_id] if origin_decision_id else [], ensure_ascii=False)
                await db.execute(
                    """INSERT INTO trade_decisions
                       (decision_date, decision_type, ticker, tv_ticker, direction, action,
                        confidence, horizon, reasoning, supporting_themes, supporting_news_ids, risks,
                        status, references_decision_ids, references_summary_ids, references_strategy_id,
                        universe_size, candidate_tickers, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?,
                               ?, ?, ?)""",
                    (
                        decision_date,
                        "holding_advice",
                        h.get("ticker", ""),
                        h.get("tv_ticker"),
                        h.get("direction", "long"),
                        h.get("action", "hold"),
                        float(h.get("confidence", 0.5)),
                        h.get("horizon", "daily"),
                        h.get("reasoning", ""),
                        json.dumps(h.get("supporting_themes", []), ensure_ascii=False),
                        json.dumps(h.get("supporting_news_ids", [])),
                        json.dumps(h.get("risks", []), ensure_ascii=False),
                        refs_decisions_json,
                        recent_summary_ids_json,
                        strategy_id,
                        int(universe_size) if universe_size else 0,
                        candidate_tickers_json,
                        now,
                    ),
                )
                n += 1

            await db.commit()

            if strategy_id is not None and n > 0:
                try:
                    await db.execute(
                        "UPDATE strategy_adjustments SET applied_count = applied_count + ? WHERE id = ?",
                        (n, strategy_id),
                    )
                    await db.commit()
                except Exception as e:
                    logger.warning("_write_decisions: bump applied_count failed: %s", e)
    except Exception as e:
        logger.error("_write_decisions failed: %s", e)
        raise
    return n


# ═════════════════════════════════════════════════════════
# 主入口（orchestrator）
# ═════════════════════════════════════════════════════════

async def run_advisor(decision_date: Optional[str] = None) -> dict:
    """单品种独立 AI 决策 orchestrator。

    流程：
    1. 共享 context 收集（4 period insights / open positions / summaries / strategy / risk）
    2. 构造 candidate universe
    3. 遍历 universe：每个 ticker 一次 AI call
    4. 遍历 open positions：每个 position 一次 AI call
    5. 去重 + 反向冲突检测
    6. 写 trade_decisions + bump applied_count

    Returns: {ok, decision_date, recommendations, holdings_advice, wrote,
              universe_size, skipped, errors, strategy_id}
    """
    if not decision_date:
        decision_date = time.strftime("%Y-%m-%d", time.localtime(time.time() + 8 * 3600))

    # 1. 共享 context
    insights_ctx = await _gather_insights_context()
    if not insights_ctx:
        return {"ok": False, "error": "no_period_insights", "wrote": 0}

    open_positions = await _gather_open_positions()
    summaries_all = await _gather_recent_summaries(limit=10)
    strategy = await _gather_latest_strategy()
    risk_status = get_status()

    # 2. Universe
    universe = await _build_ticker_universe(insights_ctx, open_positions, summaries_all)
    if not universe:
        return {"ok": False, "error": "empty_universe", "wrote": 0}

    # 3. Per-ticker open decisions
    raw_open_decisions: list[dict] = []
    ticker_errors: list[dict] = []
    for ticker in universe:
        try:
            decision = await _evaluate_ticker_open(
                ticker, insights_ctx, open_positions, summaries_all,
                strategy, risk_status, len(universe),
            )
            if decision.get("ok") and decision.get("action") == "open":
                raw_open_decisions.append(decision)
            elif decision.get("ok") and decision.get("action") == "skip":
                logger.info("advisor[%s] skip: %s", ticker, decision.get("skip_reason", "—"))
            else:
                ticker_errors.append({"ticker": ticker, "error": decision.get("error")})
        except Exception as e:
            logger.warning("advisor[%s] exception: %s", ticker, e)
            ticker_errors.append({"ticker": ticker, "error": str(e)})

    # 4. Per-position hold advice
    holdings_advice: list[dict] = []
    for pos in open_positions:
        try:
            advice = await _evaluate_position_hold(pos, insights_ctx, risk_status)
            if advice.get("ok"):
                holdings_advice.append(advice)
        except Exception as e:
            logger.warning("advisor[position#%s] exception: %s", pos.get("id"), e)

    # 5. 去重
    open_decisions = _dedup_decisions(raw_open_decisions)

    # 6. 写 DB
    strategy_id = strategy.get("id") if strategy else None
    recent_summary_position_ids = [s.get("position_id") for s in summaries_all if s.get("position_id") is not None]
    position_origin_decision = {p["id"]: p.get("decision_id") for p in open_positions if p.get("decision_id") is not None}

    try:
        wrote = await _write_decisions(
            decision_date,
            {"recommendations": open_decisions, "holdings_advice": holdings_advice},
            strategy_id,
            recent_summary_position_ids=recent_summary_position_ids,
            position_origin_decision=position_origin_decision,
            universe_size=len(universe),
            candidate_tickers=universe,
        )
    except Exception as e:
        logger.error("Write decisions failed: %s", e)
        return {"ok": False, "error": f"db_write_failed: {e}", "wrote": 0}

    return {
        "ok": True,
        "decision_date": decision_date,
        "recommendations": open_decisions,
        "holdings_advice": holdings_advice,
        "wrote": wrote,
        "universe_size": len(universe),
        "universe": universe,
        "skipped": len(universe) - len(raw_open_decisions),
        "errors": ticker_errors,
        "strategy_id": strategy_id,
    }