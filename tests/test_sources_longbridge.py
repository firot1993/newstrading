import sys
import types

import pytest
from unittest.mock import MagicMock, patch
from app.sources.longbridge import (
    fetch,
    _build_quote_ctx,
    _lb_symbol,
    _parse_consensus_estimate,
)


def test_lb_symbol_strips_leading_zeros_for_hk():
    assert _lb_symbol("0700.HK") == "700.HK"
    assert _lb_symbol("AAPL.US") == "AAPL.US"
    assert _lb_symbol("600519.SH") == "600519.SH"


def test_build_quote_ctx_login_file_uses_longport_for_native_config(monkeypatch):
    cfg = object()

    class FakeQuoteContext:
        def __init__(self, config):
            self.config = config

    longport_pkg = types.ModuleType("longport")
    openapi_mod = types.ModuleType("longport.openapi")
    openapi_mod.QuoteContext = FakeQuoteContext
    monkeypatch.setitem(sys.modules, "longport", longport_pkg)
    monkeypatch.setitem(sys.modules, "longport.openapi", openapi_mod)
    monkeypatch.setattr("app.sources.longbridge.load_config_from_login_file", lambda _: cfg)

    ctx = _build_quote_ctx(login_file="/tmp/login.py")

    assert isinstance(ctx, FakeQuoteContext)
    assert ctx.config is cfg


def test_parse_consensus_estimate_uses_first_unreleased_eps_and_revenue():
    payload = {
        "currency": "USD",
        "list": [
            {
                "period_text": "Q1 2026",
                "details": [
                    {"key": "revenue", "estimate": "123456789.0000", "is_released": False},
                    {"key": "eps", "estimate": "1.2345", "is_released": False},
                ],
            },
            {
                "period_text": "Q4 2025",
                "details": [
                    {"key": "eps", "estimate": "2.0", "is_released": True},
                ],
            },
        ],
    }

    estimate = _parse_consensus_estimate(payload)

    assert estimate["period"] == "Q1 2026"
    assert estimate["currency"] == "USD"
    assert estimate["eps_estimate"] == 1.2345
    assert estimate["revenue_estimate"] == 123456789.0
    assert "metrics" in estimate
    assert estimate["metrics"]["eps"]["estimate"] == 1.2345
    assert estimate["metrics"]["revenue"]["estimate"] == 123456789.0


@pytest.mark.asyncio
async def test_fetch_returns_quote_and_consensus_data():
    fake_quote = MagicMock(
        symbol="AAPL.US",
        last_done=212.45,
        prev_close=210.10,
        open=211.00,
        high=213.00,
        low=210.50,
        volume=12345678,
    )
    fake_ctx = MagicMock()
    fake_ctx.quote.return_value = [fake_quote]
    consensus = {
        "currency": "USD",
        "list": [{
            "period_text": "Q1 2026",
            "details": [{"key": "eps", "estimate": "1.23", "is_released": False}],
        }],
    }

    with patch("app.sources.longbridge._build_quote_ctx", return_value=fake_ctx), \
         patch("app.sources.longbridge._run_consensus_cli", return_value=consensus):
        result = await fetch("AAPL.US")
    assert result.status == "ok"
    assert result.data["quote"]["last_done"] == 212.45
    assert result.data["quote"]["prev_close"] == 210.10
    assert result.data["earnings_estimate"]["eps_estimate"] == 1.23
    assert result.data["earnings_estimate"]["period"] == "Q1 2026"


@pytest.mark.asyncio
async def test_fetch_missing_creds_returns_error():
    from app.sources.base import MissingApiKey

    def raises(*a, **kw):
        raise MissingApiKey("longbridge")

    with patch("app.sources.longbridge._build_quote_ctx", side_effect=raises):
        result = await fetch("AAPL.US", credentials=None)
    assert result.status == "error"
    assert "longbridge" in result.error.lower()


@pytest.mark.asyncio
async def test_fetch_returns_error_on_sdk_exception():
    fake_ctx = MagicMock()
    fake_ctx.quote.side_effect = RuntimeError("network down")
    with patch("app.sources.longbridge._build_quote_ctx", return_value=fake_ctx):
        result = await fetch("AAPL.US")
    assert result.status == "error"
    assert "network down" in result.error
