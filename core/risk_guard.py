"""
Risk Guard: enforce AI 自主交易代理的 risk limits.

3 hard limits (configurable via config/settings.py + DB):
  - MAX_POSITION_USD: per-trade max USD
  - MAX_TICKER_USD: per-ticker cumulative USD (across open positions)
  - MAX_DAILY_LOSS: if today's realized P&L <= this, halt (USD, negative)

MAX_POSITIONS 已移除（v1.2.1：用户要求"上限不限"）。该字段保留为 0 sentinel
用于前端展示"无限制"。

Plus AI_PAUSED flag: user can emergency-pause all AI operations.

State (in-memory + persisted in DB table `system_state`):
  - AI_PAUSED (key='ai_paused', value='1' or '0')
"""
from __future__ import annotations

import logging
import sqlite3
import time
from typing import Optional

from config import settings
from core.ticker_mapping import canonical_ticker

logger = logging.getLogger(__name__)


# ── AI_PAUSED (persisted in DB system_state) ───────────────────

def _db_path() -> str:
    """Locate SQLite DB path. settings.DB_PATH or default."""
    return getattr(settings, "DB_PATH", "data/tv_news.db")


def is_ai_paused() -> bool:
    """Read AI_PAUSED from system_state table. Default False."""
    try:
        with sqlite3.connect(_db_path(), timeout=5) as conn:
            row = conn.execute(
                "SELECT value FROM system_state WHERE key = ?", ("ai_paused",)
            ).fetchone()
        return bool(row and row[0] == "1")
    except Exception as e:
        logger.warning("is_ai_paused read failed: %s", e)
        return True


def set_ai_paused(paused: bool) -> None:
    """Persist AI_PAUSED to system_state. INSERT OR REPLACE."""
    try:
        with sqlite3.connect(_db_path(), timeout=5) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                ("ai_paused", "1" if paused else "0", int(time.time())),
            )
            conn.commit()
    except Exception as e:
        logger.error("set_ai_paused failed: %s", e)
        raise


# ── Position accounting (read from DB on every check) ──────────

def _count_open_positions() -> int:
    try:
        with sqlite3.connect(_db_path(), timeout=5) as conn:
            row = conn.execute(
                "SELECT COUNT(*) FROM trade_positions WHERE current_status='open'"
            ).fetchone()
        return int(row[0]) if row else 0
    except Exception as e:
        logger.warning("_count_open_positions failed: %s", e)
        return None


def _sum_open_ticker_usd(ticker: str) -> float:
    try:
        target = canonical_ticker(ticker)
        with sqlite3.connect(_db_path(), timeout=5) as conn:
            row = conn.execute(
                """SELECT ticker, quantity_usd FROM trade_positions
                   WHERE current_status='open'"""
            ).fetchall()
        return sum(
            float(quantity or 0)
            for row_ticker, quantity in row
            if canonical_ticker(row_ticker) == target
        )
    except Exception as e:
        logger.warning("_sum_open_ticker_usd failed: %s", e)
        return None


def _today_realized_pnl(as_of_date: Optional[str] = None) -> float:
    try:
        with sqlite3.connect(_db_path(), timeout=5) as conn:
            if as_of_date:
                row = conn.execute(
                    """SELECT COALESCE(SUM(realized_pnl), 0) FROM trade_history
                       WHERE exit_date = ?""",
                    (as_of_date,),
                ).fetchone()
            else:
                row = conn.execute(
                    """SELECT COALESCE(SUM(realized_pnl), 0) FROM trade_history
                       WHERE exit_date = strftime('%Y-%m-%d', 'now', '+8 hours')"""
                ).fetchone()
        return float(row[0]) if row else 0.0
    except Exception as e:
        logger.warning("_today_realized_pnl failed: %s", e)
        return None


# ── Limits (from settings.py) ───────────────────────────────────

def max_position_usd() -> float:
    return float(getattr(settings, "MAX_POSITION_USD", 100.0))


def max_ticker_usd() -> float:
    return float(getattr(settings, "MAX_TICKER_USD", 500.0))


def max_positions() -> int:
    return int(getattr(settings, "MAX_POSITIONS", 5))


def max_daily_loss() -> float:
    """Returns NEGATIVE number. e.g. -300 means halt if today's P&L <= -300."""
    return float(getattr(settings, "MAX_DAILY_LOSS", -300.0))


# ── Risk check ────────────────────────────────────────────────

def check_recommendation(
    ticker: str,
    quantity_usd: float,
    horizon: str = "",
    as_of_date: Optional[str] = None,
) -> tuple[bool, str]:
    """
    Check if a new recommendation is allowed under current risk limits.

    Returns (allow: bool, reason: str).
    reason='ok' when allowed.
    """
    # 1. AI paused?
    if is_ai_paused():
        return False, "风险状态不可用或 AI 已暂停 (AI_PAUSED=true)"

    # 2. Daily loss limit hit?
    today_pnl = _today_realized_pnl(as_of_date=as_of_date)
    if today_pnl is None:
        return False, "风险状态不可用：无法读取当日已实现盈亏"
    if today_pnl <= max_daily_loss():
        return False, f"今日亏损 {today_pnl:.2f} ≤ 熔断 {max_daily_loss():.2f}，AI 自动停止今日交易"

    # 3. Per-ticker cumulative limit?
    ticker = canonical_ticker(ticker)
    already = _sum_open_ticker_usd(ticker)
    if already is None:
        return False, "风险状态不可用：无法读取当前持仓敞口"
    if already + quantity_usd > max_ticker_usd():
        return False, f"{ticker} 累计 {already + quantity_usd:.2f} > 上限 {max_ticker_usd():.2f} (已持仓 {already:.2f})"

    # 4. Per-trade limit?
    if quantity_usd > max_position_usd():
        return False, f"单笔 {quantity_usd:.2f} > 上限 {max_position_usd():.2f}"

    return True, "ok"


def get_status(as_of_date: Optional[str] = None) -> dict:
    """Snapshot of all risk states for UI display."""
    return {
        "ai_paused": is_ai_paused(),
        "max_position_usd": max_position_usd(),
        "max_ticker_usd": max_ticker_usd(),
        "max_positions": max_positions(),
        "max_daily_loss": max_daily_loss(),
        "current_open_positions": _count_open_positions(),
        "today_realized_pnl": _today_realized_pnl(as_of_date=as_of_date),
    }
