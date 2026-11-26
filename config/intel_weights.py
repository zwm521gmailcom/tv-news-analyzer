"""Tunable weights and quotas for the deterministic intelligence layer.

Kept separate from `pipeline/intel_events.py` so ranking can be tuned without
touching logic. Every weight here maps to one key in an event's
`score_breakdown`, which is persisted — selection must stay auditable.
"""
from __future__ import annotations

# Additive weights; negative values are penalties.
WEIGHTS: dict[str, float] = {
    "is_urgent": 3.0,            # urgency == 1
    "member_count": 1.5,         # multiplied by log(1 + member_count)
    "provider_tier": 1.2,        # top-tier wire services score higher
    "has_symbols": 0.4,          # transmissible to instruments (weak signal:
                                 # macro policy stories often carry no symbol yet
                                 # matter more than a niche token notice)
    "symbol_breadth": 0.3,       # multiplied by min(1, distinct_symbols / 5)
    "is_macro_policy": 1.6,      # central banks / rates / inflation / tariffs
    "body_substance": 0.5,       # multiplied by a length bucket in [0, 1]
    "is_pure_price_recap": -1.0, # "X up Y%" style recaps carry little signal
}

# Providers treated as top tier (value 1.0); everything else gets 0.5.
TOP_TIER_PROVIDERS: frozenset[str] = frozenset({
    "Reuters",
    "Dow Jones Newswires",
    "Bloomberg",
    "Associated Press",
})
PROVIDER_TIER_DEFAULT = 0.5

# Evidence selection quotas (design §3 L1 step 4).
SELECTION_TOP_N = 40
SELECTION_MAX_N = 60
MIN_DISTINCT_MARKETS = 3
MIN_URGENT_IF_AVAILABLE = 2
MAX_SINGLE_PROVIDER_SHARE = 0.40
BODY_TRUNCATE_CHARS = 1200

# Clustering.
SIMILARITY_THRESHOLD = 0.85
CLUSTER_BUCKET_SECONDS = 6 * 3600      # ±6h
BILINGUAL_MERGE_WINDOW_SECONDS = 2 * 3600

# Freshness.
STALE_AFTER_HOURS = 24.0