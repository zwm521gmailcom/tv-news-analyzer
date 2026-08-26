<p align="right"><a href="README.md">🇬🇧 English</a> · <a href="README.zh.md">🇨🇳 中文</a></p>

# TradingView News Analyzer

> 一个本地优先的市场信息工作台：抓取 TradingView 双语新闻，使用 SQLite 保存原始数据，评估信息质量与时间变化，比较资产相对历史基线的溢价，探索事件关系，并观察相互隔离的 AI 洞察与模拟交易流程。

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
      信息评估              资产溢价              AI 工作流
      与时间序列            与历史基线            洞察 + 模拟交易
```

应用主流程对原始新闻采用追加式保存。分析和 AI 输出都是派生视图，可以在不替换原始记录的情况下单独核验。

## 页面入口

| 路由 | 用途 |
|---|---|
| `/` | 双语实时新闻看板，支持时间、语言、市场、标的、来源和搜索筛选。 |
| `/analytics` | 信息评估：精确时间窗口、覆盖质量、新闻量、紧急度、市场结构、来源集中度、排行和历史基线。 |
| `/premium` | 最多 550 个注册资产、16 类资产的相对溢价监控，支持国家/地区和核心资产筛选。 |
| `/timeline` | AI 周期洞察与独立的全局叙事时间线。 |
| `/graph` | 新闻、事件、市场、来源和标的的二维关系图。 |
| `/graph3d` | 关系网络的三维探索。 |
| `/trade` | AI 自主模拟交易的决策、持仓、历史和反思观察面板。 |
| `/system` | 运行状态、数据库、AI 配置和定时角色状态。 |
| `/backup` | 手动数据库备份与恢复；备份不会自动删除。 |
| `/config/backfill` | 配置和回填参数查看。 |
| `/history` | AI 周期洞察历史和连续性对比。 |

## 核心功能图片导览

图片均来自仓库内的截图，展示主要使用路径。

<table>
<tr>
<td width="50%" valign="top">
<strong>🏠 新闻看板 · <code>/</code></strong><br>
<img src="docs/screenshots/01-dashboard.png" alt="双语新闻看板" width="100%"><br>
采集并查看双语新闻，同时保留来源、语言、市场和标的原始字段。
</td>
<td width="50%" valign="top">
<strong>📈 资产溢价 · <code>/premium</code></strong><br>
<img src="docs/screenshots/04-premium.png" alt="资产溢价监控" width="100%"><br>
将当前价格与 200D、300D、365D、400D、500D 历史基线进行比较。
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>🕒 AI 洞察 · <code>/timeline</code></strong><br>
<img src="docs/screenshots/03-timeline.png" alt="AI 洞察时间线" width="100%"><br>
基于有时间锚点的证据查看周期连续性和跨区域全局叙事。
</td>
<td width="50%" valign="top">
<strong>📊 信息评估 · <code>/analytics</code></strong><br>
<img src="docs/screenshots/02-analytics.png" alt="信息评估分析台" width="100%"><br>
将当前窗口的信息质量与全历史日、周、月基线分开查看。
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>🕸️ 关系图谱 · <code>/graph</code></strong><br>
<img src="docs/screenshots/05-graph.png" alt="关系图谱" width="100%"><br>
探索事件、来源、市场和标的之间的关系。
</td>
<td width="50%" valign="top">
<strong>🤖 AI 模拟交易 · <code>/trade</code></strong><br>
<img src="docs/screenshots/trade-dashboard.png" alt="AI 模拟交易面板" width="100%"><br>
观察 Advisor、Executor、Closer、Summarizer、Reflector 五角色闭环。
</td>
</tr>
</table>

其他页面截图：

- [3D 图谱](docs/screenshots/06-graph3d.png)
- [系统总览](docs/screenshots/07-system.png)
- [备份管理](docs/screenshots/08-backup.png)
- [AI 洞察历史](docs/screenshots/09-history.png)
- [配置和回填](docs/screenshots/10-config.png)
- AI 交易[决策](docs/screenshots/trade-decisions.png)、[持仓](docs/screenshots/trade-positions.png)、[历史](docs/screenshots/trade-history.png)、[反思](docs/screenshots/trade-reflection.png)

## 信息评估逻辑

`/analytics` 先回答“这个时间窗口的信息是否完整、集中、可比较”，再进入市场解释，避免把图表直接当成结论。

- 支持 3h、6h、24h、48h、7d；当前窗口的卡片和图表都使用同一个精确的 `[开始, 结束)` 区间。
- 显示数据截止时间、有效覆盖小时数、有效覆盖小时均值、高紧急度占比、占比最高分类和首要来源集中度。
- 新闻量和市场×小时图按 `Asia/Shanghai` 聚合；跨日时保留日期并按真实时间排序。
- 提供市场结构、紧急度、语言×市场、来源排行和关联标的排行。
- 当前窗口可与上一等长窗口对比。
- 每日、每周、每月图表明确标为全历史基线，不会被上方小时筛选静默改成局部数据。
- 无法归类的记录明确显示为“未分类”，不会把数据缺口误报成真实市场。

## 资产溢价监控

`/premium` 维护一个按类别组织的资产注册表，目标规模最多 550 个唯一资产。数据源缺少可用历史价格时，实时有效数量可能低于目标规模。

当前类别包括：

`股票指数` · `宽基股票 ETF` · `行业股票 ETF` · `国家/区域 ETF` · `主权债券与利率` · `公司债与信用` · `REIT / 房地产` · `农产品商品` · `综合商品` · `贵金属` · `能源` · `工业金属` · `外汇` · `加密现货` · `加密 ETF / ETP` · `波动率与另类`

页面提供：

- 只针对当前监控注册表的国家/地区暴露筛选，包括中国资产筛选。
- `全部资产` 与 `核心资产` 两种视图。
- 清晰中文名称与原始 ticker 同时展示，便于理解和核验。
- 当前价格与 200D、300D、365D、400D、500D 五个历史基线。
- 类别卡片、数据质量和明细表随筛选条件联动。

页面中的溢价是相对历史基线的偏离，不是对内在价值的判断：

```text
溢价率 =（当前价格 - 历史基线）/ 历史基线 × 100%
```

价格获取会根据标的使用 yfinance、Binance、Stooq、CoinGecko、Frankfurter、Google Finance、FRED 等回退源。取不到价格时保持缺失，不会编造数据。

## 两套相互隔离的 AI 系统

周期洞察和全局叙事在 prompt、历史、输出字段和 API 层面完全分开，避免上下文互相污染。

| 系统 | 数据窗口 | 调度 | 主要输出 |
|---|---|---|---|
| AI 周期洞察 | 1d / 3d / 7d / 30d | 每天约 04:00 | 摘要、主题、板块观点，以及 new/continued/resolved 状态。 |
| AI 全局叙事 | 滚动 24h、跨区域 | 每 6h | 跨市场观点和事件关系。 |

两套系统都遵守以下数据规则，但不共享历史上下文：

- 每条送入 AI 的新闻都带绝对时间和相对年龄。
- 数字引用锚定到对应新闻时间；同一标的出现冲突时优先最新观察。
- 按各自规则注入历史上下文。
- 生成失败会显式返回失败，不会静默伪造洞察。

## AI 自主模拟交易

交易流程是观察用的 paper trading，不连接券商，也不会下真实订单。

```text
04:00 周期洞察 → 04:01 Advisor → Executor
                                      │
                         每 6h        ▼
                                  Closer → Summarizer
                                      ▲
                         每日 23:00   │
                                  Reflector
```

| 角色 | 职责 |
|---|---|
| Advisor | 根据当前洞察上下文生成逐标的建议。 |
| Executor | 执行风险检查，并用日线价格模拟成交。 |
| Closer | 每 6h 检查持仓，执行硬性平仓条件。 |
| Summarizer | 记录 what worked、what did not 和可复用标签。 |
| Reflector | 回看近期交易历史，为下一轮生成策略调整。 |

默认硬风险限额：

| 限额 | 默认值 |
|---|---:|
| 单笔持仓名义金额 | `$100` |
| 单 ticker 未平仓名义金额 | `$500` |
| 每日已实现亏损熔断 | `-$300` |
| 持仓数量上限 | 不限（`MAX_POSITIONS=0`） |

需要停止 AI 工作流时，可从交易页面或 API 使用紧急暂停。用户是观察者和紧急操作员，系统不会把开仓/平仓确认交给用户逐笔批准。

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

至少检查 `TV_FETCH_LANGS`。需要 AI 生成时设置 `MINIMAX_API_KEY`；只有网络需要代理时才设置 `HTTP_PROXY`。登录态是可选的：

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
| `MINIMAX_API_KEY` | 启用 MiniMax 洞察和交易推理 | 空 |
| `MINIMAX_MODEL` | AI 模型名称 | `MiniMax-M3` |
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

# 检查缺失的资产溢价快照
python -m scripts.backfill_missing_premium --dry-run
```

常用只读接口：

| 接口 | 数据 |
|---|---|
| `/api/news` | 筛选后的新闻记录。 |
| `/api/stats` | 当前语言、市场、板块和国家统计。 |
| `/api/analytics?hours=24` | 当前信息质量窗口和时间序列。 |
| `/api/analytics/period?type=day` | 全历史周期基线。 |
| `/api/runtime` | 匿名/Cookie 运行状态。 |
| `/api/insights/*` | 周期洞察读取和生成。 |
| `/api/global_narrative*` | 全局叙事读取和生成。 |
| `/api/premium/*` | 资产注册表、快照、类别和国家视图。 |
| `/api/trade/*` | 模拟交易状态、决策、持仓、历史、反思、暂停和恢复。 |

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
├── pipeline/                      # 采集、洞察、调度、模拟交易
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

本项目用于本地研究和监控。新闻覆盖、数据供应商可用性、历史基线和 AI 输出质量都可能不完整。资产溢价百分比和模拟交易结果都不是投资建议。

## 许可证

本仓库作为私有研究项目维护。若要公开再分发，请先确认上游数据供应商条款，并为项目补充明确的开源许可证。
