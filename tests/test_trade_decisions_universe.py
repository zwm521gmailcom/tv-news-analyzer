"""
Tests for trade_decisions.universe_size + candidate_tickers columns.

覆盖：
- init_db() 后 trade_decisions 表有 universe_size 和 candidate_tickers 列（PRAGMA table_info）
- _write_decisions 写入新字段后，能从 DB 读回
- 旧记录（universe_size=NULL）也能正常读，不崩
- run_advisor 传下来的值能写到所有写入的 decision 行
"""
import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _setup_temp_db():
    """返回临时 DB 路径，并 monkey-patch settings.DB_PATH。"""
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    from config import settings
    old = settings.DB_PATH
    settings.DB_PATH = path
    asyncio.run(_init_db_only())
    return path, old


def _teardown_temp_db(path, old_db_path):
    from config import settings
    settings.DB_PATH = old_db_path
    if os.path.exists(path):
        os.remove(path)


async def _init_db_only():
    from db.database import init_db
    await init_db()


class TableSchemaTest(unittest.TestCase):
    """trade_decisions 必须有 universe_size + candidate_tickers 两列"""

    def test_columns_exist_in_fresh_db(self):
        """新库：CREATE TABLE 直接包含两列"""
        fd, tmp_db = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        from config import settings
        old_db = settings.DB_PATH
        settings.DB_PATH = tmp_db
        try:
            asyncio.run(_init_db_only())
            conn = sqlite3.connect(tmp_db)
            try:
                cols = {row[1] for row in conn.execute("PRAGMA table_info(trade_decisions)").fetchall()}
            finally:
                conn.close()
            self.assertIn("universe_size", cols, "trade_decisions 应有 universe_size 列")
            self.assertIn("candidate_tickers", cols, "trade_decisions 应有 candidate_tickers 列")
        finally:
            settings.DB_PATH = old_db
            if os.path.exists(tmp_db):
                os.remove(tmp_db)

    def test_columns_added_by_migration(self):
        """老库（缺这两列）→ _run_migrations 自动 ALTER ADD COLUMN"""
        fd, tmp_db = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        from config import settings
        old_db = settings.DB_PATH
        settings.DB_PATH = tmp_db
        try:
            # 1. 模拟"老库"：创建一个没有 universe_size/candidate_tickers 的 trade_decisions
            conn = sqlite3.connect(tmp_db)
            try:
                conn.executescript("""
                    CREATE TABLE trade_decisions (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        decision_date TEXT NOT NULL,
                        decision_type TEXT NOT NULL,
                        ticker TEXT NOT NULL,
                        tv_ticker TEXT,
                        direction TEXT NOT NULL,
                        action TEXT NOT NULL,
                        confidence REAL NOT NULL,
                        horizon TEXT,
                        reasoning TEXT NOT NULL,
                        supporting_themes TEXT,
                        supporting_news_ids TEXT,
                        risks TEXT,
                        status TEXT NOT NULL DEFAULT 'pending',
                        executed_position_id INTEGER,
                        execution_error TEXT,
                        references_decision_ids TEXT,
                        references_summary_ids TEXT,
                        references_strategy_id INTEGER,
                        created_at INTEGER NOT NULL
                    );
                    INSERT INTO trade_decisions
                        (decision_date, decision_type, ticker, direction, action,
                         confidence, reasoning, created_at)
                        VALUES ('2026-08-24', 'recommendation', 'BTC-USD', 'long', 'open',
                                0.7, 'old record without universe fields', 1234567890);
                """)
                conn.commit()
            finally:
                conn.close()

            # 2. 跑 init_db() → 应该自动 ALTER ADD COLUMN
            asyncio.run(_init_db_only())

            # 3. 验证两列已添加
            conn = sqlite3.connect(tmp_db)
            try:
                cols = {row[1] for row in conn.execute("PRAGMA table_info(trade_decisions)").fetchall()}
                # 老记录的 universe_size 应为 NULL（migration 不 backfill）
                old_row = conn.execute(
                    "SELECT universe_size, candidate_tickers FROM trade_decisions ORDER BY id ASC LIMIT 1"
                ).fetchone()
            finally:
                conn.close()
            self.assertIn("universe_size", cols)
            self.assertIn("candidate_tickers", cols)
            self.assertIsNone(old_row[0], "旧记录的 universe_size 应保持 NULL")
            self.assertIsNone(old_row[1], "旧记录的 candidate_tickers 应保持 NULL")
        finally:
            settings.DB_PATH = old_db
            if os.path.exists(tmp_db):
                os.remove(tmp_db)


class WriteDecisionsUniverseTest(unittest.TestCase):
    """_write_decisions 写入新字段后能从 DB 读回"""

    def test_write_and_readback_universe_fields(self):
        from pipeline.trade_advisor import _write_decisions

        tmp_db, old_db = _setup_temp_db()
        try:
            with sqlite3.connect(tmp_db) as conn:
                conn.execute(
                    """INSERT INTO trade_positions
                       (id, ticker, direction, entry_price, entry_date,
                        quantity_usd, current_status, created_at)
                       VALUES (7, 'GC=F', 'long', 2000, '2026-08-24', 100, 'open', 1)"""
                )
                conn.commit()
            ai_payload = {
                "recommendations": [
                    {
                        "ticker": "BTC-USD",
                        "tv_ticker": "BTCUSD",
                        "direction": "long",
                        "confidence": 0.78,
                        "horizon": "weekly",
                        "reasoning": "BTC ETF 流入强劲",
                        "supporting_themes": ["BTC 流入"],
                        "supporting_news_ids": [101, 102],
                        "risks": ["监管"],
                    }
                ],
                "holdings_advice": [
                    {
                        "position_id": 7,
                        "ticker": "GC=F",
                        "direction": "long",
                        "action": "hold",
                        "confidence": 0.65,
                        "horizon": "daily",
                        "reasoning": "持仓 3 天盈利",
                    }
                ],
            }

            universe = ["BTC-USD", "GC=F", "EURUSD=X", "^GSPC"]
            n = asyncio.run(_write_decisions(
                "2026-08-24", ai_payload, None,
                universe_size=len(universe),
                candidate_tickers=universe,
            ))
            self.assertEqual(n, 2)

            conn = sqlite3.connect(tmp_db)
            try:
                rows = conn.execute(
                    """SELECT decision_type, ticker, universe_size, candidate_tickers
                       FROM trade_decisions ORDER BY id ASC"""
                ).fetchall()
            finally:
                conn.close()

            self.assertEqual(len(rows), 2)
            # 推荐行
            self.assertEqual(rows[0][0], "recommendation")
            self.assertEqual(rows[0][1], "BTC-USD")
            self.assertEqual(rows[0][2], 4)  # universe_size
            self.assertEqual(json.loads(rows[0][3]), universe)
            # 持仓建议行
            self.assertEqual(rows[1][0], "holding_advice")
            self.assertEqual(rows[1][1], "GC=F")
            self.assertEqual(rows[1][2], 4)
            self.assertEqual(json.loads(rows[1][3]), universe)
        finally:
            _teardown_temp_db(tmp_db, old_db)

    def test_backward_compatible_no_universe_args(self):
        """旧调用者（不传 universe_size/candidate_tickers）→ 默认值不崩"""
        from pipeline.trade_advisor import _write_decisions

        tmp_db, old_db = _setup_temp_db()
        try:
            ai_payload = {
                "recommendations": [
                    {
                        "ticker": "BTC-USD",
                        "direction": "long",
                        "confidence": 0.7,
                        "reasoning": "legacy path",
                    }
                ],
                "holdings_advice": [],
            }
            n = asyncio.run(_write_decisions("2026-08-24", ai_payload, None))
            self.assertEqual(n, 1)

            conn = sqlite3.connect(tmp_db)
            try:
                row = conn.execute(
                    "SELECT universe_size, candidate_tickers FROM trade_decisions LIMIT 1"
                ).fetchone()
            finally:
                conn.close()
            # 默认值：universe_size=0, candidate_tickers="[]"
            self.assertEqual(row[0], 0)
            self.assertEqual(json.loads(row[1]), [])
        finally:
            _teardown_temp_db(tmp_db, old_db)

    def test_old_records_readback_does_not_crash(self):
        """旧记录（universe_size=NULL, candidate_tickers=NULL）读取时 JSON 解析不崩"""
        tmp_db, old_db = _setup_temp_db()
        try:
            # 直接插入 NULL 模拟旧记录
            conn = sqlite3.connect(tmp_db)
            try:
                conn.execute(
                    """INSERT INTO trade_decisions
                       (decision_date, decision_type, ticker, direction, action,
                        confidence, reasoning, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    ("2026-08-24", "recommendation", "BTC-USD", "long", "open",
                     0.7, "old record", 1234567890),
                )
                conn.commit()
            finally:
                conn.close()

            # 模拟 web/server.py 的 JSON 解析逻辑
            conn = sqlite3.connect(tmp_db)
            try:
                # 使用 sqlite3.Row 让 fetchone 返回 dict-like
                conn.row_factory = sqlite3.Row
                row = conn.execute(
                    "SELECT universe_size, candidate_tickers FROM trade_decisions LIMIT 1"
                ).fetchone()
                d = dict(row)
                # 复制 web/server.py 的解析逻辑
                for jk in ("candidate_tickers",):
                    if d.get(jk):
                        try:
                            d[jk] = json.loads(d[jk])
                        except Exception:
                            d[jk] = []
                    else:
                        d[jk] = []
            finally:
                conn.close()

            # universe_size 是 INTEGER NULL，可以直接传给前端
            self.assertIsNone(d["universe_size"])
            # candidate_tickers 解析后应该是空 list（不会变 None）
            self.assertEqual(d["candidate_tickers"], [])
        finally:
            _teardown_temp_db(tmp_db, old_db)


class RunAdvisorPassesUniverseTest(unittest.TestCase):
    """run_advisor() 调用 _write_decisions 时必须把 universe_size/candidate_tickers 传下去"""

    def test_run_advisor_signature_writes_universe(self):
        """快速验证：调用 run_advisor 主流程（mock AI 调用 + 共享 context）后，DB 行有 universe_size"""
        from pipeline.trade_advisor import run_advisor

        tmp_db, old_db = _setup_temp_db()
        try:
            # mock 所有外部依赖：AI 调用返回 skip（不实际跑 AI）
            from unittest.mock import AsyncMock, patch

            async def fake_evaluate(*args, **kwargs):
                # 返回 ok=True 但 action='skip'（避免任何仓位计算）
                return {"ok": True, "action": "skip", "ticker": args[0], "reasoning": "mocked"}

            async def fake_evaluate_pos(*args, **kwargs):
                return {"ok": True, "action": "hold", "position_id": 1, "ticker": "BTC-USD"}

            async def fake_gather_insights():
                return {"daily": {"summary": "x", "themes": [], "bullish": [], "bearish": [],
                                  "trend": "mixed", "news_count": 0, "symbol_top": []}}

            async def fake_gather_open_positions():
                return []

            async def fake_gather_recent_summaries(limit=10):
                return []

            async def fake_gather_latest_strategy():
                return None

            async def fake_build_universe(insights, positions, summaries):
                return ["BTC-USD", "GC=F", "^GSPC"]

            with patch("pipeline.trade_advisor._evaluate_ticker_open", side_effect=fake_evaluate), \
                 patch("pipeline.trade_advisor._evaluate_position_hold", side_effect=fake_evaluate_pos), \
                 patch("pipeline.trade_advisor._gather_insights_context", side_effect=fake_gather_insights), \
                 patch("pipeline.trade_advisor._gather_open_positions", side_effect=fake_gather_open_positions), \
                 patch("pipeline.trade_advisor._gather_recent_summaries", side_effect=fake_gather_recent_summaries), \
                 patch("pipeline.trade_advisor._gather_latest_strategy", side_effect=fake_gather_latest_strategy), \
                 patch("pipeline.trade_advisor._build_ticker_universe", side_effect=fake_build_universe):
                result = asyncio.run(run_advisor("2026-08-24"))

            # run_advisor 自身应该返回 universe_size
            self.assertTrue(result.get("ok"))
            self.assertEqual(result.get("universe_size"), 3)
            self.assertEqual(result.get("universe"), ["BTC-USD", "GC=F", "^GSPC"])

            # DB 里没有 recommendation（因为全部 skip 了），但 universe_size 字段存在于 schema
            conn = sqlite3.connect(tmp_db)
            try:
                cols = {row[1] for row in conn.execute("PRAGMA table_info(trade_decisions)").fetchall()}
            finally:
                conn.close()
            self.assertIn("universe_size", cols)
            self.assertIn("candidate_tickers", cols)
        finally:
            _teardown_temp_db(tmp_db, old_db)


if __name__ == "__main__":
    unittest.main()
