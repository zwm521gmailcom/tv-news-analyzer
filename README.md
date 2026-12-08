<p align="right"><a href="README.md">🇬🇧 English</a> · <a href="README.zh.md">🇨🇳 中文</a></p>

# TradingView News Analyzer

> A local-first market information workbench: collect bilingual TradingView news, preserve the raw data in SQLite, evaluate information quality over time, evaluate information quality over time, and reason about what the news means.

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Web-Flask-000000?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![SQLite](https://img.shields.io/badge/Storage-SQLite-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Data](https://img.shields.io/badge/Data-local--first-26D7A0)](#data-and-privacy)
[![License](https://img.shields.io/badge/License-private--project-lightgrey)](#license)

## What it does

The project is organized around one loop:

```text
TradingView news
       │
       ▼
 bilingual fetch → raw SQLite archive → web/terminal views
                              │
                    ▼
             information
             evaluation
```

The raw news table is append-only in the application flow. Analytics and AI outputs are derived views, so they can be inspected without replacing the source records.

## Main pages

| Route | Purpose |
|---|---|
| `/` | Live bilingual news board with time, language, market, symbol, provider, and search filters. |
| `/intel` | Narrative reasoning: causal chains, transmission, and falsifiable scenarios. |
| `/calendar` | Forward-looking schedule of important events and scenario verification points. |
| `/analytics` | Information evaluation: exact time window, coverage quality, volume, urgency, market mix, source concentration, rankings, and historical baselines. |
| `/system` | Runtime, database, AI configuration, and scheduled-role status. |
| `/backup` | Manual database backup and restore management. Backups are not automatically deleted. |
| `/config/backfill` | Read-only configuration and backfill controls. |

## Feature tour

These screenshots are stored in the repository and show the principal workflow.

<table>
<tr>
<td width="50%" valign="top">
<strong>🏠 News board · <code>/</code></strong><br>
<img src="docs/screenshots/01-dashboard.png" alt="Bilingual news board" width="100%"><br>
Collect and inspect bilingual news while retaining the original provider, language, market, and symbol fields.
</td>
<td width="50%" valign="top">
<strong>📊 Information evaluation · <code>/analytics</code></strong><br>
<img src="docs/screenshots/02-analytics.png" alt="Information evaluation dashboard" width="100%"><br>
Separate current-window information quality from full-history daily, weekly, and monthly baselines.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>🗂️ Topic classification · <code>/topics</code></strong><br>
<img src="docs/screenshots/03-topics.png" alt="Topic classification" width="100%"><br>
Every event classified by theme, with a written digest summarising what each topic is about.
</td>
<td width="50%" valign="top">
<strong>🧭 Narrative reasoning · <code>/intel</code></strong><br>
<img src="docs/screenshots/04-intel.png" alt="Narrative reasoning" width="100%"><br>
Causal chains, transmission channels and falsifiable scenarios — each claim backed by real news.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>🗓️ Event calendar · <code>/calendar</code></strong><br>
<img src="docs/screenshots/05-calendar.png" alt="Event calendar" width="100%"><br>
Forward-looking schedule from a maintained macro calendar plus events extracted from news.
</td>
<td width="50%" valign="top">
<strong>🖥️ System · <code>/system</code></strong><br>
<img src="docs/screenshots/06-system.png" alt="System overview" width="100%"><br>
Runtime, database, live AI provider, and every background loop with its real cadence.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>💾 Backups · <code>/backup</code></strong><br>
<img src="docs/screenshots/07-backup.png" alt="Backup management" width="100%"><br>
Manual database backup and restore. Backups are never deleted automatically.
</td>
<td width="50%" valign="top">
<strong>⚙️ Backfill config · <code>/config/backfill</code></strong><br>
<img src="docs/screenshots/08-config.png" alt="Backfill configuration" width="100%"><br>
Recompute derived fields (market, sector, country, corp_activity) across historical rows.
</td>
</tr>
</table>

Additional page references:


## Information evaluation

`/analytics` is designed to answer “how reliable and concentrated is the information in this window?” before making any market interpretation.

- Select 3h, 6h, 24h, 48h, or 7d. All current-window cards and charts use the same exact `[start, end)` interval.
- See data cutoff, covered hours, average news per covered hour, high-urgency share, dominant classification, and top-source concentration.
- View hourly news volume and market-by-hour composition using Asia/Shanghai time buckets. Cross-day buckets retain their date and chronological order.
- Inspect market structure, urgency, language × market coverage, provider ranking, and associated symbols.
- Compare the current window with the previous equal-length window.
- Daily, weekly, and monthly charts are explicitly labeled as full-history baselines; they are not silently filtered to the selected hour window.
- Records that cannot be classified are shown as `Unclassified`, not presented as a real market.

## Module status

Four modules were removed in v1.3:

- **Autonomous paper trading** (Advisor/Executor/Closer/Summarizer/Reflector, `/trade`,
  and every `/api/trade/*` endpoint). Its four tables (`trade_decisions`,
  `trade_positions`, `trade_history`, `strategy_adjustments`) are retained with
  their historical rows.
- **Relationship graph and event tagging** (`/graph`, `/graph3d`,
  `/api/event_graph`, `/api/geo_news`, `/api/hourly_events`,
  `/api/timeline_narrative`, `/api/premium/events/*`, and the
  `event_pipeline` / `news_event_tagger` writers). The related tables
  (`geo_events`, `event_summaries`, `event_relations`, `news_event_tags`,
  `region_narratives`, `hour_causal_narratives`) were retained at that point;
  the last two were later dropped together with the insight module.

The first two removals added no `DROP TABLE` or `DELETE`.

- **Asset premium** (`/premium`, every `/api/premium/*` endpoint, the asset
  registry, and the 03:30 snapshot job). Unlike the two modules above, its
  `asset_premium` table was **dropped** (8,331 rows of history); a full database
  backup and an SQL dump were taken first under `backups/premium_removed_*`.
- **Legacy AI insights** (`/timeline`, `/history`, both old insight engines, every
  `/api/insights/*` and `/api/global_narrative*` endpoint, and the whole Codex
  daily-task chain including `schemas/` and `ai_job_runs`). Six tables were
  **dropped**; full backups are under `backups/insights_removed_*`. The site
  replaced in v1.4 by the intelligence board below.

## Intelligence board (v1.4)

Two complementary columns replace the removed insight module:

| Column | Question it answers |
|---|---|
| `/intel` | What does this mean, and what happens next? |
| `/calendar` | When will it happen, and which day settles the disagreement? |

**Three layers.** A deterministic Python layer clusters news into events, scores
them explainably, and selects ~40 pieces of evidence — measured, the last 48h
holds ~900 stories totalling ~350k tokens, far beyond one model call. Only then
does `deepseek-v4.1-flash-1017` reason over the bundle. Its JSON is validated
before a single-transaction commit.

**Every claim is checkable.** Each causal link cites real news ids; each scenario
carries both trigger conditions and falsifiers, with a due date for review.
Results that cannot be tied to the exact input packet, or that state an
unobservable condition, are rejected outright.

**The calendar merges two sources**: a maintained macro calendar (FOMC, CPI,
payrolls, central banks) plus events extracted from news (option expiries,
upgrades, hearings). Approximate dates are labelled; unverified schedules are
flagged rather than presented as fact.

```bash
export HTTP_PROXY=http://127.0.0.1:7897 HTTPS_PROXY=http://127.0.0.1:7897
venv/bin/python3 scripts/run_intel_cycle.py run     # prepare → reason → commit
venv/bin/python3 scripts/run_intel_cycle.py sweep   # mark past-due scenarios
```

Automatic refresh is **opt-in**: set `INTEL_AUTO_RUN=true` to reason once a
day at 04:10 Asia/Shanghai. It is off by default because one run costs about
58k tokens. An inference failure never disturbs news polling, and a day already
attempted is not retried. Status is shown on `/system`.

The inference key is read from `~/.dsh/.credentials.yaml` at call time and is
never stored in this repository.

**Topic classification (v1.4).** Only 40 events per cycle reach narrative reasoning —
about 3% of a day that typically holds ~1,450. The classification layer closes that
gap: deterministic rules label roughly 70% for free, a RAG step reuses historical
labels for near-identical stories, and the LLM classifies the remainder with a
one-line gist. Coverage reaches 99.9%. The resulting panorama is fed back into the
reasoning prompt so it reasons over the whole day, not just the loudest headlines.


## Quick start

### 1. Initialize and install

```bash
git clone https://github.com/zwm521gmailcom/tv-news-analyzer.git
cd tv-news-analyzer

bash scripts/init.sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

### 2. Configure

```bash
cp .env.example .env
```

At minimum, review `TV_FETCH_LANGS`. Set `HTTP_PROXY` when your network requires it (TradingView is unreachable from mainland China without one). `MINIMAX_*` remains only as provider configuration shown on `/system`; no AI output is produced today. Authentication is optional:

- Leave `data/cookies.txt` absent or empty for anonymous collection.
- Paste browser cookies into `data/cookies.txt` when authenticated TradingView access is needed.
- Never commit `.env`, `data/cookies.*`, databases, or logs.

### 3. Start the services

```bash
bash tvnews.sh start
bash tvnews.sh status
open http://localhost:5888/
```

The default Web port is `5888`. On macOS, `tvnews.sh` tries persistent `launchd` jobs, verifies that the processes actually started, and falls back to detached `screen` sessions when launchd cannot spawn them. Use `status` instead of trusting the start message alone.

```bash
bash tvnews.sh restart
bash tvnews.sh stop
```

## Configuration reference

| Variable | Purpose | Default |
|---|---|---|
| `TV_FETCH_LANGS` | Languages fetched concurrently | `en,zh-Hans` |
| `HTTP_PROXY` | Optional HTTP/HTTPS proxy | empty |
| `FETCH_STORY_BODY` | Fetch full story body in the background | `false` |
| `ENABLE_PRICE_TRACKER` | Enable optional TradingView WebSocket price tracker | `false` |
| `MAX_POSITION_USD` | Maximum simulated position size | `100` |
| `MAX_TICKER_USD` | Maximum open notional per ticker | `500` |
| `MAX_DAILY_LOSS` | Daily realized-loss circuit breaker | `-300` |
| `MAX_POSITIONS` | Position count; `0` means unlimited | `0` |

## Useful commands and APIs

```bash
# Query recent news in the terminal
python run.py --query --hours 24 --limit 30
python run.py --query --lang zh-Hans --market crypto --limit 30
python run.py --query --symbol BTCUSDT --limit 10

# Run one collection cycle
python run.py --once

# Backfill optional fields and story bodies
python scripts/backfill_raw_fields.py --dry-run
python scripts/backfill_story_body.py --limit 500 --delay 1

```

Useful read-only endpoints include:

| Endpoint | Data |
|---|---|
| `/api/news` | Filtered news records. |
| `/api/stats` | Current totals by language, market, sector, and country. |
| `/api/analytics?hours=24` | Current information-quality window and series. |
| `/api/analytics/period?type=day` | Full-history period baseline. |
| `/api/runtime` | Anonymous/Cookie runtime status. |

## Data and privacy

All runtime data stays local and is excluded from the public repository:

| Path | Contents | Git status |
|---|---|---|
| `data/tv_news.db` | Raw news and derived local tables | ignored |
| `data/cookies.txt`, `data/cookies.json` | Optional TradingView credentials | ignored |
| `backups/` | Manual database backups | ignored |
| `logs/` | Service and fetch logs | ignored |
| `.env` | Local proxy and API configuration | ignored |

`scripts/init.sh` is idempotent. It creates missing directories/tables and performs additive migrations; it does not delete raw news or old backups. Public release bundles should contain source, documentation, and screenshots only—not local databases, cookies, keys, or logs.

## Project structure

```text
tv-news-analyzer/
├── run.py                         # terminal collector and query entry point
├── tvnews.sh                      # start / stop / status / restart
├── config/settings.py             # environment-backed settings
├── core/                          # fetchers, prices, rate limiting, cookies
├── db/                            # SQLite schema, models, repository
├── pipeline/                      # collection, orchestrator, scheduler (news polling only)
├── display/console.py             # terminal output
├── web/                           # Flask server, pages, shared UI, analytics
├── scripts/                       # init, backfill, snapshot, sync, launch helpers
├── tests/                         # unit and UI-contract tests
└── docs/                          # design notes, plans, screenshots
```

## Development checks

```bash
python -m unittest discover -s tests -v
python -m py_compile web/server.py
node --check web/analytics.js
git diff --check
```

The project is intended for local research and monitoring. News coverage and vendor availability can be incomplete. Nothing here is investment advice.

## License

This repository is maintained as a private research project. Confirm the terms of the upstream data providers and add an explicit open-source license before redistributing the project publicly.
