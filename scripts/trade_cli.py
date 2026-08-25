"""
Trade CLI - 命令行入口触发单个 AI 交易 role，无需启动 web。

用法:
    python -m scripts.trade_cli advisor [--date YYYY-MM-DD]
    python -m scripts.trade_cli review
    python -m scripts.trade_cli reflect [--date YYYY-MM-DD]
    python -m scripts.trade_cli pause
    python -m scripts.trade_cli resume
    python -m scripts.trade_cli status
    python -m scripts.trade_cli --help
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
import traceback


def _print_json(obj: dict) -> None:
    """Pretty-print a result dict as JSON."""
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def _print_summary(result: dict) -> None:
    """Print a brief one-line summary above the JSON dump."""
    ok = result.get("ok")
    phase = result.get("phase") or result.get("error", "")
    if ok:
        print(f"[OK] phase={phase}")
    else:
        print(f"[FAIL] {result.get('error', 'unknown_error')}")


async def _run_advisor(date_str: str | None) -> dict:
    from pipeline.trade_orchestrator import run_daily_cycle

    return await run_daily_cycle(decision_date=date_str)


async def _run_review() -> dict:
    from pipeline.trade_orchestrator import run_review_cycle

    return await run_review_cycle()


async def _run_reflect(date_str: str | None) -> dict:
    from pipeline.trade_reflector import run_reflection

    return await run_reflection(adjustment_date=date_str)


def _run_pause() -> dict:
    from core.risk_guard import set_ai_paused, get_status

    set_ai_paused(True)
    return get_status()


def _run_resume() -> dict:
    from core.risk_guard import set_ai_paused, get_status

    set_ai_paused(False)
    return get_status()


def _run_status() -> dict:
    from core.risk_guard import get_status

    return get_status()


def _validate_date(date_str: str) -> str:
    """Validate YYYY-MM-DD and return the value if valid, else argparse error."""
    try:
        time.strptime(date_str, "%Y-%m-%d")
    except ValueError:
        from argparse import ArgumentTypeError

        raise ArgumentTypeError(f"date must be YYYY-MM-DD, got {date_str!r}")
    return date_str


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="trade_cli",
        description="TradingView News Analyzer - AI 交易 CLI (无需 web)",
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_advisor = sub.add_parser("advisor", help="触发 Advisor + Executor (每天 04:01)")
    p_advisor.add_argument(
        "--date",
        type=_validate_date,
        default=None,
        help="决策日期 YYYY-MM-DD (默认今天 Asia/Shanghai)",
    )

    p_review = sub.add_parser("review", help="触发 Closer + Summarizer (每 6h)")

    p_reflect = sub.add_parser("reflect", help="触发 Reflector (每天 23:00)")
    p_reflect.add_argument(
        "--date",
        type=_validate_date,
        default=None,
        help="adjustment_date YYYY-MM-DD (默认今天 Asia/Shanghai)",
    )

    sub.add_parser("pause", help="紧急暂停所有 AI 操作")
    sub.add_parser("resume", help="恢复 AI 操作")
    sub.add_parser("status", help="查看状态 (持仓 / 限额 / 今日 P&L)")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        if args.cmd == "advisor":
            result = asyncio.run(_run_advisor(args.date))
        elif args.cmd == "review":
            result = asyncio.run(_run_review())
        elif args.cmd == "reflect":
            result = asyncio.run(_run_reflect(args.date))
        elif args.cmd == "pause":
            result = _run_pause()
        elif args.cmd == "resume":
            result = _run_resume()
        elif args.cmd == "status":
            result = _run_status()
        else:
            parser.print_help()
            return 2

        _print_summary(result)
        _print_json(result)

        # Exit code: 0 on success, 1 on expected failure (AI_PAUSED, no_period_insights, etc.)
        return 0 if result.get("ok") else 1

    except SystemExit:
        raise
    except Exception as e:
        # Specific friendly messages for known expected errors
        err_str = str(e)
        if "AI_PAUSED" in err_str:
            print("[FAIL] AI 已暂停 - 请先 `python -m scripts.trade_cli resume`")
            return 1
        if "no_period_insights" in err_str:
            print(
                "[FAIL] 今日 period insight 尚未生成 - "
                "请先运行 pipeline/period_insights 或等待 04:00 周期"
            )
            return 1
        # Unknown - print traceback
        print(f"[ERROR] Unhandled exception: {e}", file=sys.stderr)
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    sys.exit(main())
