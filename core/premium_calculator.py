"""
Premium Calculator — 资产溢价率计算 (v1.2.3+ Phase 1)

方案 A: SMA 偏离度
  premium_pct_smaN = (current_price - SMA(N)) / SMA(N) × 100

输入: 当前价 + 关键历史日期窗口价格
输出: 完整 snapshot dict 准备写 asset_premium 表

设计原则:
- 纯函数（不依赖 DB / 网络），便于测试
- 处理 None / 缺失数据（用可用数据计算，标记 data_points）
- 严格按时间序列（依赖调用方传入已排序的 [date_str, close] 列表）
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

logger = logging.getLogger(__name__)


# 标准 horizons（v1.2.4+）：5 个关键日期点（200/300/365/400/500 天前）± 5 天窗口平均
# 不用连续 200+ 天拉数据，只要每个 horizon 11 个数据点（55/ticker vs 200+/ticker，~4x 快）
DEFAULT_HORIZONS = (200, 300, 365, 400, 500)
DEFAULT_WINDOW = 5  # ±5 天

# These registry symbols are valid display labels, but the configured market
# clients do not provide historical closes for them.  Keep them in the
# registry while avoiding hundreds of doomed one-day requests during a full
# snapshot rebuild.
_UNSUPPORTED_HISTORICAL_TICKERS = {"^VXD"}


def _is_mainland_market_ticker(ticker: str) -> bool:
    """Return whether a ticker is an A-share Shanghai/Shenzhen symbol."""
    return (ticker or "").strip().upper().endswith((".SS", ".SZ"))


def _is_unsupported_non_yfinance_market(ticker: str) -> bool:
    """Return whether a known market shape has no configured fallback source."""
    normalized = (ticker or "").strip().upper()
    return (
        _is_mainland_market_ticker(normalized)
        or normalized.endswith("=X")
        or normalized in _UNSUPPORTED_HISTORICAL_TICKERS
    )


def _is_crypto_ticker(ticker: str) -> bool:
    """Return whether the registry uses the project's ``BASE-USD`` crypto form."""
    return (ticker or "").strip().upper().endswith("-USD")


def fetch_windowed_ma(
    ticker: str,
    horizon_days: int,
    window: int = DEFAULT_WINDOW,
    end_date_str: Optional[str] = None,
    sleep_between: float = 0.0,
) -> Optional[float]:
    """拉 (horizon_days) 天前 ± window 天的价格，算平均。

    例: horizon=200, window=5 → 拉 195-205 天前的 11 个交易日收盘价 → 平均
    返回: 平均价（None 表示数据不足）
    """
    from core.price_client import get_close
    from core.ticker_mapping import tv_to_yfinance
    from datetime import datetime, timedelta, timezone

    yf_ticker = tv_to_yfinance(ticker) or ticker
    # 计算目标日期范围
    if end_date_str is None:
        end_dt = datetime.now(timezone(timedelta(hours=8)))
    else:
        end_dt = datetime.strptime(end_date_str, "%Y-%m-%d").replace(tzinfo=timezone(timedelta(hours=8)))

    target_dt = end_dt - timedelta(days=horizon_days)
    start_dt = target_dt - timedelta(days=window)
    end_window_dt = target_dt + timedelta(days=window)

    prices = []
    import time as _t
    cur = start_dt
    while cur <= end_window_dt:
        d_str = cur.strftime("%Y-%m-%d")
        try:
            p = get_close(yf_ticker, d_str)
        except Exception as e:
            logger.warning("get_close(%s, %s) failed: %s", yf_ticker, d_str, e)
            p = None
        if p is not None and p > 0:
            prices.append(p)
        if sleep_between > 0:
            _t.sleep(sleep_between)
        cur += timedelta(days=1)

    if len(prices) < max(3, (2 * window + 1) * 0.4):
        # 至少要 40% 数据
        return None
    return sum(prices) / len(prices)


def fetch_key_dates_data(
    ticker: str,
    horizons: tuple[int, ...] = DEFAULT_HORIZONS,
    window: int = DEFAULT_WINDOW,
    end_date_str: Optional[str] = None,
    sleep_between: float = 0.0,
    asset_category: Optional[str] = None,
) -> dict[int, Optional[float]]:
    """拉所有 horizon 关键日期的窗口平均价。
    返回: {horizon_days: ma_price or None}
    """
    # yfinance 可用时一次拉取覆盖全部 horizon 的历史，避免 5 × 11 次网络请求。
    # 这里仅作为加速路径；单次拉取失败或某个窗口数据不足时，仍逐窗口回退到
    # fetch_windowed_ma（Binance / Stooq / Frankfurter 等多源客户端）。
    is_crypto_asset = asset_category in {"crypto", "crypto_etf"} or _is_crypto_ticker(ticker)
    if is_crypto_asset:
        from core.price_client import (
            _should_use_binance,
            fetch_binance_history_for_horizons,
        )

        if _is_crypto_ticker(ticker) and _should_use_binance(ticker):
            # Binance is the source of truth for known crypto pairs.  In
            # particular, do not let a malformed yfinance history (for
            # example UNI-USD around 500D ago) create a false premium.
            batch = fetch_binance_history_for_horizons(
                ticker, horizons=horizons, window=window, end_date_str=end_date_str
            )
            # If Binance is temporarily unavailable, retain a valid yfinance
            # batch as a second chance.  Missing Binance windows are never
            # filled one day at a time or with a current-only quote.
            if not batch:
                batch = _fetch_yfinance_history_for_horizons(
                    ticker=ticker,
                    horizons=horizons,
                    window=window,
                    end_date_str=end_date_str,
                )
        else:
            batch = _fetch_yfinance_history_for_horizons(
                ticker=ticker,
                horizons=horizons,
                window=window,
                end_date_str=end_date_str,
            )

        # Crypto registry entries are either covered by the yfinance batch
        # or by the explicitly supported Binance route in get_close.  Do not
        # fall back one horizon at a time when the batch is empty/partial:
        # that creates 11 network calls per missing horizon and can turn one
        # unavailable coin into a multi-minute snapshot rebuild.
        min_points = max(3, int((2 * window + 1) * 0.4))
        return {
            h: (sum(values) / len(values) if values and len(values) >= min_points else None)
            for h in horizons
            for values in [batch.get(h) if batch else None]
        }
    batch = _fetch_yfinance_history_for_horizons(
        ticker=ticker,
        horizons=horizons,
        window=window,
        end_date_str=end_date_str,
    )
    out: dict[int, Optional[float]] = {}
    if not batch and _is_unsupported_non_yfinance_market(ticker):
        # yfinance can return a recent quote for some A-share symbols while
        # refusing all historical ranges.  Retrying every key date through
        # get_close would issue 55 doomed requests (and unsupported FX pairs
        # additionally hit a throttled fallback). Before the historical
        # fallback guard, this could also substitute a current quote. Keep
        # these horizons unavailable until a real historical source is
        # configured.
        return {h: None for h in horizons}
    for h in horizons:
        values = batch.get(h) if batch else None
        if values and len(values) >= max(3, (2 * window + 1) * 0.4):
            out[h] = sum(values) / len(values)
        else:
            out[h] = fetch_windowed_ma(
                ticker, h, window=window, end_date_str=end_date_str, sleep_between=sleep_between
            )
    return out


def _fetch_yfinance_history_for_horizons(
    ticker: str,
    horizons: tuple[int, ...],
    window: int = DEFAULT_WINDOW,
    end_date_str: Optional[str] = None,
) -> dict[int, list[float]]:
    """一次拉取 yfinance 历史并按 horizon 分组窗口价格。

    返回值只包含 yfinance 成功获取的窗口；导入失败、请求失败或数据格式异常
    都返回空字典，让调用方使用原有逐日多源回退。
    """
    if not horizons:
        return {}
    try:
        import yfinance as yf
        from core.ticker_mapping import tv_to_yfinance

        yf_ticker = tv_to_yfinance(ticker) or ticker
        from datetime import datetime, timezone, timedelta

        if end_date_str is None:
            end_dt = datetime.now(timezone(timedelta(hours=8)))
        else:
            end_dt = datetime.strptime(end_date_str, "%Y-%m-%d").replace(
                tzinfo=timezone(timedelta(hours=8))
            )
        earliest = end_dt - timedelta(days=max(horizons) + window)
        latest = end_dt - timedelta(days=min(horizons) - window)
        hist = yf.Ticker(yf_ticker).history(
            start=earliest.strftime("%Y-%m-%d"),
            end=(latest + timedelta(days=1)).strftime("%Y-%m-%d"),
            auto_adjust=False,
        )
        if hist is None or hist.empty or "Close" not in hist:
            return {}

        closes_by_date: dict[str, float] = {}
        for idx, row in hist.iterrows():
            try:
                date_key = str(idx)[:10]
                price = float(row["Close"])
            except (TypeError, ValueError, KeyError):
                continue
            if price > 0:
                closes_by_date[date_key] = price

        result: dict[int, list[float]] = {}
        for horizon in horizons:
            target = end_dt.date() - timedelta(days=horizon)
            values = []
            for offset in range(-window, window + 1):
                key = (target + timedelta(days=offset)).isoformat()
                if key in closes_by_date:
                    values.append(closes_by_date[key])
            result[horizon] = values
        return result
    except Exception as exc:
        logger.info("yfinance batch history unavailable for %s: %s", ticker, exc)
        return {}


def compute_premium_snapshot_v2(
    ticker: str,
    category: str,
    current_price: float,
    mas: dict[int, Optional[float]],
    snapshot_at_unix: Optional[int] = None,
    source: str = "price_client",
) -> dict:
    """计算 5 周期估值的 premium snapshot (v1.2.4+ 设计)。

    mas: {horizon: ma_price}，例如 {200: 65000, 300: 62000, 400: 58000, 500: 55000}
    返回 dict 准备写 asset_premium 表。
    """
    premiums = {h: compute_premium_pct(current_price, ma) for h, ma in mas.items() if ma is not None}
    data_points = sum(1 for ma in mas.values() if ma is not None)

    return {
        "ticker": ticker,
        "category": category,
        "current_price": current_price,
        "ma_200": mas.get(200),
        "ma_300": mas.get(300),
        "ma_365": mas.get(365),
        "ma_400": mas.get(400),
        "ma_500": mas.get(500),
        "premium_pct_ma200": premiums.get(200),
        "premium_pct_ma300": premiums.get(300),
        "premium_pct_ma365": premiums.get(365),
        "premium_pct_ma400": premiums.get(400),
        "premium_pct_ma500": premiums.get(500),
        "data_points": data_points,
        "snapshot_at": snapshot_at_unix or int(datetime.now().timestamp()),
        "source": source,
        "note": None,
    }


# 兼容旧 API（v1.2.2 仍可用）
SMA_WINDOWS = (20, 50, 200)


def compute_sma(prices: list[float], window: int) -> Optional[float]:
    """简单移动平均 (SMA): 用最近 window 个价格算平均。

    输入 prices 已经是按时间升序排列的（最早在前）。
    取最后 window 个值算平均，跳过 None / 0。
    - 如果有效数据（去掉 None 和 <=0）< window × 50%：返回 None（太多 gap）
    - 否则：返回 有效数据的平均
    """
    if window <= 0:
        return None
    # 取最后 window 个（如果不足 window 个就全取）
    window_data = prices[-window:] if len(prices) >= window else prices
    # 过滤掉 None 和 <=0
    valid = [p for p in window_data if p is not None and p > 0]
    if len(valid) < window * 0.5:  # 至少要 50% 数据
        return None
    return sum(valid) / len(valid)


def compute_premium_pct(current_price: float, fair_value: float) -> Optional[float]:
    """偏离度 = (current - fair) / fair × 100
    fair_value 必须 > 0，否则返回 None。
    """
    if not fair_value or fair_value <= 0:
        return None
    if current_price is None or current_price <= 0:
        return None
    return (current_price - fair_value) / fair_value * 100.0


def compute_premium_snapshot(
    ticker: str,
    category: str,
    current_price: float,
    historical_closes: list[tuple[str, float]],
    snapshot_at_unix: Optional[int] = None,
    sma_windows: tuple[int, ...] = SMA_WINDOWS,
    source: str = "price_client",
) -> dict:
    """计算单个 ticker 的完整 premium snapshot。
    historical_closes: [(date_str, close), ...] 按时间升序
    Returns: dict ready for asset_premium table insert
    """
    if not historical_closes:
        return {
            "ticker": ticker,
            "category": category,
            "current_price": current_price,
            "sma_20": None, "sma_50": None, "sma_200": None,
            "premium_pct_sma20": None, "premium_pct_sma50": None, "premium_pct_sma200": None,
            "data_points": 0,
            "snapshot_at": snapshot_at_unix or int(datetime.now().timestamp()),
            "source": source,
            "note": "no historical data",
        }

    closes = [c for _, c in historical_closes]
    smas = {w: compute_sma(closes, w) for w in sma_windows}
    premiums = {w: compute_premium_pct(current_price, smas[w]) for w in sma_windows if smas[w]}

    return {
        "ticker": ticker,
        "category": category,
        "current_price": current_price,
        "sma_20": smas.get(20),
        "sma_50": smas.get(50),
        "sma_200": smas.get(200),
        "premium_pct_sma20": premiums.get(20),
        "premium_pct_sma50": premiums.get(50),
        "premium_pct_sma200": premiums.get(200),
        "data_points": len([c for c in closes if c is not None and c > 0]),
        "snapshot_at": snapshot_at_unix or int(datetime.now().timestamp()),
        "source": source,
        "note": None,
    }


def generate_past_dates(days_back: int, end_date_str: Optional[str] = None) -> list[str]:
    """生成过去 N 天的日期字符串列表 (升序)。
    默认 end_date_str='今天'（Asia/Shanghai）。
    """
    from datetime import timezone, timedelta
    # Asia/Shanghai = UTC+8
    if end_date_str is None:
        end_dt = datetime.now(timezone(timedelta(hours=8)))
    else:
        end_dt = datetime.strptime(end_date_str, "%Y-%m-%d").replace(tzinfo=timezone(timedelta(hours=8)))
    dates = []
    for i in range(days_back - 1, -1, -1):
        d = end_dt - timedelta(days=i)
        dates.append(d.strftime("%Y-%m-%d"))
    return dates


def fetch_historical_closes(
    ticker: str,
    days_back: int = 200,
    end_date_str: Optional[str] = None,
    sleep_between: float = 0.0,
) -> list[tuple[str, float]]:
    """从 price_client 拉过去 N 天的日 K收盘价。
    返回: [(date_str, close), ...] 升序，跳过 None（拿不到价的日期）

    支持 ticker 规范化（TV 风格 → yfinance 风格）。
    """
    from core.price_client import get_close
    from core.ticker_mapping import tv_to_yfinance

    yf_ticker = tv_to_yfinance(ticker) or ticker
    dates = generate_past_dates(days_back, end_date_str)
    results = []
    import time as _t
    for d in dates:
        try:
            price = get_close(yf_ticker, d)
        except Exception as e:
            logger.warning("get_close(%s, %s) failed: %s", yf_ticker, d, e)
            price = None
        if price is not None and price > 0:
            results.append((d, price))
        if sleep_between > 0:
            _t.sleep(sleep_between)
    return results


def fetch_current_price(ticker: str) -> Optional[float]:
    """从 price_client 拿当前价。"""
    from core.price_client import get_close
    from core.ticker_mapping import tv_to_yfinance
    from datetime import datetime, timezone, timedelta

    yf_ticker = tv_to_yfinance(ticker) or ticker
    today = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d")
    try:
        return get_close(yf_ticker, today)
    except Exception as e:
        logger.warning("fetch_current_price(%s) failed: %s", yf_ticker, e)
        return None
