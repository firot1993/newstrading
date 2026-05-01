import sqlite3
from pathlib import Path

import pytest

from app.db import init_schema
from app.digest import build, DigestResult
from app.models import SourceResult


def _gem_result(ticker, *, news=None, analyst=None, commentary=None):
    return SourceResult.ok(
        source="gemini",
        ticker=ticker,
        data={
            "material_news": news or [],
            "analyst_actions": analyst or [],
            "earnings_commentary": commentary or {"phase": "none", "text": ""},
        },
    )


def _lb_result(ticker, *, last=212.45, prev=210.10, estimate=None, recent=None):
    return SourceResult.ok(
        source="longbridge",
        ticker=ticker,
        data={
            "quote": {
                "symbol": ticker, "last_done": last, "prev_close": prev,
                "open": last, "high": last, "low": last, "volume": 1000,
            },
            "earnings_estimate": estimate,
            "recent_earnings": recent or [],
        },
    )


def test_build_writes_markdown_and_rows(memdb: sqlite3.Connection, tmp_path: Path):
    init_schema(memdb)
    memdb.execute(
        "INSERT INTO watchlist (ticker, snapshot_date, quantity, cost_price, currency, market) VALUES (?, ?, ?, ?, ?, ?)",
        ("AAPL.US", "2026-04-30", 10, 260.0, "USD", "US"),
    )
    digests_dir = tmp_path / "digests"
    results = {
        "AAPL.US": [
            _gem_result(
                "AAPL.US",
                news=[{"headline": "Apple ships X", "summary": "Big launch", "url": "https://a", "published_at": "2026-04-29"}],
                analyst=[{"headline": "GS upgrade", "summary": "PT 250", "url": "https://gs", "published_at": "2026-04-29"}],
                commentary={"phase": "pre", "text": "Watch services margin."},
            ),
            _lb_result(
                "AAPL.US",
                estimate={
                    "period": "Q2 2026",
                    "report_date": "2026-05-02",
                    "eps_estimate": 2.25,
                    "revenue_estimate": 98e9,
                    "currency": "USD",
                },
            ),
        ],
    }

    out = build(
        conn=memdb,
        digest_date="2026-04-30",
        results=results,
        digests_dir=digests_dir,
    )
    assert isinstance(out, DigestResult)
    assert out.path.exists()
    md = out.path.read_text()
    assert "AAPL.US" in md
    assert "Position:** 10" in md
    assert "Total value:** 2,124.50 USD" in md
    assert "P/L:** -475.50 (-18.29%)" in md
    assert "2026-05-02" in md
    assert "EPS estimate: 2.25" in md
    assert "Apple ships X" in md
    assert "Watch services margin." in md

    # earnings row
    e = memdb.execute(
        "SELECT * FROM earnings WHERE ticker = ? ", ("AAPL.US",)
    ).fetchone()
    assert e["report_date"] == "2026-05-02"
    assert e["eps_estimate"] == 2.25
    assert e["revenue_estimate"] == 98e9
    assert e["pre_commentary"] == "Watch services margin."

    # news rows
    cnt = memdb.execute("SELECT COUNT(*) AS n FROM news WHERE ticker='AAPL.US'").fetchone()["n"]
    assert cnt == 2  # one company, one analyst


def test_build_idempotent_overwrites(memdb: sqlite3.Connection, tmp_path: Path):
    init_schema(memdb)
    results = {"AAPL.US": [_lb_result("AAPL.US", recent=[
        {"period": "Q1 2026", "report_date": "2026-02-01", "eps_estimate": 2.10, "eps_actual": 2.31, "surprise_pct": 10.0}
    ])]}
    digests_dir = tmp_path / "digests"
    build(conn=memdb, digest_date="2026-04-30", results=results, digests_dir=digests_dir)
    build(conn=memdb, digest_date="2026-04-30", results=results, digests_dir=digests_dir)
    n = memdb.execute("SELECT COUNT(*) AS n FROM earnings WHERE ticker='AAPL.US'").fetchone()["n"]
    assert n == 1


def test_build_handles_error_results_gracefully(memdb: sqlite3.Connection, tmp_path: Path):
    init_schema(memdb)
    results = {
        "AAPL.US": [
            SourceResult.failure(source="gemini", ticker="AAPL.US", error="boom"),
            SourceResult.failure(source="longbridge", ticker="AAPL.US", error="boom"),
        ],
    }
    out = build(conn=memdb, digest_date="2026-04-30", results=results, digests_dir=tmp_path / "digests")
    md = out.path.read_text()
    assert "AAPL.US" in md
    assert "boom" in md
