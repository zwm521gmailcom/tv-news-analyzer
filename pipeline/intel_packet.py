"""Immutable task packet for one intelligence reasoning run (P2).

The packet is the audit boundary: it fixes the evidence, the cutoff and the
prior thread context, and hashes them. Because it is written to disk before any
model call, a bad result can be replayed against the exact same input without
re-fetching news.

Timestamp rule inherited from AGENTS.md §3.2: every news line carries an
absolute time AND a relative age, so a number in the text stays anchored to the
moment it was reported rather than being read as "current".
"""
from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone

from pipeline.intel_events import truncate_body
from typing import Any, Iterable

BJT = timezone(timedelta(hours=8))
PROTOCOL = "tv-news-intel-task/v1"
SCHEMA_VERSION = "1"
PROMPT_VERSION = "1"


def _json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("intel task packet contains a non-finite number")
        return value
    if value is None or isinstance(value, (str, int, bool)):
        return value
    return str(value)


def _canonical(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"intel task packet is not JSON-safe: {exc}") from exc


def format_news(news: Iterable[dict], cutoff: int) -> str:
    """Render evidence lines with absolute + relative timestamps."""
    lines = []
    rows = sorted(news or [], key=lambda r: (-int(r.get("published") or 0), str(r.get("id") or "")))
    for row in rows:
        published = int(row.get("published") or 0)
        absolute = datetime.fromtimestamp(published, BJT).strftime("%Y-%m-%d %H:%M")
        age_hours = max(0.0, (int(cutoff) - published) / 3600.0)
        provider = str(row.get("provider") or "unknown")
        market = str(row.get("market") or "unknown")
        title = str(row.get("title") or "").strip()
        # A single wire report can run 4k+ characters. Past the lead, the extra
        # prose repeats what other members of the same event already said, so it
        # is capped here — this is the last place before the text reaches the model.
        body = truncate_body(str(row.get("story_body") or "").strip())
        lines.append(
            f"- [{absolute} · {age_hours:.1f}小时前 · ts={published}] "
            f"[{provider}/{market}] [id={row.get('id')}] {title}"
            + (f"\n  摘要: {body}" if body else "")
        )
    return "\n".join(lines)


def build_task_packet(*, run_id: str, business_date: str, input_cutoff: int,
                      news: list[dict] | None = None,
                      events: list[dict] | None = None,
                      thread_history: list[dict] | None = None,
                      data_gap: dict | None = None,
                      panorama: Optional[dict] = None,
                      model: str = "deepseek-v4.1-flash-1017",
                      reasoning_effort: str = "high",
                      schema_version: str = SCHEMA_VERSION,
                      prompt_version: str = PROMPT_VERSION) -> dict:
    """Build a deterministic packet plus its SHA-256 hash."""
    cutoff = int(input_cutoff)
    clean_news = _json_safe(sorted(copy.deepcopy(news or []),
                                   key=lambda r: str(r.get("id") or "")))
    clean_events = _json_safe(sorted(copy.deepcopy(events or []),
                                     key=lambda e: (-float(e.get("score") or 0),
                                                    str(e.get("event_id") or ""))))
    # Thread history is ordered by the NEWS timeline, not by when the model wrote
    # it (AGENTS.md §3.3): a prior insight covers a news window, so its relevance
    # follows that window.
    clean_threads = _json_safe(sorted(copy.deepcopy(thread_history or []),
                                      key=lambda t: (-int(t.get("last_news_at") or
                                                          t.get("updated_at") or 0),
                                                     str(t.get("thread_id") or ""))))
    gap = _json_safe(copy.deepcopy(data_gap or {
        "has_news": False, "is_stale": True, "gap_hours": None,
        "newest_news_at": None, "coverage_gaps": [], "note": "no evidence supplied",
    }))

    packet = {
        "protocol": PROTOCOL,
        "schema_version": str(schema_version),
        "prompt_version": str(prompt_version),
        "run_id": str(run_id),
        "business_date": str(business_date),
        "input_cutoff": cutoff,
        "model": str(model),
        "reasoning_effort": str(reasoning_effort),
        "news": clean_news,
        "news_text": format_news(clean_news, cutoff),
        "events": clean_events,
        "thread_history": clean_threads,
        "data_gap": gap,
    }
    if panorama:
        packet["panorama"] = _json_safe(copy.deepcopy(panorama))
    packet["input_hash"] = hashlib.sha256(_canonical(packet).encode("utf-8")).hexdigest()
    return packet