# Newstrading Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A local Python tool that traces daily news and earnings for tickers in the user's Longbridge holdings. Generates a daily markdown digest and serves a small local FastAPI admin UI to view digests, browse the earnings calendar, and trigger runs.

**Architecture:** Single-process Python app. FastAPI serves a server-rendered Jinja2 + HTMX UI on `127.0.0.1:8765`. APScheduler runs in-process and fires `run_daily()` on a cron schedule. `run_daily()` pulls tickers from Longbridge holdings, calls three source modules (Longbridge, yfinance, Gemini-with-grounding) per ticker with bounded concurrency, then `digest.build()` writes a markdown file to `digests/` and upserts structured rows to SQLite. Sources isolate failures by returning `SourceResult(status="error", ...)` instead of raising.

**Tech Stack:** Python 3.12, FastAPI, uvicorn, APScheduler, raw `sqlite3`, Jinja2, HTMX, Tailwind via CDN, `longbridge` SDK, `yfinance`, `google-genai` (Gemini SDK with grounding), `pytest`, `pytest-asyncio`.

**Spec:** [`docs/superpowers/specs/2026-04-30-newstrading-design.md`](../specs/2026-04-30-newstrading-design.md)

---

## Task 1: Project scaffold

**Files:**
- Create: `pyproject.toml`
- Create: `.gitignore`
- Create: `app/__init__.py` (empty)
- Create: `tests/__init__.py` (empty)
- Create: `tests/conftest.py`
- Create: `README.md`

- [ ] **Step 1: Create `pyproject.toml`**

```toml
[project]
name = "newstrading"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = [
    "fastapi>=0.115",
    "uvicorn[standard]>=0.32",
    "apscheduler>=3.10",
    "jinja2>=3.1",
    "python-multipart>=0.0.9",
    "yfinance>=0.2.50",
    "longport>=3.0",
    "google-genai>=0.3",
    "markdown>=3.7",
    "httpx>=0.27",
]

[project.optional-dependencies]
dev = [
    "pytest>=8.3",
    "pytest-asyncio>=0.24",
    "pytest-cov>=5.0",
]

[build-system]
requires = ["setuptools>=68"]
build-backend = "setuptools.build_meta"

[tool.setuptools.packages.find]
include = ["app*"]

[tool.pytest.ini_options]
asyncio_mode = "auto"
testpaths = ["tests"]
```

> Note: the official Longbridge Python SDK package is `longport`. Imports use `from longport.openapi import ...`.

- [ ] **Step 2: Create `.gitignore`**

```
__pycache__/
*.pyc
.venv/
data/
digests/
.pytest_cache/
.coverage
*.egg-info/
build/
dist/
```

- [ ] **Step 3: Create empty `app/__init__.py` and `tests/__init__.py`**

```bash
: > app/__init__.py
: > tests/__init__.py
```

- [ ] **Step 4: Create `tests/conftest.py`**

```python
import sqlite3
import pytest


@pytest.fixture
def memdb() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    yield conn
    conn.close()
```

- [ ] **Step 5: Create `README.md`**

```markdown
# Newstrading

Local tool that traces daily news and earnings for your Longbridge holdings.

## Setup

    python -m venv .venv && source .venv/bin/activate
    pip install -e ".[dev]"

## Run

    uvicorn app.main:app --port 8765

Then open http://127.0.0.1:8765 and configure API keys in /settings.

## Test

    pytest
```

- [ ] **Step 6: Verify install works**

```bash
python -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"
```

Expected: install completes without error.

- [ ] **Step 7: Run pytest (no tests yet)**

```bash
pytest
```

Expected: "no tests ran" — exit 5 is acceptable here. (If your CI treats exit 5 as failure, add `--no-header --co` later.)

- [ ] **Step 8: Init git and commit**

```bash
git init
git add pyproject.toml .gitignore app/ tests/ README.md
git commit -m "chore: project scaffold"
```

---

## Task 2: SQLite schema + connection helper

**Files:**
- Create: `app/db.py`
- Create: `tests/test_db.py`

- [ ] **Step 1: Write the failing test**

`tests/test_db.py`:

```python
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
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_db.py -v
```

Expected: ImportError — `app.db` doesn't exist yet.

- [ ] **Step 3: Implement `app/db.py`**

```python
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
    conn = sqlite3.connect(str(db_path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA_SQL)
    conn.execute(
        "INSERT OR REPLACE INTO schema_version (version) VALUES (?)",
        (SCHEMA_VERSION,),
    )
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_db.py -v
```

Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add app/db.py tests/test_db.py
git commit -m "feat(db): SQLite schema + init helper"
```

---

## Task 3: Settings store (key-value over the `settings` table)

**Files:**
- Create: `app/config.py`
- Create: `tests/test_config.py`

- [ ] **Step 1: Write the failing test**

`tests/test_config.py`:

```python
import sqlite3
from app.db import init_schema
from app.config import Settings


def test_set_and_get(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("gemini_api_key", "abc123")
    assert s.get("gemini_api_key") == "abc123"


def test_get_missing_returns_default(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    assert s.get("nope", default="x") == "x"


def test_set_overwrites(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("k", "v1")
    s.set("k", "v2")
    assert s.get("k") == "v2"


def test_get_bool(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("schedule_enabled", "true")
    assert s.get_bool("schedule_enabled") is True
    s.set("schedule_enabled", "false")
    assert s.get_bool("schedule_enabled") is False
    assert s.get_bool("missing", default=True) is True


def test_get_int(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("max_concurrency", "7")
    assert s.get_int("max_concurrency") == 7
    assert s.get_int("missing", default=5) == 5


def test_all_returns_dict(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("a", "1")
    s.set("b", "2")
    assert s.all() == {"a": "1", "b": "2"}
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_config.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/config.py`**

```python
"""Key-value settings backed by the `settings` table."""
from __future__ import annotations

import sqlite3


DEFAULTS: dict[str, str] = {
    "schedule_enabled": "true",
    "schedule_cron": "0 8 * * *",
    "schedule_tz": "Asia/Hong_Kong",
    "max_concurrency": "5",
    "section_earnings": "true",
    "section_company": "true",
    "section_analyst": "true",
}


class Settings:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def get(self, key: str, default: str | None = None) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
        if row is not None:
            return row["value"]
        if key in DEFAULTS:
            return DEFAULTS[key]
        return default

    def get_bool(self, key: str, default: bool = False) -> bool:
        v = self.get(key)
        if v is None:
            return default
        return v.strip().lower() in ("1", "true", "yes", "on")

    def get_int(self, key: str, default: int = 0) -> int:
        v = self.get(key)
        if v is None:
            return default
        try:
            return int(v)
        except ValueError:
            return default

    def set(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def all(self) -> dict[str, str]:
        return {
            row["key"]: row["value"]
            for row in self._conn.execute("SELECT key, value FROM settings")
        }
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_config.py -v
```

Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add app/config.py tests/test_config.py
git commit -m "feat(config): key-value settings store"
```

---

## Task 4: Core models (dataclasses)

**Files:**
- Create: `app/models.py`
- Create: `tests/test_models.py`

- [ ] **Step 1: Write the failing test**

`tests/test_models.py`:

```python
from app.models import Ticker, SourceResult, EarningsData, NewsItem


def test_ticker_normalize():
    assert Ticker.normalize("aapl") == "AAPL.US"
    assert Ticker.normalize("AAPL.US") == "AAPL.US"
    assert Ticker.normalize("0700.HK") == "0700.HK"
    assert Ticker.normalize("700.hk") == "0700.HK"
    assert Ticker.normalize("600519.SH") == "600519.SH"


def test_source_result_ok():
    r = SourceResult.ok(source="yfinance", ticker="AAPL.US", data={"x": 1})
    assert r.status == "ok"
    assert r.error is None
    assert r.data == {"x": 1}


def test_source_result_error():
    r = SourceResult.failure(source="gemini", ticker="AAPL.US", error="rate limit")
    assert r.status == "error"
    assert r.error == "rate limit"
    assert r.data == {}


def test_earnings_data_surprise_pct():
    e = EarningsData(
        ticker="AAPL.US",
        period="FY26Q1",
        eps_estimate=2.10,
        eps_actual=2.31,
    )
    assert e.surprise_pct() is not None
    assert round(e.surprise_pct(), 2) == 10.0


def test_earnings_data_surprise_pct_none_when_missing():
    e = EarningsData(ticker="AAPL.US", period="FY26Q1", eps_estimate=2.10)
    assert e.surprise_pct() is None


def test_news_item_minimal():
    n = NewsItem(ticker="AAPL.US", category="company", headline="X")
    assert n.url is None
    assert n.source is None
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_models.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/models.py`**

```python
"""Core dataclasses passed between modules."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Literal


_HK_RE = re.compile(r"^\d+\.HK$", re.IGNORECASE)
_US_RE = re.compile(r"^[A-Z.\-]+(\.US)?$", re.IGNORECASE)


@dataclass(frozen=True)
class Ticker:
    symbol: str  # canonical form, e.g. "AAPL.US", "0700.HK"
    market: str  # "US" | "HK" | "SH" | "SZ" | "SG" | "CRYPTO"
    quantity: float | None = None

    @staticmethod
    def normalize(raw: str) -> str:
        s = raw.strip().upper()
        if "." in s:
            base, suffix = s.rsplit(".", 1)
            if suffix == "HK":
                return f"{int(base):04d}.HK"
            return f"{base}.{suffix}"
        return f"{s}.US"


Status = Literal["ok", "error"]


@dataclass
class SourceResult:
    source: str
    ticker: str
    status: Status
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    duration_ms: int = 0

    @classmethod
    def ok(cls, *, source: str, ticker: str, data: dict[str, Any], duration_ms: int = 0) -> "SourceResult":
        return cls(source=source, ticker=ticker, status="ok", data=data, duration_ms=duration_ms)

    @classmethod
    def failure(cls, *, source: str, ticker: str, error: str, duration_ms: int = 0) -> "SourceResult":
        return cls(source=source, ticker=ticker, status="error", error=error, duration_ms=duration_ms)


@dataclass
class EarningsData:
    ticker: str
    period: str
    report_date: str | None = None       # YYYY-MM-DD
    report_time: str | None = None       # "BMO" / "AMC"
    eps_estimate: float | None = None
    eps_actual: float | None = None
    revenue_estimate: float | None = None
    revenue_actual: float | None = None
    pre_commentary: str | None = None
    post_commentary: str | None = None

    def surprise_pct(self) -> float | None:
        if self.eps_estimate in (None, 0) or self.eps_actual is None:
            return None
        return (self.eps_actual - self.eps_estimate) / abs(self.eps_estimate) * 100.0


@dataclass
class NewsItem:
    ticker: str
    category: Literal["company", "analyst", "earnings"]
    headline: str
    summary: str | None = None
    url: str | None = None
    source: str | None = None
    published_at: str | None = None
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_models.py -v
```

Expected: 6 passed.

- [ ] **Step 5: Commit**

```bash
git add app/models.py tests/test_models.py
git commit -m "feat(models): core dataclasses"
```

---

## Task 5: Source base — `SourceResult` retry + timing helper

**Files:**
- Create: `app/sources/__init__.py` (empty)
- Create: `app/sources/base.py`
- Create: `tests/test_sources_base.py`

- [ ] **Step 1: Write the failing test**

`tests/test_sources_base.py`:

```python
import asyncio
import pytest
from app.sources.base import run_with_retry, MissingApiKey


@pytest.mark.asyncio
async def test_run_with_retry_returns_first_success():
    calls = {"n": 0}

    async def f():
        calls["n"] += 1
        return "ok"

    assert await run_with_retry(f, max_attempts=3) == "ok"
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_run_with_retry_retries_then_succeeds():
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("boom")
        return "ok"

    assert await run_with_retry(flaky, max_attempts=3, base_delay=0.0) == "ok"
    assert calls["n"] == 3


@pytest.mark.asyncio
async def test_run_with_retry_raises_after_exhaustion():
    async def always_fails():
        raise RuntimeError("nope")

    with pytest.raises(RuntimeError, match="nope"):
        await run_with_retry(always_fails, max_attempts=2, base_delay=0.0)


@pytest.mark.asyncio
async def test_run_with_retry_does_not_retry_on_non_retriable():
    calls = {"n": 0}

    async def auth_err():
        calls["n"] += 1
        raise MissingApiKey("gemini")

    with pytest.raises(MissingApiKey):
        await run_with_retry(auth_err, max_attempts=3, base_delay=0.0)
    assert calls["n"] == 1
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_sources_base.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/sources/__init__.py` and `app/sources/base.py`**

`app/sources/__init__.py`: empty file.

`app/sources/base.py`:

```python
"""Shared helpers for source modules."""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, TypeVar


class MissingApiKey(Exception):
    """Raised when a required API key is not configured. Not retried."""


T = TypeVar("T")


async def run_with_retry(
    fn: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.5,
) -> T:
    """Run `fn` with exponential backoff. Does not retry MissingApiKey."""
    last: BaseException | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await fn()
        except MissingApiKey:
            raise
        except Exception as e:
            last = e
            if attempt == max_attempts:
                break
            await asyncio.sleep(base_delay * (2 ** (attempt - 1)))
    assert last is not None
    raise last


def now_ms() -> int:
    return int(time.monotonic() * 1000)
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_sources_base.py -v
```

Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add app/sources/ tests/test_sources_base.py
git commit -m "feat(sources): retry helper + MissingApiKey"
```

---

## Task 6: yfinance source

**Files:**
- Create: `app/sources/yfinance_src.py`
- Create: `tests/test_sources_yfinance.py`

- [ ] **Step 1: Write the failing test**

`tests/test_sources_yfinance.py`:

```python
import pytest
from unittest.mock import patch, MagicMock
from app.sources.yfinance_src import fetch


class FakeTicker:
    """Mimics yfinance.Ticker just enough for fetch()."""
    def __init__(self, symbol):
        self.symbol = symbol
        self.calendar = {
            "Earnings Date": ["2026-05-02"],
            "EPS Estimate": [2.10],
            "Revenue Estimate": [98_000_000_000],
        }
        self.recommendations_summary = MagicMock()
        # quarterly earnings_dates DataFrame stub
        import pandas as pd
        self._earnings_dates = pd.DataFrame(
            {
                "EPS Estimate": [2.10, 1.95],
                "Reported EPS": [2.31, None],
                "Surprise(%)": [10.0, None],
            },
            index=pd.to_datetime(["2026-02-01", "2026-05-02"]),
        )
        self.info = {"quoteType": "EQUITY", "shortName": "Apple"}

    def get_earnings_dates(self, limit=4):
        return self._earnings_dates


@pytest.mark.asyncio
async def test_fetch_returns_ok_with_next_earnings():
    with patch("yfinance.Ticker", FakeTicker):
        result = await fetch("AAPL.US")
    assert result.status == "ok"
    assert result.source == "yfinance"
    assert result.ticker == "AAPL.US"
    upcoming = result.data["upcoming_earnings"]
    assert upcoming["report_date"] == "2026-05-02"
    assert upcoming["eps_estimate"] == 2.10


@pytest.mark.asyncio
async def test_fetch_includes_recent_actuals_when_available():
    with patch("yfinance.Ticker", FakeTicker):
        result = await fetch("AAPL.US")
    recent = result.data["recent_earnings"]
    assert any(r["eps_actual"] == 2.31 for r in recent)


@pytest.mark.asyncio
async def test_fetch_strips_us_suffix_for_yfinance():
    captured = {}
    class CapturingTicker(FakeTicker):
        def __init__(self, symbol):
            captured["symbol"] = symbol
            super().__init__(symbol)
    with patch("yfinance.Ticker", CapturingTicker):
        await fetch("AAPL.US")
    assert captured["symbol"] == "AAPL"


@pytest.mark.asyncio
async def test_fetch_returns_error_on_exception():
    def boom(symbol):
        raise RuntimeError("yf down")
    with patch("yfinance.Ticker", boom):
        result = await fetch("AAPL.US")
    assert result.status == "error"
    assert "yf down" in result.error
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_sources_yfinance.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/sources/yfinance_src.py`**

```python
"""yfinance source: earnings dates, consensus, actuals, analyst recs.

Strongest for US tickers. We strip the .US suffix when calling yfinance,
and pass through HK tickers (`0700.HK` works in yfinance).
"""
from __future__ import annotations

import asyncio
from typing import Any

import yfinance as yf

from app.sources.base import now_ms
from app.models import SourceResult


SOURCE = "yfinance"


def _yf_symbol(ticker: str) -> str:
    """Map our canonical symbol to yfinance's expected form."""
    if ticker.endswith(".US"):
        return ticker[:-3]
    return ticker  # HK / SH / SZ pass through


def _safe_float(v: Any) -> float | None:
    try:
        if v is None:
            return None
        f = float(v)
        if f != f:  # NaN
            return None
        return f
    except (TypeError, ValueError):
        return None


def _extract(symbol: str) -> dict[str, Any]:
    """Synchronous yfinance calls, run in thread by fetch()."""
    t = yf.Ticker(symbol)
    out: dict[str, Any] = {}

    # Calendar — next reporting date and consensus.
    cal = getattr(t, "calendar", None) or {}
    if isinstance(cal, dict):
        dates = cal.get("Earnings Date") or []
        eps = cal.get("EPS Estimate") or []
        rev = cal.get("Revenue Estimate") or []
        if dates:
            d = dates[0]
            d_str = d.isoformat() if hasattr(d, "isoformat") else str(d)[:10]
            out["upcoming_earnings"] = {
                "report_date": d_str,
                "eps_estimate": _safe_float(eps[0] if eps else None),
                "revenue_estimate": _safe_float(rev[0] if rev else None),
            }

    # Recent quarterly earnings: estimate, actual, surprise.
    try:
        df = t.get_earnings_dates(limit=8)
    except Exception:
        df = None
    recent: list[dict[str, Any]] = []
    if df is not None and not df.empty:
        for idx, row in df.iterrows():
            recent.append({
                "report_date": idx.strftime("%Y-%m-%d"),
                "eps_estimate": _safe_float(row.get("EPS Estimate")),
                "eps_actual": _safe_float(row.get("Reported EPS")),
                "surprise_pct": _safe_float(row.get("Surprise(%)")),
            })
    out["recent_earnings"] = recent

    # Basic info passthrough (sector, shortName) for digest header lines.
    info = getattr(t, "info", None) or {}
    if isinstance(info, dict):
        out["info"] = {
            "shortName": info.get("shortName"),
            "sector": info.get("sector"),
            "currency": info.get("currency"),
        }

    return out


async def fetch(ticker: str) -> SourceResult:
    started = now_ms()
    symbol = _yf_symbol(ticker)
    try:
        data = await asyncio.to_thread(_extract, symbol)
        return SourceResult.ok(
            source=SOURCE,
            ticker=ticker,
            data=data,
            duration_ms=now_ms() - started,
        )
    except Exception as e:
        return SourceResult.failure(
            source=SOURCE,
            ticker=ticker,
            error=f"{type(e).__name__}: {e}",
            duration_ms=now_ms() - started,
        )
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_sources_yfinance.py -v
```

Expected: 4 passed. If pandas is missing, `pip install pandas` and re-run; yfinance pulls it in transitively.

- [ ] **Step 5: Commit**

```bash
git add app/sources/yfinance_src.py tests/test_sources_yfinance.py
git commit -m "feat(sources): yfinance fetcher"
```

---

## Task 7: Longbridge source

**Files:**
- Create: `app/sources/longbridge.py`
- Create: `tests/test_sources_longbridge.py`

> **Background for engineer:** Longbridge's Python SDK is `longport`. The relevant classes are `longport.openapi.Config` and `longport.openapi.QuoteContext`. `QuoteContext.quote([symbol])` returns quote info; `QuoteContext.watch_list()` is also available. Symbols use Longbridge format like `AAPL.US`, `700.HK`. We map to that from our canonical form.

- [ ] **Step 1: Write the failing test**

`tests/test_sources_longbridge.py`:

```python
import pytest
from unittest.mock import MagicMock, patch
from app.sources.longbridge import fetch, _lb_symbol


def test_lb_symbol_strips_leading_zeros_for_hk():
    assert _lb_symbol("0700.HK") == "700.HK"
    assert _lb_symbol("AAPL.US") == "AAPL.US"
    assert _lb_symbol("600519.SH") == "600519.SH"


@pytest.mark.asyncio
async def test_fetch_returns_quote_data():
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

    with patch("app.sources.longbridge._build_quote_ctx", return_value=fake_ctx):
        result = await fetch("AAPL.US")
    assert result.status == "ok"
    assert result.data["quote"]["last_done"] == 212.45
    assert result.data["quote"]["prev_close"] == 210.10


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
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_sources_longbridge.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/sources/longbridge.py`**

```python
"""Longbridge source: quote + basic news.

Uses the `longport` Python SDK. We deliberately wrap _build_quote_ctx
in a small helper so tests can patch it without spinning up the SDK.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Any

from app.sources.base import MissingApiKey, now_ms
from app.models import SourceResult


SOURCE = "longbridge"


@dataclass
class LongbridgeCreds:
    app_key: str
    app_secret: str
    access_token: str


def _lb_symbol(ticker: str) -> str:
    """Map canonical to Longbridge form (no leading zeros for HK)."""
    if ticker.endswith(".HK"):
        base, suf = ticker.split(".")
        return f"{int(base)}.{suf}"
    return ticker


def _build_quote_ctx(creds: LongbridgeCreds | None):
    if creds is None:
        raise MissingApiKey("longbridge")
    from longport.openapi import Config, QuoteContext
    cfg = Config(
        app_key=creds.app_key,
        app_secret=creds.app_secret,
        access_token=creds.access_token,
    )
    return QuoteContext(cfg)


def _extract(ticker: str, creds: LongbridgeCreds | None) -> dict[str, Any]:
    ctx = _build_quote_ctx(creds)
    sym = _lb_symbol(ticker)
    quotes = ctx.quote([sym])
    if not quotes:
        return {"quote": None}
    q = quotes[0]
    return {
        "quote": {
            "symbol": getattr(q, "symbol", sym),
            "last_done": float(getattr(q, "last_done", 0) or 0),
            "prev_close": float(getattr(q, "prev_close", 0) or 0),
            "open": float(getattr(q, "open", 0) or 0),
            "high": float(getattr(q, "high", 0) or 0),
            "low": float(getattr(q, "low", 0) or 0),
            "volume": int(getattr(q, "volume", 0) or 0),
        }
    }


async def fetch(
    ticker: str,
    credentials: LongbridgeCreds | None = None,
) -> SourceResult:
    started = now_ms()
    try:
        data = await asyncio.to_thread(_extract, ticker, credentials)
        return SourceResult.ok(
            source=SOURCE,
            ticker=ticker,
            data=data,
            duration_ms=now_ms() - started,
        )
    except MissingApiKey:
        return SourceResult.failure(
            source=SOURCE,
            ticker=ticker,
            error="longbridge credentials not configured (see /settings)",
            duration_ms=now_ms() - started,
        )
    except Exception as e:
        return SourceResult.failure(
            source=SOURCE,
            ticker=ticker,
            error=f"{type(e).__name__}: {e}",
            duration_ms=now_ms() - started,
        )
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_sources_longbridge.py -v
```

Expected: 4 passed.

- [ ] **Step 5: Commit**

```bash
git add app/sources/longbridge.py tests/test_sources_longbridge.py
git commit -m "feat(sources): longbridge quote fetcher"
```

---

## Task 8: Longbridge holdings → watchlist

**Files:**
- Create: `app/watchlist.py`
- Create: `tests/test_watchlist.py`

> **Background:** `longport.openapi.TradeContext.stock_positions()` returns the user's holdings across markets. Returns a list with `.channels[*].positions[*]` where each position has `symbol`, `quantity`. We patch `_build_trade_ctx` for tests.

- [ ] **Step 1: Write the failing test**

`tests/test_watchlist.py`:

```python
import sqlite3
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from app.db import init_schema
from app.watchlist import sync_holdings, get_active_tickers
from app.sources.longbridge import LongbridgeCreds


def _fake_positions():
    pos1 = MagicMock(symbol="AAPL.US", quantity=10, currency="USD")
    pos2 = MagicMock(symbol="700.HK", quantity=200, currency="HKD")
    chan = MagicMock(positions=[pos1, pos2])
    resp = MagicMock(channels=[chan])
    return resp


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
        "SELECT ticker, quantity, market FROM watchlist WHERE snapshot_date='2026-04-30' ORDER BY ticker"
    ))
    assert rows[0]["ticker"] == "0700.HK"
    assert rows[0]["market"] == "HK"
    assert rows[1]["ticker"] == "AAPL.US"
    assert rows[1]["market"] == "US"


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
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_watchlist.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/watchlist.py`**

```python
"""Watchlist: pull Longbridge holdings, persist a daily snapshot."""
from __future__ import annotations

import asyncio
import sqlite3
from datetime import date
from typing import Any

from app.models import Ticker
from app.sources.longbridge import LongbridgeCreds


def _build_trade_ctx(creds: LongbridgeCreds):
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


async def sync_holdings(
    conn: sqlite3.Connection,
    creds: LongbridgeCreds,
    *,
    snapshot_date: str | None = None,
) -> int:
    """Pull holdings, write a snapshot row per (ticker, date). Returns count."""
    snap = snapshot_date or date.today().isoformat()

    def _pull() -> list[tuple[str, float]]:
        ctx = _build_trade_ctx(creds)
        resp = ctx.stock_positions()
        out: list[tuple[str, float]] = []
        for chan in getattr(resp, "channels", []) or []:
            for pos in getattr(chan, "positions", []) or []:
                sym = Ticker.normalize(getattr(pos, "symbol", ""))
                qty = float(getattr(pos, "quantity", 0) or 0)
                out.append((sym, qty))
        return out

    rows = await asyncio.to_thread(_pull)
    for sym, qty in rows:
        conn.execute(
            "INSERT OR REPLACE INTO watchlist (ticker, snapshot_date, quantity, market) "
            "VALUES (?, ?, ?, ?)",
            (sym, snap, qty, _market_of(sym)),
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
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_watchlist.py -v
```

Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add app/watchlist.py tests/test_watchlist.py
git commit -m "feat(watchlist): pull holdings, persist snapshot"
```

---

## Task 9: Gemini source (grounded search)

**Files:**
- Create: `app/sources/gemini.py`
- Create: `tests/test_sources_gemini.py`

> **Background:** Use the `google-genai` SDK with the `google_search` grounding tool. The model returns text plus grounding metadata (URLs). We ask Gemini for a structured JSON response with three lists (`material_news`, `analyst_actions`, `earnings_commentary`) plus a `pre_or_post` flag for earnings. We pass `response_mime_type="application/json"` AND `google_search` grounding — and post-parse strictly. If response is unparseable, return error.

- [ ] **Step 1: Write the failing test**

`tests/test_sources_gemini.py`:

```python
import json
import pytest
from unittest.mock import patch, MagicMock
from app.sources.gemini import fetch, _build_prompt


def test_build_prompt_includes_ticker_and_today():
    p = _build_prompt("AAPL.US", "2026-04-30")
    assert "AAPL.US" in p
    assert "2026-04-30" in p


@pytest.mark.asyncio
async def test_fetch_parses_structured_response():
    payload = {
        "material_news": [
            {"headline": "Foo", "summary": "bar", "url": "https://x", "published_at": "2026-04-30"}
        ],
        "analyst_actions": [
            {"headline": "GS upgrade", "summary": "PT raised", "url": "https://gs", "published_at": "2026-04-30"}
        ],
        "earnings_commentary": {
            "phase": "pre",
            "text": "Watch China demand and services margin.",
        },
    }
    fake_resp = MagicMock(text=json.dumps(payload))
    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = fake_resp

    with patch("app.sources.gemini._client", return_value=fake_client):
        result = await fetch("AAPL.US", today="2026-04-30", api_key="k")
    assert result.status == "ok"
    assert len(result.data["material_news"]) == 1
    assert result.data["material_news"][0]["headline"] == "Foo"
    assert result.data["earnings_commentary"]["phase"] == "pre"


@pytest.mark.asyncio
async def test_fetch_missing_api_key_returns_error():
    result = await fetch("AAPL.US", today="2026-04-30", api_key=None)
    assert result.status == "error"
    assert "gemini" in result.error.lower()


@pytest.mark.asyncio
async def test_fetch_returns_error_on_unparseable_response():
    fake_resp = MagicMock(text="not json")
    fake_client = MagicMock()
    fake_client.models.generate_content.return_value = fake_resp
    with patch("app.sources.gemini._client", return_value=fake_client):
        result = await fetch("AAPL.US", today="2026-04-30", api_key="k")
    assert result.status == "error"


@pytest.mark.asyncio
async def test_fetch_returns_error_on_sdk_exception():
    fake_client = MagicMock()
    fake_client.models.generate_content.side_effect = RuntimeError("rate limit")
    with patch("app.sources.gemini._client", return_value=fake_client):
        result = await fetch("AAPL.US", today="2026-04-30", api_key="k")
    assert result.status == "error"
    assert "rate limit" in result.error
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_sources_gemini.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/sources/gemini.py`**

```python
"""Gemini source: grounded web search for material news + analyst actions + earnings commentary."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from app.sources.base import now_ms
from app.models import SourceResult


SOURCE = "gemini"
MODEL = "gemini-2.0-flash"  # has google_search grounding


def _client(api_key: str):
    from google import genai
    return genai.Client(api_key=api_key)


def _build_prompt(ticker: str, today: str) -> str:
    return f"""You are a market-news researcher. Today is {today}.

For the publicly traded company with symbol {ticker}, return a STRICT JSON object
with this exact schema:

{{
  "material_news": [
    {{"headline": str, "summary": str, "url": str, "published_at": "YYYY-MM-DD"}}
  ],
  "analyst_actions": [
    {{"headline": str, "summary": str, "url": str, "published_at": "YYYY-MM-DD"}}
  ],
  "earnings_commentary": {{
    "phase": "pre" | "post" | "none",
    "text": str
  }}
}}

Rules:
- Use Google Search grounding. Prefer items from the last 7 days.
- "material_news" = company-specific news that could move the stock (M&A,
  guidance, products, management, regulatory). Up to 5 items.
- "analyst_actions" = upgrades, downgrades, price-target changes, initiations.
  Up to 5 items.
- "earnings_commentary":
    - phase="pre" if next earnings report is within 14 days from today —
      describe what to watch (key drivers, prior guidance, sector context).
    - phase="post" if earnings were reported within the last 7 days —
      describe beat/miss, key drivers, guidance change, market reaction.
    - phase="none" otherwise; text="".
- Return ONLY the JSON object. No prose, no markdown fences.
"""


def _generate(api_key: str, ticker: str, today: str) -> str:
    from google.genai import types
    client = _client(api_key)
    resp = client.models.generate_content(
        model=MODEL,
        contents=_build_prompt(ticker, today),
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )
    return resp.text or ""


async def fetch(ticker: str, *, today: str, api_key: str | None) -> SourceResult:
    started = now_ms()
    if not api_key:
        return SourceResult.failure(
            source=SOURCE,
            ticker=ticker,
            error="gemini api key not configured (see /settings)",
            duration_ms=now_ms() - started,
        )
    try:
        text = await asyncio.to_thread(_generate, api_key, ticker, today)
    except Exception as e:
        return SourceResult.failure(
            source=SOURCE,
            ticker=ticker,
            error=f"{type(e).__name__}: {e}",
            duration_ms=now_ms() - started,
        )

    try:
        # Strip code fences just in case the model adds them.
        cleaned = text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.split("```", 2)[1]
            if cleaned.lstrip().startswith("json"):
                cleaned = cleaned.lstrip()[4:]
        parsed: dict[str, Any] = json.loads(cleaned)
    except Exception as e:
        return SourceResult.failure(
            source=SOURCE,
            ticker=ticker,
            error=f"unparseable response: {type(e).__name__}: {e}",
            duration_ms=now_ms() - started,
        )

    parsed.setdefault("material_news", [])
    parsed.setdefault("analyst_actions", [])
    parsed.setdefault("earnings_commentary", {"phase": "none", "text": ""})
    return SourceResult.ok(
        source=SOURCE,
        ticker=ticker,
        data=parsed,
        duration_ms=now_ms() - started,
    )
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_sources_gemini.py -v
```

Expected: 5 passed.

- [ ] **Step 5: Commit**

```bash
git add app/sources/gemini.py tests/test_sources_gemini.py
git commit -m "feat(sources): gemini grounded fetcher"
```

---

## Task 10: Digest builder

**Files:**
- Create: `app/digest.py`
- Create: `tests/test_digest.py`

- [ ] **Step 1: Write the failing test**

`tests/test_digest.py`:

```python
import sqlite3
from pathlib import Path

import pytest

from app.db import init_schema
from app.digest import build, DigestResult
from app.models import SourceResult


def _yf_result(ticker, *, upcoming=None, recent=None):
    return SourceResult.ok(
        source="yfinance",
        ticker=ticker,
        data={
            "upcoming_earnings": upcoming,
            "recent_earnings": recent or [],
            "info": {"shortName": ticker, "sector": None, "currency": "USD"},
        },
    )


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


def _lb_result(ticker, *, last=212.45, prev=210.10):
    return SourceResult.ok(
        source="longbridge",
        ticker=ticker,
        data={"quote": {
            "symbol": ticker, "last_done": last, "prev_close": prev,
            "open": last, "high": last, "low": last, "volume": 1000,
        }},
    )


def test_build_writes_markdown_and_rows(memdb: sqlite3.Connection, tmp_path: Path):
    init_schema(memdb)
    digests_dir = tmp_path / "digests"
    results = {
        "AAPL.US": [
            _yf_result(
                "AAPL.US",
                upcoming={"report_date": "2026-05-02", "eps_estimate": 2.10, "revenue_estimate": 98e9},
                recent=[],
            ),
            _gem_result(
                "AAPL.US",
                news=[{"headline": "Apple ships X", "summary": "Big launch", "url": "https://a", "published_at": "2026-04-29"}],
                analyst=[{"headline": "GS upgrade", "summary": "PT 250", "url": "https://gs", "published_at": "2026-04-29"}],
                commentary={"phase": "pre", "text": "Watch services margin."},
            ),
            _lb_result("AAPL.US"),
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
    assert "2026-05-02" in md
    assert "Apple ships X" in md
    assert "Watch services margin." in md

    # earnings row
    e = memdb.execute(
        "SELECT * FROM earnings WHERE ticker = ? ", ("AAPL.US",)
    ).fetchone()
    assert e["report_date"] == "2026-05-02"
    assert e["eps_estimate"] == 2.10
    assert e["pre_commentary"] == "Watch services margin."

    # news rows
    cnt = memdb.execute("SELECT COUNT(*) AS n FROM news WHERE ticker='AAPL.US'").fetchone()["n"]
    assert cnt == 2  # one company, one analyst


def test_build_idempotent_overwrites(memdb: sqlite3.Connection, tmp_path: Path):
    init_schema(memdb)
    results = {"AAPL.US": [_yf_result("AAPL.US", recent=[
        {"report_date": "2026-02-01", "eps_estimate": 2.10, "eps_actual": 2.31, "surprise_pct": 10.0}
    ])]}
    digests_dir = tmp_path / "digests"
    build(conn=memdb, digest_date="2026-04-30", results=results, digests_dir=digests_dir)
    build(conn=memdb, digest_date="2026-04-30", results=results, digests_dir=digests_dir)
    n = memdb.execute("SELECT COUNT(*) AS n FROM earnings WHERE ticker='AAPL.US'").fetchone()["n"]
    # Two calls but unique on (ticker, period); should be 1 row.
    assert n == 1


def test_build_handles_error_results_gracefully(memdb: sqlite3.Connection, tmp_path: Path):
    init_schema(memdb)
    results = {
        "AAPL.US": [
            SourceResult.failure(source="yfinance", ticker="AAPL.US", error="boom"),
            SourceResult.failure(source="gemini", ticker="AAPL.US", error="boom"),
            SourceResult.failure(source="longbridge", ticker="AAPL.US", error="boom"),
        ],
    }
    out = build(conn=memdb, digest_date="2026-04-30", results=results, digests_dir=tmp_path / "digests")
    md = out.path.read_text()
    assert "AAPL.US" in md
    assert "boom" in md  # surfaces errors in the markdown
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_digest.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/digest.py`**

```python
"""Digest builder: merge SourceResults → markdown file + DB rows.

Earnings rows keyed on (ticker, period). For an upcoming earnings without a
period from yfinance, we synthesize period from the report_date as
'<YYYY>-<MM>'. Post-release rows update the same key.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from app.models import SourceResult


@dataclass
class DigestResult:
    path: Path
    ok_count: int
    fail_count: int


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _period_from_date(report_date: str | None) -> str:
    if not report_date:
        return "UNKNOWN"
    return report_date[:7]  # 'YYYY-MM'


def _surprise_pct(est: float | None, actual: float | None) -> float | None:
    if est in (None, 0) or actual is None:
        return None
    return (actual - est) / abs(est) * 100.0


def _by_source(rs: Iterable[SourceResult]) -> dict[str, SourceResult]:
    return {r.source: r for r in rs}


def _upsert_upcoming(conn: sqlite3.Connection, ticker: str, upc: dict, commentary: str | None) -> None:
    period = _period_from_date(upc.get("report_date"))
    conn.execute(
        """
        INSERT INTO earnings (
            ticker, period, report_date, eps_estimate, revenue_estimate,
            pre_commentary, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ticker, period) DO UPDATE SET
            report_date = excluded.report_date,
            eps_estimate = excluded.eps_estimate,
            revenue_estimate = excluded.revenue_estimate,
            pre_commentary = COALESCE(excluded.pre_commentary, earnings.pre_commentary),
            updated_at = excluded.updated_at
        """,
        (
            ticker,
            period,
            upc.get("report_date"),
            upc.get("eps_estimate"),
            upc.get("revenue_estimate"),
            commentary,
            _now_iso(),
        ),
    )


def _upsert_recent(conn: sqlite3.Connection, ticker: str, rec: dict, post_commentary: str | None) -> None:
    period = _period_from_date(rec.get("report_date"))
    eps_est = rec.get("eps_estimate")
    eps_actual = rec.get("eps_actual")
    surprise = rec.get("surprise_pct") or _surprise_pct(eps_est, eps_actual)
    conn.execute(
        """
        INSERT INTO earnings (
            ticker, period, report_date, eps_estimate, eps_actual,
            surprise_pct, post_commentary, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ticker, period) DO UPDATE SET
            report_date = excluded.report_date,
            eps_estimate = COALESCE(excluded.eps_estimate, earnings.eps_estimate),
            eps_actual = COALESCE(excluded.eps_actual, earnings.eps_actual),
            surprise_pct = COALESCE(excluded.surprise_pct, earnings.surprise_pct),
            post_commentary = COALESCE(excluded.post_commentary, earnings.post_commentary),
            updated_at = excluded.updated_at
        """,
        (
            ticker, period, rec.get("report_date"),
            eps_est, eps_actual, surprise, post_commentary, _now_iso(),
        ),
    )


def _insert_news(
    conn: sqlite3.Connection,
    ticker: str,
    digest_date: str,
    items: list[dict],
    category: str,
    source: str,
) -> int:
    n = 0
    for it in items:
        headline = (it.get("headline") or "").strip()
        if not headline:
            continue
        try:
            conn.execute(
                """
                INSERT OR IGNORE INTO news
                  (ticker, digest_date, category, headline, summary, url, source, published_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ticker, digest_date, category, headline,
                    it.get("summary"), it.get("url"), source, it.get("published_at"),
                ),
            )
            n += 1
        except sqlite3.IntegrityError:
            pass
    return n


def _render_markdown(date: str, results: dict[str, list[SourceResult]]) -> str:
    lines: list[str] = [f"# Daily Digest — {date}", ""]
    for ticker in sorted(results.keys()):
        rs = _by_source(results[ticker])
        lines.append(f"## {ticker}")
        lines.append("")

        # Quote line
        lb = rs.get("longbridge")
        if lb and lb.status == "ok" and lb.data.get("quote"):
            q = lb.data["quote"]
            try:
                pct = (q["last_done"] - q["prev_close"]) / q["prev_close"] * 100.0
            except (ZeroDivisionError, TypeError):
                pct = 0.0
            lines.append(f"**Quote:** {q['last_done']:.2f} ({pct:+.2f}% vs prev close)")
            lines.append("")

        # Earnings — upcoming
        yf = rs.get("yfinance")
        gem = rs.get("gemini")
        upc = (yf.data.get("upcoming_earnings") if yf and yf.status == "ok" else None)
        comm = (gem.data.get("earnings_commentary") if gem and gem.status == "ok" else None)
        if upc:
            lines.append("### Upcoming earnings")
            lines.append(f"- Report date: **{upc.get('report_date')}**")
            if upc.get("eps_estimate") is not None:
                lines.append(f"- EPS estimate: {upc['eps_estimate']}")
            if upc.get("revenue_estimate") is not None:
                lines.append(f"- Revenue estimate: {upc['revenue_estimate']:,}")
            if comm and comm.get("phase") == "pre" and comm.get("text"):
                lines.append("")
                lines.append(f"**What to watch:** {comm['text']}")
            lines.append("")

        # Earnings — recent
        recent = (yf.data.get("recent_earnings") if yf and yf.status == "ok" else []) or []
        recent_with_actual = [r for r in recent if r.get("eps_actual") is not None]
        if recent_with_actual:
            lines.append("### Recent earnings")
            for r in recent_with_actual[:2]:
                est = r.get("eps_estimate")
                act = r.get("eps_actual")
                surp = r.get("surprise_pct")
                lines.append(
                    f"- {r.get('report_date')}: EPS est {est} → actual {act}"
                    + (f" ({surp:+.1f}%)" if surp is not None else "")
                )
            if comm and comm.get("phase") == "post" and comm.get("text"):
                lines.append("")
                lines.append(f"**Post-mortem:** {comm['text']}")
            lines.append("")

        # Material news
        news = (gem.data.get("material_news") if gem and gem.status == "ok" else []) or []
        if news:
            lines.append("### Material news")
            for it in news:
                h = it.get("headline", "")
                u = it.get("url")
                date_s = it.get("published_at") or ""
                bullet = f"- {date_s} — {h}" if date_s else f"- {h}"
                if u:
                    bullet += f"  [link]({u})"
                lines.append(bullet)
                if it.get("summary"):
                    lines.append(f"  {it['summary']}")
            lines.append("")

        # Analyst actions
        anal = (gem.data.get("analyst_actions") if gem and gem.status == "ok" else []) or []
        if anal:
            lines.append("### Analyst actions")
            for it in anal:
                h = it.get("headline", "")
                u = it.get("url")
                date_s = it.get("published_at") or ""
                bullet = f"- {date_s} — {h}" if date_s else f"- {h}"
                if u:
                    bullet += f"  [link]({u})"
                lines.append(bullet)
                if it.get("summary"):
                    lines.append(f"  {it['summary']}")
            lines.append("")

        # Errors block
        errors = [r for r in results[ticker] if r.status == "error"]
        if errors:
            lines.append("### Source errors")
            for r in errors:
                lines.append(f"- **{r.source}**: {r.error}")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build(
    *,
    conn: sqlite3.Connection,
    digest_date: str,
    results: dict[str, list[SourceResult]],
    digests_dir: Path,
) -> DigestResult:
    digests_dir.mkdir(parents=True, exist_ok=True)
    path = digests_dir / f"{digest_date}.md"
    md = _render_markdown(digest_date, results)
    path.write_text(md, encoding="utf-8")

    ok_count = 0
    fail_count = 0
    for ticker, rs in results.items():
        rs_by = _by_source(rs)
        any_ok = any(r.status == "ok" for r in rs)
        if any_ok:
            ok_count += 1
        else:
            fail_count += 1

        yf = rs_by.get("yfinance")
        gem = rs_by.get("gemini")
        commentary = gem.data.get("earnings_commentary") if gem and gem.status == "ok" else None
        if yf and yf.status == "ok":
            upc = yf.data.get("upcoming_earnings")
            if upc:
                pre = commentary.get("text") if commentary and commentary.get("phase") == "pre" else None
                _upsert_upcoming(conn, ticker, upc, pre)
            for rec in (yf.data.get("recent_earnings") or []):
                if rec.get("eps_actual") is None:
                    continue
                post = commentary.get("text") if commentary and commentary.get("phase") == "post" else None
                _upsert_recent(conn, ticker, rec, post)

        if gem and gem.status == "ok":
            _insert_news(conn, ticker, digest_date, gem.data.get("material_news") or [], "company", "gemini")
            _insert_news(conn, ticker, digest_date, gem.data.get("analyst_actions") or [], "analyst", "gemini")

    return DigestResult(path=path, ok_count=ok_count, fail_count=fail_count)
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_digest.py -v
```

Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add app/digest.py tests/test_digest.py
git commit -m "feat(digest): markdown + DB row builder"
```

---

## Task 11: Runner — orchestrates a daily run

**Files:**
- Create: `app/runner.py`
- Create: `tests/test_runner.py`

- [ ] **Step 1: Write the failing test**

`tests/test_runner.py`:

```python
import sqlite3
from pathlib import Path
from unittest.mock import patch

import pytest

from app.db import init_schema
from app.config import Settings
from app.runner import run_daily, RunOutcome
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


@pytest.mark.asyncio
async def test_run_daily_writes_run_row(seeded: sqlite3.Connection, tmp_path: Path):
    async def fake_yf(ticker):
        return SourceResult.ok(source="yfinance", ticker=ticker, data={"upcoming_earnings": None, "recent_earnings": [], "info": {}})
    async def fake_lb(ticker, credentials=None):
        return SourceResult.ok(source="longbridge", ticker=ticker, data={"quote": {"symbol": ticker, "last_done": 1.0, "prev_close": 1.0, "open": 1.0, "high": 1.0, "low": 1.0, "volume": 0}})
    async def fake_gem(ticker, *, today, api_key):
        return SourceResult.ok(source="gemini", ticker=ticker, data={"material_news": [], "analyst_actions": [], "earnings_commentary": {"phase": "none", "text": ""}})

    with patch("app.runner.yf_fetch", side_effect=fake_yf), \
         patch("app.runner.lb_fetch", side_effect=fake_lb), \
         patch("app.runner.gemini_fetch", side_effect=fake_gem):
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
    items = list(seeded.execute("SELECT * FROM run_items WHERE run_id = ?", (run["id"],)))
    assert len(items) == 3  # one per source for one ticker
    assert all(it["status"] == "ok" for it in items)


@pytest.mark.asyncio
async def test_run_daily_logs_per_source_errors(seeded: sqlite3.Connection, tmp_path: Path):
    async def fake_yf(ticker):
        return SourceResult.failure(source="yfinance", ticker=ticker, error="boom")
    async def fake_lb(ticker, credentials=None):
        return SourceResult.ok(source="longbridge", ticker=ticker, data={"quote": None})
    async def fake_gem(ticker, *, today, api_key):
        return SourceResult.failure(source="gemini", ticker=ticker, error="rate limit")

    with patch("app.runner.yf_fetch", side_effect=fake_yf), \
         patch("app.runner.lb_fetch", side_effect=fake_lb), \
         patch("app.runner.gemini_fetch", side_effect=fake_gem):
        outcome = await run_daily(
            conn=seeded,
            digest_date="2026-04-30",
            digests_dir=tmp_path / "digests",
            trigger="manual",
        )

    # ok_count = 1 because longbridge succeeded (any-source-ok counts the ticker)
    assert outcome.ok_count == 1
    items = list(seeded.execute("SELECT source, status, error FROM run_items"))
    statuses = {it["source"]: it["status"] for it in items}
    assert statuses == {"yfinance": "error", "longbridge": "ok", "gemini": "error"}


@pytest.mark.asyncio
async def test_run_daily_only_ticker_skips_watchlist_sync(seeded: sqlite3.Connection, tmp_path: Path):
    async def fake_yf(ticker):
        return SourceResult.ok(source="yfinance", ticker=ticker, data={"upcoming_earnings": None, "recent_earnings": [], "info": {}})
    async def fake_lb(ticker, credentials=None):
        return SourceResult.ok(source="longbridge", ticker=ticker, data={"quote": {"symbol": ticker, "last_done": 1.0, "prev_close": 1.0, "open": 1.0, "high": 1.0, "low": 1.0, "volume": 0}})
    async def fake_gem(ticker, *, today, api_key):
        return SourceResult.ok(source="gemini", ticker=ticker, data={"material_news": [], "analyst_actions": [], "earnings_commentary": {"phase": "none", "text": ""}})

    with patch("app.runner.yf_fetch", side_effect=fake_yf), \
         patch("app.runner.lb_fetch", side_effect=fake_lb), \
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
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_runner.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/runner.py`**

```python
"""Orchestrate one daily run: sync holdings → fetch sources → build digest."""
from __future__ import annotations

import asyncio
import logging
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
from app.sources.yfinance_src import fetch as yf_fetch
from app.watchlist import get_active_tickers, sync_holdings


log = logging.getLogger(__name__)


@dataclass
class RunOutcome:
    run_id: int
    digest_path: Path
    ok_count: int
    fail_count: int


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _lb_creds(s: Settings) -> LongbridgeCreds | None:
    k = s.get("longbridge_app_key")
    sec = s.get("longbridge_app_secret")
    tok = s.get("longbridge_access_token")
    if k and sec and tok:
        return LongbridgeCreds(app_key=k, app_secret=sec, access_token=tok)
    return None


async def _fetch_for_ticker(
    ticker: str,
    *,
    today: str,
    gemini_key: str | None,
    lb_creds: LongbridgeCreds | None,
    sem: asyncio.Semaphore,
) -> list[SourceResult]:
    async with sem:
        yf_t = asyncio.create_task(yf_fetch(ticker))
        lb_t = asyncio.create_task(lb_fetch(ticker, credentials=lb_creds))
        gem_t = asyncio.create_task(gemini_fetch(ticker, today=today, api_key=gemini_key))
        return list(await asyncio.gather(yf_t, lb_t, gem_t))


async def run_daily(
    *,
    conn: sqlite3.Connection,
    digest_date: str,
    digests_dir: Path,
    trigger: str,                     # 'scheduled' | 'manual' | 'ticker'
    only_ticker: str | None = None,
) -> RunOutcome:
    cur = conn.execute(
        "INSERT INTO runs (started_at, digest_date, trigger) VALUES (?, ?, ?)",
        (_now_iso(), digest_date, trigger),
    )
    run_id = cur.lastrowid

    settings = Settings(conn)
    creds = _lb_creds(settings)
    gemini_key = settings.get("gemini_api_key")

    # Sync watchlist unless this is a single-ticker re-run.
    if only_ticker is None and creds is not None:
        try:
            await sync_holdings(conn, creds, snapshot_date=digest_date)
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
            lb_creds=creds,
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
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_runner.py -v
```

Expected: 3 passed.

- [ ] **Step 5: Commit**

```bash
git add app/runner.py tests/test_runner.py
git commit -m "feat(runner): orchestrate daily run"
```

---

## Task 12: Scheduler

**Files:**
- Create: `app/scheduler.py`
- Create: `tests/test_scheduler.py`

- [ ] **Step 1: Write the failing test**

`tests/test_scheduler.py`:

```python
import sqlite3
from app.db import init_schema
from app.config import Settings
from app.scheduler import build_trigger


def test_build_trigger_uses_settings(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("schedule_cron", "30 7 * * 1-5")
    s.set("schedule_tz", "America/New_York")
    trig = build_trigger(s)
    # CronTrigger str repr includes the fields and tz.
    repr_s = repr(trig)
    assert "30" in repr_s
    assert "7" in repr_s
    assert "America/New_York" in repr_s


def test_build_trigger_falls_back_to_default(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    trig = build_trigger(s)
    # Default is "0 8 * * *" — the hour 8 should appear.
    assert "hour='8'" in repr(trig) or "hour=8" in repr(trig)
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_scheduler.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/scheduler.py`**

```python
"""APScheduler integration."""
from __future__ import annotations

import logging
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import Settings


log = logging.getLogger(__name__)
JOB_ID = "newstrading.run_daily"


def build_trigger(settings: Settings) -> CronTrigger:
    cron = settings.get("schedule_cron", "0 8 * * *") or "0 8 * * *"
    tz = settings.get("schedule_tz", "Asia/Hong_Kong") or "Asia/Hong_Kong"
    return CronTrigger.from_crontab(cron, timezone=tz)


def install_job(scheduler: AsyncIOScheduler, settings: Settings, callback) -> None:
    """(Re-)install the daily job. `callback` is an async callable taking no args."""
    if scheduler.get_job(JOB_ID):
        scheduler.remove_job(JOB_ID)
    if not settings.get_bool("schedule_enabled", default=True):
        log.info("scheduler: disabled by settings")
        return
    trigger = build_trigger(settings)
    scheduler.add_job(callback, trigger=trigger, id=JOB_ID, replace_existing=True)
    log.info("scheduler: job installed (%s)", trigger)
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_scheduler.py -v
```

Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add app/scheduler.py tests/test_scheduler.py
git commit -m "feat(scheduler): apscheduler cron trigger"
```

---

## Task 13: FastAPI app skeleton + lifespan

**Files:**
- Create: `app/main.py`
- Create: `app/web/__init__.py` (empty)
- Create: `app/web/routes.py` (skeleton)
- Create: `templates/base.html`
- Create: `templates/index.html`
- Create: `tests/test_web.py`

- [ ] **Step 1: Write the failing test**

`tests/test_web.py`:

```python
import os
from fastapi.testclient import TestClient


def test_index_returns_html(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()
    with TestClient(app) as c:
        resp = c.get("/")
    assert resp.status_code == 200
    assert "<html" in resp.text.lower()
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_web.py -v
```

Expected: ImportError.

- [ ] **Step 3: Implement `app/web/__init__.py`** (empty file)

- [ ] **Step 4: Implement `templates/base.html`**

```html
<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>{% block title %}newstrading{% endblock %}</title>
  <script src="https://cdn.tailwindcss.com"></script>
  <script src="https://unpkg.com/htmx.org@2.0.4"></script>
  <style>body { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }</style>
</head>
<body class="bg-zinc-950 text-zinc-100">
<header class="border-b border-zinc-800 p-4 flex items-center gap-6">
  <h1 class="font-bold">newstrading</h1>
  <nav class="flex gap-4 text-sm text-zinc-400">
    <a href="/" class="hover:text-zinc-100">today</a>
    <a href="/calendar" class="hover:text-zinc-100">calendar</a>
    <a href="/digests" class="hover:text-zinc-100">digests</a>
    <a href="/runs" class="hover:text-zinc-100">runs</a>
    <a href="/settings" class="hover:text-zinc-100">settings</a>
  </nav>
</header>
<main class="p-6 max-w-5xl mx-auto">
  {% block content %}{% endblock %}
</main>
</body>
</html>
```

- [ ] **Step 5: Implement `templates/index.html`**

```html
{% extends "base.html" %}
{% block title %}today — newstrading{% endblock %}
{% block content %}
<div class="flex items-center justify-between mb-4">
  <div>
    <h2 class="text-lg">{{ digest_date or "no digest yet" }}</h2>
    {% if last_run %}<div class="text-xs text-zinc-500">last run: {{ last_run }}</div>{% endif %}
  </div>
  <button hx-post="/runs/start"
          hx-target="#run-status"
          hx-swap="innerHTML"
          class="bg-emerald-700 hover:bg-emerald-600 text-white px-3 py-1 text-sm rounded">
    Run now
  </button>
</div>
<div id="run-status" class="text-xs text-zinc-500 mb-4"></div>
<article class="prose prose-invert max-w-none">
{{ digest_html|safe if digest_html else "<em class='text-zinc-500'>No digest available. Click 'Run now' to generate one.</em>" }}
</article>
{% endblock %}
```

- [ ] **Step 6: Implement `app/web/routes.py` (skeleton — index only)**

```python
"""FastAPI routes. Real routes added in subsequent tasks; this is the skeleton."""
from __future__ import annotations

import sqlite3
from pathlib import Path

import markdown as md_lib
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates


def make_router(*, conn: sqlite3.Connection, digests_dir: Path, templates: Jinja2Templates) -> APIRouter:
    r = APIRouter()

    @r.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        latest = conn.execute(
            "SELECT digest_date, digest_path, finished_at FROM runs "
            "WHERE digest_path IS NOT NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        digest_html = None
        digest_date = None
        last_run = None
        if latest:
            digest_date = latest["digest_date"]
            last_run = latest["finished_at"]
            p = Path(latest["digest_path"])
            if p.exists():
                digest_html = md_lib.markdown(p.read_text(encoding="utf-8"), extensions=["extra"])
        return templates.TemplateResponse(
            "index.html",
            {
                "request": request,
                "digest_html": digest_html,
                "digest_date": digest_date,
                "last_run": last_run,
            },
        )

    return r
```

- [ ] **Step 7: Implement `app/main.py`**

```python
"""FastAPI app factory + lifespan."""
from __future__ import annotations

import logging
import os
import sqlite3
from contextlib import asynccontextmanager
from datetime import date
from pathlib import Path

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import Settings
from app.db import connect, init_schema
from app.runner import run_daily
from app.scheduler import install_job
from app.web.routes import make_router


log = logging.getLogger(__name__)


def _data_dir() -> Path:
    return Path(os.getenv("NEWSTRADING_DATA_DIR", "data"))


def _digests_dir() -> Path:
    return Path(os.getenv("NEWSTRADING_DIGESTS_DIR", "digests"))


def build_app() -> FastAPI:
    data_dir = _data_dir()
    digests_dir = _digests_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    digests_dir.mkdir(parents=True, exist_ok=True)

    db_path = data_dir / "trace.db"
    conn = connect(db_path)
    init_schema(conn)

    templates = Jinja2Templates(directory="templates")
    scheduler = AsyncIOScheduler()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        async def job():
            try:
                await run_daily(
                    conn=conn,
                    digest_date=date.today().isoformat(),
                    digests_dir=digests_dir,
                    trigger="scheduled",
                )
            except Exception:
                log.exception("scheduled run failed")
        install_job(scheduler, Settings(conn), job)
        scheduler.start()
        try:
            yield
        finally:
            scheduler.shutdown(wait=False)
            conn.close()

    app = FastAPI(lifespan=lifespan)

    if Path("static").exists():
        app.mount("/static", StaticFiles(directory="static"), name="static")

    app.state.conn = conn
    app.state.digests_dir = digests_dir
    app.state.scheduler = scheduler
    app.state.templates = templates

    app.include_router(make_router(conn=conn, digests_dir=digests_dir, templates=templates))
    return app


app = build_app()
```

- [ ] **Step 8: Run the test**

```bash
pytest tests/test_web.py -v
```

Expected: 1 passed.

- [ ] **Step 9: Smoke-test the app**

```bash
uvicorn app.main:app --port 8765 &
sleep 2
curl -s http://127.0.0.1:8765/ | head -5
kill %1
```

Expected: HTML response with `<html`.

- [ ] **Step 10: Commit**

```bash
git add app/main.py app/web/ templates/ tests/test_web.py
git commit -m "feat(web): FastAPI skeleton + index route"
```

---

## Task 14: Run-now endpoint + status panel

**Files:**
- Modify: `app/web/routes.py`
- Modify: `tests/test_web.py`

- [ ] **Step 1: Add failing test in `tests/test_web.py`**

Append to `tests/test_web.py`:

```python
def test_run_now_invokes_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()

    called = {"n": 0}
    async def fake_run_daily(**kwargs):
        called["n"] += 1
        from app.runner import RunOutcome
        from pathlib import Path
        return RunOutcome(run_id=1, digest_path=Path("x"), ok_count=2, fail_count=0)

    # Patch the symbol the route calls.
    import app.web.routes as routes
    monkeypatch.setattr(routes, "run_daily", fake_run_daily)

    with TestClient(app) as c:
        resp = c.post("/runs/start")
    assert resp.status_code == 200
    assert "ok" in resp.text.lower() or "2" in resp.text
    assert called["n"] == 1
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_web.py::test_run_now_invokes_runner -v
```

Expected: 404 from POST /runs/start.

- [ ] **Step 3: Add the route to `app/web/routes.py`**

Add the import at the top:

```python
from datetime import date
from app.runner import run_daily
```

And add a new route inside `make_router` (before `return r`):

```python
    @r.post("/runs/start", response_class=HTMLResponse)
    async def runs_start():
        outcome = await run_daily(
            conn=conn,
            digest_date=date.today().isoformat(),
            digests_dir=digests_dir,
            trigger="manual",
        )
        return HTMLResponse(
            f"<span class='text-emerald-400'>ok</span> "
            f"— {outcome.ok_count} ok / {outcome.fail_count} fail "
            f"<a class='underline ml-2' href='/'>refresh</a>"
        )
```

- [ ] **Step 4: Run tests**

```bash
pytest tests/test_web.py -v
```

Expected: 2 passed.

- [ ] **Step 5: Commit**

```bash
git add app/web/routes.py tests/test_web.py
git commit -m "feat(web): /runs/start endpoint"
```

---

## Task 15: Calendar page

**Files:**
- Modify: `app/web/routes.py`
- Create: `templates/calendar.html`
- Modify: `tests/test_web.py`

- [ ] **Step 1: Write failing test**

Append to `tests/test_web.py`:

```python
def test_calendar_renders_upcoming_and_recent(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()

    # Seed the DB directly via app.state.conn.
    conn = app.state.conn
    conn.execute(
        "INSERT INTO earnings (ticker, period, report_date, eps_estimate, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        ("AAPL.US", "2026-05", "2026-05-02", 2.10, "2026-04-30T00:00:00"),
    )
    conn.execute(
        "INSERT INTO earnings (ticker, period, report_date, eps_estimate, eps_actual, surprise_pct, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("NVDA.US", "2026-02", "2026-02-26", 0.85, 0.92, 8.2, "2026-04-30T00:00:00"),
    )

    with TestClient(app) as c:
        resp = c.get("/calendar")
    assert resp.status_code == 200
    body = resp.text
    assert "AAPL.US" in body
    assert "2026-05-02" in body
    assert "NVDA.US" in body
    assert "8.2" in body  # surprise
```

- [ ] **Step 2: Run test to verify it fails**

```bash
pytest tests/test_web.py::test_calendar_renders_upcoming_and_recent -v
```

Expected: 404.

- [ ] **Step 3: Create `templates/calendar.html`**

```html
{% extends "base.html" %}
{% block title %}calendar — newstrading{% endblock %}
{% block content %}
<h2 class="text-lg mb-4">Earnings calendar</h2>

<section class="mb-8">
  <h3 class="text-sm uppercase text-zinc-400 mb-2">Upcoming</h3>
  {% if upcoming %}
  <table class="w-full text-sm border border-zinc-800">
    <thead class="bg-zinc-900 text-zinc-400">
      <tr>
        <th class="text-left p-2">Ticker</th>
        <th class="text-left p-2">Report date</th>
        <th class="text-right p-2">EPS est</th>
        <th class="text-right p-2">Days</th>
        <th class="text-left p-2">What to watch</th>
      </tr>
    </thead>
    <tbody>
    {% for e in upcoming %}
      <tr class="border-t border-zinc-800">
        <td class="p-2"><a class="underline" href="/ticker/{{ e.ticker }}">{{ e.ticker }}</a></td>
        <td class="p-2">{{ e.report_date }}</td>
        <td class="p-2 text-right">{{ e.eps_estimate if e.eps_estimate is not none else "—" }}</td>
        <td class="p-2 text-right">{{ e.days_until }}</td>
        <td class="p-2 text-zinc-300">{{ e.pre_commentary or "" }}</td>
      </tr>
    {% endfor %}
    </tbody>
  </table>
  {% else %}<div class="text-zinc-500 text-sm">No upcoming earnings recorded yet.</div>{% endif %}
</section>

<section>
  <h3 class="text-sm uppercase text-zinc-400 mb-2">Recent results</h3>
  {% if recent %}
  <table class="w-full text-sm border border-zinc-800">
    <thead class="bg-zinc-900 text-zinc-400">
      <tr>
        <th class="text-left p-2">Ticker</th>
        <th class="text-left p-2">Report date</th>
        <th class="text-right p-2">EPS est → actual</th>
        <th class="text-right p-2">Surprise %</th>
        <th class="text-left p-2">Post-mortem</th>
      </tr>
    </thead>
    <tbody>
    {% for e in recent %}
      <tr class="border-t border-zinc-800">
        <td class="p-2"><a class="underline" href="/ticker/{{ e.ticker }}">{{ e.ticker }}</a></td>
        <td class="p-2">{{ e.report_date }}</td>
        <td class="p-2 text-right">
          {{ e.eps_estimate if e.eps_estimate is not none else "—" }} →
          <strong>{{ e.eps_actual if e.eps_actual is not none else "—" }}</strong>
        </td>
        <td class="p-2 text-right {{ 'text-emerald-400' if (e.surprise_pct or 0) > 0 else 'text-rose-400' }}">
          {% if e.surprise_pct is not none %}{{ "%+.1f"|format(e.surprise_pct) }}{% else %}—{% endif %}
        </td>
        <td class="p-2 text-zinc-300">{{ e.post_commentary or "" }}</td>
      </tr>
    {% endfor %}
    </tbody>
  </table>
  {% else %}<div class="text-zinc-500 text-sm">No recent results recorded yet.</div>{% endif %}
</section>
{% endblock %}
```

- [ ] **Step 4: Add the route in `app/web/routes.py`**

Add:

```python
from datetime import date as _date
```

And inside `make_router`, before `return r`:

```python
    @r.get("/calendar", response_class=HTMLResponse)
    async def calendar(request: Request):
        today = _date.today().isoformat()
        upcoming_rows = conn.execute(
            "SELECT * FROM earnings WHERE eps_actual IS NULL AND report_date >= ? "
            "ORDER BY report_date ASC",
            (today,),
        ).fetchall()
        recent_rows = conn.execute(
            "SELECT * FROM earnings WHERE eps_actual IS NOT NULL "
            "ORDER BY report_date DESC LIMIT 50"
        ).fetchall()

        def days_between(d: str | None) -> int | str:
            if not d:
                return "—"
            from datetime import datetime
            try:
                return (datetime.fromisoformat(d).date() - _date.today()).days
            except ValueError:
                return "—"

        upcoming = [{**dict(r), "days_until": days_between(r["report_date"])} for r in upcoming_rows]
        recent = [dict(r) for r in recent_rows]

        return templates.TemplateResponse(
            "calendar.html",
            {"request": request, "upcoming": upcoming, "recent": recent},
        )
```

- [ ] **Step 5: Run tests**

```bash
pytest tests/test_web.py -v
```

Expected: 3 passed.

- [ ] **Step 6: Commit**

```bash
git add app/web/routes.py templates/calendar.html tests/test_web.py
git commit -m "feat(web): /calendar earnings page"
```

---

## Task 16: Digests archive + per-digest viewer

**Files:**
- Modify: `app/web/routes.py`
- Create: `templates/digests.html`
- Modify: `templates/index.html` (no change needed; digest viewer reuses index template via a new route param)
- Create: `templates/digest_view.html`
- Modify: `tests/test_web.py`

- [ ] **Step 1: Add failing tests**

Append to `tests/test_web.py`:

```python
def test_digests_archive_lists_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()
    digests_dir = tmp_path / "digests"
    digests_dir.mkdir(parents=True, exist_ok=True)
    (digests_dir / "2026-04-29.md").write_text("# Daily Digest — 2026-04-29\n## AAPL.US\n")

    conn = app.state.conn
    conn.execute(
        "INSERT INTO runs (started_at, finished_at, digest_date, trigger, ok_count, fail_count, digest_path) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("2026-04-29T00:00:00", "2026-04-29T00:01:00", "2026-04-29", "scheduled", 5, 0,
         str(digests_dir / "2026-04-29.md")),
    )
    with TestClient(app) as c:
        resp = c.get("/digests")
    assert resp.status_code == 200
    assert "2026-04-29" in resp.text


def test_digest_detail_renders_markdown(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()
    digests_dir = tmp_path / "digests"
    digests_dir.mkdir(parents=True, exist_ok=True)
    (digests_dir / "2026-04-29.md").write_text("# Daily Digest — 2026-04-29\n\nhello\n")

    with TestClient(app) as c:
        resp = c.get("/digests/2026-04-29")
    assert resp.status_code == 200
    assert "hello" in resp.text
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
pytest tests/test_web.py -k "digest" -v
```

Expected: 404 / not found.

- [ ] **Step 3: Create `templates/digests.html`**

```html
{% extends "base.html" %}
{% block title %}digests — newstrading{% endblock %}
{% block content %}
<h2 class="text-lg mb-4">Digests</h2>
{% if rows %}
<table class="w-full text-sm border border-zinc-800">
  <thead class="bg-zinc-900 text-zinc-400">
    <tr><th class="text-left p-2">Date</th><th class="p-2">Trigger</th><th class="p-2">OK</th><th class="p-2">Fail</th><th></th></tr>
  </thead>
  <tbody>
  {% for r in rows %}
    <tr class="border-t border-zinc-800">
      <td class="p-2"><a class="underline" href="/digests/{{ r.digest_date }}">{{ r.digest_date }}</a></td>
      <td class="p-2 text-zinc-400">{{ r.trigger }}</td>
      <td class="p-2 text-emerald-400">{{ r.ok_count }}</td>
      <td class="p-2 text-rose-400">{{ r.fail_count }}</td>
      <td class="p-2 text-zinc-500">{{ r.finished_at or r.started_at }}</td>
    </tr>
  {% endfor %}
  </tbody>
</table>
{% else %}<div class="text-zinc-500 text-sm">No runs yet.</div>{% endif %}
{% endblock %}
```

- [ ] **Step 4: Create `templates/digest_view.html`**

```html
{% extends "base.html" %}
{% block title %}{{ digest_date }} — newstrading{% endblock %}
{% block content %}
<div class="mb-4">
  <a href="/digests" class="text-sm text-zinc-400 underline">← all digests</a>
</div>
<article class="prose prose-invert max-w-none">
{{ digest_html|safe }}
</article>
{% endblock %}
```

- [ ] **Step 5: Add routes in `app/web/routes.py`**

```python
    @r.get("/digests", response_class=HTMLResponse)
    async def digests_list(request: Request):
        rows = list(conn.execute(
            "SELECT digest_date, trigger, ok_count, fail_count, started_at, finished_at "
            "FROM runs ORDER BY id DESC LIMIT 100"
        ))
        return templates.TemplateResponse("digests.html", {"request": request, "rows": rows})

    @r.get("/digests/{digest_date}", response_class=HTMLResponse)
    async def digest_detail(request: Request, digest_date: str):
        path = digests_dir / f"{digest_date}.md"
        if not path.exists():
            return HTMLResponse(f"Digest not found: {digest_date}", status_code=404)
        digest_html = md_lib.markdown(path.read_text(encoding="utf-8"), extensions=["extra"])
        return templates.TemplateResponse(
            "digest_view.html",
            {"request": request, "digest_html": digest_html, "digest_date": digest_date},
        )
```

- [ ] **Step 6: Run tests**

```bash
pytest tests/test_web.py -v
```

Expected: 5 passed.

- [ ] **Step 7: Commit**

```bash
git add app/web/routes.py templates/digests.html templates/digest_view.html tests/test_web.py
git commit -m "feat(web): /digests archive + detail pages"
```

---

## Task 17: Per-ticker page

**Files:**
- Modify: `app/web/routes.py`
- Create: `templates/ticker.html`
- Modify: `tests/test_web.py`

- [ ] **Step 1: Add failing test**

Append to `tests/test_web.py`:

```python
def test_ticker_page_shows_earnings_and_news(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()
    conn = app.state.conn
    conn.execute(
        "INSERT INTO earnings (ticker, period, report_date, eps_estimate, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        ("AAPL.US", "2026-05", "2026-05-02", 2.10, "2026-04-30T00:00:00"),
    )
    conn.execute(
        "INSERT INTO news (ticker, digest_date, category, headline, source) "
        "VALUES (?, ?, ?, ?, ?)",
        ("AAPL.US", "2026-04-30", "company", "Apple ships X", "gemini"),
    )
    with TestClient(app) as c:
        resp = c.get("/ticker/AAPL.US")
    assert resp.status_code == 200
    assert "AAPL.US" in resp.text
    assert "Apple ships X" in resp.text
    assert "2026-05-02" in resp.text


def test_ticker_rerun_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()

    captured = {}
    async def fake_run_daily(**kwargs):
        captured.update(kwargs)
        from app.runner import RunOutcome
        from pathlib import Path
        return RunOutcome(run_id=1, digest_path=Path("x"), ok_count=1, fail_count=0)

    import app.web.routes as routes
    monkeypatch.setattr(routes, "run_daily", fake_run_daily)

    with TestClient(app) as c:
        resp = c.post("/ticker/AAPL.US/rerun")
    assert resp.status_code == 200
    assert captured["only_ticker"] == "AAPL.US"
    assert captured["trigger"] == "ticker"
```

- [ ] **Step 2: Run tests**

```bash
pytest tests/test_web.py -k "ticker" -v
```

Expected: 404.

- [ ] **Step 3: Create `templates/ticker.html`**

```html
{% extends "base.html" %}
{% block title %}{{ ticker }} — newstrading{% endblock %}
{% block content %}
<div class="flex items-center justify-between mb-4">
  <h2 class="text-lg">{{ ticker }}</h2>
  <button hx-post="/ticker/{{ ticker }}/rerun"
          hx-target="#rerun-status"
          hx-swap="innerHTML"
          class="bg-emerald-700 hover:bg-emerald-600 text-white px-3 py-1 text-sm rounded">
    Re-run for this ticker
  </button>
</div>
<div id="rerun-status" class="text-xs text-zinc-500 mb-4"></div>

<section class="mb-8">
  <h3 class="text-sm uppercase text-zinc-400 mb-2">Earnings history</h3>
  {% if earnings %}
  <table class="w-full text-sm border border-zinc-800">
    <thead class="bg-zinc-900 text-zinc-400">
      <tr><th class="p-2">Period</th><th class="p-2">Date</th><th class="p-2">EPS est</th><th class="p-2">EPS actual</th><th class="p-2">Surprise %</th></tr>
    </thead>
    <tbody>
    {% for e in earnings %}
      <tr class="border-t border-zinc-800">
        <td class="p-2">{{ e.period }}</td>
        <td class="p-2">{{ e.report_date or "—" }}</td>
        <td class="p-2">{{ e.eps_estimate if e.eps_estimate is not none else "—" }}</td>
        <td class="p-2">{{ e.eps_actual if e.eps_actual is not none else "—" }}</td>
        <td class="p-2">{% if e.surprise_pct is not none %}{{ "%+.1f"|format(e.surprise_pct) }}{% else %}—{% endif %}</td>
      </tr>
    {% endfor %}
    </tbody>
  </table>
  {% else %}<div class="text-zinc-500 text-sm">No earnings recorded.</div>{% endif %}
</section>

<section>
  <h3 class="text-sm uppercase text-zinc-400 mb-2">News history</h3>
  {% if news %}
  <ul class="space-y-2 text-sm">
  {% for n in news %}
    <li class="border-l-2 border-zinc-800 pl-3">
      <div class="text-zinc-500 text-xs">{{ n.digest_date }} · {{ n.category }}</div>
      <div>{% if n.url %}<a class="underline" href="{{ n.url }}">{{ n.headline }}</a>{% else %}{{ n.headline }}{% endif %}</div>
      {% if n.summary %}<div class="text-zinc-400">{{ n.summary }}</div>{% endif %}
    </li>
  {% endfor %}
  </ul>
  {% else %}<div class="text-zinc-500 text-sm">No news recorded.</div>{% endif %}
</section>
{% endblock %}
```

- [ ] **Step 4: Add routes in `app/web/routes.py`**

```python
    @r.get("/ticker/{symbol}", response_class=HTMLResponse)
    async def ticker_page(request: Request, symbol: str):
        earnings = list(conn.execute(
            "SELECT * FROM earnings WHERE ticker = ? ORDER BY report_date DESC", (symbol,),
        ))
        news = list(conn.execute(
            "SELECT * FROM news WHERE ticker = ? ORDER BY digest_date DESC, id DESC LIMIT 100", (symbol,),
        ))
        return templates.TemplateResponse(
            "ticker.html",
            {"request": request, "ticker": symbol, "earnings": earnings, "news": news},
        )

    @r.post("/ticker/{symbol}/rerun", response_class=HTMLResponse)
    async def ticker_rerun(symbol: str):
        outcome = await run_daily(
            conn=conn,
            digest_date=_date.today().isoformat(),
            digests_dir=digests_dir,
            trigger="ticker",
            only_ticker=symbol,
        )
        return HTMLResponse(
            f"<span class='text-emerald-400'>ok</span> "
            f"— {outcome.ok_count} ok / {outcome.fail_count} fail"
        )
```

- [ ] **Step 5: Run tests**

```bash
pytest tests/test_web.py -v
```

Expected: 7 passed.

- [ ] **Step 6: Commit**

```bash
git add app/web/routes.py templates/ticker.html tests/test_web.py
git commit -m "feat(web): per-ticker page + rerun"
```

---

## Task 18: Settings page

**Files:**
- Modify: `app/web/routes.py`
- Create: `templates/settings.html`
- Modify: `tests/test_web.py`

- [ ] **Step 1: Add failing tests**

Append to `tests/test_web.py`:

```python
def test_settings_get_renders_form(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()
    with TestClient(app) as c:
        resp = c.get("/settings")
    assert resp.status_code == 200
    assert "schedule_cron" in resp.text
    assert "gemini_api_key" in resp.text


def test_settings_post_saves_and_reinstalls_job(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()
    with TestClient(app) as c:
        resp = c.post(
            "/settings",
            data={
                "gemini_api_key": "newkey",
                "longbridge_app_key": "lk",
                "longbridge_app_secret": "ls",
                "longbridge_access_token": "lt",
                "schedule_cron": "0 9 * * *",
                "schedule_tz": "America/New_York",
                "schedule_enabled": "true",
                "max_concurrency": "8",
                "section_earnings": "true",
                "section_company": "true",
                "section_analyst": "true",
            },
            follow_redirects=False,
        )
    assert resp.status_code in (200, 303)
    conn = app.state.conn
    val = conn.execute("SELECT value FROM settings WHERE key='gemini_api_key'").fetchone()
    assert val["value"] == "newkey"
    val = conn.execute("SELECT value FROM settings WHERE key='schedule_cron'").fetchone()
    assert val["value"] == "0 9 * * *"
```

- [ ] **Step 2: Run tests**

```bash
pytest tests/test_web.py -k "settings" -v
```

Expected: 404.

- [ ] **Step 3: Create `templates/settings.html`**

```html
{% extends "base.html" %}
{% block title %}settings — newstrading{% endblock %}
{% block content %}
<h2 class="text-lg mb-4">Settings</h2>
{% if saved %}<div class="mb-4 text-emerald-400 text-sm">Saved.</div>{% endif %}
<form method="post" class="space-y-6 max-w-xl">
  <fieldset class="space-y-2">
    <legend class="text-sm uppercase text-zinc-400">API keys</legend>
    <label class="block">
      <span class="text-sm">Gemini API key</span>
      <input class="w-full bg-zinc-900 border border-zinc-700 px-2 py-1 text-sm" type="password" name="gemini_api_key" value="{{ s.gemini_api_key or '' }}" />
    </label>
    <label class="block">
      <span class="text-sm">Longbridge app key</span>
      <input class="w-full bg-zinc-900 border border-zinc-700 px-2 py-1 text-sm" name="longbridge_app_key" value="{{ s.longbridge_app_key or '' }}" />
    </label>
    <label class="block">
      <span class="text-sm">Longbridge app secret</span>
      <input class="w-full bg-zinc-900 border border-zinc-700 px-2 py-1 text-sm" type="password" name="longbridge_app_secret" value="{{ s.longbridge_app_secret or '' }}" />
    </label>
    <label class="block">
      <span class="text-sm">Longbridge access token</span>
      <input class="w-full bg-zinc-900 border border-zinc-700 px-2 py-1 text-sm" type="password" name="longbridge_access_token" value="{{ s.longbridge_access_token or '' }}" />
    </label>
  </fieldset>

  <fieldset class="space-y-2">
    <legend class="text-sm uppercase text-zinc-400">Schedule</legend>
    <label class="flex items-center gap-2">
      <input type="checkbox" name="schedule_enabled" value="true" {% if s.schedule_enabled == 'true' %}checked{% endif %} />
      <span class="text-sm">Enabled</span>
    </label>
    <label class="block">
      <span class="text-sm">Cron expression</span>
      <input class="w-full bg-zinc-900 border border-zinc-700 px-2 py-1 text-sm" name="schedule_cron" value="{{ s.schedule_cron or '0 8 * * *' }}" />
    </label>
    <label class="block">
      <span class="text-sm">Timezone</span>
      <input class="w-full bg-zinc-900 border border-zinc-700 px-2 py-1 text-sm" name="schedule_tz" value="{{ s.schedule_tz or 'Asia/Hong_Kong' }}" />
    </label>
    <label class="block">
      <span class="text-sm">Max concurrency</span>
      <input class="w-full bg-zinc-900 border border-zinc-700 px-2 py-1 text-sm" name="max_concurrency" value="{{ s.max_concurrency or '5' }}" />
    </label>
  </fieldset>

  <fieldset class="space-y-2">
    <legend class="text-sm uppercase text-zinc-400">Digest sections</legend>
    <label class="flex items-center gap-2">
      <input type="checkbox" name="section_earnings" value="true" {% if s.section_earnings == 'true' %}checked{% endif %} />
      <span class="text-sm">Earnings</span>
    </label>
    <label class="flex items-center gap-2">
      <input type="checkbox" name="section_company" value="true" {% if s.section_company == 'true' %}checked{% endif %} />
      <span class="text-sm">Material company news</span>
    </label>
    <label class="flex items-center gap-2">
      <input type="checkbox" name="section_analyst" value="true" {% if s.section_analyst == 'true' %}checked{% endif %} />
      <span class="text-sm">Analyst actions</span>
    </label>
  </fieldset>

  <button type="submit" class="bg-emerald-700 hover:bg-emerald-600 text-white px-4 py-1 text-sm rounded">Save</button>
</form>
{% endblock %}
```

- [ ] **Step 4: Add routes in `app/web/routes.py`**

Add imports at top:

```python
from fastapi import Form
from fastapi.responses import RedirectResponse
from app.config import Settings
```

Add to `make_router` signature an additional dep:

```python
def make_router(
    *,
    conn: sqlite3.Connection,
    digests_dir: Path,
    templates: Jinja2Templates,
    on_settings_changed=None,
) -> APIRouter:
```

(Add the keyword arg with default `None`.)

Add routes inside `make_router`:

```python
    SETTINGS_KEYS = [
        "gemini_api_key",
        "longbridge_app_key",
        "longbridge_app_secret",
        "longbridge_access_token",
        "schedule_cron",
        "schedule_tz",
        "schedule_enabled",
        "max_concurrency",
        "section_earnings",
        "section_company",
        "section_analyst",
    ]

    @r.get("/settings", response_class=HTMLResponse)
    async def settings_get(request: Request, saved: int = 0):
        s = Settings(conn)
        return templates.TemplateResponse(
            "settings.html",
            {"request": request, "s": {k: s.get(k) for k in SETTINGS_KEYS}, "saved": bool(saved)},
        )

    @r.post("/settings")
    async def settings_post(request: Request):
        form = await request.form()
        s = Settings(conn)
        for key in SETTINGS_KEYS:
            value = form.get(key)
            if key in ("schedule_enabled", "section_earnings", "section_company", "section_analyst"):
                s.set(key, "true" if value == "true" else "false")
            elif value is not None:
                s.set(key, str(value))
        if on_settings_changed:
            on_settings_changed()
        return RedirectResponse(url="/settings?saved=1", status_code=303)
```

- [ ] **Step 5: Wire `on_settings_changed` in `app/main.py`**

In `build_app()`, replace the `app.include_router(...)` line with one that re-installs the scheduler job on save:

```python
    def _reinstall():
        async def job():
            try:
                await run_daily(
                    conn=conn,
                    digest_date=date.today().isoformat(),
                    digests_dir=digests_dir,
                    trigger="scheduled",
                )
            except Exception:
                log.exception("scheduled run failed")
        install_job(scheduler, Settings(conn), job)

    app.include_router(make_router(
        conn=conn,
        digests_dir=digests_dir,
        templates=templates,
        on_settings_changed=_reinstall,
    ))
```

And remove the duplicated `job` definition inside the lifespan; instead call `_reinstall()` once at startup:

```python
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        _reinstall()
        scheduler.start()
        try:
            yield
        finally:
            scheduler.shutdown(wait=False)
            conn.close()
```

- [ ] **Step 6: Run tests**

```bash
pytest tests/test_web.py -v
```

Expected: 9 passed.

- [ ] **Step 7: Commit**

```bash
git add app/web/routes.py app/main.py templates/settings.html tests/test_web.py
git commit -m "feat(web): /settings page + reinstall scheduler on save"
```

---

## Task 19: Runs / logs page

**Files:**
- Modify: `app/web/routes.py`
- Create: `templates/runs.html`
- Modify: `tests/test_web.py`

- [ ] **Step 1: Add failing test**

Append to `tests/test_web.py`:

```python
def test_runs_page_lists_run_items(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()
    conn = app.state.conn
    cur = conn.execute(
        "INSERT INTO runs (started_at, finished_at, digest_date, trigger, ok_count, fail_count, digest_path) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("2026-04-30T00:00:00", "2026-04-30T00:01:00", "2026-04-30", "scheduled", 1, 1, "x"),
    )
    rid = cur.lastrowid
    conn.execute(
        "INSERT INTO run_items (run_id, ticker, source, status, error, duration_ms) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (rid, "AAPL.US", "yfinance", "error", "boom", 50),
    )
    with TestClient(app) as c:
        resp = c.get("/runs")
    assert resp.status_code == 200
    assert "AAPL.US" in resp.text
    assert "boom" in resp.text
```

- [ ] **Step 2: Run test**

```bash
pytest tests/test_web.py -k "runs_page" -v
```

Expected: 404.

- [ ] **Step 3: Create `templates/runs.html`**

```html
{% extends "base.html" %}
{% block title %}runs — newstrading{% endblock %}
{% block content %}
<h2 class="text-lg mb-4">Run history</h2>
{% for run in runs %}
<details class="mb-4 border border-zinc-800 rounded">
  <summary class="cursor-pointer px-3 py-2 bg-zinc-900 flex items-center gap-3 text-sm">
    <span>{{ run.digest_date }}</span>
    <span class="text-zinc-500">{{ run.trigger }}</span>
    <span class="text-emerald-400">{{ run.ok_count }} ok</span>
    <span class="text-rose-400">{{ run.fail_count }} fail</span>
    <span class="text-zinc-500 ml-auto">{{ run.started_at }} → {{ run.finished_at or 'running' }}</span>
  </summary>
  {% set items = items_by_run.get(run.id, []) %}
  {% if items %}
  <table class="w-full text-xs">
    <thead class="bg-zinc-900 text-zinc-400">
      <tr><th class="text-left p-2">Ticker</th><th class="text-left p-2">Source</th><th class="text-left p-2">Status</th><th class="text-left p-2">Error</th><th class="text-right p-2">ms</th></tr>
    </thead>
    <tbody>
    {% for it in items %}
      <tr class="border-t border-zinc-800">
        <td class="p-2">{{ it.ticker }}</td>
        <td class="p-2">{{ it.source }}</td>
        <td class="p-2 {{ 'text-emerald-400' if it.status == 'ok' else 'text-rose-400' }}">{{ it.status }}</td>
        <td class="p-2 text-zinc-300">{{ it.error or '' }}</td>
        <td class="p-2 text-right text-zinc-500">{{ it.duration_ms }}</td>
      </tr>
    {% endfor %}
    </tbody>
  </table>
  {% endif %}
</details>
{% else %}
<div class="text-zinc-500 text-sm">No runs yet.</div>
{% endfor %}
{% endblock %}
```

- [ ] **Step 4: Add route**

Inside `make_router`:

```python
    @r.get("/runs", response_class=HTMLResponse)
    async def runs_page(request: Request):
        runs = list(conn.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT 50"
        ))
        run_ids = [r["id"] for r in runs]
        items_by_run: dict[int, list] = {rid: [] for rid in run_ids}
        if run_ids:
            placeholders = ",".join("?" * len(run_ids))
            for it in conn.execute(
                f"SELECT * FROM run_items WHERE run_id IN ({placeholders}) ORDER BY ticker, source",
                tuple(run_ids),
            ):
                items_by_run[it["run_id"]].append(it)
        return templates.TemplateResponse(
            "runs.html",
            {"request": request, "runs": runs, "items_by_run": items_by_run},
        )
```

- [ ] **Step 5: Run tests**

```bash
pytest tests/test_web.py -v
```

Expected: 10 passed.

- [ ] **Step 6: Commit**

```bash
git add app/web/routes.py templates/runs.html tests/test_web.py
git commit -m "feat(web): /runs history page"
```

---

## Task 20: End-to-end smoke + final cleanup

**Files:**
- Create: `tests/test_smoke.py`
- Modify: `README.md`

- [ ] **Step 1: Write smoke test**

`tests/test_smoke.py`:

```python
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

    async def fake_yf(ticker):
        return SourceResult.ok(
            source="yfinance", ticker=ticker,
            data={
                "upcoming_earnings": {"report_date": "2026-05-02", "eps_estimate": 2.10, "revenue_estimate": 98e9},
                "recent_earnings": [{"report_date": "2026-02-01", "eps_estimate": 2.00, "eps_actual": 2.20, "surprise_pct": 10.0}],
                "info": {"shortName": "Apple", "sector": "Tech", "currency": "USD"},
            },
        )
    async def fake_lb(ticker, credentials=None):
        return SourceResult.ok(
            source="longbridge", ticker=ticker,
            data={"quote": {"symbol": ticker, "last_done": 212.0, "prev_close": 210.0, "open": 211.0, "high": 213.0, "low": 210.5, "volume": 1000}},
        )
    async def fake_gem(ticker, *, today, api_key):
        return SourceResult.ok(
            source="gemini", ticker=ticker,
            data={
                "material_news": [{"headline": "Apple ships X", "summary": "big", "url": "https://x", "published_at": today}],
                "analyst_actions": [{"headline": "GS upgrade", "summary": "PT 250", "url": "https://gs", "published_at": today}],
                "earnings_commentary": {"phase": "pre", "text": "Watch services margin."},
            },
        )

    from app.runner import run_daily
    with patch("app.runner.yf_fetch", side_effect=fake_yf), \
         patch("app.runner.lb_fetch", side_effect=fake_lb), \
         patch("app.runner.gemini_fetch", side_effect=fake_gem):
        outcome = await run_daily(
            conn=conn,
            digest_date="2026-04-30",
            digests_dir=Path(tmp_path / "digests"),
            trigger="manual",
        )
    assert outcome.ok_count == 1

    with TestClient(app) as c:
        for path in ["/", "/calendar", "/digests", "/runs", "/ticker/AAPL.US", "/settings"]:
            resp = c.get(path)
            assert resp.status_code == 200, f"{path} → {resp.status_code}"
            assert "AAPL.US" in resp.text or path == "/settings"
```

- [ ] **Step 2: Run all tests**

```bash
pytest -v
```

Expected: all green.

- [ ] **Step 3: Update `README.md` with the live workflow**

```markdown
# Newstrading

Local tool that traces daily news and earnings for your Longbridge holdings.
Generates a daily markdown digest and serves a small admin UI.

## Setup

    python -m venv .venv && source .venv/bin/activate
    pip install -e ".[dev]"

## Run

    uvicorn app.main:app --port 8765

Then open http://127.0.0.1:8765 and:
1. Configure API keys in /settings (Longbridge app key/secret/access token, Gemini API key).
2. Click "Run now" on the home page to generate today's digest.
3. The schedule job fires at the cron time set in /settings (default 08:00 Asia/Hong_Kong).

## Layout

- `digests/YYYY-MM-DD.md` — the human-readable daily digest
- `data/trace.db` — SQLite (earnings, news, runs, settings, watchlist)
- `app/` — Python package

## Test

    pytest

## Spec & plan

- [Spec](docs/superpowers/specs/2026-04-30-newstrading-design.md)
- [Plan](docs/superpowers/plans/2026-04-30-newstrading.md)
```

- [ ] **Step 4: Smoke-test live**

```bash
uvicorn app.main:app --port 8765 &
sleep 2
curl -s http://127.0.0.1:8765/settings | grep -q "Gemini API key" && echo "settings ok"
curl -s http://127.0.0.1:8765/calendar | grep -q "Earnings calendar" && echo "calendar ok"
kill %1
```

Expected: both "ok" lines printed.

- [ ] **Step 5: Final commit**

```bash
git add tests/test_smoke.py README.md
git commit -m "test: end-to-end smoke + README"
```

---

## Self-Review

**Spec coverage:**
- Watchlist auto-sync from Longbridge → Task 8.
- yfinance source (earnings calendar, estimates, actuals) → Task 6.
- Gemini grounded news + analyst actions + earnings commentary → Task 9.
- Longbridge quote source → Task 7.
- Digest builder: markdown + SQLite rows, idempotent, error-tolerant → Task 10.
- Concurrency-bounded orchestration with run_items per source per ticker → Task 11.
- APScheduler cron job, settings-driven → Tasks 12 + 18 (reinstall on save).
- Pages: `/`, `/digests`, `/digests/<date>`, `/calendar`, `/ticker/<symbol>`, `/settings`, `/runs` + `/runs/start`, `/ticker/<symbol>/rerun` → Tasks 13–19.
- Six SQLite tables exactly per spec → Task 2.
- Bind 127.0.0.1 only — uvicorn defaults to 127.0.0.1 when bound via `--host` is omitted, but `uvicorn.run` defaults to `127.0.0.1` only with `host` arg. The README example uses `--port` only, which uses the uvicorn default of 127.0.0.1 — verified.
- Pre/post earnings commentary lifecycle (pre filled when phase=pre, post filled when phase=post) → Task 10 `_upsert_upcoming` / `_upsert_recent`.

**Placeholder scan:** none.

**Type consistency:** `SourceResult.ok` / `SourceResult.failure` constructors used consistently across sources and tests. `run_daily` patched as `app.runner.{yf,lb,gemini}_fetch` — names match imports in `app/runner.py`.

**Open items / risks:**
- The yfinance API surface (`Ticker.calendar`, `Ticker.get_earnings_dates`) drifts release-to-release. Task 6 wraps each access defensively (`getattr` + `_safe_float` + try/except). If the engineer hits a different shape, fixing the extractor is local to one file.
- `longport` SDK API is patched in tests via `_build_quote_ctx` / `_build_trade_ctx` indirection so the live SDK shape can adjust without rewriting tests.
- Gemini's grounding + JSON response can be inconsistent; the parser strips fenced code blocks defensively and falls back to `error` if unparseable.
