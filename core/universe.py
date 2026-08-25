"""
Universe — 动态拉 Top 100 各资产类别 (v1.2.3+ Phase 2)

各数据源:
- Crypto: CoinGecko `/coins/markets?order=market_cap_desc&per_page=100` (免费、无需 key)
- Stock: 硬编码 Top 25 (无免费 "Top 100 市值" API，Phase 3+ 可接 yfinance screener)
- Commodity: 硬编码 8 个主要大宗商品 (没有真正"Top 100")
- FX: 硬编码 8-10 个主要货币对

缓存 1 天 (snapshot_at 是 unix ts，跨日更新即可)。
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from typing import Optional

import config.settings as s

logger = logging.getLogger(__name__)


# 统一资产注册表（动态部分失败时的兜底）。
# 每个 ticker 只在一个主分类出现；分类目标合计 550，实际可用数量由数据源决定。
CATEGORY_TARGETS: dict[str, int] = {
    "stock_index": 30, "stock_etf": 45, "sector_etf": 55, "country_etf": 45,
    "bond": 40, "credit_bond": 25, "reit": 25, "commodity": 25,
    "commodity_etf": 15, "precious_metals": 30, "energy": 35,
    "industrial_metals": 25, "fx": 25, "crypto": 100, "crypto_etf": 20,
    "volatility": 10,
}

# Keep the original 200-item core set stable while the broader registry grows.
# Expansion assets are appended to their category and stay opt-in through the
# "all assets" view until they are deliberately promoted into this allowlist.
LEGACY_CORE_LIMITS: dict[str, int] = {
    "stock_index": 20,
    "stock_etf": 40,
    "sector_etf": 35,
    "country_etf": 35,
    "bond": 35,
    "credit_bond": 25,
    "reit": 10,
}

_CRYPTO_FALLBACK = [
    "BTC-USD", "ETH-USD", "USDT-USD", "BNB-USD", "SOL-USD", "USDC-USD", "XRP-USD", "DOGE-USD",
    "ADA-USD", "TRX-USD", "AVAX-USD", "SHIB-USD", "LINK-USD", "DOT-USD", "WBTC-USD", "BCH-USD",
    "LEO-USD", "LTC-USD", "TON-USD", "DAI-USD", "UNI-USD", "NEAR-USD", "APT-USD", "ICP-USD",
    "ETC-USD", "XLM-USD", "CRO-USD", "OKB-USD", "MATIC-USD", "FIL-USD", "HBAR-USD", "ATOM-USD",
    "ARB-USD", "LDO-USD", "MKR-USD", "OP-USD", "IMX-USD", "INJ-USD", "VET-USD", "SUI-USD",
    "QNT-USD", "AAVE-USD", "ALGO-USD", "GRT-USD", "STX-USD", "EGLD-USD", "FLOW-USD", "THETA-USD",
    "FTM-USD", "SAND-USD", "MANA-USD", "AXS-USD", "SNX-USD", "EOS-USD", "XTZ-USD", "MANA-USD",
    "NEO-USD", "KCS-USD", "MINA-USD", "KAS-USD", "MNT-USD", "RUNE-USD", "CHZ-USD", "CRV-USD",
    "PAX-USD", "CAKE-USD", "TWT-USD", "BTT-USD", "GALA-USD", "PENDLE-USD", "PEPE-USD", "WIF-USD",
    "BONK-USD", "JASMY-USD", "FET-USD", "RNDR-USD", "TAO-USD", "SEI-USD", "KAVA-USD", "ROSE-USD",
    "IOTA-USD", "XMR-USD", "ZEC-USD", "DASH-USD", "KSM-USD", "COMP-USD", "YFI-USD", "SUSHI-USD",
    "ENS-USD", "BAT-USD", "ZIL-USD", "ONE-USD", "LUNC-USD", "USTC-USD", "LPT-USD", "AR-USD",
    "WLD-USD", "JTO-USD", "PYTH-USD", "ONDO-USD", "MPL-USD",
]

FALLBACK_UNIVERSE: dict[str, list[str]] = {
    "stock_index": [
        "^SPX", "^NDX", "^DJI", "^RUT", "^SPXEW", "^N225", "^FTSE", "^GDAXI", "^HSI", "^IXIC",
        "^STOXX50E", "^FCHI", "^AEX", "^KS11", "^SSEC", "^NSEI", "^BSESN", "^MXX", "^GSPTSE", "^BVSP",
        "000001.SS", "399001.SZ", "000300.SS", "000905.SS", "000852.SS", "000688.SS", "399006.SZ", "000016.SS", "000010.SS", "^HSCE",
    ],
    "stock_etf": [
        "SPY", "VOO", "VTI", "QQQ", "DIA", "IWM", "RSP", "SCHB", "ITOT", "VV", "SCHX", "SPLG",
        "ACWI", "VT", "VEA", "VWO", "EFA", "EEM", "IEMG", "VXUS", "IEFA", "SPDW", "SCHF", "FNDF",
        "QUAL", "USMV", "MTUM", "VUG", "VTV", "DGRO", "SCHD", "NOBL", "HDV", "JEPI", "JEPQ", "DGRW",
        "BND", "AGG", "MUB", "PFF", "510300.SS", "CQQQ", "GXC", "PGJ", "KGRN",
    ],
    "sector_etf": [
        "XLK", "XLF", "XLE", "XLV", "XLY", "XLP", "XLI", "XLU", "XLB", "XLRE", "XLC", "VGT",
        "IYW", "FTEC", "IXN", "SOXX", "SMH", "IGV", "SKYY", "FINX", "KRE", "KBE", "IHF", "XBI",
        "IBB", "XME", "XOP", "OIH", "XRT", "XHB", "ITB", "ICLN", "TAN", "LIT", "PAVE", "JETS",
        "512480.SS", "512760.SS", "515790.SS", "515030.SS", "516160.SS", "512010.SS", "512170.SS", "512880.SS", "512800.SS", "512690.SS",
        "159928.SZ", "159995.SZ", "159915.SZ", "159949.SZ", "159869.SZ", "159766.SZ", "159611.SZ", "516970.SS", "512400.SS", "515050.SS",
    ],
    "country_etf": [
        "EWJ", "FXI", "INDA", "EWZ", "EWU", "EWG", "EWQ", "EWH", "EWS", "EWT", "EWW", "EWC",
        "EWK", "EWN", "EWP", "EWI", "EWA", "EZA", "TUR", "ARGT", "GXG", "EPOL", "GREK", "NORW",
        "KSA", "UAE", "THD", "VNM", "IDX", "MCHI", "KWEB", "ASHR", "FLCH", "FLIN", "FLJP",
        "2800.HK", "2828.HK", "3033.HK", "3088.HK", "3188.HK", "3140.HK", "3067.HK", "3110.HK", "2823.HK", "3032.HK",
    ],
    "bond": [
        "^TNX", "^TYX", "^FVX", "TLT", "IEF", "SHY", "SHV", "BIL", "SGOV", "VGSH", "VGIT", "VGLT",
        "EDV", "ZROZ", "GOVT", "SCHR", "SCHO", "SCHQ", "TMF", "TMV", "IEI", "ILTB", "SPIP", "TIP",
        "SCHP", "VTIP", "STIP", "LTPZ", "TLTW", "BWX", "IGOV", "WIP", "EMB", "VWOB", "BNDX",
        "511010.SS", "511260.SS", "511090.SS", "511220.SS", "511380.SS",
    ],
    "credit_bond": [
        "LQD", "HYG", "VCIT", "VCSH", "VCLT", "JNK", "SJNK", "FALN", "ANGL", "HYLB", "USIG", "IGIB",
        "IGSB", "MUB", "HYD", "PIMCO", "PFF", "PFFD", "PGX", "SPHY", "USHY", "USHG", "BKLN", "SRLN",
        "FLRN", "FLOT", "HYIN",
    ],
    "reit": [
        "VNQ", "IYR", "SCHH", "USRT", "RWR", "REZ", "FREL", "SRVR", "NETL", "INDS", "REM", "MORT",
        "DRV", "SRS", "NURE", "RWX", "REET", "RQI", "RNP", "RFI", "ROOF", "HOMZ", "KBWY", "PSR", "HAUZ",
    ],
    "commodity": [
        "ZW=F", "ZC=F", "ZS=F", "KC=F", "CT=F", "SB=F", "CC=F", "LE=F", "HE=F", "GF=F", "ZO=F", "ZR=F",
        "DBA", "CORN", "WEAT", "SOYB", "CANE", "JO", "COW", "TAGS", "MOO", "RJA", "RJI", "VEGI", "FUD",
    ],
    "commodity_etf": [
        "DBC", "PDBC", "GSG", "GSCI", "COMT", "USCI", "BCI", "CMDY", "GCC", "FTGC", "DJP", "GRN", "COW", "RJI", "DBA", "HAP", "GUNR", "SPGCI",
    ],
    "precious_metals": [
        "GC=F", "SI=F", "PL=F", "PA=F", "GLD", "IAU", "SGOL", "BAR", "AAAU", "OUNZ", "SLV", "SIVR", "PSLV", "PPLT",
        "PALL", "PHYS", "CEF", "GDX", "GDXJ", "RING", "SGDM", "GOEX", "NUGT", "DUST", "AGQ", "ZSL", "UGL", "GLL", "DGL", "DBP",
    ],
    "energy": [
        "CL=F", "BZ=F", "NG=F", "RB=F", "HO=F", "XLE", "XOP", "OIH", "AMLP", "AMJ", "MLPX", "ENFR", "IEO", "IEZ", "FCG",
        "UNG", "UNL", "BOIL", "KOLD", "USO", "BNO", "DBO", "FENY", "VDE", "XES", "PXE", "PXI", "IYE", "ERX", "ERY", "DRIP", "GUSH", "DIG", "DUG", "OILK", "FILL", "MLPA", "MLPB",
    ],
    "industrial_metals": [
        "HG=F", "ALI=F", "NI=F", "COPX", "COPJ", "PICK", "DBB", "REMX", "LIT", "BATT", "LITP", "FCX", "SCCO", "BHP", "RIO", "VALE", "TECK", "AA", "MP", "CLF", "NTR", "MOS", "CENX", "NUE", "STLD", "SLX",
    ],
    "fx": [
        "EURUSD=X", "USDJPY=X", "GBPUSD=X", "USDCHF=X", "AUDUSD=X", "USDCAD=X", "NZDUSD=X", "DX-Y.NYB", "EURJPY=X", "GBPJPY=X",
        "EURGBP=X", "EURCHF=X", "AUDJPY=X", "AUDNZD=X", "NZDJPY=X", "USDMXN=X", "USDZAR=X", "USDTRY=X", "USDNOK=X", "USDSEK=X",
        "USDSGD=X", "USDHKD=X", "USDCNH=X", "USDBRL=X", "USDINR=X",
    ],
    "crypto_etf": [
        "IBIT", "FBTC", "GBTC", "ARKB", "BITB", "HODL", "BRRR", "EZBC", "BTCW", "BTCO", "ETHA", "FETH", "ETHE", "ETHW", "CETH", "QETH", "BTC", "BTF", "BITX", "DEFI",
    ],
    "volatility": ["^VIX", "^VXN", "^VXD", "^RVX", "^OVX", "UVXY", "SVXY", "VXX", "VXZ", "VIXY"],
    "crypto": _CRYPTO_FALLBACK,
}

# Products that are no longer returning a current, sufficiently long history
# from the configured providers are replaced by a live peer in the same
# category. The old rows remain in asset_premium for auditability; only the
# current monitoring registry changes. Exact ticker renames are represented as
# aliases, while different products are explicit replacements.
UNAVAILABLE_REPLACEMENTS: dict[str, dict[str, str]] = {
    "country_etf": {"3140.HK": "2801.HK"},
    "credit_bond": {"PIMCO": "EMHY", "USHG": "HYS"},
    "reit": {"ROOF": "SRET"},
    "commodity": {
        "JO": "ZL=F", "COW": "ZM=F", "RJA": "OJ=F", "RJI": "KE=F", "FUD": "TAGG",
    },
    "commodity_etf": {"GSCI": "COM", "SPGCI": "PIT"},
    "precious_metals": {"DGL": "GLTR"},
    "energy": {"AMJ": "KYN", "FILL": "TPYP"},
    "crypto": {
        "FIGR_HELOC-USD": "WBTC-USD", "HYPE-USD": "OP-USD", "RAIN-USD": "IMX-USD",
        "USDS-USD": "VET-USD", "CC-USD": "GRT-USD", "USYC-USD": "STX-USD",
        "BUIDL-USD": "EGLD-USD", "USDY-USD": "FLOW-USD", "BTW-USD": "THETA-USD",
        "EURSAFO-USD": "SAND-USD", "PI-USD": "MANA-USD", "BCAP-USD": "AXS-USD",
        "EUTBL-USD": "SNX-USD", "JTRSY-USD": "XTZ-USD", "USTB-USD": "NEO-USD",
        "VVV-USD": "MINA-USD", "STABLE-USD": "RUNE-USD", "JAAA-USD": "KAVA-USD",
        "ASTER-USD": "ENS-USD", "MORPHO-USD": "BAT-USD", "PUMP-USD": "ZIL-USD",
        "U-USD": "ONE-USD", "USD1-USD": "LUNC-USD", "USDE-USD": "USTC-USD",
        "WLFI-USD": "LPT-USD",
    },
    "crypto_etf": {"CETH": "ETHU"},
}


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            result.append(value)
    return result


def _repair_unavailable_assets(universe: dict[str, list[str]]) -> dict[str, list[str]]:
    """Replace stale products without changing category targets or uniqueness."""
    repaired = {category: list(values) for category, values in universe.items()}
    occupied = {ticker for values in repaired.values() for ticker in values}
    for category, replacements in UNAVAILABLE_REPLACEMENTS.items():
        values = repaired.get(category, [])
        for old_ticker, new_ticker in replacements.items():
            if old_ticker not in values or new_ticker in occupied:
                continue
            values[values.index(old_ticker)] = new_ticker
            occupied.remove(old_ticker)
            occupied.add(new_ticker)
    return _dedupe_universe(repaired)


def _category_name_zh(category: str) -> str:
    return {
        "stock_index": "股票指数", "stock_etf": "宽基股票 ETF", "sector_etf": "行业股票 ETF",
        "country_etf": "国家/区域 ETF", "bond": "主权债券与利率", "credit_bond": "公司债与信用",
        "reit": "REIT / 房地产", "commodity": "农产品商品", "commodity_etf": "综合商品",
        "precious_metals": "贵金属", "energy": "能源", "industrial_metals": "工业金属",
        "fx": "外汇", "crypto": "加密现货", "crypto_etf": "加密 ETF / ETP", "volatility": "波动率与另类",
    }.get(category, category)


def _asset_name_zh(ticker: str, category: str) -> str:
    from core.ticker_names_zh import get_ticker_name_zh

    known = get_ticker_name_zh(ticker)
    if known != "—":
        return known
    if category == "crypto":
        return f"加密资产 {ticker.removesuffix('-USD')}"
    return f"{_category_name_zh(category)} {ticker}"


# 缓存表: 用 system_state 表存 universe（TTL 24h）
_UNIVERSE_CACHE_KEY = "premium_universe_cache"
_UNIVERSE_TTL_SEC = 24 * 3600


def _read_cache() -> Optional[dict]:
    """从 system_state 表读缓存"""
    try:
        with sqlite3.connect(s.DB_PATH, timeout=5) as conn:
            row = conn.execute(
                "SELECT value, updated_at FROM system_state WHERE key = ?",
                (_UNIVERSE_CACHE_KEY,),
            ).fetchone()
            if not row:
                return None
            value, updated_at = row[0], int(row[1])
            if time.time() - updated_at > _UNIVERSE_TTL_SEC:
                logger.info("universe cache expired (age %ds)", int(time.time() - updated_at))
                return None
            return json.loads(value)
    except Exception as e:
        logger.warning("read universe cache failed: %s", e)
        return None


def _write_cache(universe: dict) -> None:
    """写 system_state 缓存"""
    try:
        with sqlite3.connect(s.DB_PATH, timeout=5) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO system_state (key, value, updated_at) VALUES (?, ?, ?)",
                (_UNIVERSE_CACHE_KEY, json.dumps(universe, ensure_ascii=False), int(time.time())),
            )
            conn.commit()
    except Exception as e:
        logger.warning("write universe cache failed: %s", e)


def _fetch_coingecko_top() -> list[str] | None:
    """从 CoinGecko 公开 API 拉市值 Top 100 crypto ticker (BTC-USD 格式)。

    返回 None 表示失败（API 错误 / 超时 / 限速）。
    """
    try:
        import urllib.request
        url = (
            "https://api.coingecko.com/api/v3/coins/markets"
            "?vs_currency=usd&order=market_cap_desc&per_page=100&page=1"
            "&sparkline=false&price_change_percentage=24h"
        )
        req = urllib.request.Request(url, headers={"User-Agent": "tv-news-analyzer/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        tickers = []
        for coin in data:
            symbol = coin.get("symbol", "").upper()
            # CoinGecko 用 coin.id（小写字符串），但我们要 yfinance 风格: SYMBOL-USD
            if symbol:
                tickers.append(f"{symbol}-USD")
        logger.info("CoinGecko returned %d crypto tickers", len(tickers))
        return tickers
    except Exception as e:
        logger.warning("CoinGecko fetch failed: %s", e)
        return None


def _dedupe_universe(universe: dict[str, list[str]]) -> dict[str, list[str]]:
    """按主分类顺序去重，避免 INSERT OR REPLACE 依赖分类遍历顺序。"""
    seen: set[str] = set()
    result: dict[str, list[str]] = {}
    for category in CATEGORY_TARGETS:
        values = []
        for ticker in _unique(universe.get(category, [])):
            if ticker not in seen:
                seen.add(ticker)
                values.append(ticker)
        result[category] = values[:CATEGORY_TARGETS[category]]
        seen.update(result[category])
    return result


def get_universe(force_refresh: bool = False) -> dict[str, list[str]]:
    """返回最多 550 个唯一 ticker，优先缓存，动态加密失败时使用静态回退。"""
    # 1. 缓存命中
    if not force_refresh:
        cached = _read_cache()
        if cached:
            repaired = _repair_unavailable_assets(cached)
            if repaired != cached:
                _write_cache(repaired)
            return repaired

    # 2. 拉 crypto Top 100；失败或数量不足时用静态回退补齐。
    crypto_full = _fetch_coingecko_top()
    crypto = _unique(crypto_full or [])[:CATEGORY_TARGETS["crypto"]]
    if len(crypto) < CATEGORY_TARGETS["crypto"]:
        crypto = _unique(crypto + FALLBACK_UNIVERSE["crypto"])
        crypto = crypto[:CATEGORY_TARGETS["crypto"]]

    # 3. 静态实体资产类别 + 动态加密资产。
    universe = {category: list(values) for category, values in FALLBACK_UNIVERSE.items()}
    universe["crypto"] = crypto
    universe = _repair_unavailable_assets(_dedupe_universe(universe))

    # 4. 写缓存
    _write_cache(universe)
    return universe


def get_categories() -> list[str]:
    """返回重新规划后的 16 个主分类（按页面显示顺序）。"""
    return list(CATEGORY_TARGETS)


def get_tickers_by_category(category: str) -> list[str]:
    u = get_universe()
    return u.get(category, [])


def get_asset_registry(force_refresh: bool = False) -> list[dict]:
    """返回去重后的资产注册表，供 snapshot/API/前端共用。"""
    universe = get_universe(force_refresh=force_refresh)
    return _build_asset_registry(universe)


def _build_asset_registry(universe: dict[str, list[str]]) -> list[dict]:
    """从已解析的 universe 构建注册表，避免展示层再次触发网络请求。"""
    from core.asset_countries import get_asset_country

    registry: list[dict] = []
    ordinal = 0
    for category in get_categories():
        for category_ordinal, ticker in enumerate(universe.get(category, []), start=1):
            ordinal += 1
            registry.append({
                "ticker": ticker,
                "category": category,
                "name_zh": _asset_name_zh(ticker, category),
                "country": get_asset_country(ticker, category, _asset_name_zh(ticker, category)),
                "is_core": category_ordinal <= LEGACY_CORE_LIMITS.get(category, 0),
                "ordinal": ordinal,
            })
    return registry


def get_cached_asset_registry() -> list[dict]:
    """仅读取 24 小时缓存；缓存不存在时返回空，不触发 CoinGecko 请求。"""
    cached = _read_cache()
    return _build_asset_registry(_repair_unavailable_assets(cached)) if cached else []


def get_static_asset_registry() -> list[dict]:
    """返回不触发网络的静态注册表，供 API 展示元数据使用。"""
    universe = _repair_unavailable_assets(
        _dedupe_universe({category: list(values) for category, values in FALLBACK_UNIVERSE.items()})
    )
    return _build_asset_registry(universe)


def get_asset_metadata(ticker: str | None, category: str | None = None) -> dict:
    """返回单个 ticker 的稳定展示元数据，不触发网络刷新。"""
    if not ticker:
        return {"ticker": ticker, "category": category, "name_zh": "—", "is_core": False}
    registry = get_asset_registry()
    for asset in registry:
        if asset["ticker"] == ticker:
            return asset
    return {
        "ticker": ticker,
        "category": category,
        "name_zh": _asset_name_zh(ticker, category or "asset"),
        "is_core": False,
    }


def get_universe_metadata(force_refresh: bool = False) -> dict:
    """返回资产池目标、实际数量、分类目标和完整注册表。"""
    assets = get_asset_registry(force_refresh=force_refresh)
    counts: dict[str, int] = {category: 0 for category in get_categories()}
    for asset in assets:
        counts[asset["category"]] += 1
    return {
        "target_count": sum(CATEGORY_TARGETS.values()),
        "unique_count": len(assets),
        "category_targets": dict(CATEGORY_TARGETS),
        "category_counts": counts,
        "assets": assets,
    }
