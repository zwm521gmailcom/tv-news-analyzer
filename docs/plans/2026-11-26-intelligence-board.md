# Intelligence Board Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build two complementary intelligence columns on top of the existing news archive — `/intel` (narrative reasoning: causal chains, transmission, falsifiable scenarios) and `/calendar` (forward-looking schedule of important events) — replacing the removed insight module with something auditable and verifiable.

**Architecture:** Three layers. L1 is deterministic Python (dedupe → cluster into events → explainable scoring → evidence selection) and costs nothing. L2 calls `deepseek-v4.1-flash-1017` through the Qianwen Token Plan OpenAI-compatible endpoint, producing strict JSON that is validated before a single-transaction commit. L3 is Flask + vanilla JS. The calendar merges a maintained builtin macro calendar with model-extracted news events. Every task/result packet is written to disk so any run can be replayed offline.

**Tech Stack:** Python 3.12 (venv), SQLite/aiosqlite, Flask, jsonschema, vanilla JavaScript, unittest/pytest. Inference via `qianwen-token-plan` / `deepseek-v4.1-flash-1017` (`enable_thinking: true`, `reasoning_effort: high`). Requires `HTTP_PROXY=http://127.0.0.1:7897`.

**Design doc:** `docs/specs/2026-11-26-intelligence-narrative-design.md`

---

## Verified facts this plan rests on

Measured against the production DB on 2026-11-26 — do not re-litigate these without new measurements:

| Fact | Value | Consequence |
|---|---|---|
| News rows | 18,233 | — |
| Body coverage | 90.7% | semantic analysis viable |
| Last 48h | 842 rows / ~980k body chars (~350k tokens) | **cannot feed all; L1 must select ~40** |
| `sector` fill | **1.2%** | never use as a clustering key |
| `country` fill | 36.8% (92.9% among rows with symbols) | region claims must state coverage |
| `urgency=1` | 1.0% (11 rows in 48h) | sparse but usable signal |
| Forward-looking cues | **19 / 860 rows (2.2%)** in 7d | **news alone cannot fill a calendar** |
| Data gaps | 09-07→09-29 (24d), 10-09→11-24 (48d) | must be surfaced, never interpolated |
| MiniMax key | HTTP 401 `invalid api key` | channel dead |
| flash-1017 minimal call | ✅ works | chosen channel |
| flash-1017, 40-item bundle | ✅ 5,620 prompt tokens / 2.9s | selection target of 40 is safe |
| flash-1017, narrative JSON | ✅ 26.6s / 2,787 completion tokens; all evidence ids real; probabilities sum 1.0 | protocol is achievable |
| flash-1017, schedule extraction | ✅ 18.2s / 3,138 tokens; 8/8 events, dates and ids correct | C2 is low risk |

**Endpoint gotchas (from Obsidian `常用设备资料/千问 Token Plan 路由配置说明.md`, all measured):**
- `reasoning_effort: "off"` → 400. Use `enable_thinking: false` or `"none"`.
- `developer` role → 400. Only `system` / `user` / `assistant`.
- `max_tokens` is **shared** between thinking and answer. Budget 8192 for structured output.
- Key lives in `~/.dsh/.credentials.yaml` → `DASHSCOPE_API_KEY`. **Never copy it into the project `.env`.**

## Open questions — defaults chosen so work can start

These were raised in the design doc §9. Each has a default below; **P1 and C1 do not depend on any of them.** Revisit before the phase noted.

| # | Question | Default taken | Revisit before |
|---|---|---|---|
| 1 | Thread granularity | Macro themes (cross-month), with event-level chains as children | P2 |
| 2 | Run cadence | Once daily | P2 |
| 3 | Scenario probability | Numeric, sum 1.0 (enables calibration) | P2 |
| 4 | Outcome adjudication | Agent proposes, human confirms via UI | P4 |
| 5 | L1 event window | Rolling 48h | P1 (cheap to change) |
| 6 | Calendar coverage | US + CN + EU + JP first (~60 entries/yr) | C1 |
| 7 | Calendar maintenance | Manual file edit; agent flags discrepancies | C2 |
| 8 | Calendar default window | Next 14 days | C1 |

---

## File map

**Create — L1 deterministic layer**
- `pipeline/intel_events.py`: normalize, dedupe, cluster, score, select evidence, detect gaps.
- `config/intel_weights.py`: scoring weights and selection quotas (tunable without touching logic).
- `tests/test_intel_events.py`: clustering, scoring explainability, quota enforcement, gap detection.

**Create — inference client & protocol**
- `core/qianwen_client.py`: OpenAI-compatible client; thinking flag, effort, retries, raw-response capture.
- `pipeline/intel_packet.py`: immutable task packet + `input_hash`.
- `pipeline/intel_importer.py`: schema + reference + semantics validation, single-transaction commit.
- `pipeline/intel_cycle.py`: prepare / reason / commit / status orchestration.
- `scripts/run_intel_cycle.py`: CLI entry.
- `schemas/intel_task.schema.json`, `schemas/intel_narrative.schema.json`.
- `tests/test_qianwen_client.py`, `tests/test_intel_packet.py`, `tests/test_intel_importer.py`, `tests/test_intel_cycle.py`.

**Create — calendar**
- `config/macro_calendar.py`: maintained macro schedule with `as_of`.
- `pipeline/intel_schedule.py`: builtin expansion, news extraction, merge/dedupe, staleness flags.
- `schemas/intel_schedule.schema.json`.
- `tests/test_macro_calendar.py`, `tests/test_intel_schedule.py`.

**Create — web**
- `web/intel.html`, `web/intel.js`: threads, causal chain, scenarios, review.
- `web/calendar.html`, `web/calendar.js`: timeline, category filter, verification points.
- `tests/test_intel_api.py`, `tests/test_calendar_api.py`, `tests/test_intel_frontend.py`, `tests/test_calendar_frontend.py`.

**Modify**
- `db/database.py`: additive DDL for 5 new tables only. No drops, no column removal.
- `web/server.py`: new routes + APIs. Keep `_free_port` and all existing pages intact.
- `web/shared-ui.js`, `web/i18n.js`: nav entries + zh/en keys (both locales together).
- `config/settings.py`, `.env.example`: endpoint/model/proxy settings; **no API key**.
- `pipeline/scheduler.py`: optional daily trigger, gated by config.
- `AGENTS.md`, `README.md`, `README.zh.md`: document the new board.
- `tests/test_server_boot.py`: extend page/API assertions for the two new pages.

---

## Chunk 1: Deterministic event layer (P1)

Zero model cost. This is the foundation — if clustering or scoring is wrong, no model can save it.

### Task 1: Event clustering and explainable scoring

**Files:**
- Create: `config/intel_weights.py`, `pipeline/intel_events.py`
- Modify: `db/database.py`
- Test: `tests/test_intel_events.py`

- [ ] **Step 1: Write failing tests for normalization and dedupe**

Cover: title normalization keeps digits; 3-gram Jaccard ≥ 0.85 merges near-duplicates; bilingual rows sharing `storyPath` merge into one event retaining both titles; distinct events stay separate.

- [ ] **Step 2: Run and verify failure**

Run: `venv/bin/python3 -m pytest tests/test_intel_events.py -q`
Expected: fails — module does not exist.

- [ ] **Step 3: Add additive `intel_events` DDL**

Columns per design §4. `CREATE TABLE IF NOT EXISTS` only. Include `score_breakdown` (JSON) and `is_selected`.

- [ ] **Step 4: Implement normalization, clustering, scoring**

Cluster key `(title_cluster, symbol_intersection, ±6h bucket)`. Scoring exactly as design §3 L1, weights read from `config/intel_weights.py`. **Persist every sub-score** so selection is auditable.

- [ ] **Step 5: Write and pass tests for scoring explainability**

Assert `score_breakdown` sums to `score`; assert an urgent multi-provider event outranks a single-source price recap; assert weights are read from config (monkeypatch a weight, see ranking change).

- [ ] **Step 6: Run focused tests and verify migration safety**

Run: `venv/bin/python3 -m pytest tests/test_intel_events.py -q`

There is no dedicated database test file in this repo, so assert migration safety
directly inside `tests/test_intel_events.py`: after `init_db()` on a temp DB that
already holds `raw_news` rows, the rows survive and no existing table is dropped.
Also confirm against the live DB read-only:

```bash
sqlite3 data/tv_news.db "SELECT COUNT(*) FROM raw_news;"   # unchanged before/after
```

- [ ] **Step 7: Commit**

```bash
git add config/intel_weights.py pipeline/intel_events.py db/database.py tests/test_intel_events.py
git commit -m "feat: add deterministic news event clustering and scoring"
```

### Task 2: Evidence selection with quotas and gap detection

**Files:**
- Modify: `pipeline/intel_events.py`
- Test: `tests/test_intel_events.py`

- [ ] **Step 1: Write failing quota and gap tests**

Cover: Top-N default 40 / cap 60; ≥3 distinct markets; ≥2 urgent when available; single provider ≤40%; body truncated to 1,200 chars keeping head+tail; `data_gap.is_stale` true when newest evidence >24h before cutoff; `coverage_gaps` lists both historical gaps.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Implement selection and gap detection**

Quotas are hard constraints applied after score ordering. Gap detection scans actual published timestamps, not assumptions.

- [ ] **Step 4: Verify against real data**

Run a read-only pass over the live DB and print: event count, selected count, market spread, provider share, gap list. **Inspect the output yourself** — this is the checkpoint where clustering quality is judged.

- [ ] **Step 5: Run tests and commit**

```bash
git add pipeline/intel_events.py tests/test_intel_events.py
git commit -m "feat: add evidence selection quotas and data-gap detection"
```

### Task 3: Read-only events API

**Files:**
- Modify: `web/server.py`
- Test: `tests/test_intel_api.py`

- [ ] **Step 1: Write failing API tests**

`GET /api/intel/events?hours=48&limit=50` returns events with `score_breakdown`, member ids, and gap info. Assert no write occurs. Assert `PRG`-style `{ok: true, ...}` shape.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Implement the endpoint**

Read-only. Never expose raw API keys anywhere.

- [ ] **Step 4: Run tests, verify live endpoint, commit**

Restart services, `curl` the endpoint, confirm real events return.

```bash
git add web/server.py tests/test_intel_api.py
git commit -m "feat: expose read-only intelligence events API"
```

---

## Chunk 2: Builtin macro calendar (C1)

Also zero model cost, and independently useful — "what's coming in the next two weeks" has value even before reasoning exists.

### Task 4: Maintained macro calendar with staleness flags

**Files:**
- Create: `config/macro_calendar.py`
- Modify: `db/database.py`
- Test: `tests/test_macro_calendar.py`

- [ ] **Step 1: Write failing calendar tests**

Cover: fixed dates expand correctly; rule-based entries ("first Friday") resolve to right dates; every entry carries `as_of`; entries older than the review threshold get `needs_review=1`; timezone handling is Asia/Shanghai.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Add `intel_schedule` DDL**

Per design §8.4, including `origin`, `source_news_id`, `as_of`, `needs_review`, `related_thread_ids`, `is_verification_point`.

- [ ] **Step 4: Author the calendar data**

US + CN + EU + JP: FOMC, CPI, PCE, nonfarm payrolls, GDP, PMI, central bank decisions. **Each entry needs a real date and an `as_of`.** Do not invent dates — leave a TODO comment where a date is genuinely unknown rather than guessing.

- [ ] **Step 5: Run tests and commit**

```bash
git add config/macro_calendar.py db/database.py tests/test_macro_calendar.py
git commit -m "feat: add maintained macro event calendar"
```

### Task 5: Calendar API and page

**Files:**
- Create: `web/calendar.html`, `web/calendar.js`
- Modify: `web/server.py`, `web/shared-ui.js`, `web/i18n.js`, `tests/test_server_boot.py`
- Test: `tests/test_calendar_api.py`, `tests/test_calendar_frontend.py`

- [ ] **Step 1: Write failing API and frontend tests**

API: `GET /api/calendar?days=14&category=all` groups by day, sorts high importance first, exposes `time_precision` and `needs_review`. Frontend: `approx` never renders as a definite date; `needs_review` shows a visible badge; past events collapse but remain reachable.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Implement API, page, nav, i18n**

Add nav entry in `NAV_ITEMS`; add zh **and** en keys together. Extend `test_server_boot.py` to assert `/calendar` returns 200.

- [ ] **Step 4: Run tests, restart, verify the real page at desktop and narrow width**

- [ ] **Step 5: Commit**

```bash
git add web/calendar.html web/calendar.js web/server.py web/shared-ui.js web/i18n.js tests/test_calendar_api.py tests/test_calendar_frontend.py tests/test_server_boot.py
git commit -m "feat: add forward-looking calendar page"
```

---

## Chunk 3: Inference client and commit boundary (P2)

### Task 6: Qianwen client with the measured gotchas encoded

**Files:**
- Create: `core/qianwen_client.py`, `config/settings.py` additions
- Test: `tests/test_qianwen_client.py`

- [ ] **Step 1: Write failing client tests (no network)**

Mock the HTTP layer. Assert: `enable_thinking` sent at top level; `reasoning_effort` passed through; **never** sends `off`; **never** uses `developer` role; `max_tokens` defaults to 8192; key read from `~/.dsh/.credentials.yaml`; proxy honored; raw response captured on both success and failure; non-JSON reply raises a typed error.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Implement the client**

Read key at call time, never log it. Add settings for endpoint/model/proxy — **no key in settings or `.env.example`**.

- [ ] **Step 4: One live smoke test**

A single real call confirming the route works, asserting the returned `model` field equals `deepseek-v4.1-flash-1017`. Keep it out of the default suite (mark it) so CI stays offline.

- [ ] **Step 5: Run tests and commit**

```bash
git add core/qianwen_client.py config/settings.py .env.example tests/test_qianwen_client.py
git commit -m "feat: add Qianwen Token Plan inference client"
```

### Task 7: Task packet and result schema

**Files:**
- Create: `pipeline/intel_packet.py`, `schemas/intel_task.schema.json`, `schemas/intel_narrative.schema.json`
- Test: `tests/test_intel_packet.py`

- [ ] **Step 1: Write failing packet tests**

Stable canonical hash; timestamped news lines (`[abs · rel]`); independent thread-history section; `data_gap` + `coverage_gaps` present; non-finite numbers rejected; input rows not mutated.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Write both schemas**

Result schema requires: `thread`, `links[]` (each with non-empty `evidence_news_ids`), `scenarios[]` (each with non-empty `trigger_conditions` **and** `falsifiers`), probabilities. Set `additionalProperties: false` deliberately.

- [ ] **Step 4: Implement the packet builder**

- [ ] **Step 5: Run tests and commit**

```bash
git add pipeline/intel_packet.py schemas/ tests/test_intel_packet.py
git commit -m "feat: define intelligence task and narrative contracts"
```

### Task 8: Validation and transactional import

**Files:**
- Create: `pipeline/intel_importer.py`
- Test: `tests/test_intel_importer.py`

- [ ] **Step 1: Write failing safety tests**

Reject: hash mismatch; unknown `news_id`; time reversal; probabilities not summing to 1.0 (±0.01); empty `trigger_conditions` or `falsifiers`; unfalsifiable wording; extra top-level fields; unparseable JSON; stale-data current-tense assertions. Assert **rollback leaves no partial rows** after a late failure. Assert re-import of the same `run_id` is idempotent.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Implement layered validation**

Schema first, then hash/version, then references, then semantics, then scenario rules.

- [ ] **Step 4: Implement single-transaction commit**

Threads, links, scenarios in one transaction. Append-only; history distinguished by `run_id`.

- [ ] **Step 5: Run tests and commit**

```bash
git add pipeline/intel_importer.py tests/test_intel_importer.py
git commit -m "feat: validate and transactionally import narrative results"
```

### Task 9: Cycle orchestration and CLI

**Files:**
- Create: `pipeline/intel_cycle.py`, `scripts/run_intel_cycle.py`
- Test: `tests/test_intel_cycle.py`

- [ ] **Step 1: Write failing lifecycle tests**

`prepare` writes task atomically; `reason` captures raw output even on failure; `commit` validates then writes receipt; `status` never mutates; rerun is idempotent; failed run keeps artifacts under ignored `data/intel_jobs/<run_id>/`.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Implement cycle + CLI with distinct exit codes**

- [ ] **Step 4: Dry-run against a temp DB, then one supervised real run**

Inspect task, raw result, receipt. **Do not commit a fabricated result.**

- [ ] **Step 5: Run tests and commit**

```bash
git add pipeline/intel_cycle.py scripts/run_intel_cycle.py tests/test_intel_cycle.py
git commit -m "feat: add intelligence cycle command"
```

---

## Chunk 4: News-extracted schedule (C2)

### Task 10: Extraction and dual-source merge

**Files:**
- Create: `pipeline/intel_schedule.py`, `schemas/intel_schedule.schema.json`
- Test: `tests/test_intel_schedule.py`

- [ ] **Step 1: Write failing extraction tests**

Relative dates resolved against **the news publish date**, not today (regression: "本周五" published Thu 11-26 → 11-27). `source_news_id` must exist. `approx` preserved. Events without a time cue are not extracted. Merge keeps builtin authority plus the news evidence link.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Implement extraction prompt + merge/dedupe**

Dedupe on `(normalized title, date)`. Never overwrite a builtin date with a model guess.

- [ ] **Step 4: Supervised real extraction, inspect every date**

The measured baseline is 8/8 correct — hold that bar.

- [ ] **Step 5: Run tests and commit**

```bash
git add pipeline/intel_schedule.py schemas/intel_schedule.schema.json tests/test_intel_schedule.py
git commit -m "feat: extract scheduled events from news and merge sources"
```

---

## Chunk 5: Narrative UI and linkage (P3, C3)

### Task 11: `/intel` page

**Files:**
- Create: `web/intel.html`, `web/intel.js`
- Modify: `web/server.py`, `web/shared-ui.js`, `web/i18n.js`, `tests/test_server_boot.py`
- Test: `tests/test_intel_frontend.py`

- [ ] **Step 1: Write failing frontend tests**

Every causal link renders its evidence ids as clickable news references; scenarios show triggers **and** falsifiers; probabilities displayed; stale data shows a prominent banner; HTML escaping on all model-produced text.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Implement page, nav, i18n**

- [ ] **Step 4: Verify the real page with a committed result**

- [ ] **Step 5: Commit**

```bash
git add web/intel.html web/intel.js web/server.py web/shared-ui.js web/i18n.js tests/test_intel_frontend.py tests/test_server_boot.py
git commit -m "feat: add narrative intelligence page"
```

### Task 12: Calendar ↔ narrative linkage

**Files:**
- Modify: `pipeline/intel_importer.py`, `pipeline/intel_schedule.py`, `web/calendar.js`, `web/intel.js`
- Test: `tests/test_intel_schedule.py`, `tests/test_calendar_frontend.py`

- [ ] **Step 1: Write failing linkage tests**

A scenario trigger naming a dated event attaches to that schedule row; the calendar row shows which thread/scenario it verifies; verification-point filter works.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Implement bidirectional linkage**

- [ ] **Step 4: Run tests, verify both pages, commit**

```bash
git add pipeline/intel_importer.py pipeline/intel_schedule.py web/calendar.js web/intel.js tests/test_intel_schedule.py tests/test_calendar_frontend.py
git commit -m "feat: link calendar events to narrative verification points"
```

---

## Chunk 6: Review loop and docs (P4)

### Task 13: Scenario outcome adjudication

**Files:**
- Modify: `pipeline/intel_cycle.py`, `web/server.py`, `web/intel.js`
- Test: `tests/test_intel_cycle.py`, `tests/test_intel_api.py`

- [ ] **Step 1: Write failing tests**

Past-due scenarios auto-mark `expired`; agent may propose `confirmed`/`refuted` with evidence; human confirmation is recorded with timestamp; outcome changes never rewrite history rows.

- [ ] **Step 2: Run and verify failure**

- [ ] **Step 3: Implement expiry sweep + adjudication API**

- [ ] **Step 4: Run tests and commit**

```bash
git add pipeline/intel_cycle.py web/server.py web/intel.js tests/test_intel_cycle.py tests/test_intel_api.py
git commit -m "feat: add scenario review and outcome adjudication"
```

### Task 14: Documentation and final verification

**Files:**
- Modify: `AGENTS.md`, `README.md`, `README.zh.md`, `pipeline/scheduler.py`

- [ ] **Step 1: Document the board**

AGENTS.md: replace §3.1 "removed, awaiting design" with the implemented architecture; keep the timestamp and history-ordering rules. Both READMEs together, language switch links intact.

- [ ] **Step 2: Optional daily scheduler trigger**

Gated by config, off by default. Must not disturb news polling.

- [ ] **Step 3: Secret scan**

Run: `grep -rnE "DASHSCOPE_API_KEY *= *[^ ]|sk-[A-Za-z0-9]{20}" AGENTS.md README.md README.zh.md .env.example config/ core/ pipeline/`
Expected: no real credential.

- [ ] **Step 4: Full verification**

```bash
venv/bin/python3 -m pytest tests/ -q
venv/bin/python3 -m py_compile web/server.py pipeline/*.py core/*.py
node --check web/intel.js && node --check web/calendar.js
bash tvnews.sh restart && bash tvnews.sh status
```

Then confirm every page returns 200 (`/`, `/analytics`, `/system`, `/backup`, `/config/backfill`, `/intel`, `/calendar`) and removed pages still 404.

- [ ] **Step 5: Commit**

```bash
git add AGENTS.md README.md README.zh.md pipeline/scheduler.py
git commit -m "docs: document the intelligence board"
```

---

## Standing constraints

- **Read `raw_news` only.** No writes, no deletes, no `DROP TABLE`.
- All five new tables are additive `CREATE TABLE IF NOT EXISTS`; `init_db()` stays idempotent.
- **No API key in the repo.** Read from `~/.dsh/.credentials.yaml` at call time; never log it; `/api/*` must never return it.
- Model output is untrusted input: escape on render, validate before commit, reject on any rule violation.
- Data gaps are surfaced, never interpolated. No cross-gap continuity claims.
- Every task/result/raw-response artifact lands under `data/intel_jobs/` (gitignored) so runs are replayable.
- Both READMEs and both i18n locales change together.
- `tests/test_server_boot.py` must keep passing — it catches the class of bug where a refactor breaks startup or drops a page route.

## Suggested execution order

**P1 → C1 → P2 → C2 → P3 → C3 → P4**

Rationale: P1 and C1 cost nothing and each delivers standalone value. P1 exposes clustering/scoring quality early — the single biggest design risk. C1 gives a usable calendar before any reasoning exists. C2's extraction is already measured at 8/8 correct, so it carries little risk once the client exists.