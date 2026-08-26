<p align="right"><a href="README.md">🇬🇧 English</a> · <a href="README.zh.md">🇨🇳 中文</a></p>

# TradingView News Analyzer

> A local-first market information workbench: collect bilingual TradingView news, preserve the raw data in SQLite, evaluate information quality over time, compare asset prices with historical baselines, connect related events, and observe isolated AI insight and paper-trading workflows.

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
          ┌───────────────────┼───────────────────┐
          ▼                   ▼                   ▼
   information              asset premium       AI workflows
   evaluation               monitoring           insights + paper trading
```

The raw news table is append-only in the application flow. Analytics and AI outputs are derived views, so they can be inspected without replacing the source records.

## Main pages

| Route | Purpose |
|---|---|
| `/` | Live bilingual news board with time, language, market, symbol, provider, and search filters. |
| `/analytics` | Information evaluation: exact time window, coverage quality, volume, urgency, market mix, source concentration, rankings, and historical baselines. |
| `/premium` | Relative premium monitor for up to 550 registered assets across 16 categories, with country exposure and core/all-asset views. |
| `/timeline` | AI period insights and the independent global narrative timeline. |
| `/graph` | 2D relationship graph for news, events, markets, providers, and symbols. |
| `/graph3d` | 3D exploration of the relationship network. |
| `/trade` | Observation dashboard for autonomous paper-trading decisions, positions, history, and reflection. |
| `/system` | Runtime, database, AI configuration, and scheduled-role status. |
| `/backup` | Manual database backup and restore management. Backups are not automatically deleted. |
| `/config/backfill` | Read-only configuration and backfill controls. |
| `/history` | Historical AI period-insight records and continuity comparisons. |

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
<strong>📈 Asset premium · <code>/premium</code></strong><br>
<img src="docs/screenshots/04-premium.png" alt="Asset premium monitor" width="100%"><br>
Compare the current price with 200D, 300D, 365D, 400D, and 500D historical baselines.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>🕒 AI insights · <code>/timeline</code></strong><br>
<img src="docs/screenshots/03-timeline.png" alt="AI insights timeline" width="100%"><br>
Review period continuity and cross-region global narratives with time-bounded evidence.
</td>
<td width="50%" valign="top">
<strong>📊 Information evaluation · <code>/analytics</code></strong><br>
<img src="docs/screenshots/02-analytics.png" alt="Information evaluation dashboard" width="100%"><br>
Separate current-window information quality from full-history daily, weekly, and monthly baselines.
</td>
</tr>
<tr>
<td width="50%" valign="top">
<strong>🕸️ Relationship graph · <code>/graph</code></strong><br>
<img src="docs/screenshots/05-graph.png" alt="Relationship graph" width="100%"><br>
Explore connections between events, providers, markets, and instruments.
</td>
<td width="50%" valign="top">
<strong>🤖 AI paper trading · <code>/trade</code></strong><br>
<img src="docs/screenshots/trade-dashboard.png" alt="AI paper trading dashboard" width="100%"><br>
Observe the five-role decision, execution, review, summary, and reflection loop.
</td>
</tr>
</table>

Additional page references:

- [3D graph](docs/screenshots/06-graph3d.png)
- [System overview](docs/screenshots/07-system.png)
- [Backup management](docs/screenshots/08-backup.png)
- [AI insight history](docs/screenshots/09-history.png)
- [Configuration and backfill](docs/screenshots/10-config.png)
- [Trade decisions](docs/screenshots/trade-decisions.png), [positions](docs/screenshots/trade-positions.png), [history](docs/screenshots/trade-history.png), and [reflection](docs/screenshots/trade-reflection.png)

## Information evaluation

`/analytics` is designed to answer “how reliable and concentrated is the information in this window?” before making any market interpretation.

- Select 3h, 6h, 24h, 48h, or 7d. All current-window cards and charts use the same exact `[start, end)` interval.
- See data cutoff, covered hours, average news per covered hour, high-urgency share, dominant classification, and top-source concentration.
- View hourly news volume and market-by-hour composition using Asia/Shanghai time buckets. Cross-day buckets retain their date and chronological order.
- Inspect market structure, urgency, language × market coverage, provider ranking, and associated symbols.
- Compare the current window with the previous equal-length window.
- Daily, weekly, and monthly charts are explicitly labeled as full-history baselines; they are not silently filtered to the selected hour window.
- Records that cannot be classified are shown as `Unclassified`, not presented as a real market.

## Asset premium monitoring

`/premium` maintains a category-based registry with a target of up to 550 unique assets. The live valid count can be lower when a provider has no usable price history.

The registry currently separates:

`Stock indices` · `broad equity ETFs` · `sector ETFs` · `country/region ETFs` · `sovereign bonds and rates` · `credit` · `REITs` · `agricultural commodities` · `commodity ETFs` · `precious metals` · `energy` · `industrial metals` · `FX` · `crypto spot` · `crypto ETPs` · `volatility and alternatives`

The page provides:

- Country/exposure filtering scoped to the monitored registry, including China exposure.
- `All assets` and `Core assets` views.
- Clear Chinese display names together with the original ticker.
- Current price and five historical baselines: 200D, 300D, 365D, 400D, and 500D.
- Category cards, data-quality status, and detail rows that follow the selected filter.

The displayed premium is a historical deviation from the selected baseline, not a claim about intrinsic value:

```text
premium = (current price - historical baseline) / historical baseline × 100%
```

Price acquisition uses multiple fallbacks, including yfinance, Binance, Stooq, CoinGecko, Frankfurter, Google Finance, and FRED where applicable. Missing prices remain missing; the system does not fabricate a value.

## Two isolated AI systems

The insight engine keeps period analysis and global narrative analysis separate at the prompt, history, output, and API layers.

| System | Window | Schedule | Main output |
|---|---|---|---|
| Period insights | 1d / 3d / 7d / 30d | Daily around 04:00 | Summary, themes, sector views, and new/continued/resolved status. |
| Global narrative | Rolling 24h across regions | Every 6h | Cross-market viewpoints and event relationships. |

Both systems apply the same data-quality principles without sharing context:

- Every news item sent to the model carries an absolute timestamp and relative age.
- Numeric claims are anchored to the relevant news time; newer conflicting observations take precedence.
- Historical context is injected according to the system’s own rules.
- Generation failures are exposed as failures. The application does not silently invent an insight.

## Autonomous paper trading

The trade workflow is an observation-only paper-trading loop. It does not connect to a broker and does not place real orders.

```text
04:00 period insights → 04:01 Advisor → Executor
                                      │
                         every 6h     ▼
                                  Closer → Summarizer
                                      ▲
                         daily 23:00 │
                                  Reflector
```

| Role | Responsibility |
|---|---|
| Advisor | Creates per-ticker recommendations from the current insight context. |
| Executor | Applies risk checks and simulates fills using daily prices. |
| Closer | Reviews open positions every 6h and applies hard close conditions. |
| Summarizer | Records what worked, what did not, and reusable tags. |
| Reflector | Reviews recent trade history and writes adjustments for the next cycle. |

Default hard limits are:

| Limit | Default |
|---|---:|
| Per-position notional | `$100` |
| Per-ticker open notional | `$500` |
| Daily realized-loss circuit breaker | `-$300` |
| Position-count cap | Unlimited (`MAX_POSITIONS=0`) |

Use the emergency pause endpoint from the trade page or API when the AI workflow must stop. No user confirmation is required for the autonomous paper-trading loop; the user remains the observer and emergency operator.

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

At minimum, review `TV_FETCH_LANGS`. For AI generation, set `MINIMAX_API_KEY`. Set `HTTP_PROXY` only when your network requires it. Authentication is optional:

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
| `MINIMAX_API_KEY` | Enables MiniMax-backed insights/trade reasoning | empty |
| `MINIMAX_MODEL` | AI model name | `MiniMax-M3` |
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

# Recheck missing premium snapshots
python -m scripts.backfill_missing_premium --dry-run
```

Useful read-only endpoints include:

| Endpoint | Data |
|---|---|
| `/api/news` | Filtered news records. |
| `/api/stats` | Current totals by language, market, sector, and country. |
| `/api/analytics?hours=24` | Current information-quality window and series. |
| `/api/analytics/period?type=day` | Full-history period baseline. |
| `/api/runtime` | Anonymous/Cookie runtime status. |
| `/api/insights/*` | Period-insight reads and generation. |
| `/api/global_narrative*` | Global narrative reads and generation. |
| `/api/premium/*` | Premium registry, snapshots, category, and country views. |
| `/api/trade/*` | Paper-trading status, decisions, positions, history, reflection, pause, and resume. |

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
├── core/                          # fetchers, prices, premium registry, risk guard
├── db/                            # SQLite schema, models, repository
├── pipeline/                      # collection, insights, scheduler, paper trading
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

The project is intended for local research and monitoring. News coverage, vendor availability, historical baselines, and AI output quality can all be incomplete. Neither the premium percentage nor the paper-trading output is investment advice.

## License

This repository is maintained as a private research project. Confirm the terms of the upstream data providers and add an explicit open-source license before redistributing the project publicly.
