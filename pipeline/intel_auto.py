"""Optional daily intelligence auto-run (v1.4).

OFF by default: one run costs real tokens (~58k measured, prompt + thinking +
answer), so it must be an explicit opt-in via `INTEL_AUTO_RUN=true`.

Design constraints:
  * A failure is recorded, never raised into the news scheduler. The news feed
    is the product's backbone; inference is an enhancement.
  * The day is marked attempted even on failure — otherwise a broken model or
    an expired key would retry every minute for the rest of the day.
  * A missed window still runs later the same day, so a restart at 20:00 does
    not silently skip today's reasoning.
"""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from config import settings
from pipeline import intel_classify_run, intel_cycle, intel_schedule_run

BJT = timezone(timedelta(hours=8))

STATE_LAST_DATE = "intel_auto_last_date"
STATE_LAST_AT = "intel_auto_last_at"
STATE_LAST_STATUS = "intel_auto_last_status"
STATE_LAST_ERROR = "intel_auto_last_error"
STATE_LAST_RUN_ID = "intel_auto_last_run_id"


def is_enabled() -> bool:
    return bool(getattr(settings, "INTEL_AUTO_RUN", False))


def is_due(*, now: Optional[datetime] = None, last_run_date: Optional[str] = None,
           hour: Optional[int] = None, minute: Optional[int] = None) -> bool:
    """True when today's scheduled slot has passed and has not been attempted."""
    moment = now or datetime.now(BJT)
    h = int(hour if hour is not None else getattr(settings, "INTEL_AUTO_HOUR", 4))
    m = int(minute if minute is not None else getattr(settings, "INTEL_AUTO_MINUTE", 10))
    today = moment.strftime("%Y-%m-%d")
    if last_run_date == today:
        return False
    slot = moment.replace(hour=h, minute=m, second=0, microsecond=0)
    return moment >= slot


def _save_state(key: str, value: str) -> None:
    """Persist through the repository's sync-friendly system_state table."""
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

    keys = (STATE_LAST_DATE, STATE_LAST_AT, STATE_LAST_STATUS,
            STATE_LAST_ERROR, STATE_LAST_RUN_ID)
    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        marks = ",".join("?" for _ in keys)
        rows = conn.execute(
            f"SELECT key, value FROM system_state WHERE key IN ({marks})", keys).fetchall()
        return {str(k): v for k, v in rows}
    except Exception:
        return {}
    finally:
        conn.close()


def run_once(*, business_date: Optional[str] = None,
             input_cutoff: Optional[int] = None) -> dict:
    """prepare → reason → commit → sweep, recording the outcome either way."""
    now = datetime.now(BJT)
    day = business_date or now.strftime("%Y-%m-%d")
    cutoff = int(input_cutoff if input_cutoff is not None else time.time())

    # Mark the attempt up front so a crash mid-run cannot cause a retry storm.
    _save_state(STATE_LAST_DATE, day)
    _save_state(STATE_LAST_AT, str(int(time.time())))

    stage = "classify"
    run_id = ""
    try:
        # Classify FIRST: prepare builds the panorama from stored labels, so a
        # later classification would leave reasoning using stale topics.
        # A failure here must not block reasoning — a stale panorama is
        # degraded, not broken.
        try:
            intel_classify_run.run_once()
        except Exception as exc:
            print(f"[intel_auto] 分类失败(继续推演): {exc}")

        stage = "prepare"
        prepared = intel_cycle.prepare_run(business_date=day, input_cutoff=cutoff)
        if not prepared.get("ok"):
            raise RuntimeError(str(prepared.get("error") or "prepare_failed"))
        run_id = str(prepared.get("run_id") or "")

        stage = "reason"
        reasoned = intel_cycle.reason_run(run_id)
        if not reasoned.get("ok"):
            raise RuntimeError(str(reasoned.get("error") or "reason_failed"))

        stage = "commit"
        committed = intel_cycle.commit_run(run_id)
        if not committed.get("ok"):
            raise RuntimeError(str(committed.get("error") or "commit_failed"))

        stage = "snapshot"
        try:
            from pipeline.intel_panorama import write_daily_snapshot

            write_daily_snapshot(day)
        except Exception:
            pass        # a missing snapshot must not fail the whole run

        stage = "extract"
        try:
            intel_schedule_run.run_once()
        except Exception as exc:
            print(f"[intel_auto] 日程抽取失败(继续): {exc}")

        stage = "sweep"
        swept = intel_cycle.sweep_expired_scenarios()

        _save_state(STATE_LAST_STATUS, "ok")
        _save_state(STATE_LAST_ERROR, "")
        _save_state(STATE_LAST_RUN_ID, run_id)
        return {"ok": True, "stage": "done", "run_id": run_id,
                "imported": committed.get("imported"),
                "expired": swept.get("expired", 0)}
    except Exception as exc:                      # noqa: BLE001 — contained by design
        message = f"{type(exc).__name__}: {exc}"
        _save_state(STATE_LAST_STATUS, "fail")
        _save_state(STATE_LAST_ERROR, message[:500])
        if run_id:
            _save_state(STATE_LAST_RUN_ID, run_id)
        return {"ok": False, "stage": stage, "run_id": run_id, "error": message}