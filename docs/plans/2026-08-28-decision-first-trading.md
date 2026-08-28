# Decision-First Paper Trading Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make Advisor's latest daily decision the authoritative source for paper-trading position changes, while retaining deterministic hard risk exits and preventing horizon-based 1–2 day closures.

**Architecture:** Keep the existing Advisor → Executor → Closer pipeline, but insert a small decision reconciler in the daily cycle. The reconciler applies only the latest `holding_advice/close` before new opens; `hold` is a no-op. Closer becomes a deterministic risk scanner: it may close only for configured profit/stop-loss or invalid-price/account-safety conditions and never for horizon expiry or its own AI review.

**Tech Stack:** Python 3, asyncio, SQLite, unittest, Flask API, existing yfinance-compatible price client.

---

## Files and responsibilities

- Create: `pipeline/trade_reconciler.py` — apply Advisor holding decisions to the current open positions with idempotent checks and shared close/history writing.
- Modify: `pipeline/trade_orchestrator.py` — run reconciliation after Advisor and before Executor; return reconciliation status/details.
- Modify: `pipeline/trade_closer.py` — remove horizon and Closer-AI exits from the state-changing path; retain hard risk exits and compatible function signatures.
- Modify: `pipeline/trade_advisor.py` — make the holding prompt and module documentation say `hold|close`; remove `trim` from the authoritative daily decision contract.
- Modify: `tests/test_trade_safety_regressions.py` — add orchestration and closer regressions where the existing fixtures are already appropriate.
- Create: `tests/test_trade_decision_first.py` — focused tests for the reconciler and decision-first behavior.
- Modify: `tests/test_trade_closer_horizon.py` — replace horizon-force-close assertions with “horizon does not force close” assertions while preserving profit/stop threshold coverage.
- Modify: `tests/test_trade_advisor_per_ticker.py` — align the position-decision parser test with the supported `hold|close` contract.
- Modify: `docs/specs/2026-08-28-decision-first-trading-design.md` only if implementation discovers a material contract change.

## State and safety contract

- `recommendation/open/pending` remains the only executable opening decision.
- `holding_advice/hold` leaves the linked open position unchanged.
- `holding_advice/close` closes only its `position_id`; a missing, closed, or mismatched position is skipped and never redirected to another ticker.
- A missing/invalid holding advice does not imply close.
- Closer's `_should_force_close` remains a compatibility entry point but checks only hard profit-lock and stop-loss conditions; `HORIZON_DAYS` is no longer a close trigger.
- Every close continues through `_close_position`, preserving `trade_history` and `trade_positions` updates. Reasons identify `advisor_decision` or the hard-risk reason.
- Existing raw news, insight, decision, position, and history rows are never deleted.

## Verification baseline

Before implementation, run the focused trade tests and record any pre-existing failures. After each red/green cycle, run the changed test file; at the end run the full suite, syntax checks, `git diff --check`, service health, and `/trade` API/browser checks.

### Task 1: Add failing decision-first tests

**Files:**
- Create: `tests/test_trade_decision_first.py`
- Modify: `tests/test_trade_closer_horizon.py`

- [ ] **Step 1: Test that a daily horizon no longer closes a healthy position.**

  Add a test calling `_should_force_close` with `entry_date=2026-08-27`, `as_of_date=2026-08-28`, and a small positive P&L; expect `(False, "")`.

- [ ] **Step 2: Test that Closer does not use an AI close result.**

  Patch the open-position reader and price client with a healthy daily position, patch `_ai_review` to return `close`, run `run_review_cycle`, and assert `closed == 0` and `_close_position` was not called. If implementation removes the AI call, the test should assert the AI review is not required for a successful risk scan.

- [ ] **Step 3: Test that Advisor `hold` is a no-op and `close` targets only its linked position.**

  Use an isolated SQLite DB with two open positions. Call the reconciler with one `hold` and one `close` advice, patch the price lookup, and assert only the target position becomes closed, one history row is created, and the hold position remains open.

- [ ] **Step 4: Test missing/invalid advice does not close positions.**

  Call the reconciler with an empty list and with an unknown action; assert all positions remain open and no history row is added.

- [ ] **Step 5: Run the tests and verify the expected red state.**

  Run:

  ```bash
  venv/bin/python3 -m unittest tests.test_trade_decision_first tests.test_trade_closer_horizon -v
  ```

  Expected: the new decision-first assertions fail because horizon and Closer AI currently can close positions, not because of test collection errors.

### Task 2: Implement the reconciler and daily-cycle ordering

**Files:**
- Create: `pipeline/trade_reconciler.py`
- Modify: `pipeline/trade_orchestrator.py`

- [ ] **Step 1: Implement the minimal reconciler.**

  Add an async function accepting the Advisor result's `holdings_advice`, decision date, and optional event timestamp. For each advice with `action == "close"`, load the exact `position_id`, require `current_status='open'`, fetch the canonical ticker price for the decision date, and call the existing closer `_close_position` with an `advisor_decision:` reason. Treat `hold` as a no-op and all other actions as ignored with an explicit detail. Use the existing database transaction path and tolerate a position becoming closed between read and write.

- [ ] **Step 2: Run the focused reconciler tests.**

  Run the new test method(s) from Task 1; expect them to pass while Closer tests remain red.

- [ ] **Step 3: Invoke reconciliation before Executor.**

  In `_run_daily_cycle_unlocked`, call the reconciler immediately after a successful Advisor run and before `run_executor`, passing the same `decision_date` and replay timestamp. Include reconciliation counts/details in the return payload. A reconciliation price failure must be reported but must not cause an unrelated open recommendation to be silently converted into a close.

- [ ] **Step 4: Add an orchestration order regression.**

  Extend `test_daily_cycle_passes_advisor_date_to_executor` or add a sibling test with fakes that records calls and asserts `advisor → reconciler → executor`, while preserving the Advisor date passed to Executor.

### Task 3: Make Closer risk-only and align Advisor contract

**Files:**
- Modify: `pipeline/trade_closer.py`
- Modify: `pipeline/trade_advisor.py`
- Modify: `tests/test_trade_closer_horizon.py`

- [ ] **Step 1: Remove horizon expiry from hard close evaluation.**

  Keep `_days_held` for history/reporting and keep threshold lookup, but remove the `days >= HORIZON_DAYS[...]` close branch. The compatibility helper should return a close only for profit-lock or stop-loss thresholds.

- [ ] **Step 2: Remove Closer AI as a state-changing decision.**

  Make `run_review_cycle` perform price loading and hard-risk evaluation only. Do not require an AI review response to return `ok`; do not invoke `_close_position` from a Closer AI `close`. Preserve return keys used by scheduler/UI and identify risk exits in details.

- [ ] **Step 3: Align prompts and comments.**

  Update Closer text to say it is a risk guard and that daily Advisor decisions control normal hold/close changes. Update Advisor per-position output to `hold | close`, explicitly stating that holding advice is the daily authority and horizon is context rather than an automatic exit. Update module docstrings without changing the isolated period/global AI architecture.

- [ ] **Step 4: Update horizon tests and run them green.**

  Replace force-expiry expectations with healthy-position no-close assertions; retain all threshold tests for daily/3day/weekly/monthly profit-lock and stop-loss behavior.

### Task 4: Regression and runtime verification

**Files:**
- Modify only tests if a regression assertion needs to be added.

- [ ] **Step 1: Run focused trade tests.**

  ```bash
  venv/bin/python3 -m unittest tests.test_trade_decision_first tests.test_trade_closer_horizon tests.test_trade_safety_regressions tests.test_trade_holding_advice -v
  ```

- [ ] **Step 2: Run the complete test suite and syntax checks.**

  ```bash
  venv/bin/python3 -m unittest discover -s tests -p 'test_*.py'
  venv/bin/python3 -m py_compile pipeline/trade_reconciler.py pipeline/trade_orchestrator.py pipeline/trade_closer.py pipeline/trade_advisor.py
  node --check web/trade.js
  git diff --check
  ```

- [ ] **Step 3: Verify live service and API behavior.**

  Restart only through the project service script if needed, check `./tvnews.sh status`, query `/api/trade/decisions`, `/api/trade/positions`, and `/api/system/ai_status`, and confirm the current open positions are not closed merely because their horizon elapsed.

- [ ] **Step 4: Verify the `/trade` page in the browser.**

  Confirm no console errors, the decision tab distinguishes `hold` from executable opens, the positions tab shows current open positions, and any historical close reason clearly says whether it came from an Advisor decision or hard risk guard.

- [ ] **Step 5: Review the diff and report data safety.**

  Confirm no `DELETE FROM raw_news`, no database reset, no `.env`/DB artifacts staged, and summarize changed files, tests, and any existing unrelated warning separately.
