"""SQLite connection + schema management.

Tables (see docs/superpowers/specs/2026-04-30-newstrading-design.md):
  watchlist, earnings, news, runs, run_items, settings.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS schema_version (
    version INTEGER PRIMARY KEY
);

CREATE TABLE IF NOT EXISTS watchlist (
    ticker        TEXT NOT NULL,
    snapshot_date TEXT NOT NULL,
    quantity      REAL,
    cost_price    REAL,
    currency      TEXT,
    market        TEXT,
    PRIMARY KEY (ticker, snapshot_date)
);

CREATE TABLE IF NOT EXISTS earnings (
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

CREATE TABLE IF NOT EXISTS news (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker       TEXT NOT NULL,
    digest_date  TEXT NOT NULL,
    category     TEXT NOT NULL,
    headline     TEXT NOT NULL,
    summary      TEXT,
    url          TEXT,
    source       TEXT,
    published_at TEXT,
    UNIQUE (ticker, digest_date, headline)
);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    digest_date TEXT NOT NULL,
    trigger     TEXT NOT NULL,
    ok_count    INTEGER DEFAULT 0,
    fail_count  INTEGER DEFAULT 0,
    digest_path TEXT
);

CREATE TABLE IF NOT EXISTS run_items (
    run_id      INTEGER NOT NULL REFERENCES runs(id) ON DELETE CASCADE,
    ticker      TEXT NOT NULL,
    source      TEXT NOT NULL,
    status      TEXT NOT NULL,
    error       TEXT,
    duration_ms INTEGER
);

CREATE INDEX IF NOT EXISTS idx_run_items_run ON run_items(run_id);
CREATE INDEX IF NOT EXISTS idx_news_ticker_date ON news(ticker, digest_date);
CREATE INDEX IF NOT EXISTS idx_earnings_report_date ON earnings(report_date);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect(db_path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA_SQL)
    _ensure_column(conn, "watchlist", "cost_price", "REAL")
    _ensure_column(conn, "watchlist", "currency", "TEXT")
    _ensure_column(conn, "earnings", "lb_consensus_json", "TEXT")
    conn.execute(
        "INSERT OR REPLACE INTO schema_version (version) VALUES (?)",
        (SCHEMA_VERSION,),
    )


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, column_type: str) -> None:
    columns = {
        row["name"]
        for row in conn.execute(f"PRAGMA table_info({table})")
    }
    if column not in columns:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {column_type}")
