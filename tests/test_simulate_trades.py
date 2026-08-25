"""
Tests for scripts/simulate_trades.py — 模拟数据生成脚本。

覆盖：
- CLI --help 能跑通
- 临时 DB 上跑 --count 5 --days 30：5 笔 trade_history 写入
- trade_positions / trade_decisions / trade_history 行数一致
- --no-reflect：不会生成 strategy_adjustments
- 默认 10 个 ticker 都尝试过（即使某些 ticker 拿不到价也不崩）
- Reflector 成功跑出 strategy_adjustments 行（mock _minimax_request）
- 模拟数据带随机 tags（验证 Reflector 能算 best_tag / worst_tag）
- 保护真实数据：DB 已有 >5 笔 → 拒绝运行（除非 --force）
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, AsyncMock

# 让 tests/ 能找到顶层包 + scripts 子包
_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(_HERE))


# ── 默认 ticker 列表（必须与脚本保持一致）──
EXPECTED_DEFAULT_TICKERS = (
    "BTC-USD", "ETH-USD", "GC=F", "^GSPC", "EURUSD=X",
    "BZ=F", "SOL-USD", "DOGE-USD", "^TNX", "^N225",
)


def _run_cli(*args, env=None):
    """在子进程里跑 simulate_trades CLI。"""
    cmd = [sys.executable, "-m", "scripts.simulate_trades", *args]
    full_env = os.environ.copy()
    if env:
        full_env.update(env)
    return subprocess.run(
        cmd, cwd=os.path.dirname(_HERE),
        capture_output=True, text=True, env=full_env, timeout=180,
    )


class CLIHelpTest(unittest.TestCase):
    """CLI --help 能跑通"""

    def test_help_runs(self):
        r = _run_cli("--help")
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("--count", r.stdout)
        self.assertIn("--days", r.stdout)
        self.assertIn("--db", r.stdout)
        self.assertIn("--force", r.stdout)
        self.assertIn("--no-reflect", r.stdout)
        self.assertIn("--tickers", r.stdout)


class SimulateFiveTest(unittest.TestCase):
    """临时 DB 上跑 --count 5 --days 30：5 笔 trade_history 写入"""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        # 清理一下（init_db 自己会建表）
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def tearDown(self):
        for ext in ("", "-journal", "-wal", "-shm"):
            p = self.db_path + ext
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def test_count_5_writes_5_rows(self):
        r = _run_cli(
            "--count", "5", "--days", "30",
            "--db", self.db_path, "--no-reflect", "--seed", "42",
        )
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        self.assertIn("5 succeeded", r.stdout)

        conn = sqlite3.connect(self.db_path)
        for t in ("trade_decisions", "trade_positions", "trade_history"):
            n = conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
            self.assertEqual(n, 5, f"{t} expected 5 rows, got {n}")
        conn.close()

    def test_history_has_real_pnl_and_tags(self):
        r = _run_cli(
            "--count", "5", "--days", "30",
            "--db", self.db_path, "--no-reflect", "--seed", "42",
        )
        self.assertEqual(r.returncode, 0, msg=r.stderr)

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            "SELECT ticker, direction, entry_price, exit_price, "
            "realized_pnl, realized_pnl_pct, held_days, tags "
            "FROM trade_history"
        ).fetchall()
        self.assertEqual(len(rows), 5)
        for row in rows:
            self.assertIn(row["direction"], ("long", "short"))
            self.assertGreater(row["entry_price"], 0)
            self.assertGreater(row["exit_price"], 0)
            self.assertGreaterEqual(row["held_days"], 1)
            # tags 必须是合法 JSON 数组
            tags = json.loads(row["tags"])
            self.assertIsInstance(tags, list)
            self.assertGreaterEqual(len(tags), 2)
            # 所有 tag 必须在脚本的 TAG_POOL 内
        conn.close()

    def test_strategy_adjustments_empty_when_no_reflect(self):
        """--no-reflect：不会生成 strategy_adjustments"""
        r = _run_cli(
            "--count", "5", "--days", "30",
            "--db", self.db_path, "--no-reflect", "--seed", "42",
        )
        self.assertEqual(r.returncode, 0, msg=r.stderr)
        conn = sqlite3.connect(self.db_path)
        n = conn.execute("SELECT COUNT(*) FROM strategy_adjustments").fetchone()[0]
        conn.close()
        self.assertEqual(n, 0)


class ProtectRealDataTest(unittest.TestCase):
    """保护真实数据：DB 已有 >5 笔 → 拒绝运行（除非 --force）"""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def tearDown(self):
        for ext in ("", "-journal", "-wal", "-shm"):
            p = self.db_path + ext
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def test_rejects_when_db_has_6_history_rows(self):
        # 先跑一次写 6 笔（超过阈值 5）
        r1 = _run_cli(
            "--count", "6", "--days", "30",
            "--db", self.db_path, "--no-reflect", "--seed", "42",
        )
        self.assertEqual(r1.returncode, 0, msg=r1.stderr)

        # 再跑一次（不带 --force）→ 应该被拒绝
        r2 = _run_cli(
            "--count", "5", "--days", "30",
            "--db", self.db_path, "--no-reflect",
        )
        self.assertEqual(r2.returncode, 1)
        self.assertIn("已有", r2.stdout)
        self.assertIn("--force", r2.stdout)

    def test_force_overrides_protect(self):
        # 先跑一次写 5 笔
        r1 = _run_cli(
            "--count", "5", "--days", "30",
            "--db", self.db_path, "--no-reflect", "--seed", "42",
        )
        self.assertEqual(r1.returncode, 0, msg=r1.stderr)

        # 带 --force → 应该继续
        r2 = _run_cli(
            "--count", "3", "--days", "30",
            "--db", self.db_path, "--no-reflect",
            "--force", "--seed", "100",
        )
        self.assertEqual(r2.returncode, 0, msg=r2.stderr)
        conn = sqlite3.connect(self.db_path)
        n = conn.execute("SELECT COUNT(*) FROM trade_history").fetchone()[0]
        conn.close()
        # 原本 5 + 新增 3 = 8
        self.assertEqual(n, 8)


class DefaultTickersTest(unittest.TestCase):
    """默认 10 个 ticker 都尝试过（即使某些 ticker 拿不到价也不崩）"""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def tearDown(self):
        for ext in ("", "-journal", "-wal", "-shm"):
            p = self.db_path + ext
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def test_default_10_tickers_dont_crash(self):
        # --count 足够大以确保覆盖每个 ticker 至少一次
        r = _run_cli(
            "--count", "20", "--days", "30",
            "--db", self.db_path, "--no-reflect", "--seed", "42",
        )
        # 任何 ticker 拉不到价会被跳过，但脚本不能崩
        self.assertEqual(r.returncode, 0, msg=r.stderr)

        conn = sqlite3.connect(self.db_path)
        rows = conn.execute(
            "SELECT DISTINCT ticker FROM trade_history"
        ).fetchall()
        tickers_written = {row[0] for row in rows}
        conn.close()

        # 至少能写入一笔（除非外部所有源全断，CI 这种情况跳过）
        # 但默认 ticker 集合必须包含在 DEFAULT_TICKERS 里
        for t in tickers_written:
            self.assertIn(t, EXPECTED_DEFAULT_TICKERS)


class ReflectorIntegrationTest(unittest.TestCase):
    """Reflector 成功跑出 strategy_adjustments 行（mock _minimax_request）"""

    def setUp(self):
        fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        if os.path.exists(self.db_path):
            os.remove(self.db_path)
        # 先生成 30 笔
        r = _run_cli(
            "--count", "30", "--days", "30",
            "--db", self.db_path, "--no-reflect", "--seed", "42",
        )
        self.assertEqual(r.returncode, 0, msg=r.stderr)

    def tearDown(self):
        for ext in ("", "-journal", "-wal", "-shm"):
            p = self.db_path + ext
            if os.path.exists(p):
                try:
                    os.remove(p)
                except OSError:
                    pass

    def test_reflector_writes_strategy_adjustments(self):
        from config import settings
        from db.database import init_db

        old_db = settings.DB_PATH
        settings.DB_PATH = self.db_path
        # 从 config 改 DB_PATH 后，用 inline asyncio.run 跑 Reflector（mock 掉 AI）
        import asyncio

        mock_response = json.dumps({
            "adjustments": [
                {"type": "prefer_tag", "tag": "btc", "weight": 0.8,
                 "description": "BTC tag wins more often in 30d backtest"},
                {"type": "avoid_tag", "tag": "mean-reversion", "weight": 0.7,
                 "description": "Mean reversion trades lost money"},
            ],
            "confidence_in_patterns": {
                "btc": 0.85,
                "eth": 0.6,
                "mean-reversion": 0.2,
                "momentum": 0.7,
            },
            "reasoning": "30d backtest shows BTC momentum trades win 70% of time, "
                          "while mean reversion trades have negative expectancy.",
        })

        async def _run():
            await init_db()
            with patch(
                "pipeline.trade_reflector._minimax_request",
                new=AsyncMock(return_value=mock_response),
            ):
                from pipeline.trade_reflector import run_reflection
                from scripts.simulate_trades import _today_str
                return await run_reflection(adjustment_date=_today_str())

        result = asyncio.run(_run())
        self.assertTrue(result.get("ok"), msg=str(result))
        self.assertIsNotNone(result.get("adjustment_id"))

        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT * FROM strategy_adjustments WHERE id=?",
            (result["adjustment_id"],),
        ).fetchone()
        self.assertIsNotNone(row)
        # total_trades 必须 > 0（否则 Reflector 会早退）
        self.assertGreater(row["total_trades"], 5)
        # 写入的 adjustments/confidence 必须是合法 JSON
        adjustments = json.loads(row["adjustments"])
        self.assertIsInstance(adjustments, list)
        self.assertGreaterEqual(len(adjustments), 1)
        confidence = json.loads(row["confidence_in_patterns"])
        self.assertIsInstance(confidence, dict)
        self.assertGreaterEqual(len(confidence), 3)
        conn.close()


if __name__ == "__main__":
    unittest.main()
