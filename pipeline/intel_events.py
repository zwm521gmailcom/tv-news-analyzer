"""Deterministic intelligence event layer (L1).

Turns a window of raw news into deduplicated, clustered, scored events and
selects an evidence bundle small enough for one model call. No model is used
here: "which news matters" stays explainable and auditable in code, so the
model only has to answer "what does it mean".

Measured constraint driving this module: the last 48h holds ~842 rows whose
bodies total ~980k characters (~350k tokens) — far beyond one call. Selecting
~40 events brings the prompt to ~5.6k tokens, which was verified to work.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import unicodedata
from collections import Counter
from typing import Any, Iterable, Optional

from config import intel_weights as W

_PUNCT_RE = re.compile(r"[^\w\s.%]", re.UNICODE)
_WS_RE = re.compile(r"\s+")

# "X up Y%" / "X 涨 Y%" style recaps: market movement restated, little new signal.
_RECAP_RE = re.compile(
    r"(\b(up|down|rises?|falls?|gains?|loses?|drops?|jumps?|slides?|climbs?|slips?)"
    r"\s+\d+(\.\d+)?\s*%|\b\d+(\.\d+)?\s*%\s*(higher|lower)"
    r"|[涨跌升降跌涨]\s*\d+(\.\d+)?\s*%|收[涨跌]|日内[涨跌])",
    re.IGNORECASE,
)


def normalize_title(title: str) -> str:
    """Lowercase, drop punctuation, collapse whitespace — but keep digits.

    Digits are meaningful: "CPI rises 3.1%" must not collapse into
    "CPI rises 2.4%", so numbers and percent signs survive normalization.
    """
    text = unicodedata.normalize("NFKC", str(title or "")).casefold()
    text = _PUNCT_RE.sub(" ", text)
    return _WS_RE.sub(" ", text).strip()


def _grams(text: str, n: int = 3) -> set[str]:
    padded = f"  {text} "
    if len(padded) < n:
        return {padded} if padded.strip() else set()
    return {padded[i:i + n] for i in range(len(padded) - n + 1)}


_STOPWORDS = frozenset({
    "the", "a", "an", "of", "on", "in", "at", "to", "for", "as", "and", "or",
    "is", "are", "was", "were", "be", "been", "with", "after", "before", "by",
    "from", "its", "it", "that", "this", "over", "amid", "update", "says", "say",
})


def _tokens(text: str) -> set[str]:
    return {t for t in normalize_title(text).split()
            if len(t) > 2 and t not in _STOPWORDS}


def title_similarity(a: str, b: str) -> float:
    """Similarity in [0, 1], blending word overlap with character 3-grams.

    Real wire headlines describe one event from different angles ("Bank of Korea
    Resumes Rate Hikes" vs "Bank of Korea: Rate Decision Wasn't Unanimous"), so
    pure character n-grams score them ~0.17 and never merge. Word overlap on
    content tokens captures the shared subject; char grams still catch
    punctuation-only variants. The max of the two keeps both behaviours.
    """
    na, nb = normalize_title(a), normalize_title(b)
    if not na and not nb:
        return 1.0
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0

    ta, tb = _tokens(a), _tokens(b)
    word_sim = 0.0
    if ta and tb:
        word_sim = len(ta & tb) / min(len(ta), len(tb))

    ga, gb = _grams(na), _grams(nb)
    char_sim = (len(ga & gb) / len(ga | gb)) if ga and gb else 0.0

    return max(word_sim, char_sim)


def _loads(value: Any, default: Any) -> Any:
    if value is None or value == "":
        return default
    if isinstance(value, (list, dict)):
        return value
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def _story_path(row: dict) -> str:
    raw = _loads(row.get("raw_json"), {})
    if isinstance(raw, dict):
        return str(raw.get("storyPath") or "")
    return ""


def _symbols(row: dict) -> list[str]:
    vals = _loads(row.get("symbols"), [])
    return [str(s) for s in vals if isinstance(s, str) and s] if isinstance(vals, list) else []


def _is_price_recap(title: str) -> bool:
    return bool(_RECAP_RE.search(str(title or "")))


# Macro-policy subjects move whole asset classes; they must not lose to a niche
# token notice merely because the wire story carries no ticker symbol.
_MACRO_RE = re.compile(
    r"(central bank|federal reserve|\bfed\b|\bfomc\b|\becb\b|\bboj\b|\bpbo c?\b"
    r"|bank of (korea|japan|england|canada|america)|rate (hike|cut|decision|hold)"
    r"|interest rate|inflation|\bcpi\b|\bpce\b|nonfarm|payrolls|\bgdp\b|\bpmi\b"
    r"|tariff|trade war|sanction|stimulus|quantitative|treasury yield|policy rate"
    r"|央行|美联储|加息|降息|利率|通胀|关税|财政|货币政策)",
    re.IGNORECASE,
)


def _is_macro_policy(title: str) -> bool:
    return bool(_MACRO_RE.search(str(title or "")))


def _body_bucket(length: int) -> float:
    """0 for empty, saturating at ~1200 chars of substance."""
    if length <= 0:
        return 0.0
    return min(1.0, length / 1200.0)


def _event_id(member_ids: list[str], first_seen: int) -> str:
    basis = "|".join(sorted(member_ids)) + f"@{first_seen}"
    return "ev_" + hashlib.sha256(basis.encode("utf-8")).hexdigest()[:20]


def _cluster_rows(rows: list[dict]) -> list[list[dict]]:
    """Group rows into events.

    Two rows belong together when any of:
      * same storyPath within the bilingual merge window (cross-language wire copy)
      * normalized titles equal, or similarity >= threshold, within ±bucket

    Clustering is greedy over time-sorted rows; a row joins the first compatible
    cluster. This keeps related coverage together without chaining unrelated
    stories transitively across a whole day.
    """
    ordered = sorted(rows, key=lambda r: (int(r.get("published") or 0), str(r.get("id") or "")))
    clusters: list[list[dict]] = []
    meta: list[dict] = []

    for row in ordered:
        published = int(row.get("published") or 0)
        norm = normalize_title(row.get("title"))
        path = _story_path(row)
        placed = False

        for idx, members in enumerate(clusters):
            m = meta[idx]
            gap = abs(published - m["anchor"])
            same_story = bool(path) and path == m["path"] and gap <= W.BILINGUAL_MERGE_WINDOW_SECONDS
            near_title = (
                gap <= W.CLUSTER_BUCKET_SECONDS
                and (norm == m["norm"] or title_similarity(norm, m["norm"]) >= W.SIMILARITY_THRESHOLD)
            )
            if same_story or near_title:
                members.append(row)
                m["anchor"] = max(m["anchor"], published)
                if path and not m["path"]:
                    m["path"] = path
                placed = True
                break

        if not placed:
            clusters.append([row])
            meta.append({"anchor": published, "norm": norm, "path": path})

    return clusters


def _score_event(members: list[dict], symbols: list[str], providers: list[str],
                 urgency_max: int, title: str) -> tuple[float, dict[str, float]]:
    weights = W.WEIGHTS
    top_tier = any(p in W.TOP_TIER_PROVIDERS for p in providers)
    tier_value = 1.0 if top_tier else W.PROVIDER_TIER_DEFAULT
    body_len = max((len(str(r.get("story_body") or "")) for r in members), default=0)

    breakdown = {
        "is_urgent": weights["is_urgent"] * (1.0 if urgency_max == 1 else 0.0),
        "member_count": weights["member_count"] * math.log(1 + len(members)),
        "provider_tier": weights["provider_tier"] * tier_value,
        "has_symbols": weights["has_symbols"] * (1.0 if symbols else 0.0),
        "symbol_breadth": weights["symbol_breadth"] * min(1.0, len(symbols) / 5.0),
        "body_substance": weights["body_substance"] * _body_bucket(body_len),
        "is_macro_policy": weights.get("is_macro_policy", 0.0) * (1.0 if _is_macro_policy(title) else 0.0),
        "is_pure_price_recap": weights["is_pure_price_recap"] * (1.0 if _is_price_recap(title) else 0.0),
    }
    return sum(breakdown.values()), breakdown


def build_events(rows: Iterable[dict]) -> list[dict]:
    """Cluster raw news rows into scored events, highest score first."""
    rows = [r for r in (rows or []) if isinstance(r, dict) and r.get("id")]
    if not rows:
        return []

    events: list[dict] = []
    for members in _cluster_rows(rows):
        member_ids = [str(r["id"]) for r in members]
        timestamps = [int(r.get("published") or 0) for r in members]
        symbols = sorted({s for r in members for s in _symbols(r)})
        providers = sorted({str(r.get("provider") or "") for r in members if r.get("provider")})
        markets = sorted({str(r.get("market") or "") for r in members if r.get("market")})
        countries = sorted({str(r.get("country") or "") for r in members if r.get("country")})
        urgency_max = min((int(r.get("urgency") or 2) for r in members), default=2)

        title_en = next((str(r.get("title") or "") for r in members if r.get("lang") == "en"), "")
        title_zh = next((str(r.get("title") or "") for r in members
                         if str(r.get("lang") or "").startswith("zh")), "")
        display_title = title_en or title_zh or str(members[0].get("title") or "")
        norm = normalize_title(display_title)

        score, breakdown = _score_event(members, symbols, providers, urgency_max, display_title)
        first_seen, last_seen = min(timestamps), max(timestamps)

        events.append({
            "event_id": _event_id(member_ids, first_seen),
            "first_seen": first_seen,
            "last_seen": last_seen,
            "title_norm": norm,
            "title_en": title_en,
            "title_zh": title_zh,
            "member_ids": member_ids,
            "symbols": symbols,
            "markets": markets,
            "countries": countries,
            "providers": providers,
            "urgency_max": urgency_max,
            "score": score,
            "score_breakdown": breakdown,
            "is_selected": 0,
        })

    events.sort(key=lambda e: (-e["score"], -e["last_seen"], e["event_id"]))
    return events

def truncate_body(body: Optional[str], limit: Optional[int] = None) -> str:
    """Cap a body while keeping both head and tail.

    Leads carry the claim; tails often carry the qualification or the number
    that matters, so a plain prefix cut would lose signal.
    """
    text = str(body or "")
    cap = int(limit if limit is not None else W.BODY_TRUNCATE_CHARS)
    if len(text) <= cap:
        return text
    marker = " … "
    room = max(0, cap - len(marker))
    head = room * 2 // 3
    tail = room - head
    return text[:head] + marker + (text[-tail:] if tail else "")


def _provider_counts(events: list[dict]) -> Counter:
    counts: Counter = Counter()
    for ev in events:
        for prov in ev.get("providers") or []:
            counts[prov] += 1
    return counts




def select_evidence(events: list[dict], top_n: Optional[int] = None) -> list[dict]:
    """Pick the evidence bundle.

    Contract, in priority order:
      1. Never exceed `top_n` (capped at SELECTION_MAX_N).
      2. Prefer urgent events and market spread — *targets*, met when the pool allows.
      3. No major provider may exceed MAX_SINGLE_PROVIDER_SHARE of the **final**
         bundle. Hard ceiling, so the bundle may be shorter than `top_n`: a
         shorter diverse bundle beats a long one dominated by one outlet.
      4. Never return empty when candidates exist; a single-major-provider pool
         is exempt from the ceiling because it cannot be diversified.

    A pure score sort collapses onto one market and one wire service: measured
    provider concentration in the last 48h reaches ~30% for a single outlet.
    """
    ordered = sorted(events, key=lambda e: (-e["score"], -e["last_seen"], e["event_id"]))
    for ev in ordered:
        ev["is_selected"] = 0

    limit = max(0, min(int(top_n if top_n is not None else W.SELECTION_TOP_N),
                       W.SELECTION_MAX_N))
    if limit == 0 or not ordered:
        return []

    pool_counts = _provider_counts(ordered)
    major = {p for p, n in pool_counts.items() if n >= max(2, int(0.2 * len(ordered)))}
    # The ceiling only makes sense when selection can actually change the mix.
    # Two cases make it unsatisfiable by construction:
    #   * a single major provider (nothing to diversify toward)
    #   * every candidate carries the same provider set (e.g. one story filed by
    #     several wires and correctly clustered into one multi-provider event) —
    #     picking any subset yields the same shares.
    provider_sets = {frozenset(e.get("providers") or []) for e in ordered}
    enforce_ceiling = len(major) > 1 and len(provider_sets) > 1

    picked: list[dict] = []
    picked_ids: set[str] = set()

    # Per-provider allowance is fixed against the TARGET bundle size. Checking
    # against the running size is too permissive early on: the first provider
    # fills up while the bundle is small, and the final mix ends up skewed.
    allowance = max(1, int(math.floor(W.MAX_SINGLE_PROVIDER_SHARE * limit)))

    def would_exceed(ev: dict) -> bool:
        if not enforce_ceiling:
            return False
        counts = _provider_counts(picked)
        for prov in set(ev.get("providers") or []) & major:
            if counts.get(prov, 0) + 1 > allowance:
                return True
        return False

    def take(ev: dict) -> bool:
        if ev["event_id"] in picked_ids or len(picked) >= limit:
            return False
        if would_exceed(ev):
            return False
        picked.append(ev)
        picked_ids.add(ev["event_id"])
        ev["is_selected"] = 1
        return True

    for ev in ordered:
        if sum(1 for p in picked if p["urgency_max"] == 1) >= W.MIN_URGENT_IF_AVAILABLE:
            break
        if ev["urgency_max"] == 1:
            take(ev)

    covered = {m for p in picked for m in p["markets"]}
    for ev in ordered:
        if len(covered) >= W.MIN_DISTINCT_MARKETS:
            break
        new_markets = set(ev["markets"]) - covered
        if new_markets and take(ev):
            covered |= new_markets

    for ev in ordered:
        if len(picked) >= limit:
            break
        take(ev)

    if not picked:
        for ev in ordered:
            if len(picked) >= limit:
                break
            picked.append(ev)
            picked_ids.add(ev["event_id"])
            ev["is_selected"] = 1

    picked.sort(key=lambda e: (-e["score"], -e["last_seen"], e["event_id"]))
    return picked


def detect_data_gap(rows: Iterable[dict], cutoff: int) -> dict:
    """Describe staleness and internal holes in the archive.

    The live DB has two real gaps (09-07→09-29 and 10-09→11-24). Any claim of
    continuity across a hole is unsupported, so the packet must carry them
    explicitly instead of letting the model assume an unbroken series.
    """
    cutoff = int(cutoff)
    stamps = sorted({int(r.get("published") or 0) for r in (rows or [])
                     if isinstance(r, dict) and int(r.get("published") or 0) > 0})
    if not stamps:
        return {
            "has_news": False, "newest_news_at": None, "gap_hours": None,
            "is_stale": True, "coverage_gaps": [],
            "note": "no news rows available; no current-state claim is possible",
        }

    newest = stamps[-1]
    gap_hours = max(0.0, (cutoff - newest) / 3600.0)
    is_stale = gap_hours > W.STALE_AFTER_HOURS

    holes: list[dict] = []
    day = 86400
    for prev, nxt in zip(stamps, stamps[1:]):
        span = (nxt - prev) / day
        if span > 3:  # more than a long weekend
            holes.append({"start": prev, "end": nxt, "days": round(span, 1)})

    note = (
        f"newest evidence is {gap_hours / 24.0:.1f} days older than cutoff; "
        "treat conclusions as historical and do not present them as current"
        if is_stale else "evidence is fresh relative to cutoff"
    )
    if holes:
        note += f"; archive contains {len(holes)} coverage gap(s) — no continuity claim may span them"

    return {
        "has_news": True,
        "newest_news_at": newest,
        "gap_hours": round(gap_hours, 2),
        "is_stale": is_stale,
        "coverage_gaps": holes,
        "note": note,
    }
