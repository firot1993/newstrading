"""Watchlist: pull Longbridge holdings, persist a daily snapshot."""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import date
from typing import Any

from app.models import Ticker
from app.sources.longbridge import (
    LongbridgeCreds,
    _openapi_module_for_config,
    load_config_from_login_file,
)


def _build_trade_ctx(
    creds: LongbridgeCreds | None = None,
    *,
    login_file: str | None = None,
):
    if login_file:
        cfg = load_config_from_login_file(login_file)
        mod = _openapi_module_for_config(cfg)
        return mod.TradeContext(cfg)
    if creds is None:
        raise RuntimeError("longbridge credentials not configured")
    from longport.openapi import Config, TradeContext
    cfg = Config(
        app_key=creds.app_key,
        app_secret=creds.app_secret,
        access_token=creds.access_token,
    )
    return TradeContext(cfg)


def _market_of(symbol: str) -> str:
    if symbol.endswith(".HK"):
        return "HK"
    if symbol.endswith(".US"):
        return "US"
    if symbol.endswith(".SH"):
        return "SH"
    if symbol.endswith(".SZ"):
        return "SZ"
    if symbol.endswith(".SG"):
        return "SG"
    return "OTHER"


def _safe_float(value: Any) -> float | None:
    try:
        if value in (None, ""):
            return None
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out:
        return None
    return out


async def sync_holdings(
    conn: sqlite3.Connection,
    creds: LongbridgeCreds | None = None,
    *,
    snapshot_date: str | None = None,
    login_file: str | None = None,
) -> int:
    """Pull holdings, write a snapshot row per (ticker, date). Returns count."""
    snap = snapshot_date or date.today().isoformat()

    def _pull() -> list[tuple[str, float, float | None, str | None]]:
        ctx = _build_trade_ctx(creds, login_file=login_file)
        resp = ctx.stock_positions()
        out: list[tuple[str, float, float | None, str | None]] = []
        for chan in getattr(resp, "channels", []) or []:
            for pos in getattr(chan, "positions", []) or []:
                sym = Ticker.normalize(getattr(pos, "symbol", ""))
                qty = float(getattr(pos, "quantity", 0) or 0)
                cost_price = _safe_float(getattr(pos, "cost_price", None))
                currency = getattr(pos, "currency", None)
                out.append((sym, qty, cost_price, currency))
        return out

    rows = await asyncio.to_thread(_pull)
    for sym, qty, cost_price, currency in rows:
        conn.execute(
            "INSERT OR REPLACE INTO watchlist "
            "(ticker, snapshot_date, quantity, cost_price, currency, market) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (sym, snap, qty, cost_price, currency, _market_of(sym)),
        )
    return len(rows)


def get_active_tickers(conn: sqlite3.Connection) -> list[Ticker]:
    """Return tickers from the most recent snapshot date."""
    latest = conn.execute(
        "SELECT MAX(snapshot_date) AS d FROM watchlist"
    ).fetchone()
    if not latest or latest["d"] is None:
        return []
    rows = conn.execute(
        "SELECT ticker, quantity, market FROM watchlist WHERE snapshot_date = ? ORDER BY ticker",
        (latest["d"],),
    ).fetchall()
    return [
        Ticker(symbol=r["ticker"], market=r["market"], quantity=r["quantity"])
        for r in rows
    ]
