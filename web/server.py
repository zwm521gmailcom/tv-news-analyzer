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
from datetime import datetime, timedelta, timezone
from collections import Counter
from statistics import median
from typing import Optional
from flask import Flask, jsonify, request, send_from_directory

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import settings as _settings
from core.cookie_manager import inspect_cookie_runtime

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


# ── API: Event Graph（事件关系图）──────────────────────────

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


# ── 情报板块：确定性事件层 API（v1.4 P1，只读）────────────────
@app.route("/api/intel/events")
def api_intel_events():
    """把窗口内的新闻聚成事件并打分，返回可解释的排序结果。

    只读：不写 intel_events，也不改 raw_news。聚类与打分是确定性的，
    同样输入必得同样输出，因此无需持久化即可复现。
    """
    from pipeline.intel_events import build_events, detect_data_gap, select_evidence

    try:
        hours = max(1, min(int(request.args.get("hours", 48)), 24 * 90))
    except (TypeError, ValueError):
        hours = 48
    try:
        limit = max(1, min(int(request.args.get("limit", 40)), 60))
    except (TypeError, ValueError):
        limit = 40
    selected_only = request.args.get("selected", "").lower() in ("1", "true", "yes")

    cutoff = int(time.time())
    since = cutoff - hours * 3600
    db = get_db()
    try:
        rows = [dict(r) for r in db.execute(
            """SELECT id, title, published, fetched_at, lang, market, urgency,
                      provider, symbols, story_body, sector, country,
                      corp_activity, raw_json
               FROM raw_news
               WHERE published >= ? AND published <= ?
               ORDER BY published DESC""",
            (since, cutoff),
        ).fetchall()]
    finally:
        db.close()

    events = build_events(rows)
    picked = select_evidence(events, top_n=limit)
    gap = detect_data_gap(rows, cutoff)
    shown = picked if selected_only else events[:limit]

    return jsonify({
        "ok": True,
        "hours": hours,
        "cutoff": cutoff,
        "news_count": len(rows),
        "event_count": len(events),
        "selected_count": len(picked),
        "events": shown,
        "data_gap": gap,
    })


# ── 情报板块：重要事项时间表 API（v1.4 C1，只读）──────────────
@app.route("/api/calendar")
def api_calendar():
    """未来重要事项日程。当前来源为内置宏观日历（builtin）。

    只读：不写 intel_schedule。内置日历是纯数据，展开是确定性的。
    approx 条目保留精度标记，前端不得显示成确定日期；
    as_of 超期的条目带 needs_review，提示「待核实」。
    """
    from config.macro_calendar import calendar_review_status, expand_calendar
    from pipeline.intel_schedule import link_scenarios_to_schedule, load_persisted, merge_schedule

    try:
        days = max(1, min(int(request.args.get("days", 14)), 365))
    except (TypeError, ValueError):
        days = 14
    category = (request.args.get("category") or "all").strip().lower()
    region = (request.args.get("region") or "all").strip().upper()
    verification_only = request.args.get("verification_only", "").lower() in ("1", "true", "yes")
    include_past = request.args.get("include_past", "").lower() in ("1", "true", "yes")

    now = datetime.now(timezone(timedelta(hours=8)))
    today = now.date()
    start = today - timedelta(days=30) if include_past else today
    end = today + timedelta(days=days)

    builtin_items = expand_calendar(start, end, today=today)
    # Dual source: the maintained macro calendar plus events extracted from news.
    # Builtin keeps authority over date/importance; the news citation is retained.
    start_ts = int(datetime(start.year, start.month, start.day, tzinfo=timezone(timedelta(hours=8))).timestamp())
    end_ts = int(datetime(end.year, end.month, end.day, 23, 59,
                          tzinfo=timezone(timedelta(hours=8))).timestamp())
    extracted_items = load_persisted(start_ts, end_ts, include_past=include_past)
    items = merge_schedule(builtin_items, extracted_items)

    # Bidirectional linkage: mark the schedule rows that settle a scenario.
    db = get_db()
    try:
        scenarios = [dict(r) for r in db.execute(
            """SELECT thread_id, label, probability, trigger_conditions, due_date
               FROM intel_scenarios WHERE outcome='pending'""")]
    finally:
        db.close()
    for sc in scenarios:
        try:
            sc["trigger_conditions"] = json.loads(sc.get("trigger_conditions") or "[]")
        except (TypeError, ValueError):
            sc["trigger_conditions"] = []
    items = link_scenarios_to_schedule(items, scenarios)

    if category != "all":
        items = [i for i in items if i["category"] == category]
    if region != "ALL":
        items = [i for i in items if i["region"] == region]
    if verification_only:
        items = [i for i in items if i["is_verification_point"]]

    rank = {"high": 0, "medium": 1, "low": 2}
    grouped: dict[str, list[dict]] = {}
    for item in items:
        grouped.setdefault(item["date"], []).append(item)
    groups = []
    for day in sorted(grouped):
        rows = sorted(grouped[day], key=lambda i: (rank.get(i["importance"], 9), i["title"]))
        groups.append({"date": day, "items": rows})

    return jsonify({
        "ok": True,
        "days": days,
        "today": today.isoformat(),
        "count": len(items),
        "items": items,
        "groups": groups,
        "sources": ["builtin", "news_extracted"],
        "calendar_review": calendar_review_status(today),
        "builtin_count": len(builtin_items),
        "extracted_count": len(extracted_items),
    })


# ── 情报板块：叙事推演 API（v1.4 P3，只读）──────────────────────
def _intel_thread_rows(db, where: str = "", params: tuple = ()) -> list[dict]:
    """Assemble threads with their latest-run links and scenarios."""
    threads = [dict(r) for r in db.execute(
        f"SELECT * FROM intel_threads {where} ORDER BY updated_at DESC", params)]
    if not threads:
        return []

    cited: set[str] = set()
    for th in threads:
        run_id = th.get("last_run_id")
        th["links"] = [dict(r) for r in db.execute(
            """SELECT seq, kind, claim, evidence_news_ids, confidence, run_id
               FROM intel_links WHERE thread_id=? AND run_id=? ORDER BY seq""",
            (th["thread_id"], run_id))]
        th["scenarios"] = [dict(r) for r in db.execute(
            """SELECT scenario_id, label, probability, narrative, trigger_conditions,
                      falsifiers, due_date, outcome, outcome_note, resolved_at, run_id
               FROM intel_scenarios WHERE thread_id=? AND run_id=? ORDER BY probability DESC""",
            (th["thread_id"], run_id))]
        for field in ("affected_symbols", "watch_points"):
            try:
                th[field] = json.loads(th.get(field) or "[]")
            except (TypeError, ValueError):
                th[field] = []
        for link in th["links"]:
            try:
                link["evidence_news_ids"] = json.loads(link.get("evidence_news_ids") or "[]")
            except (TypeError, ValueError):
                link["evidence_news_ids"] = []
            cited.update(link["evidence_news_ids"])
        for sc in th["scenarios"]:
            for field in ("trigger_conditions", "falsifiers"):
                try:
                    sc[field] = json.loads(sc.get(field) or "[]")
                except (TypeError, ValueError):
                    sc[field] = []

    # Resolve citations to real headlines so every claim is checkable in the UI.
    evidence_map: dict[str, dict] = {}
    if cited:
        marks = ",".join("?" for _ in cited)
        for row in db.execute(
            f"""SELECT id, title, published, provider, market FROM raw_news
                WHERE id IN ({marks})""", tuple(sorted(cited))):
            evidence_map[str(row["id"])] = dict(row)
    for th in threads:
        for link in th["links"]:
            link["evidence"] = [evidence_map[i] for i in link["evidence_news_ids"]
                                if i in evidence_map]
    return threads


@app.route("/api/intel/threads")
def api_intel_threads():
    status = (request.args.get("status") or "").strip().lower()
    allowed = {"emerging", "developing", "resolving", "dormant"}
    db = get_db()
    try:
        if status in allowed:
            threads = _intel_thread_rows(db, "WHERE status=?", (status,))
        else:
            threads = _intel_thread_rows(db)
        newest = db.execute("SELECT MAX(updated_at) FROM intel_threads").fetchone()[0]
    finally:
        db.close()
    return jsonify({"ok": True, "count": len(threads), "threads": threads,
                    "latest_at": newest})


@app.route("/api/intel/threads/<thread_id>")
def api_intel_thread(thread_id):
    db = get_db()
    try:
        rows = _intel_thread_rows(db, "WHERE thread_id=?", (thread_id,))
    finally:
        db.close()
    if not rows:
        return jsonify({"ok": False, "error": "thread_not_found"}), 404
    return jsonify({"ok": True, "thread": rows[0]})


@app.route("/api/intel/scenarios/<int:scenario_id>/outcome", methods=["POST"])
def api_intel_scenario_outcome(scenario_id):
    """Record a human verdict on a scenario, with its reason.

    Updates the row in place — it never adds or removes history rows, and never
    touches other scenarios. A verdict without a note is refused: an unexplained
    confirmed/refuted is not a review.
    """
    payload = request.get_json(silent=True) or {}
    outcome = str(payload.get("outcome") or "").strip().lower()
    note = str(payload.get("note") or "").strip()
    if outcome not in ("confirmed", "refuted", "pending", "expired"):
        return jsonify({"ok": False, "error": "invalid_outcome"}), 400
    if outcome in ("confirmed", "refuted") and not note:
        return jsonify({"ok": False, "error": "note_required"}), 400

    db = get_db()
    try:
        row = db.execute("SELECT scenario_id FROM intel_scenarios WHERE scenario_id=?",
                         (scenario_id,)).fetchone()
        if row is None:
            return jsonify({"ok": False, "error": "scenario_not_found"}), 404
        resolved = int(time.time()) if outcome in ("confirmed", "refuted") else None
        db.execute(
            """UPDATE intel_scenarios SET outcome=?, outcome_note=?, resolved_at=?
               WHERE scenario_id=?""", (outcome, note or None, resolved, scenario_id))
        db.commit()
    finally:
        db.close()
    return jsonify({"ok": True, "scenario_id": scenario_id, "outcome": outcome})


@app.route("/api/intel/review")
def api_intel_review():
    """Outcome tallies plus the scenarios awaiting a verdict."""
    db = get_db()
    try:
        # Only the CURRENT version of each thread counts. Every run appends a new
        # scenario set for the same thread, so counting all rows would report 60
        # open items where the reader actually faces 21 — and the superseded ones
        # can no longer be acted on anyway (the thread has moved past them).
        counts = {r["outcome"]: r["n"] for r in db.execute(
            """SELECT s.outcome, COUNT(*) n
               FROM intel_scenarios s
               JOIN intel_threads t ON t.thread_id = s.thread_id
               WHERE s.run_id = t.last_run_id
               GROUP BY s.outcome""")}
        superseded = db.execute(
            """SELECT COUNT(*) FROM intel_scenarios s
               JOIN intel_threads t ON t.thread_id = s.thread_id
               WHERE s.run_id <> t.last_run_id""").fetchone()[0]
        due = [dict(r) for r in db.execute(
            """SELECT s.scenario_id, s.thread_id, s.label, s.probability, s.due_date,
                      s.outcome, s.trigger_conditions, s.falsifiers, t.title AS thread_title
               FROM intel_scenarios s
               JOIN intel_threads t ON t.thread_id = s.thread_id
               WHERE s.run_id = t.last_run_id AND s.outcome IN ('pending','expired')
               ORDER BY s.due_date LIMIT 100""")]
    finally:
        db.close()
    for item in due:
        for field in ("trigger_conditions", "falsifiers"):
            try:
                item[field] = json.loads(item.get(field) or "[]")
            except (TypeError, ValueError):
                item[field] = []
    for key in ("pending", "confirmed", "refuted", "expired"):
        counts.setdefault(key, 0)
    return jsonify({"ok": True, "counts": counts, "awaiting": due,
                    "superseded": superseded})


@app.route("/api/intel/auto_status")
def api_intel_auto_status():
    """Auto-run configuration and the last attempt's outcome."""
    from pipeline import intel_auto

    from pipeline import intel_classify_run, intel_schedule_run

    state = intel_auto.load_state()
    try:
        last_at = int(state.get(intel_auto.STATE_LAST_AT) or 0) or None
    except (TypeError, ValueError):
        last_at = None

    def _loop_state(module, enabled, interval_key):
        st = module.load_state()
        try:
            at = int(st.get(module.STATE_LAST_AT) or 0) or None
        except (TypeError, ValueError):
            at = None
        try:
            count = int(st.get(module.STATE_LAST_COUNT) or 0)
        except (TypeError, ValueError):
            count = 0
        return {"enabled": bool(enabled),
                "interval_hours": int(getattr(_settings, interval_key, 0)),
                "last_at": at,
                "last_status": st.get(module.STATE_LAST_STATUS),
                "last_error": st.get(module.STATE_LAST_ERROR) or "",
                "last_count": count}

    return jsonify({
        "ok": True,
        "enabled": intel_auto.is_enabled(),
        "classify": _loop_state(intel_classify_run, intel_classify_run.is_enabled(),
                                "INTEL_CLASSIFY_INTERVAL_H"),
        "schedule_extract": _loop_state(intel_schedule_run,
                                        intel_schedule_run.is_enabled(),
                                        "INTEL_SCHEDULE_INTERVAL_H"),
        "schedule": {
            "hour": getattr(_settings, "INTEL_AUTO_HOUR", 4),
            "minute": getattr(_settings, "INTEL_AUTO_MINUTE", 10),
            "timezone": "Asia/Shanghai",
        },
        "last_date": state.get(intel_auto.STATE_LAST_DATE),
        "last_at": last_at,
        "last_status": state.get(intel_auto.STATE_LAST_STATUS),
        "last_error": state.get(intel_auto.STATE_LAST_ERROR) or "",
        "last_run_id": state.get(intel_auto.STATE_LAST_RUN_ID),
        "model": getattr(_settings, "INTEL_MODEL", ""),
    })


@app.route("/api/calendar/review_status")
def api_calendar_review_status():
    """内置宏观日历的核对状态：久未核对时提示，避免过期日程被当成事实。"""
    from config.macro_calendar import calendar_review_status

    return jsonify({"ok": True, **calendar_review_status()})


# ── 话题分类 API（v1.4 T4，只读）─────────────────────────────────
@app.route("/api/topics/summary")
def api_topics_summary():
    """话题概述：每个话题的总数 + 最近几条代表事件。

    单看数字没有意义——用户要的是「这类里都有什么」，所以每个话题都带几条
    可读的标题/提炼，让分布本身就能当浏览入口。
    """
    try:
        hours = max(1, min(int(request.args.get("hours", 48)), 24 * 90))
    except (TypeError, ValueError):
        hours = 48
    try:
        preview = max(1, min(int(request.args.get("preview", 3)), 10))
    except (TypeError, ValueError):
        preview = 3
    since = int(time.time()) - hours * 3600

    db = get_db()
    try:
        rows = [dict(r) for r in db.execute(
            """SELECT topic, COUNT(*) n
               FROM intel_event_labels WHERE created_at >= ?
               GROUP BY topic ORDER BY n DESC""", (since,))]
        if not rows:
            rows = [dict(r) for r in db.execute(
                """SELECT topic, COUNT(*) n FROM intel_event_labels
                   GROUP BY topic ORDER BY n DESC""")]

        topics = []
        for row in rows:
            samples = [dict(r) for r in db.execute(
                """SELECT title, gist, created_at FROM intel_event_labels
                   WHERE topic = ? ORDER BY created_at DESC, event_id LIMIT ?""",
                (row["topic"], preview))]
            topics.append({"topic": row["topic"], "count": row["n"],
                           "samples": samples})
    finally:
        db.close()

    total = sum(t["count"] for t in topics)
    for t in topics:
        t["share"] = round(t["count"] / total, 4) if total else 0.0
    return jsonify({"ok": True, "hours": hours, "total": total, "topics": topics})


@app.route("/api/topics/events")
def api_topics_events():
    """按话题浏览事件，按天分组。gist 缺失时回退标题。"""
    topic = (request.args.get("topic") or "").strip()
    try:
        limit = max(1, min(int(request.args.get("limit", 300)), 1000))
    except (TypeError, ValueError):
        limit = 300

    where, params = "", ()
    if topic:
        where, params = "WHERE topic = ?", (topic,)
    db = get_db()
    try:
        rows = [dict(r) for r in db.execute(
            f"""SELECT event_id, title, topic, region, nature, gist, confidence,
                       source, created_at
                FROM intel_event_labels {where}
                ORDER BY created_at DESC, event_id LIMIT ?""", params + (limit,))]
    finally:
        db.close()

    for r in rows:
        # One readable line per event: never show a bare id to the reader.
        r["display"] = (r.get("gist") or r.get("title") or "").strip()
        r["day"] = datetime.fromtimestamp(
            int(r.get("created_at") or 0), timezone(timedelta(hours=8))
        ).strftime("%Y-%m-%d")
    return jsonify({"ok": True, "topic": topic, "count": len(rows), "events": rows})


@app.route("/api/intel/background")
def api_intel_background():
    """Reading context for /intel: what else was happening.

    The reasoning prompt no longer repeats the whole day, so the page surfaces
    it here — events outside the current narrative threads.
    """
    topics = [t.strip() for t in (request.args.get("topics") or "").split(",") if t.strip()]
    try:
        limit = max(1, min(int(request.args.get("limit", 30)), 200))
    except (TypeError, ValueError):
        limit = 30

    where, params = "", ()
    if topics:
        marks = ",".join("?" for _ in topics)
        where, params = f"WHERE topic IN ({marks})", tuple(topics)

    db = get_db()
    try:
        rows = [dict(r) for r in db.execute(
            f"""SELECT event_id, title, topic, nature, gist, created_at
                FROM intel_event_labels {where}
                ORDER BY created_at DESC, event_id LIMIT ?""", params + (limit,))]
    finally:
        db.close()
    for r in rows:
        r["display"] = (r.get("gist") or r.get("title") or "").strip()
    return jsonify({"ok": True, "count": len(rows), "topics": topics, "events": rows})


@app.route("/api/topics/digest")
def api_topics_digest():
    """定时生成的成文话题简介：一眼看出各类大致在发生什么。"""
    from pipeline.intel_digest import TOPIC_ZH, load_digests

    try:
        window = int(request.args.get("window", 6))
    except (TypeError, ValueError):
        window = 6
    if window not in (6, 12, 24):
        window = 6

    digests = load_digests(window)
    items = []
    latest = 0
    for topic, d in digests.items():
        latest = max(latest, int(d.get("generated_at") or 0))
        items.append({
            "topic": topic,
            "label": TOPIC_ZH.get(topic, topic),
            "headline": d.get("headline") or "",
            "points": d.get("points") or [],
            "event_count": int(d.get("event_count") or 0),
        })
    items.sort(key=lambda i: -i["event_count"])
    return jsonify({"ok": True, "window": window, "generated_at": latest,
                    "count": len(items), "digests": items})


# ── Pages ─────────────────────────────────────────────────

@app.route("/")
def index():
    return send_from_directory(WEB_DIR, "index.html")

@app.route("/analytics")
def analytics():
    return send_from_directory(WEB_DIR, "analytics.html")

@app.route("/topics")
def topics_page():
    return send_from_directory(WEB_DIR, "topics.html")

@app.route("/intel")
def intel_page():
    return send_from_directory(WEB_DIR, "intel.html")

@app.route("/calendar")
def calendar_page():
    return send_from_directory(WEB_DIR, "calendar.html")

@app.route("/system")
def system_page():
    return send_from_directory(WEB_DIR, "system.html")

@app.route("/backup")
def backup_page():
    return send_from_directory(WEB_DIR, "backup.html")

@app.route("/config/backfill")
def backfill_config_page():
    return send_from_directory(WEB_DIR, "config_backfill.html")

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


# ── API: AI 配置状态（只读 — 永不出 API key 原值）─────────
@app.route("/api/system/ai_status")
def api_system_ai_status():
    """Report the provider that is ACTUALLY used, plus the retired one.

    Reporting MiniMax here was misleading: its key returns 401 and nothing calls
    it. The live channel is the Qianwen Token Plan (flash-1017), whose key lives
    in ~/.dsh/.credentials.yaml and never enters this project.
    """
    from core import qianwen_client

    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_path = os.path.join(project_root, ".env")

    # Live channel
    try:
        key = qianwen_client.load_api_key()
        active_key_set = bool(key)
        active_key_masked = (f"{key[:4]}…{key[-4:]}（共 {len(key)} 字符）"
                             if active_key_set and len(key) >= 8 else None)
    except Exception:
        active_key_set = False
        active_key_masked = None

    # Retired channel: still shown so the config is not mistaken for in-use.
    legacy_key = (_settings.MINIMAX_API_KEY or "").strip()

    return jsonify({
        "provider": "Qianwen Token Plan",
        "model": getattr(_settings, "INTEL_MODEL", "deepseek-v4.1-flash-1017"),
        "base_url": getattr(_settings, "INTEL_BASE_URL",
                            "https://token-plan.maas.qianwenaiapi.com/compatible-mode/v1"),
        "api_key_set": active_key_set,
        "api_key_masked": active_key_masked,
        "api_key_source": "~/.dsh/.credentials.yaml (DASHSCOPE_API_KEY)",
        "api_key_path": os.path.expanduser(qianwen_client.CREDENTIALS_PATH),
        "env_exists": os.path.exists(env_path),
        "note": "密钥不在项目内，从 DSH 凭据文件读取；修改后重启服务生效。",
        "legacy": {
            "provider": "MiniMax",
            "model": _settings.MINIMAX_MODEL,
            "configured": bool(legacy_key),
            "status": "retired",
            "reason": "key 已失效（401），v1.4 起不再调用，仅保留配置",
        },
    })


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


if __name__ == "__main__":
    PORT = 5888
    _free_port(PORT)
    print(f"Dashboard:  http://localhost:{PORT}")
    print(f"Analytics:  http://localhost:{PORT}/analytics")
    print(f"Graph:      http://localhost:{PORT}/graph")
    print(f"Backup:     http://localhost:{PORT}/backup")
    app.run(host="0.0.0.0", port=PORT, debug=False)
