"""RAG retrieval over historical event labels (T3).

Measured thresholds drive every constant here:

  * 0.90 — cache a historical label directly. Below this, false matches appear:
    "US Dollar Slips After Data" vs "Correction to Dollar Market Talk" scored
    0.75 and are *different* events.
  * 0.60 — floor for a few-shot anchor. Here the neighbour informs the label
    without dictating it.

Honest expectation: direct cache hits are only ~4-5%. The value is consistency —
32% of events can be classified with a neighbour as reference, which stops the
same kind of event from flipping between "central_bank" and "macro_policy".
"""
from __future__ import annotations

from typing import Iterable, Optional

from pipeline.intel_events import title_similarity

CACHE_THRESHOLD = 0.90
ANCHOR_FLOOR = 0.60
MIN_CONFIDENCE_TO_CACHE = 0.70
STALE_AFTER_DAYS = 90
DEFAULT_MAX_ANCHORS = 3


def should_cache(similarity: float, *, confidence: Optional[float] = None,
                 created_at: Optional[int] = None, now: Optional[int] = None) -> bool:
    """Whether a historical label may be reused verbatim."""
    if not similarity or similarity < CACHE_THRESHOLD:
        return False
    if confidence is not None and confidence < MIN_CONFIDENCE_TO_CACHE:
        return False
    if created_at is not None and now is not None:
        if (now - int(created_at)) / 86400.0 > STALE_AFTER_DAYS:
            return False
    return True


def _title(item: dict) -> str:
    for field in ("title", "title_en", "title_zh"):
        value = str(item.get(field) or "").strip()
        if value:
            return value
    return ""


def retrieve(event: dict, history: Iterable[dict], *, now: Optional[int] = None,
             max_anchors: int = DEFAULT_MAX_ANCHORS) -> dict:
    """Find the best historical match for one event.

    Returns {"cache": label-or-None, "anchors": [..]}.
    """
    event_id = str(event.get("event_id") or "")
    title = _title(event)
    scored: list[tuple[float, dict]] = []
    for item in history or []:
        if str(item.get("event_id") or "") == event_id:
            continue                      # never retrieve an event against itself
        other = _title(item)
        if not title or not other:
            continue
        score = title_similarity(title, other)
        if score >= ANCHOR_FLOOR:
            scored.append((score, item))

    scored.sort(key=lambda pair: -pair[0])

    cache = None
    for score, item in scored:
        if should_cache(score, confidence=float(item.get("confidence") or 1.0),
                        created_at=item.get("created_at"), now=now):
            topic = item.get("topic")
            if not topic:
                continue
            cache = {
                "topic": topic,
                "region": item.get("region"),
                "nature": item.get("nature") or "fact",
                "gist": item.get("gist") or "",
                "confidence": float(item.get("confidence") or 1.0),
                "reuse_of": str(item.get("event_id") or ""),
                "similarity": round(score, 4),
            }
            break

    anchors = []
    for score, item in scored[:max(0, int(max_anchors))]:
        if cache is not None and score >= CACHE_THRESHOLD:
            continue                      # already reused; no need to anchor
        anchors.append({
            "event_id": str(item.get("event_id") or ""),
            "title": _title(item)[:80],
            "topic": item.get("topic"),
            "gist": item.get("gist") or "",
            "similarity": round(score, 4),
        })

    return {"cache": cache, "anchors": anchors}


def retrieve_batch(events: Iterable[dict], history: Iterable[dict], *,
                   now: Optional[int] = None,
                   max_anchors: int = DEFAULT_MAX_ANCHORS) -> dict:
    """Split events into cached / anchored / pending for the LLM stage."""
    history = list(history or [])
    cache: dict[str, dict] = {}
    anchors: dict[str, list[dict]] = {}
    pending: list[str] = []

    for event in events or []:
        event_id = str(event.get("event_id") or "")
        if not event_id:
            continue
        result = retrieve(event, history, now=now, max_anchors=max_anchors)
        if result["cache"]:
            cache[event_id] = result["cache"]
        else:
            pending.append(event_id)
            if result["anchors"]:
                anchors[event_id] = result["anchors"]

    return {"cache": cache, "anchors": anchors, "pending": pending}


def format_anchors(anchors: Iterable[dict]) -> str:
    """Render anchors for a classification prompt."""
    rows = []
    for anchor in anchors or []:
        rows.append(
            f"- {anchor.get('topic')} | {anchor.get('gist') or ''} | "
            f"参考标题: {anchor.get('title') or ''}")
    return "\n".join(rows)