"""Topic digest: "roughly what is happening in each topic" (定时话题简介).

The stacked topic cards were hard to scan, so the page now also shows a written
digest refreshed on the classification cadence.

Design constraint found by measurement — gist coverage is extremely uneven:

| topic        | events | with gist |
|--------------|--------|-----------|
| crypto       | 410    | 3%        |
| central_bank | 132    | 6%        |
| commodity    | 230    | 22%       |

Rule-classified events (the majority, and the highest-volume topics) have no
gist at all. A digest assembled from gists would therefore be empty for exactly
the topics people look at most. So the model is fed **titles**, falling back to
gists only when present.
"""
from __future__ import annotations

import json
import time
from typing import Iterable, Optional

from core import qianwen_client

DEFAULT_PER_TOPIC = 12
MAX_POINTS = 5
STATE_LAST_AT = "intel_digest_last_at"
STATE_LAST_STATUS = "intel_digest_last_status"
STATE_LAST_ERROR = "intel_digest_last_error"

TOPIC_ZH = {
    "crypto": "加密", "market_move": "行情", "commodity": "商品",
    "macro_policy": "宏观", "central_bank": "央行", "geopolitics": "地缘",
    "corporate": "公司", "technology": "科技", "regulatory": "监管", "other": "其他",
}


def collect_topic_samples(labels: Iterable[dict],
                          per_topic: int = DEFAULT_PER_TOPIC) -> dict[str, list[dict]]:
    """Group recent events per topic as short readable lines.

    Prefers the gist when one exists, otherwise the original title — many
    topics have no gist at all, and dropping them would hide the busiest ones.
    """
    grouped: dict[str, list[dict]] = {}
    counts: dict[str, int] = {}
    for label in labels or []:
        topic = str(label.get("topic") or "").strip()
        if not topic:
            continue
        text = str(label.get("gist") or "").strip() or str(label.get("title") or "").strip()
        if not text:
            continue
        counts[topic] = counts.get(topic, 0) + 1
        bucket = grouped.setdefault(topic, [])
        if len(bucket) < per_topic:
            bucket.append({"text": text})

    # Record true counts so the digest can state how much it is summarising.
    for topic, items in grouped.items():
        for item in items:
            item["topic_total"] = counts[topic]
    return grouped


def build_digest_prompt(samples: dict[str, list[dict]]) -> str:
    lines = []
    for topic, items in samples.items():
        lines.append(f"\n[{topic}]")
        for item in items:
            lines.append(f"  - {item['text']}")
    return (
        "你是市场情报编辑。按话题归纳下列新闻，让读者一眼看出每类大致在发生什么。\n\n"
        "规则：\n"
        "1. headline 一句话（不超过 30 字），说清该类的主线，不是罗列。\n"
        "2. points 给 2-4 条要点，每条不超过 25 字，只写下列新闻里已有的事实。\n"
        "3. **不要**编造未出现的信息，不要给投资建议或价格预测。\n"
        "4. 若某类新闻彼此无关，headline 就概括其共同特征（如「多为交易所公告」）。\n\n"
        "只输出 JSON，无 markdown 围栏：\n"
        '{"digests":[{"topic":"话题key","headline":"...","points":["...","..."]}]}\n'
        + "\n".join(lines)
    )


def parse_digests(payload: object, *, known_topics: set[str]) -> dict[str, dict]:
    items = payload.get("digests") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return {}

    out: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        topic = str(item.get("topic") or "").strip()
        if topic not in known_topics:
            continue
        headline = str(item.get("headline") or "").strip()
        if not headline:
            continue
        raw_points = item.get("points")
        points = []
        if isinstance(raw_points, list):
            for p in raw_points:
                text = str(p or "").strip()
                if text:
                    points.append(text)
                if len(points) >= MAX_POINTS:
                    break
        out[topic] = {"headline": headline, "points": points}
    return out


def save_digests(window_hours: int, digests: dict[str, dict], *,
                 model: Optional[str] = None) -> int:
    import sqlite3

    if not digests:
        return 0
    now = int(time.time())
    conn = sqlite3.connect(__import__("config").settings.DB_PATH, timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("BEGIN IMMEDIATE")
        for topic, d in digests.items():
            conn.execute(
                """INSERT INTO intel_topic_digest
                   (window_hours, topic, headline, points, event_count, generated_at, model)
                   VALUES (?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT(window_hours, topic) DO UPDATE SET
                     headline=excluded.headline, points=excluded.points,
                     event_count=excluded.event_count, generated_at=excluded.generated_at,
                     model=excluded.model""",
                (int(window_hours), topic, d["headline"],
                 json.dumps(d.get("points") or [], ensure_ascii=False),
                 int(d.get("event_count") or 0), now, model))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return len(digests)


def load_digests(window_hours: int) -> dict[str, dict]:
    import sqlite3

    from config import settings

    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT topic, headline, points, event_count, generated_at, model
               FROM intel_topic_digest WHERE window_hours = ?
               ORDER BY event_count DESC""", (int(window_hours),)).fetchall()
    except sqlite3.Error:
        return {}
    finally:
        conn.close()

    out = {}
    for r in rows:
        item = dict(r)
        try:
            item["points"] = json.loads(item.get("points") or "[]")
        except (TypeError, ValueError):
            item["points"] = []
        out[str(item["topic"])] = item
    return out


def _save_state(key: str, value: str) -> None:
    import sqlite3

    from config import settings

    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute(
            """INSERT INTO system_state (key, value, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value=excluded.value,
                                              updated_at=excluded.updated_at""",
            (key, str(value), int(time.time())))
        conn.commit()
    finally:
        conn.close()


def generate_once(*, window_hours: float = 6) -> dict:
    """Build and persist a digest for one window. Failure is contained."""
    import sqlite3

    from config import settings

    cutoff = int(time.time())
    try:
        conn = sqlite3.connect(settings.DB_PATH, timeout=15)
        try:
            conn.row_factory = sqlite3.Row
            labels = [dict(r) for r in conn.execute(
                """SELECT topic, title, gist FROM intel_event_labels
                   WHERE created_at > ? ORDER BY created_at DESC LIMIT 3000""",
                (cutoff - int(float(window_hours) * 3600),))]
        finally:
            conn.close()

        samples = collect_topic_samples(labels)
        if not samples:
            _save_state(STATE_LAST_AT, str(cutoff))
            _save_state(STATE_LAST_STATUS, "ok")
            _save_state(STATE_LAST_ERROR, "")
            return {"ok": True, "topics": 0, "window_hours": window_hours}

        reply = qianwen_client.complete(
            [{"role": "user", "content": build_digest_prompt(samples)}],
            max_tokens=8000, reasoning_effort="low", timeout=300,
        )
        parsed = parse_digests(qianwen_client.extract_json(reply["content"]),
                               known_topics=set(samples))
        totals = {t: (items[0].get("topic_total") if items else 0)
                  for t, items in samples.items()}
        for topic, d in parsed.items():
            d["event_count"] = int(totals.get(topic) or 0)

        saved = save_digests(int(window_hours), parsed, model=reply.get("model"))
        _save_state(STATE_LAST_AT, str(cutoff))
        _save_state(STATE_LAST_STATUS, "ok")
        _save_state(STATE_LAST_ERROR, "")
        return {"ok": True, "topics": saved, "window_hours": window_hours}
    except Exception as exc:                      # noqa: BLE001 — contained by design
        message = f"{type(exc).__name__}: {exc}"
        _save_state(STATE_LAST_AT, str(cutoff))
        _save_state(STATE_LAST_STATUS, "fail")
        _save_state(STATE_LAST_ERROR, message[:500])
        return {"ok": False, "error": message, "topics": 0}