"""
Tests for Premium API (v1.2.3+ Phase 2)

覆盖:
- /api/premium/summary 统计逻辑（高估/低估/中性 + 平均溢价率 + Top 偏离榜）
- /api/premium/by_category 分类返回 + 排序
- /api/premium/ticker/<ticker> 时间序列
- /api/premium/snapshot_at 时光机
- core/universe 缓存行为 + 兜底 fallback
"""
import os
import sys
import time
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import patch, MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from db.database import init_db


def _setup_temp_db():
    fd, path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    import config.settings as s
    old = s.DB_PATH
    s.DB_PATH = path
    import asyncio
    asyncio.run(init_db())
    return path, old


def _teardown_temp_db(path, old_db_path):
    import config.settings as s
    s.DB_PATH = old_db_path
    if os.path.exists(path):
        os.remove(path)


def _seed_asset_premium(db_path: str, rows: list[dict]) -> None:
    """写入测试用的 asset_premium 数据（v1.2.3+ 4-horizon）。"""
    now = int(time.time())
    with sqlite3.connect(db_path) as conn:
        for r in rows:
            conn.execute(
                """INSERT INTO asset_premium
                   (snapshot_at, ticker, category, current_price,
                    ma_200, ma_300, ma_365, ma_400, ma_500,
                    premium_pct_ma200, premium_pct_ma300, premium_pct_ma365,
                    premium_pct_ma400, premium_pct_ma500,
                    data_points, source, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'test', ?)""",
                (
                    r["snapshot_at"], r["ticker"], r["category"], r["current_price"],
                    r.get("ma_200"), r.get("ma_300"), r.get("ma_365"), r.get("ma_400"), r.get("ma_500"),
                    r.get("premium_pct_ma200"), r.get("premium_pct_ma300"),
                    r.get("premium_pct_ma365"), r.get("premium_pct_ma400"), r.get("premium_pct_ma500"),
                    r.get("data_points", 4), now,
                ),
            )
        conn.commit()


class PremiumSummaryApiTest(unittest.TestCase):
    """/api/premium/summary"""

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()
        import web.server as srv
        srv.app.config["TESTING"] = True
        self.client = srv.app.test_client()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_empty_returns_empty_marker(self):
        """空 DB → 返回 empty=True"""
        r = self.client.get("/api/premium/summary")
        j = r.get_json()
        self.assertTrue(j["ok"])
        self.assertTrue(j["empty"])
        self.assertIsNone(j["summary"])

    def test_countries_describe_registry_and_expose_live_coverage(self):
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "000300.SS", "category": "stock_index",
             "current_price": 100, "ma_500": 90, "premium_pct_ma500": 11.11},
            {"snapshot_at": now, "ticker": "SPY", "category": "stock_etf",
             "current_price": 100, "ma_500": 90, "premium_pct_ma500": 11.11},
        ])
        import web.server as srv
        registry = {
            "000300.SS": {"ticker": "000300.SS", "category": "stock_index", "country": "中国"},
            "SPY": {"ticker": "SPY", "category": "stock_etf", "country": "美国"},
            "MISSING": {"ticker": "MISSING", "category": "stock_etf", "country": "中国"},
        }
        with patch.object(srv, "_premium_asset_metadata", return_value=registry):
            j = self.client.get("/api/premium/countries").get_json()
        self.assertTrue(j["ok"])
        self.assertEqual({item["country"] for item in j["items"]}, {"中国", "美国"})
        counts = {item["country"]: item for item in j["items"]}
        self.assertEqual(counts["中国"]["count"], 2)
        self.assertEqual(counts["中国"]["available_count"], 1)
        self.assertEqual(counts["美国"]["count"], 1)
        self.assertEqual(j["total_monitored"], 3)
        self.assertEqual(j["total_available"], 2)

    def test_countries_ignore_stale_rows_even_when_snapshot_is_sparse(self):
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "000300.SS", "category": "stock_index",
             "current_price": 100, "ma_500": 90, "premium_pct_ma500": 11.11},
            {"snapshot_at": now, "ticker": "SPY", "category": "stock_etf",
             "current_price": 100, "ma_500": 90, "premium_pct_ma500": 11.11},
            {"snapshot_at": now, "ticker": "OLD-UNIVERSE", "category": "energy",
             "current_price": 200, "ma_500": 100, "premium_pct_ma500": 100.0},
        ])
        import web.server as srv
        registry = {
            "000300.SS": {"ticker": "000300.SS", "category": "stock_index", "country": "中国"},
            "SPY": {"ticker": "SPY", "category": "stock_etf", "country": "美国"},
            "MISSING": {"ticker": "MISSING", "category": "stock_etf", "country": "中国"},
        }
        with patch.object(srv, "_premium_asset_metadata", return_value=registry):
            j = self.client.get("/api/premium/countries").get_json()
        counts = {item["country"]: item for item in j["items"]}
        self.assertEqual(j["total_available"], 2)
        self.assertEqual(counts["中国"]["available_count"], 1)
        self.assertEqual(counts["美国"]["available_count"], 1)

    def test_summary_country_filter_changes_all_summary_counts(self):
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "000300.SS", "category": "stock_index",
             "current_price": 100, "ma_500": 90, "premium_pct_ma500": 11.11},
            {"snapshot_at": now, "ticker": "SPY", "category": "stock_etf",
             "current_price": 80, "ma_500": 100, "premium_pct_ma500": -20.0},
        ])
        j = self.client.get("/api/premium/summary?country=%E4%B8%AD%E5%9B%BD").get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["totals"]["all"], 1)
        self.assertEqual(j["totals"]["overvalued"], 1)
        self.assertEqual(set(j["by_category"]), {"stock_index"})

    def test_summary_excludes_old_universe_rows_from_current_totals(self):
        from core.universe import get_static_asset_registry

        now = int(time.time())
        registry = get_static_asset_registry()
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": asset["ticker"], "category": asset["category"],
             "current_price": 100, "ma_500": 100, "premium_pct_ma500": 0.0}
            for asset in registry
        ] + [{
            "snapshot_at": now, "ticker": f"OLD-{i}", "category": "energy",
            "current_price": 200, "ma_500": 100, "premium_pct_ma500": 100.0,
        } for i in range(7)])

        j = self.client.get("/api/premium/summary").get_json()
        self.assertEqual(j["totals"]["all"], len(registry))

    def test_summary_excludes_stale_rows_when_current_snapshot_is_sparse(self):
        now = int(time.time())
        registry = {
            "CURRENT": {"ticker": "CURRENT", "category": "energy", "country": "美国"},
            "MISSING-1": {"ticker": "MISSING-1", "category": "energy", "country": "美国"},
            "MISSING-2": {"ticker": "MISSING-2", "category": "energy", "country": "美国"},
        }
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "CURRENT", "category": "energy",
             "current_price": 100, "ma_500": 90, "premium_pct_ma500": 11.11},
            {"snapshot_at": now, "ticker": "OLD-UNIVERSE", "category": "energy",
             "current_price": 200, "ma_500": 100, "premium_pct_ma500": 100.0},
        ])
        import web.server as srv
        with patch.object(srv, "_premium_asset_metadata", return_value=registry):
            j = self.client.get("/api/premium/summary").get_json()
        self.assertEqual(j["totals"]["all"], 1)

    def test_heatmap_country_filter_keeps_category_buckets_linked(self):
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "000300.SS", "category": "stock_index",
             "current_price": 100, "ma_500": 90, "premium_pct_ma500": 11.11},
            {"snapshot_at": now, "ticker": "SPY", "category": "stock_etf",
             "current_price": 80, "ma_500": 100, "premium_pct_ma500": -20.0},
        ])
        items = self.client.get("/api/premium/by_category_heatmap?country=%E4%B8%AD%E5%9B%BD").get_json()["items"]
        index = next(item for item in items if item["category"] == "stock_index")
        etf = next(item for item in items if item["category"] == "stock_etf")
        self.assertEqual(index["valid_count"], 1)
        self.assertEqual(etf["valid_count"], 0)

    def test_summary_overvalued_undervalued_neutral(self):
        """统计：高估/低估/中性 + 平均溢价率"""
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            # 高估 2 个
            {"snapshot_at": now, "ticker": "BTC-USD", "category": "crypto",
             "current_price": 80000, "ma_500": 50000, "premium_pct_ma500": 60.0},
            {"snapshot_at": now, "ticker": "ETH-USD", "category": "crypto",
             "current_price": 3000, "ma_500": 2000, "premium_pct_ma500": 50.0},
            # 低估 2 个
            {"snapshot_at": now, "ticker": "GC=F", "category": "commodity",
             "current_price": 1800, "ma_500": 2200, "premium_pct_ma500": -18.18},
            {"snapshot_at": now, "ticker": "CL=F", "category": "commodity",
             "current_price": 60, "ma_500": 80, "premium_pct_ma500": -25.0},
            # 中性 1 个（sma200 None）
            {"snapshot_at": now, "ticker": "NEW-USD", "category": "crypto",
             "current_price": 1.0, "ma_500": None, "premium_pct_ma500": None},
        ])
        import web.server as srv
        registry = {
            ticker: {"ticker": ticker, "category": category, "country": "美国", "name_zh": name}
            for ticker, category, name in (
                ("BTC-USD", "crypto", "比特币"),
                ("ETH-USD", "crypto", "以太坊"),
                ("GC=F", "commodity", "黄金期货"),
                ("CL=F", "commodity", "WTI原油期货"),
                ("NEW-USD", "crypto", "测试资产"),
            )
        }
        with patch.object(srv, "_premium_asset_metadata", return_value=registry):
            j = self.client.get("/api/premium/summary").get_json()
        self.assertTrue(j["ok"])
        t = j["totals"]
        self.assertEqual(t["all"], 5)
        self.assertGreaterEqual(t["registered"], t["all"])
        self.assertEqual(t["overvalued"], 2)
        self.assertEqual(t["undervalued"], 2)
        self.assertEqual(t["neutral"], 1)
        # avg = (60 + 50 - 18.18 - 25) / 4 = 66.82 / 4 = 16.705 → round to 16.71
        self.assertAlmostEqual(t["avg_premium_pct"], 16.71, delta=0.05)
        self.assertEqual(j["top_overvalued"][0]["name_zh"], "比特币")

    def test_summary_top5_lists(self):
        """Top 5 高估/低估榜"""
        now = int(time.time())
        rows = []
        # 6 个高估（不同溢价率）
        for i, p in enumerate([5, 10, 15, 25, 50, 100]):
            rows.append({
                "snapshot_at": now, "ticker": f"UP{i}", "category": "stock",
                "current_price": 100 * (1 + p / 100), "ma_500": 100,
                "premium_pct_ma500": p,
            })
        # 3 个低估
        for i, p in enumerate([-5, -15, -30]):
            rows.append({
                "snapshot_at": now, "ticker": f"DN{i}", "category": "stock",
                "current_price": 100 * (1 + p / 100), "ma_500": 100,
                "premium_pct_ma500": p,
            })
        _seed_asset_premium(self.db_path, rows)

        j = self.client.get("/api/premium/summary").get_json()
        self.assertEqual(len(j["top_overvalued"]), 5)
        self.assertEqual(j["top_overvalued"][0]["ticker"], "UP5")  # 100%
        self.assertEqual(j["top_overvalued"][-1]["ticker"], "UP1")  # 10%
        self.assertEqual(j["top_overvalued"][0]["premium_pct"], 100.0)
        self.assertEqual(len(j["top_undervalued"]), 3)
        self.assertEqual(j["top_undervalued"][0]["ticker"], "DN2")  # -30%

    def test_summary_by_category(self):
        """按类别统计"""
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "BTC-USD", "category": "crypto",
             "current_price": 100, "ma_500": 80, "premium_pct_ma500": 25.0},
            {"snapshot_at": now, "ticker": "ETH-USD", "category": "crypto",
             "current_price": 50, "ma_500": 60, "premium_pct_ma500": -16.67},
            {"snapshot_at": now, "ticker": "AAPL", "category": "stock",
             "current_price": 200, "ma_500": 180, "premium_pct_ma500": 11.11},
        ])
        import web.server as srv
        registry = {
            ticker: {"ticker": ticker, "category": category, "country": "美国"}
            for ticker, category in (("BTC-USD", "crypto"), ("ETH-USD", "crypto"), ("AAPL", "stock"))
        }
        with patch.object(srv, "_premium_asset_metadata", return_value=registry):
            j = self.client.get("/api/premium/summary").get_json()
        cat = j["by_category"]
        self.assertEqual(cat["crypto"]["count"], 2)
        self.assertEqual(cat["crypto"]["overvalued"], 1)
        self.assertEqual(cat["crypto"]["undervalued"], 1)
        self.assertEqual(cat["stock"]["count"], 1)
        self.assertEqual(cat["stock"]["overvalued"], 1)

    def test_category_stats_include_median_breadth_and_500d_completeness(self):
        """类别统计用中位数，并明确长期数据完整率。"""
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "E1", "category": "energy", "current_price": 101, "ma_500": 100, "premium_pct_ma500": 1.0},
            {"snapshot_at": now, "ticker": "E2", "category": "energy", "current_price": 102, "ma_500": 100, "premium_pct_ma500": 2.0},
            {"snapshot_at": now, "ticker": "E3", "category": "energy", "current_price": 200, "ma_500": 100, "premium_pct_ma500": 100.0},
            {"snapshot_at": now, "ticker": "E4", "category": "energy", "current_price": 100, "ma_500": None, "premium_pct_ma500": None},
        ])
        j = self.client.get("/api/premium/summary").get_json()
        stats = j["by_category"]["energy"]
        self.assertEqual(stats["valid_count"], 3)
        self.assertEqual(stats["median_premium_pct"], 2.0)
        self.assertEqual(stats["overvalued_pct"], 100.0)
        self.assertEqual(stats["complete_500d_pct"], 75.0)

    def test_heatmap_exposes_robust_category_stats(self):
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "H1", "category": "energy", "current_price": 101, "ma_500": 100, "premium_pct_ma500": 1.0},
            {"snapshot_at": now, "ticker": "H2", "category": "energy", "current_price": 200, "ma_500": 100, "premium_pct_ma500": 100.0},
        ])
        items = self.client.get("/api/premium/by_category_heatmap").get_json()["items"]
        energy = next(item for item in items if item["category"] == "energy")
        self.assertEqual(energy["total"], 35)
        self.assertEqual(energy["valid_count"], 2)
        self.assertEqual(energy["median_premium_pct"], 50.5)
        self.assertAlmostEqual(energy["complete_500d_pct"], round(2 / 35 * 100, 2))

    def test_heatmap_contains_core_assets_card(self):
        from core.universe import get_static_asset_registry

        now = int(time.time())
        core = get_static_asset_registry()[0]
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": core["ticker"], "category": core["category"],
             "current_price": 101, "ma_500": 100, "premium_pct_ma500": 1.0},
        ])
        items = self.client.get("/api/premium/by_category_heatmap").get_json()["items"]
        core_card = next(item for item in items if item["category"] == "core_assets")
        self.assertEqual(core_card["total"], 200)
        self.assertEqual(core_card["valid_count"], 1)


class PremiumByCategoryApiTest(unittest.TestCase):

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()
        import web.server as srv
        srv.app.config["TESTING"] = True
        self.client = srv.app.test_client()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_returns_only_category(self):
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "BTC-USD", "category": "crypto",
             "current_price": 100, "ma_500": 80, "premium_pct_ma500": 25.0},
            {"snapshot_at": now, "ticker": "ETH-USD", "category": "crypto",
             "current_price": 50, "ma_500": 60, "premium_pct_ma500": -16.67},
            {"snapshot_at": now, "ticker": "AAPL", "category": "stock",
             "current_price": 200, "ma_500": 180, "premium_pct_ma500": 11.11},
        ])
        j = self.client.get("/api/premium/by_category?category=crypto").get_json()
        self.assertEqual(j["count"], 2)
        self.assertTrue(all(item["category"] == "crypto" for item in j["items"]))
        names = {item["ticker"]: item["name_zh"] for item in j["items"]}
        self.assertEqual(names["BTC-USD"], "比特币")
        self.assertIn("name_zh", j["items"][0])

    def test_returns_365_fields(self):
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "BTC-USD", "category": "crypto",
             "current_price": 100, "ma_365": 80, "premium_pct_ma365": 25.0},
        ])
        item = self.client.get("/api/premium/by_category?category=crypto").get_json()["items"][0]
        self.assertEqual(item["ma_365"], 80.0)
        self.assertEqual(item["premium_pct_ma365"], 25.0)

    def test_core_assets_category_returns_only_core_registry_members(self):
        from core.universe import get_static_asset_registry

        now = int(time.time())
        registry = get_static_asset_registry()
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": registry[0]["ticker"], "category": registry[0]["category"],
             "current_price": 101, "ma_500": 100, "premium_pct_ma500": 1.0},
            {"snapshot_at": now, "ticker": registry[250]["ticker"], "category": registry[250]["category"],
             "current_price": 102, "ma_500": 100, "premium_pct_ma500": 2.0},
        ])
        j = self.client.get("/api/premium/by_category?category=core_assets&limit=all").get_json()
        self.assertEqual(j["count"], 200)
        self.assertIn(registry[0]["ticker"], {item["ticker"] for item in j["items"]})
        self.assertTrue(all(item["is_core"] for item in j["items"]))

    def test_sorted_by_abs_premium(self):
        """按 |premium_pct_ma500| 降序排"""
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "X1", "category": "stock",
             "current_price": 100, "ma_500": 95, "premium_pct_ma500": 5.0},
            {"snapshot_at": now, "ticker": "X2", "category": "stock",
             "current_price": 100, "ma_500": 50, "premium_pct_ma500": 100.0},
            {"snapshot_at": now, "ticker": "X3", "category": "stock",
             "current_price": 100, "ma_500": 80, "premium_pct_ma500": 25.0},
        ])
        j = self.client.get("/api/premium/by_category?category=stock").get_json()
        tickers = [item["ticker"] for item in j["items"]]
        self.assertEqual(tickers, ["X2", "X3", "X1"])

    def test_limit(self):
        now = int(time.time())
        rows = [
            {"snapshot_at": now, "ticker": f"T{i}", "category": "stock",
             "current_price": 100 + i, "ma_500": 100, "premium_pct_ma500": float(i)}
            for i in range(20)
        ]
        _seed_asset_premium(self.db_path, rows)
        j = self.client.get("/api/premium/by_category?category=stock&limit=5").get_json()
        self.assertEqual(j["count"], 5)

    def test_all_category_returns_every_asset_when_limit_is_all(self):
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": f"ALL{i}", "category": "energy", "current_price": 100 + i,
             "ma_500": 100, "premium_pct_ma500": float(i)}
            for i in range(120)
        ])
        j = self.client.get("/api/premium/by_category?category=all&limit=all").get_json()
        self.assertTrue(j["ok"])
        from core.universe import get_static_asset_registry
        expected = len(get_static_asset_registry())
        self.assertEqual(j["count"], expected)
        self.assertEqual(len(j["items"]), expected)

    def test_all_category_does_not_drop_low_premium_rows_when_history_has_old_assets(self):
        """Registry rows must survive SQL limiting when old-universe rows remain in history."""
        from core.universe import get_static_asset_registry

        now = int(time.time())
        registry = get_static_asset_registry()
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": asset["ticker"], "category": asset["category"],
             "current_price": 100, "ma_500": 100, "premium_pct_ma500": 0.0}
            for asset in registry
        ] + [{
            "snapshot_at": now, "ticker": "OLD-UNIVERSE", "category": "energy",
            "current_price": 200, "ma_500": 100, "premium_pct_ma500": 100.0,
        }])

        j = self.client.get("/api/premium/by_category?category=all&limit=all").get_json()

        self.assertEqual(j["count"], len(registry))
        self.assertEqual(j["available_count"], len(registry))
        self.assertEqual(j["missing_count"], 0)

    def test_all_category_country_filter_returns_only_that_country(self):
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "000300.SS", "category": "stock_index",
             "current_price": 100, "ma_500": 90, "premium_pct_ma500": 11.11},
            {"snapshot_at": now, "ticker": "SPY", "category": "stock_etf",
             "current_price": 80, "ma_500": 100, "premium_pct_ma500": -20.0},
        ])
        j = self.client.get("/api/premium/by_category?category=all&limit=all&country=%E4%B8%AD%E5%9B%BD").get_json()
        self.assertTrue(j["ok"])
        self.assertTrue(j["items"])
        self.assertTrue(all(item["country"] == "中国" for item in j["items"]))
        self.assertIn("000300.SS", {item["ticker"] for item in j["items"]})
        self.assertNotIn("SPY", {item["ticker"] for item in j["items"]})

    def test_country_filtered_detail_keeps_registry_assets_and_marks_missing(self):
        """国家筛选的明细保留监控清单资产，并标记没有当前行情的行。"""
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "000300.SS", "category": "stock_index",
             "current_price": 100, "ma_500": 90, "premium_pct_ma500": 11.11},
            {"snapshot_at": now, "ticker": "SPY", "category": "stock_etf",
             "current_price": 80, "ma_500": 100, "premium_pct_ma500": -20.0},
        ])
        registry = {
            "000300.SS": {"ticker": "000300.SS", "category": "stock_index", "country": "中国", "name_zh": "沪深300指数"},
            "ASHR": {"ticker": "ASHR", "category": "country_etf", "country": "中国", "name_zh": "沪深300 ETF"},
            "SPY": {"ticker": "SPY", "category": "stock_etf", "country": "美国", "name_zh": "标普500 ETF"},
        }
        import web.server as srv
        with patch.object(srv, "_premium_asset_metadata", return_value=registry):
            j = self.client.get("/api/premium/by_category?category=all&limit=all&country=%E4%B8%AD%E5%9B%BD").get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["count"], 2)
        self.assertEqual(j["available_count"], 1)
        self.assertEqual(j["missing_count"], 1)
        self.assertEqual({item["ticker"] for item in j["items"]}, {"000300.SS", "ASHR"})
        missing = next(item for item in j["items"] if item["ticker"] == "ASHR")
        self.assertEqual(missing["data_quality"], "unavailable")

    def test_country_heatmap_total_matches_latest_snapshot_scope(self):
        """国家筛选下热图 total 应与当前快照条数一致，而不是注册表条数。"""
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "000300.SS", "category": "stock_index",
             "current_price": 100, "ma_500": 90, "premium_pct_ma500": 11.11},
            {"snapshot_at": now, "ticker": "SPY", "category": "stock_etf",
             "current_price": 80, "ma_500": 100, "premium_pct_ma500": -20.0},
        ])
        registry = {
            "000300.SS": {"ticker": "000300.SS", "category": "stock_index", "country": "中国", "name_zh": "沪深300指数"},
            "ASHR": {"ticker": "ASHR", "category": "country_etf", "country": "中国", "name_zh": "沪深300 ETF"},
            "SPY": {"ticker": "SPY", "category": "stock_etf", "country": "美国", "name_zh": "标普500 ETF"},
        }
        import web.server as srv
        with patch.object(srv, "_premium_asset_metadata", return_value=registry):
            items = self.client.get("/api/premium/by_category_heatmap?country=%E4%B8%AD%E5%9B%BD").get_json()["items"]
        all_assets = next(item for item in items if item["category"] == "all_assets")
        index = next(item for item in items if item["category"] == "stock_index")
        country_etf = next(item for item in items if item["category"] == "country_etf")
        self.assertEqual(all_assets["total"], 1)
        self.assertEqual(index["total"], 1)
        self.assertEqual(country_etf["total"], 0)

    def test_all_category_includes_registry_assets_without_snapshot(self):
        """全部资产视图必须把没有行情的注册标的也显示出来，而不是隐式隐藏。"""
        from core.universe import get_static_asset_registry

        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "TEST-ONLY", "category": "energy",
             "current_price": 100, "ma_500": 100, "premium_pct_ma500": 0.0},
        ])
        registry = get_static_asset_registry()
        j = self.client.get("/api/premium/by_category?category=all&limit=all").get_json()
        self.assertTrue(j["ok"])
        self.assertEqual(j["count"], len(registry))
        missing = next(item for item in j["items"] if item["ticker"] == registry[0]["ticker"])
        self.assertEqual(missing["data_quality"], "unavailable")
        self.assertIsNone(missing["current_price"])

    def test_empty_db(self):
        j = self.client.get("/api/premium/by_category?category=crypto").get_json()
        self.assertEqual(j["count"], 0)
        self.assertEqual(j["items"], [])


class PremiumTickerApiTest(unittest.TestCase):

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()
        import web.server as srv
        srv.app.config["TESTING"] = True
        self.client = srv.app.test_client()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_returns_time_series(self):
        """单个 ticker 的历史序列"""
        now = int(time.time())
        rows = []
        for i in range(5):
            rows.append({
                "snapshot_at": now - i * 86400,
                "ticker": "BTC-USD", "category": "crypto",
                "current_price": 50000 + i * 1000,
                "ma_500": 45000, "premium_pct_ma500": (50000 + i * 1000 - 45000) / 45000 * 100,
            })
        _seed_asset_premium(self.db_path, rows)
        j = self.client.get("/api/premium/ticker/BTC-USD?days=7").get_json()
        self.assertEqual(j["count"], 5)
        self.assertEqual(j["ticker"], "BTC-USD")
        self.assertIn("ma_365", j["history"][0])
        # 升序排列（sparkline 用）
        for i in range(j["count"] - 1):
            self.assertLessEqual(j["history"][i]["snapshot_at"], j["history"][i + 1]["snapshot_at"])

    def test_tv_to_yfinance_normalization(self):
        """TV 风格 ticker 应被规范化查询"""
        now = int(time.time())
        _seed_asset_premium(self.db_path, [
            {"snapshot_at": now, "ticker": "BTC-USD", "category": "crypto",
             "current_price": 50000, "ma_500": 45000, "premium_pct_ma500": 11.11},
        ])
        # BTCUSD (TV 风格) 应匹配 BTC-USD
        j = self.client.get("/api/premium/ticker/BTCUSD?days=7").get_json()
        self.assertEqual(j["ticker"], "BTC-USD")
        self.assertEqual(j["count"], 1)

    def test_no_data_returns_empty(self):
        j = self.client.get("/api/premium/ticker/UNKNOWN?days=7").get_json()
        self.assertEqual(j["count"], 0)
        self.assertEqual(j["history"], [])


class PremiumSnapshotAtApiTest(unittest.TestCase):

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()
        import web.server as srv
        srv.app.config["TESTING"] = True
        self.client = srv.app.test_client()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_missing_ts(self):
        r = self.client.get("/api/premium/snapshot_at")
        self.assertEqual(r.status_code, 400)
        self.assertIn("ts", r.get_json()["error"])

    def test_returns_historical_state(self):
        """返回指定时间点的所有 ticker 状态"""
        old_ts = int(time.time()) - 7 * 86400  # 7 天前
        new_ts = int(time.time())

        _seed_asset_premium(self.db_path, [
            {"snapshot_at": old_ts, "ticker": "BTC-USD", "category": "crypto",
             "current_price": 60000, "ma_500": 50000, "premium_pct_ma500": 20.0},
            {"snapshot_at": new_ts, "ticker": "BTC-USD", "category": "crypto",
             "current_price": 80000, "ma_500": 50000, "premium_pct_ma500": 60.0},
        ])

        # 查询 old_ts → 应该看到 60000
        j = self.client.get(f"/api/premium/snapshot_at?ts={old_ts}").get_json()
        self.assertEqual(j["count"], 1)
        self.assertAlmostEqual(j["items"][0]["current_price"], 60000)
        self.assertEqual(j["items"][0]["name_zh"], "比特币")


class PremiumTickerNameTest(unittest.TestCase):
    """静态 ticker → 中文名称映射。"""

    def test_known_unknown_and_empty_tickers(self):
        from core.ticker_names_zh import get_ticker_name_zh

        self.assertEqual(get_ticker_name_zh("BTC-USD"), "比特币")
        self.assertEqual(get_ticker_name_zh("UNKNOWN-USD"), "—")
        self.assertEqual(get_ticker_name_zh(""), "—")


class UniverseTest(unittest.TestCase):
    """core/universe 动态 + fallback"""

    def setUp(self):
        self.db_path, self.old_db_path = _setup_temp_db()

    def tearDown(self):
        _teardown_temp_db(self.db_path, self.old_db_path)

    def test_returns_all_categories(self):
        from core.universe import get_universe
        u = get_universe(force_refresh=True)
        # v1.2.3+: 12 个现实资产类别（crypto 头部 + 11 个传统资产类别）
        self.assertIn("crypto", u)
        self.assertIn("stock_index", u)
        self.assertIn("stock_etf", u)
        self.assertIn("sector_etf", u)
        self.assertIn("bond", u)
        self.assertIn("reit", u)
        self.assertIn("commodity", u)
        self.assertIn("commodity_etf", u)
        self.assertIn("fx", u)
        self.assertIn("country_etf", u)
        self.assertIn("volatility", u)
        self.assertIn("crypto_etf", u)

    def test_fallback_when_coingecko_fails(self):
        """CoinGecko 失败时用 100 个静态 crypto fallback"""
        from core import universe
        from core.universe import get_universe
        with patch.object(universe, "_fetch_coingecko_top", return_value=None):
            u = get_universe(force_refresh=True)
            self.assertEqual(len(u["crypto"]), 100)
            # 其他类别不变
            self.assertIn("stock_etf", u)
            self.assertIn("sector_etf", u)

    def test_coingecko_success_uses_first_n(self):
        """CoinGecko 成功时保留前 100 个唯一资产"""
        from core import universe
        from core.universe import get_universe
        # mock 返回 120 个 → 应该取前 100
        mock_data = [f"T{i}-USD" for i in range(120)]
        with patch.object(universe, "_fetch_coingecko_top", return_value=mock_data):
            u = get_universe(force_refresh=True)
        self.assertEqual(u["crypto"], mock_data[:100])

    def test_cache_written_and_read(self):
        """缓存写入 + 读取（24h TTL）"""
        from core import universe
        from core.universe import get_universe, _read_cache, _write_cache

        # 写一次
        _write_cache({"crypto": ["X-USD"], "stock": ["A"], "commodity": [], "fx": []})
        # 读
        cached = _read_cache()
        self.assertIsNotNone(cached)
        self.assertEqual(cached["crypto"], ["X-USD"])

    def test_cache_expired(self):
        """过期缓存返回 None"""
        from core.universe import _read_cache, _write_cache
        import sqlite3 as sql3

        _write_cache({"crypto": ["X"], "stock": [], "commodity": [], "fx": []})

        # 手动把 updated_at 改成 25h 前
        with sql3.connect(self.db_path, timeout=5) as conn:
            conn.execute("UPDATE system_state SET updated_at = ? WHERE key = ?",
                         (int(time.time()) - 25 * 3600, "premium_universe_cache"))
            conn.commit()
        # 读应该返回 None
        self.assertIsNone(_read_cache())


class TestEffectivePremiumHelper(unittest.TestCase):
    """v1.2.3+ _effective_premium 兜底链测试。

    设计：4-horizon 估值（ma_500/400/300/200）中任一有值就用最久那个，
    全 NULL 返 None。保证端点在前几个 horizon 拿不到数据时仍能显示。
    """

    def test_ma500_preferred(self):
        """ma_500 有值就用 ma_500"""
        from web.server import _effective_premium
        row = {"premium_pct_ma500": 10.5, "premium_pct_ma400": 8.0, "premium_pct_ma300": 5.0, "premium_pct_ma200": 2.0}
        self.assertEqual(_effective_premium(row), 10.5)

    def test_fallback_ma400(self):
        """ma_500 NULL → 回退 ma_400"""
        from web.server import _effective_premium
        row = {"premium_pct_ma500": None, "premium_pct_ma400": 7.5, "premium_pct_ma300": 5.0, "premium_pct_ma200": 2.0}
        self.assertEqual(_effective_premium(row), 7.5)

    def test_fallback_ma300(self):
        """ma_500/400 NULL → 回退 ma_300"""
        from web.server import _effective_premium
        row = {"premium_pct_ma500": None, "premium_pct_ma400": None, "premium_pct_ma300": -3.2, "premium_pct_ma200": 1.0}
        self.assertEqual(_effective_premium(row), -3.2)

    def test_fallback_ma365(self):
        """ma_500/400 NULL → 回退 ma_365"""
        from web.server import _effective_premium
        row = {"premium_pct_ma500": None, "premium_pct_ma400": None,
               "premium_pct_ma365": 4.2, "premium_pct_ma300": 3.0, "premium_pct_ma200": 1.0}
        self.assertEqual(_effective_premium(row), 4.2)

    def test_fallback_ma200(self):
        """只有 ma_200 有值 → 用 ma_200"""
        from web.server import _effective_premium
        row = {"premium_pct_ma500": None, "premium_pct_ma400": None, "premium_pct_ma300": None, "premium_pct_ma200": 0.5}
        self.assertEqual(_effective_premium(row), 0.5)

    def test_all_null(self):
        """全 NULL → None"""
        from web.server import _effective_premium
        row = {"premium_pct_ma500": None, "premium_pct_ma400": None, "premium_pct_ma300": None, "premium_pct_ma200": None}
        self.assertIsNone(_effective_premium(row))

    def test_zero_is_value(self):
        """0 是有效值（高估/低估 = 0 中性），不能被 falsy 跳过"""
        from web.server import _effective_premium
        row = {"premium_pct_ma500": 0.0, "premium_pct_ma400": None, "premium_pct_ma300": None, "premium_pct_ma200": None}
        self.assertEqual(_effective_premium(row), 0.0)

    def test_missing_keys(self):
        """row 缺字段（dict 不全）→ 不抛异常"""
        from web.server import _effective_premium
        # 完全没 premium_pct_* 键
        self.assertIsNone(_effective_premium({}))
        # 只有 ma_500
        self.assertEqual(_effective_premium({"premium_pct_ma500": 5.0}), 5.0)


if __name__ == "__main__":
    unittest.main()
