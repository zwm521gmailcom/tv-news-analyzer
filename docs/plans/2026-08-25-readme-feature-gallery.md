# README 核心功能图片导览 Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 更新中英文 README 的图片导览，用 6 张精选截图清楚介绍项目主要功能，并补充资产溢价监控截图。

**Architecture:** 保留现有完整截图区，在其前增加统一的“核心功能总览”区。核心图片使用仓库内的 PNG 资产；资产溢价截图从本地 `/premium` 页面实际渲染生成，避免文档描述与页面脱节。

**Tech Stack:** Markdown、PNG、Playwright CLI、本地 Flask Web 页面。

---

### Task 1: 生成资产溢价页面截图

**Files:**
- Create: `docs/screenshots/04-premium.png`
- Reference: `web/premium.html`, `web/premium.js`

- [x] **Step 1: Open and inspect the local premium page**

Run the Playwright CLI against `http://127.0.0.1:5888/premium` and capture a fresh accessibility snapshot before selecting the visible content region.

- [x] **Step 2: Capture the main premium view**

Capture a readable viewport or targeted page region showing the 550-asset summary, category cards, country filter, and detail table. Save only the PNG under `docs/screenshots/04-premium.png`.

- [x] **Step 3: Inspect the generated image**

Use the local image viewer and confirm that the title, category controls, Chinese names, and table columns are legible. If the screenshot is too tall or clipped, capture a revised targeted view.

### Task 2: Update the English README gallery

**Files:**
- Modify: `README.md`

- [x] **Step 1: Add a six-image core feature gallery**

Add a compact section near the top using these images in order: `01-dashboard.png`, `04-premium.png`, `03-timeline.png`, `02-analytics.png`, `05-graph.png`, and `trade-dashboard.png`. Each image gets one sentence describing its main use and route.

- [x] **Step 2: Reclassify the existing screenshot section**

Rename the existing section to indicate it contains full page references, remove duplicate core images from that section, and keep system, backup, history, config, 3D graph, and trade detail screenshots available.

### Task 3: Update the Chinese README gallery

**Files:**
- Modify: `README.zh.md`

- [x] **Step 1: Mirror the six-image gallery**

Use the same six image paths and order as the English README, with concise Chinese descriptions for news board, premium monitoring, AI insights, analytics, graph, and autonomous trading.

- [x] **Step 2: Keep the detailed screenshot references aligned**

Ensure the Chinese README retains the same non-core reference screenshots and does not reference removed or nonexistent files.

### Task 4: Verify and publish the documentation update

**Files:**
- Verify: `README.md`, `README.zh.md`, `docs/screenshots/04-premium.png`

- [x] **Step 1: Validate image references and Markdown edits**

Run `rg` checks for all referenced files and `git diff --check`.

- [x] **Step 2: Review the rendered screenshot and core links**

Confirm the new premium image exists, the six core paths are identical in both README files, and `/premium` remains described as the 550-asset page.

- [ ] **Step 3: Commit and push**

Run `git add README.md README.zh.md docs/screenshots/04-premium.png docs/specs/2026-08-25-readme-feature-gallery-design.md docs/plans/2026-08-25-readme-feature-gallery.md`, commit with `docs: refresh README feature gallery`, and push `main` to `origin`.
