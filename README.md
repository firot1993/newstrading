# Newstrading

Local tool that traces daily news and earnings for your Longbridge holdings.
Generates a daily markdown digest and serves a small admin UI.

## Setup

    python -m venv .venv && source .venv/bin/activate
    pip install -e ".[dev]"

## Run

    ./startup.sh

Then open http://127.0.0.1:8765 and:
1. Configure API keys in /settings (Longbridge app key/secret/access token, Gemini API key).
2. Click "Run market data" on the home page to generate today's quote, position, and earnings digest.
3. Click "Run Gemini analysis" to enrich the same digest with news, analyst actions, and commentary.
4. The schedule job fires at the cron time set in /settings (default 08:00 Asia/Hong_Kong).

Optional:

    PORT=9000 ./startup.sh
    ./startup.sh --reload
    ./startup.sh --install

## Credentials

Longbridge credentials can be provided in these ways:

**A) `/settings` page** — paste keys (or a login-file path) in the UI; stored in `data/trace.db`.

**B) `.env` file at repo root** — same convention as the upstream `longport` SDK:

    LONGPORT_APP_KEY=...
    LONGPORT_APP_SECRET=...
    LONGPORT_ACCESS_TOKEN=...
    GEMINI_API_KEY=...

**C) Project-local login file** — put the file at `secrets/longbridge_login.py`.
The `secrets/` directory is ignored by git.

**D) Custom login-file path** — set the path in `/settings` → "Longbridge login file",
or via env var:

    LONGBRIDGE_LOGIN_FILE=/Users/you/Code/login.py

The file must expose one of: `config`, `build_config()`, or `get_config()`,
returning a `longport.openapi.Config` or `longbridge.openapi.Config`. Example:

    # login.py
    from longport.openapi import Config
    config = Config(app_key="...", app_secret="...", access_token="...")

`.env` is loaded automatically at startup.

## Layout

- `digests/YYYY-MM-DD.md` — the human-readable daily digest
- `data/trace.db` — SQLite (earnings, news, runs, settings, watchlist)
- `app/` — Python package

## Test

    pytest

## Spec & plan

- [Spec](docs/superpowers/specs/2026-04-30-newstrading-design.md)
- [Plan](docs/superpowers/plans/2026-04-30-newstrading.md)
