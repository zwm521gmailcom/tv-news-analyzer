# Premium Country Filter Implementation Plan

> **For agentic workers:** REQUIRED: Use `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a monitored-asset-only country/region selector whose filter propagates through every premium-page panel and detail table.

**Architecture:** Add explicit country metadata to the shared premium asset registry, expose a latest-snapshot country-options endpoint, and apply one optional `country` query parameter across summary, heatmap, and detail APIs. The browser keeps the selected country as page state and sends it to every data request.

**Tech Stack:** Flask, SQLite, vanilla JavaScript, HTML/CSS, unittest.

---

### Task 1: Add country metadata contract tests

**Files:**
- Modify: `tests/test_premium_universe_500.py`
- Modify: `tests/test_premium_api.py`

- [ ] Write failing tests for China metadata and monitored-only country options.
- [ ] Run the focused tests and confirm they fail because `country` metadata and `/api/premium/countries` do not exist.

### Task 2: Implement explicit country classification

**Files:**
- Create: `core/asset_countries.py`
- Modify: `core/universe.py`

- [ ] Add stable ticker/category classification with China, major country/region exposures, global/multi-country, crypto, FX, and unknown fallbacks.
- [ ] Add `country` to every asset registry record without changing the 550 universe or core-200 boundary.
- [ ] Run the universe contract tests and confirm all current registry assets have a non-empty country group.

### Task 3: Add country-aware premium APIs

**Files:**
- Modify: `web/server.py`
- Modify: `tests/test_premium_api.py`

- [ ] Add `/api/premium/countries`, deriving options from the latest monitored snapshot rather than the static universe alone.
- [ ] Add optional `country` filtering to summary, heatmap, and by-category endpoints before calculating counts and statistics.
- [ ] Include `country` in returned asset rows and preserve existing behavior when the parameter is omitted.
- [ ] Run API tests for China filtering, all-country restoration, and category counts.

### Task 4: Link the selector to every premium panel

**Files:**
- Modify: `web/premium.html`
- Modify: `web/premium.js`
- Modify: `tests/test_premium_frontend.py`

- [ ] Add a country selector with a monitored-count label and an all option.
- [ ] Keep `activeCountry` in page state and append it to summary, heatmap, summary-detail, category-detail, and time-machine requests where applicable.
- [ ] Reset active category/summary detail selection when the country changes and reload all panels.
- [ ] Run frontend contract tests and `node --check web/premium.js`.

### Task 5: Full verification and live page check

**Files:**
- No new source files.

- [ ] Run the focused premium test suite.
- [ ] Restart the local service.
- [ ] Verify the country list contains only monitored countries, China filtering changes all panels, and “全部国家/地区” restores the prior counts.
- [ ] Check browser console for errors and inspect the final diff.
