"""Orchestrate one daily run: sync holdings → fetch sources → build digest."""
from __future__ import annotations

import asyncio
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Awaitable, Callable

from app.config import Settings
from app.digest import build
from app.models import SourceResult, Ticker
from app.sources.gemini import fetch as gemini_fetch
from app.sources.longbridge import LongbridgeCreds, fetch as lb_fetch
from app.watchlist import get_active_tickers, sync_holdings


log = logging.getLogger(__name__)
DEFAULT_LB_LOGIN_FILE = Path(__file__).resolve().parents[1] / "secrets" / "longbridge_login.py"


@dataclass
class RunOutcome:
    run_id: int
    digest_path: Path
    ok_count: int
    fail_count: int


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _lb_creds(s: Settings) -> LongbridgeCreds | None:
    """Resolve Longbridge credentials.

    Priority: /settings table → LONGPORT_* environment variables (compatible
    with the upstream `longport` SDK convention and `.env` files).
    """
    k = s.get("longbridge_app_key") or os.getenv("LONGPORT_APP_KEY")
    sec = s.get("longbridge_app_secret") or os.getenv("LONGPORT_APP_SECRET")
    tok = s.get("longbridge_access_token") or os.getenv("LONGPORT_ACCESS_TOKEN")
    if k and sec and tok:
        return LongbridgeCreds(app_key=k, app_secret=sec, access_token=tok)
    return None


def _lb_login_file(s: Settings) -> str | None:
    """Resolve a login-file path (Python module exposing a longport `Config`).

    Priority: /settings → LONGBRIDGE_LOGIN_FILE env var → project-local
    secrets/longbridge_login.py.
    """
    configured = s.get("longbridge_login_file") or os.getenv("LONGBRIDGE_LOGIN_FILE")
    if configured:
        return configured
    if DEFAULT_LB_LOGIN_FILE.exists():
        return str(DEFAULT_LB_LOGIN_FILE)
    return None


async def _fetch_for_ticker(
    ticker: str,
    *,
    today: str,
    gemini_key: str | None,
    gemini_model: str | None,
    lb_creds: LongbridgeCreds | None,
    lb_login_file: str | None,
    include_gemini: bool,
    sem: asyncio.Semaphore,
) -> list[SourceResult]:
    async with sem:
        tasks: list[asyncio.Task[SourceResult]] = [
            asyncio.create_task(lb_fetch(ticker, credentials=lb_creds, login_file=lb_login_file)),
        ]
        if include_gemini:
            tasks.append(asyncio.create_task(
                gemini_fetch(ticker, today=today, api_key=gemini_key, model=gemini_model)
            ))
        return list(await asyncio.gather(*tasks))


async def run_daily(
    *,
    conn: sqlite3.Connection,
    digest_date: str,
    digests_dir: Path,
    trigger: str,                     # 'scheduled' | 'manual' | 'ticker'
    only_ticker: str | None = None,
    include_gemini: bool = False,
    sync_watchlist: bool = True,
) -> RunOutcome:
    cur = conn.execute(
        "INSERT INTO runs (started_at, digest_date, trigger) VALUES (?, ?, ?)",
        (_now_iso(), digest_date, trigger),
    )
    run_id = cur.lastrowid

    settings = Settings(conn)
    creds = _lb_creds(settings)
    login_file = _lb_login_file(settings)
    gemini_key = settings.get("gemini_api_key") or os.getenv("GEMINI_API_KEY")
    gemini_model = settings.get("gemini_model") or os.getenv("GEMINI_MODEL")

    # Sync watchlist unless this is a single-ticker or enrichment re-run.
    if sync_watchlist and only_ticker is None and (creds is not None or login_file):
        try:
            await sync_holdings(conn, creds, snapshot_date=digest_date, login_file=login_file)
        except Exception as e:
            log.exception("watchlist sync failed: %s", e)

    if only_ticker:
        tickers = [only_ticker]
    else:
        tickers = [t.symbol for t in get_active_tickers(conn)]

    max_conc = max(1, settings.get_int("max_concurrency", 5))
    sem = asyncio.Semaphore(max_conc)

    coros = [
        _fetch_for_ticker(
            t,
            today=digest_date,
            gemini_key=gemini_key,
            gemini_model=gemini_model,
            lb_creds=creds,
            lb_login_file=login_file,
            include_gemini=include_gemini,
            sem=sem,
        )
        for t in tickers
    ]
    per_ticker = await asyncio.gather(*coros) if coros else []
    results: dict[str, list[SourceResult]] = {t: rs for t, rs in zip(tickers, per_ticker)}

    digest_out = build(
        conn=conn,
        digest_date=digest_date,
        results=results,
        digests_dir=digests_dir,
    )

    for ticker, rs in results.items():
        for r in rs:
            conn.execute(
                "INSERT INTO run_items (run_id, ticker, source, status, error, duration_ms) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, ticker, r.source, r.status, r.error, r.duration_ms),
            )

    conn.execute(
        "UPDATE runs SET finished_at = ?, ok_count = ?, fail_count = ?, digest_path = ? WHERE id = ?",
        (_now_iso(), digest_out.ok_count, digest_out.fail_count, str(digest_out.path), run_id),
    )

    return RunOutcome(
        run_id=run_id,
        digest_path=digest_out.path,
        ok_count=digest_out.ok_count,
        fail_count=digest_out.fail_count,
    )


async def run_gemini_enrichment(
    *,
    conn: sqlite3.Connection,
    digest_date: str,
    digests_dir: Path,
    trigger: str = "gemini",
    only_ticker: str | None = None,
) -> RunOutcome:
    return await run_daily(
        conn=conn,
        digest_date=digest_date,
        digests_dir=digests_dir,
        trigger=trigger,
        only_ticker=only_ticker,
        include_gemini=True,
        sync_watchlist=False,
    )
