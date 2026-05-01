# Newstrading — Daily Ticker News & Earnings Tracer

**Date:** 2026-04-30
**Status:** Design approved, awaiting implementation plan

## Goal

A local tool that traces the big news for each ticker in the user's Longbridge holdings every day. Earnings is the priority: when each ticker reports, what the consensus expects, and how the actual result compared. Material company news and analyst actions are also tracked. Output is a daily markdown digest, with a small local web admin page to view digests, browse the earnings calendar, and trigger runs.

## Non-goals

- Multi-user / hosted service. This is a single-user local tool, bound to `127.0.0.1`.
- Building a proprietary earnings forecast model. Consensus estimates are sourced from data providers; predictions are not generated quantitatively.
- Mobile push, email, Slack, or other delivery channels. Markdown file + local web UI only.
- Real-time intraday alerts. Daily cadence only.
- Manual watchlist curation UI in v1 (watchlist auto-syncs from Longbridge holdings; add later if needed).

## Sources

- **Longbridge SDK (A)** — watchlist (holdings), quotes, basic news. Strongest for HK/CN coverage.
- **yfinance (B)** — earnings calendar, consensus EPS/revenue, post-release actuals, analyst recommendations. Strongest for US tickers.
- **Gemini with Google Search grounding (E)** — qualitative material news, analyst actions, "what to watch" pre-earnings commentary, post-earnings post-mortem.

## Architecture

One Python process, run locally:

```
┌─────────────────────────────────────────────────┐
│  Local machine                                  │
│                                                 │
│  ┌──────────────┐         ┌──────────────────┐  │
│  │ FastAPI app  │◄────────│  Browser UI      │  │
│  │ (uvicorn)    │         │  localhost:8765  │  │
│  └──────┬───────┘         └──────────────────┘  │
│         │                                       │
│         ▼                                       │
│  ┌──────────────────────────────────┐           │
│  │ SQLite db + digests/*.md files   │           │
│  └──────────────────────────────────┘           │
│         ▲                                       │
│  ┌──────┴───────┐    ┌────────────────────┐     │
│  │ Daily worker │───►│ Longbridge SDK     │     │
│  │ (APScheduler │    │ yfinance           │     │
│  │  in-process) │    │ Gemini + grounding │     │
│  └──────────────┘    └────────────────────┘     │
└─────────────────────────────────────────────────┘
```

**Why one process:** small workload (tens of tickers, once a day), simpler install/debug. Splitting into a worker is mechanical if it ever outgrows this.

**Why SQLite + markdown files (both):** SQLite holds structured data the UI needs to query fast (earnings calendar, run history, ticker metadata, settings). Markdown files hold the human-readable digests — easy to read in an editor, grep, version-control, or share. The DB references digest files by path.

**Stack:** Python 3.12, FastAPI, APScheduler, raw `sqlite3`, Jinja2, HTMX, Tailwind via CDN, `longbridge` SDK, `yfinance`, `google-genai` (Gemini SDK with grounding).

## Components

Five units, each with a single purpose.

### 1. `watchlist`
- Pulls holdings from Longbridge SDK on each run, dedupes, persists snapshot to DB.
- Exposes: `get_active_tickers() -> list[Ticker]`.
- Depends on: Longbridge SDK creds (in `settings` table).

### 2. `sources`
Per-source modules with a uniform shape: `fetch(ticker, date) -> SourceResult` with typed fields. Failures return a `SourceResult` with `status="error"` and `error` populated; they never raise.

- `sources/longbridge.py` — quote, basic news.
- `sources/yfinance.py` — earnings calendar (next report date, period, BMO/AMC), consensus EPS/revenue, post-release actuals, analyst recommendations.
- `sources/gemini.py` — grounded web search for material news, analyst actions, earnings commentary.

### 3. `digest`
- Takes per-ticker `SourceResult`s, merges them, writes a markdown file to `digests/YYYY-MM-DD.md`.
- Upserts structured rows into SQLite: earnings rows keyed on `(ticker, period)`, news rows keyed on `(ticker, digest_date, headline)`.
- Sole writer of digest files and earnings/news rows.

### 4. `scheduler`
- APScheduler cron job in-process. Cron expression and timezone read from `settings`.
- Default: `0 8 * * *` local (8:00 AM). Manual "Run now" calls the same `run_daily(date)` entry point.

### 5. `web`
- FastAPI app. Server-rendered Jinja2 + HTMX. No build step.
- Never calls Longbridge / yfinance / Gemini directly — always goes through `digest` or DB queries.
- Binds to `127.0.0.1` only. No auth.

## Data flow (one daily run)

```
1. scheduler fires (or user clicks "Run now")
        │
        ▼
2. watchlist.get_active_tickers()
        │  → ["AAPL.US", "NVDA.US", "0700.HK", ...]
        ▼
3. for each ticker, in parallel (semaphore=5):
        ├── sources.longbridge.fetch(ticker)  → quote, basic news
        ├── sources.yfinance.fetch(ticker)    → earnings cal, estimates, actuals, analyst rec
        └── sources.gemini.fetch(ticker)      → grounded news + analyst actions + earnings commentary
        │
        ▼
4. digest.build(date, all_results)
        ├── writes digests/YYYY-MM-DD.md
        ├── upserts earnings rows
        ├── upserts news rows
        └── writes runs row + run_items rows
        │
        ▼
5. UI shows latest digest, calendar updates, run history updates
```

**Concurrency:** `asyncio.gather` with a semaphore (default 5) — keeps Gemini and yfinance happy without serializing.

**Failure isolation:**
- One failing source for one ticker → noted in `run_items`, ticker still appears in digest with whatever sources succeeded.
- One failing ticker → same: logged, others continue.
- Missing API key → that source is skipped with "configure in /settings" message in the run log.

**Idempotency:** running the same date twice overwrites the markdown file and upserts DB rows. Safe to re-run.

**Earnings result tracking:**
- *Pre-release:* yfinance gives the upcoming report date and consensus EPS/revenue. Gemini writes the "what to watch" commentary (`pre_commentary`). Earnings row stored with `eps_actual`/`revenue_actual` null.
- *Post-release* (next daily run after report date): yfinance fills in actuals, `surprise_pct` is computed, Gemini writes a short post-mortem (`post_commentary`). Row updated in place. Calendar view shows estimate→actual side by side.

## Pages & UI

Six routes, server-rendered HTML, HTMX for interactivity. Tailwind via CDN — dense, terminal-ish styling.

### `/` — Today's digest
- Renders `digests/<latest>.md` as HTML.
- Top bar: date picker, "Run now" button (HTMX → triggers run, polls status), last-run badge.
- Sidebar: ticker jump-links.

### `/digests` — Digest archive
- Reverse-chronological list of past digests with date + ticker count + run status.

### `/calendar` — Earnings calendar
The centerpiece, given the earnings focus.

- **Upcoming** tab: Ticker · Report date · Period · EPS est · Rev est · Days until · Pre-commentary (expandable).
- **Recent results** tab: Ticker · Report date · EPS est → actual (with surprise %) · Rev est → actual · Reaction · Post-commentary (expandable).
- Sortable by date, surprise %, ticker.

### `/ticker/<symbol>` — Per-ticker detail
- All earnings history collected, all news collected, latest quote.
- "Re-run for this ticker" button.

### `/settings` — Configuration
- API keys: Longbridge (app key/secret/access token), Gemini API key. Stored in `settings` table, masked in UI.
- Schedule: enabled toggle + cron expression + timezone.
- Digest sections: checkboxes for earnings / company news / analyst actions.
- Concurrency: max parallel tickers (default 5).

### `/runs` — Run history & logs
- Table of past runs: started, duration, ok/fail counts, click-through to per-ticker source-level errors.

## Data model

SQLite. Six tables.

```sql
CREATE TABLE watchlist (
    ticker        TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    quantity      REAL,
    market        TEXT,
    PRIMARY KEY (ticker, snapshot_date)
);

CREATE TABLE earnings (
    ticker           TEXT NOT NULL,
    period           TEXT NOT NULL,
    report_date      TEXT,
    report_time      TEXT,
    eps_estimate     REAL,
    eps_actual       REAL,
    revenue_estimate REAL,
    revenue_actual   REAL,
    surprise_pct     REAL,
    pre_commentary   TEXT,
    post_commentary  TEXT,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (ticker, period)
);

CREATE TABLE news (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker       TEXT NOT NULL,
    digest_date  TEXT NOT NULL,
    category     TEXT NOT NULL,        -- 'company' | 'analyst' | 'earnings'
    headline     TEXT NOT NULL,
    summary      TEXT,
    url          TEXT,
    source       TEXT,                 -- 'gemini' | 'yfinance' | 'longbridge'
    published_at TEXT,
    UNIQUE (ticker, digest_date, headline)
);

CREATE TABLE runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    digest_date TEXT NOT NULL,
    trigger     TEXT NOT NULL,         -- 'scheduled' | 'manual' | 'ticker'
    ok_count    INTEGER DEFAULT 0,
    fail_count  INTEGER DEFAULT 0,
    digest_path TEXT
);

CREATE TABLE run_items (
    run_id      INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    ticker      TEXT NOT NULL,
    source      TEXT NOT NULL,
    status      TEXT NOT NULL,          -- 'ok' | 'error'
    error       TEXT,
    duration_ms INTEGER
);

CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
```

## Filesystem layout

```
newstrading/
├── app/                # Python package (FastAPI app, sources, digest, scheduler)
├── digests/            # YYYY-MM-DD.md — the markdown you read
├── data/
│   ├── trace.db        # SQLite
│   └── trace.log       # rotating logs
├── templates/          # Jinja2 templates for the UI
├── static/             # local assets
├── docs/superpowers/specs/
├── pyproject.toml
└── README.md
```

## Error handling

- Each source's `fetch()` catches its own exceptions and returns `SourceResult(status="error", error=str(e))`. Orchestrator never crashes mid-run.
- Gemini: exponential backoff retry (max 3) on rate limit / 5xx. Other errors fail-fast.
- Missing API key → source skipped, "configure in /settings" message logged.
- All errors land in `run_items`, surfaced in `/runs`.

## Testing

- `sources/*` — unit tests with recorded fixtures (VCR-style for HTTP, hand-crafted JSON for SDK responses). No live APIs in tests.
- `digest.build()` — unit tests with synthetic `SourceResult`s; assert on generated markdown + DB rows.
- `web` — smoke tests via FastAPI `TestClient` against an in-memory DB.
- No end-to-end tests against live Gemini / Longbridge — too flaky and burns tokens. Manual verification via "Run now".

## Ops

- Start: `uvicorn app.main:app --port 8765` (or `./trace serve` wrapper).
- Logs: `data/trace.log`, daily rotation.
- Config: everything via `/settings` UI, written to `settings` table. No `.env` required, though Longbridge SDK can also read `~/.longbridge/config.toml` if already configured.
- Backup unit: the whole `newstrading/` directory; git-friendly.
