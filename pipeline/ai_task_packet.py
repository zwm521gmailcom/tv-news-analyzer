"""Build immutable, provider-neutral inputs for the Codex daily task."""

from __future__ import annotations

import copy
import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any


SHANGHAI = timezone(timedelta(hours=8))
PROTOCOL = "tv-news-ai-task/v1"


def _json_safe(value: Any) -> Any:
    """Return a JSON-safe copy without mutating rows from SQLite."""
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if isinstance(value, (str, int, bool)) or value is None:
        return value
    if isinstance(value, float):
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("AI task packet contains a non-finite number")
        return value
    # sqlite values should not normally reach here; stringify unusual adapters
    # rather than allowing an unserializable object into the packet.
    return str(value)


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValueError(f"AI task packet is not JSON-safe: {exc}") from exc


def _sort_rows(rows: Any, *keys: str) -> list[dict[str, Any]]:
    rows = rows or []
    copied = [_json_safe(dict(row)) if isinstance(row, dict) else _json_safe(row) for row in rows]
    if not keys:
        return copied
    return sorted(copied, key=lambda row: tuple(str(row.get(key, "")) for key in keys))


def _format_news(news: list[dict[str, Any]], cutoff: int) -> str:
    lines: list[str] = []
    for row in sorted(news, key=lambda item: (-int(item.get("published") or 0), str(item.get("id") or ""))):
        published = int(row.get("published") or 0)
        absolute = datetime.fromtimestamp(published, tz=SHANGHAI).strftime("%Y-%m-%d %H:%M")
        age_hours = max(0.0, (int(cutoff) - published) / 3600.0)
        relative = f"{age_hours:.1f}小时前"
        provider = str(row.get("provider") or "unknown")
        market = str(row.get("market") or "unknown")
        title = str(row.get("title") or "(untitled)").strip()
        summary = str(row.get("short_desc") or "").strip()
        lines.append(
            f"- [{absolute} · {relative} · ts={published}] [{provider}/{market}] {title}"
            + (f"\n  摘要: {summary}" if summary else "")
        )
    return "\n".join(lines)


def build_task_packet(
    *,
    run_id: str,
    job_type: str,
    business_date: str,
    input_cutoff: int,
    news: list[dict[str, Any]] | None = None,
    positions: list[dict[str, Any]] | None = None,
    decisions: list[dict[str, Any]] | None = None,
    trade_history: list[dict[str, Any]] | None = None,
    period_history: list[dict[str, Any]] | None = None,
    global_history: list[dict[str, Any]] | None = None,
    risk: dict[str, Any] | None = None,
    prices: dict[str, Any] | None = None,
    schema_version: str = "1",
    prompt_version: str = "1",
    strategy_version: str = "1",
    model: str = "gpt-5.6-luna",
    reasoning_effort: str = "high",
) -> dict[str, Any]:
    """Construct a deterministic input packet and its SHA-256 hash."""
    cutoff = int(input_cutoff)
    clean_news = _sort_rows(news, "id")
    clean_positions = _sort_rows(positions, "id", "ticker")
    clean_decisions = _sort_rows(decisions, "id", "ticker")
    clean_trade_history = _sort_rows(trade_history, "position_id", "ticker")
    clean_period_history = _sort_rows(period_history, "period", "period_end")
    clean_global_history = _sort_rows(global_history, "id", "generated_at")
    clean_risk = _json_safe(risk or {})
    clean_prices = _json_safe(prices or {})

    packet = {
        "protocol": PROTOCOL,
        "schema_version": str(schema_version),
        "prompt_version": str(prompt_version),
        "strategy_version": str(strategy_version),
        "run_id": str(run_id),
        "job_type": str(job_type),
        "business_date": str(business_date),
        "input_cutoff": cutoff,
        "model": str(model),
        "reasoning_effort": str(reasoning_effort),
        "news": clean_news,
        "news_text": _format_news(clean_news, cutoff),
        "positions": clean_positions,
        "decisions": clean_decisions,
        "trade_history": clean_trade_history,
        "period_history": clean_period_history,
        "global_history": clean_global_history,
        "history_context": {
            "period_insights": clean_period_history,
            "global_narrative": clean_global_history,
        },
        "risk": clean_risk,
        "prices": clean_prices,
    }
    canonical = _canonical_json(packet)
    packet["input_hash"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return packet

