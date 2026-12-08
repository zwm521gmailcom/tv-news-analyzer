<p align="right"><a href="README.md">🇬🇧 English</a> · <a href="README.zh.md">🇨🇳 中文</a></p>

# TradingView News Analyzer

> 一个本地优先的市场信息工作台：抓取 TradingView 双语新闻，使用 SQLite 保存原始数据，评估信息质量随时间的变化，并推演新闻背后的含义。

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Web-Flask-000000?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![SQLite](https://img.shields.io/badge/Storage-SQLite-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![数据](https://img.shields.io/badge/数据-本地优先-26D7A0)](#数据与隐私)
[![License](https://img.shields.io/badge/License-private--project-lightgrey)](#许可证)

## 项目做什么

项目围绕一条完整链路组织：

```text
TradingView 新闻
       │
       ▼
 双语抓取 → SQLite 原始归档 → Web / 终端查看
                              │
          ┌───────────────────┼───────────────────┐
          ▼                   ▼                   ▼
      信息评估                                  AI 工作流
      与时间序列
```

应用主流程对原始新闻采用追加式保存。分析和 AI 输出都是派生视图，可以在不替换原始记录的情况下单独核验。

## 页面入口

| 路由 | 用途 |
|---|---|
| `/` | 双语实时新闻看板，支持时间、语言、市场、标的、来源和搜索筛选。 |
| `/intel` | 叙事推演：因果链、影响传导与可证伪情景。 |
| `/calendar` | 重要事项时间表与情景验证点。 |
| `/analytics` | 信息评估：精确时间窗口、覆盖质量、新闻量、紧急度、市场结构、来源集中度、排行和历史基线。 |
| `/system` | 运行状态、数据库、AI 配置和定时角色状态。 |
| `/backup` | 手动数据库备份与恢复；备份不会自动删除。 |
| `/config/backfill` | 配置和回填参数查看。 |

## 核心功能图片导览

图片均来自仓库内的截图，展示主要使用路径。

<table>
<tr>
<td width="50%" valign="top">
<strong>🏠 新闻看板 · <code>/</code></strong><br>
<img src="docs/screenshots/01-dashboard.png" alt="双语新闻看板" width="100%"><br>
抓取与查看双语新闻，保留原始来源、语言、市场与标的字段。
</td>
<td width="50%" valign="top">
<strong>📊 信息评估 · <code>/analytics</code></strong><br>
<img src="docs/screenshots/02-analytics.png" alt="信息评估看板" width="100%"><br>
把当前窗口的信息质量与全历史日/周/月基线分开呈现。
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>🗂️ 话题分类 · <code>/topics</code></strong><br>
<img src="docs/screenshots/03-topics.png" alt="话题分类" width="100%"><br>
全部事件按主题归类，配一段成文简介说明每类大致在发生什么。
</td>
<td width="50%" valign="top">
<strong>🧭 叙事推演 · <code>/intel</code></strong><br>
<img src="docs/screenshots/04-intel.png" alt="叙事推演" width="100%"><br>
因果链、传导渠道与可证伪情景——每个论断都挂着真实新闻证据。
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>🗓️ 重要事项时间表 · <code>/calendar</code></strong><br>
<img src="docs/screenshots/05-calendar.png" alt="重要事项时间表" width="100%"><br>
前瞻日程：内置宏观日历 + 从新闻抽取的未来事件，双源合并。
</td>
<td width="50%" valign="top">
<strong>🖥️ 系统 · <code>/system</code></strong><br>
<img src="docs/screenshots/06-system.png" alt="系统总览" width="100%"><br>
运行时、数据库、实际在用的 AI 通道，以及每个后台循环的真实频率。
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>💾 备份 · <code>/backup</code></strong><br>
<img src="docs/screenshots/07-backup.png" alt="备份管理" width="100%"><br>
手工数据库备份与恢复。备份永不自动删除。
</td>
<td width="50%" valign="top">
<strong>⚙️ 回填配置 · <code>/config/backfill</code></strong><br>
<img src="docs/screenshots/08-config.png" alt="回填配置" width="100%"><br>
对历史数据重算可推导字段（market / sector / country / corp_activity）。
</td>
</tr>
</table>

其他页面截图：


## 信息评估逻辑

`/analytics` 先回答“这个时间窗口的信息是否完整、集中、可比较”，再进入市场解释，避免把图表直接当成结论。

- 支持 3h、6h、24h、48h、7d；当前窗口的卡片和图表都使用同一个精确的 `[开始, 结束)` 区间。
- 显示数据截止时间、有效覆盖小时数、有效覆盖小时均值、高紧急度占比、占比最高分类和首要来源集中度。
- 新闻量和市场×小时图按 `Asia/Shanghai` 聚合；跨日时保留日期并按真实时间排序。
- 提供市场结构、紧急度、语言×市场、来源排行和关联标的排行。
- 当前窗口可与上一等长窗口对比。
- 每日、每周、每月图表明确标为全历史基线，不会被上方小时筛选静默改成局部数据。
- 无法归类的记录明确显示为“未分类”，不会把数据缺口误报成真实市场。

## 模块状态

v1.3 移除了四个模块：

- **AI 自主模拟交易**（Advisor/Executor/Closer/Summarizer/Reflector、`/trade` 页面
  以及全部 `/api/trade/*` 接口）。四张表（`trade_decisions`、`trade_positions`、
  `trade_history`、`strategy_adjustments`）连同历史数据保留。
- **关系图与事件标注**（`/graph`、`/graph3d`、`/api/event_graph`、`/api/geo_news`、
  `/api/hourly_events`、`/api/timeline_narrative`、`/api/premium/events/*`，
  以及 `event_pipeline` / `news_event_tagger` 两个写入链）。相关表
  （`geo_events`、`event_summaries`、`event_relations`、`news_event_tags`、
  `region_narratives`、`hour_causal_narratives`）连同数据保留；
  `global_narrative` 仍会读取其中后两张。

前两次移除都没有新增 `DROP TABLE` 或 `DELETE`。

- **资产溢价**（`/premium` 页面、全部 `/api/premium/*` 接口、资产注册表、
  03:30 快照任务）。与前两个模块不同，它的 `asset_premium` 表**已执行
  `DROP TABLE`**（8,331 行历史快照销毁）；删除前已生成整库备份和 SQL dump，
  位于 `backups/premium_removed_*`。
- **旧 AI 洞察**（`/timeline`、`/history`、两套旧洞察引擎、全部 `/api/insights/*` 与
  `/api/global_narrative*` 接口，以及整条 Codex 日频链路，含 `schemas/` 与
  `ai_job_runs`）。六张表**已 DROP**；完整备份在 `backups/insights_removed_*`。
  v1.4 已由下方情报板块取代。

## 情报板块（v1.4）

两个互补栏目取代了被移除的旧洞察模块：

| 栏目 | 回答的问题 |
|---|---|
| `/intel` | 这件事意味着什么、接下来会怎样？ |
| `/calendar` | 什么时候会发生、哪天揭晓分歧？ |

**三层架构。** 确定性代码层先把新闻聚成事件、可解释地打分、筛出约 40 条证据——
实测近 48h 有约 900 条新闻、正文合计约 35 万 token，远超单次调用容量。之后才由
`deepseek-v4.1-flash-1017` 推理，产出的 JSON 经校验后单事务入库。

**每个论断都可核对。** 每条因果环节引用真实新闻 id；每个情景同时给出触发条件与
反证信号，并带验证日期。无法对应到原始任务包、或给出不可观测条件的结果一律拒收。

**日历双源合并**：维护的宏观日历（FOMC、CPI、非农、各国央行）+ 从新闻抽取的事件
（期权到期、系统升级、听证会）。推导日期标「约」，久未复核的日程标「待核实」。

```bash
export HTTP_PROXY=http://127.0.0.1:7897 HTTPS_PROXY=http://127.0.0.1:7897
venv/bin/python3 scripts/run_intel_cycle.py run     # prepare → reason → commit
venv/bin/python3 scripts/run_intel_cycle.py sweep   # 标记过期情景
```

自动更新是**可选的**：设置 `INTEL_AUTO_RUN=true` 后每天 04:10（Asia/Shanghai）
推演一次。默认关闭，因为一次 run 约消耗 5.8 万 token。推理失败绝不影响新闻采集，
当天已尝试过则不重试。运行状态见 `/system` 页面。

推理 key 在调用时从 `~/.dsh/.credentials.yaml` 读取，**不存入本仓库**。

**话题分类（v1.4）。** 每轮只有 40 个事件进入叙事推演——通常一天有约 1,450 个事件，
推演只看到其中 3%。分类层补上这个缺口：确定性规则零成本覆盖约 70%，
RAG 层对近似事件复用历史标签，其余交由 LLM 分类并提炼一句话要点，覆盖率可达 99.9%。
分类结果形成的「事件全景」会回注到推演 prompt，让推演看到全天格局而不只是最响的标题。


## 快速开始

### 1. 初始化和安装

```bash
git clone https://github.com/zwm521gmailcom/tv-news-analyzer.git
cd tv-news-analyzer

bash scripts/init.sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 2. 配置

```bash
cp .env.example .env
```

至少检查 `TV_FETCH_LANGS`。国内网络必须设置 `HTTP_PROXY`（否则 TradingView 不可达）。`MINIMAX_*` 现在只作为 `/system` 展示的 provider 配置保留，当前不产生任何 AI 输出。登录态是可选的：

- `data/cookies.txt` 不存在或为空时使用匿名模式。
- 需要登录态时，将浏览器 Cookie 粘贴到 `data/cookies.txt`。
- 不要提交 `.env`、`data/cookies.*`、数据库或日志。

### 3. 启动服务

```bash
bash tvnews.sh start
bash tvnews.sh status
open http://localhost:5888/
```

Web 默认端口是 `5888`。在 macOS 上，`tvnews.sh` 会先尝试持久化 `launchd`，确认进程真的启动后才算成功；如果 launchd 无法拉起，会自动降级为脱离终端的 `screen` 会话。不要只看启动提示，使用 `status` 检查真实状态。

```bash
bash tvnews.sh restart
bash tvnews.sh stop
```

## 配置参考

| 变量 | 作用 | 默认值 |
|---|---|---|
| `TV_FETCH_LANGS` | 并发抓取的语言 | `en,zh-Hans` |
| `HTTP_PROXY` | 可选 HTTP/HTTPS 代理 | 空 |
| `FETCH_STORY_BODY` | 后台抓取新闻正文 | `false` |
| `ENABLE_PRICE_TRACKER` | 启用可选 TradingView WebSocket 行情 | `false` |
| `MAX_POSITION_USD` | 最大模拟单笔持仓 | `100` |
| `MAX_TICKER_USD` | 单 ticker 最大未平仓名义金额 | `500` |
| `MAX_DAILY_LOSS` | 每日已实现亏损熔断 | `-300` |
| `MAX_POSITIONS` | 持仓数量，`0` 表示不限 | `0` |

## 常用命令和 API

```bash
# 终端查询最近新闻
python run.py --query --hours 24 --limit 30
python run.py --query --lang zh-Hans --market crypto --limit 30
python run.py --query --symbol BTCUSDT --limit 10

# 执行一次采集
python run.py --once

# 回填可选字段和正文
python scripts/backfill_raw_fields.py --dry-run
python scripts/backfill_story_body.py --limit 500 --delay 1

```

常用只读接口：

| 接口 | 数据 |
|---|---|
| `/api/news` | 筛选后的新闻记录。 |
| `/api/stats` | 当前语言、市场、板块和国家统计。 |
| `/api/analytics?hours=24` | 当前信息质量窗口和时间序列。 |
| `/api/analytics/period?type=day` | 全历史周期基线。 |
| `/api/runtime` | 匿名/Cookie 运行状态。 |

## 数据与隐私

所有运行时数据保存在本地，并被排除在公开仓库之外：

| 路径 | 内容 | Git 状态 |
|---|---|---|
| `data/tv_news.db` | 原始新闻和本地派生表 | ignored |
| `data/cookies.txt`、`data/cookies.json` | 可选 TradingView 凭证 | ignored |
| `backups/` | 手动数据库备份 | ignored |
| `logs/` | 服务和抓取日志 | ignored |
| `.env` | 本地代理和 API 配置 | ignored |

`scripts/init.sh` 是幂等的：只创建缺失目录/表并执行追加式迁移，不删除原始新闻和旧备份。公开发布包只应包含源码、文档和截图，不应包含本地数据库、Cookie、密钥或日志。

## 项目结构

```text
tv-news-analyzer/
├── run.py                         # 终端采集和查询入口
├── tvnews.sh                      # start / stop / status / restart
├── config/settings.py             # 环境变量配置
├── core/                          # 抓取、价格、资产注册表、风险控制
├── db/                            # SQLite schema、models、repository
├── pipeline/                      # 采集、编排、调度（仅新闻轮询）
├── display/console.py             # 终端展示
├── web/                           # Flask 服务、页面、共享 UI、分析页
├── scripts/                       # 初始化、回填、快照、同步、启动辅助
├── tests/                         # 单元测试和页面契约测试
└── docs/                          # 设计、计划和截图
```

## 开发检查

```bash
python -m unittest discover -s tests -v
python -m py_compile web/server.py
node --check web/analytics.js
git diff --check
```

本项目用于本地研究和监控。新闻覆盖与数据供应商可用性都可能不完整。任何内容都不构成投资建议。

## 许可证

本仓库作为私有研究项目维护。若要公开再分发，请先确认上游数据供应商条款，并为项目补充明确的开源许可证。
