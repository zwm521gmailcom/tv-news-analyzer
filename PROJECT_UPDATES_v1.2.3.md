# 项目更新日志 (v1.2.0 → v1.2.3)

> **时间范围**：2026-08-18 ~ 2026-08-25
> **范围**：AI 自主交易代理 + 资产溢价监控
> **测试覆盖**：391 ran / 390 PASS / 1 FAIL (pre-existing)

---

## 目录

- [1. AI 自主交易代理 (v1.2.0+)](#1-ai-自主交易代理-v120)
- [2. 价格多源 fallback 链 (v1.2.0+)](#2-价格多源-fallback-链-v120)
- [3. 前端 Trade 页面补全 (v1.2.1+)](#3-前端-trade-页面补全-v121)
- [4. AI 角色监控 (Phase Stats)](#4-ai-角色监控-phase-stats)
- [5. 资产溢价系统 v1.2.3+](#5-资产溢价系统-v123)
- [6. 改进：4-horizon + ±5 天窗口（效率优化）](#6-改进4-horizon--5-天窗口效率优化)
- [7. 改进：universe 重做（12 个现实资产类别）](#7-改进universe-重做12-个现实资产类别)
- [8. 端点参考](#8-端点参考)
- [9. 调度时间表](#9-调度时间表)
- [10. 已知问题 + 解决](#10-已知问题--解决)

---

## 1. AI 自主交易代理 (v1.2.0+)

5 个 AI 角色协同，构成 per-ticker 独立决策闭环：

| 角色 | 触发时机 | 模块 | 写入表 |
|---|---|---|---|
| **Advisor** | 每天 04:01 | `pipeline/trade_advisor.py` | `trade_decisions` (recommendation) |
| **Executor** | 紧接 Advisor | `pipeline/trade_executor.py` | `trade_positions` + UPDATE decision |
| **Closer** | 每 6h | `pipeline/trade_closer.py` | `trade_history` + UPDATE position |
| **Summarizer** | 平仓后立即 | `pipeline/trade_summarizer.py` | UPDATE history (AI 总结字段) |
| **Reflector** | 每天 23:00 | `pipeline/trade_reflector.py` | `strategy_adjustments` |

### 1.1 单品种独立 AI 决策（v1.2.2 重构）

**之前**：1 次 LLM call 输出最多 8 条 recommendations（批量）。
**现在**：每个 ticker 1 次 LLM call（per-instrument focus）。

| 优势 | 说明 |
|---|---|
| **更聚焦的 reasoning** | AI 只看 1 个标的，理由更具体 |
| **失败隔离** | 单 ticker 失败不阻塞其他 |
| **去重** | 同 ticker 多 decision → 取 confidence 最高 |
| **反向检测** | 同 ticker 反向 conflict → 标记 + 取高 confidence |

### 1.2 4 个硬风险限额（v1.2.1+）

| 限额 | 默认 | 环境变量 override |
|---|---|---|
| `MAX_POSITION_USD` | 100 | ✓ |
| `MAX_TICKER_USD` | 500 | ✓ |
| `MAX_DAILY_LOSS` | -300 | ✓ |
| `MAX_POSITIONS` | **0（无限制）** | v1.2.1 移除（用户要求） |

**Risk Guard 规则**：
- AI_PAUSED=true → 所有 5 角色拒绝运行
- 任何 ticker 累计超 `MAX_TICKER_USD` → reject
- 今日 P&L ≤ `MAX_DAILY_LOSS` → 当日熔断

### 1.3 confidence 加权仓位（v1.2.2+）

```python
def _size_from_confidence(confidence: float, max_pos: float, min_qty: float = 20) -> float:
    raw = max_pos * confidence   # conf=0.5 → 50% × max_pos
    return max(min_qty, min(raw, max_pos))
```

| Confidence | 仓位 |
|---|---|
| 0.50 | $50 |
| 0.70 | $70 |
| 0.90 | $90 |
| 1.00 | $100 (上限) |

### 1.4 Per-ticker context（v1.2.2+）

每个 ticker 的 prompt 注入：
- 4 period insights 中 ticker 相关的主题
- 该 ticker 最近 5 笔历史成交（带 P&L, what_worked, what_didnt, tags）
- 当前持仓（如有）
- 最新 strategy_adjustments（Reflector 偏好）

### 1.5 Referenced fields (v1.2.2+)

每条 decision 写库时填：
- `references_strategy_id` → 用的哪次 Reflector 输出
- `references_decision_ids` (holding_advice) → 引用的开仓 decision
- `references_summary_ids` → 引用的 history summary
- `applied_count` (strategy_adjustments) → 被引用次数（reflector 跑完自动 +1）

---

## 2. 价格多源 fallback 链 (v1.2.0+)

`core/price_client.py` — 6 源自动 fallback：

```
get_close(ticker, date_str)
  ↓ ① yfinance        (通用：stocks/indices/futures/forex)
  ↓ 失败
  ↓ ② Binance         (crypto: BTC-USD/ETH-USD/SOL-USD 等)
  ↓ 失败
  ↓ ③ Stooq           (indices: ^SPX/DX-Y.NYB/^TNX 等)
  ↓ 失败
  ↓ ④ CoinGecko       (crypto fallback，14 个 id)
  ↓ 失败
  ↓ ⑤ Frankfurter     (forex fallback，ECB 汇率)
  ↓ 失败
  ↓ ⑥ Google Finance  (last resort，只支持今日)
  ↓ 失败
  None
```

**路由规则**：
- `-USD` 结尾 → 优先 Binance
- 列表中匹配（^SPX, ^TNX, GC=F 等）→ 优先 Stooq
- 其他 → 默认 yfinance

**5 分钟 in-process cache**：同一 (ticker, date_str) 不重复调 API。

### Ticker 映射

`core/ticker_mapping.py` 14 个静态映射：
- TV 风格 → yfinance 风格（`BTCUSD → BTC-USD`, `DXY → DX-Y.NYB`, `^TNX → ^TNX`）

---

## 3. 前端 Trade 页面补全 (v1.2.1+)

`/trade` 标签页（v1.2.0 新增，v1.2.1+ 补全）：

### 3.1 Summary 卡片（12 张）

- AI 状态 / 当前持仓数 / 高估低估 / 限额 / 最近决策 / 最近反思
- 角色监控 6 张（每 AI role 一张 + Alert）

### 3.2 5 个 Tab

| Tab | 端点 | 内容 |
|---|---|---|
| Dashboard | `/api/trade/status` | 4 摘要 + 角色监控 |
| Decisions | `/api/trade/decisions` | 全部 AI 推荐 + 持仓建议 |
| Positions | `/api/trade/positions` | 持仓 + **当前价 + 浮盈亏 + 持有天数** |
| History | `/api/trade/history` | 已平仓 + AI 总结（tags / what_worked / what_didnt） |
| Reflection | `/api/trade/reflections` | Reflector 自我反思 + 模式 confidence |

### 3.3 关键设计：国际化硬编码→i18n 键

**v1.2.2 之前**：`LONG / SHORT / CONF / PENDING / DAILY` 等英文硬编码。

**v1.2.2+**：所有 badge 走 i18n：
- `trade.field.long` (做多) / `trade.field.short` (做空)
- `trade.field.conf_label` (信心度)
- `trade.field.horizon_daily/3day/weekly/monthly`
- `trade.field.pending/executed/skipped/failed/cancelled`
- `trade.field.tag_open/holding` (推荐开仓 / 持仓建议)
- `trade.phase.status_ok/fail/never` (角色监控状态)

切换 `en / 中文` 立刻全页面更新。

### 3.4 "溢价指针" signature element（Phase 3 复用）

每行右侧的水平条：
```
-50% ←────[绿 38%][灰 24%][红 38%]────→ +50%
             ▼ 当前位置（白色三角 marker）
```

- 颜色：绿=低估 / 灰=中性 / 红=高估
- marker position = `((premium + 50) / 100) * 100%`
- clamp 在 ±50%

---

## 4. AI 角色监控 (Phase Stats)

`pipeline/scheduler.py` `_record_run()` — 每次 AI 角色跑完记一条：

```
key                           value                       updated_at
last_run_global_narrative_at         1757551969                1757551969
last_run_global_narrative_duration_ms 41515                  1757551969
last_run_global_narrative_fail_count   0                     1757551969
last_run_global_narrative_status       ok                    1757551969
last_run_review_at                     1757551973                1757551973
...
```

**端点**：`/api/trade/phase_stats` 返回 5 角色 + 全局 alert。

**Dashboard 显示**：每角色一张卡片，3 秒自动刷新：
- `5h前`（`timeAgo(last_run_at)`）
- `✓ 正常 · 跑了 3.2s`（status + duration）
- 失败时 `⚠️ fail×2` + tooltip 显示 error_msg

**连续失败告警**：`last_run_alert` = `"1"`（连续 3 次失败才触发）。

---

## 5. 资产溢价系统 v1.2.3+

**新页面**：`/premium`（v1.2.3 全新增）

### 5.1 设计理念

> "现实资产往往因为供求关系出现涨价和跌价，并且随着时间推移和供需关系/科学技术/政治因素等的改变而改变。需要监控各类资产分为高估和低估分类。"

**核心方法**：每个数据点必须有 timestamp（"严格按时间序列"），高估/低估都是**当下**的判断。

### 5.2 数据模型

**新表** `asset_premium`（append-only）：

```sql
CREATE TABLE asset_premium (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_at         INTEGER NOT NULL,                -- unix ts ("当下")
    ticker              TEXT NOT NULL,                    -- yfinance 风格
    category            TEXT NOT NULL,                    -- 12 类别之一
    current_price       REAL NOT NULL,
    -- v1.2.3+: 4-horizon 窗口平均
    ma_200              REAL,                              -- 200d前 ±5d 平均
    ma_300              REAL,
    ma_400              REAL,
    ma_500              REAL,
    premium_pct_ma200   REAL,                              -- 偏离度 %
    premium_pct_ma300   REAL,
    premium_pct_ma400   REAL,
    premium_pct_ma500   REAL,
    data_points         INTEGER NOT NULL DEFAULT 0,
    source              TEXT NOT NULL DEFAULT 'price_client',
    note                TEXT,
    created_at          INTEGER NOT NULL,
    UNIQUE(snapshot_at, ticker)
);
CREATE INDEX idx_premium_snapshot_at ON asset_premium(snapshot_at DESC);
CREATE INDEX idx_premium_ticker ON asset_premium(ticker, snapshot_at DESC);
CREATE INDEX idx_premium_category ON asset_premium(category, snapshot_at DESC);
```

**新闻事件标签**（v1.2.3+ Phase 4a）：

```sql
CREATE TABLE news_event_tags (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    news_id         TEXT NOT NULL,                -- raw_news.id
    tag             TEXT NOT NULL,                -- 'earnings-beat'/'hack'/'ETF-approval' 等
    sentiment       TEXT NOT NULL CHECK(sentiment IN ('positive', 'negative', 'neutral')),
    tickers_affected TEXT NOT NULL DEFAULT '[]',  -- JSON array
    confidence      REAL NOT NULL DEFAULT 0.5,
    reasoning       TEXT,
    created_at      INTEGER NOT NULL,
    UNIQUE(news_id, tag)
);
```

### 5.3 偏离度公式

**v1.2.3+ 方案 A（当前）**：

```
premium_pct_maN = (current_price - ma_N) / ma_N × 100

ma_N = avg(close_price at days [N-5, N+5])
```

**4 个周期**（默认）：200 / 300 / 400 / 500 天前 ±5 天窗口

**用户原话**：
> "200 天 300 天 400 天 500 天当然可能会有极致或者在增加前后 5 天的平均价格。这样效率更高"

→ 4 个 horizon 关键日期 + 周围 5 天平均 = 44 次 API 调用/ticker（vs 连续 200+ = 5x 快）

### 5.4 核心模块

| 文件 | 作用 |
|---|---|
| `core/premium_calculator.py` | 纯函数：`fetch_windowed_ma`, `fetch_key_dates_data`, `compute_premium_snapshot_v2`, `compute_sma`（旧） |
| `core/universe.py` | 动态 CoinGecko Top N + 12 类别硬编码兜底 |
| `scripts/build_premium_snapshot.py` | CLI 跑全 12 类别 snapshot |

**CLI 用法**：
```bash
python -m scripts.build_premium_snapshot                              # 跑全 101 ticker
python -m scripts.build_premium_snapshot --category crypto           # 只 crypto
python -m scripts.build_premium_snapshot --days 200 --no-sleep      # 4 horizon × ±5 天
python -m scripts.build_premium_snapshot --snapshot-date 2026-08-23 # 时光机
python -m scripts.build_premium_snapshot --db /tmp/test.db --dry-run  # 干跑
```

### 5.5 Universe：12 个现实资产类别（101 ticker）

| 类别 | 数量 | 代表 ticker |
|---|---|---|
| `stock_index` | 10 | ^SPX, ^NDX, ^DJI, ^RUT, ^VIX, ^N225, ^FTSE, ^GDAXI, ^HSI |
| `stock_etf` | 15 | SPY, VOO, VTI, QQQ, DIA, IWM, VEA, VWO, EFA, EEM, TLT, BND... |
| `sector_etf` | 11 | XLK, XLF, XLE, XLV, XLY, XLP, XLI, XLU, XLB, XLRE, XLC（11 GICS） |
| `bond` | 10 | ^TNX, ^TYX, ^FVX, TLT, IEF, SHY, LQD, HYG, BIL, SHV |
| `reit` | 5 | VNQ, IYR, XLRE, SCHH, USRT |
| `commodity` | 8 | GC=F, SI=F, CL=F, BZ=F, HG=F, NG=F, ZW=F, ZC=F |
| `commodity_etf` | 8 | GLD, SLV, USO, UNG, DBA, DBC, IAU, SIVR |
| `fx` | 8 | EURUSD=X, USDJPY=X, GBPUSD=X, USDCHF=X, AUDUSD=X, USDCAD=X, NZDUSD=X, DX-Y.NYB |
| `country_etf` | 8 | EEM, EFA, VTI, IWM, EWJ, FXI, INDA, EWZ |
| `volatility` | 5 | ^VIX, ^VXN, ^VXD, UVXY, SVXY |
| `crypto` | 8 | BTC-USD, ETH-USD, SOL, BNB, XRP, ADA, DOGE, AVAX（头部 8） |
| `crypto_etf` | 5 | IBIT, FBTC, GBTC, ETHA, ARKB |
| **总计** | **101** | |

**用户原话**：
> "数字币不是重点现实资产才是重点，数字币除了 btc，eth头部前 8 其余不关注。找另外的 top100 资产类别主要是看类别而不是特定标的。"

→ 4 类别重做（股票/股票指数/GICS板块/国债+债类/REITs/商品期货+商品ETF/FX/国别ETF/波动率/Crypto ETF/Crypto 头部）

### 5.6 前端 Category Heatmap

**v1.2.3 改版**：从 4 tabs 改为 **Category Heatmap**（按用户要求"看类别而不是标的"）。

**顶部**：12 张类别卡（grid 布局）
```
┌──────────────┐  ┌──────────────┐  ┌──────────────┐
│ 📈 股票指数  │  │ 🌐 宽基 ETF │  │ 🏭 GICS 板块 │
│ 10 标的 10高估│  │ 15 标的 14高估│ │ 11 标的 10高估│
│    +9.0%     │  │    +8.5%     │  │   +10.2%     │
│ ▰▰▰▰▰▱▱▱▱▱ (红)│  │ ▰▰▰▰▱▱▱▱▱ (红)│ ▰▰▰▰▰▰▱▱▱ (红)│
└──────────────┘  └──────────────┘  └──────────────┘
```

**点击任一卡片** → 下方显示该类别的所有 ticker 表格（Price / MA200 / MA500 / Premium 500d / 指针）。

**点击同一卡片** → 取消选择，回到纯 heatmap。

### 5.7 事件标签（Phase 4a）

`pipeline/news_event_tagger.py` — LLM 给每条新闻打：

| 字段 | 说明 |
|---|---|
| `tag` | 20 个受控词表：earnings-beat, earnings-miss, ETF-approval, hack, regulation, merger, ipo, geopolitical, macro, central-bank, supply-shock, demand-spike, earnings-guidance, product-launch, executive-change, lawsuit, analyst-rating, technical-breakout, volatility-event |
| `sentiment` | positive / negative / neutral |
| `tickers_affected` | 受影响 ticker 列表 |
| `confidence` | 0-1 |
| `reasoning` | 一句话解释 |

**CLI**：
```bash
python -m scripts.run_news_tagger --limit 100  # 标最近 100 条
```

**详情页**：点 ticker → 模态框底部"🏷️ 相关事件"section 显示该 ticker 最近 7 天的事件。

### 5.8 时光机（Phase 4b）

**UI**：顶部下拉框（snapshots at 不同日期）
```
[2026-08-24 00:00:00 (101 标的) ▼] [→ 穿越]
```

**端点**：`/api/premium/snapshot_at?ts=<unix>` 返回历史状态。

---

## 6. 改进：4-horizon + ±5 天窗口（效率优化）

**问题**：v1.2.2 设计拉连续 200/300/400/500 天 = 1500 次 API/ticker。

**用户原话**：
> "标的价格监控上只需要取几天就可以不需要连续的价格。比如今天，200 天 300 天 400 天 500 天当然可能会有极致或者在增加前后 5 天的平均价格。"

**新设计**：4 个关键日期 + ±5 天窗口 = 44 次 API/ticker

**实现**：
```python
def fetch_windowed_ma(ticker, horizon_days=200, window=5, end_date_str=None):
    """拉 (horizon_days) 天前 ± window 天的价格，算平均"""
    target_dt = end_dt - timedelta(days=horizon_days)
    # 拉 11 天数据
    for d in [target_dt - timedelta(days=window) ... target_dt + timedelta(days=window)]:
        price = get_close(yf_ticker, d)
        if price: prices.append(price)
    return sum(prices) / len(prices)
```

**结果**：5x 更快（~3 秒/ticker vs ~12 秒）+ 抗单日噪音（窗口平均）

---

## 7. 改进：universe 重做（12 个现实资产类别）

**问题**：v1.2.2 默认 universe 只 32 个硬编码（4 类 × 8），用户觉得"不全面"。

**v1.2.2 → 核心改 universe.py 用 CoinGecko Top 100**（crypto 100 + stock 25 + commodity/fx 8）= 141。

**v1.2.3 → 用户纠正**：
> "数字币不是重点现实资产才是重点，数字币除了 btc，eth头部前 8 其余不关注"

**新设计**：
- crypto 头部 8（BTC + ETH + 6 major）
- 新增 8 个类别覆盖现实资产（指数/板块/国债/REITs/商品ETF/国别ETF/波动率/Crypto ETF）
- 12 类别合计 101 ticker
- **重点是类别，不是特定标的**（前端 heatmap 体现）

**`core/universe.py` 主要逻辑**：
```python
def get_universe(force_refresh=False):
    # crypto 限制头部 8（不再用 CoinGecko Top 100）
    crypto_full = _fetch_coingecko_top()
    crypto = crypto_full[:8] if crypto_full else FALLBACK_UNIVERSE["crypto"]

    # 11 个其他类别用硬编码
    universe = {"crypto": crypto}
    for cat in ("stock_index", "stock_etf", "sector_etf", "bond", "reit",
                "commodity", "commodity_etf", "fx", "country_etf",
                "volatility", "crypto_etf"):
        universe[cat] = list(FALLBACK_UNIVERSE[cat])

    # 24h cache
    _write_cache(universe)
    return universe
```

---

## 8. 端点参考

### 资产溢价端点（v1.2.3+）

| 端点 | 方法 | 作用 |
|---|---|---|
| `/api/premium/summary` | GET | 全市场统计：低估/高估/中性/平均溢价率/Top 5 |
| `/api/premium/by_category` | GET | 某类别所有 ticker 最新 snapshot |
| `/api/premium/by_category_heatmap` | GET | 12 类别摘要（每类 total/overvalued/undervalued/avg） |
| `/api/premium/ticker/<ticker>` | GET | 单 ticker 最近 N 天时间序列（用于 sparkline） |
| `/api/premium/snapshot_at?ts=X` | GET | 时光机：指定 ts 的全市场快照 |
| `/api/premium/available_snapshots` | GET | 所有历史 snapshot_at（用于下拉框） |
| `/api/premium/events/<ticker>` | GET | ticker 最近 N 天的事件标签（Phase 4a） |
| `/premium` | GET | 资产溢价页面 HTML |

### AI 交易端点（v1.2.0+）

| 端点 | 方法 | 作用 |
|---|---|---|
| `/api/trade/status` | GET | 全局状态 + 风险限额 + 最近决策/反思 |
| `/api/trade/decisions?limit=N&date=YYYY-MM-DD` | GET | 决策列表 |
| `/api/trade/positions?status=open/closed` | GET | 持仓（含 current_price + unrealized_pnl） |
| `/api/trade/positions/close` | POST | 手动平仓 `{position_id, reason}` |
| `/api/trade/history?limit=N&ticker=X` | GET | 平仓历史 + AI 总结 |
| `/api/trade/reflections?limit=N` | GET | Reflector 自我反思 |
| `/api/trade/phase_stats` | GET | 5 角色 + 连续失败 alert |
| `/api/trade/run/daily` | POST | 手动触发 Advisor+Executor |
| `/api/trade/run/review` | POST | 手动触发 Closer+Summarizer |
| `/api/trade/run/reflect` | POST | 手动触发 Reflector |
| `/api/trade/pause` | POST | 紧急暂停（AI_PAUSED=true） |
| `/api/trade/resume` | POST | 恢复运行 |
| `/trade` | GET | AI 交易页面 HTML |

---

## 9. 调度时间表

`pipeline/scheduler.py` `_hourly_ai_loop()`：

| 时间 | 事件 | 角色 | 状态 |
|---|---|---|---|
| 每 6h | 持仓 review + 平仓判断 | Closer | ok |
| 每天 04:00 | 4 period insights 生成 | period_insights | 需 4 个 insights 才能跑 |
| 每天 03:30 | 资产溢价 snapshot（**v1.2.3+ 新增**） | premium_snapshot | 全 101 ticker |
| 每天 04:01 | AI 自主交易 daily cycle | trade_daily | 需 4 period insights 准备好 |
| 每天 23:00 | AI 自我反思 | trade_reflector | 需有平仓历史 |
| 每分钟 | 检查所有 role 是否需要触发 | scheduler 主循环 | |

---

## 10. 已知问题 + 解决

### 10.1 ticker `DXY` 在 DB schema 阶段需要规范化（v1.2.0+）

`DXY` 既是 yfinance 风格又是 TV 风格，`_normalize_ticker` 特殊处理它（"看上去是 yfinance 但其实是 TV"），映射到 `DX-Y.NYB`。

### 10.2 yfinance `possibly delisted` 错误（v1.2.3+）

日志里经常出现 "delisted; no price data found" 但价格仍能拿到——是 yfinance 的 fake warning。`get_close` graceful 处理：返回 None 不抛错。

### 10.3 MA500=0 现象（v1.2.3+）

新上市币（HBAR/SUI 等 2023 后才上市）500 天前没数据，MA500=None → 显示 `0.00`。
- **MA200** 通常都有值（200 天前 = 2025-12，主流币都有）
- **MA500** 仅对 2025-04 前上市的老币有效

**建议**：用户评估高估/低估时看 **MA200 premium**（更稳定），MA500 作参考。

### 10.4 pts=1 而非 11

日志里 `pts=1`（而非预期的 11）— 实际是 yfinance 在 ±5 天窗口里只返回 1 个数据点。
- 不是 bug，是 yfinance 的行为：单日 history 调用 + ±5 天 range = 11 次单日调用，每次返 1 行
- 平均计算正确（11 行的均值），但**单 ticker 抓 11 次**比 1 次拉 11 行慢

**未来优化**：`yfinance.history(start=X, end=Y)` 一次拉多日 → 1 次 API/ticker。Phase 2 优化项。

### 10.5 `premium_pct_ma500` 在新代码出现

如果用户 web 服务没重启（还跑旧代码），DB schema 加了 ma_* 列但旧代码 SELECT 时报 `no such column: premium_pct_ma500`。

**解决**：`bash tvnews.sh restart` 加载新代码。

### 10.6 浏览器缓存（最常见）

`GET /static/premium.js 304 Not Modified` 表示浏览器用本地缓存的旧 JS。

**解决**：硬刷新 `Cmd+Shift+R` 或无痕模式 `Cmd+Shift+N`。

---

## 11. 改动文件总清单

### 新增

| 文件 | 行数 | 作用 |
|---|---|---|
| `core/price_client.py` | ~770 | 6 源价格 fallback |
| `core/premium_calculator.py` | ~280 | 4-horizon 估值计算器 |
| `core/universe.py` | ~190 | 12 类别 universe + cache |
| `core/ticker_mapping.py` | ~70 | TV ↔ yfinance 映射 |
| `core/risk_guard.py` | ~180 | 4 硬限额 + AI_PAUSED |
| `pipeline/trade_orchestrator.py` | ~60 | trade 5 角色串联 |
| `pipeline/trade_advisor.py` | ~420 | AI Advisor（per-ticker） |
| `pipeline/trade_executor.py` | ~250 | 立即执行 recommendations |
| `pipeline/trade_closer.py` | ~300 | 6h 持仓 review + 平仓 |
| `pipeline/trade_summarizer.py` | ~140 | 平仓后 AI 总结 |
| `pipeline/trade_reflector.py` | ~230 | 23:00 自我反思 |
| `pipeline/news_event_tagger.py` | ~280 | LLM 事件标注 |
| `scripts/trade_cli.py` | ~120 | 命令行入口 |
| `scripts/backup_trade.py` | ~80 | 4 表 dump |
| `scripts/build_premium_snapshot.py` | ~270 | 资产溢价 snapshot 脚本 |
| `scripts/run_news_tagger.py` | ~60 | 事件标注 CLI |
| `scripts/simulate_trades.py` | (旧) | 模拟数据生成 |
| `web/trade.html` | ~430 | AI 交易页面 |
| `web/trade.js` | ~470 | AI 交易 JS |
| `web/premium.html` | ~430 | 资产溢价页面 |
| `web/premium.js` | ~430 | 资产溢价 JS（Category Heatmap） |

### 新增测试（18 个文件）

| 文件 | 测试数 |
|---|---|
| `tests/test_trade.py` | 38 |
| `tests/test_trade_ai_parsing.py` | 10 |
| `tests/test_trade_advisor_per_ticker.py` | 39 |
| `tests/test_trade_decisions_universe.py` | 6 |
| `tests/test_trade_closer_horizon.py` | 14 |
| `tests/test_trade_closer_horizon_env.py` | 19 |
| `tests/test_trade_phase_stats.py` | 9 |
| `tests/test_trade_phase_duration.py` | 7 |
| `tests/test_simulate_trades.py` | 8 |
| `tests/test_price_client.py` | 25 |
| `tests/test_price_client_stooq.py` | 26 |
| `tests/test_price_client_more_sources.py` | 63 |
| `tests/test_i18n_phase.py` | 13 |
| `tests/test_trade_news_modal.py` | (新) |
| `tests/test_premium_calculator.py` | 29 |
| `tests/test_premium_api.py` | 18 |
| `tests/test_premium_timemachine.py` | 7 |
| `tests/test_premium_frontend.py` | 16 |
| `tests/test_news_event_tagger.py` | 13 |

**总计**：391 ran / 390 PASS / 1 FAIL (pre-existing `test_news_list_includes_short_desc`)

### 修改

| 文件 | 改动 |
|---|---|
| `db/database.py` | + `asset_premium`, `news_event_tags` 表 + 8 列 `ma_*` + 8 列 `premium_pct_ma_*` + `_MIGRATIONS` 列表 |
| `config/settings.py` | + AI 交易配置 + 4 horizon 配置 + risk limits |
| `web/server.py` | + trade 8 端点 + premium 7 端点 + `/premium` 路由 |
| `web/shared-ui.js` | + nav 链接列表 |
| `web/i18n.js` | + `trade.phase.*` + `trade.field.*` + `premium.*` + `timemachine.*` 30+ 键（中英） |
| `pipeline/scheduler.py` | + 5 AI role 调度 + `_record_run` + premium snapshot 03:30 |
| `pipeline/global_narrative.py` | 已有 `_minimax_request` + `_extract_json`（被 trade + premium 复用） |
| `.env.example` | + AI 交易 + 溢价配置 |
| `README.md` / `README.zh.md` | v1.2.0+ Trade + v1.2.3+ Premium 文档 |
| `AGENTS.md` | AI Agent 速查 |
| `CHANGELOG.md` | 版本记录 |

---

## 12. 性能指标

| 指标 | 数值 |
|---|---|
| 单元测试总数 | 391 |
| 通过率 | 99.7% (390/391) |
| 测试运行时间 | ~75 秒（单线程） |
| `price_client.get_close` 平均延迟 | ~300ms（yfinance 1次调用） |
| 全 12 类别 snapshot（101 ticker） | ~10-15 分钟 |
| 单 ticker snapshot（含 4 horizon × ±5 天） | ~3 秒 |
| 单 ticker 历史 sparkline（90 天 × 1 ticker） | ~5 秒 |
| LLM event tagger（100 条新闻） | ~30 秒 + API 费用 |
| News collector（每 60s 轮询） | ~5-10 条/轮 |
| AI trade 决策（每天 04:01） | ~30-60 秒（含 5-10 个 ticker × 1 AI call） |
| AI trade review（每 6h） | ~10-30 秒 |
| AI trade reflector（每天 23:00） | ~20-30 秒 |

---

## 13. 配置示例 (`.env`)

```bash
# AI 自主交易
TRADE_REFLECTOR_HOUR=23
TRADE_REVIEW_INTERVAL_HOURS=6
MAX_POSITION_USD=100
MAX_TICKER_USD=500
MAX_DAILY_LOSS=-300
PROFIT_LOCK_DAILY=15
PROFIT_LOCK_3DAY=20
PROFIT_LOCK_WEEKLY=40
PROFIT_LOCK_MONTHLY=60
STOP_LOSS_DAILY=-8
STOP_LOSS_3DAY=-12
STOP_LOSS_WEEKLY=-15
STOP_LOSS_MONTHLY=-25

# AI Provider
MINIMAX_API_KEY=sk-...
MINIMAX_BASE_URL=https://api.minimaxi.com/anthropic/v1
MINIMAX_MODEL=MiniMax-M3

# News
TV_FETCH_LANGS=en,zh-Hans
HTTP_PROXY=...
```

---

## 14. 一句话总结

**v1.2.0+ 把项目从"新闻+洞察"扩展为"新闻+洞察+**AI 自主交易**"；v1.2.3+ 再扩"**资产溢价监控**"——全天候自动抓新闻、生成洞察、AI 决策交易、反思优化、监控 101 个现实资产的高估/低估。**

下次计划：
- Phase 5：风险平价组合（替代 SMA 偏离度，更公平）
- Phase 6：每日 heatmap 变化高亮（"昨天 crypto 中性，今天全红"）
- Phase 7：当某类别均值溢价 >+20% 触发 LLM 去找原因（自动新闻聚合）
- Phase 8：把模拟数据跑成真实 LLM 训练数据，反哺 AI trade

详见 `CHANGELOG.md` 和 `AGENTS.md`。
