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


def title_similarity(a: str, b: str) -> float:
    """Character 3-gram Jaccard similarity on normalized titles, in [0, 1]."""
    na, nb = normalize_title(a), normalize_title(b)
    if not na and not nb:
        return 1.0
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    ga, gb = _grams(na), _grams(nb)
    if not ga or not gb:
        return 0.0
    inter = len(ga & gb)
    union = len(ga | gb)
    return inter / union if union else 0.0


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