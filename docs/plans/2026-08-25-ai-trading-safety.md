# AI Trading Safety Repair Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the autonomous trading loop fail closed, use one ticker identity and one price provider, preserve confidence-sized orders, and report degraded cycles accurately.

**Architecture:** Add canonical ticker normalization and a persisted optional quantity field at the decision boundary. Make risk reads fail closed, route every price lookup through `core.price_client`, and have scheduler/API orchestration expose actual failure/degraded results with single-flight protection.

**Tech Stack:** Python 3.14, asyncio, SQLite/aiosqlite, Flask, unittest.

---

## Chunk 1: Risk and ticker identity

### Task 1: Add failing risk/ticker regression tests

**Files:**
- Modify: `tests/test_trade.py`
- Modify: `tests/test_trade_decisions_universe.py`

- [ ] Write tests proving missing risk tables deny a recommendation.
- [ ] Write tests proving `ETH`, `ETHUSD`, and `ETH-USD` normalize to one canonical ticker.
- [ ] Write a cumulative exposure test using aliases that must hit the same ticker limit.
- [ ] Run only the new tests and verify they fail for the current implementation.

### Task 2: Implement fail-closed risk and canonical ticker mapping

**Files:**
- Modify: `core/risk_guard.py`
- Modify: `core/ticker_mapping.py`
- Modify: `pipeline/trade_advisor.py`
- Modify: `pipeline/trade_executor.py`
- Test: `tests/test_trade.py`, `tests/test_trade_decisions_universe.py`

- [ ] Add a canonical mapping helper with crypto aliases and use it before risk/accounting operations.
- [ ] Make pause, open exposure, and realized-P&L read failures deny the recommendation.
- [ ] Normalize the Advisor universe and open-position grouping.
- [ ] Normalize Executor ticker reads/writes and cumulative exposure checks.
- [ ] Run the focused tests and confirm green.

## Chunk 2: Quantity persistence and price source

### Task 3: Add failing quantity and price-client tests

**Files:**
- Modify: `tests/test_trade_ai_parsing.py`
- Modify: `tests/test_trade.py`
- Create or modify: `tests/test_trade_execution_safety.py`

- [ ] Test that `_write_decisions` stores the computed `quantity_usd`.
- [ ] Test that Executor consumes the stored amount instead of defaulting to `$100`.
- [ ] Patch the unified price client and prove Closer and manual close call it.
- [ ] Run the tests and confirm the current implementation fails.

### Task 4: Implement quantity persistence and unified prices

**Files:**
- Modify: `db/database.py`
- Modify: `pipeline/trade_advisor.py`
- Modify: `pipeline/trade_executor.py`
- Modify: `pipeline/trade_closer.py`
- Modify: `web/server.py`
- Test: `tests/test_trade_ai_parsing.py`, `tests/test_trade_execution_safety.py`

- [ ] Add an idempotent `quantity_usd` column migration to `trade_decisions`.
- [ ] Write Advisor quantity and read it in Executor with NULL backward compatibility.
- [ ] Replace legacy `core.yfinance_client` imports in Closer and manual close.
- [ ] Return affected position IDs when a current price is unavailable.
- [ ] Run focused tests and confirm green.

## Chunk 3: Scheduler and single-flight behavior

### Task 5: Add failing scheduler/API tests

**Files:**
- Modify: `tests/test_trade_phase_stats.py`
- Modify: `tests/test_trade.py`
- Create or modify: `tests/test_trade_execution_safety.py`

- [ ] Test that a returned `{ok: false}` cycle records failure.
- [ ] Test that a subsequent success clears stale error and alert state.
- [ ] Test that concurrent manual cycle calls return `already_running` for the second caller.
- [ ] Run tests and confirm the current implementation fails.

### Task 6: Implement truthful monitoring and single-flight guards

**Files:**
- Modify: `pipeline/scheduler.py`
- Modify: `pipeline/trade_orchestrator.py`
- Modify: `web/server.py`
- Test: `tests/test_trade_phase_stats.py`, `tests/test_trade.py`, `tests/test_trade_execution_safety.py`

- [ ] Make scheduler use returned cycle status instead of assuming success.
- [ ] Clear per-role error messages and global alerts after successful recovery.
- [ ] Add process-local locks around daily, review, and reflection triggers.
- [ ] Return a deterministic `already_running` response without changing trade data.
- [ ] Run focused tests and confirm green.

## Chunk 4: Full verification

### Task 7: Run regression and repository checks

**Files:**
- No production changes planned.

- [ ] Run all targeted trade tests.
- [ ] Run the full test suite and record unrelated pre-existing failures separately if any.
- [ ] Run import/compile checks and inspect `git diff --check`.
- [ ] Run a read-only API smoke check against the existing service.
- [ ] Review the final diff for accidental data deletion or secrets.
- [ ] Commit the implementation with a conventional commit message.
