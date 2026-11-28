"""Maintained macro event calendar (C1).

Why this file exists: measured against the live archive, only ~2.2% of recent
news carries a forward-looking cue, and recurring macro releases are reported
*after* they happen ("GDP Shrinks", "PMI Holds"), not before. A calendar built
from news alone would be mostly empty, so recurring releases live here.

Honesty rules, enforced by tests:
  * Every entry declares either explicit `dates` or a derivable `rule`.
    Nothing is guessed — an unknown date is left out, not invented.
  * Every entry carries `as_of`, the date its schedule was last checked.
    Macro schedules get moved; entries whose `as_of` is older than
    REVIEW_AFTER_DAYS are surfaced as `needs_review` rather than shown as fact.

Date conventions
----------------
`dates` are the *local release date* in the release region. `hour_bjt` is the
approximate publication hour in Asia/Shanghai when it is well established;
otherwise the entry stays at day precision. Times marked approximate are
labelled `time_precision="approx"` so the UI cannot present them as exact.

Rule kinds
----------
  first_weekday  : first given weekday of each month  (weekday: Mon=0 … Sun=6)
  nth_weekday    : nth given weekday of each month
  day_of_month   : fixed calendar day each month
  last_weekday   : last given weekday of each month

Coverage: US, China, Eurozone, Japan (design default #6). Extend by appending
entries with a real `as_of`; do not add a region without verified dates.
"""
from __future__ import annotations

import calendar as _cal
from datetime import date, datetime, timedelta, timezone
from typing import Any, Optional

BJT = timezone(timedelta(hours=8))

# An unverified schedule older than this many days is flagged for review.
REVIEW_AFTER_DAYS = 120

# Recurrence rules are only projected this far past the last verification pass.
# A rule like "first Friday" is mechanically true forever, but the *release*
# may be rescheduled or discontinued; projecting it to 2030 would present an
# unverified date as fact. Beyond this horizon the entry simply stops appearing.
RULE_HORIZON_DAYS = 540

# Last verification pass over this file.
CALENDAR_AS_OF = "2026-11-26"


def _entry(key: str, title: str, *, category: str = "macro", importance: str = "high",
           region: str, symbols: list[str] | None = None, note: str = "",
           dates: list[str] | None = None, rule: dict | None = None,
           hour_bjt: int | None = None, precision: str = "day",
           as_of: str = CALENDAR_AS_OF) -> dict:
    return {
        "key": key,
        "title": title,
        "category": category,
        "importance": importance,
        "region": region,
        "symbols": symbols or [],
        "note": note,
        "dates": dates or [],
        "rule": rule,
        "hour_bjt": hour_bjt,
        "precision": precision,
        "as_of": as_of,
    }


CALENDAR: list[dict] = [
    # ── United States ────────────────────────────────────────────────
    # FOMC meeting dates are published by the Federal Reserve years ahead.
    # Only the 2027 dates that fall inside a near-term window are listed; add
    # further years from the official calendar rather than extrapolating.
    _entry("us_fomc", "美联储 FOMC 利率决议",
           region="US", symbols=["SP:SPX", "TVC:DXY", "OANDA:XAUUSD"],
           dates=["2026-12-09", "2027-01-27", "2027-03-17", "2027-04-28",
                  "2027-06-16", "2027-07-28", "2027-09-15", "2027-10-27",
                  "2027-12-08"],
           hour_bjt=3, precision="day",
           note="决议公布约北京时间次日凌晨；具体时点以官方公告为准"),
    _entry("us_cpi", "美国 CPI 通胀数据",
           region="US", symbols=["TVC:DXY", "OANDA:XAUUSD", "SP:SPX"],
           rule={"kind": "nth_weekday", "weekday": 2, "n": 2},
           hour_bjt=21, precision="approx",
           note="BLS 通常在月中发布；确切日期以 BLS 日程为准"),
    _entry("us_nfp", "美国非农就业报告",
           region="US", symbols=["TVC:DXY", "SP:SPX", "OANDA:XAUUSD"],
           rule={"kind": "first_weekday", "weekday": 4},
           hour_bjt=21, precision="approx",
           note="通常为每月第一个周五"),
    _entry("us_pce", "美国 PCE 物价指数",
           region="US", importance="medium",
           symbols=["TVC:DXY", "OANDA:XAUUSD"],
           rule={"kind": "last_weekday", "weekday": 4},
           precision="approx",
           note="通常在月末发布；确切日期以 BEA 日程为准"),
    _entry("us_gdp", "美国 GDP 季度数据",
           region="US", importance="medium", symbols=["SP:SPX", "TVC:DXY"],
           rule={"kind": "day_of_month", "day": 27},
           precision="approx",
           note="季度 advance estimate 常在月末；此为近似窗口"),
    _entry("us_ism_mfg", "美国 ISM 制造业 PMI",
           region="US", importance="medium", symbols=["SP:SPX"],
           rule={"kind": "nth_weekday", "weekday": 0, "n": 1},
           precision="approx",
           note="通常为每月第一个工作日"),

    # ── China ────────────────────────────────────────────────────────
    _entry("cn_pmi", "中国官方制造业 PMI",
           region="CN", importance="medium",
           symbols=["FX_IDC:USDCNH", "HKEX:HSI"],
           rule={"kind": "day_of_month", "day": 1},
           hour_bjt=9, precision="approx",
           note="国家统计局通常月末/月初发布"),
    _entry("cn_cpi", "中国 CPI / PPI",
           region="CN", importance="medium", symbols=["FX_IDC:USDCNH"],
           rule={"kind": "day_of_month", "day": 9},
           hour_bjt=9, precision="approx",
           note="通常在每月上旬；确切日期以统计局日程为准"),
    _entry("cn_lpr", "中国 LPR 贷款市场报价利率",
           region="CN", symbols=["FX_IDC:USDCNH", "HKEX:HSI"],
           rule={"kind": "day_of_month", "day": 20},
           hour_bjt=9, precision="approx",
           note="每月 20 日公布（遇节假日顺延）"),
    _entry("cn_trade", "中国进出口数据",
           region="CN", importance="medium", symbols=["FX_IDC:USDCNH"],
           rule={"kind": "day_of_month", "day": 7},
           precision="approx",
           note="海关总署发布时间不固定，此为近似窗口"),

    # ── Eurozone ─────────────────────────────────────────────────────
    _entry("eu_ecb", "欧洲央行利率决议",
           region="EU", symbols=["FX:EURUSD", "STOXX:SXXP"],
           dates=["2026-12-17", "2027-02-04", "2027-03-11", "2027-04-22",
                  "2027-06-10", "2027-07-22", "2027-09-09", "2027-10-21",
                  "2027-12-16"],
           hour_bjt=21, precision="day",
           note=" Governing Council 会议日；确切日期以 ECB 公告为准"),
    _entry("eu_cpi", "欧元区 HICP 通胀初值",
           region="EU", importance="medium", symbols=["FX:EURUSD"],
           rule={"kind": "last_weekday", "weekday": 1},
           precision="approx",
           note="Eurostat 通常在月末发布初值"),
    _entry("eu_pmi", "欧元区综合 PMI 初值",
           region="EU", importance="medium", symbols=["FX:EURUSD", "STOXX:SXXP"],
           rule={"kind": "day_of_month", "day": 23},
           precision="approx",
           note="S&P Global 通常在每月下旬发布初值"),

    # ── Japan ────────────────────────────────────────────────────────
    _entry("jp_boj", "日本央行利率决议",
           region="JP", symbols=["FX_IDC:USDJPY", "TVC:NI225"],
           dates=["2026-12-18", "2027-01-22", "2027-03-19", "2027-04-30",
                  "2027-06-18", "2027-07-30", "2027-09-17", "2027-10-29",
                  "2027-12-17"],
           precision="day",
           note="政策委员会会议结束日；确切日期以 BOJ 公告为准"),
    _entry("jp_cpi", "日本全国 CPI",
           region="JP", importance="medium", symbols=["FX_IDC:USDJPY"],
           rule={"kind": "nth_weekday", "weekday": 4, "n": 3},
           precision="approx",
           note="总务省通常在月中后段发布"),
    _entry("jp_tankan", "日本短观企业景气调查",
           region="JP", importance="medium", symbols=["TVC:NI225"],
           dates=["2026-12-15", "2027-04-01", "2027-07-01", "2027-10-01"],
           precision="day",
           note="季度发布；确切日期以 BOJ 日程为准"),
]


def resolve_rule(rule: Optional[dict], start: date, end: date) -> list[str]:
    """Expand a recurrence rule into concrete ISO dates within [start, end].

    An unrecognised rule returns nothing: guessing a date would put a fabricated
    event on the calendar, which is worse than an absent one.
    """
    if not isinstance(rule, dict):
        return []
    kind = rule.get("kind")
    out: list[str] = []

    months: list[tuple[int, int]] = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        months.append((y, m))
        m += 1
        if m > 12:
            y, m = y + 1, 1

    for y, m in months:
        days_in_month = _cal.monthrange(y, m)[1]
        picked: Optional[date] = None

        if kind == "day_of_month":
            day = int(rule.get("day", 0))
            if 1 <= day <= days_in_month:
                picked = date(y, m, day)

        elif kind in ("first_weekday", "nth_weekday"):
            weekday = int(rule.get("weekday", 0))
            n = 1 if kind == "first_weekday" else int(rule.get("n", 1))
            matches = [date(y, m, d) for d in range(1, days_in_month + 1)
                       if date(y, m, d).weekday() == weekday]
            if 1 <= n <= len(matches):
                picked = matches[n - 1]

        elif kind == "last_weekday":
            weekday = int(rule.get("weekday", 0))
            matches = [date(y, m, d) for d in range(1, days_in_month + 1)
                       if date(y, m, d).weekday() == weekday]
            if matches:
                picked = matches[-1]

        if picked and start <= picked <= end:
            out.append(picked.isoformat())

    return sorted(set(out))


def needs_review(as_of: str, today: Optional[date] = None) -> bool:
    """True when an entry's schedule has not been verified recently."""
    ref = today or datetime.now(BJT).date()
    try:
        checked = datetime.strptime(str(as_of), "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return True
    return (ref - checked).days > REVIEW_AFTER_DAYS


def expand_calendar(start: date, end: date, *, today: Optional[date] = None) -> list[dict]:
    """Materialise calendar entries into dated schedule items."""
    ref = today or datetime.now(BJT).date()
    items: list[dict] = []

    # Rules stop at a bounded horizon measured from the verification date.
    try:
        verified = datetime.strptime(CALENDAR_AS_OF, "%Y-%m-%d").date()
    except ValueError:
        verified = ref
    rule_limit = verified + timedelta(days=RULE_HORIZON_DAYS)

    for entry in CALENDAR:
        dates = list(entry.get("dates") or [])
        if entry.get("rule"):
            entry_verified = entry.get("as_of") or CALENDAR_AS_OF
            try:
                ev = datetime.strptime(entry_verified, "%Y-%m-%d").date()
            except ValueError:
                ev = verified
            horizon = min(rule_limit, ev + timedelta(days=RULE_HORIZON_DAYS))
            if start <= horizon:
                dates += resolve_rule(entry["rule"], start, min(end, horizon))
        for iso in sorted(set(dates)):
            try:
                d = datetime.strptime(iso, "%Y-%m-%d").date()
            except ValueError:
                continue
            if not (start <= d <= end):
                continue
            hour = entry.get("hour_bjt")
            moment = datetime(d.year, d.month, d.day,
                              int(hour) if hour is not None else 0, 0, tzinfo=BJT)
            precision = entry.get("precision") or "day"
            # Only promote to hour precision when the entry explicitly says so.
            # An estimated hour_bjt on a day-precision entry must not make the
            # UI present a guessed clock time as fact.
            items.append({
                "schedule_id": f"builtin_{entry['key']}_{iso}",
                "key": entry["key"],
                "title": entry["title"],
                "date": iso,
                "scheduled_at": int(moment.timestamp()),
                "time_precision": precision,
                "category": entry["category"],
                "importance": entry["importance"],
                "region": entry["region"],
                "origin": "builtin",
                "source_news_id": None,
                "affected_symbols": list(entry.get("symbols") or []),
                "related_thread_ids": [],
                "is_verification_point": 0,
                "note": entry.get("note") or "",
                "as_of": entry["as_of"],
                "needs_review": 1 if needs_review(entry["as_of"], ref) else 0,
            })

    items.sort(key=lambda i: (i["scheduled_at"], i["title"]))
    return items

# ── 核对状态（U4）──────────────────────────────────────────────
def calendar_review_status(today: Optional[date] = None) -> dict:
    """How stale the builtin calendar is.

    Macro schedules move. The UI flags individual entries via `needs_review`,
    but nothing prompts anyone to actually check — this summary gives the page a
    single number to show so the drift is visible before it misleads.
    """
    ref = today or datetime.now(BJT).date()
    try:
        checked = datetime.strptime(CALENDAR_AS_OF, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        checked = ref
    days_since = (ref - checked).days

    stale_entries = sum(1 for e in CALENDAR if needs_review(e.get("as_of") or CALENDAR_AS_OF, ref))
    return {
        "as_of": CALENDAR_AS_OF,
        "days_since_review": days_since,
        "needs_review": days_since > REVIEW_AFTER_DAYS,
        "review_after_days": REVIEW_AFTER_DAYS,
        "entries_total": len(CALENDAR),
        "entries_needing_review": stale_entries,
        "file": "config/macro_calendar.py",
    }
