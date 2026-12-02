# AGENTS.md

> TradingView 双语新闻抓取 + 信息评估 + 情报推演平台（v1.4）。本文件供 AI Agent（OpenCode/Codex/Cursor/Aider/Devin/Gemini CLI 等）读懂项目架构 + 设计原则 + 关键约束。

## 1. 项目一句话

实时抓取 TradingView 双语新闻，落 SQLite 库，提供 8 页 Web 看板（暗色 Kraken 风格）+ 终端 rich 输出。

v1.3 依次移除了交易、关系图、资产溢价、旧 AI 洞察四个模块。
**v1.4 重建了情报板块**：`/topics` 话题分类 + `/intel` 叙事推演 + `/calendar` 重要事项时间表（见 §3.1）。

## 2. Setup commands

```bash
# 一键初始化（幂等：建目录 + 建表 + 迁移 + 占位文件）
bash scripts/init.sh

# 安装依赖
pip install -r requirements.txt

# 配置 .env（至少设置 TV_FETCH_LANGS；国内网络需 HTTP_PROXY）
cp .env.example .env
# 编辑 .env

# 启动 News + Web
bash tvnews.sh start   # 启动
./tvnews.sh status     # 状态
./tvnews.sh stop       # 停止
./tvnews.sh restart    # 重启
```

Web 默认端口 **5888**。启动后访问 `http://localhost:5888/`。

### 桌面快捷方式

```bash
bash scripts/install_shortcuts.sh              # 安装（桌面「TV News」+ 各页面）
bash scripts/install_shortcuts.sh --uninstall  # 移除
```

双击桌面「TV News」→ 启动服务（已跑则跳过）→ 等就绪 → 打开浏览器。
「TV News 快捷方式」文件夹里是各页面的独立入口。

⚠️ **必须是 `.command` 而不是 `.app`**：项目在外接卷 `/Volumes/T2` 上，
macOS 对 `.app` 访问「可移动卷」有 TCC 限制——实测 `[ -r ]` 返回 yes 但
`cat` 报 `Operation not permitted`，Finder 启动直接失败。
Terminal 执行 `.command` 不受此限制。

## 3. 关键架构原则（**必读**）

### 3.1 情报板块（v1.4 新建）

三个互补栏目：

| 栏目 | 回答什么 | 覆盖 |
|---|---|---|
| **`/topics` 话题分类** | 今天都在发生什么 | **全部事件（99.9%）** |
| **`/intel` 叙事推演** | 这件事意味着什么 | Top 40 深挖 |
| **`/calendar` 时间表** | 什么时候发生、哪天揭晓 | 未来日程 |

推演给出分歧，日历给出揭晓时刻，两者双向关联；话题分类提供全景背景。

#### 三层架构

```text
L1 确定性层（纯代码，零成本，可解释）
   pipeline/intel_events.py：去重 → 聚类 → 打分 → 选证据 → 断档检测
        ↓ task.json（不可变 + input_hash）
L2 推理层（flash-1017 via 千问 Token Plan）
   core/qianwen_client.py + pipeline/intel_cycle.py
        ↓ 校验后单事务入库
L3 展示层  web/intel.html · web/calendar.html
```

**分层理由**：把「哪些新闻重要」留在代码里（可审计），模型只回答「这意味着什么」。
实测近 48h 有 ~900 条新闻、正文 ~35 万 token，**必须先筛到 ~40 条**才喂得进模型。

#### 关键文件

| 文件 | 职责 |
|---|---|
| `config/intel_weights.py` | 打分权重与配额（调参不改逻辑） |
| `pipeline/intel_events.py` | L1：聚类 / 打分 / 选证据 / 断档 |
| `core/qianwen_client.py` | 推理客户端（key 从 `~/.dsh/.credentials.yaml` 读） |
| `pipeline/intel_packet.py` | 任务包 + SHA-256 |
| `pipeline/intel_importer.py` | **唯一写入边界**：校验 + 单事务入库 |
| `pipeline/intel_cycle.py` | prepare / reason / commit / status / sweep |
| `pipeline/intel_auto.py` | 每日自动 run（默认关闭）+ 状态记录 |
| `config/macro_calendar.py` | 内置宏观日历（带 `as_of`，超期标 needs_review） |
| `pipeline/intel_schedule.py` | 新闻抽取日程 + 双源合并 + 日历↔叙事关联 |
| `schemas/intel_*.schema.json` | task / narrative 契约 |
| `pipeline/intel_classify.py` | 分类：确定性规则 + 持久化 + 统一入口 |
| `pipeline/intel_classify_llm.py` | LLM 批量分类 + gist 提炼 |
| `pipeline/intel_retrieval.py` | RAG：标题相似度检索历史标签 |
| `pipeline/intel_panorama.py` | 事件全景 + 话题日快照 |
| `pipeline/intel_classify_run.py` | 分类循环（每 2h） |
| `pipeline/intel_schedule_run.py` | 日程抽取循环（每 6h） |
| `pipeline/intel_digest.py` | 话题简介生成（随分类循环） |

#### 数据表（7 张，全部 additive）

`intel_events`（L1，可重算）· `intel_threads` · `intel_links` · `intel_scenarios`
（L2，append-only，历史靠 run_id 区分）· `intel_schedule`（双源日程）·
`intel_event_labels`（分类 + gist，含 title 快照）· `intel_topic_daily`（话题日快照）·
`intel_topic_digest`（成文话题简介）

#### 运行

```bash
# 需要代理
export HTTP_PROXY=http://127.0.0.1:7897 HTTPS_PROXY=http://127.0.0.1:7897
venv/bin/python3 scripts/run_intel_cycle.py run          # prepare→reason→commit
venv/bin/python3 scripts/run_intel_cycle.py prepare      # 只出任务包
venv/bin/python3 scripts/run_intel_cycle.py sweep        # 标记过期情景
```

产物落 `data/intel_jobs/<run_id>/`：`task.json` / `raw.json` / `result.json` / `receipt.json`。
**raw.json 即使失败也保留**，便于离线复现同一输入——校验器修好后可以直接
`commit --run-id`，不必重跑推理、不再花 token。

#### 自动更新（v1.4 · 频率有实测依据）

| 循环 | 频率 | 默认 | 依据 |
|---|---|---|---|
| 新闻采集 | 60 秒 | 开 | — |
| DB 备份 | 每日 03:00 | 开 | — |
| **话题分类** | **每 2 小时** | **开** | 事件生命周期中位 **1.3h**；6h 窗口仅约 1 条需 LLM |
| **新闻抽取日程** | **每 6 小时** | **开** | 前瞻线索仅 **2%**，源料稀疏；但日程多在未来 0-3 天 |
| **叙事推演** | 每日 04:10 | ✗ 可选 | 一次约 4 万 token |
| 情景过期标记 | 随推演 | 开 | — |
| 内置日历 | API 请求时展开 | 开 | 静态文件，只需人工核对 |

```bash
INTEL_AUTO_RUN=true            # 日频推演（默认 false，最贵）
INTEL_CLASSIFY_RUN=true        # 话题分类（默认 true）
INTEL_CLASSIFY_INTERVAL_H=2    # 分类间隔
INTEL_CLASSIFY_WINDOW_H=6      # 分类窗口
INTEL_SCHEDULE_RUN=true        # 日程抽取（默认 true）
INTEL_SCHEDULE_INTERVAL_H=6    # 抽取间隔
INTEL_AUTO_HOUR=4              # 推演时点
```

**三个循环的共同约束**（`scheduler._intel_*_loop`）：

- **失败绝不影响新闻轮询**：各自吞掉异常，只记 `system_state`
- 启动后立即跑一次，之后按间隔
- 状态见 `/system` 或 `GET /api/intel/auto_status`（含 `classify` / `schedule_extract` 两段）

**关键顺序**：日频推演内部是
`classify → prepare → reason → commit → extract → snapshot → sweep`。
分类必须在 prepare 之前——prepare 生成「事件全景」读的是已有标签，
顺序反了推演会一直用上一次的全景。

#### 过期与核对（避免陈旧数据冒充事实）

| 项 | 处理 |
|---|---|
| 新闻抽取日程已过期 | **默认不返回**（`load_persisted(include_past=False)`）；`?include_past=1` 可查 |
| 内置日历条目超期 | 单条标 `needs_review` |
| 内置日历整体 | `GET /api/calendar/review_status` 返回 `days_since_review`，`/system` 显示；超 120 天标红 |

#### 事件分类层（v1.4 T1-T6）

**解决的问题**：叙事推演只取 Top 40 事件，实测近 48h 有 **1,460 个事件**，
**97% 从未被处理**。被忽略的不是噪声——加拿大非农、巴西关税回应、墨西哥央行
都在里面，合起来才是市场全貌。

**三层分类（`config/intel_classify.py` 系列）**

| 层 | 文件 | 作用 | 实测 |
|---|---|---|---|
| 确定性 | `pipeline/intel_classify.py` | market/关键词/符号前缀 → topic | **覆盖 79.9%，零成本** |
| RAG 缓存 | `pipeline/intel_retrieval.py` | 标题相似度复用历史标签 | 阈值 0.90，严格命中仅 4-5% |
| LLM 兜底 | `pipeline/intel_classify_llm.py` | 剩余事件批量分类 + gist | 最终覆盖 **99.9%** |

**确定性规则的两轮扩充**（从 LLM 漏出的事件里反推模式）：

| 轮次 | 补的规则 | 覆盖率 |
|---|---|---|
| 初版 | market/关键词/符号前缀 | 69.9% |
| 扩充 | 宽松市场规则（主语+动词允许插入修饰）、商品词表补 palm oil/lithium/gasoil 等、指数开收盘、发债/融资需求、HICP/flash CPI | **79.9%** |

关键是**先量化再动手**：LLM 分类结果里 market_move 占 47.8%，而现有严格正则是
`stocks? (rise|fall)` 这种紧邻写法——实测对真实标题 100% 漏招，因为通讯社写的是
"Treasury Yields Rise in Shortened Trade"。放宽为「主语 + 40 字内 + 动词」后
命中率 38% 且与 LLM 一致率 94.3%，比盲目加词安全得多。

**RAG 的真实价值是一致性，不是省钱**：实测「美元下滑」vs「美元评论修正」
相似度 0.75 却是不同事件，所以缓存阈值必须 ≥0.90。32% 的事件能带
0.60-0.90 的邻域作为 few-shot 锚点，防止同类事件今天叫「央行」明天叫「宏观政策」。

**标签必须自带标题**：`intel_events` 是 L1 纯计算、**不落库**，所以
`intel_event_labels.title` 是唯一能回溯「这条标签对应哪件事」的地方。

**分类结果进入推演**：prepare 时生成 `panorama`（主题分布 + 每类代表 gist），
注入 prompt 的「事件全景」区。实测 +2,139 token（21,807 → 23,946），
让推演看到整体格局而非只有头部。

**gist 硬规则**：≤40 字 · 只写原文已有事实 · 数字保真 · 主体不清时留空 ·
禁用「或将/有望」这类预测词（分类层不做预测）。

**话题简介（`intel_topic_digest`）**：每次分类循环后，按话题生成一段成文简介
（headline ≤30 字 + 2-4 条要点），`/topics` 页底部展示，支持 6/12/24h 切换。

⚠️ **简介必须基于标题而非 gist**：实测 gist 覆盖率极不均匀——加密 3%、央行 6%、
商品 22%。规则分类的事件没有 gist，而这些恰好是量最大的话题。只拼 gist 的简介
会对最该看的类别几乎全空。`collect_topic_samples()` 因此优先用 gist、缺失时回退标题。

#### 推理通道实测约束（勿改）

| 项 | 事实 |
|---|---|
| 端点 | `https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions` |
| 模型 | `deepseek-v4.1-flash-1017` |
| `reasoning_effort: "off"` | ❌ 400；关思考用 `enable_thinking: false` |
| `developer` 角色 | ❌ 400；只用 system/user/assistant |
| `max_tokens` | **与思考共享**：high 档思考约 7.9k token，默认给 24000 |
| MiniMax | key 已失效（401），保留配置但不再使用 |

#### 校验硬规则（`intel_importer`）

hash/run_id 必须匹配 · 引用的 news_id 必须真实存在 · 概率和为 1.0(±0.01) ·
`trigger_conditions` 与 `falsifiers` 非空 · 证据陈旧时禁止现在时断言 ·
任何违规整条拒收，绝不写半成品。

**可观测性判定（踩过 4 次坑）**：曾用动词白名单校验「条件是否可观测」，四次误拒
真实可核查的条件（"公开宣布推迟债券发行" / "英国央行明确称…" / "无任何书面贸易协议" /
"BOE 后续报告不再扩大…"）。枚举官方措辞是必输的，且误拒要重跑一次（~2 万 token）。
现策略：**情绪黑名单 + 模糊度下限**，其余放行。稍宽松的条件在复盘时可见可纠正，
而一刀切拒收会静默丢掉有效情景——两害相权取前者。

#### 成本控制（实测）

| 优化 | 效果 |
|---|---|
| 同事件多篇报道只留最长一篇正文（引用仍全留） | 降 41% |
| 正文截断到 1200 字符（保头尾） | 再降到 93% 的 34% |
| **合计** | **prompt 40,502 → 21,807 token（降 46%）** |

#### 情景版本管理

每次 run 会给同一 thread 追加一组新情景。**页面和复盘台账只认 `last_run_id` 版本**，
旧版本保留在库里（append-only，可追溯）但不计入待办：
`GET /api/intel/review` 返回 `superseded` 计数。

### 3.2 时间戳硬规则（已在 v1.4 实现）

`pipeline/intel_packet.format_news()` 强制执行：

每条新闻进 AI 之前必须带绝对时间 + 相对时间：

```
- [08-20 12:14 · 2小时前] [Reuters/crypto] Spot gold retreats from 2-month peak
```

1. 引用具体数字时锚定到**该数字出现的新闻时间**
2. 同一标的数字差异大时，以**最新一条为准**
3. 预测数字必须基于最新 + 当前趋势，不引用旧价位

**绝对不要**让 AI 直接用 raw 数字。

### 3.3 历史 context 注入（已在 v1.4 实现）

`intel_packet.build_task_packet()` 按新闻时间排序 thread_history：

- 取最近 6 条既有叙事线作为 context（`THREAD_HISTORY_LIMIT`），让新 run 能延续或修正旧判断
- **排序按新闻时间**（`last_news_at` / `updated_at` DESC），不是模型写作时间
- 旧版「纯同周期、不混合子周期」的经验依然适用：不要把不同粒度的上下文混在一起

### 3.4 绝不删数据（项目最硬约束）

```bash
# 验证（应该 0 命中）：
grep -rn "DELETE FROM raw_news" .
grep -rn "DROP TABLE" .
```

- `db/database.py:init_db()` **严格幂等**：`CREATE TABLE IF NOT EXISTS` + 列存在性检查
- 所有备份**永不自动删除**（保留策略已禁用）
- 任何新代码不允许**新增**删除路径

### 3.5 本地优先 / 隐私

- 所有数据本地 SQLite（`data/tv_news.db`，**不进 git**）
- `.env` 含 API key + cookies，**绝不上传**
- Web UI 永远只显示 **mask 后的 API key**（`sk-c…uqkM` 125 字符）

`.gitignore` 排除：`data/` `backups/` `logs/` `.env` `data/cookies.*` `playwright-cli/` 等。

### 3.6 AI 自主交易模块已移除（v1.3）

**v1.3 起 AI 自主交易（paper trading）整个模块已删除。** 不要再把它加回来，
也不要假设下列东西仍然存在：

| 已删除 | 说明 |
|---|---|
| `pipeline/trade_{advisor,executor,closer,summarizer,reflector,orchestrator,reconciler,replay}.py` | 5 角色闭环全部移除 |
| `core/risk_guard.py` | 硬限额 / `ai_paused` 守卫随模块删除 |
| `web/trade.html` `web/trade.js` `GET /trade` | 页面与路由已移除（返回 404） |
| 全部 `/api/trade/*` | status / decisions / positions / close / history / reflections / by_ticker / by_horizon / pause / resume / run_daily / run_review / run_reflect |
| `scripts/{trade_cli,simulate_trades,replay_trades,backup_trade}.py` | 相关 CLI 脚本 |
| `config/settings.py` 的 `MAX_POSITION_USD` 等 8 个常量 | 限额与 horizon 止盈止损参数 |

**数据保留（硬约束）**：`trade_decisions` / `trade_positions` / `trade_history` /
`strategy_adjustments` 四张表**保留历史数据**，本次移除没有执行任何
`DROP TABLE` / `DELETE`。`db/database.py` 中只留了一段注释说明，不再新增迁移。
如需彻底清除，请先另存备份再单独评估。

**注**：Codex 日频链路此后也已随洞察模块一并移除（见 §3.1）。

### 3.7 关系图 / 事件标注模块已移除（v1.3）

| 已删除 | 说明 |
|---|---|
| `web/graph.html` `web/graph3d.html` `GET /graph` `GET /graph3d` | 页面与路由（返回 404） |
| `/api/event_graph` `/api/geo_news` `/api/hourly_events` `/api/timeline_narrative` | 关系图与事件相关接口 |
| `pipeline/event_pipeline.py` `pipeline/news_event_tagger.py` `core/geo_extractor.py` | 事件写入链（`event_pipeline` 早已无调用方） |
| `scripts/backfill_geo_events.py` `scripts/run_news_tagger.py` | 事件回填 / 打标 CLI |
| `db/repository.py` 中 14 个事件读写方法 | 仅保留 `get_region_narratives` / `get_hour_causal_narratives` |

**数据保留**：`geo_events` / `event_summaries` / `event_relations` /
`news_event_tags` / `region_narratives` / `hour_causal_narratives` 六张表连同
历史数据保留，未执行 `DROP TABLE` / `DELETE`。

**注**：这两张表此后已随洞察模块一并 DROP（见 §3.1），`repository` 里对应的
getter 也已删除。

### 3.8 资产溢价模块已移除（v1.3）

**整个 `/premium` 模块已删除，包括 `asset_premium` 表本身。**

| 已删除 | 说明 |
|---|---|
| `core/premium_calculator.py` `core/premium_backfill.py` | 溢价计算与回填 |
| `core/universe.py` `core/asset_countries.py` `core/ticker_names_zh.py` | 资产注册表 / 国家映射 / 中文名映射（已无其他使用方） |
| `web/premium.html` `web/premium.js` `GET /premium` | 页面与路由（404） |
| 8 个 `/api/premium/*` | countries / summary / by_category_heatmap / by_category / ticker / snapshot_at / available_snapshots |
| `scripts/build_premium_snapshot.py` `scripts/backfill_missing_premium.py` | 快照构建与缺失回填 |
| scheduler 的 03:30 溢价快照任务 | `premium_snapshot_due()` + 重试窗口 |
| **`asset_premium` 表** | **已执行 `DROP TABLE`**，8,331 行 / 17 天快照销毁 |

⚠️ **红线变更**：本次是全项目**唯一一次**执行 `DROP TABLE`。§3.4 的「绝不删数据」
仍然有效，但 `asset_premium` 已不存在——不要再按「溢价数据在库里」去查。
删除前的整库备份与 `asset_premium.sql`（含全部 INSERT）在
`backups/premium_removed_<stamp>/`。

**注**：洞察模块此后也已移除（见 §3.1）。当前站点只有新闻采集与信息评估。

### 3.9 抓取端贸易式约束（v1.3 实测）

| 项 | 事实 |
|---|---|
| 接口返回字段 | 仅 9 个：`id / paywall / permission / provider / published / relatedSymbols / storyPath / title / urgency` |
| `corp_activity` filter | ❌ **已失效**：填任何值返回 0 条且不报错 |
| `economic_category` filter | ❌ **已失效**：同上 |
| `market` filter | ✅ 有效，仅 9 种：`crypto stock forex futures bond etf index economic corp_bond` |
| `stock` | 有意关闭（用户决定），不是遗漏 |
| `country` 推断 | `logoid` 的 `country/` 前缀只覆盖 ~1%；**主要靠 `EXCHANGE_COUNTRY` 交易所前缀**（~76%） |
| `short_desc` | 接口不再返回，代码读的 `short_description` 恒为空（0% 填充） |
| 宏观指标 | 体现在 `relatedSymbols` 的 `ECONOMICS:XXX`（如 `ECONOMICS:USGDP`） |

⚠️ 新增/修改 filter 前先用对照实验确认接口仍支持该维度（无效维度静默返回 0 条，
不会报错）。`EXCHANGE_COUNTRY` 在 `core/raw_json_fields.py`，只收录主权交易所
——指数(``TVC:``)/外汇(``FX:``)/加密(``BINANCE:``) 刻意不收录，避免误标国家。

## 4. Project layout

```
tv-news-analyzer/
├── run.py                      # 终端入口（轮询 + 查询）
├── tvnews.sh                   # 一键启动脚本（start/stop/status/restart）
├── AGENTS.md                   # ← 本文件，AI Agent 速查
├── README.md                   # 英文（GitHub 默认）
├── README.zh.md                # 中文
├── .env.example                # 配置模板（无敏感信息）
├── requirements.txt            # Python 依赖
│
├── config/settings.py          # 全部常量（从 .env 加载）
├── config/intel_weights.py     # 情报打分权重与配额
├── config/macro_calendar.py    # 内置宏观日历（带 as_of）
├── core/                       # 基础组件：fetcher / cookie_manager / rate_limiter / price_client / raw_json_fields
├── db/                         # 数据库：models / database（init_db 幂等迁移） / repository
├── pipeline/                   # orchestrator / scheduler（新闻轮询）+ intel_*（情报）
├── display/console.py          # rich 终端输出
├── web/                        # Flask API + 8 个页面（index/analytics/topics/intel/calendar/system/backup/config_backfill）
├── schemas/                    # 情报 task / narrative JSON Schema
├── scripts/                    # 启动脚本 + 回填脚本 + 桌面快捷方式安装
├── tests/                      # 单元测试
├── docs/                       # 长文档 + screenshots
└── backups/, data/, logs/      # 运行时数据（不进 git）
```

## 5. 关键文件速查

| 任务 | 文件 | 备注 |
|---|---|---|
| 添加新 web 页面 | `web/{name}.html` + `web/{name}.js` + `web/server.py` 加 `@app.route("/{name}")` | nav 链接通过 `web/shared-ui.js` 的 `NAV_ITEMS` 数组统一管理 |
| 加新 API | `web/server.py` | 不要忘了 PRG 返回格式 `jsonify({ok: True, ...})` |
| 改 web 布局 | 各 HTML 文件共享的 `body { min-height: 100vh }` + `topbar { position: sticky; top: 0 }` 模式 | 见 `web/system.html` 作参考 |
| 加新 i18n 键 | `web/i18n.js` 同时改 zh + en | `nav.*` 用于顶部 nav，`field.*` 用于配置字段 |
| 改 scheduler | `pipeline/scheduler.py` | 新闻轮询 + 情报三循环（分类/抽取/推演）；备份在 web/server.py |
| 调情报打分 | `config/intel_weights.py` | 权重与配额；每个事件的分项得分都存库 |
| 加宏观日程 | `config/macro_calendar.py` | 必须带真实日期 + `as_of`，不要编造 |
| 加新 history 表 | `db/database.py` 加 DDL（`CREATE TABLE IF NOT EXISTS`） | `init_db()` 自动迁移 |

## 6. 常见任务速查

### 6.1 情报板块

```bash
# 话题分类（全部事件，不止 Top 40）
curl -s http://localhost:5888/api/topics/summary | python3 -m json.tool
curl -s 'http://localhost:5888/api/topics/events?topic=central_bank' | python3 -m json.tool
# 叙事线（含因果链、证据、情景）
curl -s http://localhost:5888/api/intel/threads | python3 -m json.tool
# 重要事项时间表（内置日历 + 新闻抽取，双源合并）
curl -s 'http://localhost:5888/api/calendar?days=14' | python3 -m json.tool
# 只看验证点（哪天揭晓哪条推演）
curl -s 'http://localhost:5888/api/calendar?days=30&verification_only=1' | python3 -m json.tool
# 复盘台账
curl -s http://localhost:5888/api/intel/review | python3 -m json.tool
# L1 事件与可解释打分（只读，不调模型）
curl -s 'http://localhost:5888/api/intel/events?hours=48&limit=10' | python3 -m json.tool
```

### 6.1b 查看 AI provider 配置

```bash
curl -s http://localhost:5888/api/system/ai_status | python3 -m json.tool
```

只返回 provider / model / base_url / api_key 掩码，不含任何洞察数据。

### 6.2 查询新闻与信息评估

```bash
curl -s 'http://localhost:5888/api/news?hours=24&limit=30' | python3 -m json.tool
curl -s 'http://localhost:5888/api/analytics?hours=24' | python3 -m json.tool
curl -s 'http://localhost:5888/api/analytics/period?type=day' | python3 -m json.tool
```

### 6.3 数据库直接查询（不通过 API）

```bash
sqlite3 data/tv_news.db "
  SELECT market, COUNT(*) n, SUM(country IS NOT NULL) with_country
  FROM raw_news
  WHERE published > strftime('%s','now') - 86400
  GROUP BY market ORDER BY n DESC;
"
```

### 6.4 回填可推导字段（market / sector / country / corp_activity）

```bash
venv/bin/python3 scripts/backfill_raw_fields.py --dry-run
venv/bin/python3 scripts/backfill_raw_fields.py
```

## 7. 绝对不要做（红线）

| 红线 | 原因 |
|---|---|
| ❌ 添加任何 `DELETE FROM raw_news` / `DELETE FROM backups` 路径 | 项目原则"永不删数据" |
| ❌ 把真实 API key 写进代码 / 测试 / 文档 | 隐私泄露（`/api/system/ai_status` 只回 mask） |
| ❌ 在 prompt 里用英文双引号包裹中文引用 | 破坏 JSON 解析（应该用「」或『』） |
| ❌ 在 web 端明文返回完整 API key | 必须 mask（`sk-c…uqkM` 125 字符） |
| ❌ 修改 init_db() 删除列或表 | init_db 是幂等迁移，不能破坏历史数据 |
| ❌ 把 DASHSCOPE key 复制进 `.env` / settings | 只在调用时从 `~/.dsh/.credentials.yaml` 读 |
| ❌ 在宏观日历里编造日期 | 没核实就不写；规则外推有 `RULE_HORIZON_DAYS` 上限 |
| ❌ 让情景只给结论不给反证 | `falsifiers` 为空一律拒收；情绪类表述进黑名单 |
| ❌ 在 commit 里包含 `.env` / `data/*.db` / `data/cookies.*` | `.gitignore` 已排除，要 verify |

## 8. 双语 README 约定

- `README.md` = 英文（GitHub 默认显示）
- `README.zh.md` = 中文（Jackey 工作语言）
- 两个文件**顶部都有语言切换链接**：

```html
<p align="right">🇬🇧 English · 🇨🇳 中文</p>
```

修改时**两个文件同步更新**（不要只改一个）。

## 9. 命名约定

- 文件：`snake_case.py`（如 `raw_json_fields.py`）
- 类：`PascalCase`（如 `TradingViewFetcher`）
- 函数/变量：`snake_case`
- 常量：`UPPER_SNAKE_CASE`
- HTML 元素 ID：`kebab-case`（如 `filter-bar`）
- CSS 类：`kebab-case`（如 `.ai-card`）
- 命名空间分隔：用 `.`（如 `nav.home`、`field.provider`）

## 10. 调试技巧

```bash
# 后台服务实时日志
tail -f logs/web.log

# 端口 5888 占用排查
lsof -i:5888

# DB 锁检查
sqlite3 data/tv_news.db ".timeout 5000" "BEGIN IMMEDIATE; ROLLBACK;"

# 业务表：raw_news + intel_*（其余为已下线模块的历史留存）
sqlite3 data/tv_news.db ".tables"
```

## 11. CI / 发布

- 主分支：`main`
- 公开 repo：`https://github.com/zwm521gmailcom/tv-news-analyzer`
- 每次重要 commit 配 **GitHub Release**（v1.0.0 / v1.1.0 / v1.1.1）
- Release assets 必须含：
  - 9-10 张截图（`docs/screenshots/*.png`，全页面截图）
  - `git archive` 打的 source code zip（4 MB 左右）
- commit message 用 conventional commits：`feat:` / `fix:` / `docs:` / `chore:` / `refactor:`
