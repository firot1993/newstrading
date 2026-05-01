import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from app.db import init_schema
from app.config import Settings
from app.runner import run_daily, run_gemini_enrichment, RunOutcome, _lb_login_file
from app.models import SourceResult, Ticker


@pytest.fixture
def seeded(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("gemini_api_key", "k")
    s.set("longbridge_app_key", "k")
    s.set("longbridge_app_secret", "s")
    s.set("longbridge_access_token", "t")
    memdb.execute(
        "INSERT INTO watchlist (ticker, snapshot_date, quantity, market) VALUES (?, ?, ?, ?)",
        ("AAPL.US", "2026-04-30", 10, "US"),
    )
    return memdb


def test_lb_login_file_uses_project_local_default(memdb: sqlite3.Connection, tmp_path: Path, monkeypatch):
    init_schema(memdb)
    login_file = tmp_path / "secrets" / "longbridge_login.py"
    login_file.parent.mkdir()
    login_file.write_text("# local login\n", encoding="utf-8")
    monkeypatch.delenv("LONGBRIDGE_LOGIN_FILE", raising=False)
    monkeypatch.setattr("app.runner.DEFAULT_LB_LOGIN_FILE", login_file)

    assert _lb_login_file(Settings(memdb)) == str(login_file)


def test_lb_login_file_prefers_configured_path(memdb: sqlite3.Connection, tmp_path: Path, monkeypatch):
    init_schema(memdb)
    default_login = tmp_path / "secrets" / "longbridge_login.py"
    default_login.parent.mkdir()
    default_login.write_text("# local login\n", encoding="utf-8")
    configured_login = tmp_path / "configured.py"
    monkeypatch.setenv("LONGBRIDGE_LOGIN_FILE", str(configured_login))
    monkeypatch.setattr("app.runner.DEFAULT_LB_LOGIN_FILE", default_login)

    assert _lb_login_file(Settings(memdb)) == str(configured_login)


@pytest.mark.asyncio
async def test_run_daily_writes_run_row(seeded: sqlite3.Connection, tmp_path: Path):
    async def fake_lb(ticker, credentials=None, login_file=None):
        return SourceResult.ok(source="longbridge", ticker=ticker, data={"quote": {"symbol": ticker, "last_done": 1.0, "prev_close": 1.0, "open": 1.0, "high": 1.0, "low": 1.0, "volume": 0}})
    async def fake_gem(ticker, *, today, api_key, model=None):
        return SourceResult.ok(source="gemini", ticker=ticker, data={"material_news": [], "analyst_actions": [], "earnings_commentary": {"phase": "none", "text": ""}})

    with patch("app.runner.lb_fetch", side_effect=fake_lb), \
         patch("app.runner.gemini_fetch", side_effect=fake_gem) as gem_mock, \
         patch("app.runner.sync_holdings") as sync_mock:
        outcome = await run_daily(
            conn=seeded,
            digest_date="2026-04-30",
            digests_dir=tmp_path / "digests",
            trigger="manual",
        )

    assert isinstance(outcome, RunOutcome)
    assert outcome.ok_count == 1
    assert outcome.fail_count == 0
    run = seeded.execute("SELECT * FROM runs ORDER BY id DESC LIMIT 1").fetchone()
    assert run["trigger"] == "manual"
    assert run["digest_path"].endswith("2026-04-30.md")
    gem_mock.assert_not_called()
    items = list(seeded.execute("SELECT * FROM run_items WHERE run_id = ?", (run["id"],)))
    assert len(items) == 1
    assert all(it["status"] == "ok" for it in items)


@pytest.mark.asyncio
async def test_run_daily_logs_per_source_errors(seeded: sqlite3.Connection, tmp_path: Path):
    async def fake_lb(ticker, credentials=None, login_file=None):
        return SourceResult.failure(source="longbridge", ticker=ticker, error="boom")
    with patch("app.runner.lb_fetch", side_effect=fake_lb), \
         patch("app.runner.sync_holdings"):
        outcome = await run_daily(
            conn=seeded,
            digest_date="2026-04-30",
            digests_dir=tmp_path / "digests",
            trigger="manual",
        )

    assert outcome.ok_count == 0
    items = list(seeded.execute("SELECT source, status, error FROM run_items"))
    statuses = {it["source"]: it["status"] for it in items}
    assert statuses == {"longbridge": "error"}


@pytest.mark.asyncio
async def test_run_gemini_enrichment_records_separate_run(seeded: sqlite3.Connection, tmp_path: Path):
    async def fake_lb(ticker, credentials=None, login_file=None):
        return SourceResult.ok(source="longbridge", ticker=ticker, data={"quote": {"symbol": ticker, "last_done": 1.0, "prev_close": 1.0, "open": 1.0, "high": 1.0, "low": 1.0, "volume": 0}})
    async def fake_gem(ticker, *, today, api_key, model=None):
        return SourceResult.ok(source="gemini", ticker=ticker, data={
            "material_news": [{"headline": "Apple ships X"}],
            "analyst_actions": [],
            "earnings_commentary": {"phase": "pre", "text": "Watch services margin."},
        })

    with patch("app.runner.lb_fetch", side_effect=fake_lb), \
         patch("app.runner.gemini_fetch", side_effect=fake_gem), \
         patch("app.runner.sync_holdings") as sync_mock:
        outcome = await run_gemini_enrichment(
            conn=seeded,
            digest_date="2026-04-30",
            digests_dir=tmp_path / "digests",
        )

    sync_mock.assert_not_called()
    run = seeded.execute("SELECT * FROM runs WHERE id = ?", (outcome.run_id,)).fetchone()
    assert run["trigger"] == "gemini"
    items = list(seeded.execute("SELECT source, status FROM run_items WHERE run_id = ?", (run["id"],)))
    assert {it["source"] for it in items} == {"longbridge", "gemini"}
    assert "Apple ships X" in outcome.digest_path.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_run_daily_only_ticker_skips_watchlist_sync(seeded: sqlite3.Connection, tmp_path: Path):
    async def fake_lb(ticker, credentials=None, login_file=None):
        return SourceResult.ok(source="longbridge", ticker=ticker, data={"quote": {"symbol": ticker, "last_done": 1.0, "prev_close": 1.0, "open": 1.0, "high": 1.0, "low": 1.0, "volume": 0}})
    async def fake_gem(ticker, *, today, api_key, model=None):
        return SourceResult.ok(source="gemini", ticker=ticker, data={"material_news": [], "analyst_actions": [], "earnings_commentary": {"phase": "none", "text": ""}})

    with patch("app.runner.lb_fetch", side_effect=fake_lb), \
         patch("app.runner.gemini_fetch", side_effect=fake_gem), \
         patch("app.runner.sync_holdings") as sync_mock:
        await run_daily(
            conn=seeded,
            digest_date="2026-04-30",
            digests_dir=tmp_path / "digests",
            trigger="ticker",
            only_ticker="AAPL.US",
        )
        sync_mock.assert_not_called()
