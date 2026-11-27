"""LLM batch classification and gist extraction (T2).

Only the events the deterministic layer could not classify reach this module
(measured: ~30% of events). They are sent in batches of headlines only — no
bodies — because classification needs to know *what* the story is about, not
every detail.

Failure policy: a failed batch loses only that batch. Classification is
supplementary, and half a table of labels is more useful than none.
"""
from __future__ import annotations

import json
from typing import Iterable, Optional

from core import qianwen_client
from pipeline.intel_classify import NATURES, REGIONS, TOPICS

DEFAULT_BATCH_SIZE = 80
MAX_GIST_CHARS = 40


def _topic_list() -> str:
    return ", ".join(TOPICS)


def _region_list() -> str:
    return ", ".join(REGIONS)


def build_classify_prompt(events: list[dict]) -> str:
    lines = []
    for event in events:
        title = str(event.get("title_en") or event.get("title_zh") or "").strip()
        markets = ",".join(event.get("markets") or []) or "-"
        lines.append(f"- [id={event.get('event_id')}] [{markets}] {title}")

    return (
        "你是新闻分类员。为下列每条新闻事件标注类别与一句话提炼。\n\n"
        f"topic 只能取：{_topic_list()}\n"
        f"region 只能取：{_region_list()} 或 null\n"
        f"nature 只能取：{', '.join(NATURES)}\n\n"
        "gist 规则：\n"
        f"1. 不超过 {MAX_GIST_CHARS} 字，说清「谁做了什么、结果如何」。\n"
        "2. 只写标题里已有的事实，**不要**补充推断或猜测。\n"
        "3. 数字必须与原文一致，不要四舍五入或改写。\n"
        "4. 主体不清时留空或写「某公司」，不要编造具体公司名。\n"
        "5. 禁用「或将」「有望」这类预测词——这是分类不是预测。\n\n"
        "只输出 JSON，无 markdown 围栏：\n"
        '{"labels":[{"event_id":"原样回填","topic":"...","region":"...|null",'
        '"nature":"...","gist":"..."}]}\n\n'
        "事件列表：\n" + "\n".join(lines)
    )


def parse_labels(payload: object, *, known_ids: set[str]) -> dict[str, dict]:
    """Validate a model reply; drop anything that does not fit the contract."""
    items = payload.get("labels") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return {}

    out: dict[str, dict] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        event_id = str(item.get("event_id") or "")
        if event_id not in known_ids:
            continue        # never invent labels for events we did not send
        topic = str(item.get("topic") or "").strip()
        if topic not in TOPICS:
            continue        # an unknown topic would silently pollute the taxonomy
        nature = str(item.get("nature") or "").strip()
        if nature not in NATURES:
            nature = "fact"
        region = item.get("region")
        region = str(region).strip() if region else None
        if region not in REGIONS:
            region = None
        gist = str(item.get("gist") or "").strip()
        if len(gist) > MAX_GIST_CHARS * 1.5:
            gist = gist[:MAX_GIST_CHARS] + "…"

        out[event_id] = {
            "event_id": event_id,
            "title": str(item.get("title") or "")[:200],
            "topic": topic,
            "region": region,
            "nature": nature,
            "gist": gist,
            "confidence": 0.8,
            "source": "llm",
            "model": None,
            "reuse_of": None,
            "similarity": None,
        }
    return out


def _chunks(items: list[dict], size: int) -> Iterable[list[dict]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


def classify_with_llm(events: Iterable[dict], *,
                      existing: Optional[dict] = None,
                      batch_size: int = DEFAULT_BATCH_SIZE,
                      model: Optional[str] = None,
                      run_id: str = "") -> dict[str, dict]:
    """Classify unclassified events. Returns only newly produced labels."""
    pending = [e for e in (events or [])
               if str(e.get("event_id") or "") and
               str(e.get("event_id")) not in (existing or {})]
    if not pending:
        return {}

    pending_ids = {str(e["event_id"]) for e in pending}
    produced: dict[str, dict] = {}

    for batch in _chunks(pending, max(1, int(batch_size))):
        if not batch:
            continue
        try:
            reply = qianwen_client.complete(
                [{"role": "user", "content": build_classify_prompt(batch)}],
                # Thinking and answer SHARE this budget. 100 events produced an
                # empty answer at 8000 (thinking consumed all of it), so the
                # budget scales with batch size and keeps a wide margin.
                model=model, max_tokens=max(8000, 400 * len(batch) + 8000),
                reasoning_effort="low", timeout=600,
            )
            payload = qianwen_client.extract_json(reply["content"])
        except qianwen_client.QianwenError:
            # One bad batch must not cost the others their labels.
            continue
        if not isinstance(payload, dict) or not payload.get("labels"):
            # An empty reply usually means the budget ran out mid-thought.
            # Retry once with half the batch before giving up on it.
            if len(batch) > 10:
                half = len(batch) // 2
                try:
                    reply = qianwen_client.complete(
                        [{"role": "user", "content": build_classify_prompt(batch[:half])}],
                        model=model, max_tokens=max(8000, 400 * half + 8000),
                        reasoning_effort="low", timeout=600,
                    )
                    payload = qianwen_client.extract_json(reply["content"])
                except qianwen_client.QianwenError:
                    continue
            else:
                continue

        parsed = parse_labels(payload, known_ids=pending_ids)
        # The model only sees ids; attach the real title from the batch we sent.
        batch_titles = {str(e.get("event_id")): str(e.get("title_en") or e.get("title_zh") or "")
                        for e in batch}
        for label in parsed.values():
            label["model"] = reply.get("model")
            label["run_id"] = run_id or None
            if not label.get("title"):
                label["title"] = batch_titles.get(label["event_id"], "")[:200]
        produced.update(parsed)

    return produced