"""Country/region exposure classification for the premium asset registry."""
from __future__ import annotations


_CHINA_TICKERS = {
    "^SSEC", "^HSCE", "000001.SS", "399001.SZ", "000300.SS", "000905.SS", "000852.SS",
    "000688.SS", "399006.SZ", "000016.SS", "000010.SS", "510300.SS", "CQQQ", "GXC", "PGJ", "KGRN",
    "FXI", "EWH", "MCHI", "KWEB", "ASHR", "FLCH", "2800.HK", "2828.HK", "3033.HK", "3088.HK",
    "3188.HK", "3140.HK", "3067.HK", "3110.HK", "2823.HK", "3032.HK", "511010.SS", "511260.SS",
    "511090.SS", "511220.SS", "511380.SS", "USDCNH=X",
}

_COUNTRY_ETF_COUNTRIES = {
    "EWJ": "日本", "INDA": "印度", "EWZ": "巴西", "EWU": "英国", "EWG": "德国", "EWQ": "法国",
    "EWS": "新加坡", "EWT": "台湾地区", "EWW": "墨西哥", "EWC": "加拿大", "EWK": "比利时",
    "EWN": "荷兰", "EWP": "西班牙", "EWI": "意大利", "EWA": "澳大利亚", "EZA": "南非",
    "TUR": "土耳其", "ARGT": "阿根廷", "GXG": "哥伦比亚", "EPOL": "波兰", "GREK": "希腊",
    "NORW": "挪威", "KSA": "沙特阿拉伯", "UAE": "阿联酋", "THD": "泰国", "VNM": "越南",
    "IDX": "印度尼西亚", "FLIN": "印度", "FLJP": "日本",
}

_GLOBAL_TICKERS = {
    "ACWI", "VT", "VEA", "VWO", "EFA", "EEM", "IEMG", "VXUS", "IEFA", "SPDW", "SCHF", "FNDF",
    "GSG", "GSCI", "COMT", "USCI", "BCI", "CMDY", "GCC", "FTGC", "DJP", "GRN", "HAP", "GUNR",
    "SPGCI", "BWX", "IGOV", "WIP", "EMB", "VWOB", "BNDX", "RJA", "RJI", "MOO", "VEGI", "FILL",
    "COPJ", "PICK", "REMX", "RING", "REET", "RWX", "ICLN", "TAN", "IXN", "KGRN",
}

_US_INDEXES = {"^SPX", "^NDX", "^DJI", "^RUT", "^SPXEW", "^IXIC", "^VIX", "^RVX", "^OVX", "^VXN", "^VXD"}
_US_LISTED_CATEGORIES = {"stock_etf", "sector_etf", "bond", "credit_bond", "reit", "volatility", "crypto_etf"}


def get_asset_country(ticker: str | None, category: str | None, name_zh: str | None = None) -> str:
    """Return a stable exposure group for a monitored asset.

    The values are display/filter groups, not legal domicile claims.  Global
    and non-country instruments remain selectable so filtering never silently
    drops monitored assets from the "all" view.
    """
    ticker = (ticker or "").strip()
    category = category or ""
    name_zh = name_zh or ""

    if category in {"crypto", "crypto_etf"} or ticker.endswith("-USD"):
        return "加密资产"
    if ticker in _CHINA_TICKERS or ticker.endswith((".SS", ".SZ", ".HK")) or any(part in name_zh for part in ("中国", "沪深", "上证", "深证", "港股", "人民币", "城投债", "可转债")):
        return "中国"
    if category == "fx":
        return "外汇"
    if ticker in _COUNTRY_ETF_COUNTRIES:
        return _COUNTRY_ETF_COUNTRIES[ticker]
    if ticker in _GLOBAL_TICKERS or category in {"commodity", "commodity_etf", "precious_metals", "energy", "industrial_metals"}:
        return "全球/多国"
    if ticker in _US_INDEXES or category in _US_LISTED_CATEGORIES:
        return "美国"
    if category == "stock_index":
        return {
            "^N225": "日本", "^FTSE": "英国", "^GDAXI": "德国", "^HSI": "中国", "^STOXX50E": "全球/多国",
            "^FCHI": "法国", "^AEX": "荷兰", "^KS11": "韩国", "^NSEI": "印度", "^BSESN": "印度",
            "^MXX": "墨西哥", "^GSPTSE": "加拿大", "^BVSP": "巴西",
        }.get(ticker, "未分类")
    return "未分类"
