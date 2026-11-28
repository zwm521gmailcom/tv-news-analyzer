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

-- ── 情报板块：确定性事件层（v1.4 P1）──────────────────────────
-- L1 产出，纯代码可重算，不依赖模型。每条 event 聚合 1..N 条 raw_news。
-- score_breakdown 存各分项得分，使「为什么这条被选中」可审计。
CREATE TABLE IF NOT EXISTS intel_events (
    event_id        TEXT PRIMARY KEY,
    first_seen      INTEGER NOT NULL,
    last_seen       INTEGER NOT NULL,
    title_norm      TEXT NOT NULL,
    title_en        TEXT,
    title_zh        TEXT,
    member_ids      TEXT NOT NULL DEFAULT '[]',   -- JSON: raw_news.id 列表
    symbols         TEXT NOT NULL DEFAULT '[]',   -- JSON
    markets         TEXT NOT NULL DEFAULT '[]',   -- JSON
    countries       TEXT NOT NULL DEFAULT '[]',   -- JSON
    providers       TEXT NOT NULL DEFAULT '[]',   -- JSON
    urgency_max     INTEGER NOT NULL DEFAULT 2,
    score           REAL NOT NULL DEFAULT 0,
    score_breakdown TEXT NOT NULL DEFAULT '{}',   -- JSON: 各分项，可解释
    is_selected     INTEGER NOT NULL DEFAULT 0,
    run_id          TEXT
);
CREATE INDEX IF NOT EXISTS idx_intel_events_score ON intel_events(score DESC);
CREATE INDEX IF NOT EXISTS idx_intel_events_last ON intel_events(last_seen DESC);
CREATE INDEX IF NOT EXISTS idx_intel_events_selected ON intel_events(is_selected, score DESC);





-- ── 情报板块：重要事项时间表（v1.4 C1）────────────────────────
-- 双源：builtin（维护的宏观日历）+ news_extracted（模型从新闻抽取）。
-- 内置条目带 as_of；超期未核对置 needs_review，UI 显示「待核实」而非假装准确。
CREATE TABLE IF NOT EXISTS intel_schedule (
    schedule_id           TEXT PRIMARY KEY,
    title                 TEXT NOT NULL,
    scheduled_at          INTEGER NOT NULL,        -- unix ts（Asia/Shanghai 基准）
    time_precision        TEXT NOT NULL DEFAULT 'day',  -- hour|day|approx|rule
    category              TEXT NOT NULL DEFAULT 'macro',
    importance            TEXT NOT NULL DEFAULT 'medium',
    region                TEXT,
    origin                TEXT NOT NULL DEFAULT 'builtin',
    source_news_id        TEXT,                    -- news_extracted 时必填且真实
    affected_symbols      TEXT NOT NULL DEFAULT '[]',
    related_thread_ids    TEXT NOT NULL DEFAULT '[]',
    is_verification_point INTEGER NOT NULL DEFAULT 0,
    note                  TEXT,
    as_of                 INTEGER,
    needs_review          INTEGER NOT NULL DEFAULT 0,
    run_id                TEXT,
    created_at            INTEGER NOT NULL DEFAULT 0,
    UNIQUE(title, scheduled_at, origin)
);
CREATE INDEX IF NOT EXISTS idx_intel_schedule_when ON intel_schedule(scheduled_at);
CREATE INDEX IF NOT EXISTS idx_intel_schedule_cat ON intel_schedule(category, scheduled_at);
CREATE INDEX IF NOT EXISTS idx_intel_schedule_verify ON intel_schedule(is_verification_point, scheduled_at);


-- ── 情报板块：叙事推演（v1.4 P2）──────────────────────────────
-- L2 产出。append-only：历史版本靠 run_id 区分，不覆盖旧记录。
CREATE TABLE IF NOT EXISTS intel_threads (
    thread_id     TEXT PRIMARY KEY,
    slug          TEXT NOT NULL,
    title         TEXT NOT NULL,
    status        TEXT NOT NULL DEFAULT 'emerging',
    first_run_id  TEXT,
    last_run_id   TEXT,
    created_at    INTEGER NOT NULL DEFAULT 0,
    updated_at    INTEGER NOT NULL DEFAULT 0,
    summary       TEXT,
    mechanism     TEXT,
    affected_symbols TEXT NOT NULL DEFAULT '[]',
    watch_points  TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_intel_threads_slug ON intel_threads(slug);
CREATE INDEX IF NOT EXISTS idx_intel_threads_updated ON intel_threads(updated_at DESC);

CREATE TABLE IF NOT EXISTS intel_links (
    link_id           INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id         TEXT NOT NULL,
    run_id            TEXT NOT NULL,
    seq               INTEGER NOT NULL,
    kind              TEXT NOT NULL,
    claim             TEXT NOT NULL,
    evidence_news_ids TEXT NOT NULL DEFAULT '[]',
    confidence        REAL NOT NULL DEFAULT 0.5,
    created_at        INTEGER NOT NULL DEFAULT 0,
    UNIQUE(thread_id, run_id, seq)
);
CREATE INDEX IF NOT EXISTS idx_intel_links_thread ON intel_links(thread_id, run_id, seq);

CREATE TABLE IF NOT EXISTS intel_scenarios (
    scenario_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    thread_id          TEXT NOT NULL,
    run_id             TEXT NOT NULL,
    label              TEXT NOT NULL,
    probability        REAL NOT NULL,
    narrative          TEXT,
    trigger_conditions TEXT NOT NULL DEFAULT '[]',
    falsifiers         TEXT NOT NULL DEFAULT '[]',
    due_date           TEXT,
    outcome            TEXT NOT NULL DEFAULT 'pending',
    outcome_note       TEXT,
    resolved_at        INTEGER,
    created_at         INTEGER NOT NULL DEFAULT 0,
    UNIQUE(thread_id, run_id, label)
);
CREATE INDEX IF NOT EXISTS idx_intel_scenarios_thread ON intel_scenarios(thread_id, run_id);
CREATE INDEX IF NOT EXISTS idx_intel_scenarios_due ON intel_scenarios(outcome, due_date);


-- ── 情报板块：事件分类（v1.4 T1）────────────────────────────────
-- L2a：覆盖全部事件（不止 Top 40）。与 intel_events 分开存——
-- 后者是 L1 纯计算结果可随时重算，前者是分类产出（含 LLM），
-- 生命周期与成本都不同。
CREATE TABLE IF NOT EXISTS intel_event_labels (
    event_id   TEXT PRIMARY KEY,
    title      TEXT NOT NULL DEFAULT '',   -- 事件标题快照：intel_events 不落库，
                                           -- 没有它就无从回溯这条标签对应哪件事
    topic      TEXT NOT NULL,
    region     TEXT,
    nature     TEXT NOT NULL DEFAULT 'fact',
    gist       TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 1.0,
    source     TEXT NOT NULL DEFAULT 'deterministic',  -- deterministic|rag_cache|llm
    model      TEXT,
    run_id     TEXT,
    reuse_of   TEXT,        -- rag_cache 时指向被复用的历史 event_id
    similarity REAL,        -- rag_cache 时的相似度
    created_at INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_intel_labels_topic ON intel_event_labels(topic);
CREATE INDEX IF NOT EXISTS idx_intel_labels_source ON intel_event_labels(source);


-- 话题日快照：让「今天什么话题最多」可跨日比较
CREATE TABLE IF NOT EXISTS intel_topic_daily (
    day         TEXT NOT NULL,
    topic       TEXT NOT NULL,
    event_count INTEGER NOT NULL DEFAULT 0,
    created_at  INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (day, topic)
);
CREATE INDEX IF NOT EXISTS idx_topic_daily_day ON intel_topic_daily(day);

-- 话题简介：按固定窗口汇总各类「大概在发生什么」。
-- 与 intel_topic_daily 的区别：后者是每日计数快照，本表是可读的成文简介。
CREATE TABLE IF NOT EXISTS intel_topic_digest (
    window_hours INTEGER NOT NULL,     -- 汇总窗口（6 / 12 / 24）
    topic        TEXT NOT NULL,
    headline     TEXT NOT NULL,        -- 一句话概括该类在发生什么
    points       TEXT NOT NULL DEFAULT '[]',  -- JSON: 3-5 条要点
    event_count  INTEGER NOT NULL DEFAULT 0,
    generated_at INTEGER NOT NULL DEFAULT 0,
    model        TEXT,
    PRIMARY KEY (window_hours, topic)
);
CREATE INDEX IF NOT EXISTS idx_topic_digest_gen ON intel_topic_digest(generated_at DESC);


-- ── 已下线模块的历史数据（v1.3）────────────────────────────
-- 关系图 / 事件标注模块已移除：geo_events、event_summaries、event_relations、
-- news_event_tags、region_narratives、hour_causal_narratives 不再由代码写入，
-- 同样不做 DROP / DELETE，历史数据原样保留。
-- AI 自主交易模块已移除。下列 4 张表不再由任何代码写入，也不再新增
-- 迁移；但按项目「绝不删数据」硬约束，本次移除不做 DROP / DELETE，
-- 只为保留历史可追溯性。
--   trade_decisions / trade_positions / trade_history / strategy_adjustments
-- 如需彻底清除，请手工另存备份后再单独评估。

"""


_MIGRATIONS = [
    ("short_desc",  "ALTER TABLE raw_news ADD COLUMN short_desc TEXT"),
    ("lang",        "ALTER TABLE raw_news ADD COLUMN lang TEXT NOT NULL DEFAULT 'en'"),
    ("market",      "ALTER TABLE raw_news ADD COLUMN market TEXT NOT NULL DEFAULT 'unknown'"),
    ("sector",      "ALTER TABLE raw_news ADD COLUMN sector TEXT"),
    ("corp_activity","ALTER TABLE raw_news ADD COLUMN corp_activity TEXT"),
    ("country",     "ALTER TABLE raw_news ADD COLUMN country TEXT"),
    ("run_id", "ALTER TABLE strategy_adjustments ADD COLUMN run_id TEXT"),
    ("title", "ALTER TABLE intel_event_labels ADD COLUMN title TEXT NOT NULL DEFAULT ''"),
]


async def _run_migrations(db: aiosqlite.Connection):
    """对已存在的旧库追加新列（幂等）"""
    existing_by_table = {}
    for table in (
        "raw_news", "trade_decisions", "trade_positions",
        "trade_history", "strategy_adjustments", "intel_event_labels",
    ):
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
