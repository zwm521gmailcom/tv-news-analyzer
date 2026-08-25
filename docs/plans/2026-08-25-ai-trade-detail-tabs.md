# AI 交易详情标签页重排 Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将决策、持仓、历史、反思四个标签改为“摘要 + 筛选 + 紧凑主体 + 可展开详情”的统一工作台。

**Architecture:** 只改 `trade.html`、`trade.js` 和 `i18n.js` 的展示层。数据仍由现有 `/api/trade/decisions`、`positions`、`history`、`reflections`、`by_ticker`、`by_horizon` 提供；前端加载后保留数组并进行筛选与摘要计算。所有副作用操作继续调用原按钮和接口。

**Tech Stack:** Flask 静态 HTML、原生 JavaScript、CSS Grid/Flex、Python unittest 静态回归检查。

---

## Chunk 1: 先锁定四页结构

**Files:**
- Modify: `tests/test_trade_ui.py`
- Modify: `web/trade.html`

- [x] **Step 1: 写失败测试**
  增加四页摘要容器、筛选控件、列表容器、统计表容器和 `<details>` 结构检查。
- [x] **Step 2: 运行测试确认 RED**
  Run: `python3 -m unittest tests.test_trade_ui`
  Expected: 新增结构断言失败。
- [x] **Step 3: 添加统一 HTML/CSS 结构**
  为四页增加 header、metrics、filters、list/table 容器；增加 `.detail-toolbar`、`.detail-metrics`、`.data-table`、`.expandable-row` 和移动端规则；保留旧 ID 与操作按钮。
- [x] **Step 4: 运行测试确认 GREEN**
  Run: `python3 -m unittest tests.test_trade_ui`

## Chunk 2: 决策与持仓渲染

**Files:**
- Modify: `tests/test_trade_ui.py`
- Modify: `web/trade.js`

- [x] **Step 1: 写失败测试**
  检查决策/持仓加载函数保存数据、筛选函数存在、摘要渲染函数存在、详情采用 `<details>`。
- [x] **Step 2: 运行测试确认 RED**
  Run: `python3 -m unittest tests.test_trade_ui`
- [x] **Step 3: 实现最小渲染逻辑**
  新增 `setDetailOptions`、`renderDecisionSummary`、`renderDecisionTable`、`renderPositionSummary`、`renderPositionTable`；筛选变化只重绘已加载数据；新闻点击和手动平仓绑定到新行。
- [x] **Step 4: 运行测试和语法检查**
  Run: `python3 -m unittest tests.test_trade_ui && node --check web/trade.js`

## Chunk 3: 历史与反思渲染

**Files:**
- Modify: `tests/test_trade_ui.py`
- Modify: `web/trade.js`

- [x] **Step 1: 写失败测试**
  检查历史/反思摘要、筛选、统计表渲染函数和空数据兼容逻辑。
- [x] **Step 2: 运行测试确认 RED**
  Run: `python3 -m unittest tests.test_trade_ui`
- [x] **Step 3: 实现最小渲染逻辑**
  新增 `renderHistorySummary`、`renderHistoryTable`、`renderReflectionSummary`、`renderPerformanceTable`；将长总结放进 `<details>`，反思统计保留 ticker/horizon 两组 API 数据。
- [x] **Step 4: 运行测试和语法检查**
  Run: `python3 -m unittest tests.test_trade_ui && node --check web/trade.js`

## Chunk 4: 双语文案、浏览器验证与提交

**Files:**
- Modify: `web/i18n.js`
- Modify: `tests/test_trade_ui.py`

- [x] **Step 1: 增加中英文文案**
  为摘要、筛选、展开详情、空状态和统计表补齐中英文 key。
- [x] **Step 2: 运行相关全量测试**
  Run: `python3 -m unittest tests.test_trade_ui tests.test_trade_safety_regressions tests.test_trade`
- [x] **Step 3: 运行静态验证**
  Run: `node --check web/trade.js && python3 -m compileall -q core db pipeline web tests && git diff --check`
- [x] **Step 4: 重启服务并验证页面**
  检查 `/trade` 返回 200；浏览器依次点击四个标签，确认摘要、筛选、展开、新闻详情和手动平仓入口存在；检查 390px 无横向溢出。
- [x] **Step 5: 提交**
  `git add web/trade.html web/trade.js web/i18n.js tests/test_trade_ui.py docs/specs/2026-08-25-ai-trade-detail-tabs-design.md docs/plans/2026-08-25-ai-trade-detail-tabs.md && git commit -m "feat: redesign AI trade detail tabs"`
