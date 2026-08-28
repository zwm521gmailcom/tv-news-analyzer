"""
Build Premium Snapshot — 每日构建资产溢价快照 (v1.2.3+ Phase 1)

用法:
  python -m scripts.build_premium_snapshot                       # 跑 32 个硬编码 ticker
  python -m scripts.build_premium_snapshot --once                # 单次（适合 cron）
  python -m scripts.build_premium_snapshot --category crypto    # 只跑某一类
  python -m scripts.build_premium_snapshot --db /tmp/test.db    # 测试库

Phase 1 默认 universe（4 类 × 8 = 32 个）:
  - Crypto: BTC/ETH/SOL/BNB/XRP/ADA/DOGE/AVAX
  - Stock: AAPL/MSFT/NVDA/GOOGL/AMZN/META/TSLA/JPM
  - Commodity: Gold/Silver/WTI/Brent/Copper/NatGas/Wheat/Corn
  - FX: EURUSD/USDJPY/GBPUSD/USDCHF/AUDUSD/USDCAD/NZDUSD/DXY

Phase 2 会改成 CoinGecko + yfinance Top 100 动态拉取。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

logger = logging.getLogger(__name__)


# 由统一资产注册表提供 fallback，避免脚本和页面维护两套 universe。
from core.universe import FALLBACK_UNIVERSE

DEFAULT_UNIVERSE: dict[str, list[str]] = {
    category: list(tickers) for category, tickers in FALLBACK_UNIVERSE.items()
}

# A failed data-source run must never become the newest market snapshot.  The
# UI can still show the full registry with unavailable rows, while the
# summary stays anchored to the last publishable snapshot.
MIN_PUBLISH_COVERAGE = 0.80


def should_publish_snapshot(configured_count: int, fetched_count: int,
                            min_coverage: float = MIN_PUBLISH_COVERAGE,
                            category: str | None = None) -> bool:
    """Return whether a run may replace the all-assets current snapshot.

    Category-scoped runs are useful for diagnostics, but must never publish a
    partial snapshot under the same timestamp: the API selects the newest
    timestamp as the current universe and would otherwise regress to one
    category (the original source of the 31-asset incident).
    """
    if configured_count <= 0 or fetched_count < 0:
        return False
    if category:
        return False
    return fetched_count / configured_count >= min_coverage


def get_universe_safe(category=None, force_refresh=False):
    """从 core.universe 拉最多 550 个资产；失败时降级到统一 fallback。"""
    try:
        from core.universe import get_universe
        u = get_universe(force_refresh=force_refresh)
        if u and len({ticker for tickers in u.values() for ticker in tickers}) >= 400:
            if category:
                return {category: u.get(category, [])}
            return u
        logger.warning("core.universe 返回数据不全，降级到 DEFAULT_UNIVERSE")
    except Exception as e:
        logger.warning("core.universe 获取失败 (%s)，降级到 DEFAULT_UNIVERSE", e)
    if category:
        return {category: DEFAULT_UNIVERSE.get(category, [])}
    return dict(DEFAULT_UNIVERSE)


def normalize_universe(universe: dict[str, list[str]]) -> dict[str, list[str]]:
    """在请求价格前按主分类顺序去重，避免写入顺序决定分类归属。"""
    seen: set[str] = set()
    normalized: dict[str, list[str]] = {}
    for category, tickers in universe.items():
        normalized[category] = []
        for ticker in tickers:
            if ticker and ticker not in seen:
                seen.add(ticker)
                normalized[category].append(ticker)
    return normalized


def build_snapshot_report(
    configured_count: int,
    unique_count: int,
    results: list[dict],
    skipped: list[str],
) -> dict:
    """汇总一次回填的覆盖质量，供 dry-run 和日志复用。"""
    category_counts: dict[str, int] = {}
    complete = 0
    partial = 0
    for result in results:
        category = result.get("category", "unknown")
        category_counts[category] = category_counts.get(category, 0) + 1
        if result.get("ma_500") is not None:
            complete += 1
        else:
            partial += 1
    return {
        "configured_count": configured_count,
        "unique_count": unique_count,
        "fetched_count": len(results),
        "complete_500d_count": complete,
        "partial_count": partial,
        "skipped_count": len(skipped),
        "skipped": list(skipped),
        "category_counts": category_counts,
    }


async def snapshot_one(
    ticker: str,
    category: str,
    days_back: int = 500,   # 实际取最远 horizon 天前的 ±5 天窗口
    sleep_between: float = 0.05,
) -> dict | None:
    """拉一个 ticker 的 premium snapshot（v1.2.4+ 5-horizon 设计）。

    实际拉 5 个 horizon（200/300/365/400/500 天前）× ±5 天 = 55 个数据点，
    而非连续 500 天 = 更快且保留长周期基线。
    """
    from core.premium_calculator import (
        fetch_current_price,
        fetch_key_dates_data,
        compute_premium_snapshot_v2,
    )

    current = fetch_current_price(ticker)
    if current is None or current <= 0:
        logger.warning("[%s] no current price, skip", ticker)
        return None

    # 根据 days_back 自动选择 horizons（确保覆盖到 days_back 天前）
    from core.premium_calculator import DEFAULT_HORIZONS
    if days_back >= 500:
        horizons = DEFAULT_HORIZONS  # (200, 300, 365, 400, 500)
    elif days_back >= 400:
        horizons = (200, 300, 365, 400)
    elif days_back >= 365:
        horizons = (200, 300, 365)
    elif days_back >= 300:
        horizons = (200, 300)
    elif days_back >= 200:
        horizons = (200,)
    else:
        # 旧行为（<200 天）降级：拉连续历史价算 SMA
        return _snapshot_one_legacy(ticker, category, days_back, sleep_between)

    mas = fetch_key_dates_data(
        ticker,
        horizons=horizons,
        sleep_between=sleep_between,
        asset_category=category,
    )
    if all(v is None for v in mas.values()):
        logger.warning("[%s] no key-dates data, skip", ticker)
        return None

    snap = compute_premium_snapshot_v2(
        ticker=ticker,
        category=category,
        current_price=current,
        mas=mas,
    )
    logger.info(
        "[%s] price=%.2f ma200=%.2f ma500=%.2f prem200=%.2f%% prem500=%.2f%% pts=%d",
        ticker,
        snap["current_price"],
        snap["ma_200"] or 0,
        snap["ma_500"] or 0,
        snap["premium_pct_ma200"] or 0,
        snap["premium_pct_ma500"] or 0,
        snap["data_points"],
    )
    return snap


def _snapshot_one_legacy(ticker, category, days_back, sleep_between):
    """旧实现（<200 天时降级用）— 连续拉历史价 + SMA。"""
    from core.premium_calculator import (
        fetch_historical_closes,
        compute_premium_snapshot,
    )
    historical = fetch_historical_closes(ticker, days_back=days_back, sleep_between=sleep_between)
    if not historical:
        return None
    snap = compute_premium_snapshot(
        ticker=ticker, category=category, current_price=0, historical_closes=historical,
    )
    snap["note"] = "legacy SMA path"
    return snap


async def main_async(args):
    # 1. 准备 DB
    from config import settings as s
    from db.database import init_db, get_db
    if args.db:
        s.DB_PATH = args.db
    await init_db()

    # 2. 选择 universe（动态 Top 100 via core.universe，失败降级 fallback）
    raw_categories = get_universe_safe(category=args.category, force_refresh=False)
    configured_count = sum(len(tickers) for tickers in raw_categories.values())
    categories = normalize_universe(raw_categories)
    unique_count = sum(len(tickers) for tickers in categories.values())

    # 3. snapshot_at（默认今天 Asia/Shanghai 00:00）
    if args.snapshot_date:
        # 用户指定日期 → 用那天 00:00:00 (Asia/Shanghai) 作为 snapshot_at
        from datetime import datetime as _dt
        dt = _dt.strptime(args.snapshot_date, "%Y-%m-%d")
        snapshot_at = int(dt.replace(tzinfo=timezone(timedelta(hours=8))).timestamp())
    else:
        from datetime import datetime as _dt
        snapshot_at = int(_dt.now(timezone(timedelta(hours=8))).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())

    # 4. 遍历 universe
    results = []
    skipped = []
    for cat, tickers in categories.items():
        for ticker in tickers:
            try:
                snap = await snapshot_one(ticker, cat, days_back=args.days, sleep_between=0.05)
                if snap:
                    snap["snapshot_at"] = snapshot_at
                    results.append(snap)
                else:
                    skipped.append(ticker)
            except Exception as e:
                logger.error("[%s] snapshot failed: %s", ticker, e)
                skipped.append(ticker)
            if not args.no_sleep:
                time.sleep(0.1)  # 避免 API 限速

    report = build_snapshot_report(configured_count, unique_count, results, skipped)
    publishable = should_publish_snapshot(unique_count, len(results), category=args.category)
    report["publishable"] = publishable
    if args.category:
        report["publish_reason"] = "category-scoped run cannot replace all-assets snapshot"
    else:
        report["publish_reason"] = (
            "coverage below 80%" if not publishable else "coverage threshold met"
        )
    logger.info("premium snapshot report: %s", json.dumps(report, ensure_ascii=False))

    # 5. 写 DB (INSERT OR REPLACE 处理同一 snapshot/ticker 的逻辑冲突)
    written = 0
    if not args.dry_run and results and publishable:
        async with get_db() as db:
            for r in results:
                try:
                    await db.execute(
                        """INSERT OR REPLACE INTO asset_premium
                           (snapshot_at, ticker, category, current_price,
                            ma_200, ma_300, ma_365, ma_400, ma_500,
                            premium_pct_ma200, premium_pct_ma300, premium_pct_ma365, premium_pct_ma400, premium_pct_ma500,
                            data_points, source, note, created_at)
                           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        (
                            r["snapshot_at"],
                            r["ticker"],
                            r["category"],
                            r["current_price"],
                            r.get("ma_200"),
                            r.get("ma_300"),
                            r.get("ma_365"),
                            r.get("ma_400"),
                            r.get("ma_500"),
                            r.get("premium_pct_ma200"),
                            r.get("premium_pct_ma300"),
                            r.get("premium_pct_ma365"),
                            r.get("premium_pct_ma400"),
                            r.get("premium_pct_ma500"),
                            r.get("data_points", 0),
                            r.get("source", "price_client"),
                            r.get("note"),
                            int(time.time()),
                        ),
                    )
                    written += 1
                except Exception as e:
                    logger.error("DB write failed for %s: %s", r["ticker"], e)
            await db.commit()
        print(f"[build_premium_snapshot] wrote {written} rows to {s.DB_PATH}")
    elif not args.dry_run and results:
        print(
            f"[build_premium_snapshot] NOT published: coverage "
            f"{len(results)}/{unique_count} is not an all-assets publish; existing snapshots preserved"
        )
    elif args.dry_run:
        action = "would write" if publishable else "would NOT publish"
        print(f"[build_premium_snapshot] DRY RUN: {action} {len(results)} rows")

    # 6. 汇总
    print()
    print("=" * 60)
    print("Summary")
    print("=" * 60)
    print(f"Total: {len(results)} ok / {len(skipped)} skipped")
    print(
        f"Coverage: configured={report['configured_count']} unique={report['unique_count']} "
        f"complete_500d={report['complete_500d_count']} partial={report['partial_count']}"
    )
    print(f"Snapshot at: {datetime.fromtimestamp(snapshot_at, tz=timezone(timedelta(hours=8))).isoformat()}")
    print(f"DB: {s.DB_PATH}")
    if skipped:
        print(f"Skipped tickers: {skipped[:5]}{'...' if len(skipped) > 5 else ''}")

    # 7. 分类统计
    if results:
        by_cat = {}
        for r in results:
            by_cat.setdefault(r["category"], []).append(r)
        for cat, snaps in by_cat.items():
            # v1.2.3+: 用 ma500 (最久) 作为基线判断高估/低估
            n_overvalued = sum(1 for s in snaps if (s.get("premium_pct_ma500") or 0) > 0)
            n_undervalued = sum(1 for s in snaps if (s.get("premium_pct_ma500") or 0) < 0)
            avg_prem = sum(s.get("premium_pct_ma500") or 0 for s in snaps) / len(snaps)
            print(f"  {cat:10} {len(snaps):3} ok | overvalued={n_overvalued} undervalued={n_undervalued} avg_premium500={avg_prem:+.1f}%")

    # v1.2.4+: 返 dict 给 scheduler（避免 NoneType 错误）
    return {
        "wrote": written,
        "skipped": len(skipped),
        "skipped_tickers": list(skipped)[:20],
        "total_ok": len(results),
        "snapshot_at": snapshot_at,
        "publishable": publishable,
        "published": bool(not args.dry_run and publishable and written > 0),
    }


def main():
    parser = argparse.ArgumentParser(description="构建资产溢价快照")
    parser.add_argument("--db", type=str, default=None, help="覆盖 DB 路径")
    parser.add_argument("--category", type=str, default=None, choices=list(DEFAULT_UNIVERSE.keys()),
                        help="只跑某一类并做诊断；不会替换全部资产当前快照")
    parser.add_argument("--days", type=int, default=500, help="拉到最远多少天前的历史窗口（默认 500）")
    parser.add_argument("--snapshot-date", type=str, default=None,
                        help="snapshot_at 用这一天（YYYY-MM-DD，Asia/Shanghai 00:00）")
    parser.add_argument("--once", action="store_true", help="单次跑（同默认））")
    parser.add_argument("--dry-run", action="store_true", help="不写 DB，只打印")
    parser.add_argument("--no-sleep", action="store_true", help="禁用 ticker 之间的 sleep")
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
