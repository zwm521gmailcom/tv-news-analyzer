<!-- 语言切换 -->
<p align="right"><a href="README.md">🇬🇧 English</a> · <a href="README.zh.md">🇨🇳 中文</a></p>

# TradingView News Monitor

> 实时抓取 TradingView 双语新闻，SQLite 落库，终端彩色展示 + Web 看板 + 数据分析页 + 事件关系图 + 3D 图谱 + **550 个标的资产溢价监控** + **AI 双体系洞察（周期 + 全局叙事）**。

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Status](https://img.shields.io/badge/status-active-brightgreen)
![DB](https://img.shields.io/badge/SQLite-local-003B57)
![Data](https://img.shields.io/badge/data-local--only-blue)
![AI](https://img.shields.io/badge/AI-MiniMax--M3-cc785c)
![Version](https://img.shields.io/badge/version-v1.2.4-blue)

---

## 🔎 核心功能图片导览

下面 6 个页面展示项目的主要使用路径：采集新闻、比较资产估值、生成 AI 洞察、分析数据分布、探索关系网络和观察自主交易。

<table>
<tr>
<td width="50%" valign="top">
<strong>🏠 新闻看板 · <code>/</code></strong><br>
<img src="docs/screenshots/01-dashboard.png" alt="新闻看板" width="100%"><br>
实时双语新闻流，支持市场、语言、搜索和时间筛选。
</td>
<td width="50%" valign="top">
<strong>📈 资产溢价 · <code>/premium</code></strong><br>
<img src="docs/screenshots/04-premium.png" alt="资产溢价类别" width="100%"><br>
覆盖 16 类、550 个监控标的，支持国家筛选和 200/300/365/400/500 天窗口。
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>🕒 AI 洞察 · <code>/timeline</code></strong><br>
<img src="docs/screenshots/03-timeline.png" alt="AI 市场洞察" width="100%"><br>
周期洞察和全局叙事串联主题、板块、事件与时间范围。
</td>
<td width="50%" valign="top">
<strong>📊 数据分析 · <code>/analytics</code></strong><br>
<img src="docs/screenshots/02-analytics.png" alt="数据分析看板" width="100%"><br>
查看新闻数量、来源、市场、地区和时间分布。
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>🕸️ 关系图谱 · <code>/graph</code></strong><br>
<img src="docs/screenshots/05-graph.png" alt="关系图谱" width="100%"><br>
追踪事件、市场、来源和标的之间的关联。
</td>
<td width="50%" valign="top">
<strong>🤖 AI 自主交易 · <code>/trade</code></strong><br>
<img src="docs/screenshots/trade-dashboard.png" alt="AI 自主交易看板" width="100%"><br>
观察 5 角色 paper trading 闭环、风险限额、持仓、决策和复盘。
</td>
</tr>
</table>

## 📸 完整页面截图

### 🗺️ ~~全球事件地图~~（v1.1.1 移除）

### 🌀 3D 图谱（1404 节点 / 723 边）

![3D Graph](docs/screenshots/06-graph3d.png)

### 🛠️ 系统总览（含 AI 管理 + 多周期洞察状态）

![System](docs/screenshots/07-system.png)

### 💾 数据备份 & 恢复（手动管理）

![Backup](docs/screenshots/08-backup.png)

### 📜 AI 洞察历史（4 周期筛选 + 连续性对比）

![History](docs/screenshots/09-history.png)

### ⚙️ 回填参数 + AI 洞察配置

![Config](docs/screenshots/10-config.png)

### 🤖 AI 自主交易明细页面

![Trade Decisions](docs/screenshots/trade-decisions.png)

![Trade Positions](docs/screenshots/trade-positions.png)

![Trade History](docs/screenshots/trade-history.png)

![Trade Reflection](docs/screenshots/trade-reflection.png)

---

## ✨ 功能特点

### 数据采集

| 模块 | 说明 |
|------|------|
| 🌍 **双语并发抓取** | 同时抓取英文（`en`）和中文（`zh-Hans`），每轮最多 600 条，支持匿名运行 |
| 🔄 **增量轮询** | 记录上次最新时间戳，只返回新条目，nonce 参数绕过 CDN 缓存 |
| 📰 **正文抓取** | 详情接口获取完整正文（AST → 纯文本），后台异步，不阻塞显示 |
| 🧠 **市场自动推断** | 三级推断（交易所前缀 → 提供商名称 → 标题关键词），覆盖 crypto/stock/forex/futures/index/economic |
| 💾 **本地优先** | SQLite 存储，无云端依赖；数据完全在你自己的机器上 |
| 🔐 **登录态可选** | `data/cookies.txt` 有内容时启用 Cookie 模式；空白时自动匿名降级 |

### Web 看板（11 个页面，统一暗色 Kraken 风格）

| 页面 | 功能 |
|------|------|
| 🏠 `/` | 新闻看板（实时过滤 + 全文弹窗） |
| 📊 `/analytics` | 麦肯锡风格数据分析（时间分布/来源/市场占比） |
| 🕒 `/timeline` | **AI 洞察页**（4 周期 tab + 全局叙事 + 跨事件关联网络） |
| 🕸️ `/graph` | 关系图谱（事件/市场/标的） |
| 🌀 `/graph3d` | 3D 图谱（1404 节点 / 723 边） |
| 🤖 `/trade` | **AI 自主交易**（5 角色闭环，v1.2.0+） |
| 🛠️ `/system` | 系统总览 + **AI 配置 + 多周期洞察状态** |
| 💾 `/backup` | 数据备份 & 恢复（手动管理，**永不自动删除**） |
| ⚙️ `/config/backfill` | 回填参数 + **AI 洞察配置（只读）** |
| 📜 `/history` | **AI 洞察历史时间线**（4 周期筛选 + 连续性对比） |
| 📈 `/premium` | 资产溢价监控（550 个标的、国家筛选、200/300/365/400/500 天窗口） |

### 📈 资产溢价监控（v1.2.3）

`/premium` 维护 550 个当前监控标的，覆盖股票指数/ETF、中国与国家/区域 ETF、主权债券、信用债、REIT、商品、贵金属、能源、工业金属、外汇、加密现货、加密 ETP 与波动率等 16 个类别。

- 对比当前价格与 200/300/365/400/500 天窗口均值。
- 国家筛选只作用于当前监控资产；目前中国筛选为 58 个，并联动统计卡片、热图和明细表。
- 明细表显示中文名称、Ticker、当前价、五个历史基线、有效溢价率和数据质量，并支持全部资产/核心资产视图。
- 回填支持 yfinance、AKShare、Binance、Yahoo Chart 与 FRED 回退源；不虚构价格。已退市或无法取得长期历史的标的替换为同类别有效标的，旧历史行保留用于审计。

### 🧠 AI 洞察双体系（v1.1.0 新增）

项目维护**两套完全隔离**的 AI 体系，避免相互干扰：

| 体系 | 数据源 | 刷新频率 | 输出 |
|---|---|---|---|
| **AI 周期洞察** | 1d / 3d / 7d / 30d 范围 | 每天 04:00（4 个 period 一次跑） | summary + 5-10 themes + 3-6 多空板块（带 status: new/continued/resolved） |
| **AI 全局叙事** | 过去 24h 跨区域关联 | 每 6h 一次 | 5 个 viewpoint + 5 条 insight（24h summary + 6h detail） |

**两套体系的核心硬规则**：
- ⏰ **时间戳注入**：每条新闻进 AI 都有 `[MM-DD HH:MM · X小时前]` 标记，AI 引用数字时锚定到具体新闻时间
- 📚 **历史 context**：生成时拉前 N 个同周期历史（period: daily=3, 3day/weekly/monthly=2；global: 3 个），AI 显式标注"延续/反转/已解决"
- 🛡️ **完全隔离**：周期洞察和全局叙事**各自独立的 prompt + 独立的历史表 + 独立的 API**，互不干扰
- 💾 **历史可查**：所有生成 append 到 history 表，永久保留，可在 `/history` 页面追溯

**示例输出（v3 实际生成）**：
> 📌 美财政部干预债市，美元创三月新低，黄金退守4500
> summary: 延续上次"美债买盘回升缓解恐慌"叙事，但最新6h出现反转：[08-20 12:14]美元跌至三个月新低...[08-20 12:05]黄金回吐两个多月新高涨幅...Reuters评论'Bonds bounce on US buybacks, but relief may be brief'暗示干预效果存疑

### 🤖 AI 自主交易代理（v1.2.0 新增）

**完全自主**的 paper trading 代理，5 角色闭环。用户角色：观察者 + 紧急暂停。

```
04:01 每日 cycle              每 6h review                  23:00 每日
┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌──────────────┐
│  Advisor     │→│  Executor    │ │  Closer      │→│  Summarizer  │ │  Reflector   │
│ 4 period     │ │ risk_guard + │ │ AI 评估 +   │ │ AI 总结      │ │ 30 天        │
│ insights →   │ │ yfinance     │ │ 硬条件强平  │ │ what_worked/ │ │ self-eval +  │
│ decisions    │ │ 自动成交     │ │             │ │ what_didnt   │ │ adjustments  │
└──────────────┘ └──────────────┘ └──────────────┘ └──────────────┘ └──────┬───────┘
                                                                            │
                                          次日 Advisor 读最新 ◀────────────┘
```

| 角色 | 触发时机 | 模块 | 写表 |
|---|---|---|---|
| **Advisor** | 每天 04:01 | `pipeline/trade_advisor.py` | `trade_decisions` (status=pending) |
| **Executor** | 紧接 Advisor | `pipeline/trade_executor.py` | `trade_positions` + UPDATE decision (status=executed) |
| **Closer** | 每 6h（跟 global_narrative 同步） | `pipeline/trade_closer.py` | `trade_history` + UPDATE position (status=closed) |
| **Summarizer** | 紧接 Closer | `pipeline/trade_summarizer.py` | 回填 `trade_history.summary/what_worked/what_didnt/tags` |
| **Reflector** | 每天 23:00 | `pipeline/trade_reflector.py` | `strategy_adjustments`（次日 Advisor 读） |

**4 个硬风险限额**（`config/settings.py`）：

| 限额 | 默认 | 行为 |
|---|---|---|
| `MAX_POSITION_USD` | $100 | 单笔最大 USD |
| `MAX_TICKER_USD` | $500 | 单 ticker 累计 USD |
| `MAX_DAILY_LOSS` | -$300 | 今日 P&L ≤ 此值 → 当日熔断 |

> v1.2.1：移除 `MAX_POSITIONS` 限额（用户要求"上限不限"）。`MAX_POSITIONS=0` 仍保留为 sentinel；前端显示"∞ / 无限制"。

**紧急暂停**：`POST /api/trade/pause` 设 `system_state.ai_paused='1'`，5 角色立即拒绝运行。`POST /api/trade/resume` 恢复。

**AI 自我学习闭环**：Reflector 23:00 跑过去 30 天 `trade_history.summary`（算胜率/最佳 tag/最差 tag）→ 写 `strategy_adjustments`（avoid_tag / prefer_tag / increase_size 等）→ 次日 Advisor 读最新 → 注入 prompt → 逐渐避免重复 what_didnt 模式。

**Ticker 映射**：AI 偶尔返回 TradingView 风格 ticker（SPX/US10Y/BTCUSD），`core/ticker_mapping.py` 提供 14 个静态 TV→yfinance 映射，Executor 内有自动 fallback。

**用户角色**：观察者（看所有决策 / 持仓 / 历史 / 反思）+ 紧急暂停。无"确认开仓"流程。

### 🛡️ 数据保护

- `db/database.py:init_db()` 严格幂等（`CREATE TABLE IF NOT EXISTS` + 列存在性检查）
- 全代码 grep `DELETE FROM raw_news` = **0 命中**
- 备份策略：所有备份**永不自动删除**，由你在 `/backup` 页面手动管理
- `.env` 中的 `MINIMAX_API_KEY` **绝不上传**（API 响应也只回传 mask 后的 `sk-c…uqkM`）

---

## 🚀 快速开始

### 一键初始化（推荐）

```bash
git clone https://github.com/zwm521gmailcom/tv-news-analyzer.git
cd tv-news-analyzer

# 一键幂等初始化：建目录 + 建表 + 迁移 + 占位文件
bash scripts/init.sh

# 安装依赖
pip install -r requirements.txt

# 启动 News + Web
bash tvnews.sh start

# 打开浏览器
open http://localhost:5888/
```

在 macOS 上，启动脚本会先尝试使用持久化的 `launchd` 服务，并验证两个进程是否真的运行。如果系统拒绝 launchd 拉起任务，会自动切换到脱离终端的 `screen` 会话，确保 Web 服务不会在启动命令结束后消失。使用 `bash tvnews.sh status` 可查看真实服务状态。

> `scripts/init.sh` 是**幂等**的——重复运行不会删任何数据。已存在的 DB / 表 / 行全部保留。详见 `bash scripts/init.sh --help`。

### 手动步骤

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 复制配置
cp .env.example .env
# 编辑 .env（最少配置 TV_FETCH_LANGS 和 HTTP_PROXY）

# 3. 启动
chmod +x tvnews.sh
./tvnews.sh start

# 状态 / 停止 / 重启
./tvnews.sh status
./tvnews.sh stop
./tvnews.sh restart

# 检查并回填缺失的资产溢价数据
python3 -m scripts.backfill_missing_premium --dry-run
python3 -m scripts.backfill_missing_premium
```

启动后浏览器打开：

| 路由 | 页面 |
|------|------|
| http://localhost:5888/ | 新闻看板（暗色风格 + 全文弹窗） |
| http://localhost:5888/analytics | 数据分析页（麦肯锡风格） |
| http://localhost:5888/timeline | **AI 洞察**（4 周期 tab + 全局叙事 + 跨事件网络） |
| http://localhost:5888/graph | 关系图谱 |
| http://localhost:5888/graph3d | 3D 图谱 |
| http://localhost:5888/system | 系统总览 + AI 配置 + 多周期状态 |
| http://localhost:5888/backup | 数据备份 & 恢复（手动管理） |
| http://localhost:5888/config/backfill | 回填参数 + AI 洞察配置 |
| http://localhost:5888/history | **AI 洞察历史时间线** |
| http://localhost:5888/premium | 资产溢价监控（550 个标的、国家筛选、200/300/365/400/500 天窗口） |

### 历史数据回填（首次运行后）

```bash
# 正文回填（首次启动后跑，对历史数据补抓全文）
python3 scripts/backfill_story_body.py --limit 2700 --delay 0.3

# 字段回填（从 raw_json 推 market / sector / country）
python3 scripts/backfill_raw_fields.py --dry-run   # 预演
python3 scripts/backfill_raw_fields.py --overwrite # 正式写回
```

### 终端查询

```bash
# 最近 24 小时新闻
python3 run.py --query

# 按语言 + 市场过滤
python3 run.py --query --lang zh-Hans --market crypto --limit 30

# 按交易对搜索
python3 run.py --query --symbol BTCUSDT --limit 10

# 单次抓取（测试用）
python3 run.py --once
```

---

## 📁 目录结构

```
tv-news-analyzer/
├── run.py                      # 终端入口（轮询 + 查询）
├── tvnews.sh                   # 一键启动脚本（start/stop/status/restart）
├── scripts/
│   └── init.sh                 # 幂等初始化（建目录 + 建表 + 迁移）
├── DESIGN.md                   # 设计系统规范
├── .env.example                # 配置模板（不含敏感信息）
├── requirements.txt
│
├── config/settings.py          # 全部常量（从 .env 加载）
├── core/                       # fetcher / cookie_manager / rate_limiter / ws_fetcher / minimax_client
├── db/                         # models / database（init_db 幂等迁移） / repository
├── pipeline/                   # orchestrator / scheduler / global_narrative / period_insights
├── display/console.py          # rich 终端输出
├── web/                        # Flask API + 9 个页面（index/analytics/timeline/graph/graph3d/system/backup/config_backfill/history）
│
└── scripts/
    ├── init.sh                 # 幂等初始化
    ├── backfill_story_body.py  # 正文回填
    ├── backfill_raw_fields.py  # 字段回填
    ├── sync_to_obsidian.py     # 同步到 Obsidian
    └── sync_raw_to_obsidian.py
```

---

## 🛡️ 数据保护

**重要：你的数据不会被本项目破坏，也不会被推到 GitHub。**

| 路径 | 是否进 git | 说明 |
|------|----------|------|
| `data/tv_news.db` | ❌ | SQLite 数据库（你抓取的所有新闻） |
| `data/cookies.txt` | ❌ | TradingView 登录凭证 |
| `data/cookies.json` | ❌ | Cookie 缓存（自动生成） |
| `backups/*.db.gz` | ❌ | 手动备份的数据库压缩包 |
| `logs/*.log` | ❌ | 运行日志 |
| `.env` | ❌ | 本地配置（含代理、API key） |
| `.env.example` | ✅ | 模板（无敏感信息） |
| `data/.gitkeep` 等 | ✅ | 占位文件（让空目录可被 git 跟踪） |

完整规则见 [`.gitignore`](.gitignore)。

**程序不删除你的数据**：
- `db/database.py:init_db()` 严格幂等（`CREATE TABLE IF NOT EXISTS` + 列存在性检查）
- 全代码 grep `DELETE FROM raw_news` = **0 命中**
- 备份策略：所有备份**永不自动删除**（保留策略已禁用），由你在 `/backup` 页面手动管理

---

## 🔐 隐私与安全

**你的凭证不会被本项目推到 GitHub。**

`.gitignore` 严格排除以下敏感文件：

| 文件 | 风险 | 已排除 |
|------|------|------|
| `.env` | 你的 `MINIMAX_API_KEY` + TradingView cookies + 代理 | ✅ |
| `data/cookies.txt` | TradingView 登录凭证（sessionid / device_t / sp 等） | ✅ |
| `data/cookies.json` | Cookie 缓存（自动生成） | ✅ |
| `data/*.db` | SQLite 数据库（含你抓取的所有新闻） | ✅ |
| `backups/*.db.gz` | 手动备份的数据库压缩包 | ✅ |
| `logs/*.log` | 运行日志（可能含 URL / cookie） | ✅ |

**代码审计结果**（最近一次 commit `42cdeee`）：
- ✅ 真实 `MINIMAX_API_KEY`（`sk-cp-8sE86de...`）在所有 git 历史 = **0 命中**
- ✅ 真实 TradingView sessionid 在所有 git 历史 = **0 命中**
- ✅ `tests/` 中的 cookie 字段都是 fake fixture（`abc123` / `xyz789`）
- ✅ Release assets 只含 10 张 PNG 截图（无 .env / .db / .log）
- ✅ API key 在 Web UI 中只显示 mask 形式（`sk-c…uqkM` 共 125 字符）

**`.env.example` 是干净的占位符模板**，所有真实值都从你的本地 `.env` 读取，**永远不会**出现在仓库里。

**如果你怀疑 key 泄露了**：
1. 立即去 [MiniMax 控制台](https://api.minimaxi.com) 轮换 API key
2. 重新登录 TradingView 刷新 cookies
3. `git log --all -p | grep "sk-cp-"` 验证历史 commit 没泄露（应该 0 匹配）

---

## ⚙️ 配置说明（.env）

### 核心开关

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `FETCH_STORY_BODY` | `false` | `true` 时每条新文章额外请求详情接口获取正文全文 |

### 新闻来源

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `TV_FETCH_LANGS` | `en,zh-Hans` | 并发抓取的语言列表（逗号分隔） |
| `TV_FILTER_LANG` | `en` | 向后兼容单语言模式 |
| `TV_FILTER_SYMBOLS` | 空 | 按交易对过滤，如 `BINANCE:BTCUSDT` |
| `TV_FILTER_MARKETS` | `bond,corp_bond,crypto,economic,etf,forex,futures,index` | 市场类型白名单 |
| `TV_FILTER_CORP_ACTIVITIES` | 空 | 企业活动：`earnings` `ipo` `dividends` 等 |
| `TV_FILTER_ECONOMIC_CATEGORIES` | 空 | 宏观：`gdp` `labor` `trade` `money` 等 |
| `TV_FILTER_PROVIDERS` | 空 | 提供商白名单 |

### 轮询 & 存储

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `data/cookies.txt` | 空 | 唯一的手动 Cookie 输入文件 |
| `HTTP_PROXY` | 空 | 代理，如 `http://127.0.0.1:7890` |
| `ENABLE_PRICE_TRACKER` | `false` | WebSocket 实时价格（需有效 Cookie） |
| `TV_PRICE_SYMBOLS` | `BTC/ETH/SOL/BNB/XRP` | 实时价格订阅列表 |

### AI 洞察（v1.1.0+）

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `MINIMAX_API_KEY` | 空 | MiniMax API key（v1.1+ 唯一 AI 提供方） |
| `MINIMAX_BASE_URL` | `https://api.minimaxi.com/anthropic/v1` | MiniMax Anthropic 兼容端点 |
| `MINIMAX_MODEL` | `MiniMax-M3` | 默认模型 |

> API key 配置在 `.env` 后**必须重启 News + Web 服务**才能生效。Web 端的 `/system` 和 `/config/backfill` 页面会显示当前生效的配置（key 仅显示 mask 后的 `sk-c…uqkM`）。

---

## 🏗️ 系统架构

### 数据采集流程

```
python3 run.py
│
├─ init_db()                  从 DB 恢复上次时间戳（重启不重抓历史）
└─ asyncio.gather()
    │
    ├─ _poll_loop（每 60s）
    │   ├─ fetch_all_langs()          lang:en + lang:zh-Hans 并发请求
    │   ├─ 增量过滤：只返回 published > 上次时间戳
    │   ├─ 去重（INSERT OR IGNORE）
    │   ├─ 立即 show_raw()
    │   └─ create_task(抓正文)        后台异步，每条间隔 0.5s
    │
    └─ _price_loop（可选，WebSocket）
        └─ 订阅实时价格
```

### Web 端

```
Flask (port 5888)
├── /api/* (JSON)
│   ├── /api/stats                  整体统计
│   ├── /api/news                   分页新闻
│   ├── /api/news_detail            单条详情（含 story_body）
│   ├── /api/analytics              分析数据
│   ├── /api/runtime                运行态（匿名 / Cookie）
│   ├── /api/backup/*               备份 & 恢复
│   ├── /api/system                 系统总览
│   ├── /api/system/ai_status       AI 配置 + 多周期洞察状态（v1.1）
│   ├── /api/insights/period        读 4 周期洞察（v1.1）
│   ├── /api/insights/generate      强制重生成（v1.1）
│   ├── /api/insights/history       周期洞察历史（v1.1）
│   ├── /api/insights/compare       周期洞察对比（v1.1）
│   ├── /api/global_narrative       全局叙事（v1.1：含 6h/24h 双窗口 + history context）
│   ├── /api/global_narrative/history  全局叙事历史（v1.1）
│   └── /api/config/*               配置
└── /* (HTML)
    ├── /                           看板
    ├── /analytics                  分析
    ├── /timeline                   AI 洞察（4 周期 + 全局叙事）
    ├── /graph                      关系图
    ├── /graph3d                    3D
    ├── /system                     系统总览 + AI 配置
    ├── /backup                     备份
    ├── /config/backfill            回填参数 + AI 配置
    └── /history                    AI 洞察历史时间线
```

---

## 🗄️ 数据库结构

`raw_news` 是“TradingView 原始字段 + 本地派生字段”的混合表。它只保存接口返回的内容及其派生结果，不保存 `priority` / `format` 这类请求层筛选维度。

| 类型 | 字段 | 说明 |
|------|------|------|
| 接口原始字段 | `id` | TradingView 新闻 ID |
| 接口原始字段 | `title` | 标题 |
| 接口原始字段 | `short_desc` | `short_description` 摘要 |
| 接口原始字段 | `urgency` | 紧急度 |
| 接口原始字段 | `provider` | 来源机构 |
| 接口原始字段 | `published` | 发布时戳（Unix） |
| 接口原始字段 | `symbols` | `relatedSymbols` 提取的交易对列表 |
| 接口原始字段 | `is_flash` | 快讯标记 |
| 接口原始字段 | `raw_json` | 接口原始 payload |
| 本地派生字段 | `story_body` | 详情接口抓取后本地转纯文本 |
| 本地派生字段 | `lang` | 本次请求语言 |
| 本地派生字段 | `market` | 根据 symbols/provider/title 推断的市场类型 |
| 本地派生字段 | `sector` | 从 `logoid` 提取的板块 |
| 本地派生字段 | `country` | 从 `logoid` 提取的国家/地区 |
| 本地派生字段 | `fetched_at` | 本地抓取时间 |

---

## 🤔 常见问题

**Q: 重启后会重新抓取历史数据吗？**
不会。调度器从 DB `system_state` 表恢复每种语言的最新时间戳，只拉取新条目。

**Q: `story_body` 全部为空怎么办？**
列表接口不返回正文。开启 `FETCH_STORY_BODY=true` 后新文章自动抓取；历史数据用回填脚本补齐。

**Q: `data/cookies.txt` 为空还能正常抓取吗？**
可以。`cookies.txt` 为空时自动进入匿名模式，仍可抓取标题和短摘要；填写内容后同步生成 `cookies.json` 并启用 Cookie 模式。

**Q: 启动 Web 服务器报端口占用怎么办？**
`server.py` 启动时自动检测并终止占用 5888 端口的旧进程，无需手动操作。

**Q: 英文和中文会出现重复新闻吗？**
同一家媒体的中英文版本是不同 ID 的独立条目，均存入 DB 并标记各自的 `lang` 字段。

**Q: 如何只看加密货币新闻？**
Web 看板点击「₿ 加密」筛选；终端使用 `python3 run.py --query --market crypto`。

**Q: 数据库不小心满了或想清理历史？**
本项目**不自动删任何数据**。如需手动管理，访问 http://localhost:5888/backup 用手动备份 & 恢复功能。

**Q: AI 洞察的时间戳有什么用？为什么 AI 之前用旧金价？**
每条新闻进 AI 都有 `[08-20 12:14 · 2小时前]` 标记，AI 引用具体数字时锚定到这个时间。如果同一天出现 "金价 2400" 和 "金价 4500" 两条新闻，prompt 硬规则要求 AI 以**最新一条为准**，旧数字仅作历史对比。如果看到 AI 用了旧数字，可能是缓存（页面下拉刷新 60s 后会拉新生成）；也可以点击 `/timeline` 右上"🔄 刷新"按钮手动触发重生成。

**Q: 全局叙事和周期洞察有什么区别？**
- **周期洞察**（/timeline 的 4 个 tab + /history）：看 N 天趋势，每个 period 独立。daily 看过去 24h，weekly 看过去 7 天。每天 04:00 跑一次。
- **全局叙事**（/timeline 顶部"AI 全局叙事"区）：看过去 24h 跨区域关联，每 6h 跑一次。强调"刚刚发生了什么"+"历史叙事延续性"。
- 两者**完全独立**，不共享 prompt 和 history 表。

---

## 📦 Release Notes

### v1.2.4（2026-08-25）— 洞察时间序列与 AI 交易界面

**重点更新**：
- 🕒 **时间序列数据质量**：周期洞察改为按请求的时间窗口评估，不再把数据库总历史跨度误判为本期覆盖范围；页面新增窗口覆盖、数据截止、新鲜度、趋势和主题变化。
- 🧭 **证据连续性**：历史洞察按新闻周期排序；AI prompt 优先保留紧急/最新且跨市场的证据；全局叙事新闻增加绝对时间和相对时间。
- 🧩 **洞察版面优化**：`/timeline` 分离周期洞察与全局叙事，增加数据状态和变化摘要，补充 API 错误处理与动态内容安全渲染。
- 🤖 **AI 交易界面**：重做总览、决策、持仓、历史和反思页面，强化状态、筛选和执行上下文展示。
- 🕸️ **关系图优化**：改善图谱布局、标签、筛选以及空状态/错误状态。

**验证**：
- 12 个洞察与时间序列专项回归测试全部通过。
- 本地服务已验证 `/`、`/timeline`、`/graph` 正常返回。

### v1.2.0（2026-08-24）— AI 自主交易代理

**新增**：
- 🤖 **5 角色闭环**：`Advisor → Executor → Closer → Summarizer → Reflector`，完全自动，无用户确认
- 🛡️ **3 个硬风险限额**（v1.2.1：按用户"上限不限"要求移除 `MAX_POSITIONS`）：`MAX_POSITION_USD=100` / `MAX_TICKER_USD=500` / `MAX_DAILY_LOSS=-300`
- 📊 **4 张新表**：`trade_decisions` / `trade_positions` / `trade_history` / `strategy_adjustments`（全部 `init_db()` 幂等创建）
- 🌐 **11 个新 API**：`/api/trade/{status,decisions,positions,positions/close,history,reflections,pause,resume,run/daily,run/review,run/reflect}`
- 🎨 **`/trade` 页面**：5 tab（总览 / 决策 / 持仓 / 历史 / 反思），暗色 Kraken 风格
- 🔄 **AI 自我学习**：Reflector 23:00 写 `strategy_adjustments` → 次日 Advisor 读 → 注入 prompt
- 🗺️ **Ticker 映射表**：14 个 TV↔yfinance 静态映射（`core/ticker_mapping.py`），Executor 有 TV→yfinance fallback
- ⏸️ **紧急暂停**：`POST /api/trade/pause` → 所有 5 角色立即拒绝运行；`POST /api/trade/resume` 恢复

**改进**：
- 完整 i18n：nav.trade + trade.* 命名空间（zh + en）
- 全部 4 张表幂等验证 + 38 个单元测试覆盖（ticker_mapping / risk_guard / DB schema / API / orchestrator）
- AGENTS.md 新增 3.6 节"AI 自主交易原则"（红线 + 数据流 + 限额定义）

### v1.1.2（2026-08-24）— 多空板块统一为 5 + 5

### v1.1.0（2026-08-20）— AI 双体系 + 历史追溯

**新增**：
- 🧠 **AI 周期洞察**：4 个 period（daily / 3day / weekly / monthly），每天 04:00 自动生成
- 🧠 **AI 全局叙事**：每 6h 一次，注入 6h detail + 24h summary 双窗口 + 3 个历史 context
- ⏰ **时间戳硬规则**：每条新闻进 AI 都有 `[MM-DD HH:MM · X小时前]` 标记，AI 引用数字锚定到具体时间
- 📚 **历史可查**：`period_insights_history` 表 append-only 保留所有生成；`global_narratives` 表本身就是历史
- 📜 **`/history` 页面**：4 周期筛选 + 连续性对比卡 + 时间线（period 颜色区分）
- 🛠️ **`/system` AI 管理区**：provider/model/base_url/api_key（mask）+ 4 周期洞察状态
- ⚙️ **`/config/backfill` AI 配置区**：只读配置 + `.env` 警告 + 多周期洞察跳转链接
- 🔌 **8 个新 API**：`/api/insights/{period,generate,history,compare}` + `/api/system/ai_status` + `/api/global_narrative/history`

**改进**：
- 🎨 9 个页面统一 layout：sticky topbar + body `min-height: 100vh` 自然滚动
- 🔤 字体统一定型：H1 24px / H2 15px / H3 14px / Body 14px / Caption 12px / Meta 11px
- 🧹 删除 `pipeline/ai_narrator.py`（Ollama 100% 移除）
- 🔧 MiniMax M2.7 → M3
- 🗄️ global_narratives 表加 `references_history_ids` 列（记录本次参考的历史）

**修复**：
- 防止 AI 用过期价格（时间戳锚定 + 硬规则："以最新一条为准"）
- 防止 4h 真空期（6h scheduler + 60s 页面自动刷新）

### v1.0.0（2026-08-18）— 首个公开版本

- 双语并发抓取（en + zh-Hans）
- Web 看板（Kraken 暗色风格）
- 数据分析页（麦肯锡风格）
- 事件关系图 + 3D 图谱
- 系统总览 + 数据备份 & 恢复
- 8 个页面截图

---

## 📜 License

未指定（暂未添加 LICENSE 文件）。如需商用或二次发布请联系作者。
