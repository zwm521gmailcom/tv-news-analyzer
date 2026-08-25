# AI 交易页改版 Implementation Plan

> **For agentic workers:** REQUIRED: Use `subagent-driven-development` (if subagents available) or `executing-plans` to implement this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 重排 `/trade` 页面，让运行状态、调度计划、风险和最近结果在首屏清晰可读，同时保留现有交易功能。

**Architecture:** 只改前端展示层。`trade.js` 继续调用现有 `/api/trade/status`、`/api/trade/phase_stats` 和详情 API，新增纯前端的角色状态/下次运行计算；`trade.html` 提供新的语义化区域和响应式样式；`i18n.js` 补齐文案。交易后端和数据库不变。

**Tech Stack:** Flask 静态 HTML、原生 JavaScript、共享暗色 CSS、Python unittest/静态页面检查。

---

## Chunk 1: 页面结构与样式

**Files:**
- Modify: `web/trade.html`
- Test: `tests/test_trade_ui.py`

- [ ] **Step 1: 写页面结构回归测试**
  检查页面包含状态横幅、核心指标、调度时间线、风险区和详情标签，并检查旧 API 入口仍存在。
- [ ] **Step 2: 运行测试确认失败**
  Run: `python3 -m unittest tests.test_trade_ui`
- [ ] **Step 3: 重排 HTML 和 CSS**
  将原角色卡片改成 `.schedule-list`，增加 `#systemBanner`、`#scheduleList`、`#riskSummary`，保留原 tab panel 和操作按钮 ID。
- [ ] **Step 4: 运行页面结构测试**
  Expected: PASS。
- [ ] **Step 5: Commit**
  `git add web/trade.html tests/test_trade_ui.py && git commit -m "feat: restructure AI trade dashboard"`

## Chunk 2: 状态时间线与刷新体验

**Files:**
- Modify: `web/trade.js`
- Test: `tests/test_trade_ui.py`

- [ ] **Step 1: 添加失败测试**
  检查角色状态映射、告警状态和基于 schedule 文案的下一次运行提示。
- [ ] **Step 2: 运行测试确认失败**
  Run: `python3 -m unittest tests.test_trade_ui`
- [ ] **Step 3: 实现纯前端渲染函数**
  增加 `renderSystemBanner`、`renderScheduleList`、`nextRunLabel`；状态 API 失败时显示错误横幅；总览按 30 秒刷新，详情按 tab 懒加载。
- [ ] **Step 4: 运行测试和语法检查**
  Run: `python3 -m unittest tests.test_trade_ui && node --check web/trade.js`
- [ ] **Step 5: Commit**
  `git add web/trade.js tests/test_trade_ui.py && git commit -m "feat: clarify AI schedule status"`

## Chunk 3: 双语文案与浏览器验收

**Files:**
- Modify: `web/i18n.js`
- Test: `tests/test_trade_ui.py`

- [ ] **Step 1: 补齐中文/英文文案测试**
  验证新 key 同时存在于 zh 和 en 字典。
- [ ] **Step 2: 写入新文案并接入页面**
  增加运行中、暂停、失败、未运行、下一次运行和告警相关文案。
- [ ] **Step 3: 运行全量相关测试**
  Run: `python3 -m unittest tests.test_trade_ui tests.test_trade_safety_regressions tests.test_trade`
- [ ] **Step 4: 启动/确认服务并浏览器核验**
  检查 `/trade` 返回 200、桌面端无横向溢出、窄屏下角色列表和按钮正常换行、告警状态可见。
- [ ] **Step 5: Commit**
  `git add web/i18n.js tests/test_trade_ui.py && git commit -m "feat: add AI trade dashboard copy"`

## Chunk 4: 合并与完成前验证

- [ ] **Step 1: 在改版 worktree 运行 `git diff --check` 和 `python3 -m compileall -q tests`**
- [ ] **Step 2: 快进合并到 `main`**
- [ ] **Step 3: 重启服务并验证 `/trade`、`/api/trade/phase_stats`**
- [ ] **Step 4: 记录页面改版和验证结果**
