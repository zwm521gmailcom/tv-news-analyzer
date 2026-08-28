"""
TradingView News Dashboard — Web Server
启动: python3 web/server.py
访问: http://localhost:5888
"""
import asyncio
import json
import sqlite3
import time
import os
import sys
import gzip
import shutil
import threading
from datetime import datetime, timedelta
from collections import Counter
from statistics import median
from typing import Optional
from flask import Flask, jsonify, request, send_from_directory

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import settings as _settings
from core.cookie_manager import inspect_cookie_runtime
from core.ticker_names_zh import get_ticker_name_zh
from core.time_utils import today_shanghai

app = Flask(
    __name__,
    static_folder=os.path.dirname(os.path.abspath(__file__)),
    static_url_path="/static",
)
WEB_DIR = os.path.dirname(os.path.abspath(__file__))

# ── Backup 配置 ──
BACKUP_DIR = os.path.join(os.path.dirname(WEB_DIR), "backups")
BACKUP_PREFIX = "tv_news_"
BACKUP_HOUR_DEFAULT = 3  # 每天 03:00 跑

# 备份 schedule 状态（内存，重启后从默认值恢复；用户可在 UI 改）
# 注：备份永不自动删除。所有备份保留在 BACKUP_DIR，由用户在 /backup 页面手动管理。
_backup_schedule = {
    "enabled": True,
    "hour": BACKUP_HOUR_DEFAULT,
    "last_run": None,   # ISO datetime
    "next_run": None,   # ISO datetime
}


def get_db():
    db = sqlite3.connect(_settings.DB_PATH)
    db.row_factory = sqlite3.Row
    return db


def _trade_today() -> str:
    """Return today's Asia/Shanghai date for the paper-trading boundary."""
    return today_shanghai()


@app.route("/favicon.ico")
def favicon():
    # Prevent every page load from producing a misleading 404 in the console.
    return "", 204


# ── API: Stats ────────────────────────────────────────────

@app.route("/api/stats")
def api_stats():
    hours = int(request.args.get("hours", 24))
    since = int(time.time()) - hours * 3600
    db = get_db()
    try:
        total = db.execute(
            "SELECT COUNT(*) FROM raw_news WHERE published >= ?", (since,)
        ).fetchone()[0]
        lang_rows = db.execute(
            "SELECT lang, COUNT(*) as n FROM raw_news WHERE published >= ? GROUP BY lang", (since,)
        ).fetchall()
        market_rows = db.execute(
            "SELECT market, COUNT(*) as n FROM raw_news WHERE published >= ? GROUP BY market ORDER BY n DESC", (since,)
        ).fetchall()
        sector_rows = db.execute(
            "SELECT sector, COUNT(*) as n FROM raw_news WHERE published >= ? AND sector IS NOT NULL GROUP BY sector ORDER BY n DESC", (since,)
        ).fetchall()
        country_rows = db.execute(
            "SELECT country, COUNT(*) as n FROM raw_news WHERE published >= ? AND country IS NOT NULL GROUP BY country ORDER BY n DESC", (since,)
        ).fetchall()
        latest = db.execute(
            "SELECT published FROM raw_news ORDER BY published DESC LIMIT 1"
        ).fetchone()
        db_total = db.execute("SELECT COUNT(*) FROM raw_news").fetchone()[0]
    finally:
        db.close()

    return jsonify({
        "total":       total,
        "db_total":    db_total,
        "by_lang":     {r["lang"]: r["n"] for r in lang_rows},
        "by_market":   {r["market"]: r["n"] for r in market_rows},
        "by_sector":   {r["sector"]: r["n"] for r in sector_rows},
        "by_country":  {r["country"]: r["n"] for r in country_rows},
        "latest_ts":   latest["published"] if latest else 0,
    })


# ── API: News ─────────────────────────────────────────────

@app.route("/api/news")
def api_news():
    hours  = int(request.args.get("hours", 24))
    lang   = request.args.get("lang")
    market = request.args.get("market")
    q      = request.args.get("q", "").strip()
    limit  = int(request.args.get("limit", 50))
    offset = int(request.args.get("offset", 0))

    since = int(time.time()) - hours * 3600
    conditions = ["published >= ?"]
    params: list = [since]
    if lang:
        conditions.append("lang = ?"); params.append(lang)
    if market:
        conditions.append("market = ?"); params.append(market)
    if q:
        conditions.append("title LIKE ?")
        params.append(f"%{q}%")

    where = " AND ".join(conditions)
    db = get_db()
    try:
        total = db.execute(f"SELECT COUNT(*) FROM raw_news WHERE {where}", params).fetchone()[0]
        rows  = db.execute(
            f"""SELECT id, title,
                       short_desc, lang, market, sector, corp_activity, country,
                       urgency, provider, published, symbols, is_flash
                FROM raw_news WHERE {where}
                ORDER BY published DESC LIMIT ? OFFSET ?""",
            params + [limit, offset]
        ).fetchall()
    finally:
        db.close()

    items = []
    for r in rows:
        syms = json.loads(r["symbols"] or "[]")[:4]
        items.append({
            "id": r["id"], "title": r["title"],
            "short_desc": r["short_desc"],
            "lang": r["lang"], "market": r["market"],
            "sector": r["sector"], "corp_activity": r["corp_activity"],
            "country": r["country"],
            "urgency": r["urgency"],
            "provider": r["provider"], "published": r["published"],
            "symbols": syms, "is_flash": bool(r["is_flash"]),
        })
    return jsonify({"total": total, "items": items, "offset": offset})


# ── API: News Detail ──────────────────────────────────────

@app.route("/api/news_detail")
def api_news_detail():
    news_id = request.args.get("id", "").strip()
    if not news_id:
        return jsonify({"error": "missing id"}), 400
    db = get_db()
    try:
        row = db.execute(
            """SELECT id, title, short_desc, story_body, raw_json,
                      lang, market, sector, corp_activity, country,
                      urgency, provider, published, symbols, is_flash
               FROM raw_news WHERE id = ?""",
            (news_id,)
        ).fetchone()
    finally:
        db.close()

    if not row:
        return jsonify({"error": "not found"}), 404

    raw_payload = {}
    try:
        raw_payload = json.loads(row["raw_json"] or "{}")
    except Exception:
        raw_payload = {}

    syms = json.loads(row["symbols"] or "[]")
    return jsonify({
        "id":           row["id"],
        "title":        row["title"],
        "short_desc":   row["short_desc"],
        "story_body":   row["story_body"],
        "link":         raw_payload.get("link") or "",
        "story_path":   raw_payload.get("storyPath") or "",
        "lang":         row["lang"],
        "market":       row["market"],
        "sector":       row["sector"],
        "corp_activity":row["corp_activity"],
        "country":      row["country"],
        "urgency":      row["urgency"],
        "provider":     row["provider"],
        "published":    row["published"],
        "symbols":      syms,
        "is_flash":     bool(row["is_flash"]),
    })


@app.route("/api/runtime")
def api_runtime():
    return jsonify(inspect_cookie_runtime())


# ── API: Geo News（地图数据）───────────────────────────────

@app.route("/api/geo_news")
def api_geo_news():
    hours = int(request.args.get("hours", 24))
    urgency_min = int(request.args.get("urgency_min", 0))
    since = int(time.time()) - hours * 3600
    db = get_db()
    try:
        rows = db.execute(
            """SELECT g.latitude, g.longitude, g.location_name, g.country_code,
                      g.region, g.urgency, g.geom_source,
                      r.id, r.title, r.provider, r.published,
                      r.symbols, r.is_flash, r.lang, r.market
               FROM geo_events g
               JOIN raw_news r ON g.news_id = r.id
               WHERE g.published >= ? AND g.urgency >= ?
               ORDER BY g.published DESC""",
            (since, urgency_min)
        ).fetchall()
    finally:
        db.close()

    items = []
    for r in rows:
        items.append({
            "lat":       r["latitude"],
            "lng":       r["longitude"],
            "location":  r["location_name"],
            "country":   r["country_code"],
            "region":    r["region"],
            "urgency":   r["urgency"],
            "source":    r["geom_source"],
            "id":        r["id"],
            "title":     r["title"],
            "provider":  r["provider"],
            "published": r["published"],
            "symbols":   json.loads(r["symbols"] or "[]")[:4],
            "is_flash":  bool(r["is_flash"]),
            "lang":      r["lang"],
            "market":    r["market"],
        })
    return jsonify({"total": len(items), "items": items})


# ── API: Hourly Events（每小时事件汇总）────────────────────

@app.route("/api/hourly_events")
def api_hourly_events():
    hours = int(request.args.get("hours", 24))
    since = int(time.time()) - hours * 3600
    current_hour = (int(time.time()) // 3600) * 3600

    db = get_db()
    try:
        # 已有摘要的小时桶
        summary_rows = db.execute(
            """SELECT id, hour_bucket, top_events, ai_narrative,
                      event_count, flash_count, computed_at, computed_by
               FROM event_summaries
               WHERE hour_bucket >= ?
               ORDER BY hour_bucket DESC""",
            (since,)
        ).fetchall()

        hours_with_summary = {r["hour_bucket"] for r in summary_rows}
        results = []

        # 遍历每个小时桶
        for h in range(current_hour, since - 3600, -3600):
            if h in hours_with_summary:
                row = next(r for r in summary_rows if r["hour_bucket"] == h)
                results.append({
                    "hour":        h,
                    "hour_label":  _hour_label(h),
                    "top_events":  json.loads(row["top_events"] or "[]"),
                    "narrative":   row["ai_narrative"],
                    "event_count":  row["event_count"],
                    "flash_count": row["flash_count"],
                    "computed_by": row["computed_by"],
                    "computed_at": row["computed_at"],
                })
            else:
                # 实时从 raw_news 聚合（仅当有新闻时）
                news_in_hour = db.execute(
                    """SELECT id, title, urgency, symbols, is_flash
                       FROM raw_news
                       WHERE published >= ? AND published < ?
                       ORDER BY urgency DESC LIMIT 5""",
                    (h, h + 3600)
                ).fetchall()
                total_in_hour = db.execute(
                    "SELECT COUNT(*) FROM raw_news WHERE published >= ? AND published < ?",
                    (h, h + 3600)
                ).fetchone()[0]
                flash_in_hour = db.execute(
                    "SELECT COUNT(*) FROM raw_news WHERE published >= ? AND published < ? AND is_flash=1",
                    (h, h + 3600)
                ).fetchone()[0]
                if total_in_hour > 0:
                    top_events = [
                        {
                            "news_id": n["id"],
                            "title":   n["title"],
                            "urgency": n["urgency"],
                            "symbols": json.loads(n["symbols"] or "[]")[:3],
                        }
                        for n in news_in_hour
                    ]
                    results.append({
                        "hour":        h,
                        "hour_label":  _hour_label(h),
                        "top_events":  top_events,
                        "narrative":   None,
                        "event_count": total_in_hour,
                        "flash_count": flash_in_hour,
                        "computed_by": "realtime",
                        "computed_at": int(time.time()),
                    })
        return jsonify({"hours": results})
    finally:
        db.close()


# ── API: Event Graph（事件关系图）──────────────────────────

@app.route("/api/event_graph")
def api_event_graph():
    hours = int(request.args.get("hours", 0))
    limit = int(request.args.get("limit", 3000))
    since = int(time.time()) - hours * 3600 if hours > 0 else 0

    db = get_db()
    try:
        if since > 0:
            news_rows = db.execute(
                """SELECT id, title, urgency, provider, published,
                          symbols, is_flash, lang, market,
                          sector, corp_activity, country
                 FROM raw_news WHERE published >= ?
                 ORDER BY published DESC LIMIT ?""",
                (since, limit)
            ).fetchall()
        else:
            news_rows = db.execute(
                """SELECT id, title, urgency, provider, published,
                          symbols, is_flash, lang, market,
                          sector, corp_activity, country
                 FROM raw_news
                 ORDER BY published DESC LIMIT ?""",
                (limit,)
            ).fetchall()

        # 构建新闻节点
        nodes = []
        news_map = {}  # id -> node
        for r in news_rows:
            node = {
                "id":        r["id"],
                "title":     r["title"],
                "urgency":   r["urgency"],
                "provider":  r["provider"],
                "published": r["published"],
                "time_label": _time_label(r["published"]),
                "symbols":   json.loads(r["symbols"] or "[]")[:3],
                "is_flash":  bool(r["is_flash"]),
                "lang":      r["lang"],
                "market":    r["market"] or "unknown",
                "sector":    r["sector"],
                "corp_activity": r["corp_activity"],
                "country":   r["country"],
                "nodeType":  "news",
            }
            nodes.append(node)
            news_map[r["id"]] = node

        # 新闻之间根据共同属性建立连接
        edges = []
        added_pairs = set()

        # 按属性分组新闻
        def group_by_attr(rows, attr):
            groups = {}
            for r in rows:
                val = r[attr] or "unknown"
                if val not in groups:
                    groups[val] = []
                groups[val].append(r["id"])
            return groups

        # 市场分组
        market_groups = group_by_attr(news_rows, "market")
        # 板块分组
        sector_groups = group_by_attr(news_rows, "sector")
        # 国家分组
        country_groups = group_by_attr(news_rows, "country")
        # 供应商分组
        provider_groups = group_by_attr(news_rows, "provider")
        # 符号分组（只取前3个符号）
        symbol_groups = {}
        for r in news_rows:
            syms = json.loads(r["symbols"] or "[]")[:3]
            for sym in syms:
                if sym not in symbol_groups:
                    symbol_groups[sym] = []
                symbol_groups[sym].append(r["id"])

        # 边的权重映射
        edge_weights = {
            "market": 0.3,
            "sector": 0.4,
            "country": 0.5,
            "provider": 0.6,
            "symbol": 0.8,
        }

        # 添加边（限制每个属性最多产生一定数量的边）
        def add_edges_from_group(group, attr_name, max_per_group=8):
            for val, news_ids in group.items():
                if len(news_ids) < 2:
                    continue
                count = 0
                for i in range(len(news_ids)):
                    for j in range(i + 1, len(news_ids)):
                        if count >= max_per_group:
                            break
                        pair = tuple(sorted([news_ids[i], news_ids[j]]))
                        if pair not in added_pairs:
                            added_pairs.add(pair)
                            edges.append({
                                "source": news_ids[i],
                                "target": news_ids[j],
                                "type": f"shared_{attr_name}",
                                "confidence": edge_weights.get(attr_name, 0.5),
                            })
                            count += 1

        add_edges_from_group(market_groups, "market", max_per_group=5)
        add_edges_from_group(sector_groups, "sector", max_per_group=8)
        add_edges_from_group(country_groups, "country", max_per_group=6)
        add_edges_from_group(provider_groups, "provider", max_per_group=4)
        add_edges_from_group(symbol_groups, "symbol", max_per_group=10)

        return jsonify({"nodes": nodes, "edges": edges})
    finally:
        db.close()


def _hour_label(h: int) -> str:
    """将 Unix 时间戳转换为 'HH:00' 格式（北京时间）"""
    import datetime
    return datetime.datetime.fromtimestamp(h, tz=_BJ_TZ).strftime("%H:00")


def _time_label(ts: int) -> str:
    """将 Unix 时间戳转换为 'HH:MM' 格式（北京时间）"""
    import datetime
    return datetime.datetime.fromtimestamp(ts, tz=_BJ_TZ).strftime("%H:%M")


import datetime as _dt
_BJ_TZ = _dt.timezone(_dt.timedelta(hours=8))


# ── API: Analytics ────────────────────────────────────────

@app.route("/api/analytics/period")
def api_analytics_period():
    """按周/月/日聚合新闻量 + 语言拆分
    query: type=week|month|day (default week), limit=8 (default 8)
    """
    ptype = request.args.get("type", "week")
    try:
        limit = int(request.args.get("limit", 100))
    except (TypeError, ValueError):
        return jsonify({"error": "limit must be int"}), 400
    if limit < 1 or limit > 10000:
        return jsonify({"error": "limit 1-10000"}), 400

    fmt = {"week": "%Y-W%W", "month": "%Y-%m", "day": "%m-%d"}.get(ptype)
    if not fmt:
        return jsonify({"error": "type must be week|month|day"}), 400

    db = get_db()
    try:
        rows = db.execute(
            f"""SELECT strftime('{fmt}', datetime(published,'unixepoch','+8 hours')) AS period,
                       COUNT(*) AS total,
                       SUM(CASE WHEN lang='en'      THEN 1 ELSE 0 END) AS en,
                       SUM(CASE WHEN lang='zh-Hans' THEN 1 ELSE 0 END) AS zh,
                       SUM(CASE WHEN is_flash=1    THEN 1 ELSE 0 END) AS flash
                FROM raw_news
                GROUP BY period
                HAVING period IS NOT NULL
                ORDER BY period DESC
                LIMIT ?""", (limit,)
        ).fetchall()
    finally:
        db.close()
    periods = [
        {
            "period": r["period"],
            "total":  r["total"],
            "en":     r["en"]  or 0,
            "zh":     r["zh"]  or 0,
            "flash":  r["flash"] or 0,
        }
        for r in rows
    ]
    periods.reverse()  # 升序展示
    return jsonify({
        "type":    ptype,
        "limit":   limit,
        "count":   len(periods),
        "scope":   "all_history",
        "timezone": "Asia/Shanghai",
        "periods": periods,
    })


@app.route("/api/analytics")
def api_analytics():
    hours = int(request.args.get("hours", 24))
    now = int(time.time())
    since = now - hours * 3600
    previous_since = since - hours * 3600
    db = get_db()
    try:
        market_dist = db.execute(
            "SELECT market, COUNT(*) n FROM raw_news WHERE published>=? AND published<? GROUP BY market ORDER BY n DESC", (since, now)
        ).fetchall()
        urgency_dist = db.execute(
            "SELECT urgency, COUNT(*) n FROM raw_news WHERE published>=? AND published<? GROUP BY urgency ORDER BY urgency", (since, now)
        ).fetchall()
        top_sources = db.execute(
            "SELECT provider, COUNT(*) n FROM raw_news WHERE published>=? AND published<? GROUP BY provider ORDER BY n DESC LIMIT 15", (since, now)
        ).fetchall()
        symbols_rows = db.execute(
            "SELECT symbols FROM raw_news WHERE published>=? AND published<? AND symbols!='[]'", (since, now)
        ).fetchall()
        hour_rows = db.execute(
            """SELECT strftime('%Y-%m-%d %H:00', datetime(published,'unixepoch','+8 hours')) as hour,
                      COUNT(*) n FROM raw_news WHERE published>=? AND published<?
               GROUP BY hour ORDER BY hour""", (since, now)
        ).fetchall()
        lang_dist = db.execute(
            "SELECT lang, COUNT(*) n FROM raw_news WHERE published>=? AND published<? GROUP BY lang", (since, now)
        ).fetchall()
        flash_count = db.execute(
            "SELECT COUNT(*) FROM raw_news WHERE published>=? AND published<? AND is_flash=1", (since, now)
        ).fetchone()[0]
        cross = db.execute(
            "SELECT market, lang, COUNT(*) n FROM raw_news WHERE published>=? AND published<? GROUP BY market,lang", (since, now)
        ).fetchall()
        day_rows = db.execute(
            """SELECT strftime('%m-%d', datetime(published,'unixepoch','+8 hours')) as day,
                      COUNT(*) n FROM raw_news WHERE published>=? AND published<?
               GROUP BY day ORDER BY day""", (since, now)
        ).fetchall()
        current_metrics = db.execute(
            """SELECT COUNT(*) AS total,
                      MAX(published) AS data_as_of,
                      COUNT(DISTINCT strftime('%Y-%m-%d %H:00',
                                             datetime(published,'unixepoch','+8 hours'))) AS coverage_hours,
                      SUM(CASE WHEN urgency=3 THEN 1 ELSE 0 END) AS high_count
               FROM raw_news
               WHERE published>=? AND published<?""",
            (since, now),
        ).fetchone()
        previous_metrics = db.execute(
            """SELECT COUNT(*) AS total,
                      SUM(CASE WHEN urgency=3 THEN 1 ELSE 0 END) AS high_count
               FROM raw_news
               WHERE published>=? AND published<?""",
            (previous_since, since),
        ).fetchone()
        market_hour_rows = db.execute(
            """SELECT strftime('%Y-%m-%d %H:00',
                               datetime(published,'unixepoch','+8 hours')) AS hour,
                      market, COUNT(*) AS n
               FROM raw_news
               WHERE published>=? AND published<?
               GROUP BY hour, market
               ORDER BY hour, market""",
            (since, now),
        ).fetchall()
    finally:
        db.close()

    sym_counter = Counter()
    for row in symbols_rows:
        for s in json.loads(row[0] or "[]"):
            sym_counter[s.split(":")[-1] if ":" in s else s] += 1

    cross_map = {}
    for r in cross:
        cross_map.setdefault(r["market"], {})[r["lang"]] = r["n"]

    total = int(current_metrics["total"] or 0)
    # Hour buckets can straddle both edges of an exact rolling window.  Keep
    # the displayed coverage bounded by the selected window so `25 / 24`
    # cannot imply that the data covers more time than was requested.
    coverage_hours = min(int(current_metrics["coverage_hours"] or 0), hours)
    high_count = int(current_metrics["high_count"] or 0)
    previous_total = int(previous_metrics["total"] or 0)
    previous_high_count = int(previous_metrics["high_count"] or 0)
    previous_high_rate = (
        previous_high_count / previous_total if previous_total else None
    )

    return jsonify({
        "market_dist":  [{"market": r["market"], "n": r["n"]} for r in market_dist],
        "urgency_dist": [{"urgency": r["urgency"], "n": r["n"]} for r in urgency_dist],
        "top_sources":  [{"provider": r["provider"], "n": r["n"]} for r in top_sources],
        "top_symbols":  [{"symbol": s, "n": n} for s, n in sym_counter.most_common(20)],
        "hour_series":  [{"hour": r["hour"], "n": r["n"]} for r in hour_rows],
        "day_series":   [{"day": r["day"], "n": r["n"]} for r in day_rows],
        "lang_dist":    [{"lang": r["lang"], "n": r["n"]} for r in lang_dist],
        "market_lang":  cross_map,
        "flash_count":  flash_count,
        "window": {
            "hours": hours,
            "start": since,
            "end": now,
            "timezone": "Asia/Shanghai",
        },
        "data_as_of": current_metrics["data_as_of"],
        "total": total,
        "coverage_hours": coverage_hours,
        "avg_per_hour": total / coverage_hours if coverage_hours else 0.0,
        "high_urgency_rate": high_count / total if total else 0.0,
        "previous_total": previous_total if previous_total else None,
        "previous_high_urgency_rate": previous_high_rate,
        "market_hour_series": [
            {"hour": r["hour"], "market": r["market"], "n": r["n"]}
            for r in market_hour_rows
        ],
        "top_source_share": (
            top_sources[0]["n"] / total if total and top_sources else 0.0
        ),
    })


# ── API: Timeline Narrative（时间线因果链 + AI 叙事）─────────

@app.route("/api/timeline_narrative")
def api_timeline_narrative():
    """返回小时级因果链叙事（时间线用）"""
    hours = int(request.args.get("hours", 24))
    since = int(time.time()) - hours * 3600
    current_hour = (int(time.time()) // 3600) * 3600

    db = get_db()
    try:
        # 尝试从 hour_causal_narratives 读取
        rows = db.execute(
            """SELECT id, hour_bucket, ai_chain, ai_summary,
                      total_events, computed_at, computed_by
               FROM hour_causal_narratives
               WHERE hour_bucket >= ?
               ORDER BY hour_bucket DESC""",
            (since,)
        ).fetchall()

        if rows:
            items = []
            for r in rows:
                items.append({
                    "hour":        r["hour_bucket"],
                    "hour_label": _hour_label(r["hour_bucket"]),
                    "ai_summary": r["ai_summary"],
                    "causal_chain": json.loads(r["ai_chain"] or "[]"),
                    "total_events": r["total_events"],
                    "computed_by": r["computed_by"],
                })
            return jsonify({"hours": items, "source": "ai"})

        # 降级：从 event_summaries 实时聚合
        summary_rows = db.execute(
            """SELECT id, hour_bucket, top_events, ai_narrative,
                      event_count, computed_at, computed_by
               FROM event_summaries
               WHERE hour_bucket >= ?
               ORDER BY hour_bucket DESC""",
            (since,)
        ).fetchall()

        items = []
        for r in summary_rows:
            top_events = json.loads(r["top_events"] or "[]")
            # 转换为简化 causal_chain
            chain = [
                {
                    "event": e.get("title", "")[:40],
                    "cause": "新闻事件",
                    "effect": e.get("summary", "")[:30],
                    "news_ids": [e.get("news_id", "")],
                }
                for e in top_events[:3]
            ]
            items.append({
                "hour":        r["hour_bucket"],
                "hour_label": _hour_label(r["hour_bucket"]),
                "ai_summary": r["ai_narrative"] or f"本小时共 {r['event_count']} 条事件",
                "causal_chain": chain,
                "total_events": r["event_count"],
                "computed_by": r["computed_by"],
            })

        return jsonify({"hours": items, "source": "realtime"})
    finally:
        db.close()


@app.route("/api/global_narrative")
def api_global_narrative():
    """返回全局叙事（跨时间/跨区域的关联分析和洞察）"""
    hours = int(request.args.get("hours", 24))

    db = get_db()
    try:
        # 尝试读取最新一条全局叙事
        row = db.execute(
            """SELECT id, generated_at, lookback_hours, news_count,
                      global_view, insights, symbol_network,
                      cross_region_links, time_patterns, computed_by
               FROM global_narratives
               WHERE generated_at >= ?
               ORDER BY generated_at DESC
               LIMIT 1""",
            (int(time.time()) - hours * 3600,)
        ).fetchone()

        if row:
            return jsonify({
                "source": "ai",
                "generated_at": row["generated_at"],
                "lookback_hours": row["lookback_hours"],
                "news_count": row["news_count"],
                "global_view": json.loads(row["global_view"] or "{}"),
                "insights": json.loads(row["insights"] or "[]"),
                "symbol_network": json.loads(row["symbol_network"] or "{}"),
                "cross_region_links": json.loads(row["cross_region_links"] or "[]"),
                "time_patterns": json.loads(row["time_patterns"] or "{}"),
                "computed_by": row["computed_by"],
            })

        return jsonify({"source": "none", "message": "暂无全局叙事数据，请等待 AI 生成"})
    finally:
        db.close()


@app.route("/api/generate_global", methods=["POST"])
def api_generate_global():
    """手动触发全局叙事生成（用于测试）"""
    hours = int(request.args.get("hours", 24))

    import asyncio
    from pipeline.global_narrative import run_global_narrative

    try:
        result = asyncio.run(run_global_narrative(hours))
        if "error" in result:
            return jsonify({"error": result["error"]}), 400
        return jsonify({"success": True, "theme": result["global_view"].get("theme", "N/A")})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/global_narrative/history")
def api_global_narrative_history():
    """返回全局叙事历史（最近 N 条）—— 用于追溯连续性"""
    limit = int(request.args.get("limit", 10))

    db = get_db()
    try:
        # 用 PRAGMA 检查是否有 references_history_ids 列
        cols = [r["name"] for r in db.execute("PRAGMA table_info(global_narratives)").fetchall()]
        has_refs = "references_history_ids" in cols

        select_cols = "id, generated_at, lookback_hours, news_count, global_view, insights, computed_by"
        if has_refs:
            select_cols += ", references_history_ids"

        rows = db.execute(
            f"""SELECT {select_cols}
                FROM global_narratives
                ORDER BY generated_at DESC
                LIMIT ?""",
            (limit,)
        ).fetchall()

        history = []
        for r in rows:
            try:
                gv = json.loads(r["global_view"] or "[]")
            except Exception:
                gv = []
            try:
                ins = json.loads(r["insights"] or "[]")
            except Exception:
                ins = []
            try:
                refs = json.loads(r["references_history_ids"]) if has_refs and r["references_history_ids"] else []
            except Exception:
                refs = []
            # 提取每个 viewpoint 的 theme（用于 list 显示）
            themes = []
            if isinstance(gv, list):
                for v in gv[:5]:
                    if isinstance(v, dict):
                        themes.append(v.get("theme", "")[:60])
            history.append({
                "id": r["id"],
                "generated_at": r["generated_at"],
                "lookback_hours": r["lookback_hours"],
                "news_count": r["news_count"],
                "computed_by": r["computed_by"],
                "themes": themes,
                "first_theme": themes[0] if themes else "(无主题)",
                "insight_count": len(ins) if isinstance(ins, list) else 0,
                "references_history_ids": refs,
            })

        return jsonify({
            "ok": True,
            "count": len(history),
            "history": history,
        })
    finally:
        db.close()


# ── Period Insights API（多周期 AI 洞察 + 多空板块） ─────────
@app.route("/api/insights/period", methods=["GET"])
def api_insights_period_get():
    """读周期洞察（缓存优先）。period=daily|3day|weekly|monthly"""
    period = request.args.get("period", "daily")
    import asyncio
    from pipeline.period_insights import get_period_insight
    try:
        result = asyncio.run(get_period_insight(period, force_regenerate=False))
        return jsonify(result)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/insights/period/all", methods=["GET"])
def api_insights_period_all():
    """一次返回 4 个周期"""
    import asyncio
    from pipeline.period_insights import get_all_periods
    try:
        result = asyncio.run(get_all_periods())
        return jsonify(result)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/insights/generate", methods=["POST"])
def api_insights_generate():
    """手动触发重新生成某个周期。period=daily|3day|weekly|monthly"""
    period = request.args.get("period", "daily")
    import asyncio
    from pipeline.period_insights import get_period_insight
    try:
        result = asyncio.run(get_period_insight(period, force_regenerate=True))
        if result.get("ok"):
            return jsonify(result)
        return jsonify(result), 400
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/insights/history", methods=["GET"])
def api_insights_history():
    """历史洞察列表。period=daily|3day|weekly|monthly（不传则全部）&limit=N"""
    period = request.args.get("period")
    limit = int(request.args.get("limit", 20))
    import asyncio
    from pipeline.period_insights import get_period_history
    try:
        result = asyncio.run(get_period_history(period, limit))
        return jsonify(result)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/insights/compare", methods=["GET"])
def api_insights_compare():
    """对比最新 vs 上一期（连续性 diff）。period=daily|3day|weekly|monthly"""
    period = request.args.get("period", "daily")
    import asyncio
    from pipeline.period_insights import get_period_compare
    try:
        result = asyncio.run(get_period_compare(period))
        if not result.get("ok"):
            return jsonify(result), 400 if "error" in result and result.get("error") != "no_history" else 200
        return jsonify(result)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


# ── Pages ─────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory(WEB_DIR, "index.html")

# ── 资产溢价页面 (v1.2.3+ Phase 3) ────────────────────────────

@app.route("/premium")
def premium_page():
    return send_from_directory(WEB_DIR, "premium.html")


@app.route("/analytics")
def analytics():
    return send_from_directory(WEB_DIR, "analytics.html")

@app.route("/timeline")
def timeline_page():
    return send_from_directory(WEB_DIR, "timeline.html")

@app.route("/graph")
def graph_page():
    return send_from_directory(WEB_DIR, "graph.html")

@app.route("/graph3d")
def graph3d_page():
    return send_from_directory(WEB_DIR, "graph3d.html")

@app.route("/system")
def system_page():
    return send_from_directory(WEB_DIR, "system.html")

@app.route("/backup")
def backup_page():
    return send_from_directory(WEB_DIR, "backup.html")

@app.route("/config/backfill")
def backfill_config_page():
    return send_from_directory(WEB_DIR, "config_backfill.html")

@app.route("/history")
def history_page():
    return send_from_directory(WEB_DIR, "history.html")

def _free_port(port: int):
    """如果端口被占用，先杀掉占用进程"""
    import subprocess, signal
    result = subprocess.run(
        ["lsof", "-ti", f"tcp:{port}"],
        capture_output=True, text=True
    )
    pids = result.stdout.strip().split()
    for pid in pids:
        try:
            os.kill(int(pid), signal.SIGTERM)
            print(f"[server] 已终止占用端口 {port} 的进程 PID={pid}")
        except PermissionError:
            print(f"[server] 无权限终止占用端口 {port} 的进程 PID={pid}，跳过")
        except ProcessLookupError:
            pass
    if pids:
        import time as _time
        _time.sleep(0.5)


# ── Backup 业务逻辑 ──
def _do_backup() -> dict:
    """执行一次备份（在线热备 + gzip 压缩 + 清理过期）。返回元数据。"""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    raw_path = os.path.join(BACKUP_DIR, f"{BACKUP_PREFIX}{ts}.db")
    gz_path = f"{raw_path}.gz"

    # SQLite 在线热备（不锁表）
    src = sqlite3.connect(_settings.DB_PATH)
    dst = sqlite3.connect(raw_path)
    with dst:
        src.backup(dst)
    dst.close()
    src.close()

    # gzip 压缩
    with open(raw_path, "rb") as f_in, gzip.open(gz_path, "wb", compresslevel=6) as f_out:
        shutil.copyfileobj(f_in, f_out)
    os.remove(raw_path)

    raw_size = os.path.getsize(gz_path)
    _backup_schedule["last_run"] = datetime.now().isoformat(timespec="seconds")
    return {
        "ok": True,
        "file": os.path.basename(gz_path),
        "size_mb": round(raw_size / 1024 / 1024, 2),
        "created_at": datetime.now().isoformat(timespec="seconds"),
    }


def _list_backups() -> list[dict]:
    """列出所有备份"""
    os.makedirs(BACKUP_DIR, exist_ok=True)
    out = []
    for f in sorted(os.listdir(BACKUP_DIR), reverse=True):
        if not (f.startswith(BACKUP_PREFIX) and f.endswith(".db.gz")):
            continue
        p = os.path.join(BACKUP_DIR, f)
        st = os.stat(p)
        out.append({
            "name": f,
            "size_mb": round(st.st_size / 1024 / 1024, 2),
            "created_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
            "age_days": round((time.time() - st.st_mtime) / 86400, 1),
        })
    return out


def _restore_backup(filename: str) -> dict:
    """从指定备份恢复。安全机制：恢复前先自动备份当前 DB。"""
    if not filename or "/" in filename or ".." in filename:
        return {"ok": False, "error": "invalid filename"}
    gz_path = os.path.join(BACKUP_DIR, filename)
    if not os.path.exists(gz_path):
        return {"ok": False, "error": "file not found"}
    if not (filename.startswith(BACKUP_PREFIX) and filename.endswith(".db.gz")):
        return {"ok": False, "error": "invalid file format"}

    # 1. 恢复前自动备份当前 DB（防恢复出错）
    pre_meta = _do_backup()
    pre_meta["file"] = "pre_restore_" + pre_meta["file"]

    # 2. 解压覆盖
    with gzip.open(gz_path, "rb") as f_in, open(_settings.DB_PATH, "wb") as f_out:
        shutil.copyfileobj(f_in, f_out)

    return {
        "ok": True,
        "restored_from": filename,
        "pre_restore_backup": pre_meta["file"],
    }


def _delete_backup(filename: str) -> dict:
    if not filename or "/" in filename or ".." in filename:
        return {"ok": False, "error": "invalid filename"}
    p = os.path.join(BACKUP_DIR, filename)
    if not os.path.exists(p):
        return {"ok": False, "error": "file not found"}
    if not (filename.startswith(BACKUP_PREFIX) and filename.endswith(".db.gz")):
        return {"ok": False, "error": "invalid file format"}
    os.remove(p)
    return {"ok": True}


# ── Backup API ──
@app.route("/api/backup/list")
def api_backup_list():
    backups = _list_backups()
    total_size = sum(b["size_mb"] for b in backups)
    return jsonify({
        "backups": backups,
        "count": len(backups),
        "total_size_mb": round(total_size, 2),
        "backup_dir": BACKUP_DIR,
    })


@app.route("/api/backup/create", methods=["POST"])
def api_backup_create():
    try:
        meta = _do_backup()
        return jsonify(meta)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/backup/restore", methods=["POST"])
def api_backup_restore():
    data = request.get_json(silent=True) or {}
    filename = (data.get("filename") or "").strip()
    if not filename:
        return jsonify({"ok": False, "error": "filename required"}), 400
    try:
        return jsonify(_restore_backup(filename))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/backup/<path:filename>", methods=["DELETE"])
def api_backup_delete(filename):
    try:
        return jsonify(_delete_backup(filename))
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/backup/schedule", methods=["GET"])
def api_backup_schedule_get():
    """获取备份计划状态"""
    enabled = _backup_schedule["enabled"]
    hour = _backup_schedule["hour"]
    last_run = _backup_schedule["last_run"]
    # 计算下次运行时间
    now = datetime.now()
    next_run = now.replace(hour=hour, minute=0, second=0, microsecond=0)
    if next_run <= now:
        next_run += timedelta(days=1)
    return jsonify({
        "enabled": enabled,
        "hour": hour,
        "last_run": last_run,
        "next_run": next_run.isoformat(timespec="seconds"),
        "db_path": _settings.DB_PATH,
        "backup_dir": BACKUP_DIR,
    })


@app.route("/api/backup/schedule", methods=["POST"])
def api_backup_schedule_set():
    """设置备份计划（保留策略已禁用：所有备份永不自动删除）"""
    data = request.get_json(silent=True) or {}
    if "enabled" in data:
        _backup_schedule["enabled"] = bool(data["enabled"])
    if "hour" in data:
        h = int(data["hour"])
        if not (0 <= h <= 23):
            return jsonify({"ok": False, "error": "hour must be 0-23"}), 400
        _backup_schedule["hour"] = h
    return jsonify({"ok": True, **_backup_schedule})


@app.route("/api/backup/info", methods=["GET"])
def api_backup_info():
    """DB & 备份路径 + 当前状态（不修改任何文件）"""
    # DB 大小
    db_size_mb = 0.0
    db_row_count = 0
    db_exists = os.path.exists(_settings.DB_PATH)
    if db_exists:
        db_size_mb = round(os.path.getsize(_settings.DB_PATH) / 1024 / 1024, 2)
        try:
            conn = sqlite3.connect(_settings.DB_PATH)
            try:
                db_row_count = conn.execute("SELECT COUNT(*) FROM raw_news").fetchone()[0]
            except sqlite3.OperationalError:
                # 表不存在（DB 刚 init 还没建表）
                db_row_count = 0
            finally:
                conn.close()
        except Exception:
            db_row_count = 0

    # 最近一次备份
    last_backup = None
    if os.path.isdir(BACKUP_DIR):
        backups = [
            f for f in os.listdir(BACKUP_DIR)
            if f.startswith(BACKUP_PREFIX) and f.endswith(".db.gz")
        ]
        if backups:
            latest = max(backups, key=lambda f: os.path.getmtime(os.path.join(BACKUP_DIR, f)))
            p = os.path.join(BACKUP_DIR, latest)
            st = os.stat(p)
            last_backup = {
                "file": latest,
                "size_mb": round(st.st_size / 1024 / 1024, 2),
                "created_at": datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds"),
            }

    return jsonify({
        "db_path":     _settings.DB_PATH,
        "db_exists":   db_exists,
        "db_size_mb":  db_size_mb,
        "db_row_count": db_row_count,
        "backup_dir":  BACKUP_DIR,
        "last_backup": last_backup,
        "schedule": {
            "enabled":  _backup_schedule["enabled"],
            "hour":     _backup_schedule["hour"],
            "last_run": _backup_schedule["last_run"],
        },
    })


# ── 备份 scheduler 线程（每分钟检查，到点跑）──
def _backup_scheduler_loop():
    """独立线程：每 30s 检查一次，到 hour:00 跑备份"""
    last_run_hour_key = None
    while True:
        try:
            if _backup_schedule["enabled"]:
                now = datetime.now()
                hour_key = f"{now.year}-{now.month}-{now.day}-{now.hour}"
                if now.hour == _backup_schedule["hour"] and now.minute < 5 and hour_key != last_run_hour_key:
                    last_run_hour_key = hour_key
                    print(f"[backup-scheduler] 触发定时备份 @ {now.isoformat(timespec='seconds')}")
                    meta = _do_backup()
                    print(f"[backup-scheduler] 完成: {meta['file']} ({meta['size_mb']} MB)")
        except Exception as e:
            print(f"[backup-scheduler] 错误: {e}")
        time.sleep(30)


# 启动 scheduler 线程
_backup_scheduler_thread = threading.Thread(target=_backup_scheduler_loop, daemon=True)
_backup_scheduler_thread.start()


# ── Backfill 任务管理 ──
BACKFILL_SCRIPT = os.path.join(os.path.dirname(WEB_DIR), "scripts", "backfill_story_body.py")
BACKFILL_LOG = os.path.join(os.path.dirname(WEB_DIR), "logs", "backfill.log")
BACKFILL_LOCK = "/tmp/tvnews_backfill.lock"
_backfill_state = {
    "status": "idle",   # idle / running / done / error
    "pid": None,
    "limit": None,
    "delay": None,
    "started_at": None,
    "ended_at": None,
    "exit_code": None,
    "log_tail": [],
    "pending_before": 0,
    "pending_after": 0,
}


def _backfill_pending() -> int:
    """查询当前未回填条数"""
    db = sqlite3.connect(_settings.DB_PATH)
    try:
        n = db.execute("SELECT COUNT(*) FROM raw_news WHERE story_body IS NULL OR length(story_body) < 5").fetchone()[0]
        return n
    finally:
        db.close()


@app.route("/api/backfill/preview")
def api_backfill_preview():
    """查看当前未回填条数 + 上次状态"""
    pending = _backfill_pending()
    return jsonify({
        "pending": pending,
        "state": _backfill_state,
    })


@app.route("/api/backfill/run", methods=["POST"])
def api_backfill_run():
    """启动后台回填任务（独立子进程）"""
    if os.path.exists(BACKFILL_LOCK):
        return jsonify({"ok": False, "error": "已有回填任务在运行（lockfile 存在）"}), 400

    data = request.get_json(silent=True) or {}
    try:
        limit = int(data.get("limit", 500))
        delay = float(data.get("delay", 0.8))
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "limit / delay 必须是数字"}), 400
    if limit < 1 or limit > 10000:
        return jsonify({"ok": False, "error": "limit 必须在 1-10000"}), 400
    if delay < 0.1 or delay > 10:
        return jsonify({"ok": False, "error": "delay 必须在 0.1-10 秒"}), 400

    if not os.path.exists(BACKFILL_SCRIPT):
        return jsonify({"ok": False, "error": f"脚本不存在: {BACKFILL_SCRIPT}"}), 500

    try:
        os.makedirs(os.path.dirname(BACKFILL_LOG), exist_ok=True)
        with open(BACKFILL_LOCK, "w") as f:
            f.write(f"{os.getpid()}\n{datetime.now().isoformat()}\n")
        log_f = open(BACKFILL_LOG, "a", buffering=1)
        log_f.write(f"\n=== 启动回填 @ {datetime.now().isoformat()} (limit={limit}, delay={delay}) ===\n")
        proc = subprocess.Popen(
            [sys.executable, BACKFILL_SCRIPT, "--limit", str(limit), "--delay", str(delay)],
            stdout=log_f,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        _backfill_state.update({
            "status": "running",
            "pid": proc.pid,
            "limit": limit,
            "delay": delay,
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "ended_at": None,
            "exit_code": None,
            "log_tail": [],
            "pending_before": _backfill_pending(),
        })
        return jsonify({"ok": True, "pid": proc.pid, "limit": limit, "delay": delay, "pending_before": _backfill_state["pending_before"]})
    except Exception as e:
        if os.path.exists(BACKFILL_LOCK):
            try: os.remove(BACKFILL_LOCK)
            except OSError: pass
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/backfill/status")
def api_backfill_status():
    """当前回填任务状态 + 进度"""
    # 检查 PID 是否还活
    if _backfill_state.get("pid"):
        try:
            os.kill(_backfill_state["pid"], 0)  # 信号 0 = 检查存活
            still_running = True
        except (ProcessLookupError, PermissionError):
            still_running = False
        if not still_running and _backfill_state["status"] == "running":
            _backfill_state["status"] = "done"
            _backfill_state["ended_at"] = datetime.now().isoformat(timespec="seconds")
            _backfill_state["pending_after"] = _backfill_pending()
            if os.path.exists(BACKFILL_LOCK):
                try: os.remove(BACKFILL_LOCK)
                except OSError: pass
    # 读 log 尾部
    if os.path.exists(BACKFILL_LOG):
        try:
            with open(BACKFILL_LOG, "r") as f:
                lines = f.readlines()
                _backfill_state["log_tail"] = lines[-30:]
        except Exception:
            pass
    return jsonify(_backfill_state)


@app.route("/api/backfill/stop", methods=["POST"])
def api_backfill_stop():
    """强制停止当前回填任务"""
    pid = _backfill_state.get("pid")
    if not pid or _backfill_state["status"] != "running":
        return jsonify({"ok": False, "error": "没有运行中的任务"}), 400
    try:
        os.kill(pid, 15)  # SIGTERM
    except ProcessLookupError:
        pass
    if os.path.exists(BACKFILL_LOCK):
        try: os.remove(BACKFILL_LOCK)
        except OSError: pass
    _backfill_state["status"] = "stopped"
    _backfill_state["ended_at"] = datetime.now().isoformat(timespec="seconds")
    return jsonify({"ok": True})


# ── API: AI 管理状态（只读 — 永不出 API key 原值）─────────
@app.route("/api/system/ai_status")
def api_system_ai_status():
    """AI 洞察管理的实时状态（前端 /system + /config/backfill 共用）。

    安全：永远不返回 API key 原值。只返回是否已配置 + 长度 + 来源描述。
    """
    api_key = (_settings.MINIMAX_API_KEY or "").strip()
    api_key_set = bool(api_key)
    # 仅暴露长度和首/末 4 位掩码（便于用户确认是同一把 key）
    api_key_masked = None
    if api_key_set and len(api_key) >= 8:
        api_key_masked = f"{api_key[:4]}…{api_key[-4:]}（共 {len(api_key)} 字符）"
    elif api_key_set:
        api_key_masked = f"（共 {len(api_key)} 字符）"

    # period_insights: 每周期最近一次生成时间
    periods = {}
    try:
        db = get_db()
        for period in ("daily", "3day", "weekly", "monthly"):
            row = db.execute(
                """SELECT generated_at, period_start, news_count, computed_by
                   FROM period_insights
                   WHERE period = ?
                   ORDER BY generated_at DESC LIMIT 1""",
                (period,),
            ).fetchone()
            if row:
                periods[period] = {
                    "generated_at": int(row["generated_at"]),
                    "period_start": int(row["period_start"]),
                    "news_count":   int(row["news_count"]),
                    "provider":     row["computed_by"],
                }
            else:
                periods[period] = None
    except Exception:
        pass

    # global_narratives: 最近一次
    last_global = None
    try:
        db = get_db()
        # 先看 columns
        cols = [r["name"] for r in db.execute("PRAGMA table_info(global_narratives)").fetchall()]
        # 尝试几个可能的列名
        gen_col = "generated_at" if "generated_at" in cols else ("ts" if "ts" in cols else None)
        prov_col = "computed_by" if "computed_by" in cols else ("provider" if "provider" in cols else None)
        if gen_col:
            sql = f"SELECT {gen_col} AS ga"
            if prov_col: sql += f", {prov_col} AS prov"
            sql += " FROM global_narratives"
            sql += f" ORDER BY {gen_col} DESC LIMIT 1"
            row = db.execute(sql).fetchone()
            if row:
                last_global = {"generated_at": int(row["ga"])}
                if prov_col and row["prov"]:
                    last_global["provider"] = row["prov"]
    except Exception:
        pass

    # 解析 .env 文件路径（供前端展示「修改位置」提示）
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_path = os.path.join(project_root, ".env")
    env_exists = os.path.exists(env_path)

    return jsonify({
        "provider":        "MiniMax",
        "model":           _settings.MINIMAX_MODEL,
        "base_url":        _settings.MINIMAX_BASE_URL,
        "api_key_set":     api_key_set,
        "api_key_masked":  api_key_masked,
        "api_key_source":  ".env (MINIMAX_API_KEY)",
        "api_key_path":    env_path,
        "env_exists":      env_exists,
        "periods":         periods,
        "last_global_narrative": last_global,
        "note":            "API key 配置在 .env 文件，修改后需重启 News/Web 服务才能生效。",
    })


# ── AI 自主交易代理（v1.2） APIs ───────────────────────
# 设计：用户只观察 + 紧急暂停；AI 全自动 5 角色闭环
# 11 个 API: status / decisions / positions / positions_close /
#            history / reflections / pause / resume /
#            run_daily / run_review / run_reflect

@app.route("/trade")
def trade_page():
    return send_from_directory(WEB_DIR, "trade.html")


@app.route("/api/trade/status")
def api_trade_status():
    """AI 自主交易总览：风险状态 + 持仓数 + 今日 P&L + 最近决策时间 + 持仓聚合 (unrealized/exposure)。"""
    try:
        from core.risk_guard import get_status
        risk = get_status()

        # 最近一次 advisor 决策
        last_advisor = None
        last_review = None
        last_reflect = None
        try:
            db = get_db()
            row = db.execute(
                "SELECT MAX(decision_date), MAX(created_at) FROM trade_decisions WHERE decision_type='recommendation'"
            ).fetchone()
            if row and row[1]:
                last_advisor = {"date": row[0], "ts": int(row[1])}
            # 最近一次 review (从 trade_history.exit_date 推断)
            row = db.execute("SELECT MAX(exit_date), MAX(generated_at) FROM trade_history").fetchone()
            if row and row[1]:
                last_review = {"date": row[0], "ts": int(row[1])}
            # 最近一次 reflect
            row = db.execute(
                "SELECT MAX(adjustment_date), MAX(created_at) FROM strategy_adjustments"
            ).fetchone()
            if row and row[1]:
                last_reflect = {"date": row[0], "ts": int(row[1])}
        except Exception:
            pass

        # 限制值（前端展示用）
        # MAX_POSITIONS = 0 → "无限制" (sentinel)
        from config import settings as _s
        _max_pos = int(getattr(_s, "MAX_POSITIONS", 0))
        limits = {
            "max_position_usd": float(getattr(_s, "MAX_POSITION_USD", 100.0)),
            "max_ticker_usd":   float(getattr(_s, "MAX_TICKER_USD", 500.0)),
            "max_positions":    _max_pos if _max_pos > 0 else None,  # None = 不限
            "max_daily_loss":   float(getattr(_s, "MAX_DAILY_LOSS", -300.0)),
        }

        # 持仓聚合 (v1.2.1+: 给 dashboard 加 unrealized P&L + 总 exposure)
        position_stats = {
            "open_count": risk.get("current_open_positions", 0),
            "total_exposure_usd": 0.0,
            "unrealized_pnl": 0.0,
            "unrealized_pnl_pct_weighted": 0.0,
            "by_ticker": {},  # ticker -> {qty_usd, unrealized_pnl, current_price, direction}
            "top_performer": None,  # {ticker, pnl_pct}
            "worst_performer": None,
        }
        try:
            from core.price_client import get_close
            db = get_db()
            open_pos = db.execute(
                """SELECT id, ticker, tv_ticker, direction, entry_price, entry_date,
                          quantity_usd, created_at
                   FROM trade_positions WHERE current_status='open' ORDER BY created_at DESC"""
            ).fetchall()
            today = today_shanghai()
            total_exposure = 0.0
            weighted_pct_sum = 0.0
            weight_sum = 0.0
            for p in open_pos:
                p = dict(p)
                ep = float(p["entry_price"] or 0)
                qty = float(p["quantity_usd"] or 0)
                total_exposure += qty
                cur = None
                try:
                    cur = get_close(p["ticker"], today)
                except Exception:
                    cur = None
                pnl = None
                pnl_pct = None
                if cur is not None and cur > 0 and ep > 0:
                    if p["direction"] == "long":
                        pnl = (cur - ep) * (qty / ep)
                        pnl_pct = (cur - ep) / ep * 100
                    else:
                        pnl = (ep - cur) * (qty / ep)
                        pnl_pct = (ep - cur) / ep * 100
                    position_stats["unrealized_pnl"] += pnl
                    weighted_pct_sum += pnl_pct * qty
                    weight_sum += qty
                # by ticker
                tk = p["ticker"]
                if tk not in position_stats["by_ticker"]:
                    position_stats["by_ticker"][tk] = {
                        "ticker": tk, "direction": p["direction"],
                        "entry_price": ep, "current_price": cur,
                        "quantity_usd": 0.0, "unrealized_pnl": 0.0,
                        "positions": 0,
                    }
                bt = position_stats["by_ticker"][tk]
                bt["quantity_usd"] += qty
                bt["positions"] += 1
                if pnl is not None:
                    bt["unrealized_pnl"] += pnl
                if cur is not None and bt.get("current_price") is None:
                    bt["current_price"] = cur
            position_stats["total_exposure_usd"] = round(total_exposure, 2)
            position_stats["unrealized_pnl"] = round(position_stats["unrealized_pnl"], 2)
            if weight_sum > 0:
                position_stats["unrealized_pnl_pct_weighted"] = round(weighted_pct_sum / weight_sum, 2)

            # top / worst performer
            tickers_with_pnl = [
                (tk, bt.get("unrealized_pnl", 0), bt.get("quantity_usd", 0))
                for tk, bt in position_stats["by_ticker"].items()
                if bt.get("unrealized_pnl") is not None
            ]
            if tickers_with_pnl:
                top = max(tickers_with_pnl, key=lambda x: x[1])
                worst = min(tickers_with_pnl, key=lambda x: x[1])
                if top[2] > 0:
                    position_stats["top_performer"] = {"ticker": top[0], "pnl": round(top[1], 2)}
                if worst[2] > 0 and worst[0] != top[0]:
                    position_stats["worst_performer"] = {"ticker": worst[0], "pnl": round(worst[1], 2)}
        except Exception as e:
            print(f"[api_trade_status] position_stats failed: {e}")

        return jsonify({
            "ok": True,
            "risk": risk,
            "limits": limits,
            "last_advisor":  last_advisor,
            "last_review":   last_review,
            "last_reflect":  last_reflect,
            "position_stats": position_stats,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/phase_stats")
def api_trade_phase_stats():
    """每个 scheduler role 的 last_run_at / status / fail_count / error_msg / 触发 alert。

    Reads from system_state table. 5 AI roles plus the premium snapshot job.
    """
    try:
        db = get_db()
        rows = db.execute(
            "SELECT key, value, updated_at FROM system_state WHERE key LIKE 'last_run_%'"
        ).fetchall()

        # 按 role 聚合
        roles_meta = {
            "premium_snapshot": {"label": "资产溢价快照", "emoji": "📈", "schedule": "每天 03:30"},
            "global_narrative": {"label": "\u5168\u5c40\u53d9\u4e8b", "emoji": "\ud83c\udf0d", "schedule": "\u6bcf 6h"},
            "review":           {"label": "\u6301\u4ed3 Review", "emoji": "\ud83d\udcca", "schedule": "\u6bcf 6h"},
            "period_insights":  {"label": "4 \u5468\u671f\u6d1e\u5bdf", "emoji": "\ud83d\udcc5", "schedule": "\u6bcf\u5929 04:00"},
            "trade_daily":      {"label": "AI \u81ea\u4e3b\u4ea4\u6613", "emoji": "\ud83e\udd16", "schedule": "\u6bcf\u5929 04:01"},
            "trade_reflector":  {"label": "AI \u81ea\u6211\u53cd\u601d", "emoji": "\ud83e\ude9e", "schedule": "\u6bcf\u5929 23:00"},
        }

        # 把 rows 转成 dict[role][suffix]
        by_role = {r: {} for r in roles_meta}
        for k, v, ts in rows:
            for role in roles_meta:
                if k == f"last_run_{role}_at":
                    by_role[role]["at"] = {"value": int(v), "updated_at": int(ts)}
                elif k == f"last_run_{role}_status":
                    by_role[role]["status"] = {"value": v, "updated_at": int(ts)}
                elif k == f"last_run_{role}_fail_count":
                    by_role[role]["fail_count"] = {"value": int(v), "updated_at": int(ts)}
                elif k == f"last_run_{role}_error_msg":
                    by_role[role]["error_msg"] = {"value": v, "updated_at": int(ts)}
                elif k == f"last_run_{role}_duration_ms":
                    by_role[role]["duration_ms"] = {"value": int(v), "updated_at": int(ts)}
                elif k == "last_run_alert":
                    pass  # \u5168\u5c40 alert\uff0c\u5355\u72ec\u5904\u7406

        alert = db.execute(
            "SELECT value, updated_at FROM system_state WHERE key='last_run_alert'"
        ).fetchone()

        roles_out = {}
        now_ts = int(time.time())
        for role, meta in roles_meta.items():
            at = by_role[role].get("at", {})
            at_val = at.get("value")
            roles_out[role] = {
                "label": meta["label"],
                "emoji": meta["emoji"],
                "schedule": meta["schedule"],
                "last_run_at": at_val,
                "last_run_ago": (now_ts - at_val) if at_val else None,
                "status": by_role[role].get("status", {}).get("value", "never_run"),
                "fail_count": by_role[role].get("fail_count", {}).get("value", 0),
                "error_msg": by_role[role].get("error_msg", {}).get("value"),
                "duration_ms": by_role[role].get("duration_ms", {}).get("value"),
            }

        if alert:
            alert_out = {"active": alert[0] == "1", "since": int(alert[1])}
        else:
            alert_out = {"active": False, "since": None}

        return jsonify({"ok": True, "roles": roles_out, "alert": alert_out})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/decisions")
def api_trade_decisions():
    """最近 N 条 AI 决策（recommendation + holding_advice）。"""
    try:
        limit = int(request.args.get("limit", 50))
        limit = max(1, min(limit, 200))
        decision_date = request.args.get("date")  # 可选过滤

        db = get_db()
        if decision_date:
            rows = db.execute(
                """SELECT id, decision_date, decision_type, ticker, tv_ticker, direction,
                          action, confidence, horizon, reasoning, supporting_themes,
                          supporting_news_ids, risks, status, executed_position_id,
                          execution_error, references_decision_ids, references_summary_ids,
                          references_strategy_id, universe_size, candidate_tickers, created_at
                   FROM trade_decisions
                   WHERE decision_date = ?
                   ORDER BY created_at DESC, id DESC""",
                (decision_date,),
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT id, decision_date, decision_type, ticker, tv_ticker, direction,
                          action, confidence, horizon, reasoning, supporting_themes,
                          supporting_news_ids, risks, status, executed_position_id,
                          execution_error, references_decision_ids, references_summary_ids,
                          references_strategy_id, universe_size, candidate_tickers, created_at
                   FROM trade_decisions
                   ORDER BY created_at DESC, id DESC
                   LIMIT ?""",
                (limit,),
            ).fetchall()

        execution_date = _trade_today()

        # 找出本轮日期内每个 ticker 最新的一条开仓决策。Executor 使用同一
        # 条件，页面不能把旧 pending 行误显示成当前执行待办。
        latest_recommendations = db.execute(
            """SELECT id, decision_date, ticker, status, created_at
               FROM trade_decisions
               WHERE decision_type='recommendation'
                 AND action='open'
                 AND direction IN ('long', 'short')"""
        ).fetchall()
        latest_by_date_ticker = {}
        for candidate in latest_recommendations:
            key = (candidate["decision_date"], candidate["ticker"])
            previous = latest_by_date_ticker.get(key)
            if previous is None or (candidate["created_at"], candidate["id"]) > (previous["created_at"], previous["id"]):
                latest_by_date_ticker[key] = candidate

        # holding_advice 通过 references_decision_ids 指向产生该仓位的原始决策。
        # 把当前/历史仓位状态带给 UI，避免把历史 hold 建议误认为执行队列。
        position_rows = db.execute(
            """SELECT id, decision_id, ticker, current_status, exit_date
               FROM trade_positions
               WHERE decision_id IS NOT NULL
               ORDER BY id DESC"""
        ).fetchall()
        positions_by_decision = {}
        for position in position_rows:
            positions_by_decision.setdefault(position[1], []).append(position)

        result = []
        for r in rows:
            d = dict(r)
            # Parse JSON
            for jk in ("supporting_themes", "supporting_news_ids", "risks",
                       "references_decision_ids", "references_summary_ids", "candidate_tickers"):
                if d.get(jk):
                    try:
                        d[jk] = json.loads(d[jk])
                    except Exception:
                        d[jk] = []
                else:
                    d[jk] = []

            d["execution_eligible"] = (
                d.get("decision_type") == "recommendation"
                and d.get("action") == "open"
            )
            d["execution_current"] = False
            d["execution_state"] = d.get("status") or "unknown"
            if d["execution_eligible"] and d.get("status") == "pending":
                latest = latest_by_date_ticker.get((execution_date, d.get("ticker")))
                d["execution_current"] = bool(
                    d.get("decision_date") == execution_date
                    and latest is not None
                    and int(latest["id"]) == int(d["id"])
                )
                d["execution_state"] = "ready" if d["execution_current"] else "stale"
            d["linked_position"] = None
            if d.get("decision_type") == "holding_advice":
                linked = []
                for origin_id in d.get("references_decision_ids", []):
                    try:
                        linked.extend(positions_by_decision.get(int(origin_id), []))
                    except (TypeError, ValueError):
                        continue
                if linked:
                    position = next(
                        (p for p in linked if p[3] == "open"),
                        linked[0],
                    )
                    d["linked_position"] = {
                        "id": position[0],
                        "ticker": position[2],
                        "status": position[3],
                        "exit_date": position[4],
                    }
            result.append(d)

        # Keep decision history and current exposure as separate concepts.
        # A holding_advice row is an observation attached to a position; it
        # never means that a position is currently open or executable.
        current_open_positions = sum(1 for p in position_rows if p[3] == "open")
        active_holding_advice = sum(
            1 for d in result
            if d.get("decision_type") == "holding_advice"
            and (d.get("linked_position") or {}).get("status") == "open"
        )
        historical_holding_advice = sum(
            1 for d in result
            if d.get("decision_type") == "holding_advice"
            and (d.get("linked_position") or {}).get("status") == "closed"
        )
        summary = {
            "total": len(result),
            "pending_executable": sum(1 for d in result if d.get("execution_current")),
            "stale_pending": sum(
                1 for d in result
                if d.get("execution_eligible")
                and d.get("status") == "pending"
                and not d.get("execution_current")
            ),
            "executed": sum(1 for d in result if d.get("execution_eligible") and d.get("status") == "executed"),
            "current_open_positions": current_open_positions,
            "active_holding_advice": active_holding_advice,
            "historical_holding_advice": historical_holding_advice,
        }
        return jsonify({
            "ok": True,
            "count": len(result),
            "decisions": result,
            "summary": summary,
            "execution": {
                "date": execution_date,
                "policy": "只执行当日每个 ticker 最新的 recommendation/open/pending",
            },
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/positions")
def api_trade_positions():
    """所有持仓（open + closed，按创建时间倒序）。

    当前模拟仓位必须能回溯到实际执行的 recommendation/open 决策；历史
    或手工记录仍保留，但明确标注为非当前决策输入。
    """
    try:
        status_filter = request.args.get("status")  # 'open' / 'closed' / None=全部
        limit = int(request.args.get("limit", 100))
        limit = max(1, min(limit, 500))

        db = get_db()
        if status_filter in ("open", "closed"):
            rows = db.execute(
                """SELECT trade_positions.id AS id, trade_positions.decision_id AS decision_id,
                          trade_positions.ticker AS ticker, trade_positions.tv_ticker AS tv_ticker,
                          trade_positions.direction AS direction, trade_positions.entry_price AS entry_price,
                          trade_positions.entry_date AS entry_date, trade_positions.quantity_usd AS quantity_usd,
                          trade_positions.current_status AS current_status, trade_positions.exit_price AS exit_price,
                          trade_positions.exit_date AS exit_date, trade_positions.exit_reason AS exit_reason,
                          trade_positions.realized_pnl AS realized_pnl,
                          trade_positions.realized_pnl_pct AS realized_pnl_pct,
                          trade_positions.created_at AS created_at, trade_positions.closed_at AS closed_at,
                          d.decision_date AS source_decision_date,
                          d.decision_type AS source_decision_type,
                          d.action AS source_decision_action,
                          d.status AS source_decision_status,
                          d.executed_position_id AS source_executed_position_id
                   FROM trade_positions
                   LEFT JOIN trade_decisions d ON d.id = trade_positions.decision_id
                   WHERE trade_positions.current_status = ?
                   ORDER BY trade_positions.created_at DESC LIMIT ?""",
                (status_filter, limit),
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT trade_positions.id AS id, trade_positions.decision_id AS decision_id,
                          trade_positions.ticker AS ticker, trade_positions.tv_ticker AS tv_ticker,
                          trade_positions.direction AS direction, trade_positions.entry_price AS entry_price,
                          trade_positions.entry_date AS entry_date, trade_positions.quantity_usd AS quantity_usd,
                          trade_positions.current_status AS current_status, trade_positions.exit_price AS exit_price,
                          trade_positions.exit_date AS exit_date, trade_positions.exit_reason AS exit_reason,
                          trade_positions.realized_pnl AS realized_pnl,
                          trade_positions.realized_pnl_pct AS realized_pnl_pct,
                          trade_positions.created_at AS created_at, trade_positions.closed_at AS closed_at,
                          d.decision_date AS source_decision_date,
                          d.decision_type AS source_decision_type,
                          d.action AS source_decision_action,
                          d.status AS source_decision_status,
                          d.executed_position_id AS source_executed_position_id
                   FROM trade_positions
                   LEFT JOIN trade_decisions d ON d.id = trade_positions.decision_id
                   ORDER BY trade_positions.created_at DESC LIMIT ?""",
                (limit,),
            ).fetchall()

        result = [dict(r) for r in rows]
        for position in result:
            linked_execution = (
                position.get("source_decision_type") == "recommendation"
                and position.get("source_decision_action") == "open"
                and position.get("source_decision_status") == "executed"
                and position.get("source_executed_position_id") in (None, position.get("id"))
            )
            position["simulation_source"] = "decision_execution" if linked_execution else "historical_or_manual"
            position["simulation_source_valid"] = linked_execution

        # v1.2.1+: 给 open 持仓补 current_price + unrealized P&L（前端 UI 关键缺失）
        open_rows = [p for p in result if p.get("current_status") == "open"]
        if open_rows:
            try:
                from core.price_client import get_close
                from datetime import datetime
                today = today_shanghai()
                for p in open_rows:
                    try:
                        cur = get_close(p["ticker"], today)
                    except Exception:
                        cur = None
                    p["current_price"] = cur
                    ep = float(p.get("entry_price") or 0)
                    qty = float(p.get("quantity_usd") or 0)
                    if cur is not None and cur > 0 and ep > 0:
                        if p["direction"] == "long":
                            pnl = (cur - ep) * (qty / ep)
                            pnl_pct = (cur - ep) / ep * 100
                        else:  # short
                            pnl = (ep - cur) * (qty / ep)
                            pnl_pct = (ep - cur) / ep * 100
                        p["unrealized_pnl"] = round(pnl, 2)
                        p["unrealized_pnl_pct"] = round(pnl_pct, 2)
                    else:
                        p["unrealized_pnl"] = None
                        p["unrealized_pnl_pct"] = None
                    # days_held
                    try:
                        d1 = datetime.strptime(p["entry_date"], "%Y-%m-%d")
                        d2 = datetime.strptime(today, "%Y-%m-%d")
                        p["days_held"] = (d2 - d1).days
                    except Exception:
                        p["days_held"] = None
            except Exception as e:
                print(f"[api_trade_positions] price enrichment failed: {e}")

        # 汇总 stats（前端 dashboard 也用得上）
        open_count = sum(1 for p in result if p.get("current_status") == "open")
        total_exposure_usd = sum(float(p.get("quantity_usd") or 0) for p in result if p.get("current_status") == "open")
        unrealized_total = sum(
            float(p.get("unrealized_pnl") or 0)
            for p in result
            if p.get("current_status") == "open" and p.get("unrealized_pnl") is not None
        )
        stats = {
            "open_count": open_count,
            "total_exposure_usd": round(total_exposure_usd, 2),
            "unrealized_pnl": round(unrealized_total, 2),
        }

        return jsonify({"ok": True, "count": len(result), "positions": result, "stats": stats})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/positions/close", methods=["POST"])
def api_trade_positions_close():
    """手动平仓（用户紧急干预）。复用 trade_closer 写库逻辑。"""
    try:
        data = request.get_json(silent=True) or {}
        position_id = data.get("position_id")
        reason = (data.get("reason") or "manual_user_close")[:100]
        if not position_id:
            return jsonify({"error": "position_id 必填"}), 400

        import asyncio
        from core.price_client import get_close

        db = get_db()
        row = db.execute(
            """SELECT id, decision_id, ticker, direction, entry_price, entry_date, quantity_usd
               FROM trade_positions WHERE id = ? AND current_status = 'open'""",
            (position_id,),
        ).fetchone()
        if not row:
            return jsonify({"error": f"position {position_id} 不存在或已平仓"}), 404

        pos = dict(row)
        current_price = get_close(pos["ticker"])
        if current_price is None or current_price <= 0:
            return jsonify({"error": f"yfinance 无法取 {pos['ticker']} 当前价"}), 503

        # 复刻 _close_position 逻辑
        from datetime import datetime
        direction = pos["direction"]
        entry_price = float(pos["entry_price"])
        qty = float(pos["quantity_usd"])
        if direction == "long":
            pnl = (current_price - entry_price) * (qty / entry_price)
        else:
            pnl = (entry_price - current_price) * (qty / entry_price)
        if entry_price > 0:
            pnl_pct = ((current_price - entry_price) / entry_price * 100) if direction == "long" else ((entry_price - current_price) / entry_price * 100)
        else:
            pnl_pct = 0.0

        entry_date = pos["entry_date"]
        try:
            d1 = datetime.strptime(entry_date, "%Y-%m-%d")
            d2 = datetime.strptime(today_shanghai(), "%Y-%m-%d")
            held_days = (d2 - d1).days
        except Exception:
            held_days = 0
        exit_date = today_shanghai()

        try:
            db.execute(
                """INSERT OR REPLACE INTO trade_history
                   (position_id, ticker, direction, entry_price, exit_price,
                    entry_date, exit_date, quantity_usd, realized_pnl, realized_pnl_pct,
                    held_days, generated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (position_id, pos["ticker"], direction, entry_price, current_price,
                 entry_date, exit_date, qty, pnl, pnl_pct, held_days, int(time.time())),
            )
            db.execute(
                """UPDATE trade_positions
                   SET current_status='closed', exit_price=?, exit_date=?, exit_reason=?,
                       realized_pnl=?, realized_pnl_pct=?, closed_at=?
                   WHERE id=?""",
                (current_price, exit_date, reason, pnl, pnl_pct, int(time.time()), position_id),
            )
            db.commit()
        except Exception as e:
            return jsonify({"error": f"DB 写入失败: {e}"}), 500

        # 异步触发 summarizer（不阻塞响应；Flask 是同步框架，用 asyncio.run 起新 loop）
        try:
            from pipeline.trade_summarizer import summarize_position
            try:
                asyncio.run(summarize_position(position_id))
            except Exception as e:
                # summarizer 失败不影响手动平仓结果
                print(f"[trade/positions/close] summarizer failed for position {position_id}: {e}")
        except Exception as e:
            print(f"[trade/positions/close] summarize trigger error: {e}")

        return jsonify({
            "ok": True,
            "position_id": position_id,
            "exit_price": current_price,
            "realized_pnl": round(pnl, 2),
            "realized_pnl_pct": round(pnl_pct, 2),
            "reason": reason,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/history")
def api_trade_history():
    """已平仓历史（含 AI 总结字段）。"""
    try:
        limit = int(request.args.get("limit", 50))
        limit = max(1, min(limit, 200))
        ticker = request.args.get("ticker")

        db = get_db()
        if ticker:
            rows = db.execute(
                """SELECT position_id, ticker, direction, entry_price, exit_price,
                          entry_date, exit_date, quantity_usd, realized_pnl, realized_pnl_pct,
                          held_days, summary, what_worked, what_didnt, logic_accuracy,
                          key_turning_point, tags, related_news_ids, reflection_id,
                          generated_at, summary_generated_at
                   FROM trade_history
                   WHERE ticker = ?
                   ORDER BY exit_date DESC LIMIT ?""",
                (ticker, limit),
            ).fetchall()
        else:
            rows = db.execute(
                """SELECT position_id, ticker, direction, entry_price, exit_price,
                          entry_date, exit_date, quantity_usd, realized_pnl, realized_pnl_pct,
                          held_days, summary, what_worked, what_didnt, logic_accuracy,
                          key_turning_point, tags, related_news_ids, reflection_id,
                          generated_at, summary_generated_at
                   FROM trade_history
                   ORDER BY exit_date DESC LIMIT ?""",
                (limit,),
            ).fetchall()

        result = []
        for r in rows:
            d = dict(r)
            for jk in ("what_worked", "what_didnt", "tags", "related_news_ids"):
                if d.get(jk):
                    try:
                        d[jk] = json.loads(d[jk])
                    except Exception:
                        d[jk] = []
                else:
                    d[jk] = []
            result.append(d)
        return jsonify({"ok": True, "count": len(result), "history": result})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/reflections")
def api_trade_reflections():
    """AI 自我反思历史 (strategy_adjustments)。"""
    try:
        limit = int(request.args.get("limit", 20))
        limit = max(1, min(limit, 100))

        db = get_db()
        rows = db.execute(
            """SELECT id, adjustment_date, total_trades, win_rate, avg_pnl, avg_pnl_pct,
                      best_tag, worst_tag, adjustments, confidence_in_patterns, reasoning,
                      applied_count, created_at
               FROM strategy_adjustments
               ORDER BY adjustment_date DESC LIMIT ?""",
            (limit,),
        ).fetchall()

        result = []
        for r in rows:
            d = dict(r)
            for jk in ("adjustments", "confidence_in_patterns"):
                if d.get(jk):
                    try:
                        d[jk] = json.loads(d[jk])
                    except Exception:
                        d[jk] = {} if jk == "confidence_in_patterns" else []
                else:
                    d[jk] = {} if jk == "confidence_in_patterns" else []
            result.append(d)
        return jsonify({"ok": True, "count": len(result), "reflections": result})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/by_ticker")
def api_trade_by_ticker():
    """按 ticker 聚合 trade_history: 每个 ticker 的总交易数、胜率、总 P&L、平均 P&L、平均持仓天数。

    Returns: {ok: True, items: [{ticker, direction, total, wins, losses, win_rate,
                                total_pnl, avg_pnl, avg_pnl_pct, avg_held_days}]}
    """
    try:
        db = get_db()
        rows = db.execute(
            """SELECT ticker, direction,
                      COUNT(*) AS total,
                      SUM(CASE WHEN realized_pnl > 0 THEN 1 ELSE 0 END) AS wins,
                      SUM(CASE WHEN realized_pnl <= 0 THEN 1 ELSE 0 END) AS losses,
                      ROUND(SUM(realized_pnl), 2) AS total_pnl,
                      ROUND(AVG(realized_pnl), 2) AS avg_pnl,
                      ROUND(AVG(realized_pnl_pct), 2) AS avg_pnl_pct,
                      ROUND(AVG(held_days), 1) AS avg_held_days
               FROM trade_history
               GROUP BY ticker, direction
               ORDER BY total_pnl DESC"""
        ).fetchall()
        return jsonify({
            "ok": True,
            "items": [dict(r) for r in rows],
            "count": len(rows),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/by_horizon")
def api_trade_by_horizon():
    """按持仓周期 (horizon) 聚合: daily/3day/weekly/monthly 的表现对比。

    Returns: {ok: True, items: [{horizon, total, wins, losses, win_rate,
                                total_pnl, avg_pnl, avg_pnl_pct, avg_held_days}]}
    """
    try:
        db = get_db()
        rows = db.execute(
            """SELECT COALESCE(d.horizon, 'unknown') AS horizon,
                      COUNT(*) AS total,
                      SUM(CASE WHEN h.realized_pnl > 0 THEN 1 ELSE 0 END) AS wins,
                      SUM(CASE WHEN h.realized_pnl <= 0 THEN 1 ELSE 0 END) AS losses,
                      ROUND(AVG(h.realized_pnl), 2) AS avg_pnl,
                      ROUND(AVG(h.realized_pnl_pct), 2) AS avg_pnl_pct,
                      ROUND(SUM(h.realized_pnl), 2) AS total_pnl,
                      ROUND(AVG(h.held_days), 1) AS avg_held_days
               FROM trade_history h
               LEFT JOIN trade_positions p ON p.id = h.position_id
               LEFT JOIN trade_decisions d ON d.id = p.decision_id
               GROUP BY horizon
               ORDER BY total_pnl DESC"""
        ).fetchall()
        return jsonify({
            "ok": True,
            "items": [dict(r) for r in rows],
            "count": len(rows),
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ── 资产溢价 API (v1.2.3+ Phase 2) ────────────────────────────

def _effective_premium(row: dict) -> Optional[float]:
    """COALESCE 兜底链：ma_500 → ma_400 → ma_365 → ma_300 → ma_200。

    优先用最久基线（ma_500），如果 NULL 则回退到短期基线（ma_200）。
    让 UI 在长 horizon 拿不到数据时仍能展示。

    v1.2.4+: 5-horizon snapshot 中，长周期字段在数据源不可用或限速时
    可能为 NULL。COALESCE 兜底保证端点仍能返回较短周期的有效值。
    """
    for k in ("premium_pct_ma500", "premium_pct_ma400", "premium_pct_ma365", "premium_pct_ma300", "premium_pct_ma200"):
        v = row.get(k)
        if v is not None:
            return float(v)
    return None


def _premium_category_stats(bucket: dict) -> dict:
    """生成类别的稳健统计：中位数、方向广度和 500D 完整率。"""
    values = bucket.get("values", [])
    count = bucket.get("count", 0)
    valid_count = len(values)
    return {
        "count": count,
        "valid_count": valid_count,
        "overvalued": bucket.get("overvalued", 0),
        "undervalued": bucket.get("undervalued", 0),
        "neutral": bucket.get("neutral", 0),
        "avg_premium_pct": round(sum(values) / valid_count if valid_count else 0, 2),
        "median_premium_pct": round(float(median(values)) if values else 0, 2),
        "overvalued_pct": round(bucket.get("overvalued", 0) / valid_count * 100 if valid_count else 0, 2),
        "undervalued_pct": round(bucket.get("undervalued", 0) / valid_count * 100 if valid_count else 0, 2),
        "complete_500d_pct": round(bucket.get("complete_500d", 0) / count * 100 if count else 0, 2),
    }


def _premium_asset_metadata() -> dict[str, dict]:
    """加载一次资产注册表，给新资产提供中文名和核心标记。"""
    try:
        from core.universe import get_cached_asset_registry, get_static_asset_registry
        # 优先使用回填时已经写入的动态缓存，保证页面的 500 个注册标的与本次快照一致；
        # 没有缓存时才退回静态注册表，展示层不会因 CoinGecko 请求被阻塞。
        assets = get_cached_asset_registry() or get_static_asset_registry()
        return {asset["ticker"]: asset for asset in assets}
    except Exception:
        return {}


def _filter_snapshot_rows_to_registry(rows, asset_meta: dict[str, dict]):
    """Remove stale-universe rows when the snapshot overlaps the registry.

    Test/legacy databases may contain only historical tickers with no overlap;
    keeping those rows preserves the time-series API. A real current snapshot
    always contains registry members, so once overlap exists all non-registry
    rows are stale and must not inflate current totals.
    """
    registry_tickers = set(asset_meta)
    if not registry_tickers or not any(r["ticker"] in registry_tickers for r in rows):
        return rows
    return [r for r in rows if r["ticker"] in registry_tickers]


def _premium_country_filter() -> str | None:
    """Return a normalized country filter; empty/all means no filter."""
    value = (request.args.get("country") or "").strip()
    return None if not value or value.lower() in {"all", "*"} else value


def _premium_asset_country(asset_meta: dict[str, dict], ticker: str, category: str | None = None) -> str:
    """Read registry country metadata with a stable fallback for old rows."""
    meta = asset_meta.get(ticker, {})
    if meta.get("country"):
        return meta["country"]
    from core.asset_countries import get_asset_country
    return get_asset_country(ticker, category or meta.get("category"))


@app.route("/api/premium/countries")
def api_premium_countries():
    """Return country groups from the active registry plus live coverage.

    The selector describes the monitored universe, not only the subset whose
    latest quote happened to be available.  ``available_count`` keeps the
    data-quality distinction visible to the UI.
    """
    try:
        db = get_db()
        row = db.execute("SELECT MAX(snapshot_at) FROM asset_premium").fetchone()
        latest_ts = row[0] if row and row[0] else None
        asset_meta = _premium_asset_metadata()
        registry_rows = list(asset_meta.items())
        available_by_ticker: dict[str, str] = {}
        if latest_ts:
            rows = db.execute(
                "SELECT ticker, category FROM asset_premium WHERE snapshot_at = ?",
                (latest_ts,),
            ).fetchall()
            rows = _filter_snapshot_rows_to_registry(rows, asset_meta)
            for r in rows:
                available_by_ticker[r["ticker"]] = _premium_asset_country(
                    asset_meta, r["ticker"], r["category"]
                )

        groups: dict[str, dict[str, int]] = {}
        for ticker, meta in registry_rows:
            country = _premium_asset_country(asset_meta, ticker, meta.get("category"))
            group = groups.setdefault(country, {"count": 0, "available_count": 0})
            group["count"] += 1
            if ticker in available_by_ticker:
                group["available_count"] += 1
        items = [
            {"country": country, "count": group["count"], "available_count": group["available_count"]}
            for country, group in groups.items()
        ]
        items.sort(key=lambda item: (-item["count"], item["country"]))
        return jsonify({
            "ok": True,
            "snapshot_at": latest_ts,
            "total_monitored": len(registry_rows),
            "total_available": len(available_by_ticker),
            "items": items,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/premium/summary")
def api_premium_summary():
    """全市场统计（基于最新 snapshot_at）：
    低估/高估/中性个数 + 平均溢价率 + Top 偏离榜。
    """
    try:
        db = get_db()
        # 找最新 snapshot_at
        row = db.execute("SELECT MAX(snapshot_at) FROM asset_premium").fetchone()
        latest_ts = row[0] if row and row[0] else None
        if not latest_ts:
            return jsonify({"ok": True, "empty": True, "summary": None})

        rows = db.execute(
            """SELECT ticker, category, current_price, ma_200, ma_300, ma_400, ma_500,
                      premium_pct_ma200, premium_pct_ma300, premium_pct_ma365,
                      premium_pct_ma400, premium_pct_ma500
               FROM asset_premium WHERE snapshot_at = ?""",
            (latest_ts,),
        ).fetchall()
        asset_meta = _premium_asset_metadata()
        country_filter = _premium_country_filter()
        registered_count = sum(
            1 for meta in asset_meta.values()
            if not country_filter or meta.get("country") == country_filter
        )
        # A replacement universe intentionally keeps old snapshot rows for
        # auditability. Current summary cards must count only the active
        # registry; stale rows can exist even when the snapshot is sparse.
        rows = _filter_snapshot_rows_to_registry(rows, asset_meta)
        if country_filter:
            rows = [
                r for r in rows
                if _premium_asset_country(asset_meta, r["ticker"], r["category"]) == country_filter
            ]

        # 统计（用 COALESCE 兜底链 ma_500 → ma_200，最稳）
        overvalued = []  # 高估: effective_premium > 0
        undervalued = []  # 低估: < 0
        neutral = []
        total_premium = 0.0
        cnt_with_premium = 0
        by_cat = {}
        for r in rows:
            r = dict(r)
            r["effective_premium_pct"] = _effective_premium(r)
            cat = r["category"]
            by_cat.setdefault(cat, {"overvalued": 0, "undervalued": 0, "neutral": 0, "values": [], "complete_500d": 0, "count": 0})
            by_cat[cat]["count"] += 1
            if r.get("ma_500") is not None:
                by_cat[cat]["complete_500d"] += 1

            p = r["effective_premium_pct"]
            if p is None:
                neutral.append(r)
                by_cat[cat]["neutral"] += 1
            elif p > 0:
                overvalued.append(r)
                by_cat[cat]["overvalued"] += 1
                total_premium += p
                cnt_with_premium += 1
                by_cat[cat]["values"].append(p)
            else:
                undervalued.append(r)
                by_cat[cat]["undervalued"] += 1
                total_premium += p
                cnt_with_premium += 1
                by_cat[cat]["values"].append(p)

        # Top 5 高估 / Top 5 低估（按 effective_premium 排序）
        overvalued_sorted = sorted(overvalued, key=lambda x: x.get("effective_premium_pct") or 0, reverse=True)[:5]
        undervalued_sorted = sorted(undervalued, key=lambda x: x.get("effective_premium_pct") or 0)[:5]

        avg_premium = total_premium / cnt_with_premium if cnt_with_premium else 0

        return jsonify({
            "ok": True,
            "snapshot_at": latest_ts,
            "snapshot_at_iso": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(latest_ts)),
            "totals": {
                "all": len(rows),
                "registered": registered_count,
                "overvalued": len(overvalued),
                "undervalued": len(undervalued),
                "neutral": len(neutral),
                "avg_premium_pct": round(avg_premium, 2),
            },
            "by_category": {cat: _premium_category_stats(v) for cat, v in by_cat.items()},
            "top_overvalued": [{"ticker": r["ticker"], "name_zh": asset_meta.get(r["ticker"], {}).get("name_zh") or get_ticker_name_zh(r["ticker"]), "category": r["category"],
                                "premium_pct": round(r.get("effective_premium_pct") or 0, 2)} for r in overvalued_sorted],
            "top_undervalued": [{"ticker": r["ticker"], "name_zh": asset_meta.get(r["ticker"], {}).get("name_zh") or get_ticker_name_zh(r["ticker"]), "category": r["category"],
                                  "premium_pct": round(r.get("effective_premium_pct") or 0, 2)} for r in undervalued_sorted],
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/premium/by_category_heatmap")
def api_premium_by_category_heatmap():
    """v1.2.3+: 类别热度图。

    返回每个类别的: total, overvalued, undervalued, neutral, avg_premium_pct
    （直接用 /api/premium/summary 的 by_category 即可，但额外加上 universe 类别——0 ticker 的也显示）
    """
    try:
        from core.universe import get_categories
        # 先用 summary 算已有数据
        db = get_db()
        row = db.execute("SELECT MAX(snapshot_at) FROM asset_premium").fetchone()
        latest_ts = row[0] if row and row[0] else None
        by_cat = {}
        all_bucket = {"count": 0, "overvalued": 0, "undervalued": 0, "neutral": 0, "values": [], "complete_500d": 0}
        core_bucket = {"count": 0, "overvalued": 0, "undervalued": 0, "neutral": 0, "values": [], "complete_500d": 0}
        asset_meta = _premium_asset_metadata()
        country_filter = _premium_country_filter()
        if latest_ts:
            rows = db.execute(
                """SELECT ticker, category, ma_500,
                          premium_pct_ma200, premium_pct_ma300, premium_pct_ma365,
                          premium_pct_ma400, premium_pct_ma500
                   FROM asset_premium
                   WHERE snapshot_at = ?""",
                (latest_ts,),
            ).fetchall()
            rows = _filter_snapshot_rows_to_registry(rows, asset_meta)
            for r in rows:
                if country_filter and _premium_asset_country(asset_meta, r["ticker"], r["category"]) != country_filter:
                    continue
                cat = r["category"]
                bucket = by_cat.setdefault(cat, {"count": 0, "overvalued": 0, "undervalued": 0, "neutral": 0, "values": [], "complete_500d": 0})
                bucket["count"] += 1
                all_bucket["count"] += 1
                is_core = bool(asset_meta.get(r["ticker"], {}).get("is_core", False))
                if is_core:
                    core_bucket["count"] += 1
                if r["ma_500"] is not None:
                    bucket["complete_500d"] += 1
                    all_bucket["complete_500d"] += 1
                    if is_core:
                        core_bucket["complete_500d"] += 1
                p = _effective_premium(dict(r))
                if p is None:
                    bucket["neutral"] += 1
                    all_bucket["neutral"] += 1
                    if is_core:
                        core_bucket["neutral"] += 1
                elif p > 0:
                    bucket["overvalued"] += 1
                    bucket["values"].append(p)
                    all_bucket["overvalued"] += 1
                    all_bucket["values"].append(p)
                    if is_core:
                        core_bucket["overvalued"] += 1
                        core_bucket["values"].append(p)
                else:
                    bucket["undervalued"] += 1
                    bucket["values"].append(p)
                    all_bucket["undervalued"] += 1
                    all_bucket["values"].append(p)
                    if is_core:
                        core_bucket["undervalued"] += 1
                        core_bucket["values"].append(p)

        # 合并 universe 中所有类别（即使没数据也显示）。类别总数以注册表为准，
        # valid_count 仍然只统计本次确实拿到行情的标的，避免把“未覆盖”误报成有效数据。
        all_cats = get_categories()
        configured_by_cat = {}
        for meta in asset_meta.values():
            cat = meta.get("category")
            if cat and (not country_filter or meta.get("country") == country_filter):
                configured_by_cat[cat] = configured_by_cat.get(cat, 0) + 1
        if country_filter:
            # 国家筛选与 summary 使用同一快照口径；注册表中没有当前行情的资产不计入卡片 total。
            configured_by_cat = {cat: bucket.get("count", 0) for cat, bucket in by_cat.items()}
        def make_card(category, configured_count, bucket):
            bucket = dict(bucket)
            bucket["count"] = configured_count
            data = _premium_category_stats(bucket)
            return {
                "category": category,
                "total": data["count"],
                "count": data["count"],
                "valid_count": data["valid_count"],
                "overvalued": data["overvalued"],
                "undervalued": data["undervalued"],
                "neutral": data["neutral"],
                "avg_premium_pct": data["avg_premium_pct"],
                "median_premium_pct": data["median_premium_pct"],
                "overvalued_pct": data["overvalued_pct"],
                "undervalued_pct": data["undervalued_pct"],
                "complete_500d_pct": data["complete_500d_pct"],
            }

        configured_total = sum(1 for meta in asset_meta.values() if not country_filter or meta.get("country") == country_filter)
        configured_core = sum(1 for meta in asset_meta.values() if meta.get("is_core") and (not country_filter or meta.get("country") == country_filter))
        if country_filter:
            configured_total = all_bucket["count"]
            configured_core = core_bucket["count"]
        result = [
            make_card("all_assets", configured_total, all_bucket),
            make_card("core_assets", configured_core, core_bucket),
        ]
        for cat in all_cats:
            bucket = by_cat.get(cat, {"count": 0, "values": []})
            result.append(make_card(cat, configured_by_cat.get(cat, bucket.get("count", 0)), bucket))
        return jsonify({
            "ok": True,
            "snapshot_at": latest_ts,
            "count": len(result),
            "items": result,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/premium/by_category")
def api_premium_by_category():
    """某个类别或全部资产的最新 snapshot；limit=all 不截断（安全上限 550）。"""
    try:
        category = request.args.get("category", "crypto")
        raw_limit = request.args.get("limit", "all")
        limit = None if raw_limit.lower() in ("all", "0") else max(1, min(int(raw_limit), 550))
        category_lower = category.lower()
        core_only = request.args.get("core", "").lower() in ("1", "true", "yes") or category_lower == "core_assets"
        category_all = category_lower in ("all", "*", "core_assets")

        db = get_db()
        # 找最新 snapshot_at
        row = db.execute("SELECT MAX(snapshot_at) FROM asset_premium").fetchone()
        latest_ts = row[0] if row and row[0] else None
        asset_meta = _premium_asset_metadata()
        registry = list(asset_meta.values())
        country_filter = _premium_country_filter()
        if not latest_ts and not category_all:
            return jsonify({"ok": True, "category": category, "items": [], "count": 0})

        query = """SELECT ticker, category, current_price, ma_200, ma_300, ma_365, ma_400, ma_500,
                          premium_pct_ma200, premium_pct_ma300, premium_pct_ma365,
                          premium_pct_ma400, premium_pct_ma500, data_points
                   FROM asset_premium
                   WHERE snapshot_at = ?"""
        params: list = [latest_ts]
        if not category_all:
            query += " AND category = ?"
            params.append(category)
        query += " ORDER BY ABS(COALESCE(premium_pct_ma500, premium_pct_ma400, premium_pct_ma365, premium_pct_ma300, premium_pct_ma200)) DESC NULLS LAST"
        # For the complete registry view, filter historical rows against the
        # current registry before applying the UI limit. Old-universe rows can
        # otherwise consume the SQL LIMIT and make low-premium current assets
        # appear unavailable.
        if limit is not None and not country_filter and not category_all:
            query += " LIMIT ?"
            params.append(limit)
        elif not country_filter and not category_all:
            query += " LIMIT 550"
        rows = [dict(r) for r in db.execute(query, tuple(params)).fetchall()] if latest_ts else []

        items = []
        # “全部资产”必须显示完整注册表：没有行情的标的也保留一行，明确标记为缺失，
        # 这样用户不会因为数据源不可用而误以为该标的不在监控范围内。
        if category_all:
            registry = [
                meta for meta in registry
                if not country_filter or meta.get("country") == country_filter
            ]
            registry_tickers = {meta.get("ticker") for meta in registry if meta.get("ticker")}
            # 只展示当前 550 资产注册表；历史快照中可能残留旧 universe 标的，不能污染资产总数。
            rows = [r for r in rows if r.get("ticker") in registry_tickers]
            row_by_ticker = {r["ticker"]: r for r in rows}
            for meta in registry:
                ticker = meta.get("ticker")
                if ticker and ticker not in row_by_ticker:
                    row_by_ticker[ticker] = {
                        "ticker": ticker,
                        "category": meta.get("category", "unknown"),
                        "current_price": None,
                        "ma_200": None,
                        "ma_300": None,
                        "ma_365": None,
                        "ma_400": None,
                        "ma_500": None,
                        "premium_pct_ma200": None,
                        "premium_pct_ma300": None,
                        "premium_pct_ma365": None,
                        "premium_pct_ma400": None,
                        "premium_pct_ma500": None,
                        "data_points": 0,
                    }
            # 保留完整注册表，便于用户看到没有行情的配置资产；国家筛选
            # 也必须沿用同一口径，否则会再次出现“国家统计 58 个、明细只有 49 个”。
            existing_tickers = {r["ticker"] for r in rows}
            rows = list(rows) + [
                row_by_ticker[t] for t in (m.get("ticker") for m in registry)
                if t and t not in existing_tickers
            ]

        for r in rows:
            d = dict(r)
            meta = asset_meta.get(d.get("ticker"), {})
            d["name_zh"] = meta.get("name_zh") or get_ticker_name_zh(d.get("ticker"))
            d["country"] = _premium_asset_country(asset_meta, d.get("ticker"), d.get("category"))
            if country_filter and d["country"] != country_filter:
                continue
            d["is_core"] = bool(meta.get("is_core", False))
            d["data_quality"] = "complete" if d.get("ma_500") is not None else ("partial" if _effective_premium(d) is not None else "unavailable")
            if core_only and not d["is_core"]:
                continue
            # round floats for JSON
            for k in ("current_price", "ma_200", "ma_300", "ma_365", "ma_400", "ma_500"):
                if d.get(k) is not None:
                    d[k] = round(d[k], 4)
            for k in ("premium_pct_ma200", "premium_pct_ma300", "premium_pct_ma365", "premium_pct_ma400", "premium_pct_ma500"):
                if d.get(k) is not None:
                    d[k] = round(d[k], 2)
            # v1.2.3+: COALESCE 兜底链给前端用
            d["effective_premium_pct"] = _effective_premium(d)
            if d["effective_premium_pct"] is not None:
                d["effective_premium_pct"] = round(d["effective_premium_pct"], 2)
            items.append(d)

        if limit is not None:
            items = items[:limit]
        configured_count = (sum(1 for meta in registry if meta.get("is_core")) if core_only else len(registry)) if category_all else None
        if category_all and country_filter:
            configured_count = len(items)
        available_count = sum(1 for r in items if r.get("current_price") is not None)

        return jsonify({
            "ok": True,
            "category": category,
            "snapshot_at": latest_ts,
            "count": len(items),
            "total_count": len(items),
            "universe_target_count": configured_count,
            "available_count": available_count if category_all else len(items),
            "missing_count": max(0, configured_count - available_count) if configured_count is not None else 0,
            "items": items,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/premium/ticker/<ticker>")
def api_premium_ticker(ticker):
    """单个 ticker 的近期时间序列。days=30 默认。

    返回: {ticker, days, history: [{snapshot_at, current_price, sma_*, premium_*, data_points}]}
    """
    try:
        from core.ticker_mapping import tv_to_yfinance
        yf_ticker = tv_to_yfinance(ticker) or ticker
        days = int(request.args.get("days", 30))
        days = max(1, min(days, 365))

        db = get_db()
        rows = db.execute(
            """SELECT snapshot_at, current_price, ma_200, ma_300, ma_365, ma_400, ma_500,
                      premium_pct_ma200, premium_pct_ma300, premium_pct_ma365,
                      premium_pct_ma400, premium_pct_ma500, data_points
               FROM asset_premium
               WHERE ticker = ? AND snapshot_at >= ?
               ORDER BY snapshot_at DESC
               LIMIT ?""",
            (yf_ticker, int(time.time()) - days * 86400, days),
        ).fetchall()

        history = []
        for r in rows:
            d = dict(r)
            d["name_zh"] = get_ticker_name_zh(d.get("ticker"))
            for k in ("current_price", "ma_200", "ma_300", "ma_365", "ma_400", "ma_500"):
                if d.get(k) is not None:
                    d[k] = round(d[k], 4)
            for k in ("premium_pct_ma200", "premium_pct_ma300", "premium_pct_ma365", "premium_pct_ma400", "premium_pct_ma500"):
                if d.get(k) is not None:
                    d[k] = round(d[k], 2)
            # v1.2.3+: COALESCE 兜底链给前端 sparkline 用
            d["effective_premium_pct"] = _effective_premium(d)
            if d["effective_premium_pct"] is not None:
                d["effective_premium_pct"] = round(d["effective_premium_pct"], 2)
            history.append(d)

        history.sort(key=lambda x: x["snapshot_at"])  # 升序给 sparkline 用

        return jsonify({
            "ok": True,
            "ticker": yf_ticker,
            "days": days,
            "count": len(history),
            "history": history,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/premium/snapshot_at")
def api_premium_snapshot_at():
    """指定时间点的全市场快照（时光机）。
    ?ts=1234567890 (unix 秒) → 返回那个时间点的所有 ticker 状态。
    """
    try:
        ts = int(request.args.get("ts", 0))
        if ts <= 0:
            return jsonify({"error": "ts 必填（unix 秒）"}), 400

        db = get_db()
        rows = db.execute(
            """SELECT ticker, category, current_price, ma_200, ma_300, ma_365, ma_400, ma_500,
                      premium_pct_ma200, premium_pct_ma300, premium_pct_ma365,
                      premium_pct_ma400, premium_pct_ma500, data_points
               FROM asset_premium
               WHERE snapshot_at = ?
               ORDER BY category, ticker""",
            (ts,),
        ).fetchall()

        asset_meta = _premium_asset_metadata()
        country_filter = _premium_country_filter()

        items = []
        for r in rows:
            d = dict(r)
            d["country"] = _premium_asset_country(asset_meta, d.get("ticker"), d.get("category"))
            if country_filter and d["country"] != country_filter:
                continue
            d["name_zh"] = get_ticker_name_zh(d.get("ticker"))
            for k in ("current_price", "ma_200", "ma_300", "ma_365", "ma_400", "ma_500"):
                if d.get(k) is not None:
                    d[k] = round(d[k], 4)
            for k in ("premium_pct_ma200", "premium_pct_ma300", "premium_pct_ma365", "premium_pct_ma400", "premium_pct_ma500"):
                if d.get(k) is not None:
                    d[k] = round(d[k], 2)
            d["effective_premium_pct"] = _effective_premium(d)
            if d["effective_premium_pct"] is not None:
                d["effective_premium_pct"] = round(d["effective_premium_pct"], 2)
            items.append(d)

        return jsonify({
            "ok": True,
            "snapshot_at": ts,
            "snapshot_at_iso": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)),
            "count": len(items),
            "items": items,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/premium/available_snapshots")
def api_premium_available_snapshots():
    """v1.2.3+: 返回所有可用 snapshot 的元数据 + 分页。

    用于两个场景:
    1. "时光机"日期选择器 (limit 模式，向后兼容)
    2. "更新日志"弹窗 (page/page_size 分页模式)

    每条记录字段:
      - snapshot_at / snapshot_at_iso: snapshot 时间戳
      - ticker_count: 本次 snapshot 包含的 ticker 数
      - category_count: 涉及多少个 category
      - avg_premium_pct: 本次 snapshot 的平均溢价率（用 COALESCE 兜底链）
      - overvalued_count: 高估 ticker 数
      - undervalued_count: 低估 ticker 数
      - neutral_count: 中性 ticker 数
      - created_at / created_at_iso: 数据写入 DB 的时间
    """
    try:
        db = get_db()

        # 兼容旧版: ?limit=N (时光机选择器用)
        if request.args.get("limit") is not None:
            limit = int(request.args.get("limit", 30))
            limit = max(1, min(limit, 200))
            rows = db.execute(
                """SELECT snapshot_at, COUNT(*) AS ticker_count,
                          MAX(created_at) AS created_at
                   FROM asset_premium
                   GROUP BY snapshot_at
                   ORDER BY snapshot_at DESC
                   LIMIT ?""",
                (limit,),
            ).fetchall()
            items = []
            for r in rows:
                d = dict(r)
                d["snapshot_at_iso"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d["snapshot_at"]))
                items.append(d)
            return jsonify({"ok": True, "count": len(items), "snapshots": items})

        # 新版: ?page=N&page_size=M (更新日志弹窗用)
        page = int(request.args.get("page", 1))
        page_size = int(request.args.get("page_size", 20))
        page = max(1, page)
        page_size = max(1, min(page_size, 200))
        offset = (page - 1) * page_size

        # 总数
        total = db.execute(
            "SELECT COUNT(DISTINCT snapshot_at) FROM asset_premium"
        ).fetchone()[0]

        # 当前页（每个 snapshot 聚合所有 ticker 的元数据）
        rows = db.execute(
            """SELECT
                 ap.snapshot_at,
                 COUNT(*) AS ticker_count,
                 COUNT(DISTINCT ap.category) AS category_count,
                 ROUND(AVG(
                   COALESCE(ap.premium_pct_ma500,
                            ap.premium_pct_ma400,
                            ap.premium_pct_ma300,
                            ap.premium_pct_ma200)
                 ), 2) AS avg_premium_pct,
                 SUM(CASE WHEN COALESCE(ap.premium_pct_ma500, ap.premium_pct_ma400, ap.premium_pct_ma300, ap.premium_pct_ma200) > 0 THEN 1 ELSE 0 END) AS overvalued_count,
                 SUM(CASE WHEN COALESCE(ap.premium_pct_ma500, ap.premium_pct_ma400, ap.premium_pct_ma300, ap.premium_pct_ma200) < 0 THEN 1 ELSE 0 END) AS undervalued_count,
                 SUM(CASE WHEN COALESCE(ap.premium_pct_ma500, ap.premium_pct_ma400, ap.premium_pct_ma300, ap.premium_pct_ma200) IS NULL THEN 1 ELSE 0 END) AS neutral_count,
                 MAX(ap.created_at) AS created_at
               FROM asset_premium ap
               GROUP BY ap.snapshot_at
               ORDER BY ap.snapshot_at DESC
               LIMIT ? OFFSET ?""",
            (page_size, offset),
        ).fetchall()

        items = []
        for r in rows:
            d = dict(r)
            d["snapshot_at_iso"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d["snapshot_at"]))
            d["created_at_iso"] = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(d["created_at"]))
            items.append(d)

        total_pages = (total + page_size - 1) // page_size if total else 0
        return jsonify({
            "ok": True,
            "page": page,
            "page_size": page_size,
            "total": total,
            "count": len(items),
            "total_pages": total_pages,
            "has_prev": page > 1,
            "has_next": page < total_pages,
            "snapshots": items,
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/premium/events/<ticker>")
def api_premium_events(ticker):
    """某 ticker 最近 N 天的事件标签（解释为什么高估/低估）。
    ?days=7 默认。
    """
    try:
        from core.ticker_mapping import tv_to_yfinance
        from pipeline.news_event_tagger import get_events_for_ticker
        yf_ticker = tv_to_yfinance(ticker) or ticker
        days = int(request.args.get("days", 7))
        days = max(1, min(days, 90))
        events = asyncio.run(get_events_for_ticker(yf_ticker, days=days))
        return jsonify({"ok": True, "ticker": yf_ticker, "days": days, "count": len(events), "events": events})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/pause", methods=["POST"])
def api_trade_pause():
    """紧急暂停：AI_PAUSED=true。所有 AI 角色（Advisor/Executor/Closer/Reflector）拒绝运行。"""
    try:
        from core.risk_guard import set_ai_paused
        set_ai_paused(True)
        return jsonify({"ok": True, "ai_paused": True})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/resume", methods=["POST"])
def api_trade_resume():
    """恢复：AI_PAUSED=false。"""
    try:
        from core.risk_guard import set_ai_paused
        set_ai_paused(False)
        return jsonify({"ok": True, "ai_paused": False})
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/trade/run/daily", methods=["POST"])
def api_trade_run_daily():
    """手动触发每日 cycle（Advisor + Executor）。通常由 scheduler 在 04:01 跑。"""
    try:
        import asyncio
        from pipeline.trade_orchestrator import run_daily_cycle
        data = request.get_json(silent=True) or {}
        decision_date = data.get("date")  # 可选 YYYY-MM-DD
        result = asyncio.run(run_daily_cycle(decision_date=decision_date))
        return jsonify(result)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/trade/run/review", methods=["POST"])
def api_trade_run_review():
    """手动触发 6h review cycle（Closer + Summarizer）。"""
    try:
        import asyncio
        from pipeline.trade_orchestrator import run_review_cycle
        result = asyncio.run(run_review_cycle())
        return jsonify(result)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


@app.route("/api/trade/run/reflect", methods=["POST"])
def api_trade_run_reflect():
    """手动触发 23:00 Reflector。"""
    try:
        import asyncio
        from pipeline.trade_reflector import run_reflection
        data = request.get_json(silent=True) or {}
        adjustment_date = data.get("date")
        result = asyncio.run(run_reflection(adjustment_date=adjustment_date))
        return jsonify(result)
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)}), 500


if __name__ == "__main__":
    PORT = 5888
    _free_port(PORT)
    print(f"Dashboard:  http://localhost:{PORT}")
    print(f"Analytics:  http://localhost:{PORT}/analytics")
    print(f"Timeline:   http://localhost:{PORT}/timeline")
    print(f"Graph:      http://localhost:{PORT}/graph")
    print(f"Backup:     http://localhost:{PORT}/backup")
    print(f"Trade:      http://localhost:{PORT}/trade  (v1.2 AI 自主交易)")
    app.run(host="0.0.0.0", port=PORT, debug=False)
