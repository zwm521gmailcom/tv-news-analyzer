# Premium Chinese Name Column Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add static Chinese names to the asset-premium API and display them in the premium page without changing the database schema.

**Architecture:** A focused `core/ticker_names_zh.py` module owns the yfinance ticker-to-name mapping and returns `—` for unknown symbols. Premium API handlers enrich display payloads with `name_zh`; the existing premium page renders the field in Top 5 rows, the category table, and the detail title. Historical storage remains unchanged.

**Tech Stack:** Python, Flask, SQLite read APIs, vanilla JavaScript, unittest.

---

## Chunk 1: Mapping and API contract

### Task 1: Add failing tests for Chinese-name enrichment

**Files:**
- Modify: `tests/test_premium_api.py`
- Modify: `tests/test_premium_frontend.py`

- [ ] Add tests for known/unknown static mapping and `name_zh` on summary Top 5, category items, and historical snapshot items.
- [ ] Add an HTML assertion for the Chinese-name column and a JS assertion that renderers use `name_zh`.
- [ ] Run the focused tests and confirm they fail because the field and column do not exist.

### Task 2: Implement the static mapping

**Files:**
- Create: `core/ticker_names_zh.py`

- [ ] Cover the built-in 12-category universe symbols with concise Chinese display names.
- [ ] Expose `get_ticker_name_zh(ticker)` with `—` fallback.
- [ ] Run mapping tests and confirm they pass.

### Task 3: Enrich premium API responses

**Files:**
- Modify: `web/server.py`

- [ ] Import the mapping helper locally with the other premium helpers.
- [ ] Add `name_zh` to summary Top 5 items, category items, and snapshot items.
- [ ] Keep database SQL and stored schema unchanged.
- [ ] Run all premium API tests.

## Chunk 2: Frontend and verification

### Task 4: Render Chinese names

**Files:**
- Modify: `web/premium.html`
- Modify: `web/premium.js`
- Modify: `web/i18n.js` only if a new translation key is required.

- [ ] Add the 中文名称 header and matching grid column.
- [ ] Render `name_zh` with HTML escaping in Top 5, list rows, and the modal title.
- [ ] Fall back to `—` if an older API response lacks the field.

### Task 5: Verify the page

- [ ] Run `python3 -m unittest tests.test_premium_api tests.test_premium_frontend -v`.
- [ ] Run `node --check web/premium.js` and `git diff --check`.
- [ ] Reload `http://127.0.0.1:5888/premium` and verify the table shows Chinese names and no new console errors.
