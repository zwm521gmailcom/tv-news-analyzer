# 洞察时间序列与版面重构 Implementation Plan

> **For agentic workers:** REQUIRED: Use `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 重构 `/timeline` 的周期洞察，使时间窗口、数据质量、历史变化和 AI 判断形成可核验的时间序列视图。

**Architecture:** 保持周期洞察和全局叙事两套体系隔离。后端增加纯函数式数据质量与样本选择能力，并将元数据通过现有周期 API 返回；前端按“状态—本期—变化—判断—全局叙事”分层渲染。

**Tech Stack:** Python 3、SQLite/aio-sqlite、Flask、原生 HTML/CSS/JavaScript、unittest。

---

## Chunk 1: 周期窗口、历史排序与元数据

### Task 1: Add failing tests for period data quality and history order

**Files:**
- Create: `tests/test_period_insights_timeseries.py`
- Test: `pipeline/period_insights.py`

- [ ] **Step 1: Write failing tests** for target-window coverage, `data_as_of` freshness fields, and `_fetch_history` ordering by `period_end`.
- [ ] **Step 2: Run the focused tests** with `python3 -m unittest tests.test_period_insights_timeseries -v`; confirm they fail for the current reversed data note and generated-time ordering.

### Task 2: Implement data quality and history metadata

**Files:**
- Modify: `pipeline/period_insights.py`
- Modify: `web/server.py` only if response adaptation is required

- [ ] **Step 1:** Add a small helper that calculates actual window coverage, latest data timestamp, missing edge, and freshness from the requested window and raw-news bounds.
- [ ] **Step 2:** Use the helper when building the prompt; only report insufficient data when the requested window is not covered, not when the database contains a longer history.
- [ ] **Step 3:** Change history context ordering to `period_end DESC, generated_at DESC` and expose the latest trend from the matching history row.
- [ ] **Step 4:** Return metadata in the period API without changing the existing core fields.
- [ ] **Step 5:** Run the focused tests and commit `fix: make period insight metadata time-series safe`.

## Chunk 2: Evidence sampling and global timestamp correctness

### Task 3: Add failing tests for balanced samples and global 24h timestamps

**Files:**
- Modify: `tests/test_period_insights_timeseries.py`
- Test: `pipeline/period_insights.py`
- Test: `pipeline/global_narrative.py`

- [ ] **Step 1:** Add tests proving the period sample keeps recent/high-urgency items and more than one market when available.
- [ ] **Step 2:** Add a test proving 24h global-news prompt lines include absolute and relative timestamps.
- [ ] **Step 3:** Add a test proving global pre-check receives actual coverage hours.
- [ ] **Step 4:** Run the focused tests and confirm RED.

### Task 4: Implement evidence-safe sampling

**Files:**
- Modify: `pipeline/period_insights.py`
- Modify: `pipeline/global_narrative.py`

- [ ] **Step 1:** Implement bounded, deterministic bucket sampling by urgency/recency/market with de-duplication.
- [ ] **Step 2:** Use it only for prompt text; keep aggregate counts based on the complete time window.
- [ ] **Step 3:** Add timestamps to global 24h lines and pass calculated coverage hours into the pre-check.
- [ ] **Step 4:** Run focused tests and commit `fix: bind insight prompts to time-stamped evidence`.

## Chunk 3: Timeline layout and safe error states

### Task 5: Add frontend regression assertions

**Files:**
- Create or modify: `tests/test_timeline_frontend.py`
- Test: `web/timeline.html`

- [ ] **Step 1:** Add static assertions for data-status, change-summary, trend, data cutoff, and separate global narrative sections.
- [ ] **Step 2:** Add assertions that API failure checks `response.ok` and dynamic global text uses escaping.
- [ ] **Step 3:** Run the frontend tests and confirm RED.

### Task 6: Rebuild the timeline presentation

**Files:**
- Modify: `web/timeline.html`

- [ ] **Step 1:** Render the period status bar with period range, data cutoff, coverage, freshness, and cache state.
- [ ] **Step 2:** Add a compact trend/change strip before themes and sector judgments.
- [ ] **Step 3:** Keep global narrative visually separate and escape all dynamic strings; fix malformed title attributes.
- [ ] **Step 4:** Handle non-2xx responses and empty windows with explicit states.
- [ ] **Step 5:** Run frontend tests and commit `feat: reorganize timeline insight layout`.

## Chunk 4: Full verification and integration

### Task 7: Verify backend and browser behavior

**Files:**
- No additional production files unless verification exposes a regression

- [ ] **Step 1:** Run focused tests, then the full test suite and `git diff --check`.
- [ ] **Step 2:** Start/restart the local service on port 5888.
- [ ] **Step 3:** Verify `/api/insights/period` for all four periods and `/api/global_narrative` return 200 with metadata.
- [ ] **Step 4:** Use the existing browser tab to verify tab switching, visible metadata, no horizontal overflow, and no console errors.
- [ ] **Step 5:** Commit any verification-only fixes, merge the branch into `main`, rerun tests on `main`, and remove the worktree.
