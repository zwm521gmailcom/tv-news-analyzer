"""Replay the AI paper-trading loop over historical insight dates.

This command is destructive only to derived trade-result tables and requires
``--confirm-reset``.  It always exports those tables before resetting them.

Examples:
    python -m scripts.replay_trades --confirm-reset
    python -m scripts.replay_trades --confirm-reset --start 2026-08-23 --end 2026-08-28
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sqlite3
import sys
import time
from pathlib import Path


def _project_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _db_path() -> str:
    sys.path.insert(0, _project_root())
    from config import settings

    return getattr(settings, "DB_PATH", os.path.join(_project_root(), "data", "tv_news.db"))


def backup_trade_state(db_path: str, backup_dir: str | None = None) -> str:
    """Export only the four derived trade tables before a replay reset."""
    from pipeline.trade_replay import TRADE_RESULT_TABLES

    target_dir = Path(backup_dir or os.path.join(_project_root(), "backups"))
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / f"trade_replay_before_{time.strftime('%Y%m%d_%H%M%S')}.json"

    with sqlite3.connect(db_path) as conn:
        payload = {}
        for table in TRADE_RESULT_TABLES:
            cur = conn.execute(f"SELECT * FROM {table}")
            columns = [item[0] for item in cur.description]
            payload[table] = {
                "columns": columns,
                "rows": [list(row) for row in cur.fetchall()],
            }
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(target)


def _compact_result(result: dict) -> dict:
    days = []
    for item in result.get("days", []):
        daily = item.get("daily") or {}
        review = item.get("review") or {}
        reflection = item.get("reflection") or {}
        days.append({
            "date": item.get("date"),
            "daily_ok": daily.get("ok"),
            "recommendations": (daily.get("advisor") or {}).get("recommendations", 0),
            "executed": (daily.get("executor") or {}).get("executed", 0),
            "failed": (daily.get("executor") or {}).get("failed", 0),
            "review_ok": review.get("ok"),
            "closed": review.get("closed", 0),
            "reflection_ok": reflection.get("ok") if reflection else None,
        })
    return {
        "ok": result.get("ok"),
        "start": result.get("start"),
        "end": result.get("end"),
        "dates": result.get("dates", []),
        "reset": result.get("reset"),
        "counts": result.get("counts"),
        "days": days,
    }


async def _run(args: argparse.Namespace) -> int:
    from pipeline.trade_replay import replay_trade_history

    db_path = _db_path()
    backup_path = backup_trade_state(db_path)
    result = await replay_trade_history(
        start=args.start,
        end=args.end,
        reset=True,
        include_reflection=not args.no_reflection,
    )
    compact = _compact_result(result)
    compact["backup"] = backup_path
    print(json.dumps(compact, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="基于历史四周期洞察回放 Advisor/Executor/Closer/Summarizer/Reflector"
    )
    parser.add_argument("--start", help="回放起始日期 YYYY-MM-DD（默认最近连续完整区间）")
    parser.add_argument("--end", help="回放结束日期 YYYY-MM-DD（默认最近连续完整区间）")
    parser.add_argument(
        "--confirm-reset",
        action="store_true",
        help="确认清理旧 trade_decisions/trade_positions/trade_history/strategy_adjustments",
    )
    parser.add_argument("--no-reflection", action="store_true", help="跳过每日 Reflector")
    args = parser.parse_args()
    if not args.confirm_reset:
        parser.error("历史交易数据将被重建，请明确提供 --confirm-reset")
    return asyncio.run(_run(args))


if __name__ == "__main__":
    raise SystemExit(main())
