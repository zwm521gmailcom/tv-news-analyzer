"""Prepare / reason / commit orchestration for one intelligence run (P2 Task 9).

Three separable steps, each writing artifacts under `data/intel_jobs/<run_id>/`:

    task.json     immutable evidence + input_hash (written by prepare)
    raw.json      the model's untouched response (written by reason, even on failure)
    result.json   parsed narrative JSON (written by reason on success)
    receipt.json  what was committed (written by commit)

Keeping every artifact means a bad run can be replayed against the exact same
input without re-fetching news, and a failed parse still leaves evidence of what
the model actually said.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sqlite3
import tempfile
import time
from pathlib import Path
from typing import Any, Optional

from config import settings
from core import qianwen_client
from pipeline.intel_events import build_events, detect_data_gap, select_evidence
from pipeline.intel_importer import IntelValidationError, import_narrative
from pipeline.intel_packet import build_task_packet
from pipeline.intel_panorama import build_panorama, render_panorama

JOB_TYPE = "intel_narrative"
NEWS_WINDOW_HOURS = 48
EVIDENCE_LIMIT = 40
THREAD_HISTORY_LIMIT = 6


def _task_root() -> Path:
    configured = getattr(settings, "INTEL_TASK_ROOT", "") or ""
    return Path(configured) if configured else Path(settings.BASE_DIR) / "data" / "intel_jobs"


def _run_dir(run_id: str) -> Path:
    return _task_root() / str(run_id)


def _atomic_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def _run_id(business_date: str, cutoff: int) -> str:
    basis = f"{JOB_TYPE}|{business_date}|{cutoff}"
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()[:32]


def _load_window(cutoff: int) -> list[dict]:
    since = cutoff - NEWS_WINDOW_HOURS * 3600
    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(
            """SELECT id, title, published, fetched_at, lang, market, urgency, provider,
                      symbols, story_body, sector, country, corp_activity, raw_json
               FROM raw_news WHERE published >= ? AND published <= ?
               ORDER BY published DESC""", (since, cutoff))]
    finally:
        conn.close()


def _thread_history(cutoff: int) -> list[dict]:
    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        rows = conn.execute(
            """SELECT thread_id, slug, title, status, summary, mechanism, updated_at
               FROM intel_threads WHERE updated_at <= ?
               ORDER BY updated_at DESC LIMIT ?""", (cutoff, THREAD_HISTORY_LIMIT)).fetchall()
        return [dict(r) for r in rows]
    except sqlite3.Error:
        return []
    finally:
        conn.close()



def _dedupe_evidence(rows: list[dict], selected: list[dict]) -> list[dict]:
    """One full body per selected event.

    An event may cite several reports of the same story (measured: 40 selected
    events expanded to 67 rows). Their leads differ but the bodies largely
    repeat, so sending all of them spends prompt tokens on duplicated text
    without adding signal. Every cited id is still kept as metadata — only the
    duplicated BODY is dropped: the longest report represents the event.
    """
    by_id = {str(r["id"]): r for r in rows}
    evidence: list[dict] = []
    seen: set[str] = set()
    for event in selected:
        members = [by_id[str(m)] for m in event.get("member_ids") or [] if str(m) in by_id]
        if not members:
            continue
        representative = max(members, key=lambda r: len(str(r.get("story_body") or "")))
        rep_id = str(representative["id"])
        for row in members:
            rid = str(row["id"])
            if rid in seen:
                continue
            seen.add(rid)
            if rid == rep_id:
                evidence.append(row)
            else:
                # Keep the citation, drop the duplicated prose.
                evidence.append({**row, "story_body": ""})
    return evidence

def prepare_run(*, business_date: str, input_cutoff: int) -> dict:
    """Build and persist the immutable task packet."""
    cutoff = int(input_cutoff)
    run_id = _run_id(business_date, cutoff)
    run_dir = _run_dir(run_id)
    task_path = run_dir / "task.json"

    if task_path.exists():
        existing = json.loads(task_path.read_text(encoding="utf-8"))
        return {"ok": True, "run_id": run_id, "task_path": str(task_path),
                "input_hash": existing["input_hash"], "reused": True,
                "news_count": len(existing.get("news") or [])}

    rows = _load_window(cutoff)
    events = build_events(rows)
    selected = select_evidence(events, top_n=EVIDENCE_LIMIT)
    evidence_rows = _dedupe_evidence(rows, selected)
    gap = detect_data_gap(rows, cutoff)

    # Panorama: what the whole day looks like, not just the selected head.
    try:
        from pipeline.intel_classify import load_labels

        window_labels = load_labels([str(e["event_id"]) for e in events])
        panorama = build_panorama(window_labels.values())
    except Exception:
        panorama = None

    packet = build_task_packet(
        run_id=run_id, business_date=business_date, input_cutoff=cutoff,
        news=evidence_rows, events=selected, thread_history=_thread_history(cutoff),
        data_gap=gap, panorama=panorama,
        model=getattr(settings, "INTEL_MODEL", "deepseek-v4.1-flash-1017"),
        reasoning_effort=getattr(settings, "INTEL_REASONING_EFFORT", "high"),
    )
    _atomic_json(task_path, packet)
    return {"ok": True, "run_id": run_id, "task_path": str(task_path),
            "input_hash": packet["input_hash"], "news_count": len(evidence_rows),
            "event_count": len(events), "selected_count": len(selected),
            "data_gap": gap}


_PROMPT_HEADER = """你是市场情报分析员。基于给定证据，输出叙事推演。

硬规则：
1. 每个 claim 必须引用证据中真实出现的 id（evidence_news_ids 非空）。
2. 每个情景必须可证伪：trigger_conditions 与 falsifiers 都要写出**可观测**的具体条件
   （含数字、日期或明确的官方动作），不接受「情绪转好」这类无法验证的表述。
3. 同一 thread 的情景 probability 之和必须为 1.0。
4. 若 data_gap.is_stale 为 true，禁止使用「当前/目前/正在」等现在时断言，只做历史机制解释。
5. 不做价格预测、不给买卖建议、不给目标价。

只输出 JSON，不要 markdown 围栏，结构如下：
{"protocol":"tv-news-intel-narrative/v1","run_id":"<原样回填>","input_hash":"<原样回填>",
 "generated_at":<不小于 input_cutoff 的整数>,
 "threads":[{"slug":"kebab-case","title":"...","status":"emerging|developing|resolving|dormant",
   "summary":"...","mechanism":"...",
   "affected_symbols":[{"symbol":"...","direction":"up|down","channel":"...","confidence":0.6}],
   "watch_points":["..."],
   "links":[{"seq":1,"kind":"trigger|mechanism|impact|second_order","claim":"...",
             "evidence_news_ids":["真实id"],"confidence":0.7}],
   "scenarios":[{"label":"基准","probability":0.6,"narrative":"...",
                 "trigger_conditions":["可观测条件"],"falsifiers":["可观测反证"],
                 "due_date":"YYYY-MM-DD"}]}]}
"""


def _build_prompt(packet: dict) -> str:
    meta = {
        "run_id": packet["run_id"],
        "input_hash": packet["input_hash"],
        "input_cutoff": packet["input_cutoff"],
        "business_date": packet["business_date"],
        "data_gap": packet["data_gap"],
    }
    parts = [_PROMPT_HEADER, "\n## 运行元数据\n", json.dumps(meta, ensure_ascii=False, indent=1)]
    if packet.get("thread_history"):
        parts.append("\n## 既有叙事线（按新闻时间排序，可延续或更新）\n")
        parts.append(json.dumps(packet["thread_history"], ensure_ascii=False, separators=(",", ":")))
    panorama_text = render_panorama(packet.get("panorama"))
    if panorama_text:
        parts.append("\n## 事件全景（全部已分类事件的主题分布，用来看整体格局）\n")
        parts.append(panorama_text)
        parts.append("\n## 重点事件（已按重要度排序，仅头部）\n")

    parts.append("\n## 事件（已按重要度排序）\n")
    # Only the fields the model reasons over. Full member lists and every
    # sub-score inflated the prompt to ~50k tokens without adding signal.
    slim = [{
        "event_id": e.get("event_id"),
        "title": e.get("title_en") or e.get("title_zh"),
        "score": round(float(e.get("score") or 0), 2),
        "members": len(e.get("member_ids") or []),
        "news_ids": (e.get("member_ids") or [])[:6],
        "symbols": (e.get("symbols") or [])[:8],
        "markets": e.get("markets"),
        "providers": e.get("providers"),
        "urgent": e.get("urgency_max") == 1,
    } for e in packet["events"]]
    parts.append(json.dumps(slim, ensure_ascii=False, separators=(",", ":")))
    parts.append("\n## 证据原文（带绝对时间与相对时间）\n")
    parts.append(packet["news_text"])
    return "\n".join(parts)


def reason_run(run_id: str) -> dict:
    """Call the model, always persisting the raw reply."""
    run_dir = _run_dir(run_id)
    task_path = run_dir / "task.json"
    if not task_path.exists():
        return {"ok": False, "run_id": run_id, "error": "task_not_found"}
    packet = json.loads(task_path.read_text(encoding="utf-8"))

    raw_path = run_dir / "raw.json"
    result_path = run_dir / "result.json"
    try:
        out = qianwen_client.complete(
            [{"role": "user", "content": _build_prompt(packet)}],
            model=packet.get("model"),
            reasoning_effort=packet.get("reasoning_effort", "high"),
            max_tokens=int(getattr(settings, "INTEL_MAX_TOKENS", 8192)),
            timeout=int(getattr(settings, "INTEL_TIMEOUT_SECONDS", 300)),
        )
    except qianwen_client.QianwenError as exc:
        _atomic_json(raw_path, {"error": str(exc)})
        return {"ok": False, "run_id": run_id, "error": str(exc), "raw_path": str(raw_path)}

    _atomic_json(raw_path, {"response": out.get("raw"), "content": out.get("content"),
                            "model": out.get("model"), "usage": out.get("usage")})
    try:
        parsed = qianwen_client.extract_json(out["content"])
    except qianwen_client.QianwenError as exc:
        return {"ok": False, "run_id": run_id, "error": str(exc), "raw_path": str(raw_path)}

    _atomic_json(result_path, parsed)
    return {"ok": True, "run_id": run_id, "result_path": str(result_path),
            "raw_path": str(raw_path), "model": out.get("model"), "usage": out.get("usage")}


def commit_run(run_id: str, result_path: Optional[str] = None) -> dict:
    """Validate then commit; write a receipt describing what landed."""
    run_dir = _run_dir(run_id)
    task_path = run_dir / "task.json"
    if not task_path.exists():
        return {"ok": False, "run_id": run_id, "error": "task_not_found"}
    packet = json.loads(task_path.read_text(encoding="utf-8"))
    target = Path(result_path) if result_path else run_dir / "result.json"
    if not target.exists():
        return {"ok": False, "run_id": run_id, "error": "result_not_found"}
    try:
        result = json.loads(target.read_text(encoding="utf-8"))
    except (TypeError, ValueError) as exc:
        return {"ok": False, "run_id": run_id, "error": f"result_unparseable: {exc}"}

    try:
        imported = asyncio.run(import_narrative(packet, result))
    except IntelValidationError as exc:
        return {"ok": False, "run_id": run_id, "error": str(exc)}

    receipt = {
        "ok": True, "run_id": run_id, "committed_at": int(time.time()),
        "input_hash": packet["input_hash"], "imported": imported,
    }
    receipt_path = run_dir / "receipt.json"
    _atomic_json(receipt_path, receipt)
    receipt["receipt_path"] = str(receipt_path)

    # A manual commit of a run the auto-loop had failed must clear that stale
    # failure, otherwise /system keeps reporting a problem already resolved.
    try:
        from pipeline import intel_auto

        state = intel_auto.load_state()
        if state.get(intel_auto.STATE_LAST_RUN_ID) == run_id:
            intel_auto._save_state(intel_auto.STATE_LAST_STATUS, "ok")
            intel_auto._save_state(intel_auto.STATE_LAST_ERROR, "")
    except Exception:
        pass

    return receipt


def run_status(run_id: str) -> dict:
    """Report which artifacts exist. Never mutates anything."""
    run_dir = _run_dir(run_id)
    files = {name: (run_dir / name).exists()
             for name in ("task.json", "raw.json", "result.json", "receipt.json")}
    stage = ("committed" if files["receipt.json"] else
             "reasoned" if files["result.json"] else
             "prepared" if files["task.json"] else "missing")
    return {"ok": True, "run_id": run_id, "stage": stage, "artifacts": files,
            "run_dir": str(run_dir)}

# ── 情景复盘闭环（P4）──────────────────────────────────────────
def sweep_expired_scenarios(*, today=None) -> dict:
    """Mark past-due pending scenarios as expired.

    Only `pending` rows are touched: a settled verdict is history and must never
    be overwritten by a sweep. The due date itself is still open for review, so
    only strictly earlier dates expire.
    """
    import sqlite3
    from datetime import date as _date, datetime as _dt, timedelta as _td, timezone as _tz

    bjt = _tz(_td(hours=8))
    ref = today or _dt.now(bjt).date()
    cutoff = ref.isoformat()

    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """UPDATE intel_scenarios
               SET outcome='expired', resolved_at=?
               WHERE outcome='pending' AND due_date IS NOT NULL AND due_date < ?""",
            (int(time.time()), cutoff))
        changed = cur.rowcount or 0
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return {"ok": True, "expired": changed, "as_of": cutoff}
