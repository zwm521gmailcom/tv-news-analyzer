# Analytics 信息评估台 Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 `/analytics` 改造成能快速评估信息质量、市场结构和时间变化的分析台。

**Architecture:** 保持 Flask 单页和 Chart.js 架构；后端在现有 analytics API 上增加当前窗口元数据、上一等长窗口对照和按北京时间聚合的市场时间序列。前端按“控制与状态 → 核心判断 → 当前窗口时间序列 → 结构拆解 → 全历史基线”组织内容，所有窗口切换只影响当前窗口模块。

**Tech Stack:** Python 3.10+、Flask、SQLite、原生 HTML/CSS/JavaScript、Chart.js 4.4、unittest。

---

## Files and responsibilities

- Modify: `web/server.py` — extend `/api/analytics` and `/api/analytics/period` without changing existing response fields.
- Modify: `web/analytics.html` — replace the current chart-first layout with the approved information hierarchy and robust loading/error/empty states.
- Create: `web/analytics.js` — keep chart rendering, window switching, ranking output, and error handling out of the HTML document.
- Create: `tests/test_analytics.py` — isolated temporary SQLite API tests for the new data contract and time-window calculations.
- Modify: `tests/test_analytics_frontend.py` — static DOM and JavaScript contract tests for analytics page behavior.
- Modify: `README.md` and `README.zh.md` only if the analytics route description needs to reflect the new scope.

## Chunk 1: Backend contract

### Task 1: Write failing API tests

**Files:**
- Create: `tests/test_analytics.py`
- Modify: `web/server.py` only after the tests are red.

- [x] Seed a temporary `raw_news` table with records in the current window, previous equal-length window, and outside both windows; patch `web.server.get_db` and `time.time` so tests do not depend on the live database.
- [x] Assert `/api/analytics?hours=24` returns `window`, `data_as_of`, `total`, `coverage_hours`, `avg_per_hour`, `high_urgency_rate`, `previous_total`, `previous_high_urgency_rate`, `market_hour_series`, and `top_source_share`.
- [x] Assert the current and previous totals exclude records outside their exact windows, and `market_hour_series` uses `Asia/Shanghai`/`+8 hours` labels.
- [x] Assert `/api/analytics/period` returns `scope: "all_history"` and `timezone: "Asia/Shanghai"` while retaining `periods`.
- [x] Run `python3 -m unittest tests.test_analytics -v`; expect failure because the new keys are not implemented.

### Task 2: Implement analytics aggregation

**Files:**
- Modify: `web/server.py:520-610`

- [x] Parse `hours` as the existing endpoint does and capture one `now` timestamp for all current/previous queries.
- [x] Add a small internal aggregation helper or direct queries that calculates current total, latest timestamp, distinct covered Beijing hours, average per covered hour, high-urgency rate, previous-window total/rate, and first-source share.
- [x] Add `market_hour_series` grouped by market and Beijing hour using SQLite `datetime(..., 'unixepoch', '+8 hours')`; return sorted hours and a stable market order.
- [x] Keep all existing keys and meanings unchanged; return zero/null values for empty windows instead of silently expanding the window.
- [x] Add `scope` and `timezone` to the period endpoint.
- [x] Run the API tests and confirm green.

## Chunk 2: Page hierarchy and interaction

### Task 3: Add failing frontend contract tests

**Files:**
- Create: `tests/test_analytics_frontend.py`

- [x] Assert `/analytics` contains the control IDs `hoursSelect`, `refreshAnalytics`, `analysisStatus`, `dataAsOf` and a current-window label.
- [x] Assert the page contains KPI IDs for total, coverage, average rate, high urgency, dominant market, and source concentration.
- [x] Assert canvases exist for news timeline, market-by-hour, market structure, urgency, language coverage, weekly, monthly, and daily history.
- [x] Assert error/empty state hooks and explicit `all_history`/`全历史` copy exist.
- [x] Assert the page JavaScript includes fetch error handling, no silent fallback from 24 hours to 7 days, and a refresh event.
- [x] Run `python3 -m unittest tests.test_analytics_frontend -v`; expect failure against the old layout.

### Task 4: Implement the analytics layout and rendering

**Files:**
- Modify: `web/analytics.html`
- Create: `web/analytics.js`

- [x] Replace the six generic KPI cards with the approved evaluation KPIs and a clear data-status control bar.
- [x] Add a concise generated assessment sentence based only on returned API values; label comparisons as “较上一等长窗口” and hide deltas when the API returns null.
- [x] Add the current-window news-volume chart and market-by-hour stacked chart, sharing the selected hours and Beijing labels.
- [x] Keep market donut/structure, urgency, language × market, source, and symbol views but give each a clear scope and semantic Chinese label.
- [x] Add daily history beside weekly/monthly history and mark all period charts as full-history; do not mix them with the selected-hour data.
- [x] Add disabled/loading/error/empty states, refresh button behavior, safe text rendering for provider/symbol labels, and responsive single-column behavior under 1024px.
- [x] Keep Chart.js only; destroy/recreate chart instances on refresh to avoid canvas reuse errors.

## Chunk 3: Verification and handoff

### Task 5: Run focused regression checks

**Files:**
- Modify: `README.md`, `README.zh.md` only if route wording is stale.

- [x] Run `python3 -m unittest tests.test_analytics tests.test_analytics_frontend -v`.
- [x] Run existing analytics-adjacent tests and `node --check` on extracted/inline page JavaScript where available.
- [x] Run `git diff --check` and confirm no data, logs, `.env`, or backup files are staged.
- [x] Start/restart the local service with `bash tvnews.sh restart`, then verify `/analytics`, `/api/analytics?hours=24`, `/api/analytics/period?type=day`, `/timeline`, and `/graph` return successful responses.
- [x] Inspect the rendered analytics page at desktop and narrow viewport; confirm charts, loading/error states, no horizontal overflow, and no console errors.
- [x] Commit implementation with a conventional commit such as `feat: redesign analytics evaluation dashboard`.
