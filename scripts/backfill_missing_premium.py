"""Retry missing premium rows using batched market-data sources.

The normal snapshot builder is intentionally simple and can lose coverage when
one provider times out. This command retries only tickers absent from the latest
snapshot and writes successful rows back to that same snapshot timestamp.

Sources, in order of useful coverage:
  - batched yfinance for global ETFs, indices and listed products;
  - optional AKShare for mainland China indices and ETFs;
  - Binance daily klines for currently listed crypto/USDT pairs.

No rows are deleted. Assets with no reliable historical window remain reported
as unresolved rather than receiving estimated prices.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import sqlite3
import time
import urllib.parse
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from core.premium_backfill import build_snapshot_from_closes
from core.ticker_mapping import tv_to_yfinance
from core.universe import get_cached_asset_registry, get_static_asset_registry

logger = logging.getLogger(__name__)

HISTORY_DAYS = 510
YF_CHUNK_SIZE = 20
BINANCE_BASE = "https://api.binance.com"
YAHOO_CHART_BASE = "https://query2.finance.yahoo.com/v8/finance/chart"
FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=RVXCLS"

# State Street changed SPLG to SPYM on 2025-10-31. Keep SPLG as the
# application-facing ticker while using the current Yahoo symbol for history.
_YAHOO_ALIASES = {"SPLG": "SPYM"}


def _date_range(end_date: date) -> tuple[date, date]:
    return end_date - timedelta(days=HISTORY_DAYS), end_date + timedelta(days=1)


def _series_to_closes(series) -> dict[date, float]:
    closes: dict[date, float] = {}
    if series is None:
        return closes
    for raw_date, raw_price in series.items():
        try:
            day = raw_date.date() if hasattr(raw_date, "date") else date.fromisoformat(str(raw_date)[:10])
            price = float(raw_price)
            if price > 0:
                closes[day] = price
        except (TypeError, ValueError):
            continue
    return closes


def _chart_payload_to_closes(payload: object) -> dict[date, float]:
    """Convert a Yahoo Chart JSON response into a date-to-close mapping."""
    try:
        result = payload["chart"]["result"]  # type: ignore[index]
        chart = result[0] if result else None
        timestamps = chart.get("timestamp", []) if chart else []
        quote = chart.get("indicators", {}).get("quote", [{}])[0] if chart else {}
        closes = quote.get("close", []) if quote else []
    except (AttributeError, IndexError, KeyError, TypeError):
        return {}

    parsed: dict[date, float] = {}
    for raw_timestamp, raw_close in zip(timestamps, closes):
        try:
            price = float(raw_close)
            if price > 0:
                parsed[datetime.fromtimestamp(int(raw_timestamp), tz=timezone.utc).date()] = price
        except (TypeError, ValueError, OverflowError):
            continue
    return parsed


def _fred_csv_to_closes(csv_text: str) -> dict[date, float]:
    """Convert FRED observation CSV text into a date-to-close mapping."""
    parsed: dict[date, float] = {}
    for row in csv.DictReader(io.StringIO(csv_text)):
        try:
            day = date.fromisoformat(row["observation_date"])
            price = float(row["RVXCLS"])
            if price > 0:
                parsed[day] = price
        except (KeyError, TypeError, ValueError):
            continue
    return parsed


def fetch_fred_closes(
    tickers: Iterable[str], start_date: date, end_date: date
) -> dict[str, dict[date, float]]:
    """Fetch the Cboe Russell 2000 volatility index from FRED's public CSV."""
    if "^RVX" not in set(tickers):
        return {}
    try:
        request = urllib.request.Request(FRED_CSV_URL, headers={"User-Agent": "tv-news-analyzer/1.2"})
        with urllib.request.urlopen(request, timeout=15) as response:
            text = response.read().decode("utf-8")
        closes = _fred_csv_to_closes(text)
        filtered = {day: price for day, price in closes.items() if start_date <= day <= end_date}
        return {"^RVX": filtered} if filtered else {}
    except Exception as exc:
        logger.info("FRED RVX history unavailable: %s", exc)
        return {}


def fetch_yahoo_chart_closes(
    tickers: Iterable[str], start_date: date, end_date: date
) -> dict[str, dict[date, float]]:
    """Fetch daily history directly from Yahoo Chart when yfinance misses it."""
    result: dict[str, dict[date, float]] = {}
    for ticker in dict.fromkeys(tickers):
        source_ticker = _YAHOO_ALIASES.get(ticker, tv_to_yfinance(ticker) or ticker)
        url = (
            f"{YAHOO_CHART_BASE}/{urllib.parse.quote(source_ticker, safe='')}"
            "?range=5y&interval=1d&events=div%2Csplits"
        )
        try:
            request = urllib.request.Request(url, headers={"User-Agent": "tv-news-analyzer/1.2"})
            with urllib.request.urlopen(request, timeout=15) as response:
                closes = _chart_payload_to_closes(json.loads(response.read().decode("utf-8")))
            filtered = {day: price for day, price in closes.items() if start_date <= day <= end_date}
            if filtered:
                result[ticker] = filtered
        except Exception as exc:
            logger.info("Yahoo Chart history unavailable for %s (%s): %s", ticker, source_ticker, exc)
    return result


def fetch_yfinance_closes(tickers: Iterable[str], start_date: date, end_date: date) -> dict[str, dict[date, float]]:
    """Fetch missing tickers in bounded yfinance batches."""
    import yfinance as yf

    originals = list(dict.fromkeys(tickers))
    result: dict[str, dict[date, float]] = {}
    for offset in range(0, len(originals), YF_CHUNK_SIZE):
        chunk = originals[offset:offset + YF_CHUNK_SIZE]
        mapped = [tv_to_yfinance(ticker) or ticker for ticker in chunk]
        try:
            data = yf.download(
                " ".join(mapped),
                start=start_date.isoformat(),
                end=end_date.isoformat(),
                auto_adjust=False,
                progress=False,
                threads=False,
                group_by="ticker",
                timeout=15,
            )
        except Exception as exc:
            logger.warning("yfinance batch failed for %s..%s: %s", offset + 1, offset + len(chunk), exc)
            continue

        for original, mapped_ticker in zip(chunk, mapped):
            try:
                series = data["Close"] if len(chunk) == 1 else data[mapped_ticker]["Close"]
                closes = _series_to_closes(series.dropna())
            except (KeyError, TypeError, AttributeError):
                closes = {}
            if closes:
                result[original] = closes
    return result


def _cn_market_symbol(ticker: str) -> str | None:
    if ticker == "^SSEC":
        return "sh000001"
    if ticker.endswith(".SS"):
        return "sh" + ticker[:-3]
    if ticker.endswith(".SZ"):
        return "sz" + ticker[:-3]
    return None


def _akshare_frame_closes(frame) -> dict[date, float]:
    if frame is None or frame.empty:
        return {}
    date_column = next((col for col in ("date", "日期") if col in frame.columns), None)
    close_column = next((col for col in ("close", "收盘") if col in frame.columns), None)
    if not date_column or not close_column:
        return {}
    return _series_to_closes(frame.set_index(date_column)[close_column])


def fetch_akshare_closes(
    ticker: str,
    category: str,
    start_date: date,
    end_date: date,
) -> dict[date, float]:
    """Fetch mainland index/ETF history through AKShare's public adapters."""
    import akshare as ak

    market_symbol = _cn_market_symbol(ticker)
    start_text = start_date.strftime("%Y%m%d")
    end_text = end_date.strftime("%Y%m%d")

    if category == "stock_index" and market_symbol:
        try:
            return _akshare_frame_closes(ak.stock_zh_index_daily(symbol=market_symbol))
        except Exception as exc:
            logger.warning("AKShare index failed for %s: %s", ticker, exc)
            return {}

    if category in {"sector_etf", "bond", "stock_etf"} and market_symbol:
        code = market_symbol[2:]
        try:
            frame = ak.fund_etf_hist_em(
                symbol=code,
                period="daily",
                start_date=start_text,
                end_date=end_text,
                adjust="",
            )
            closes = _akshare_frame_closes(frame)
            if closes:
                return closes
        except Exception as exc:
            logger.warning("AKShare ETF Eastmoney failed for %s: %s", ticker, exc)
        try:
            return _akshare_frame_closes(ak.fund_etf_hist_sina(symbol=market_symbol))
        except Exception as exc:
            logger.warning("AKShare ETF Sina failed for %s: %s", ticker, exc)

    if ticker == "NI=F" and category == "industrial_metals":
        try:
            return _akshare_frame_closes(ak.futures_zh_daily_sina(symbol="NI0"))
        except Exception as exc:
            logger.warning("AKShare nickel continuous future failed for %s: %s", ticker, exc)
    return {}


def _binance_json(path: str, params: dict) -> object:
    query = urllib.parse.urlencode(params)
    req = urllib.request.Request(
        f"{BINANCE_BASE}{path}?{query}",
        headers={"User-Agent": "tv-news-analyzer/1.2"},
    )
    with urllib.request.urlopen(req, timeout=15) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_binance_closes(
    tickers: Iterable[str],
    start_date: date,
    end_date: date,
) -> dict[str, dict[date, float]]:
    """Fetch daily closes for valid Binance USDT pairs in one exchange-info pass."""
    try:
        exchange_info = _binance_json("/api/v3/exchangeInfo", {})
        valid_bases = {
            item["baseAsset"]
            for item in exchange_info.get("symbols", [])
            if item.get("quoteAsset") == "USDT" and item.get("status") == "TRADING"
        }
    except Exception as exc:
        logger.warning("Binance exchange info failed: %s", exc)
        return {}

    start_ms = int(datetime.combine(start_date, datetime.min.time(), tzinfo=timezone.utc).timestamp() * 1000)
    end_ms = int(datetime.combine(end_date, datetime.min.time(), tzinfo=timezone.utc).timestamp() * 1000)
    result: dict[str, dict[date, float]] = {}
    for ticker in dict.fromkeys(tickers):
        if not ticker.upper().endswith("-USD"):
            continue
        base = ticker[:-4].upper()
        if base not in valid_bases:
            continue
        try:
            rows = _binance_json(
                "/api/v3/klines",
                {"symbol": f"{base}USDT", "interval": "1d", "startTime": start_ms, "endTime": end_ms, "limit": 1000},
            )
            closes = {}
            for row in rows if isinstance(rows, list) else []:
                if len(row) < 5:
                    continue
                closes[datetime.fromtimestamp(row[0] / 1000, tz=timezone.utc).date()] = float(row[4])
            if closes:
                result[ticker] = closes
        except Exception as exc:
            logger.warning("Binance history failed for %s: %s", ticker, exc)
    return result


def _insert_snapshot(conn: sqlite3.Connection, snapshot_at: int, snapshot: dict) -> None:
    conn.execute(
        """INSERT OR REPLACE INTO asset_premium
           (snapshot_at, ticker, category, current_price,
            ma_200, ma_300, ma_365, ma_400, ma_500,
            premium_pct_ma200, premium_pct_ma300, premium_pct_ma365,
            premium_pct_ma400, premium_pct_ma500, data_points, source, note, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            snapshot_at, snapshot["ticker"], snapshot["category"], snapshot["current_price"],
            snapshot.get("ma_200"), snapshot.get("ma_300"), snapshot.get("ma_365"),
            snapshot.get("ma_400"), snapshot.get("ma_500"),
            snapshot.get("premium_pct_ma200"), snapshot.get("premium_pct_ma300"),
            snapshot.get("premium_pct_ma365"), snapshot.get("premium_pct_ma400"),
            snapshot.get("premium_pct_ma500"), snapshot.get("data_points", 0),
            snapshot.get("source", "premium_backfill"), snapshot.get("note"), int(time.time()),
        ),
    )


def run_backfill(db_path: str, dry_run: bool = False) -> dict:
    registry = get_cached_asset_registry() or get_static_asset_registry()
    meta = {asset["ticker"]: asset for asset in registry}
    with sqlite3.connect(db_path) as conn:
        latest = conn.execute("SELECT MAX(snapshot_at) FROM asset_premium").fetchone()[0]
        if not latest:
            return {"snapshot_at": None, "missing": [], "filled": [], "unresolved": []}
        present = {row[0] for row in conn.execute("SELECT ticker FROM asset_premium WHERE snapshot_at = ?", (latest,))}

    end_date = datetime.fromtimestamp(latest, tz=timezone(timedelta(hours=8))).date()
    start_date, query_end = _date_range(end_date)
    missing = [asset for asset in registry if asset["ticker"] not in present]
    tickers = [asset["ticker"] for asset in missing]

    yfinance = fetch_yfinance_closes(tickers, start_date, query_end)
    yahoo_chart = fetch_yahoo_chart_closes(tickers, start_date, query_end)
    fred = fetch_fred_closes(tickers, start_date, query_end)
    binance = fetch_binance_closes(
        [asset["ticker"] for asset in missing if asset.get("category") == "crypto"],
        start_date,
        query_end,
    )

    snapshots: dict[str, dict] = {}
    for asset in missing:
        ticker = asset["ticker"]
        category = asset["category"]
        candidates = []
        if ticker in yfinance:
            candidates.append(("yfinance_batch", yfinance[ticker]))
        if ticker in yahoo_chart:
            candidates.append(("yahoo_chart", yahoo_chart[ticker]))
        if ticker in fred:
            candidates.append(("fred", fred[ticker]))
        if (category in {"stock_index", "stock_etf", "sector_etf", "bond"} and _cn_market_symbol(ticker)) or ticker == "NI=F":
            ak_closes = fetch_akshare_closes(ticker, category, start_date, query_end)
            if ak_closes:
                candidates.append(("akshare", ak_closes))
        if ticker in binance:
            candidates.append(("binance", binance[ticker]))

        best = None
        for source, closes in candidates:
            snapshot = build_snapshot_from_closes(ticker, category, closes, end_date, source)
            if snapshot and (best is None or snapshot["data_points"] > best["data_points"]):
                best = snapshot
        if best:
            if ticker in _YAHOO_ALIASES and best["source"] == "yahoo_chart":
                best["note"] = f"历史代码别名:{_YAHOO_ALIASES[ticker]}"
            snapshots[ticker] = best

    if not dry_run and snapshots:
        with sqlite3.connect(db_path) as conn:
            for snapshot in snapshots.values():
                _insert_snapshot(conn, latest, snapshot)
            conn.commit()

    unresolved = [ticker for ticker in tickers if ticker not in snapshots]
    return {
        "snapshot_at": latest,
        "missing_before": len(missing),
        "filled": list(snapshots),
        "filled_count": len(snapshots),
        "source_counts": {
            source: sum(1 for snapshot in snapshots.values() if snapshot.get("source") == source)
            for source in ("yfinance_batch", "yahoo_chart", "akshare", "binance", "fred")
        },
        "unresolved": unresolved,
        "dry_run": dry_run,
    }


def main() -> None:
    from config import settings

    parser = argparse.ArgumentParser(description="回填最新资产溢价快照中的缺失标的")
    parser.add_argument("--db", default=settings.DB_PATH, help="SQLite 数据库路径")
    parser.add_argument("--dry-run", action="store_true", help="只检测，不写入数据库")
    args = parser.parse_args()
    report = run_backfill(args.db, dry_run=args.dry_run)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
