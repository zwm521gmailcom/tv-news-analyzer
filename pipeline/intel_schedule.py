"""News-extracted schedule events and dual-source merge (C2 Task 10).

Measured: only ~2.2% of recent news carries a forward-looking cue, so this
module *supplements* the builtin macro calendar rather than replacing it. A
recurring release (FOMC, CPI) is usually reported after the fact; a one-off
(option expiry, exchange upgrade, hearing date) is announced ahead of time and
is exactly what extraction catches.

Honesty rules:
  * relative dates resolve against the NEWS PUBLISH DATE, never today —
    otherwise an old story would be re-dated into the future
  * no usable time cue -> no event (never invent a date)
  * source_news_id must exist in the supplied rows
  * on merge, the builtin entry keeps authority over date/importance while the
    news citation is retained as evidence
"""
from __future__ import annotations

import json
import re
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any, Iterable, Optional

BJT = timezone(timedelta(hours=8))

VALID_PRECISION = {"hour", "day", "approx"}
VALID_CATEGORY = {"macro", "corporate", "crypto", "policy", "market_ops"}
VALID_IMPORTANCE = {"high", "medium", "low"}

_WEEKDAY_CN = {"一": 0, "二": 1, "三": 2, "四": 3, "五": 4, "六": 5, "日": 6, "天": 6}


def resolve_relative_date(text: str, published: int) -> Optional[str]:
    """Resolve a Chinese date cue against the article's publish timestamp."""
    raw = str(text or "").strip()
    if not raw:
        return None
    base = datetime.fromtimestamp(int(published), BJT).date()

    if "今天" in raw or "今日" in raw:
        return base.isoformat()
    if "明天" in raw or "明日" in raw:
        return (base + timedelta(days=1)).isoformat()
    if "后天" in raw:
        return (base + timedelta(days=2)).isoformat()

    week = re.search(r"(本周|下周|这周|星期|周)([一二三四五六日天])", raw)
    if week:
        target = _WEEKDAY_CN.get(week.group(2))
        if target is not None:
            delta = (target - base.weekday()) % 7
            if week.group(1) == "下周":
                delta += 7
            return (base + timedelta(days=delta)).isoformat()

    md = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", raw)
    if md:
        month, day = int(md.group(1)), int(md.group(2))
        for year in (base.year, base.year + 1):
            try:
                candidate = date(year, month, day)
            except ValueError:
                return None
            if candidate >= base:
                return candidate.isoformat()
        return None

    iso = re.search(r"(\d{4})-(\d{2})-(\d{2})", raw)
    if iso:
        try:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3))).isoformat()
        except ValueError:
            return None
    return None


def build_extraction_prompt(rows: list[dict], *, today: Optional[date] = None) -> str:
    ref = today or datetime.now(BJT).date()
    lines = []
    for row in sorted(rows or [], key=lambda r: -int(r.get("published") or 0)):
        published = int(row.get("published") or 0)
        stamp = datetime.fromtimestamp(published, BJT).strftime("%Y-%m-%d %H:%M")
        body = str(row.get("story_body") or "")[:400]
        lines.append(f"- [发布于 {stamp}] [id={row.get('id')}] {row.get('title')}\n  {body}")
    return (
        f"今天是 {ref.isoformat()}（Asia/Shanghai）。\n"
        "从以下新闻中抽取**未来将要发生**的事件日程。\n\n"
        "硬规则：\n"
        "1. 只抽明确指向未来的事件；已经发生的不要。\n"
        "2. 相对日期必须按**该条新闻的发布日期**换算，不按今天。\n"
        "3. 无法确定日期的不要编造——直接不抽这条。\n"
        "4. source_news_id 必须是下面真实出现过的 id。\n"
        "5. 日期只能精确到日的用 time_precision=day；约莫的用 approx；明确到小时的用 hour。\n\n"
        "只输出 JSON，无 markdown 围栏：\n"
        '{"events":[{"title":"事件名","scheduled_date":"YYYY-MM-DD",'
        '"time_precision":"day|hour|approx","category":"macro|corporate|crypto|policy|market_ops",'
        '"importance":"high|medium|low","source_news_id":"真实id",'
        '"affected_symbols":["..."],"note":"一句话说明"}]}\n\n'
        + "\n".join(lines)
    )


def validate_extracted(payload: Any, rows: list[dict], *,
                       today: Optional[date] = None) -> list[dict]:
    """Filter a model payload down to trustworthy, dated, future events."""
    ref = today or datetime.now(BJT).date()
    known = {str(r.get("id")) for r in rows or [] if r.get("id")}
    items = (payload or {}).get("events") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []

    out: list[dict] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        nid = str(item.get("source_news_id") or "")
        if nid not in known:
            continue
        title = str(item.get("title") or "").strip()
        if not title:
            continue
        iso = str(item.get("scheduled_date") or "").strip()
        try:
            when = datetime.strptime(iso, "%Y-%m-%d").date()
        except ValueError:
            continue
        if when < ref:
            continue

        precision = str(item.get("time_precision") or "").lower()
        if precision not in VALID_PRECISION:
            precision = "approx"
        category = str(item.get("category") or "").lower()
        if category not in VALID_CATEGORY:
            category = "market_ops"
        importance = str(item.get("importance") or "").lower()
        if importance not in VALID_IMPORTANCE:
            importance = "medium"

        moment = datetime(when.year, when.month, when.day, tzinfo=BJT)
        symbols = item.get("affected_symbols")
        symbols = [str(s) for s in symbols if isinstance(s, str)] if isinstance(symbols, list) else []

        out.append({
            "schedule_id": f"news_{nid}_{iso}",
            "title": title,
            "date": iso,
            "scheduled_at": int(moment.timestamp()),
            "time_precision": precision,
            "category": category,
            "importance": importance,
            "region": None,
            "origin": "news_extracted",
            "source_news_id": nid,
            "affected_symbols": symbols,
            "related_thread_ids": [],
            "is_verification_point": 0,
            "note": str(item.get("note") or ""),
            "as_of": None,
            "needs_review": 0,
        })
    return out


_TITLE_NOISE = re.compile(r"[\s·・:：\-—－/（）()\[\]「」『』\"'。，,.]+")
_TITLE_FILLER = re.compile(r"(数据|报告|公布|发布|将于|预计|定于|通胀|指数|初值|终值)")


def _title_key(title: str) -> str:
    text = _TITLE_NOISE.sub("", str(title or "").casefold())
    return _TITLE_FILLER.sub("", text)


def merge_schedule(builtin: Iterable[dict], extracted: Iterable[dict]) -> list[dict]:
    """Merge both sources, keeping builtin authority plus the news citation."""
    merged: dict[tuple[str, str], dict] = {}
    for item in builtin or []:
        merged[(_title_key(item["title"]), item["date"])] = dict(item)

    for item in extracted or []:
        key = (_title_key(item["title"]), item["date"])
        existing = merged.get(key)
        if existing is None:
            # Also match a looser containment, e.g. "美国 CPI 数据公布" vs
            # "美国 CPI 通胀数据" on the same day.
            match = next((k for k in merged
                          if k[1] == item["date"] and k[0] and
                          (k[0] in _title_key(item["title"]) or _title_key(item["title"]) in k[0])),
                         None)
            existing = merged.get(match) if match else None
            key = match or key
        if existing is not None:
            # Builtin keeps its date, importance and precision; the news id is
            # attached so the calendar can cite real evidence.
            if not existing.get("source_news_id"):
                existing["source_news_id"] = item.get("source_news_id")
            extra = [s for s in item.get("affected_symbols") or []
                     if s not in (existing.get("affected_symbols") or [])]
            existing["affected_symbols"] = (existing.get("affected_symbols") or []) + extra
            if item.get("note") and not existing.get("note"):
                existing["note"] = item["note"]
        else:
            merged[key] = dict(item)

    return sorted(merged.values(), key=lambda i: (i["scheduled_at"], i["title"]))

# ── 持久化与读取（供 API 使用）──────────────────────────────────
def load_persisted(start_ts: int, end_ts: int, *, include_past: bool = False) -> list[dict]:
    """Read previously extracted schedule rows (read-only).

    Past news-extracted events are hidden by default: measured, most land 0-3
    days out, and showing "yesterday's event" on a forward-looking calendar is
    noise. `include_past=True` keeps them available for review.
    """
    import sqlite3

    from config import settings

    effective_start = int(start_ts)
    if not include_past:
        effective_start = max(effective_start, int(time.time()))

    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT * FROM intel_schedule
               WHERE origin='news_extracted' AND scheduled_at >= ? AND scheduled_at <= ?
               ORDER BY scheduled_at""", (effective_start, int(end_ts))).fetchall()
    except sqlite3.Error:
        return []
    finally:
        conn.close()

    out = []
    for r in rows:
        item = dict(r)
        for field in ("affected_symbols", "related_thread_ids"):
            try:
                item[field] = json.loads(item.get(field) or "[]")
            except (TypeError, ValueError):
                item[field] = []
        item["date"] = datetime.fromtimestamp(int(item["scheduled_at"]), BJT).strftime("%Y-%m-%d")
        out.append(item)
    return out


def persist_extracted(items: list[dict], *, run_id: str = "") -> int:
    """Store validated extractions. Additive upsert; never deletes anything."""
    import sqlite3
    import time as _time

    from config import settings

    if not items:
        return 0
    now = int(_time.time())
    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("BEGIN IMMEDIATE")
        for item in items:
            conn.execute(
                """INSERT INTO intel_schedule
                   (schedule_id, title, scheduled_at, time_precision, category, importance,
                    region, origin, source_news_id, affected_symbols, related_thread_ids,
                    is_verification_point, note, as_of, needs_review, run_id, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, 'news_extracted', ?, ?, '[]', 0, ?, NULL, 0, ?, ?)
                   ON CONFLICT(schedule_id) DO UPDATE SET
                     title=excluded.title, time_precision=excluded.time_precision,
                     category=excluded.category, importance=excluded.importance,
                     affected_symbols=excluded.affected_symbols, note=excluded.note,
                     run_id=excluded.run_id""",
                (item["schedule_id"], item["title"], int(item["scheduled_at"]),
                 item["time_precision"], item["category"], item["importance"],
                 item.get("region"), item["source_news_id"],
                 json.dumps(item.get("affected_symbols") or [], ensure_ascii=False),
                 item.get("note") or "", run_id, now))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(items)


# ── 日历 ↔ 叙事双向关联（C3）────────────────────────────────────
_ISO_IN_TEXT = re.compile(r"(\d{4})-(\d{2})-(\d{2})")


# Subject keywords per schedule key/title, used to avoid attaching a scenario to
# an unrelated event that merely happens on the same day (e.g. a Fed decision
# must not be linked to China's CPI print just because both fall on the 9th).
_SUBJECT_HINTS = (
    ("fomc", ("fomc", "美联储", "联邦基金", "fed")),
    ("ecb", ("ecb", "欧洲央行", "欧央行")),
    ("boj", ("boj", "日本央行", "日银")),
    ("bok", ("bok", "韩国央行")),
    ("cpi", ("cpi", "通胀", "hicp", "物价")),
    ("pce", ("pce",)),
    ("payroll", ("非农", "payroll", "就业")),
    ("gdp", ("gdp", "增长")),
    ("pmi", ("pmi", "景气", "短观", "tankan")),
    ("lpr", ("lpr", "贷款市场报价")),
    ("tariff", ("关税", "tariff", "ustr", "贸易")),
    ("oil", ("原油", "布伦特", "opec", "油价", "crude", "brent")),
)


def _subjects(text: str) -> set[str]:
    low = str(text or "").casefold()
    return {name for name, words in _SUBJECT_HINTS if any(w in low for w in words)}


def link_scenarios_to_schedule(items: list[dict], scenarios: list[dict]) -> list[dict]:
    """Attach scenarios to the schedule rows that reveal them.

    A scenario's trigger often names a dated event ("2026-12-09 FOMC ..."). That
    date is the moment the disagreement resolves, so the calendar row becomes a
    verification point and shows which thread/scenario it settles. When the
    trigger carries no explicit date, the scenario's own due_date is used.

    Inputs are not mutated; a linked copy is returned.
    """
    import copy as _copy

    linked = [_copy.deepcopy(i) for i in (items or [])]
    by_date: dict[str, list[dict]] = {}
    for item in linked:
        by_date.setdefault(item.get("date"), []).append(item)
        item.setdefault("related_thread_ids", [])
        item.setdefault("is_verification_point", 0)

    for sc in scenarios or []:
        conditions = sc.get("trigger_conditions") or []
        dates = {m.group(0) for c in conditions for m in _ISO_IN_TEXT.finditer(str(c))}
        if not dates:
            due = str(sc.get("due_date") or "")
            try:
                datetime.strptime(due, "%Y-%m-%d")
                dates = {due}
            except ValueError:
                dates = set()

        # Topic of the scenario, from its trigger text and thread id.
        sc_subjects = _subjects(" ".join(str(c) for c in conditions) + " " +
                                str(sc.get("thread_id") or ""))

        for iso in sorted(dates):
            for item in by_date.get(iso, []):
                tid = str(sc.get("thread_id") or "")
                if not tid:
                    continue
                # Same date is necessary but not sufficient: when both sides
                # have an identifiable subject they must overlap, otherwise a
                # Fed scenario would attach to every release on that day.
                item_subjects = _subjects(str(item.get("title") or "") + " " +
                                          str(item.get("key") or ""))
                if sc_subjects and item_subjects and not (sc_subjects & item_subjects):
                    continue
                already = any(r.get("thread_id") == tid and r.get("label") == sc.get("label")
                              for r in item["related_thread_ids"])
                if already:
                    continue
                item["related_thread_ids"].append({
                    "thread_id": tid,
                    "label": sc.get("label"),
                    "condition": str(conditions[0]) if conditions else "",
                    "probability": sc.get("probability"),
                })
                item["is_verification_point"] = 1

    return linked
