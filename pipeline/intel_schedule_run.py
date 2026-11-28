"""Periodic news-schedule extraction (U2).

Measured: only ~2% of news carries a forward-looking cue, so a 6h window holds
just a couple of candidates (≈474 tokens). Running it is cheap; NOT running it
leaves `/calendar` without its news-derived half entirely.

Extracted schedules are short-lived (most land 0-3 days out), which is why this
runs every 6 hours rather than daily.
"""
from __future__ import annotations

import time

from config import settings
from core import qianwen_client
from pipeline.intel_schedule import (
    build_extraction_prompt,
    persist_extracted,
    validate_extracted,
)

STATE_LAST_AT = "intel_schedule_last_at"
STATE_LAST_STATUS = "intel_schedule_last_status"
STATE_LAST_ERROR = "intel_schedule_last_error"
STATE_LAST_COUNT = "intel_schedule_last_count"

# Only headlines that could plausibly describe a future event are sent.
import re as _re

_CUE = _re.compile(
    r"(将于|定于|预计|到期|交割|听证|公听|升级|维护|停牌|解禁|上线|scheduled|"
    r"due\b|\bwill\b|effective|expire|expiry|launch)",
    _re.IGNORECASE,
)
MAX_CANDIDATES = 40


def is_enabled() -> bool:
    return bool(getattr(settings, "INTEL_SCHEDULE_RUN", True))


def _save_state(key: str, value: str) -> None:
    import sqlite3

    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute(
            """INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value,
                                              updated_at=excluded.updated_at""",
            (key, str(value), int(time.time())))
        conn.commit()
    finally:
        conn.close()


def load_state() -> dict:
    import sqlite3

    keys = (STATE_LAST_AT, STATE_LAST_STATUS, STATE_LAST_ERROR, STATE_LAST_COUNT)
    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        marks = ",".join("?" for _ in keys)
        return {str(k): v for k, v in conn.execute(
            f"SELECT key, value FROM system_state WHERE key IN ({marks})", keys)}
    except Exception:
        return {}
    finally:
        conn.close()


def _candidates(window_hours: float) -> list[dict]:
    import sqlite3

    now = int(time.time())
    since = now - int(window_hours * 3600)
    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        rows = [dict(r) for r in conn.execute(
            """SELECT id, title, published, story_body, provider, market, symbols, lang
               FROM raw_news WHERE published >= ? AND published <= ?
               ORDER BY published DESC LIMIT 400""", (since, now))]
    finally:
        conn.close()
    picked = [r for r in rows if _CUE.search(str(r.get("title") or ""))]
    return picked[:MAX_CANDIDATES]


def run_once(*, window_hours: float | None = None) -> dict:
    """Extract future events from recent news and persist the valid ones."""
    from datetime import datetime, timezone, timedelta

    window = float(window_hours if window_hours is not None
                   else getattr(settings, "INTEL_SCHEDULE_WINDOW_H", 6))
    cutoff = int(time.time())

    try:
        rows = _candidates(window)
        if not rows:
            _save_state(STATE_LAST_AT, str(cutoff))
            _save_state(STATE_LAST_STATUS, "ok")
            _save_state(STATE_LAST_ERROR, "")
            _save_state(STATE_LAST_COUNT, "0")
            return {"ok": True, "candidates": 0, "persisted": 0}

        today = datetime.fromtimestamp(cutoff, timezone(timedelta(hours=8))).date()
        prompt = build_extraction_prompt(rows, today=today)
        reply = qianwen_client.complete(
            [{"role": "user", "content": prompt}],
            max_tokens=8000, reasoning_effort="low", timeout=300,
        )
        payload = qianwen_client.extract_json(reply["content"])
        valid = validate_extracted(payload, rows, today=today)
        persisted = persist_extracted(valid, run_id=f"sch-{cutoff}") if valid else 0

        _save_state(STATE_LAST_AT, str(cutoff))
        _save_state(STATE_LAST_STATUS, "ok")
        _save_state(STATE_LAST_ERROR, "")
        _save_state(STATE_LAST_COUNT, str(persisted))
        return {"ok": True, "candidates": len(rows), "persisted": persisted,
                "window_hours": window}
    except Exception as exc:                      # noqa: BLE001 — contained by design
        message = f"{type(exc).__name__}: {exc}"
        _save_state(STATE_LAST_AT, str(cutoff))
        _save_state(STATE_LAST_STATUS, "fail")
        _save_state(STATE_LAST_ERROR, message[:500])
        return {"ok": False, "error": message, "candidates": 0, "persisted": 0}