# 情报板块设计：叙事推演（Intelligence / Narrative）

日期：2026-11-26
状态：**待确认**（本文只做规划，不含实现）

## 1. 定位

情报板块含**两个互补栏目**：

| 栏目 | 回答的问题 | 时间朝向 |
|---|---|---|
| **叙事推演** `/intel` | 这件事意味着什么、接下来会怎样 | 回看已发生 → 推演未来 |
| **重要事项时间表** `/calendar` | 什么时候会发生什么、哪天是验证点 | **前瞻** |

两者双向关联：时间表上的每个日程项标注「这是哪条叙事线的验证点」；叙事线的情景
`trigger_conditions` 反过来指向具体日程。**推演给出分歧，日历给出揭晓时刻。**

以下 §2-§7 先描述叙事推演，时间表详见 §8。

与旧洞察模块的根本区别：

| | 旧版（已删除） | 新版 |
|---|---|---|
| 产出形态 | 周期摘要 + 主题列表 | **因果链 + 影响传导 + 情景推演** |
| 组织单位 | 时间窗口（1d/3d/7d/30d） | **叙事线（narrative thread）**，跨窗口延续 |
| 核心问题 | 发生了什么 | 为什么发生、传导到谁、下一步分歧点 |
| 可证伪性 | 无 | **每条推演带验证条件与复盘** |

**不做**：价格预测、买卖建议、目标价。只做「机制解释 + 条件化情景」。

## 2. 实测数据约束（规划依据）

以下数字来自 2026-11-26 对生产库的实测，不是估计：

| 项 | 实测值 | 对设计的约束 |
|---|---|---|
| 总新闻量 | 18,233 条 | — |
| 正文覆盖 | 90.7% | 可做语义分析 |
| 正文平均长度 | 1,669 字符 | — |
| 近 48h 新闻 | 842 条 / 正文 98 万字符 | **≈35 万 token，全量喂不进模型** |
| 符号覆盖 | 39.6%（近 48h 327 条） | 传导分析只能覆盖有符号的部分 |
| 多符号新闻 | 192 条 | 可建共现关系图 |
| `country` | 36.8%（有符号者 92.9%） | 区域叙事需标注覆盖率 |
| `sector` | **1.2%** | ❌ 不可作为分类主键 |
| `corp_activity` | 32.5%（文本启发式） | 仅作参考，不作硬过滤 |
| `urgency=1` | 1.0%（近 48h 11 条） | 高优先级信号稀疏但可用 |
| 同标题重复 | 近 48h 29 组 | 去重收益有限但必须做 |
| 双语重复 | 全库 938 组同标题 | 中英同一事件需合并 |
| **数据断档** | **两段：09-07→09-29（24 天）、10-09→11-24（48 天）** | 必须显式标注，禁止跨断档做「连续性」结论 |
| provider 集中度 | 近 48h：PANews 30.2% / Reuters 24.8% / DowJones 22.7% | 单一来源配额上限设 40% 是合理的 |
| MiniMax key | **401 invalid api key** | ❌ 该通道不可用 |
| **千问 Token Plan** | ✅ **实测可用**（见 §2.1） | ✅ 采用此通道 |

### 2.1 推理通道实测（2026-11-26）

配置依据：Obsidian `常用设备资料/千问 Token Plan 路由配置说明.md`。

| 项 | 值 |
|---|---|
| provider | `qianwen-token-plan` |
| 端点 | `https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1/chat/completions` |
| 协议 | OpenAI 兼容；思考开关走顶层 `enable_thinking` + `reasoning_effort` |
| Key 来源 | `~/.dsh/.credentials.yaml` 的 `DASHSCOPE_API_KEY`（115 字符） |
| 模型 | **`deepseek-v4.1-flash-1017`** |
| 网络 | 需经 `HTTP_PROXY=http://127.0.0.1:7897` |

**实测结果**：

| 测试 | 结果 |
|---|---|
| 最小对话 | ✅ 返回「可用」，`model` 字段确认为 flash-1017 |
| 40 条证据包（23,662 字符） | ✅ **5,620 prompt token / 2.9 秒**，主线判断准确 |
| 结构化叙事 JSON（12 条证据） | ✅ **26.6 秒 / 2,787 completion token** |
| evidence_news_ids 真实性 | ✅ 4 个 link 全部引用真实 id |
| 情景概率归一 | ✅ 和为 1.0 |
| 触发条件可观测性 | ✅ 如「成品油库存周环比增幅低于 2.4%」——可直接验证 |

**踩坑点（笔记已记录，必须遵守）**：
- `off` 档不支持 → 关思考用 `enable_thinking: false` 或 `reasoning_effort: "none"`
- 端点拒绝 `developer` 角色 → 只用 `system/user/assistant`
- `max_tokens` 与思考预算**共享** → 结构化输出要给足（实测 8192 够用）

#### 由此推出的两条硬约束

1. **必须先有确定性筛选层**：842 条 → 模型输入压到 ~40 条精选证据。实测 40 条 ≈ 5.6k token，
   留足输出预算后单次调用完全可行。
2. **推理走千问 Token Plan 的 flash-1017**：网站直接调该端点，**不需要 DSH 子代理授权**，
   也不需要本地 agent 中转。（原规划的「本地 agent 日频」方案作废——直连更简单且已实测可用。）

## 3. 三层架构

```text
┌─ L1 确定性层（纯代码，零成本，可解释）────────────────┐
│  去重 → 聚类成事件 → 重要度打分 → 选证据             │
│  产出：events 表 + 每日 evidence bundle              │
└──────────────────────┬───────────────────────────────┘
                       ▼  task.json（不可变 + input_hash）
┌─ L2 推理层（flash-1017 via 千问 Token Plan）─────────┐
│  读证据 → 叙事线归并 → 因果链 → 传导 → 情景          │
│  产出：严格 JSON（schema 校验后入库）                │
└──────────────────────┬───────────────────────────────┘
                       ▼  校验后单事务入库
┌─ L3 展示层（Flask + 前端）───────────────────────────┐
│  叙事线时间轴 / 因果链图 / 情景分歧 / 推演复盘        │
└──────────────────────────────────────────────────────┘
```

**分层理由**：L1 把「哪些新闻重要」这个可解释的判断留在代码里，模型只负责「这意味着什么」。避免模型在 842 条噪声里自由发挥，也让每次推理的输入可审计、可复现。

### L1 确定性层（新增 `pipeline/intel_events.py`）

职责与算法（全部无需模型）：

1. **去重**
   - 精确：`id` 已天然去重
   - 近似：标题规范化（小写、去标点、数字保留）后 SimHash / 字符 3-gram Jaccard ≥ 0.85 视为同一事件
   - 双语：同 `storyPath` 或标题高相似 + 时间差 < 2h → 合并为一个 event，保留两种语言标题

2. **聚类成事件**
   - 键：`(规范化标题簇, 符号集合交集, ±6h 时间桶)`
   - 一个 event 聚合 1..N 条 raw_news，保留 `member_ids`

3. **重要度打分**（可解释的加权，写入 `score_breakdown`）
   ```
   score = 3.0 * is_urgent(urgency==1)
         + 1.5 * log(1 + member_count)        # 多家报道 = 重要
         + 1.2 * provider_tier                # Reuters/DowJones=1.0, 其他=0.5
         + 1.0 * has_symbols                  # 可传导
         + 0.8 * symbol_breadth               # 涉及多个标的
         + 0.5 * body_length_bucket           # 有实质内容
         - 1.0 * is_pure_price_recap          # 「X 涨 Y%」类复盘降权
   ```
   权重写在配置里，**每个 event 的分项得分都存库**，便于回看「为什么它被选中」。

4. **选证据**：按 score 取 Top-N（默认 40，上限 60），并强制配额：
   - 至少覆盖 3 个不同 market
   - 至少 2 条 `urgency=1`（若存在）
   - 单一 provider 不超过 40%（避免来源集中）
   - 每条正文截断到 1,200 字符（保头尾）

5. **断档检测**：计算 `data_gap`，若最新证据距 cutoff > 24h 则 `is_stale=true`，并在 packet 里显式写明「不得据此判断当前状态」。
   实测存在**两段**历史断档（09-07→09-29、10-09→11-24），因此 packet 还需带
   `coverage_gaps` 列表；任何跨越断档的「连续性」结论都必须被拒绝。

### L2 推理层（`pipeline/intel_narrative.py`）

保留「任务包 → 结果 → 校验入库」的可审计边界，但**推理由网站直接发起**：

- `prepare`：L1 跑完 → 写 `data/intel_jobs/<run_id>/task.json`（含 `input_hash`、证据、断档信息）
- `reason`：调 flash-1017（`enable_thinking: true`, `reasoning_effort: high`, `max_tokens: 8192`）
  → 落盘 `result.json`（原始回答留档，便于复查）
- `commit`：校验 → 单事务入库 → 写 receipt

三步可分别执行，也可由 scheduler 串起来。**task/result 都落盘**，所以即使模型输出有问题，
也能离线复现同一输入，不必重新抓取。

**校验必须拒绝**：hash 不符、引用了不存在的 news_id/event_id、时间倒流、情景概率不归一
（±0.01）、缺 trigger_conditions/falsifiers、超出 schema 字段、JSON 无法解析。

**失败处理**：模型超时/返回非 JSON → 标记 run failed 并保留原始响应，**绝不写入半成品**。

### L3 展示层

新增 `/intel` 页面（替代已删的 `/timeline`）。四个视图：

1. **叙事线**（主视图）：每条 thread 一张卡，显示阶段、最新进展、涉及标的、下次验证点
2. **因果链**：`触发事件 → 机制 → 受影响标的 → 二阶效应`，每一环挂真实 news_id
3. **情景分歧**：2-3 个互斥情景 + 各自概率 + **触发条件** + 反证信号
4. **推演复盘**：到期情景的实际验证结果（这是新版最重要的差异化功能）

## 4. 数据模型（新增 4 张表）

```sql
-- L1 产出：事件（确定性，可重算）
intel_events(
  event_id TEXT PK, first_seen INT, last_seen INT,
  title_norm TEXT, title_en TEXT, title_zh TEXT,
  member_ids TEXT,          -- JSON: raw_news.id 列表
  symbols TEXT, markets TEXT, countries TEXT,
  providers TEXT, urgency_max INT,
  score REAL, score_breakdown TEXT,   -- JSON: 各分项，可解释
  is_selected INT,          -- 是否进入当日证据包
  run_id TEXT
)

-- L2 产出：叙事线（跨日延续）
intel_threads(
  thread_id TEXT PK, slug TEXT, title TEXT,
  status TEXT,              -- emerging / developing / resolving / dormant
  first_run_id TEXT, last_run_id TEXT,
  created_at INT, updated_at INT,
  summary TEXT, mechanism TEXT,
  affected_symbols TEXT,    -- JSON: [{symbol, direction, channel, confidence}]
  watch_points TEXT         -- JSON: 下次要观察什么
)

-- L2 产出：因果链环节
intel_links(
  link_id INTEGER PK, thread_id TEXT, run_id TEXT,
  seq INT,                  -- 链条顺序
  kind TEXT,                -- trigger / mechanism / impact / second_order
  claim TEXT,
  evidence_news_ids TEXT,   -- JSON: 必须非空且真实存在
  confidence REAL,
  UNIQUE(thread_id, run_id, seq)
)

-- L2 产出：情景 + 复盘（可证伪）
intel_scenarios(
  scenario_id INTEGER PK, thread_id TEXT, run_id TEXT,
  label TEXT, probability REAL,
  narrative TEXT,
  trigger_conditions TEXT,  -- JSON: 什么发生了就算这个情景成立
  falsifiers TEXT,          -- JSON: 什么发生了就推翻它
  due_date TEXT,            -- 何时该验证
  outcome TEXT,             -- pending / confirmed / refuted / expired
  outcome_note TEXT, resolved_at INT
)
```

**幂等**：`(thread_id, run_id)` 唯一；重跑同一 run 不产生重复链条。
**append-only**：叙事线的历史版本靠 `run_id` 区分，不覆盖旧记录。

## 5. Prompt 硬规则（继承 + 新增）

继承旧版两条（AGENTS.md §3.2/§3.3 已保留）：

1. 每条新闻带 `[绝对时间 · 相对时间]`，数字必须锚定到该数字出现的新闻时间
2. 历史 context 按**新闻时间**排序，不按生成时间

新增四条（针对「推演」的特有风险）：

3. **每个 claim 必须挂 evidence_news_ids**，无证据的环节直接拒收
4. **情景必须可证伪**：`trigger_conditions` 与 `falsifiers` 都不能为空，且必须是可观测的具体事件（不接受「市场情绪转好」这类不可验证表述）
5. **概率归一**：同一 thread 的情景概率和为 1.0（±0.01）
6. **断档禁令**：`data_gap.is_stale=true` 时，禁止输出「当前」「目前」类断言，只能做历史机制解释

## 6. 与现有系统的边界

- **只读 `raw_news`**，绝不写入或删除
- 不复用已删除的 `period_insights` / `global_narratives` 表名与协议
- `MINIMAX_*` 配置保留但**不使用**（key 已失效）
- 新增千问 Token Plan 配置：key 从 `~/.dsh/.credentials.yaml` 读取，**不复制进项目 `.env`**（避免密钥散落）
- 调度：`scheduler.py` 现在只做新闻轮询；情报任务可挂在其上（每日一次），也可手动触发
- 数据断档在 UI 上显式标注，不做插值、不伪造连续性

## 7. 分期实施建议

| 期 | 内容 | 可独立验证 |
|---|---|---|
| **P1** | L1 确定性层 + `intel_events` 表 + `/api/intel/events` | 不依赖模型，可先看「事件聚类与打分是否合理」 |
| **P2** | flash-1017 客户端 + 任务包/结果协议 + schema + commit 校验 | 已实测通道可用，可直接接真实推理 |
| **P3** | `/intel` 页面（叙事线 + 因果链视图） | 有真实 result 后看展示 |
| **P4** | 情景复盘闭环（到期自动标 expired，判定 confirmed/refuted） | 需要时间积累 |
| **C1** | 内置宏观日历 + `intel_schedule` 表 + `/calendar` 页面 | 不依赖模型，可独立上线 |
| **C2** | 新闻抽取日程（flash-1017）+ 双源合并去重 | 已实测抽取质量达标 |
| **C3** | 日历 ↔ 叙事线双向关联 + 验证点视图 | 依赖 P3 与 C1 都完成 |

**建议顺序：P1 → C1 → P2 → C2 → P3 → C3 → P4**

- **P1 优先**：零成本、完全可解释，能立刻暴露「聚类粒度对不对、打分权重合不合理」
  这类最关键的设计问题。如果 P1 的事件质量不行，后面接再强的模型也没用。
- **C1 紧随其后**：内置日历同样零模型成本，且能**独立提供价值**——即使推演还没做好，
  「未来两周有哪些重要事项」本身就有用。
- C2 的抽取能力已实测达标（8/8 事件日期与引用正确），风险低。

## 8. 重要事项时间表（`/calendar`）

### 8.1 为什么需要内置日历

实测（近 7 天 860 条新闻）：

| 项 | 实测值 |
|---|---|
| 带前瞻线索（将于/定于/scheduled/will） | **19 条（2.2%）** |
| 期权到期/听证/升级/维护类 | 11 条 |
| 宏观新闻形态 | 绝大多数是**已发生的结果**（"GDP Shrinks"、"PMI Holds"），不是未来日程 |

**结论**：纯新闻抽取撑不起日历——定期宏观数据（FOMC、CPI、非农）在发布前往往没有
预告新闻，只有结果新闻。因此采用**内置宏观日历 + 新闻抽取**双源合并。

### 8.2 双源设计

```text
源 A：内置宏观日历（config/macro_calendar.py，可维护）
  FOMC 议息 / 美国 CPI·PCE·非农 / 各国央行决议 / GDP·PMI 发布窗口
  → 稳定、可预期、不依赖新闻
        ↓
源 B：新闻抽取（flash-1017，已实测）
  期权到期 / 财报 / 听证会 / 链上升级 / ETF 纳入 / 解禁
  → 补突发事件与长尾
        ↓
   合并去重 → intel_schedule 表 → /calendar
```

**源 A 的维护方式**：纯 Python 数据结构，按年维护。每条含
`(名称, 类别, 日期或规则, 重要性, 影响标的, 时区)`。
支持两种日期表达：
- 固定日期：`2026-12-18`
- 规则：「每月第一个周五」（非农）、「每 6 周一次」（FOMC，需显式列出会议日）

> ⚠️ 内置日历必须标注 `as_of`（最后核对日期）。宏观日程会改期，
> 过期未核对的条目在 UI 上要显示「待核实」而不是假装准确。

### 8.3 新闻抽取实测（2026-11-26）

用 flash-1017 从 10 条真实新闻抽取，**18.2 秒 / 3,138 token**，产出 8 个事件：

| 日期 | 精度 | 重要性 | 类别 | 事件 |
|---|---|---|---|---|
| 2026-11-27 | day | high | crypto | 比特币和以太坊期权到期交割（76 亿美元） |
| 2026-12-05 | hour | medium | corporate | Coinbase 系统升级暂停交易 |
| 2026-12-04 | day | medium | crypto | Pumpfun 收取 block0 费用 |
| 2026-12-01 | approx | medium | crypto | 富兰克林加密指数 ETF 纳入 HYPE |
| 2027-01-25 | day | medium | policy | USTR 关税调查听证会 |
| 2026-12-08 | day | medium | crypto | Stargate V2 停止支持 5 条链 |

**质量核验**：
- `source_news_id` **全部真实存在** ✅
- 相对日期换算正确：「本周五」（发布于周四 11-26）→ **2026-11-27** ✅
- 精度分级合理：明确到小时 / 只到日 / 约莫（approx）三档 ✅

### 8.4 数据模型

```sql
intel_schedule(
  schedule_id TEXT PK,
  title TEXT,
  scheduled_at INT,          -- unix ts（Asia/Shanghai 基准）
  time_precision TEXT,       -- hour | day | approx | rule
  category TEXT,             -- macro | corporate | crypto | policy | market_ops
  importance TEXT,           -- high | medium | low
  origin TEXT,               -- builtin | news_extracted
  source_news_id TEXT,       -- origin=news_extracted 时必填且必须真实
  affected_symbols TEXT,     -- JSON
  related_thread_ids TEXT,   -- JSON: 关联的叙事线（双向关联）
  is_verification_point INT, -- 是否为某情景的验证点
  note TEXT,
  as_of INT,                 -- 内置条目的最后核对时间
  needs_review INT,          -- 内置条目超期未核对 → 1
  run_id TEXT,
  UNIQUE(title, scheduled_at, origin)
)
```

**去重**：同一事件可能同时来自内置日历和新闻（如 CPI 发布）。
按 `(规范化标题, 日期)` 合并，**保留内置条目的权威性 + 新闻条目的证据链接**。

### 8.5 页面视图

1. **未来 14 天时间轴**（默认）：按日分组，高重要性置顶，标注倒计时
2. **按类别筛选**：macro / corporate / crypto / policy / market_ops
3. **验证点视图**：只看 `is_verification_point=1` 的条目，每条显示
   「关联叙事线 → 哪个情景 → 触发条件」
4. **已过期折叠**：过去的事件默认收起，但保留（可用于复盘「当时预期 vs 实际」）

### 8.6 与叙事推演的双向关联

- 日历 → 推演：每个日程项显示「这是『通胀黏性』叙事线的分歧揭晓时刻」
- 推演 → 日历：情景的 `trigger_conditions` 若含可定日期事件，自动挂到对应日程
- **复盘闭环**：日程到期后，该情景进入待判定状态（见 §7 P4）

### 8.7 硬规则

1. **不编造日期**：新闻里没有明确时间线索的，不抽；内置日历没有的，不猜
2. **相对日期必须按新闻发布日换算**，不按当前日（否则旧闻会算错）
3. **approx 必须显式标注**，UI 上不能显示成确定日期
4. **内置条目超期未核对 → 标 needs_review**，不假装准确
5. 抽取结果的 `source_news_id` 必须真实存在，否则整条拒收

## 9. 待你确认的开放问题

1. **叙事线粒度**：一条 thread 是「美联储降息路径」这种宏观主题，还是「英伟达财报超预期」这种具体事件链？前者跨月延续，后者几天就结束。
2. **每日 run 数量**：一天一次（深度）还是每 6h 一次（时效）？日频更省算力，但突发事件会滞后。
3. **情景概率**：要不要模型给数值概率？给了可复盘校准，但模型的概率往往过度自信。替代方案是只给「基准/上行/下行」三档定性。
4. **复盘判定**：到期情景由谁判 confirmed/refuted——人工点按钮，还是下一次 agent run 自动判？
5. **P1 的事件窗口**：固定 48h 滚动，还是按自然日切？

### 时间表相关

6. **内置日历覆盖范围**：只要美国 + 中国 + 欧元区 + 日本，还是把主要新兴市场
   （印度/巴西/韩国等）也纳入？前者约 60 条/年，后者 200+ 条/年。
7. **日历维护责任**：宏观日程改期时，由你手工更新 `config/macro_calendar.py`，
   还是让 agent 定期从新闻里核对并提示差异？
8. **默认视窗**：未来 14 天，还是 7 天 / 30 天？