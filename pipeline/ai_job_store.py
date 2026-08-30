"""Durable, provider-neutral state for scheduled AI jobs."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from typing import Any, Optional

from config import settings


TERMINAL_STATUSES = {"succeeded", "failed", "paused"}
ACTIVE_STATUSES = {"queued", "preparing", "reasoning", "validating", "committing"}
TRANSITIONS = {
    "queued": {"preparing", "failed", "paused"},
    "preparing": {"reasoning", "failed", "paused"},
    "reasoning": {"validating", "failed", "paused"},
    "validating": {"committing", "failed", "paused"},
    "committing": {"succeeded", "failed"},
}
STAGE_COLUMNS = {
    "preparing": "prepared_at",
    "reasoning": "reasoning_at",
    "validating": "validating_at",
    "committing": "committing_at",
    "succeeded": "succeeded_at",
    "failed": "failed_at",
}


class AIJobStore:
    """Small synchronous ledger used by CLI, web requests and cron jobs.

    SQLite's ``BEGIN IMMEDIATE`` gives acquisition a process-wide lock without
    introducing another service.  The business tables are never deleted by
    this class.
    """

    def __init__(self, db_path: Optional[str] = None, lock_ttl_seconds: int = 6 * 3600):
        self.db_path = db_path or settings.DB_PATH
        self.lock_ttl_seconds = max(60, int(lock_ttl_seconds))

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 5000")
        return conn

    @staticmethod
    def _row(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
        return dict(row) if row else None

    @staticmethod
    def _json(value: Any) -> str:
        return json.dumps(value or {}, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def acquire(
        self,
        *,
        job_type: str,
        business_date: str,
        input_cutoff: int,
        owner: str,
        model: str = "",
        reasoning_effort: str = "",
        schema_version: str = "1",
        prompt_version: str = "1",
        strategy_version: str = "1",
        now: Optional[int] = None,
    ) -> dict[str, Any]:
        """Acquire an idempotent run or return a deterministic existing state."""
        now = int(time.time() if now is None else now)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute(
                "SELECT * FROM ai_job_runs WHERE job_type=? AND business_date=? AND input_cutoff=?",
                (job_type, business_date, int(input_cutoff)),
            ).fetchone()

            if row:
                current = dict(row)
                if current["status"] == "succeeded":
                    conn.commit()
                    current["status"] = "already_completed"
                    return current

                is_stale = current["status"] in ACTIVE_STATUSES and now - int(current["updated_at"] or 0) >= self.lock_ttl_seconds
                if current["status"] in ACTIVE_STATUSES and not is_stale:
                    conn.commit()
                    current["status"] = "already_running"
                    return current

                # A failed/paused or stale run may be retried using the same
                # idempotency key.  Keep the original run_id and audit retry.
                retry_count = int(current.get("retry_count") or 0) + (1 if current["status"] != "queued" else 0)
                conn.execute(
                    """UPDATE ai_job_runs
                       SET status='queued', owner=?, model=?, reasoning_effort=?,
                           retry_count=?, error_code=NULL, error_message=NULL,
                           requested_at=?, updated_at=?
                       WHERE run_id=?""",
                    (owner, model, reasoning_effort, retry_count, now, now, current["run_id"]),
                )
                conn.commit()
                current.update({
                    "status": "queued", "owner": owner, "model": model,
                    "reasoning_effort": reasoning_effort, "retry_count": retry_count,
                    "requested_at": now, "updated_at": now,
                    "error_code": None, "error_message": None,
                })
                return current

            run_id = uuid.uuid4().hex
            conn.execute(
                """INSERT INTO ai_job_runs
                   (run_id, job_type, business_date, input_cutoff, status, owner,
                    schema_version, prompt_version, strategy_version, model,
                    reasoning_effort, requested_at, created_at, updated_at)
                   VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (run_id, job_type, business_date, int(input_cutoff), owner,
                 schema_version, prompt_version, strategy_version, model,
                 reasoning_effort, now, now, now),
            )
            conn.commit()
            return {
                "run_id": run_id,
                "job_type": job_type,
                "business_date": business_date,
                "input_cutoff": int(input_cutoff),
                "status": "queued",
                "owner": owner,
                "schema_version": schema_version,
                "prompt_version": prompt_version,
                "strategy_version": strategy_version,
                "model": model,
                "reasoning_effort": reasoning_effort,
                "retry_count": 0,
                "requested_at": now,
                "created_at": now,
                "updated_at": now,
            }

    def get(self, run_id: str) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            return self._row(conn.execute("SELECT * FROM ai_job_runs WHERE run_id=?", (run_id,)).fetchone())

    def get_latest(self, job_type: Optional[str] = None) -> Optional[dict[str, Any]]:
        with self._connect() as conn:
            if job_type:
                row = conn.execute(
                    "SELECT * FROM ai_job_runs WHERE job_type=? ORDER BY created_at DESC LIMIT 1",
                    (job_type,),
                ).fetchone()
            else:
                row = conn.execute("SELECT * FROM ai_job_runs ORDER BY created_at DESC LIMIT 1").fetchone()
            return self._row(row)

    def list_recent(self, limit: int = 20, job_type: Optional[str] = None) -> list[dict[str, Any]]:
        limit = max(1, min(int(limit), 200))
        with self._connect() as conn:
            if job_type:
                rows = conn.execute(
                    "SELECT * FROM ai_job_runs WHERE job_type=? ORDER BY created_at DESC LIMIT ?",
                    (job_type, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM ai_job_runs ORDER BY created_at DESC LIMIT ?", (limit,)
                ).fetchall()
            return [dict(row) for row in rows]

    def transition(self, run_id: str, status: str, *, now: Optional[int] = None) -> dict[str, Any]:
        now = int(time.time() if now is None else now)
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            row = conn.execute("SELECT * FROM ai_job_runs WHERE run_id=?", (run_id,)).fetchone()
            if not row:
                raise KeyError(f"unknown AI run: {run_id}")
            current = dict(row)
            allowed = TRANSITIONS.get(current["status"], set())
            if status not in allowed:
                raise ValueError(f"invalid AI job transition: {current['status']} -> {status}")
            stage_column = STAGE_COLUMNS.get(status)
            if stage_column:
                conn.execute(
                    f"UPDATE ai_job_runs SET status=?, {stage_column}=?, updated_at=? WHERE run_id=?",
                    (status, now, now, run_id),
                )
            else:
                conn.execute(
                    "UPDATE ai_job_runs SET status=?, updated_at=? WHERE run_id=?",
                    (status, now, run_id),
                )
            conn.commit()
        return self.get(run_id) or {}

    def succeed(
        self,
        run_id: str,
        *,
        output_hash: str = "",
        metrics: Optional[dict[str, Any]] = None,
        related_ids: Optional[dict[str, Any]] = None,
        now: Optional[int] = None,
    ) -> dict[str, Any]:
        now = int(time.time() if now is None else now)
        current = self.get(run_id)
        if not current:
            raise KeyError(f"unknown AI run: {run_id}")
        if current["status"] != "committing":
            raise ValueError(f"AI job must be committing before success: {current['status']}")
        started = current.get("started_at") or current.get("requested_at") or now
        with self._connect() as conn:
            conn.execute(
                """UPDATE ai_job_runs
                   SET status='succeeded', succeeded_at=?, output_hash=?,
                       metrics_json=?, related_ids_json=?, duration_ms=?, updated_at=?
                   WHERE run_id=?""",
                (now, output_hash, self._json(metrics), self._json(related_ids),
                 max(0, (now - int(started)) * 1000), now, run_id),
            )
            conn.commit()
        return self.get(run_id) or {}

    def fail(
        self,
        run_id: str,
        error_code: str,
        error_message: str,
        *,
        now: Optional[int] = None,
    ) -> dict[str, Any]:
        now = int(time.time() if now is None else now)
        current = self.get(run_id)
        if not current:
            raise KeyError(f"unknown AI run: {run_id}")
        if current["status"] in TERMINAL_STATUSES:
            return current
        started = current.get("started_at") or current.get("requested_at") or now
        with self._connect() as conn:
            conn.execute(
                """UPDATE ai_job_runs
                   SET status='failed', failed_at=?, error_code=?, error_message=?,
                       duration_ms=?, updated_at=? WHERE run_id=?""",
                (now, str(error_code)[:100], str(error_message)[:2000],
                 max(0, (now - int(started)) * 1000), now, run_id),
            )
            conn.commit()
        return self.get(run_id) or {}

