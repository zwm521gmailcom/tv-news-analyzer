"""Classified-events panorama for the reasoning prompt (T5).

Reasoning used to see only the top 40 events out of ~1,450 — 3% of the day. The
panorama restores context: how the day is distributed across topics, plus a few
representative gists per topic. It is cheap (a few thousand tokens) because it
sends one-line gists, never bodies.

This does not replace the deep evidence bundle; it sits alongside it so the
model knows what else is happening while it reasons about the loudest stories.
"""
from __future__ import annotations

from typing import Iterable, Optional

TOPIC_ZH = {
    "crypto": "加密",
    "market_move": "行情",
    "commodity": "商品",
    "macro_policy": "宏观",
    "central_bank": "央行",
    "geopolitics": "地缘",
    "corporate": "公司",
    "technology": "科技",
    "regulatory": "监管",
    "other": "其他",
}

DEFAULT_PER_TOPIC = 4


def topic_zh(topic: str) -> str:
    return TOPIC_ZH.get(str(topic or ""), str(topic or "其他"))


def build_panorama(labels: Iterable[dict], *, per_topic: int = DEFAULT_PER_TOPIC) -> dict:
    """Aggregate labels into per-topic counts and representative samples."""
    grouped: dict[str, list[dict]] = {}
    total = 0
    for label in labels or []:
        topic = str(label.get("topic") or "other")
        grouped.setdefault(topic, []).append(label)
        total += 1

    topics = []
    for topic, items in grouped.items():
        # Samples need prose to be useful; a label without a gist adds nothing.
        with_gist = [i for i in items if str(i.get("gist") or "").strip()]
        samples = [{"gist": str(i["gist"]).strip(), "title": str(i.get("title") or "")}
                   for i in with_gist[:max(0, int(per_topic))]]
        topics.append({"topic": topic, "label": topic_zh(topic),
                       "count": len(items), "samples": samples})

    topics.sort(key=lambda t: (-t["count"], t["topic"]))
    return {"total": total, "topics": topics}


def render_panorama(panorama: Optional[dict], *, max_topics: int = 8) -> str:
    """Compact text block for the prompt; empty string when there is nothing."""
    if not panorama or not panorama.get("topics"):
        return ""

    lines = [f"今日共 {panorama.get('total', 0)} 个已分类事件，主题分布与代表事件："]
    for topic in panorama["topics"][:max_topics]:
        head = f"\n[{topic['label']}] {topic['count']} 条"
        lines.append(head)
        for sample in topic.get("samples") or []:
            gist = sample.get("gist") or ""
            if gist:
                lines.append(f"  - {gist}")
    return "\n".join(lines)

# ── 话题日快照（T6）──────────────────────────────────────────────
def write_daily_snapshot(day: str, *, created_at: Optional[int] = None) -> dict:
    """Persist per-topic counts for one day. Idempotent via PRIMARY KEY."""
    import sqlite3
    import time as _time

    from config import settings

    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            "SELECT topic, COUNT(*) FROM intel_event_labels GROUP BY topic").fetchall()
        now = int(created_at if created_at is not None else _time.time())
        for topic, count in rows:
            conn.execute(
                """INSERT INTO intel_topic_daily (day, topic, event_count, created_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT(day, topic) DO UPDATE SET
                     event_count=excluded.event_count, created_at=excluded.created_at""",
                (str(day), str(topic), int(count), now))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"ok": True, "day": day, "topics": len(rows)}


def load_topic_history(days: int = 7) -> list[dict]:
    """Recent snapshots, newest day first."""
    import sqlite3

    from config import settings

    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT day, topic, event_count FROM intel_topic_daily
               WHERE day IN (SELECT DISTINCT day FROM intel_topic_daily
                             ORDER BY day DESC LIMIT ?)
               ORDER BY day DESC, event_count DESC""", (max(1, int(days)),)).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.Error:
        return []
    finally:
        conn.close()
