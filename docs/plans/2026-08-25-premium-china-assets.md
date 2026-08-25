# 中国资产扩容与中文名称清晰化 Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将资产溢价监控池从 500 扩展到约 550 个，并补充可读、明确的中国资产中文名称。

**Architecture:** 在 `core/universe.py` 的现有 16 类注册表中扩容中国指数、ETF、债券/利率和人民币资产；在 `core/ticker_names_zh.py` 集中维护名称；API 和前端继续读取同一注册表，不新增中国专用数据流。

**Tech Stack:** Python、SQLite、Flask、yfinance、unittest、浏览器验收。

---

## Chunk 1: Registry contract and failing tests

### Task 1: Define the expanded universe contract

**Files:**
- Modify: `tests/test_premium_universe_500.py`
- Modify: `tests/test_premium_api.py`

- [ ] **Step 1: Write failing tests**
  - Change the target-count assertion from 500 to 550.
  - Add assertions that the registry includes Chinese index, ETF, bond/rate, and RMB tickers with explicit names.
  - Add an API assertion that the all-assets universe target is 550.
- [ ] **Step 2: Run focused tests to verify the expected failures**
  - Run: `./.venv/bin/python -m unittest tests.test_premium_universe_500 tests.test_premium_api -q`
  - Expected: FAIL because category targets and Chinese metadata still reflect the 500-asset registry.

## Chunk 2: Expand categories and names

### Task 2: Add China-focused tickers without duplicate primary categories

**Files:**
- Modify: `core/universe.py`

- [ ] **Step 1: Adjust category targets by +50 total**
  - Expand `stock_index`, `stock_etf`, `sector_etf`, `country_etf`, and `bond` targets while keeping every existing category present.
  - Add only symbols supported by the existing yfinance price path.
  - Keep the dedupe and first-primary-category rules unchanged.
- [ ] **Step 2: Run the registry tests**
  - Run: `./.venv/bin/python -m unittest tests.test_premium_universe_500 -q`
  - Expected: the count and uniqueness contract passes once names are added.

### Task 3: Make Chinese names explicit

**Files:**
- Modify: `core/ticker_names_zh.py`

- [ ] **Step 1: Add names for every new Chinese ticker and current ambiguous Chinese ETFs**
  - Use the format specified in the design: subject + market/asset type.
  - Keep non-Chinese existing names unchanged unless they are generic category fallbacks.
- [ ] **Step 2: Run name and API tests**
  - Run: `./.venv/bin/python -m unittest tests.test_premium_api tests.test_premium_universe_500 -q`
  - Expected: all new Chinese name assertions pass.

## Chunk 3: Snapshot/API compatibility

### Task 4: Validate expansion against snapshot and API boundaries

**Files:**
- Modify: `tests/test_premium_snapshot_report.py` only if the target-count contract is hard-coded.
- Modify: `tests/test_premium_api.py` only if all-assets target assertions need the new 550 value.

- [ ] **Step 1: Run the complete premium regression suite**
  - Run: `./.venv/bin/python -m unittest tests.test_premium_calculator tests.test_premium_api tests.test_premium_frontend tests.test_premium_timemachine tests.test_premium_universe_500 tests.test_premium_snapshot_report -q`
  - Expected: PASS; existing 365/500-day fallback and category-card behavior remain unchanged.
- [ ] **Step 2: Verify API counts without mutating data**
  - Request `/api/premium/by_category?category=all&limit=all` and `/api/premium/by_category_heatmap`.
  - Confirm the registered universe is 550 and missing rows are retained with `data_quality=unavailable`.

## Chunk 4: Browser verification

### Task 5: Verify Chinese visibility and readable names in the live page

**Files:**
- No source changes unless browser verification finds a rendering defect.

- [ ] **Step 1: Restart the local service**
  - Run: `./tvnews.sh restart` using the existing service session.
- [ ] **Step 2: Open `/premium?verify=layout-final` in a fresh browser tab**
  - Confirm Chinese cards and names are visible, the all-assets count is 550, and missing assets remain labeled.
  - Click the China-related category cards and inspect several rows.
- [ ] **Step 3: Check browser logs and service status**
  - Expected: no page errors/warnings and both News/Web processes running.
