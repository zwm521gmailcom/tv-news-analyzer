# Premium 365/500 Day Horizons Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Backfill the 500-day premium baseline, add a 365-day baseline, and make future scheduled snapshots calculate all five horizons.

**Architecture:** Extend the existing append-only `asset_premium` schema with one nullable 365-day pair. The calculator and snapshot builder select `(200, 300, 365, 400, 500)` when `days=500`; API and UI expose the new pair while preserving fallback behavior for older rows. No historical rows are deleted.

**Tech Stack:** Python, SQLite/aiosqlite, Flask, vanilla JavaScript, unittest.

---

## Chunk 1: Horizon calculation and storage

### Task 1: Write failing tests

**Files:** `tests/test_premium_calculator.py`, `tests/test_premium_api.py`

- [ ] Test the five default horizons and `compute_premium_snapshot_v2` 365 output.
- [ ] Test snapshot builder horizon selection for `days=365` and `days=500`.
- [ ] Test database columns, API fields, and 365-aware fallback.
- [ ] Run focused tests and confirm expected failures.

### Task 2: Implement storage and calculator changes

**Files:** `db/database.py`, `core/premium_calculator.py`, `scripts/build_premium_snapshot.py`, `pipeline/scheduler.py`

- [ ] Add idempotent `ma_365` and `premium_pct_ma365` columns.
- [ ] Select five horizons and make the builder/scheduler default 500 days.
- [ ] Keep shorter `--days` requests bounded to available horizons.

## Chunk 2: API, UI, and backfill

### Task 3: Expose 365 through API and UI

**Files:** `web/server.py`, `web/premium.html`, `web/premium.js`, `web/i18n.js`, frontend/API tests

- [ ] Include 365 columns in summary/category/history/snapshot payloads.
- [ ] Add 365d table and modal display, preserving NULL as `—`.
- [ ] Update labels from the old four-horizon wording.

### Task 4: Verify and backfill

- [ ] Run focused tests, JS syntax checks, compile checks, and browser verification.
- [ ] Run the 500-day snapshot builder for the current universe.
- [ ] Query latest snapshot coverage for 365/500 and report skipped tickers explicitly.
