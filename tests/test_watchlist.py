import sqlite3
import sys
import types
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from app.db import init_schema
from app.watchlist import _build_trade_ctx, sync_holdings, get_active_tickers
from app.sources.longbridge import LongbridgeCreds


def _fake_positions():
    pos1 = MagicMock(symbol="AAPL.US", quantity=10, cost_price=260.0, currency="USD")
    pos2 = MagicMock(symbol="700.HK", quantity=200, cost_price=450.0, currency="HKD")
    chan = MagicMock(positions=[pos1, pos2])
    resp = MagicMock(channels=[chan])
    return resp


def test_build_trade_ctx_login_file_uses_longport_for_native_config(monkeypatch):
    cfg = object()

    class FakeTradeContext:
        def __init__(self, config):
            self.config = config

    longport_pkg = types.ModuleType("longport")
    openapi_mod = types.ModuleType("longport.openapi")
    openapi_mod.TradeContext = FakeTradeContext
    monkeypatch.setitem(sys.modules, "longport", longport_pkg)
    monkeypatch.setitem(sys.modules, "longport.openapi", openapi_mod)
    monkeypatch.setattr("app.watchlist.load_config_from_login_file", lambda _: cfg)

    ctx = _build_trade_ctx(login_file="/tmp/login.py")

    assert isinstance(ctx, FakeTradeContext)
    assert ctx.config is cfg


def test_build_trade_ctx_login_file_uses_config_import_package(monkeypatch, tmp_path):
    LongportConfig = type("Config", (), {"__module__": "builtins"})
    LongbridgeConfig = type("Config", (), {"__module__": "builtins"})

    class LongportTradeContext:
        def __init__(self, config):
            if not isinstance(config, LongportConfig):
                raise TypeError("argument 'config': 'Config' object cannot be cast as 'Config'")
            self.config = config

    class LongbridgeTradeContext:
        def __init__(self, config):
            if not isinstance(config, LongbridgeConfig):
                raise TypeError("argument 'config': 'Config' object cannot be cast as 'Config'")
            self.config = config

    longport_pkg = types.ModuleType("longport")
    longport_openapi = types.ModuleType("longport.openapi")
    longport_openapi.Config = LongportConfig
    longport_openapi.TradeContext = LongportTradeContext
    longbridge_pkg = types.ModuleType("longbridge")
    longbridge_openapi = types.ModuleType("longbridge.openapi")
    longbridge_openapi.Config = LongbridgeConfig
    longbridge_openapi.TradeContext = LongbridgeTradeContext
    monkeypatch.setitem(sys.modules, "longport", longport_pkg)
    monkeypatch.setitem(sys.modules, "longport.openapi", longport_openapi)
    monkeypatch.setitem(sys.modules, "longbridge", longbridge_pkg)
    monkeypatch.setitem(sys.modules, "longbridge.openapi", longbridge_openapi)

    login_file = tmp_path / "login.py"
    login_file.write_text(
        "from longbridge.openapi import Config\nconfig = Config()\n",
        encoding="utf-8",
    )

    ctx = _build_trade_ctx(login_file=str(login_file))

    assert isinstance(ctx, LongbridgeTradeContext)
    assert isinstance(ctx.config, LongbridgeConfig)


@pytest.mark.asyncio
async def test_sync_holdings_writes_snapshot(memdb: sqlite3.Connection):
    init_schema(memdb)
    fake_ctx = MagicMock()
    fake_ctx.stock_positions.return_value = _fake_positions()
    creds = LongbridgeCreds("k", "s", "t")
    with patch("app.watchlist._build_trade_ctx", return_value=fake_ctx):
        n = await sync_holdings(memdb, creds, snapshot_date="2026-04-30")
    assert n == 2
    rows = list(memdb.execute(
        "SELECT ticker, quantity, cost_price, currency, market FROM watchlist WHERE snapshot_date='2026-04-30' ORDER BY ticker"
    ))
    assert rows[0]["ticker"] == "0700.HK"
    assert rows[0]["market"] == "HK"
    assert rows[0]["cost_price"] == 450.0
    assert rows[0]["currency"] == "HKD"
    assert rows[1]["ticker"] == "AAPL.US"
    assert rows[1]["market"] == "US"
    assert rows[1]["cost_price"] == 260.0
    assert rows[1]["currency"] == "USD"


@pytest.mark.asyncio
async def test_get_active_tickers_returns_latest_snapshot(memdb: sqlite3.Connection):
    init_schema(memdb)
    memdb.execute(
        "INSERT INTO watchlist (ticker, snapshot_date, quantity, market) VALUES (?, ?, ?, ?)",
        ("AAPL.US", "2026-04-29", 10, "US"),
    )
    memdb.execute(
        "INSERT INTO watchlist (ticker, snapshot_date, quantity, market) VALUES (?, ?, ?, ?)",
        ("NVDA.US", "2026-04-30", 5, "US"),
    )
    tickers = get_active_tickers(memdb)
    syms = [t.symbol for t in tickers]
    assert syms == ["NVDA.US"]


@pytest.mark.asyncio
async def test_get_active_tickers_empty_when_no_snapshots(memdb: sqlite3.Connection):
    init_schema(memdb)
    assert get_active_tickers(memdb) == []
