"""
Simulate Trades - 生成模拟 trade_history + trade_positions + trade_decisions 数据，
让 Reflector（每日 23:00 跑的自我反思）有实际数据可总结。

跟项目"永不删数据"红线对齐：默认如果 DB 已有 >5 笔 trade_history 就拒绝运行
（除非 --force），避免覆盖真实手动平仓记录。

用法:
    # 默认：生成 30 笔，覆盖 10 个常见 ticker，30 天时间范围
    python -m scripts.simulate_trades

    # 指定参数
    python -m scripts.simulate_trades --count 50 --days 60 --db /path/to/test.db --force

    # 只生成历史，不跑 Reflector
    python -m scripts.simulate_trades --count 5 --no-reflect

    # 自定义 ticker
    python -m scripts.simulate_trades --tickers BTC-USD,ETH-USD,GC=F
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sqlite3
import sys
import time
from datetime import datetime, timedelta


# ── 默认 ticker 列表（覆盖 crypto / 股指 / 大宗 / FX / 利率） ─────
DEFAULT_TICKERS: tuple[str, ...] = (
    "BTC-USD", "ETH-USD", "GC=F", "^GSPC", "EURUSD=X",
    "BZ=F", "SOL-USD", "DOGE-USD", "^TNX", "^N225",
)

# 可选 tags（让 Reflector 有 pattern 可学）
TAG_POOL: tuple[str, ...] = (
    "btc", "eth", "gold", "macro", "fed-policy",
    "rate-sensitive", "long-bias", "short-bias",
    "weekly-trend", "momentum", "mean-reversion",
    "crypto-volatility", "safe-haven", "energy",
)


def _today_str(offset_days: int = 0) -> str:
    """Asia/Shanghai 风格的今天日期，可选偏移天数。"""
    return time.strftime(
        "%Y-%m-%d",
        time.localtime(time.time() + 8 * 3600 - offset_days * 86400),
    )


def _project_root() -> str:
    """项目根目录 (scripts/ 上一级)"""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _get_db_path(args_db):
    """CLI --db 优先；否则 config.settings.DB_PATH。"""
    sys.path.insert(0, _project_root())
    if args_db:
        return args_db
    from config import settings
    return getattr(settings, "DB_PATH", os.path.join(_project_root(), "data", "tv_news.db"))


def _count_trade_history(db_path: str) -> int:
    """统计 DB 中 trade_history 行数（用于保护真实数据）。"""
    try:
        conn = sqlite3.connect(db_path)
        cur = conn.execute("SELECT COUNT(*) FROM trade_history")
        n = cur.fetchone()[0]
        conn.close()
        return int(n)
    except Exception:
        # DB 还不存在 → 0 行
        return 0


async def _generate_one(ticker: str, days_back: int, idx: int):
    """生成 1 笔模拟交易：拉历史价 → 算 P&L → 写 3 张表。"""
    from core import ticker_mapping
    from core.price_client import get_close
    from db.database import get_db

    # ── 随机选 entry / exit 日期 ──
    entry_offset = random.randint(max(2, days_back - 5), max(3, days_back))
    held_days = random.randint(1, 10)
    exit_offset = max(0, entry_offset - held_days)

    entry_date = (datetime.now() - timedelta(days=entry_offset)).strftime("%Y-%m-%d")
    exit_date = (datetime.now() - timedelta(days=exit_offset)).strftime("%Y-%m-%d")

    # ── 拉历史价 ──
    entry_price = get_close(ticker, entry_date)
    exit_price = get_close(ticker, exit_date)
    if not entry_price or not exit_price or entry_price <= 0 or exit_price <= 0:
        return None

    # ── 随机方向（55% long / 45% short） ──
    direction = random.choices(["long", "short"], weights=[0.55, 0.45])[0]
    quantity_usd = float(random.randint(50, 150))

    if direction == "long":
        realized_pnl = (exit_price - entry_price) * (quantity_usd / entry_price)
        realized_pnl_pct = (exit_price - entry_price) / entry_price * 100.0
    else:
        realized_pnl = (entry_price - exit_price) * (quantity_usd / entry_price)
        realized_pnl_pct = (entry_price - exit_price) / entry_price * 100.0

    # ── 随机 tags（让 Reflector 有 pattern 可学）──
    tags = random.sample(list(TAG_POOL), k=random.randint(2, 3))

    # ── 写 3 张表 ──
    now_ts = int(time.time())
    decision_date = entry_date
    confidence = round(random.uniform(0.55, 0.85), 2)
    horizon = random.choice(["daily", "3day", "weekly"])
    tv_ticker = ticker_mapping.yfinance_to_tv(ticker) or ""

    async with get_db() as db:
        cur = await db.execute(
            """INSERT INTO trade_decisions
               (decision_date, decision_type, ticker, tv_ticker, direction, action,
                confidence, horizon, reasoning, supporting_themes, supporting_news_ids,
                risks, status, references_decision_ids, references_summary_ids,
                references_strategy_id, universe_size, candidate_tickers, created_at)
               VALUES (?, 'recommendation', ?, ?, ?, 'open', ?, ?, ?, '[]', '[]',
                       '[]', 'executed', '[]', '[]', NULL, NULL, '[]', ?)""",
            (decision_date, ticker, tv_ticker, direction, confidence, horizon,
             f"[SIM] {ticker} {direction} entry={entry_price:.4f} -> simulated",
             now_ts),
        )
        decision_id = cur.lastrowid

        cur = await db.execute(
            """INSERT INTO trade_positions
               (decision_id, ticker, tv_ticker, direction, entry_price, entry_date,
                quantity_usd, current_status, exit_price, exit_date, exit_reason,
                realized_pnl, realized_pnl_pct, created_at, closed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, 'closed', ?, ?, 'simulated',
                       ?, ?, ?, ?)""",
            (decision_id, ticker, tv_ticker, direction, float(entry_price),
             entry_date, quantity_usd, float(exit_price), exit_date,
             float(realized_pnl), float(realized_pnl_pct), now_ts, now_ts),
        )
        position_id = cur.lastrowid

        summary = (
            f"[SIM] {direction} {ticker} for {held_days}d, "
            f"pnl {realized_pnl_pct:+.1f}%"
        )
        key_turning = random.choice([
            "no major event, closed per plan",
            "trend continued, take-profit triggered",
            "reverse breakout, stop-loss exited",
            "sideways range, time-based exit",
        ])
        logic_accuracy = round(random.uniform(0.5, 0.9), 2)

        await db.execute(
            """INSERT INTO trade_history
               (position_id, ticker, direction, entry_price, exit_price,
                entry_date, exit_date, quantity_usd, realized_pnl, realized_pnl_pct,
                held_days, summary, what_worked, what_didnt, logic_accuracy,
                key_turning_point, tags, related_news_ids, reflection_id,
                generated_at, summary_generated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', '[]', ?,
                       ?, ?, '[]', NULL, ?, ?)""",
            (position_id, ticker, direction, float(entry_price), float(exit_price),
             entry_date, exit_date, quantity_usd, float(realized_pnl),
             float(realized_pnl_pct), held_days, summary, logic_accuracy,
             key_turning, json.dumps(tags, ensure_ascii=False), now_ts, now_ts),
        )
        await db.commit()

    return {
        "ticker": ticker,
        "direction": direction,
        "entry_date": entry_date,
        "exit_date": exit_date,
        "entry_price": entry_price,
        "exit_price": exit_price,
        "realized_pnl": realized_pnl,
        "realized_pnl_pct": realized_pnl_pct,
        "tags": tags,
    }


async def main_async(args):
    """主异步入口。"""
    from config import settings
    from db.database import init_db

    db_path = _get_db_path(args.db)
    settings.DB_PATH = db_path
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)
    await init_db()

    # ── 保护真实数据 ──
    existing = _count_trade_history(db_path)
    if existing > 5 and not args.force:
        print(
            f"[!] DB 已有 {existing} 笔 trade_history。"
            f"用 --force 才继续（默认保护真实数据）"
        )
        return 1

    # ── ticker 列表 ──
    if args.tickers:
        tickers = [t.strip() for t in args.tickers.split(",") if t.strip()]
    else:
        tickers = list(DEFAULT_TICKERS)

    random.seed(args.seed)

    # ── 逐笔生成 ──
    results = []
    failures = []
    attempted = {}
    for i in range(args.count):
        ticker = random.choice(tickers)
        attempted[ticker] = attempted.get(ticker, 0) + 1
        try:
            r = await _generate_one(ticker, args.days, i)
            if r is not None:
                results.append(r)
        except Exception as e:
            failures.append((i, ticker, str(e)))
        if (i + 1) % 10 == 0 or (i + 1) == args.count:
            print(f"[{i + 1}/{args.count}] {len(results)} succeeded, {len(failures)} failed")

    # ── 跑 Reflector ──
    reflect_result = None
    if results and not args.no_reflect:
        try:
            from pipeline.trade_reflector import run_reflection
            reflect_result = await run_reflection(adjustment_date=_today_str())
            ok = reflect_result.get("ok")
            stats = reflect_result.get("stats") or {}
            n = stats.get("total") if isinstance(stats, dict) else "n/a"
            print(f"Reflector: ok={ok} id={reflect_result.get('adjustment_id')} trades={n}")
        except Exception as e:
            print(f"Reflector failed: {e}")
            reflect_result = {"ok": False, "error": str(e)}

    # ── 总结 ──
    pnls = [r["realized_pnl"] for r in results]
    pnl_pcts = [r["realized_pnl_pct"] for r in results]
    wins = sum(1 for p in pnls if p > 0)
    print("\n=== 模拟完成 ===")
    print(f"成功写入: {len(results)}/{args.count}（失败 {len(failures)}）")
    if pnls:
        print(f"胜率: {wins}/{len(pnls)} = {wins / len(pnls) * 100:.0f}%")
        print(f"总 P&L: ${sum(pnls):+.0f}")
        print(f"平均 P&L%: {sum(pnl_pcts) / len(pnl_pcts):+.2f}%")
    print(f"DB: {db_path}")
    if reflect_result is not None:
        print(f"strategy_adjustments: ok={reflect_result.get('ok')}")
    return 0


def main():
    parser = argparse.ArgumentParser(
        description="生成模拟 trade_history 让 Reflector 有数据可总结"
    )
    parser.add_argument("--count", type=int, default=30,
                        help="生成多少笔平仓历史（默认 30）")
    parser.add_argument("--days", type=int, default=30,
                        help="跨多少天（默认 30）")
    parser.add_argument("--db", type=str, default=None,
                        help="覆盖 DB 路径（默认 config.settings.DB_PATH）")
    parser.add_argument("--tickers", type=str, default=None,
                        help="comma-separated ticker list (overrides default 10)")
    parser.add_argument("--force", action="store_true",
                        help="如果 DB 已有 >5 笔 trade_history 也继续（默认 skip）")
    parser.add_argument("--no-reflect", action="store_true",
                        help="不跑 Reflector（只生成 history）")
    parser.add_argument("--seed", type=int, default=42,
                        help="随机种子（默认 42，可重现）")
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main_async(args)))


if __name__ == "__main__":
    main()
