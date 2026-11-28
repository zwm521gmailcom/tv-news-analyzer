"""Periodic topic classification (U1).

Why this exists: `/topics` was frozen. `classify_all()` was written and tested
but never called from production code, so new events were never classified.

Cadence is driven by measurement, not taste:
  * event lifecycle is a median **1.3 hours**, so a daily refresh would show
    events ~20h after the fact
  * at a 6h window only ~1 event per run needs the LLM (97.6% covered by
    deterministic rules), so running every 2 hours is effectively free

The loop reuses the 6h window every 2 hours: overlap guarantees no event is
missed between runs, and `load_labels()` skips anything already classified.
"""
from __future__ import annotations

import time

from config import settings
from pipeline import intel_digest
from pipeline.intel_classify import classify_all
from pipeline.intel_events import build_events

STATE_LAST_AT = "intel_classify_last_at"
STATE_LAST_STATUS = "intel_classify_last_status"
STATE_LAST_ERROR = "intel_classify_last_error"
STATE_LAST_COUNT = "intel_classify_last_count"


def is_enabled() -> bool:
    return bool(getattr(settings, "INTEL_CLASSIFY_RUN", True))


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


def run_once(*, use_llm: bool = True,
             window_hours: float | None = None) -> dict:
    """Classify events in the recent window; record the outcome either way."""
    import sqlite3

    window = float(window_hours if window_hours is not None
                   else getattr(settings, "INTEL_CLASSIFY_WINDOW_H", 6))
    cutoff = int(time.time())
    since = cutoff - int(window * 3600)

    try:
        conn = sqlite3.connect(settings.DB_PATH, timeout=15)
        try:
            conn.row_factory = sqlite3.Row
            rows = [dict(r) for r in conn.execute(
                """SELECT id, title, published, fetched_at, lang, market, urgency,
                          provider, symbols, story_body, sector, country,
                          corp_activity, raw_json
                   FROM raw_news WHERE published >= ? AND published <= ?
                   ORDER BY published DESC""", (since, cutoff))]
        finally:
            conn.close()

        events = build_events(rows)
        produced = classify_all(events, run_id=f"cls-{cutoff}", use_llm=use_llm) if events else {}

        # Refresh the written digest on the same cadence as classification.
        # A digest failure must not fail classification itself.
        digest_topics = 0
        try:
            dg = intel_digest.generate_once(window_hours=window)
            digest_topics = int(dg.get("topics") or 0)
        except Exception as exc:
            print(f"[intel_classify_run] 简介生成失败(继续): {exc}")

        _save_state(STATE_LAST_AT, str(cutoff))
        _save_state(STATE_LAST_STATUS, "ok")
        _save_state(STATE_LAST_ERROR, "")
        _save_state(STATE_LAST_COUNT, str(len(produced)))
        return {"ok": True, "events": len(events), "classified": len(produced),
                "digest_topics": digest_topics, "window_hours": window}
    except Exception as exc:                      # noqa: BLE001 — contained by design
        message = f"{type(exc).__name__}: {exc}"
        _save_state(STATE_LAST_AT, str(cutoff))
        _save_state(STATE_LAST_STATUS, "fail")
        _save_state(STATE_LAST_ERROR, message[:500])
        return {"ok": False, "error": message, "events": 0, "classified": 0}