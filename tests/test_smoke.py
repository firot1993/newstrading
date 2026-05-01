"""End-to-end smoke: stub all sources, run a daily run via the runner, then hit pages."""
import sqlite3
from pathlib import Path
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient

from app.models import SourceResult


@pytest.mark.asyncio
async def test_smoke_full_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()
    conn = app.state.conn

    conn.execute(
        "INSERT INTO watchlist (ticker, snapshot_date, quantity, market) VALUES (?, ?, ?, ?)",
        ("AAPL.US", "2026-04-30", 10, "US"),
    )

    async def fake_lb(ticker, credentials=None, login_file=None):
        return SourceResult.ok(
            source="longbridge", ticker=ticker,
            data={
                "quote": {"symbol": ticker, "last_done": 212.0, "prev_close": 210.0, "open": 211.0, "high": 213.0, "low": 210.5, "volume": 1000},
                "earnings_estimate": {
                    "period": "Q2 2026",
                    "report_date": "2026-05-02",
                    "eps_estimate": 2.10,
                    "revenue_estimate": 98e9,
                    "currency": "USD",
                },
                "recent_earnings": [{"period": "Q1 2026", "report_date": "2026-02-01", "eps_estimate": 2.00, "eps_actual": 2.20, "surprise_pct": 10.0}],
            },
        )
    async def fake_gem(ticker, *, today, api_key, model=None):
        return SourceResult.ok(
            source="gemini", ticker=ticker,
            data={
                "material_news": [{"headline": "Apple ships X", "summary": "big", "url": "https://x", "published_at": today}],
                "analyst_actions": [{"headline": "GS upgrade", "summary": "PT 250", "url": "https://gs", "published_at": today}],
                "earnings_commentary": {"phase": "pre", "text": "Watch services margin."},
            },
        )

    from app.runner import run_daily
    with patch("app.runner.lb_fetch", side_effect=fake_lb), \
         patch("app.runner.gemini_fetch", side_effect=fake_gem), \
         patch("app.runner.sync_holdings"):
        outcome = await run_daily(
            conn=conn,
            digest_date="2026-04-30",
            digests_dir=Path(tmp_path / "digests"),
            trigger="manual",
        )
    assert outcome.ok_count == 1

    with TestClient(app) as c:
        for path in ["/", "/calendar", "/digests", "/runs", "/ticker/AAPL.US", "/settings"]:
            resp = c.get(path, follow_redirects=True)
            assert resp.status_code == 200, f"{path} → {resp.status_code}"
            if path in ("/", "/calendar", "/digests", "/ticker/AAPL.US"):
                assert "AAPL.US" in resp.text, f"AAPL.US missing from {path}"
