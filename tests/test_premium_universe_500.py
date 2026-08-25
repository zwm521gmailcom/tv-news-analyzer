"""Regression tests for the expanded China-inclusive premium universe contract."""
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class PremiumUniverse500Test(unittest.TestCase):
    def test_unavailable_assets_are_replaced_by_unique_live_peers(self):
        from core.universe import _repair_unavailable_assets

        source = {
            "country_etf": ["3140.HK"],
            "credit_bond": ["PIMCO", "USHG"],
            "crypto": ["HYPE-USD", "PI-USD"],
        }

        repaired = _repair_unavailable_assets(source)

        self.assertEqual(repaired["country_etf"], ["2801.HK"])
        self.assertEqual(repaired["credit_bond"], ["EMHY", "HYS"])
        self.assertEqual(repaired["crypto"], ["OP-USD", "MANA-USD"])

    def test_registry_has_one_primary_category_per_unique_ticker(self):
        from core.universe import get_asset_registry, get_categories

        registry = get_asset_registry(force_refresh=True)
        tickers = [asset["ticker"] for asset in registry]
        self.assertEqual(len(tickers), len(set(tickers)))
        self.assertGreaterEqual(len(registry), 400)
        self.assertEqual(set(asset["category"] for asset in registry), set(get_categories()))
        self.assertTrue(all(asset["name_zh"] for asset in registry))

    def test_replanned_categories_do_not_mix_old_country_etf_members(self):
        from core.universe import get_universe

        universe = get_universe(force_refresh=True)
        country = set(universe.get("country_etf", []))
        self.assertNotIn("VTI", country)
        self.assertNotIn("IWM", country)
        self.assertNotIn("EEM", country)
        self.assertNotIn("EFA", country)
        self.assertTrue({"EWJ", "FXI", "INDA", "EWZ"}.issubset(country))

    def test_dynamic_crypto_keeps_one_hundred_unique_symbols(self):
        from core import universe

        dynamic = [f"COIN{i}-USD" for i in range(100)]
        with patch.object(universe, "_fetch_coingecko_top", return_value=dynamic):
            result = universe.get_universe(force_refresh=True)
        self.assertEqual(result["crypto"], dynamic)

    def test_failed_crypto_refresh_uses_one_hundred_symbol_fallback(self):
        from core import universe

        with patch.object(universe, "_fetch_coingecko_top", return_value=None):
            result = universe.get_universe(force_refresh=True)
        self.assertEqual(len(result["crypto"]), 100)
        self.assertEqual(len(set(result["crypto"])), 100)

    def test_registry_metadata_reports_target_and_actual_counts(self):
        from core.universe import get_universe_metadata

        metadata = get_universe_metadata(force_refresh=True)
        self.assertEqual(metadata["target_count"], 550)
        self.assertEqual(metadata["unique_count"], len(metadata["assets"]))
        self.assertIn("category_targets", metadata)
        self.assertEqual(sum(metadata["category_targets"].values()), 550)

    def test_china_assets_cover_multiple_investable_types_with_explicit_names(self):
        from core.universe import get_asset_registry

        registry = {asset["ticker"]: asset for asset in get_asset_registry(force_refresh=True)}
        expected = {
            "000300.SS": "沪深300指数",
            "510300.SS": "沪深300 ETF（A股）",
            "512480.SS": "半导体 ETF（A股）",
            "511010.SS": "中国国债 ETF（A股）",
            "USDCNH=X": "人民币/美元汇率",
            "MCHI": "中国大盘股 ETF（美国上市）",
            "ASHR": "沪深300 ETF（美国上市）",
            "KWEB": "中国互联网 ETF（美国上市）",
        }
        for ticker, name in expected.items():
            self.assertIn(ticker, registry, f"missing China asset {ticker}")
            self.assertEqual(registry[ticker]["name_zh"], name)
        self.assertGreaterEqual(
            sum(1 for asset in registry.values() if any(part in asset["name_zh"] for part in ("中国", "沪深", "上证", "深证", "人民币", "港股", "国债", "城投债", "可转债"))),
            30,
        )

    def test_registry_assigns_country_groups_to_monitored_assets(self):
        from core.universe import get_asset_registry

        registry = {asset["ticker"]: asset for asset in get_asset_registry(force_refresh=False)}
        self.assertEqual(registry["000300.SS"]["country"], "中国")
        self.assertEqual(registry["510300.SS"]["country"], "中国")
        self.assertEqual(registry["512480.SS"]["country"], "中国")
        self.assertEqual(registry["511010.SS"]["country"], "中国")
        self.assertEqual(registry["USDCNH=X"]["country"], "中国")
        self.assertEqual(registry["MCHI"]["country"], "中国")
        self.assertEqual(registry["SPY"]["country"], "美国")
        self.assertEqual(registry["VT"]["country"], "全球/多国")
        self.assertEqual(registry["BTC-USD"]["country"], "加密资产")
        self.assertTrue(all(asset.get("country") for asset in registry.values()))

    def test_common_static_assets_do_not_use_category_ticker_placeholder_names(self):
        from core.universe import get_asset_registry

        registry = {asset["ticker"]: asset for asset in get_asset_registry(force_refresh=False)}
        placeholder_prefixes = (
            "国家/区域 ETF ", "宽基股票 ETF ", "行业股票 ETF ",
            "主权债券与利率 ", "外汇 ",
        )
        for ticker in ("EWU", "EWG", "EWH", "RSP", "SCHB", "VGT", "SOXX", "SGOV", "EURJPY=X"):
            self.assertIn(ticker, registry)
            self.assertFalse(
                registry[ticker]["name_zh"].startswith(placeholder_prefixes),
                f"{ticker} still uses a generic category label: {registry[ticker]['name_zh']}",
            )

    def test_static_non_crypto_assets_have_descriptive_chinese_names(self):
        from core.universe import get_asset_registry

        registry = get_asset_registry(force_refresh=False)
        placeholder_prefixes = (
            "股票指数 ", "宽基股票 ETF ", "行业股票 ETF ", "国家/区域 ETF ",
            "主权债券与利率 ", "公司债与信用 ", "REIT / 房地产 ",
            "农产品商品 ", "综合商品 ", "贵金属 ", "能源 ",
            "工业金属 ", "外汇 ", "加密 ETF / ETP ", "波动率与另类 ",
        )
        leftovers = [
            asset for asset in registry
            if asset["category"] != "crypto" and asset["name_zh"].startswith(placeholder_prefixes)
        ]
        self.assertEqual(leftovers, [], f"unclear placeholder names remain: {leftovers[:5]}")

    def test_expansion_assets_do_not_change_the_legacy_core_200(self):
        from core.universe import get_asset_registry

        registry = get_asset_registry(force_refresh=False)
        self.assertEqual(sum(1 for asset in registry if asset["is_core"]), 200)
        for ticker in ("000300.SS", "510300.SS", "512480.SS", "511010.SS"):
            asset = next(item for item in registry if item["ticker"] == ticker)
            self.assertFalse(asset["is_core"], f"new expansion asset unexpectedly entered core: {ticker}")

    def test_snapshot_universe_normalization_keeps_first_primary_category(self):
        from scripts.build_premium_snapshot import normalize_universe

        normalized = normalize_universe({
            "stock_etf": ["DUP", "SPY"],
            "country_etf": ["DUP", "EWJ"],
            "crypto": ["BTC-USD"],
        })
        flattened = [(category, ticker) for category, tickers in normalized.items() for ticker in tickers]
        self.assertEqual(flattened.count(("stock_etf", "DUP")), 1)
        self.assertNotIn(("country_etf", "DUP"), flattened)


if __name__ == "__main__":
    unittest.main()
