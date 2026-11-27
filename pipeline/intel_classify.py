"""Deterministic event classification (T1).

Covers the events that never reach narrative reasoning. Measured: only 40 of
1,169 events in a 48h window are selected for reasoning — the other 97% carry
real information (Canada payrolls, Brazil tariff response, Mexico central bank)
that would otherwise be discarded.

This layer is free and explainable: it maps obvious signals (market field,
keywords, symbol prefixes) to a topic and leaves anything ambiguous as None so
the LLM layer handles it. Guessing here would be worse than abstaining, because
a wrong deterministic label looks authoritative.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

TOPICS = (
    "macro_policy",     # CPI, GDP, PMI, employment, trade balance
    "central_bank",     # Fed, ECB, BoJ, rate decisions
    "corporate",        # earnings, M&A, guidance
    "crypto",           # tokens, chains, exchanges
    "commodity",        # oil, metals, agriculture, energy stocks
    "geopolitics",      # tariffs, sanctions, conflict
    "regulatory",       # filings, notices, enforcement
    "market_move",      # index/sector moves, recaps
    "technology",       # products, AI, semiconductors
    "other",
)

NATURES = ("fact", "expectation", "opinion", "recap", "notice")

REGIONS = ("US", "CN", "EU", "JP", "GLOBAL", "OTHER")

# ── keyword tables ──────────────────────────────────────────────────
_CENTRAL_BANK = re.compile(
    r"(\bfed\b|\bfomc\b|\becb\b|\bboj\b|\bbok\b|\bboe\b|\brba\b|\brbnz\b|"
    r"\bpboc\b|\bsnb\b|central bank|policy rate|interest rate|rate (hike|cut|decision)|"
    r"bank of (korea|japan|england|canada|mexico|brazil|india|russia|turkey|israel)|"
    r"美联储|央行|欧央行|日本央行|韩国央行|利率决议|加息|降息)",
    re.IGNORECASE,
)
_MACRO = re.compile(
    r"(\bcpi\b|\bpce\b|\bgdp\b|\bpmi\b|\bppi\b|nonfarm|payrolls|unemployment|"
    r"jobless|durable goods|retail sales|trade balance|inflation|deflation|"
    r"consumer confidence|housing starts|industrial production|hicp|flash (cpi|pmi|gdp)|\brpi\b|"
    r"通胀|非农|失业|零售|贸易帐|工业产出|消费者信心)",
    re.IGNORECASE,
)
_COMMODITY = re.compile(
    r"(\bcrude\b|\bbrent\b|\bwti\b|\bopec\b|natural gas|\bgold\b|\bsilver\b|\bcopper\b|"
    r"\balumin(i)?um\b|\bnickel\b|\bzinc\b|\bwheat\b|\bcorn\b|\bsoybean\b|\bcoffee\b|"
    r"\bsugar\b|\bcocoa\b|\bcattle\b|inventor(y|ies)|spr\b|barrel|"
    r"palm oil|gasoil|\blng\b|lithium|\biron ore\b|\brubber\b|"
    r"\bcotton\b|\bthermal coal\b|\bcobalt\b|\bmanganese\b|"
    r"\bplatinum\b|\bpalladium\b|\buranium\b|\bdiesel\b|\bgasoline\b|"
    r"原油|黄金|白银|铜|铝|镍|锌|小麦|玉米|大豆|库存|油价|棕榈油|铁矿石|锂|橡胶|棉花)",
    re.IGNORECASE,
)
_CRYPTO = re.compile(
    r"(\bbitcoin\b|\bbtc\b|\bethereum\b|\beth\b|\bsolana\b|\bxrp\b|stablecoin|"
    r"\bdefi\b|\bnft\b|blockchain|on-chain|whale|airdrop|\btoken\b|"
    r"比特币|以太坊|加密货币|链上|巨鲸|空投|代币)",
    re.IGNORECASE,
)
_GEOPOLITICS = re.compile(
    r"(tariff|sanction|trade war|embargo|export (ban|control)|geopolitic|"
    r"war\b|conflict|strike\b|attack|military|ceasefire|"
    r"关税|制裁|贸易战|地缘|冲突|袭击|停火)",
    re.IGNORECASE,
)
_REGULATORY = re.compile(
    r"(^reg\s*-|\bsec\b|\bcftc\b|\bfda\b|\bfiling\b|\bprobe\b|\bcharges?\b|"
    r"enforcement|antitrust|penalt(y|ies)|\bban(s|ned)?\b|licen[cs]e|compliance|"
    r"监管|处罚|立案|调查|牌照|合规)",
    re.IGNORECASE,
)
_TECHNOLOGY = re.compile(
    r"(\bai\b|artificial intelligence|semiconductor|chip|data cent(er|re)|"
    r"\bcloud\b|software|quantum|robot|"
    r"半导体|芯片|人工智能|算力)",
    re.IGNORECASE,
)
_CORPORATE = re.compile(
    r"(earnings|revenue|profit|guidance|merger|acquisition|takeover|buyback|"
    r"\bipo\b|quarterly|shareholder|dividend|"
    r"财报|营收|利润|并购|回购|上市)",
    re.IGNORECASE,
)
# Market-subject + movement verb, allowing a few words between them. Measured
# in production: the strict pattern below missed 100% of sampled recaps because
# wires write "Treasury Yields Rise in Shortened Trade", not "stocks rise".
_MARKET_SUBJECT = (
    r"(treasury yields?|bond yields?|yields?|stocks?|shares?|equities|"
    r"index(es)?|markets?|futures|dollar|euro|yen|yuan|pound|"
    r"currenc(y|ies)|bonds?)"
)
_MARKET_VERB = (
    r"(rise|rises|rose|rising|fall|falls|fell|falling|gain|gains|climb|climbs|"
    r"slip|slips|slid|surge|surges|drop|drops|tumble|tumbles|jump|jumps|"
    r"advance|advances|decline|declines|higher|lower|muted|steady|flat|"
    r"pause|pauses|rally|rallies|rebound|rebounds|retreat|retreats|"
    r"weaken|strengthen|set for|stay)"
)
_MARKET_LOOSE = re.compile(
    _MARKET_SUBJECT + r"\b[^.]{0,40}?\b" + _MARKET_VERB, re.IGNORECASE)

# "Shenzhen Composite Index Opens 0.4% Higher at ..." — the verb sits between
# the noun and the move, so the subject+verb rule above misses it entirely.
_INDEX_SESSION = re.compile(
    r"(index|composite|benchmark|average)\w*\s+"
    r"(opens?|closes?|ends?|finishes?|settles?)\s+", re.IGNORECASE)

# Debt issuance / borrowing plans are funding-market events; they are macro
# colour rather than a company story.
_FUNDING = re.compile(
    r"(debt supply|borrowing (need|plan|programme|program)|bond switch|"
    r"debt switch|bond issuance|debt issuance|syndication|"
    r"发债|举债|融资需求)", re.IGNORECASE)

_MARKET_MOVE = re.compile(
    r"(stocks? (rise|fall|climb|slip|sink|jump|tumble|rally)|"
    r"(index|benchmark)s? (rise|fall|gain|lose)|"
    r"\b(dow|nasdaq|s&p|ftse|nikkei|hang seng|taiex|kospi)\b|"
    r"(上涨|下跌|收涨|收跌|大涨|大跌|指数))",
    re.IGNORECASE,
)
_EXPECTATION = re.compile(
    r"(expect|forecast|project|outlook|seen (rising|falling)|likely|may\b|might\b|"
    r"analysts? (say|see)|预计|预期|有望|或将|可能)",
    re.IGNORECASE,
)
_OPINION = re.compile(
    r"(opinion|commentary|column|analysis:|takeaways|"
    r"观点|评论|解读|分析)",
    re.IGNORECASE,
)
_NOTICE = re.compile(
    r"(^reg\s*-|retirement|suspension|delisting|termination notice|"
    r"公告|停牌|退市|终止)",
    re.IGNORECASE,
)
_RECAP = re.compile(
    r"(\b(clos(e|es|ed)|end(s|ed)?|finish(es|ed)?|settle[sd]?)\s+(higher|lower|flat)|"
    r"\b(sinks?|sank|slides?|tumbles?|plunges?|soars?|surges?|jumps?|slips?|"
    r"climbs?|rall(y|ies|ied)|gains?|falls?|rises?|drops?|advances?|declines?)\b|"
    r"(up|down)\s+\d+(\.\d+)?\s*%|\d+(\.\d+)?\s*%\s*(higher|lower)|"
    r"收[涨跌]|涨\d|跌\d|大跌|大涨|暴跌|暴涨)",
    re.IGNORECASE,
)

# Symbol-market hints from the TradingView `market` field.
_MARKET_TOPIC = {
    "crypto": "crypto",
    "forex": "macro_policy",
    "economic": "macro_policy",
    "futures": "commodity",
}

_COUNTRY_SYMBOL = (
    (("NASDAQ:", "NYSE:", "AMEX:", "CBOE:", "CME:", "CME_MINI:", "COMEX:", "NYMEX:",
      "ICEUS:", "CBOT:", "OPRA:"), "US"),
    (("HKEX:", "SSE:", "SZSE:", "SHFE:", "DCE:", "CZCE:", "INE:"), "CN"),
    (("XETR:", "EURONEXT:", "FWB:", "LSE:", "BME:", "MIL:", "STOXX:"), "EU"),
    (("TSE:", "OSE:", "TOCOM:", "JPX:"), "JP"),
    (("NSE:", "BSE:", "KRX:", "KSE:", "TWSE:", "ASX:", "SGX:", "JSE:", "NZX:"), "OTHER"),
)
_COUNTRY_TITLE = (
    ("US", re.compile(r"(\bu\.?s\.?\b|united states|america|fed\b|treasury|washington)", re.I)),
    ("CN", re.compile(r"(china|chinese|beijing|yuan|renminbi|pbo c|中国|人民币|北京)", re.I)),
    ("EU", re.compile(r"(euro ?zone|euro area|ecb\b|germany|france|italy|spain|欧元区|德国|法国)", re.I)),
    ("JP", re.compile(r"(japan|japanese|boj\b|yen|tokyo|日本|日元)", re.I)),
)


def _title_of(event: dict) -> str:
    """Prefer whichever title is present; some events only carry one language."""
    for field in ("title_en", "title_zh", "title_norm"):
        value = str(event.get(field) or "").strip()
        if value:
            return value
    return ""


def classify_topic_deterministic(event: dict) -> Optional[str]:
    """Map obvious signals to a topic; return None when genuinely ambiguous."""
    title = _title_of(event)
    markets = event.get("markets") or []
    symbols = event.get("symbols") or []

    # Regulatory notices are unmistakable and would otherwise be misread as
    # corporate news, so they are checked before anything else.
    if _NOTICE.search(title):
        return "regulatory"
    if _CENTRAL_BANK.search(title):
        return "central_bank"
    if _GEOPOLITICS.search(title):
        return "geopolitics"
    if _REGULATORY.search(title):
        return "regulatory"
    if _CRYPTO.search(title) or "crypto" in markets:
        return "crypto"
    # A filing for a crypto-linked ETF is a crypto/regulatory event even though
    # the headline also matches market-move wording via the listing venue.
    if re.search(r"\bETF\b|\bETP\b", title, re.I) and _CRYPTO.search(title):
        return "crypto"
    if _COMMODITY.search(title) or ("futures" in markets and _COMMODITY.search(title)):
        return "commodity"
    if _MACRO.search(title):
        return "macro_policy"
    if _CORPORATE.search(title):
        return "corporate"
    if _TECHNOLOGY.search(title) and not _MARKET_MOVE.search(title):
        return "technology"
    if (_MARKET_MOVE.search(title) or _MARKET_LOOSE.search(title)
            or _INDEX_SESSION.search(title)):
        return "market_move"
    if _FUNDING.search(title):
        return "macro_policy"

    # Fall back to the declared market only when it maps cleanly.
    for market in markets:
        topic = _MARKET_TOPIC.get(str(market))
        if topic:
            return topic
    return None


def infer_region(event: dict) -> Optional[str]:
    """Infer region from symbol exchange prefixes, then title keywords."""
    for symbol in event.get("symbols") or []:
        text = str(symbol)
        for prefixes, region in _COUNTRY_SYMBOL:
            if text.startswith(prefixes):
                return region
    title = _title_of(event)
    for region, pattern in _COUNTRY_TITLE:
        if pattern.search(title):
            return region
    return None


def infer_nature(event: dict) -> str:
    title = _title_of(event)
    if _NOTICE.search(title):
        return "notice"
    if _RECAP.search(title):
        return "recap"
    if _EXPECTATION.search(title):
        return "expectation"
    if _OPINION.search(title):
        return "opinion"
    return "fact"


def classify_deterministic(event: dict) -> dict:
    """Full deterministic label. `gist` stays empty: prose is the LLM's job."""
    topic = classify_topic_deterministic(event)
    nature = infer_nature(event)
    region = infer_region(event)
    # Confidence reflects how decisive the signal was, not downstream importance.
    confidence = 1.0 if topic else 0.0
    if topic == "other":
        confidence = 0.4
    return {
        "event_id": str(event.get("event_id") or ""),
        "title": _title_of(event)[:200],
        "topic": topic or "",
        "region": region,
        "nature": nature,
        "gist": "",
        "confidence": confidence,
        "source": "deterministic",
        "model": None,
        "reuse_of": None,
        "similarity": None,
    }


def classify_batch_deterministic(events: Iterable[dict]) -> dict[str, dict]:
    """Classify what it can; omit the rest so the LLM layer picks them up."""
    out: dict[str, dict] = {}
    for event in events or []:
        label = classify_deterministic(event)
        if label["topic"]:
            out[label["event_id"]] = label
    return out

# ── 持久化（T1）────────────────────────────────────────────────
def save_labels(labels: dict[str, dict], *, run_id: str = "") -> int:
    """Upsert labels. Additive: never deletes, never rewrites a different event."""
    import json
    import sqlite3
    import time as _time

    from config import settings

    if not labels:
        return 0
    now = int(_time.time())
    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("BEGIN IMMEDIATE")
        for event_id, label in labels.items():
            conn.execute(
                """INSERT INTO intel_event_labels
                   (event_id, title, topic, region, nature, gist, confidence, source,
                    model, run_id, reuse_of, similarity, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(event_id) DO UPDATE SET
                     title=excluded.title,
                     topic=excluded.topic, region=excluded.region,
                     nature=excluded.nature, gist=excluded.gist,
                     confidence=excluded.confidence, source=excluded.source,
                     model=excluded.model, run_id=excluded.run_id,
                     reuse_of=excluded.reuse_of, similarity=excluded.similarity""",
                (event_id, label.get("title") or "", label.get("topic") or "other",
                 label.get("region"),
                 label.get("nature") or "fact", label.get("gist") or "",
                 float(label.get("confidence") or 0.0),
                 label.get("source") or "deterministic",
                 label.get("model"), run_id or label.get("run_id"),
                 label.get("reuse_of"), label.get("similarity"), now))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(labels)


def load_labels(event_ids: Iterable[str]) -> dict[str, dict]:
    """Read existing labels so known events are never re-classified."""
    import sqlite3

    from config import settings

    ids = [str(i) for i in (event_ids or []) if i]
    if not ids:
        return {}
    out: dict[str, dict] = {}
    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        for chunk_start in range(0, len(ids), 400):
            chunk = ids[chunk_start:chunk_start + 400]
            marks = ",".join("?" for _ in chunk)
            for row in conn.execute(
                    f"SELECT * FROM intel_event_labels WHERE event_id IN ({marks})", chunk):
                out[str(row["event_id"])] = dict(row)
    except sqlite3.Error:
        return {}
    finally:
        conn.close()
    return out


def topic_summary(labels: dict[str, dict]) -> list[dict]:
    """Per-topic counts for the distribution view, high volume first."""
    counts: dict[str, int] = {}
    for label in labels.values():
        topic = label.get("topic") or "other"
        counts[topic] = counts.get(topic, 0) + 1
    total = sum(counts.values()) or 1
    return [{"topic": t, "count": n, "share": round(n / total, 4)}
            for t, n in sorted(counts.items(), key=lambda kv: -kv[1])]


# ── 统一入口（T2）──────────────────────────────────────────────
def load_history_labels(limit: int = 4000) -> list[dict]:
    """Recent labels used as retrieval candidates (titles + verdicts)."""
    import sqlite3
    import time as _time

    from config import settings

    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT l.event_id, l.topic, l.region, l.nature, l.gist, l.confidence,
                      l.created_at
               FROM intel_event_labels l
               ORDER BY l.created_at DESC LIMIT ?""", (int(limit),)).fetchall()
        out = [dict(r) for r in rows]
    except sqlite3.Error:
        return []
    finally:
        conn.close()
    return out


def classify_all(events: Iterable[dict], *, run_id: str = "",
                 use_llm: bool = True, batch_size: int = 80,
                 use_retrieval: bool = True,
                 history: Optional[list[dict]] = None) -> dict[str, dict]:
    """Deterministic → RAG cache → LLM for the remainder.

    Idempotent by construction: an event already in `intel_event_labels` is never
    classified again, so repeated runs only pay for genuinely new events.
    """
    import time as _time

    events = [e for e in (events or []) if e.get("event_id")]
    ids = [str(e["event_id"]) for e in events]

    existing = load_labels(ids)
    fresh = [e for e in events if str(e["event_id"]) not in existing]

    produced: dict[str, dict] = dict(classify_batch_deterministic(fresh))

    remaining = [e for e in fresh if str(e["event_id"]) not in produced]

    # RAG: reuse high-similarity historical labels instead of paying the model.
    if use_retrieval and remaining:
        from pipeline.intel_retrieval import retrieve_batch

        pool = history if history is not None else load_history_labels()
        now = int(_time.time())
        found = retrieve_batch(remaining, pool, now=now) if pool else {
            "cache": {}, "anchors": {}, "pending": [str(e["event_id"]) for e in remaining]}
        for event_id, cached in (found.get("cache") or {}).items():
            produced[event_id] = {
                "event_id": event_id,
                "topic": cached["topic"],
                "region": cached.get("region"),
                "nature": cached.get("nature") or "fact",
                "gist": cached.get("gist") or "",
                "confidence": 0.7,
                "source": "rag_cache",
                "model": None,
                "reuse_of": cached.get("reuse_of"),
                "similarity": cached.get("similarity"),
            }
        pending_ids = set(found.get("pending") or [])
        remaining = [e for e in remaining if str(e["event_id"]) in pending_ids]

    if use_llm and remaining:
        from pipeline.intel_classify_llm import classify_with_llm

        produced.update(classify_with_llm(
            remaining, existing=existing, batch_size=batch_size, run_id=run_id))

    if produced:
        save_labels(produced, run_id=run_id)
    return produced
