import aiosqlite
import os
from contextlib import asynccontextmanager
from config import settings


DDL = """
CREATE TABLE IF NOT EXISTS raw_news (
    id              TEXT PRIMARY KEY,
    title           TEXT NOT NULL,
    short_desc      TEXT,
    urgency         INTEGER,
    provider        TEXT,
    published       INTEGER NOT NULL,
    symbols         TEXT,
    story_body      TEXT,
    is_flash        INTEGER NOT NULL DEFAULT 0,
    lang            TEXT NOT NULL DEFAULT 'en',
    market          TEXT NOT NULL DEFAULT 'unknown',
    fetched_at      INTEGER NOT NULL,
    raw_json        TEXT
);
CREATE INDEX IF NOT EXISTS idx_raw_news_published ON raw_news(published DESC);
CREATE INDEX IF NOT EXISTS idx_raw_news_urgency   ON raw_news(urgency);

CREATE TABLE IF NOT EXISTS system_state (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  INTEGER NOT NULL
);

-- ── AI 自动化运行记录 ─────────────────────────────────────
-- Provider-neutral job ledger.  Business tables remain the source of truth
-- for insights, decisions, positions and realized P&L.
CREATE TABLE IF NOT EXISTS ai_job_runs (
    run_id              TEXT PRIMARY KEY,
    job_type            TEXT NOT NULL,
    business_date       TEXT NOT NULL,
    input_cutoff        INTEGER NOT NULL,
    status              TEXT NOT NULL CHECK(status IN (
                            'queued', 'preparing', 'reasoning', 'validating',
                            'committing', 'succeeded', 'failed', 'paused'
                        )),
    owner               TEXT,
    schema_version      TEXT NOT NULL DEFAULT '1',
    prompt_version      TEXT NOT NULL DEFAULT '1',
    strategy_version    TEXT NOT NULL DEFAULT '1',
    input_hash          TEXT,
    output_hash         TEXT,
    model               TEXT,
    reasoning_effort    TEXT,
    requested_at        INTEGER NOT NULL,
    started_at          INTEGER,
    prepared_at         INTEGER,
    reasoning_at        INTEGER,
    validating_at       INTEGER,
    committing_at       INTEGER,
    succeeded_at        INTEGER,
    failed_at           INTEGER,
    duration_ms         INTEGER,
    retry_count         INTEGER NOT NULL DEFAULT 0,
    metrics_json        TEXT NOT NULL DEFAULT '{}',
    related_ids_json    TEXT NOT NULL DEFAULT '{}',
    error_code          TEXT,
    error_message       TEXT,
    created_at          INTEGER NOT NULL,
    updated_at          INTEGER NOT NULL,
    UNIQUE(job_type, business_date, input_cutoff)
);
CREATE INDEX IF NOT EXISTS idx_ai_job_runs_status ON ai_job_runs(status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_ai_job_runs_created ON ai_job_runs(created_at DESC);

-- ── 地理位置事件表 ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS geo_events (
    id              TEXT PRIMARY KEY,
    news_id         TEXT NOT NULL,
    latitude        REAL,
    longitude       REAL,
    location_name   TEXT,
    country_code    TEXT,
    region          TEXT,
    geom_source     TEXT,
    urgency         INTEGER,
    published       INTEGER,
    created_at      INTEGER NOT NULL,
    FOREIGN KEY (news_id) REFERENCES raw_news(id)
);
CREATE INDEX IF NOT EXISTS idx_geo_events_published ON geo_events(published DESC);
CREATE INDEX IF NOT EXISTS idx_geo_events_country   ON geo_events(country_code);
CREATE INDEX IF NOT EXISTS idx_geo_events_region     ON geo_events(region);

-- ── 小时事件摘要表 ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS event_summaries (
    id              TEXT PRIMARY KEY,
    hour_bucket     INTEGER NOT NULL,
    top_events      TEXT,
    ai_narrative    TEXT,
    event_count     INTEGER NOT NULL DEFAULT 0,
    flash_count     INTEGER NOT NULL DEFAULT 0,
    computed_at     INTEGER NOT NULL,
    computed_by     TEXT NOT NULL DEFAULT 'ollama',
    UNIQUE(hour_bucket)
);
CREATE INDEX IF NOT EXISTS idx_event_summaries_hour ON event_summaries(hour_bucket DESC);

-- ── 事件关联表 ─────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS event_relations (
    id              TEXT PRIMARY KEY,
    from_news_id    TEXT NOT NULL,
    to_news_id      TEXT NOT NULL,
    relation_type   TEXT NOT NULL,
    confidence      REAL,
    ai_explanation  TEXT,
    created_at      INTEGER NOT NULL,
    FOREIGN KEY (from_news_id) REFERENCES raw_news(id),
    FOREIGN KEY (to_news_id)   REFERENCES raw_news(id)
);
CREATE INDEX IF NOT EXISTS idx_event_relations_from ON event_relations(from_news_id);
CREATE INDEX IF NOT EXISTS idx_event_relations_to   ON event_relations(to_news_id);
CREATE INDEX IF NOT EXISTS idx_event_relations_type ON event_relations(relation_type);

-- ── 区域 AI 叙事表 ─────────────────────────────────────────
CREATE TABLE IF NOT EXISTS region_narratives (
    id              TEXT PRIMARY KEY,
    hour_bucket     INTEGER NOT NULL,
    region          TEXT NOT NULL,
    latitude        REAL,
    longitude       REAL,
    news_count      INTEGER NOT NULL DEFAULT 0,
    top_events      TEXT,
    ai_brief        TEXT,
    ai_reasoning    TEXT,
    urgency_score   REAL,
    computed_at     INTEGER NOT NULL,
    computed_by     TEXT NOT NULL DEFAULT 'ollama',
    UNIQUE(hour_bucket, region)
);
CREATE INDEX IF NOT EXISTS idx_region_narratives_hour ON region_narratives(hour_bucket DESC);
CREATE INDEX IF NOT EXISTS idx_region_narratives_region ON region_narratives(region);

-- ── 小时因果链叙事表 ───────────────────────────────────────
CREATE TABLE IF NOT EXISTS hour_causal_narratives (
    id              TEXT PRIMARY KEY,
    hour_bucket     INTEGER NOT NULL UNIQUE,
    ai_chain        TEXT,
    ai_summary      TEXT,
    total_events    INTEGER,
    computed_at     INTEGER NOT NULL,
    computed_by     TEXT NOT NULL DEFAULT 'ollama'
);
CREATE INDEX IF NOT EXISTS idx_hour_causal_hour ON hour_causal_narratives(hour_bucket DESC);

-- ── 全局叙事表（跨时间/跨区域的全局关联分析）────────────────
CREATE TABLE IF NOT EXISTS global_narratives (
    id                  TEXT PRIMARY KEY,
    generated_at         INTEGER NOT NULL,
    lookback_hours       INTEGER NOT NULL,
    news_count           INTEGER,
    global_view          TEXT,
    insights             TEXT,
    symbol_network       TEXT,
    cross_region_links   TEXT,
    time_patterns        TEXT,
    computed_by          TEXT NOT NULL DEFAULT 'ollama',
    references_history_ids TEXT  -- v3: JSON 数组，记录本次参考了哪些历史 global_narrative
);
CREATE INDEX IF NOT EXISTS idx_global_generated ON global_narratives(generated_at DESC);

-- ── 多周期洞察表（每日/3日/每周/每月 + 板块预测）─────────────
CREATE TABLE IF NOT EXISTS period_insights (
    period              TEXT NOT NULL,                    -- 'daily' | '3day' | 'weekly' | 'monthly'
    period_start        INTEGER NOT NULL,                  -- unix ts
    period_end          INTEGER NOT NULL,
    news_count          INTEGER NOT NULL,
    market_breakdown    TEXT,                              -- JSON: {market: count}
    provider_breakdown  TEXT,                              -- JSON: top 10
    symbol_top          TEXT,                              -- JSON: top 10
    urgency_avg         REAL,
    ai_summary          TEXT,                              -- AI 摘要
    ai_themes           TEXT,                              -- JSON array of {title, detail}
    bullish_sectors     TEXT,                              -- JSON: [{sector, confidence, reason}]
    bearish_sectors     TEXT,                              -- JSON
    agent_score         REAL,
    generated_at        INTEGER NOT NULL,
    computed_by         TEXT NOT NULL DEFAULT 'minimax',
    PRIMARY KEY (period, period_start)
);
CREATE INDEX IF NOT EXISTS idx_period_lookup ON period_insights(period, period_start DESC);
CREATE TABLE IF NOT EXISTS period_insights_history (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    period              TEXT NOT NULL,                    -- 'daily' | '3day' | 'weekly' | 'monthly'
    period_start        INTEGER NOT NULL,
    period_end          INTEGER NOT NULL,
    news_count          INTEGER,
    market_breakdown    TEXT,                              -- JSON
    provider_breakdown  TEXT,
    symbol_top          TEXT,
    urgency_avg         REAL,
    ai_summary          TEXT,
    ai_themes           TEXT,                              -- JSON: [{title, detail, status}]
    bullish_sectors     TEXT,
    bearish_sectors     TEXT,
    agent_score         REAL,
    generated_at        INTEGER NOT NULL,
    computed_by         TEXT,
    -- 连续性元数据（生成后由代码 diff 上一期自动填）
    references_prior_id INTEGER,                            -- 本次基于哪个 prior id 生成
    new_themes          TEXT,                              -- 本期新出现的主题
    continued_themes    TEXT,                              -- 从上期延续的主题
    resolved_themes     TEXT,                              -- 上期已"消退"的主题
    trend               TEXT                               -- 'up'/'down'/'stable'/'mixed'
);
CREATE INDEX IF NOT EXISTS idx_history_period_time ON period_insights_history(period, generated_at DESC);

-- ── 资产溢价快照 (v1.2.3+: Phase 1) ────────────────────────────────
-- 每个 ticker 一个时间点的估值偏离度（vs 200/300/365/400/500 天窗口）
-- append-only 点估值表（"基于当下"，每个 snapshot_at 都是 unix ts）
CREATE TABLE IF NOT EXISTS asset_premium (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_at         INTEGER NOT NULL,                -- unix ts（"当下"）
    ticker              TEXT NOT NULL,                    -- yfinance 风格
    category            TEXT NOT NULL,                    -- crypto/stock/commodity/fx
    current_price       REAL NOT NULL,                    -- 此刻的收盘价
    -- v1.2.4+: 5 周期窗口平均（200/300/365/400/500 天前 ±5 天平均价）
    ma_200              REAL,                              -- 200 天前 ±5 天的均值
    ma_300              REAL,                              -- 300 天前 ±5 天的均值
    ma_365              REAL,                              -- 365 天前 ±5 天的均值
    ma_400              REAL,                              -- 400 天前 ±5 天的均值
    ma_500              REAL,                              -- 500 天前 ±5 天的均值
    premium_pct_ma200   REAL,                              -- (current - ma_200) / ma_200 × 100
    premium_pct_ma300   REAL,
    premium_pct_ma365   REAL,
    premium_pct_ma400   REAL,
    premium_pct_ma500   REAL,
    -- 旧字段（v1.2.2 兼容保留，v1.2.4 删除）
    sma_20              REAL,
    sma_50              REAL,
    sma_200             REAL,
    premium_pct_sma20   REAL,
    premium_pct_sma50   REAL,
    premium_pct_sma200  REAL,
    data_points         INTEGER NOT NULL DEFAULT 0,            -- 实际用的历史数据点数
    source              TEXT NOT NULL DEFAULT 'price_client',  -- 数据来源说明
    note                TEXT,                              -- 备注（如 ticker 不可用）
    created_at          INTEGER NOT NULL,
    UNIQUE(snapshot_at, ticker)                            -- 同一天同 ticker 不重复
);
CREATE INDEX IF NOT EXISTS idx_premium_snapshot_at ON asset_premium(snapshot_at DESC);
CREATE INDEX IF NOT EXISTS idx_premium_ticker ON asset_premium(ticker, snapshot_at DESC);
CREATE INDEX IF NOT EXISTS idx_premium_category ON asset_premium(category, snapshot_at DESC);

-- ── 新闻事件标签 (v1.2.3+ Phase 4) ────────────────────────────────
-- LLM 给每条新闻打的 tag + sentiment + tickers_affected
-- 用于详情页"相关事件"section，解释"为什么高估/低估"
CREATE TABLE IF NOT EXISTS news_event_tags (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    news_id         TEXT NOT NULL,                -- raw_news.id
    tag             TEXT NOT NULL,                -- 'earnings-beat'/'hack'/'ETF-approval'/'macro'/'regulation'/'merger'/'ipo'/'geopolitical'/'supply-shock'/'demand-spike' etc.
    sentiment       TEXT NOT NULL CHECK(sentiment IN ('positive', 'negative', 'neutral')),
    tickers_affected TEXT NOT NULL DEFAULT '[]',  -- JSON array of yfinance tickers
    confidence      REAL NOT NULL DEFAULT 0.5,
    reasoning       TEXT,                         -- LLM 一句话解释
    created_at      INTEGER NOT NULL,
    UNIQUE(news_id, tag)
);
CREATE INDEX IF NOT EXISTS idx_event_tags_news ON news_event_tags(news_id);
CREATE INDEX IF NOT EXISTS idx_event_tags_ticker ON news_event_tags(tickers_affected);
CREATE INDEX IF NOT EXISTS idx_event_tags_created ON news_event_tags(created_at DESC);

-- ── AI 自主交易代理 (v1.2) ────────────────────────────────
-- 4 张新表，全部 append-only / 幂等 / 永不删

-- trade_decisions: AI 每日推荐 + 持仓建议
CREATE TABLE IF NOT EXISTS trade_decisions (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_date           TEXT NOT NULL,           -- 'YYYY-MM-DD' Asia/Shanghai
    decision_type           TEXT NOT NULL CHECK(decision_type IN ('recommendation', 'holding_advice')),
    ticker                  TEXT NOT NULL,           -- yfinance ticker
    tv_ticker               TEXT,                    -- TradingView 原始 ticker
    direction               TEXT NOT NULL CHECK(direction IN ('long', 'short', 'close')),
    action                  TEXT NOT NULL CHECK(action IN ('open', 'hold', 'close', 'skip', 'trim')),
    confidence              REAL NOT NULL,
    horizon                 TEXT,                    -- daily / 3day / weekly / monthly
    reasoning               TEXT NOT NULL,
    supporting_themes       TEXT,                    -- JSON array
    supporting_news_ids     TEXT,                    -- JSON array
    risks                   TEXT,                    -- JSON array
    status                  TEXT NOT NULL DEFAULT 'pending'
                            CHECK(status IN ('pending', 'executed', 'skipped', 'failed', 'cancelled')),
    executed_position_id    INTEGER,                  -- FK -> trade_positions.id
    execution_error         TEXT,
    references_decision_ids TEXT,                     -- JSON array
    references_summary_ids  TEXT,                     -- JSON array
    references_strategy_id  INTEGER,                  -- FK -> strategy_adjustments.id
    universe_size          INTEGER,                    -- 本次 AI 调用考虑了多少候选 ticker
    candidate_tickers      TEXT,                       -- JSON array of strings (yfinance ticker)
    quantity_usd           REAL,                       -- Advisor confidence-sized order amount
    created_at             INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_decisions_date ON trade_decisions(decision_date DESC);
CREATE INDEX IF NOT EXISTS idx_decisions_ticker ON trade_decisions(ticker, decision_date DESC);
CREATE INDEX IF NOT EXISTS idx_decisions_type_status ON trade_decisions(decision_type, status);

-- trade_positions: 持仓 + 已平仓
CREATE TABLE IF NOT EXISTS trade_positions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_id     INTEGER,                          -- FK -> trade_decisions.id
    close_decision_id INTEGER,                        -- FK -> trade_decisions.id (executed close)
    ticker          TEXT NOT NULL,
    tv_ticker       TEXT,
    direction       TEXT NOT NULL CHECK(direction IN ('long', 'short')),
    entry_price     REAL NOT NULL,
    entry_date      TEXT NOT NULL,                    -- 'YYYY-MM-DD'
    quantity_usd    REAL NOT NULL,
    current_status  TEXT NOT NULL DEFAULT 'open'
                    CHECK(current_status IN ('open', 'closed')),
    exit_price      REAL,
    exit_date       TEXT,                             -- 'YYYY-MM-DD'
    exit_reason     TEXT,                             -- 'ai_close'/'ai_stop_loss'/'manual'/'risk_halt'
    realized_pnl    REAL,
    realized_pnl_pct REAL,
    created_at      INTEGER NOT NULL,
    closed_at       INTEGER
);
CREATE INDEX IF NOT EXISTS idx_positions_status ON trade_positions(current_status);
CREATE INDEX IF NOT EXISTS idx_positions_ticker ON trade_positions(ticker);

-- trade_history: 平仓 + AI 总结
CREATE TABLE IF NOT EXISTS trade_history (
    position_id         INTEGER PRIMARY KEY,          -- 1:1 with trade_positions
    ticker              TEXT NOT NULL,
    direction           TEXT NOT NULL,
    entry_price         REAL NOT NULL,
    exit_price          REAL NOT NULL,
    entry_date          TEXT NOT NULL,
    exit_date           TEXT NOT NULL,
    quantity_usd        REAL NOT NULL,
    realized_pnl        REAL NOT NULL,
    realized_pnl_pct    REAL NOT NULL,
    held_days           INTEGER NOT NULL,
    summary             TEXT,
    what_worked         TEXT,                         -- JSON array
    what_didnt          TEXT,                         -- JSON array
    logic_accuracy      REAL,
    key_turning_point   TEXT,
    tags                TEXT,                         -- JSON array
    related_news_ids    TEXT,                         -- JSON array
    reflection_id       INTEGER,                      -- FK -> strategy_adjustments.id
    generated_at        INTEGER NOT NULL,
    summary_generated_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_history_ticker ON trade_history(ticker, exit_date DESC);
CREATE INDEX IF NOT EXISTS idx_history_pnl ON trade_history(realized_pnl DESC);

-- strategy_adjustments: AI 自我反思产出 (每日一条)
CREATE TABLE IF NOT EXISTS strategy_adjustments (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    adjustment_date         TEXT NOT NULL,            -- 'YYYY-MM-DD'
    total_trades            INTEGER NOT NULL,
    win_rate                REAL,
    avg_pnl                 REAL,
    avg_pnl_pct             REAL,
    best_tag                TEXT,
    worst_tag               TEXT,
    adjustments             TEXT NOT NULL,            -- JSON array
    confidence_in_patterns TEXT,                     -- JSON: {tag: confidence_score}
    reasoning               TEXT NOT NULL,
    applied_count           INTEGER NOT NULL DEFAULT 0,
    created_at              INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_adjustments_date ON strategy_adjustments(adjustment_date DESC);
"""


_MIGRATIONS = [
    ("short_desc",  "ALTER TABLE raw_news ADD COLUMN short_desc TEXT"),
    ("lang",        "ALTER TABLE raw_news ADD COLUMN lang TEXT NOT NULL DEFAULT 'en'"),
    ("market",      "ALTER TABLE raw_news ADD COLUMN market TEXT NOT NULL DEFAULT 'unknown'"),
    ("sector",      "ALTER TABLE raw_news ADD COLUMN sector TEXT"),
    ("corp_activity","ALTER TABLE raw_news ADD COLUMN corp_activity TEXT"),
    ("country",     "ALTER TABLE raw_news ADD COLUMN country TEXT"),
    ("universe_size",  "ALTER TABLE trade_decisions ADD COLUMN universe_size INTEGER"),
    ("candidate_tickers", "ALTER TABLE trade_decisions ADD COLUMN candidate_tickers TEXT"),
    ("quantity_usd", "ALTER TABLE trade_decisions ADD COLUMN quantity_usd REAL"),
    ("close_decision_id", "ALTER TABLE trade_positions ADD COLUMN close_decision_id INTEGER"),
    # asset_premium 5-horizon 列（v1.2.4+，关键日期 ±5 天窗口平均）
    ("ma_200", "ALTER TABLE asset_premium ADD COLUMN ma_200 REAL"),
    ("ma_300", "ALTER TABLE asset_premium ADD COLUMN ma_300 REAL"),
    ("ma_365", "ALTER TABLE asset_premium ADD COLUMN ma_365 REAL"),
    ("ma_400", "ALTER TABLE asset_premium ADD COLUMN ma_400 REAL"),
    ("ma_500", "ALTER TABLE asset_premium ADD COLUMN ma_500 REAL"),
    ("premium_pct_ma200", "ALTER TABLE asset_premium ADD COLUMN premium_pct_ma200 REAL"),
    ("premium_pct_ma300", "ALTER TABLE asset_premium ADD COLUMN premium_pct_ma300 REAL"),
    ("premium_pct_ma365", "ALTER TABLE asset_premium ADD COLUMN premium_pct_ma365 REAL"),
    ("premium_pct_ma400", "ALTER TABLE asset_premium ADD COLUMN premium_pct_ma400 REAL"),
    ("premium_pct_ma500", "ALTER TABLE asset_premium ADD COLUMN premium_pct_ma500 REAL"),
]


async def _run_migrations(db: aiosqlite.Connection):
    """对已存在的旧库追加新列（幂等）"""
    existing_by_table = {}
    for table in ("raw_news", "trade_decisions", "asset_premium", "trade_positions"):
        cur = await db.execute(f"PRAGMA table_info({table})")
        existing_by_table[table] = {row[1] async for row in cur}

    for col_name, sql in _MIGRATIONS:
        target = sql.split("ALTER TABLE ")[1].split(" ")[0]
        existing_set = existing_by_table.setdefault(target, set())
        if col_name not in existing_set:
            try:
                await db.execute(sql)
                existing_set.add(col_name)
            except Exception:
                # 表可能还没建（首次 init），跳过即可——CREATE TABLE 已含该列
                pass

    # Older databases have the close event in trade_decisions but no reverse
    # link on trade_positions. Backfill only an exact executed close decision;
    # never infer by ticker or delete/overwrite an existing link.
    if "close_decision_id" in existing_by_table.get("trade_positions", set()):
        await db.execute(
            """UPDATE trade_positions
               SET close_decision_id = (
                   SELECT d.id
                   FROM trade_decisions d
                   WHERE d.decision_type = 'holding_advice'
                     AND d.action = 'close'
                     AND d.status = 'executed'
                     AND d.executed_position_id = trade_positions.id
                   ORDER BY d.created_at DESC, d.id DESC
                   LIMIT 1
               )
               WHERE current_status = 'closed'
                 AND close_decision_id IS NULL
                 AND EXISTS (
                   SELECT 1
                   FROM trade_decisions d
                   WHERE d.decision_type = 'holding_advice'
                     AND d.action = 'close'
                     AND d.status = 'executed'
                     AND d.executed_position_id = trade_positions.id
               )"""
        )

    await db.executescript("""
        CREATE INDEX IF NOT EXISTS idx_raw_news_lang   ON raw_news(lang);
        CREATE INDEX IF NOT EXISTS idx_raw_news_market ON raw_news(market);
    """)
    await db.commit()


async def init_db():
    """初始化数据库（建表 + 迁移）"""
    os.makedirs(os.path.dirname(settings.DB_PATH), exist_ok=True)
    async with aiosqlite.connect(settings.DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.executescript(DDL)
        await _run_migrations(db)
        await db.commit()


@asynccontextmanager
async def get_db():
    """异步上下文管理器，用于 `async with get_db() as db:`"""
    os.makedirs(os.path.dirname(settings.DB_PATH), exist_ok=True)
    async with aiosqlite.connect(settings.DB_PATH) as db:
        db.row_factory = aiosqlite.Row
        await db.executescript(DDL)
        await _run_migrations(db)
        await db.commit()
        yield db
