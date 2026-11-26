"""Validation and transactional import of narrative results (P2 Task 8).

This is the only write boundary for L2 output. Model text is untrusted input:
it is checked against the exact packet, then against semantic rules that keep
unverifiable claims out of the product, and only then committed in one
transaction. A late failure rolls everything back — a half-written narrative
would be worse than none.

Rejection rules beyond the JSON schema:
  * hash / run_id must match the packet
  * every cited news id must exist in the packet AND in raw_news
  * generated_at may not precede the input cutoff
  * scenario probabilities per thread must sum to 1.0 (±0.01)
  * trigger_conditions and falsifiers must be non-empty and *observable*
  * when the evidence is stale, present-tense claims are refused
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from config import settings
from pipeline.intel_packet import PROTOCOL as TASK_PROTOCOL

BJT = timezone(timedelta(hours=8))
RESULT_PROTOCOL = "tv-news-intel-narrative/v1"
PROBABILITY_TOLERANCE = 0.01

_TOP_LEVEL = {"protocol", "run_id", "input_hash", "generated_at", "threads", "notes"}
_THREAD_FIELDS = {"thread_id", "slug", "title", "status", "summary", "mechanism",
                  "affected_symbols", "watch_points", "links", "scenarios"}
_LINK_FIELDS = {"seq", "kind", "claim", "evidence_news_ids", "confidence"}
_SCENARIO_FIELDS = {"label", "probability", "narrative", "trigger_conditions",
                    "falsifiers", "due_date"}
_STATUSES = {"emerging", "developing", "resolving", "dormant"}
_KINDS = {"trigger", "mechanism", "impact", "second_order"}

# A condition must be checkable by looking at a number, a date or a published
# decision. Vague mood words cannot be verified, so they are refused.
_UNFALSIFIABLE = re.compile(
    r"(情绪转好|情绪好转|信心恢复|氛围改善|市场情绪|sentiment (improves|turns)|"
    r"mood (improves|brightens)|confidence returns)",
    re.IGNORECASE,
)
# Observability check.
#
# A whitelist of verbs was tried first and rejected two perfectly verifiable
# conditions in production ("公开宣布推迟或取消债券发行", "英国央行明确称…").
# Enumerating every way an official can speak is a losing game, so the test is
# inverted: a condition is acceptable when it is *anchored* — it names a number,
# a date, a named institution/instrument, or an explicit public act — and is not
# merely a mood statement. The unobservable blacklist stays strict.
_ANCHOR_NUMBER = re.compile(r"\d")
_ANCHOR_DATE = re.compile(r"(\d{4}-\d{2}-\d{2}|\d{1,2}\s*月|季度|月底|年末|周[一二三四五六日])")
_ANCHOR_ACTOR = re.compile(
    r"(央行|美联储|财政部|统计局|海关|证监会|银保监|交易所|政府|国会|议会|法院|"
    r"标普|穆迪|惠誉|OPEC|IMF|WTO|USTR|BLS|BEA|Fed|ECB|BOJ|BOK|PBOC|"
    r"FOMC|Eurostat|公司|集团|银行|官方|监管)",
    re.IGNORECASE,
)
_ANCHOR_ACT = re.compile(
    r"(公布|发布|公告|宣布|声明|披露|确认|否认|称|表态|指出|警告|批准|否决|"
    r"通过|签署|生效|撤销|推迟|取消|暂停|恢复|中断|停火|袭击|达成|上调|下调|"
    r"维持|加息|降息|评级|观察|制裁|豁免|加征|实施|拍卖|招标|交割|到期|"
    r"announce|declar|confirm|deny|state[sd]?|say[sd]?|warn|approve|reject|"
    r"vote|sign|withdraw|delay|cancel|suspend|resume|halt|release|publish|"
    r"upgrade|downgrade|impose|lift|hold|hike|cut)",
    re.IGNORECASE,
)
# A negative existence claim ("no written trade agreement", "no downgrade") is
# just as checkable as a positive one: you can look and see whether it exists.
_ANCHOR_ABSENCE = re.compile(
    r"(无|没有|未|不曾|尚未|不存在|缺少)\s*\S{0,12}?"
    r"(协议|公告|声明|通知|评级|下调|上调|中断|袭击|推迟|取消|变更|调整|"
    r"发行|拍卖|会议|决议|数据|报告|批准|豁免|制裁|停火|恢复)",
    re.IGNORECASE,
)
_ANCHOR_MARKET = re.compile(
    r"(收盘|盘中|收益率|库存|产量|出口|进口|订单|利润|营收|同比|环比|增速|"
    r"股价|指数|汇率|利率|通胀|失业|就业|GDP|CPI|PCE|PMI|非农)",
    re.IGNORECASE,
)


def _is_observable(text: str) -> bool:
    """Anchored to something a reader could go and check."""
    body = str(text or "")
    if _UNFALSIFIABLE.search(body):
        return False
    return bool(_ANCHOR_NUMBER.search(body) or _ANCHOR_DATE.search(body)
                or _ANCHOR_ACTOR.search(body) or _ANCHOR_ACT.search(body)
                or _ANCHOR_MARKET.search(body) or _ANCHOR_ABSENCE.search(body))


_PRESENT_TENSE = re.compile(r"(当前|目前|正在|眼下|此刻|\bcurrently\b|\bright now\b|\bis now\b)")


class IntelValidationError(ValueError):
    """A result cannot be safely applied to its task packet."""


def _require(cond: bool, message: str) -> None:
    if not cond:
        raise IntelValidationError(message)


def _news_ids(packet: dict) -> set[str]:
    return {str(r.get("id")) for r in packet.get("news") or [] if r.get("id")}


def validate_result(packet: dict, result: dict) -> dict:
    """Validate structure, references and semantics; return the result unchanged."""
    _require(isinstance(packet, dict), "packet must be an object")
    _require(isinstance(result, dict), "result must be an object")
    _require(packet.get("protocol") == TASK_PROTOCOL, "unsupported task protocol")

    extra = set(result) - _TOP_LEVEL
    _require(not extra, f"result has unsupported fields: {sorted(extra)}")
    missing = (_TOP_LEVEL - {"notes"}) - set(result)
    _require(not missing, f"result missing fields: {sorted(missing)}")

    _require(result.get("protocol") == RESULT_PROTOCOL, "unsupported result protocol")
    _require(result.get("run_id") == packet.get("run_id"), "run_id mismatch")
    _require(result.get("input_hash") == packet.get("input_hash"), "input hash mismatch")
    try:
        generated_at = int(result["generated_at"])
        cutoff = int(packet["input_cutoff"])
    except (KeyError, TypeError, ValueError):
        raise IntelValidationError("generated_at and input_cutoff must be integers") from None
    _require(generated_at >= cutoff, "result generated before input cutoff")

    threads = result.get("threads")
    _require(isinstance(threads, list) and threads, "threads must be a non-empty array")

    known_news = _news_ids(packet)
    stale = bool((packet.get("data_gap") or {}).get("is_stale"))
    seen_slugs: set[str] = set()

    for ti, thread in enumerate(threads):
        _require(isinstance(thread, dict), f"threads[{ti}] must be an object")
        extra_t = set(thread) - _THREAD_FIELDS
        _require(not extra_t, f"threads[{ti}] unsupported fields: {sorted(extra_t)}")
        slug = str(thread.get("slug") or "").strip()
        _require(bool(slug), f"threads[{ti}].slug required")
        _require(slug not in seen_slugs, f"duplicate thread slug: {slug}")
        seen_slugs.add(slug)
        _require(str(thread.get("title") or "").strip(), f"threads[{ti}].title required")
        _require(thread.get("status") in _STATUSES, f"threads[{ti}].status invalid")
        summary = str(thread.get("summary") or "")
        mechanism = str(thread.get("mechanism") or "")
        _require(summary.strip() and mechanism.strip(),
                 f"threads[{ti}] needs summary and mechanism")
        if stale:
            _require(not _PRESENT_TENSE.search(summary + " " + mechanism),
                     "stale evidence forbids present-tense claims")

        links = thread.get("links")
        _require(isinstance(links, list) and links, f"threads[{ti}].links must be non-empty")
        seqs = []
        for li, link in enumerate(links):
            _require(isinstance(link, dict), f"link[{li}] must be an object")
            extra_l = set(link) - _LINK_FIELDS
            _require(not extra_l, f"link[{li}] unsupported fields: {sorted(extra_l)}")
            _require(link.get("kind") in _KINDS, f"link[{li}].kind invalid")
            _require(str(link.get("claim") or "").strip(), f"link[{li}].claim required")
            try:
                seqs.append(int(link["seq"]))
            except (KeyError, TypeError, ValueError):
                raise IntelValidationError(f"link[{li}].seq must be an integer") from None
            refs = link.get("evidence_news_ids")
            _require(isinstance(refs, list) and refs,
                     f"link[{li}] needs non-empty evidence_news_ids")
            for ref in refs:
                _require(str(ref) in known_news,
                         f"link[{li}] references unknown news id: {ref}")
            conf = link.get("confidence")
            _require(isinstance(conf, (int, float)) and 0 <= conf <= 1,
                     f"link[{li}].confidence must be in [0,1]")
        _require(sorted(seqs) == list(range(1, len(seqs) + 1)),
                 f"threads[{ti}] link seq must be contiguous from 1")

        scenarios = thread.get("scenarios")
        _require(isinstance(scenarios, list) and scenarios,
                 f"threads[{ti}].scenarios must be non-empty")
        labels: set[str] = set()
        total = 0.0
        for si, sc in enumerate(scenarios):
            _require(isinstance(sc, dict), f"scenario[{si}] must be an object")
            extra_s = set(sc) - _SCENARIO_FIELDS
            _require(not extra_s, f"scenario[{si}] unsupported fields: {sorted(extra_s)}")
            label = str(sc.get("label") or "").strip()
            _require(label and label not in labels, f"duplicate/empty scenario label: {label}")
            labels.add(label)
            prob = sc.get("probability")
            _require(isinstance(prob, (int, float)) and 0 <= prob <= 1,
                     f"scenario[{si}].probability must be in [0,1]")
            total += float(prob)
            _require(str(sc.get("narrative") or "").strip(),
                     f"scenario[{si}].narrative required")
            due = str(sc.get("due_date") or "")
            try:
                datetime.strptime(due, "%Y-%m-%d")
            except ValueError:
                raise IntelValidationError(f"scenario[{si}].due_date must be YYYY-MM-DD") from None
            for field in ("trigger_conditions", "falsifiers"):
                vals = sc.get(field)
                _require(isinstance(vals, list) and vals,
                         f"scenario[{si}].{field} must be non-empty")
                for v in vals:
                    text = str(v or "").strip()
                    _require(bool(text), f"scenario[{si}].{field} has an empty entry")
                    _require(not _UNFALSIFIABLE.search(text),
                             f"scenario[{si}].{field} is not observable: {text}")
                    _require(_is_observable(text),
                             f"scenario[{si}].{field} must state an observable condition: {text}")
        _require(abs(total - 1.0) <= PROBABILITY_TOLERANCE,
                 f"threads[{ti}] scenario probabilities must sum to 1.0 (got {total:.3f})")

    return result


def _json(value: Any, default: Any = None) -> str:
    if value is None:
        value = default if default is not None else []
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def _thread_id(slug: str) -> str:
    return f"th_{slug}"


def _insert_thread(conn: sqlite3.Connection, thread: dict, run_id: str, now: int) -> str:
    tid = _thread_id(str(thread["slug"]))
    existing = conn.execute("SELECT thread_id FROM intel_threads WHERE thread_id=?", (tid,)).fetchone()
    if existing:
        conn.execute(
            """UPDATE intel_threads
               SET title=?, status=?, summary=?, mechanism=?, affected_symbols=?,
                   watch_points=?, last_run_id=?, updated_at=?
               WHERE thread_id=?""",
            (thread["title"], thread["status"], thread["summary"], thread["mechanism"],
             _json(thread.get("affected_symbols")), _json(thread.get("watch_points")),
             run_id, now, tid),
        )
    else:
        conn.execute(
            """INSERT INTO intel_threads
               (thread_id, slug, title, status, first_run_id, last_run_id,
                created_at, updated_at, summary, mechanism, affected_symbols, watch_points)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (tid, thread["slug"], thread["title"], thread["status"], run_id, run_id,
             now, now, thread["summary"], thread["mechanism"],
             _json(thread.get("affected_symbols")), _json(thread.get("watch_points"))),
        )
    return tid


def _insert_links(conn: sqlite3.Connection, tid: str, thread: dict, run_id: str, now: int) -> int:
    count = 0
    for link in thread["links"]:
        conn.execute(
            """INSERT OR REPLACE INTO intel_links
               (thread_id, run_id, seq, kind, claim, evidence_news_ids, confidence, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (tid, run_id, int(link["seq"]), link["kind"], link["claim"],
             _json(link["evidence_news_ids"]), float(link["confidence"]), now),
        )
        count += 1
    return count


def _insert_scenarios(conn: sqlite3.Connection, tid: str, thread: dict, run_id: str, now: int) -> int:
    count = 0
    for sc in thread["scenarios"]:
        conn.execute(
            """INSERT OR REPLACE INTO intel_scenarios
               (thread_id, run_id, label, probability, narrative, trigger_conditions,
                falsifiers, due_date, outcome, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)""",
            (tid, run_id, sc["label"], float(sc["probability"]), sc["narrative"],
             _json(sc["trigger_conditions"]), _json(sc["falsifiers"]), sc["due_date"], now),
        )
        count += 1
    return count


async def import_narrative(packet: dict, result: dict) -> dict:
    """Validate, verify references against the DB, then commit in one transaction."""
    validated = validate_result(packet, result)
    run_id = str(validated["run_id"])
    now = int(validated["generated_at"])

    cited: set[str] = set()
    for thread in validated["threads"]:
        for link in thread["links"]:
            cited.update(str(r) for r in link["evidence_news_ids"])

    conn = sqlite3.connect(settings.DB_PATH, timeout=15)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout = 15000")
        conn.execute("BEGIN IMMEDIATE")
        if cited:
            marks = ",".join("?" for _ in cited)
            found = {str(r[0]) for r in conn.execute(
                f"SELECT id FROM raw_news WHERE id IN ({marks})", tuple(sorted(cited)))}
            missing = sorted(cited - found)
            _require(not missing, f"database missing referenced news: {missing}")

        threads = links = scenarios = 0
        for thread in validated["threads"]:
            tid = _insert_thread(conn, thread, run_id, now)
            links += _insert_links(conn, tid, thread, run_id, now)
            scenarios += _insert_scenarios(conn, tid, thread, run_id, now)
            threads += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return {"ok": True, "run_id": run_id, "threads": threads,
            "links": links, "scenarios": scenarios}