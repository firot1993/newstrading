import sqlite3
from app.db import init_schema, SCHEMA_VERSION


def test_init_schema_creates_all_tables(memdb: sqlite3.Connection):
    init_schema(memdb)
    tables = {
        row["name"]
        for row in memdb.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )
    }
    assert {
        "watchlist",
        "earnings",
        "news",
        "runs",
        "run_items",
        "settings",
        "schema_version",
    } <= tables


def test_init_schema_is_idempotent(memdb: sqlite3.Connection):
    init_schema(memdb)
    init_schema(memdb)
    row = memdb.execute("SELECT version FROM schema_version").fetchone()
    assert row["version"] == SCHEMA_VERSION


def test_schema_adds_position_value_columns(memdb: sqlite3.Connection):
    init_schema(memdb)

    columns = {
        row["name"]
        for row in memdb.execute("PRAGMA table_info(watchlist)")
    }

    assert {"cost_price", "currency"}.issubset(columns)


def test_earnings_unique_on_ticker_period(memdb: sqlite3.Connection):
    init_schema(memdb)
    memdb.execute(
        "INSERT INTO earnings (ticker, period, updated_at) VALUES (?, ?, ?)",
        ("AAPL.US", "FY26Q1", "2026-04-30T00:00:00"),
    )
    try:
        memdb.execute(
            "INSERT INTO earnings (ticker, period, updated_at) VALUES (?, ?, ?)",
            ("AAPL.US", "FY26Q1", "2026-04-30T00:00:00"),
        )
        assert False, "expected IntegrityError"
    except sqlite3.IntegrityError:
        pass
