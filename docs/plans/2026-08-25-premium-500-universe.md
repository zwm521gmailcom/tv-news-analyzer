# Premium 500 Asset Universe Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a deduplicated, fully visible premium universe of up to 500 assets with entity/crypto-focused categories, long-horizon quality indicators, and a readable all-assets table.

**Architecture:** Replace the current scattered fallback lists with one primary-category asset registry plus dynamic crypto expansion and a stable fallback. Snapshot generation consumes the registry once, deduplicates before writing, and records partial-data status without deleting historical rows. The API exposes complete lists and robust category statistics; the page renders all available rows in a scrollable table while preserving category/core filters.

**Tech Stack:** Python 3, Flask, SQLite, unittest, vanilla JavaScript/CSS, yfinance-compatible symbols, existing price client and snapshot builder.

---

## Chunk 1: Asset registry and category model

### Task 1: Define the registry contract and regression tests

**Files:**
- Modify: `tests/test_premium_api.py`
- Create: `tests/test_premium_universe_500.py`

- [ ] **Step 1: Write failing tests**

  Cover: unique Ticker count, one primary category per Ticker, 16 category names/order, target count metadata, Chinese name coverage for static assets, and no legacy `country_etf` misclassification for `VTI`, `IWM`, `EEM`, or `EFA`.

- [ ] **Step 2: Run the focused tests and verify the expected failures**

  Run: `python3 -m unittest tests.test_premium_universe_500 -v`
  Expected: failures because the registry and new category contract do not yet exist.

- [ ] **Step 3: Implement the minimal registry**

  Modify `core/universe.py` to expose a single normalized registry/universe builder. Use explicit category lists for static assets, reserve the crypto category for the dynamic top-100 path, and return metadata needed by the UI. Do not add duplicate Tickers across primary categories.

- [ ] **Step 4: Add stable Chinese names and category labels**

  Modify `core/ticker_names_zh.py` and the i18n/category-label source so every static registry symbol has a readable Chinese display name and every category has a Chinese/English label.

- [ ] **Step 5: Run the focused tests and verify green**

  Run: `python3 -m unittest tests.test_premium_universe_500 -v`
  Expected: PASS with the registry count and category invariants.

### Task 2: Expand dynamic crypto safely

**Files:**
- Modify: `core/universe.py`
- Modify: `tests/test_premium_api.py`
- Modify: `tests/test_premium_universe_500.py`

- [ ] **Step 1: Write a failing test for dynamic crypto expansion and fallback**

  Mock CoinGecko with 100 unique symbols, assert all 100 are retained, and assert a failed response uses a static list without returning an empty crypto category.

- [ ] **Step 2: Run the test and verify it fails**

  Run: `python3 -m unittest tests.test_premium_universe_500 -v`
  Expected: the current implementation returns only 8 crypto symbols.

- [ ] **Step 3: Implement the smallest dynamic/fallback change**

  Retain the top 100 unique CoinGecko symbols, sanitize collisions, and merge only missing fallback symbols until the category target is met. Preserve the existing 24-hour cache and never clear a previously usable cache because a refresh failed.

- [ ] **Step 4: Run universe and API tests**

  Run: `python3 -m unittest tests.test_premium_universe_500 tests.test_premium_api -v`
  Expected: PASS.

## Chunk 2: Snapshot ingestion and long-horizon quality

### Task 3: Deduplicate before snapshot writes

**Files:**
- Modify: `scripts/build_premium_snapshot.py`
- Modify: `tests/test_premium_universe_500.py`
- Modify: `tests/test_premium_calculator.py`

- [ ] **Step 1: Write a failing test for duplicate input and stable primary category**

  Pass a universe containing the same Ticker in two categories and assert the builder produces one snapshot row with the registry-selected primary category.

- [ ] **Step 2: Run the test and verify it fails**

  Run: `python3 -m unittest tests.test_premium_universe_500 -v`
  Expected: current iteration can write the same Ticker more than once and relies on replacement order.

- [ ] **Step 3: Implement registry-first deduplication**

  Normalize the universe into an ordered `ticker -> asset metadata` map before price fetching. Keep the existing append-only historical behavior and `INSERT OR REPLACE` semantics only for the same `(snapshot_at, ticker)` logical row after deduplication.

- [ ] **Step 4: Add explicit data-quality status to the snapshot response path**

  Reuse existing nullable horizon fields and add a derived status (`complete`, `partial`, `unavailable`) at API serialization time unless a schema migration is proven necessary. A failed asset must be reported in the run summary, not silently counted as complete.

- [ ] **Step 5: Run calculator, snapshot, and API tests**

  Run: `python3 -m unittest tests.test_premium_calculator tests.test_premium_universe_500 tests.test_premium_api -v`
  Expected: PASS.

### Task 4: Add a dry-run/backfill report for the expanded universe

**Files:**
- Modify: `scripts/build_premium_snapshot.py`
- Create or modify: `tests/test_premium_snapshot_report.py`

- [ ] **Step 1: Write failing tests for counts and skipped reasons**

  Assert dry-run output includes configured, unique, fetched, complete, partial, skipped, and category counts without writing rows.

- [ ] **Step 2: Run the test and verify it fails**

- [ ] **Step 3: Implement the report and safe full backfill command**

  Keep default `--days 500`, add an explicit report mode, and ensure no delete path is introduced. Use bounded concurrency only where the existing rate limiter allows it.

- [ ] **Step 4: Run the report tests**

  Run: `python3 -m unittest tests.test_premium_snapshot_report -v`
  Expected: PASS.

## Chunk 3: API statistics and complete asset views

### Task 5: Add robust category statistics

**Files:**
- Modify: `web/server.py`
- Modify: `tests/test_premium_api.py`

- [ ] **Step 1: Write failing tests for median, breadth, valid sample count, and 500D completeness**

  Use deliberately skewed values to prove the category median is not the arithmetic mean, and include rows with missing `ma_500` to verify they remain visible but are excluded from long-term quality metrics.

- [ ] **Step 2: Run the API tests and verify the expected failures**

- [ ] **Step 3: Implement the statistics response**

  Extend `/api/premium/summary` and `/api/premium/by_category_heatmap` with `valid_count`, `median_premium_pct`, `overvalued_pct`, `undervalued_pct`, and `complete_500d_pct`, while preserving existing response fields for compatibility.

- [ ] **Step 4: Add an explicit all-assets response**

  Extend `/api/premium/by_category` with `category=all` and `limit=all` semantics, capped at the configured 500 asset safety limit. Preserve the selected snapshot/time-machine path and return a stable total count.

- [ ] **Step 5: Run the API suite**

  Run: `python3 -m unittest tests.test_premium_api tests.test_premium_timemachine -v`
  Expected: PASS.

### Task 6: Render all 500 assets with core/category filters

**Files:**
- Modify: `web/premium.html`
- Modify: `web/premium.js`
- Modify: `web/i18n.js`
- Modify: `tests/test_premium_frontend.py`

- [ ] **Step 1: Write failing DOM/JavaScript tests**

  Assert an all-assets selector, core filter, complete-list request, no hardcoded `limit=100` for the default list, visible total count, and data-quality status markup.

- [ ] **Step 2: Run frontend tests and verify red**

  Run: `python3 -m unittest tests.test_premium_frontend -v`

- [ ] **Step 3: Implement the all-assets view**

  Add an explicit “全部资产” mode that renders every returned row in a scrollable container. Category cards filter the same complete dataset; core is a filter, not a hidden subset. Keep row click/detail modal behavior.

- [ ] **Step 4: Add quality and category metadata to each row**

  Show primary category, optional form/region label, and `500D 完整`/`部分数据` status without replacing the existing Chinese name or Ticker columns.

- [ ] **Step 5: Rebalance table columns and responsive behavior**

  Use a shared CSS grid definition for header/body with a larger Chinese-name track, compact numeric tracks, and a wider pointer track. Add a scroll container/min-width for narrow viewports and a sticky table header for the 500-row view.

- [ ] **Step 6: Run frontend tests and Node syntax checks**

  Run: `python3 -m unittest tests.test_premium_frontend -v && node --check web/premium.js`
  Expected: PASS.

## Chunk 4: Backfill and verification

### Task 7: Run dry-run, full snapshot backfill, and inspect counts

**Files:**
- No source changes expected; use `scripts/build_premium_snapshot.py` and SQLite read-only queries.

- [ ] **Step 1: Run the expanded-universe dry run**

  Run the report mode with `--days 500 --dry-run` and record configured/unique/fetched/skipped counts.

- [ ] **Step 2: Run the full backfill**

  Run the approved 500-day snapshot build without deleting existing data. Capture logs and skipped reasons.

- [ ] **Step 3: Verify database invariants**

  Confirm the latest snapshot has no duplicate Tickers, primary categories are stable, all rows remain append-only, and 365D/500D coverage is reported accurately.

### Task 8: Verify the running page and regression suite

**Files:**
- No source changes expected unless verification finds a regression.

- [ ] **Step 1: Run the focused premium suite and compile checks**

  Run: `python3 -m unittest tests.test_premium_calculator tests.test_premium_api tests.test_premium_frontend tests.test_premium_timemachine tests.test_premium_universe_500 tests.test_premium_snapshot_report -v && python3 -m compileall -q web/server.py core/universe.py core/premium_calculator.py scripts/build_premium_snapshot.py db/database.py && node --check web/premium.js && git diff --check`

- [ ] **Step 2: Verify service status**

  Run: `./tvnews.sh status`
  Expected: News and Web are running.

- [ ] **Step 3: Verify the page in the in-app browser**

  Reload `http://127.0.0.1:5888/premium?verify=zh-name-2`, inspect the 1492px viewport, choose “全部资产”, scroll to the last row, check one entity category and crypto category, and confirm the table columns stay aligned and the browser console has no errors.

- [ ] **Step 4: Report actual coverage**

  Report the exact unique asset count, per-category counts, complete 500D count, partial count, skipped count, and any remaining data-source limitations. Do not claim 500 complete assets if the run produced fewer.
