# Codex Luna Daily Automation Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace synchronous MiniMax-dependent website inference with one daily local Codex Luna High task that produces validated, auditable results for the existing insight and paper-trading pages.

**Architecture:** Website and scheduler create/read provider-neutral AI jobs. A local CLI prepares an immutable input packet, Codex produces one versioned result packet, and a deterministic importer validates and commits it to the existing business tables. Existing news fetching and the 03:30 premium snapshot remain active; provider-driven AI scheduling is selected through `AI_EXECUTION_MODE`.

**Tech Stack:** Python 3.10+, asyncio, SQLite/aiosqlite, Flask, JSON Schema, vanilla JavaScript, unittest/pytest, Codex local cron automation using `gpt-5.6-luna` with `high` reasoning.

---

## File map

- Create `pipeline/ai_job_store.py`: run IDs, state transitions, locks, idempotency and run metrics.
- Create `pipeline/ai_task_packet.py`: immutable provider-neutral input packet construction and hashing.
- Create `pipeline/ai_result_importer.py`: result validation, reference checks and transactional commit boundary.
- Create `pipeline/codex_daily_cycle.py`: prepare/commit/status orchestration shared by CLI and tests.
- Create `scripts/run_codex_daily_cycle.py`: stable command used by the Codex automation.
- Create `schemas/ai_daily_task.schema.json`: task packet contract.
- Create `schemas/ai_daily_result.schema.json`: result packet contract.
- Create `tests/test_ai_job_store.py`, `tests/test_ai_task_packet.py`, `tests/test_ai_result_importer.py`, `tests/test_codex_daily_cycle.py`: protocol and safety regressions.
- Modify `db/database.py`: additive `ai_job_runs` migration only.
- Modify `config/settings.py` and `.env.example`: execution mode and automation metadata.
- Modify `pipeline/scheduler.py`: retain news/premium work and gate provider-driven AI branches by mode.
- Modify `web/server.py`: status and manual queue APIs; no direct model call in automation mode.
- Modify `web/trade.html`, `web/trade.js`, `web/i18n.js`: daily automation status board.
- Modify `README.md`, `README.zh.md`, `AGENTS.md`: runtime and recovery documentation.

## Chunk 1: Durable job protocol

### Task 1: Add job-run storage and state transitions

**Files:**
- Modify: `db/database.py`
- Create: `pipeline/ai_job_store.py`
- Test: `tests/test_ai_job_store.py`

- [ ] **Step 1: Write failing migration and state-machine tests**

Cover additive creation of `ai_job_runs`, unique `(job_type, business_date, input_cutoff)`, valid transitions, stale-lock recovery, `already_running`, `already_completed`, and preservation of all existing tables.

- [ ] **Step 2: Run the focused test and verify failure**

Run: `python3 -m pytest tests/test_ai_job_store.py -q`

Expected: failure because the table and store do not exist.

- [ ] **Step 3: Add the idempotent table migration**

Fields: `run_id`, `job_type`, `business_date`, `input_cutoff`, `status`, `owner`, `schema_version`, `prompt_version`, `strategy_version`, `input_hash`, `output_hash`, `model`, `reasoning_effort`, stage timestamps, duration, retry count, metrics JSON, related IDs JSON, error code/message, and `created_at/updated_at`.

- [ ] **Step 4: Implement `AIJobStore`**

Expose `acquire()`, `transition()`, `succeed()`, `fail()`, `get_latest()` and `recover_stale_lock()`. Reject illegal transitions and never delete completed runs.

- [ ] **Step 5: Run focused and database migration tests**

Run: `python3 -m pytest tests/test_ai_job_store.py tests/test_database.py -q`

Expected: all pass.

- [ ] **Step 6: Commit**

```bash
git add db/database.py pipeline/ai_job_store.py tests/test_ai_job_store.py
git commit -m "feat: add durable AI job state machine"
```

### Task 2: Define immutable task and result contracts

**Files:**
- Create: `schemas/ai_daily_task.schema.json`
- Create: `schemas/ai_daily_result.schema.json`
- Create: `pipeline/ai_task_packet.py`
- Test: `tests/test_ai_task_packet.py`
- Modify: `requirements.txt`

- [ ] **Step 1: Write failing packet tests**

Assert stable canonical hashing, timestamped news, independent period/global history sections, decision/position snapshots, risk settings, price timestamps, schema versions and rejection of non-finite numbers.

- [ ] **Step 2: Run the test and verify failure**

Run: `python3 -m pytest tests/test_ai_task_packet.py -q`

- [ ] **Step 3: Add JSON Schema validation dependency and schemas**

Use `jsonschema`; require all audit fields and set `additionalProperties` deliberately per nested object.

- [ ] **Step 4: Implement canonical packet builder**

Build from database IDs and values, normalize tickers through `core/ticker_mapping.py`, format every news item with absolute and relative time, and compute SHA-256 from canonical UTF-8 JSON.

- [ ] **Step 5: Run tests**

Run: `python3 -m pytest tests/test_ai_task_packet.py tests/test_period_insights.py tests/test_global_narrative.py -q`

Expected: all pass and the two insight history contexts remain isolated.

- [ ] **Step 6: Commit**

```bash
git add requirements.txt schemas pipeline/ai_task_packet.py tests/test_ai_task_packet.py
git commit -m "feat: define provider-neutral AI task packets"
```

## Chunk 2: Safe result import and daily cycle

### Task 3: Validate and transactionally import Codex results

**Files:**
- Create: `pipeline/ai_result_importer.py`
- Test: `tests/test_ai_result_importer.py`
- Modify: `pipeline/trade_reconciler.py`

- [ ] **Step 1: Write failing safety tests**

Cover mismatched run/input hash, unknown news IDs, time reversal, invalid actions, hold without an open position, duplicate decisions, stale prices, risk-limit rejection, rollback after a late failure, and decision ID linkage for every position/history mutation.

- [ ] **Step 2: Run tests and verify failure**

Run: `python3 -m pytest tests/test_ai_result_importer.py -q`

- [ ] **Step 3: Implement layered validation**

Validate JSON Schema first, then run ID/hash/version, references, timeline, ticker/action semantics, current-position preconditions and risk limits.

- [ ] **Step 4: Implement commit boundary**

Use one SQLite transaction for trade decisions, position reconciliation, trade history, summaries, reflection and job completion. Keep period insights and global narrative in their existing independent tables with the same `run_id` recorded in job metadata.

- [ ] **Step 5: Run importer and trading regressions**

Run: `python3 -m pytest tests/test_ai_result_importer.py tests/test_trade_decision_first.py tests/test_trade_holding_advice.py tests/test_trade.py -q`

Expected: all pass; no partial positions after a forced failure.

- [ ] **Step 6: Commit**

```bash
git add pipeline/ai_result_importer.py pipeline/trade_reconciler.py tests/test_ai_result_importer.py
git commit -m "feat: safely import Codex AI results"
```

### Task 4: Build the stable Codex daily CLI

**Files:**
- Create: `pipeline/codex_daily_cycle.py`
- Create: `scripts/run_codex_daily_cycle.py`
- Test: `tests/test_codex_daily_cycle.py`

- [ ] **Step 1: Write failing CLI lifecycle tests**

Test `prepare`, `commit`, `status`, successful rerun returning `already_completed`, concurrent run returning `already_running`, invalid output producing `failed`, and output files remaining under ignored `data/ai_jobs/<run_id>/`.

- [ ] **Step 2: Run tests and verify failure**

Run: `python3 -m pytest tests/test_codex_daily_cycle.py -q`

- [ ] **Step 3: Implement the cycle service**

`prepare` acquires the job, writes `task.json` atomically and reports machine-readable paths. `commit` reads only the matching `result.json`, validates/imports it and writes `receipt.json`. `status` never mutates business data.

- [ ] **Step 4: Add exit-code contract**

Use distinct exit codes for success, already completed, already running, invalid result, transient input failure and commit failure so the Codex task can report precise errors.

- [ ] **Step 5: Run tests and dry-run against a temporary database**

Run: `python3 -m pytest tests/test_codex_daily_cycle.py tests/test_ai_job_store.py tests/test_ai_task_packet.py tests/test_ai_result_importer.py -q`

Expected: all pass without touching `data/tv_news.db`.

- [ ] **Step 6: Commit**

```bash
git add pipeline/codex_daily_cycle.py scripts/run_codex_daily_cycle.py tests/test_codex_daily_cycle.py
git commit -m "feat: add Codex daily cycle command"
```

## Chunk 3: Runtime switch and website status

### Task 5: Separate provider scheduling from deterministic services

**Files:**
- Modify: `config/settings.py`
- Modify: `.env.example`
- Modify: `pipeline/scheduler.py`
- Test: `tests/test_scheduler.py`

- [ ] **Step 1: Add failing execution-mode tests**

Assert `codex_automation` keeps news polling and premium snapshots but skips global narrative, period insights, Advisor/Executor review and Reflector provider calls. Assert `provider_scheduler` preserves legacy behavior, `manual` queues nothing automatically, and `disabled` only serves historical results.

- [ ] **Step 2: Run tests and verify failure**

Run: `python3 -m pytest tests/test_scheduler.py tests/test_premium_recovery.py -q`

- [ ] **Step 3: Add validated settings**

Add `AI_EXECUTION_MODE`, `CODEX_AUTOMATION_MODEL`, `CODEX_AUTOMATION_REASONING`, scheduled hour/minute and stale thresholds. Reject unknown modes at startup.

- [ ] **Step 4: Gate only AI provider branches**

Do not disturb the news loop or 03:30 premium recovery. Log the active mode once and persist it for the system page.

- [ ] **Step 5: Run scheduler tests**

Run: `python3 -m pytest tests/test_scheduler.py tests/test_premium_recovery.py -q`

Expected: all pass and no duplicate AI run is possible in `codex_automation` mode.

- [ ] **Step 6: Commit**

```bash
git add config/settings.py .env.example pipeline/scheduler.py tests/test_scheduler.py tests/test_premium_recovery.py
git commit -m "feat: add AI execution mode switch"
```

### Task 6: Add job APIs and the website automation board

**Files:**
- Modify: `web/server.py`
- Modify: `web/trade.html`
- Modify: `web/trade.js`
- Modify: `web/i18n.js`
- Test: `tests/test_trade_ui.py`
- Create: `tests/test_ai_job_api.py`

- [ ] **Step 1: Write failing API/UI tests**

Cover latest run, run history, manual queue creation, mode display, model/reasoning, next scheduled time, news cutoff, stage, metrics, stale status and localized errors. Verify automation mode manual action creates a job request rather than synchronously calling MiniMax.

- [ ] **Step 2: Run tests and verify failure**

Run: `python3 -m pytest tests/test_ai_job_api.py tests/test_trade_ui.py -q`

- [ ] **Step 3: Add read and queue APIs**

Add `/api/ai/jobs/latest`, `/api/ai/jobs/history` and `/api/ai/jobs/queue`. Queueing is idempotent and cannot execute trades inside the request thread.

- [ ] **Step 4: Replace provider-centric UI status**

Show model, reasoning, phase, last success/failure, cutoff, counts, duration, next run and failure reason. Existing business tabs continue to read the existing tables.

- [ ] **Step 5: Run UI/API tests and verify the real page**

Run: `python3 -m pytest tests/test_ai_job_api.py tests/test_trade_ui.py -q`

Then start/restart the service and inspect `http://127.0.0.1:5888/trade` at desktop and narrow widths. Expected: historical data remains visible while the automation board accurately shows no run/running/succeeded/failed states.

- [ ] **Step 6: Commit**

```bash
git add web/server.py web/trade.html web/trade.js web/i18n.js tests/test_ai_job_api.py tests/test_trade_ui.py
git commit -m "feat: show Codex automation status in trading dashboard"
```

## Chunk 4: Automation creation and release verification

### Task 7: Document and verify the migration

**Files:**
- Modify: `README.md`
- Modify: `README.zh.md`
- Modify: `AGENTS.md`
- Create: `docs/runbooks/codex-daily-automation.md`

- [ ] **Step 1: Document setup and recovery**

Explain execution modes, 04:05 sequence, local-machine requirements, how to prepare/commit/status manually, task lock recovery, failure behavior, plan usage, and how to return to `provider_scheduler` without changing business data.

- [ ] **Step 2: Update both README files together**

Keep language switch links and describe Codex automation as an optional local execution mode, not an API replacement guarantee.

- [ ] **Step 3: Run documentation and secret checks**

Run: `rg -n "OPENAI_API_KEY=|MINIMAX_API_KEY=.*[^=]" README.md README.zh.md AGENTS.md docs/runbooks .env.example`

Expected: no real key or credential.

- [ ] **Step 4: Commit**

```bash
git add README.md README.zh.md AGENTS.md docs/runbooks/codex-daily-automation.md
git commit -m "docs: document Codex daily automation"
```

### Task 8: Create the Luna High local automation

**Files:**
- No repository file is modified by task creation.
- Project: `/Volumes/T2/项目/tv_news_analyzer`

- [ ] **Step 1: Verify the production CLI and service status**

Run the full focused suite, initialize migrations, confirm the website DB path, and execute `prepare/status` without committing a generated result.

- [ ] **Step 2: Create one Codex local cron automation**

Create `TV News 每日 AI 决策链` for 04:05 Asia/Shanghai in project `tv_news_analyzer`, model `gpt-5.6-luna`, reasoning `high`, notifications on failed runs only.

The automation prompt must: verify the project path and git state; run `prepare`; stop cleanly on already-completed/running; read only the generated task packet; produce schema-conforming `result.json`; run `commit`; verify the receipt and website status API; never edit source code, delete data, bypass risk checks or retry a failed commit with modified business data.

- [ ] **Step 3: Run one supervised manual automation cycle**

Use a test database or explicit non-trading dry-run first. Inspect task packet, result packet, receipt, job status and website display.

- [ ] **Step 4: Enable `AI_EXECUTION_MODE=codex_automation` locally**

Change only the local ignored `.env`, restart services, and confirm provider scheduler branches remain inactive while premium/news tasks continue.

- [ ] **Step 5: Run final verification**

Run: `python3 -m pytest tests/test_ai_job_store.py tests/test_ai_task_packet.py tests/test_ai_result_importer.py tests/test_codex_daily_cycle.py tests/test_ai_job_api.py tests/test_scheduler.py tests/test_trade.py tests/test_trade_ui.py tests/test_premium_recovery.py -q`

Expected: all pass. Verify `/api/ai/jobs/latest`, `/api/trade/status`, `/api/premium/summary`, `/trade`, `/timeline`, and `/premium` return/render normally.

- [ ] **Step 6: Review the next scheduled run**

Confirm the automation is active, points at the correct local project, uses Luna High, and shows the next 04:05 Asia/Shanghai execution.

## Implementation status (2026-08-30)

- [x] Durable `ai_job_runs` ledger, immutable task packet and result protocol implemented.
- [x] Transactional importer, risk/reference validation, idempotent daily CLI and receipt implemented.
- [x] Website provider switch, job status/history/queue APIs and Codex-aware trade dashboard implemented.
- [x] English/Chinese README, AGENTS guidance and the Codex runbook updated.
- [x] Local `gpt-5.6-luna` / high-reasoning daily automation created and enabled for the `tv_news_analyzer` project.
- [x] Real `prepare`, service restart, route/API checks and focused regression suite completed.
- [ ] First scheduled task must produce and commit a real `result.json`; until then the supervised probe remains in `reasoning` and no synthetic business result is inserted.
