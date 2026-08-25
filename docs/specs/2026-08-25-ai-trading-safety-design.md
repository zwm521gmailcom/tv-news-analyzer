# AI Trading Safety Repair Design

## Goal

Make the autonomous trading loop fail closed and keep Advisor, Executor, Closer, and monitoring consistent without deleting or rewriting historical trade data.

## Scope

This repair covers:

- rejecting new trades when risk-state reads fail;
- canonicalizing equivalent tickers such as `ETH`, `ETHUSD`, and `ETH-USD` before risk checks and persistence;
- using `core.price_client.get_close` for Executor, Closer, and manual close;
- persisting Advisor's confidence-sized USD amount in `trade_decisions` and consuming it in Executor;
- making scheduler status reflect returned `{ok: false}` results and clearing recovered stale error/alert state;
- making manual cycle endpoints single-flight within the process;
- preserving existing history and keeping the current unlimited-position policy.

The premium asset universe is intentionally outside this repair. Expanding the trading candidate set to all monitored assets will be a separate design because it changes AI cost, latency, and exposure policy.

## Architecture

`core/ticker_mapping.py` will provide one canonical normalization function used by Advisor, Executor, risk checks, and API-facing close paths. The canonical value will be the yfinance/Binance-compatible ticker, with known aliases mapped to one value.

`trade_decisions.quantity_usd` will be added through an idempotent migration. Advisor writes the computed amount; Executor reads it and clamps it against the existing limits. Existing decisions with NULL quantity retain the current `$100` fallback for backward compatibility.

All price reads will go through `core.price_client`, which already supports multiple sources and crypto fallbacks. A missing price remains a non-executable/non-closeable state, but it must be visible in returned phase details and monitoring rather than silently treated as a healthy cycle.

Risk-state database errors will return a denial/error result, not zero exposure. Scheduler phase records will use the actual cycle result and clear stale error and global alert keys after recovery.

## Error handling

- Risk read failure: deny the recommendation with a `risk_state_unavailable` reason.
- Invalid or unmappable ticker: skip/failed decision before price lookup.
- Missing price: leave the position open, return a degraded result with the affected position IDs, and record the error for monitoring.
- AI review parse/API failure: return `ok: false`; do not claim a healthy review.
- Concurrent manual/scheduled cycle: return a deterministic `already_running` response without starting a second cycle.

No route in this change deletes rows or changes existing historical values.

## Testing

Add regression tests first for:

1. risk guard denies when the database tables cannot be read;
2. ticker aliases collapse to one canonical identity and share cumulative exposure;
3. Advisor quantity is persisted and Executor consumes it;
4. Closer and manual close use the unified price client;
5. scheduler records returned failure and clears recovered stale state;
6. missing-price review reports degradation instead of healthy success.

Run the focused trade suite, the full unit suite, and a live read-only API smoke check after implementation.
