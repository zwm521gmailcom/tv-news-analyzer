"""
Tests for premium update log endpoint (v1.2.3+ Phase 4 enhancement).

覆盖:
- /api/premium/available_snapshots?page=N&page_size=M 分页
- total / total_pages / has_prev / has_next 字段
- 每条 snapshot 包含: ticker_count, avg_premium_pct, over/under/neutral count, created_at
- ?limit=N 旧版向后兼容
- 边界: page=0, page_size=0, page 超界 → 兜底
- COALESCE 兜底链生效（ma_200 拿不到时 ma_500 算）
"""
import os
import sys
import time
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _setup_temp_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    import config.settings as s
    old = s.DB_PATH
    s.DB_PATH = path
    return path, old


def _seed_snapshots(db_path: str, snapshots: list[dict]) -> None:
    """写入 N 个 snapshot（每个含若干 ticker）模拟历史 log。"""
    now = int(time.time())
    with sqlite3.connect(db_path) as conn:
        for i, snap in enumerate(snapshots):
            snap_ts = snap["snapshot_at"]
            for t in snap["tickers"]:
                conn.execute(
                    """INSERT INTO asset_premium
                       (snapshot_at, ticker, category, current_price, created_at,
                        premium_pct_ma200, premium_pct_ma500, data_points, source)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'test')""",
                    (
                        snap_ts,
                        t["ticker"],
                        t.get("category", "crypto"),
                        t.get("current_price", 100.0),
                        now + i * 60,  # 60s 间隔
                        t.get("p200"),
                        t.get("p500"),
                        4,
                    ),
                )
        conn.commit()


class UpdateLogApiTest(unittest.TestCase):
    """/api/premium/available_snapshots 分页模式。"""

    def setUp(self):
        self.db_path, self._old_db = _setup_temp_db()
        from db.database import init_db
        import asyncio
        asyncio.run(init_db())
        # 注入 5 个 snapshot（每天 1 个），第 1 个用 ma_200（ma_500 模拟拿不到）
        base = int(datetime(2026, 8, 1, 0, 0, 0, tzinfo=timezone(timedelta(hours=8))).timestamp())
        snapshots = []
        for d in range(5):
            snapshots.append({
                "snapshot_at": base + d * 86400,
                "tickers": [
                    {"ticker": f"BTC-{d}", "category": "crypto", "current_price": 50000 + d * 1000,
                     "p200": 5.0 + d, "p500": None},  # 只有 ma_200
                    {"ticker": f"ETH-{d}", "category": "crypto", "current_price": 2500,
                     "p200": -3.0, "p500": -2.5},  # 两个都有
                    {"ticker": f"AAPL-{d}", "category": "stock", "current_price": 180,
                     "p200": None, "p500": None},  # 全 None
                ],
            })
        _seed_snapshots(self.db_path, snapshots)

    def tearDown(self):
        import config.settings as s
        s.DB_PATH = self._old_db
        try:
            os.unlink(self.db_path)
        except FileNotFoundError:
            pass

    def _get_log(self, page=1, page_size=20):
        """直接调 server 端点，绕过 Flask test_client 依赖。"""
        from web.server import app
        with app.test_client() as c:
            r = c.get(f"/api/premium/available_snapshots?page={page}&page_size={page_size}")
            return r.get_json()

    def test_pagination_default(self):
        """默认 page=1 page_size=20"""
        j = self._get_log()
        self.assertTrue(j["ok"])
        self.assertEqual(j["page"], 1)
        self.assertEqual(j["page_size"], 20)
        self.assertEqual(j["total"], 5)
        self.assertEqual(j["total_pages"], 1)
        self.assertFalse(j["has_prev"])
        self.assertFalse(j["has_next"])
        self.assertEqual(len(j["snapshots"]), 5)

    def test_pagination_first_page(self):
        """page=1 page_size=2 → 2 条 + has_next=True"""
        j = self._get_log(page=1, page_size=2)
        self.assertEqual(j["total"], 5)
        self.assertEqual(j["total_pages"], 3)
        self.assertEqual(len(j["snapshots"]), 2)
        self.assertFalse(j["has_prev"])
        self.assertTrue(j["has_next"])

    def test_pagination_middle_page(self):
        """page=2 page_size=2 → 2 条 + 两侧都有翻页"""
        j = self._get_log(page=2, page_size=2)
        self.assertEqual(len(j["snapshots"]), 2)
        self.assertTrue(j["has_prev"])
        self.assertTrue(j["has_next"])

    def test_pagination_last_page_partial(self):
        """最后一页部分填：page=3 page_size=2 → 1 条 + has_next=False"""
        j = self._get_log(page=3, page_size=2)
        self.assertEqual(len(j["snapshots"]), 1)
        self.assertTrue(j["has_prev"])
        self.assertFalse(j["has_next"])

    def test_pagination_out_of_range(self):
        """page 超过总页数 → 空数组，不报错"""
        j = self._get_log(page=99, page_size=20)
        self.assertEqual(j["total"], 5)
        self.assertEqual(len(j["snapshots"]), 0)
        self.assertEqual(j["has_prev"], True)
        self.assertEqual(j["has_next"], False)

    def test_log_includes_metadata(self):
        """每条 log 含 ticker_count, category_count, avg_premium_pct, over/under/neutral count"""
        j = self._get_log(page=1, page_size=1)
        snap = j["snapshots"][0]
        # 必含字段
        for k in ("snapshot_at", "snapshot_at_iso", "ticker_count", "category_count",
                  "avg_premium_pct", "overvalued_count", "undervalued_count",
                  "neutral_count", "created_at", "created_at_iso"):
            self.assertIn(k, snap, f"missing key: {k}")
        # 第 5 个 snapshot（最新）: 2 crypto + 1 stock = 3 ticker, 2 category
        self.assertEqual(snap["ticker_count"], 3)
        self.assertEqual(snap["category_count"], 2)
        # BTC-4: p200=9.0, p500=None → 用 p200=9.0 算 over
        # ETH-4: p200=-3.0, p500=-2.5 → 用 ma_500=-2.5 算 under
        # AAPL-4: p200=None, p500=None → neutral
        # overvalued=1, undervalued=1, neutral=1
        self.assertEqual(snap["overvalued_count"], 1)
        self.assertEqual(snap["undervalued_count"], 1)
        self.assertEqual(snap["neutral_count"], 1)

    def test_coalesce_fallback_ma200(self):
        """ma_500 NULL 时回退 ma_200（COALESCE 兜底链）"""
        j = self._get_log(page=1, page_size=1)
        snap = j["snapshots"][0]
        # BTC-4: p200=9.0 (positive) → 应被算 overvalued
        # 而 BTC-4 的 p500=None → 如果只查 ma_500 会被算 neutral
        # COALESCE 让它正确归类为 overvalued
        self.assertEqual(snap["overvalued_count"], 1)

    def test_log_ordered_newest_first(self):
        """按 snapshot_at DESC 排序"""
        j = self._get_log(page=1, page_size=5)
        timestamps = [s["snapshot_at"] for s in j["snapshots"]]
        self.assertEqual(timestamps, sorted(timestamps, reverse=True))

    def test_backward_compat_limit_mode(self):
        """?limit=N 旧 API 行为不变"""
        from web.server import app
        with app.test_client() as c:
            r = c.get("/api/premium/available_snapshots?limit=3")
            j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["count"], 3)
        self.assertEqual(len(j["snapshots"]), 3)
        # 旧版不带 page/total_pages 字段
        self.assertNotIn("page", j)
        self.assertNotIn("total", j)

    def test_edge_zero_page(self):
        """page=0 兜底到 page=1"""
        j = self._get_log(page=0, page_size=2)
        self.assertEqual(j["page"], 1)
        self.assertEqual(len(j["snapshots"]), 2)

    def test_edge_zero_page_size(self):
        """page_size=0 兜底到 page_size=1"""
        j = self._get_log(page=1, page_size=0)
        self.assertEqual(j["page_size"], 1)
        self.assertEqual(len(j["snapshots"]), 1)

    def test_edge_huge_page_size_capped(self):
        """page_size > 200 上限封顶"""
        j = self._get_log(page=1, page_size=999)
        self.assertEqual(j["page_size"], 200)


if __name__ == "__main__":
    unittest.main()
