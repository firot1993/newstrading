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

    import app.web.routes as routes
    monkeypatch.setattr(routes, "run_daily", fake_run_daily)

    with TestClient(app) as c:
        resp = c.post("/runs/start")
    assert resp.status_code == 200
    assert "ok" in resp.text.lower() or "2" in resp.text
    assert called["n"] == 1


def test_home_shows_running_indicators(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()

    with TestClient(app) as c:
        resp = c.get("/")

    assert resp.status_code == 200
    assert "Running market data" in resp.text
    assert "Running Gemini analysis" in resp.text
    assert 'hx-indicator="#market-run-indicator"' in resp.text
    assert 'hx-indicator="#gemini-run-indicator"' in resp.text
    assert resp.text.count('hx-disabled-elt="this"') == 2


def test_run_gemini_invokes_enrichment_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()

    captured = {}
    async def fake_run_gemini_enrichment(**kwargs):
        captured.update(kwargs)
        from app.runner import RunOutcome
        from pathlib import Path
        return RunOutcome(run_id=2, digest_path=Path("x"), ok_count=1, fail_count=0)

    import app.web.routes as routes
    monkeypatch.setattr(routes, "run_gemini_enrichment", fake_run_gemini_enrichment)

    with TestClient(app) as c:
        resp = c.post("/runs/gemini")

    assert resp.status_code == 200
    assert captured["trigger"] == "gemini"
    assert "gemini" in resp.text.lower()


def test_calendar_renders_upcoming_and_recent(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()

    conn = app.state.conn
    conn.execute(
        "INSERT INTO earnings (ticker, period, report_date, eps_estimate, updated_at) "
        "VALUES (?, ?, ?, ?, ?)",
        ("AAPL.US", "2099-05", "2099-05-02", 2.10, "2026-04-30T00:00:00"),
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
    assert "2099-05-02" in body
    assert "NVDA.US" in body
    assert "8.2" in body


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


def test_digest_detail_renders_summary_table(tmp_path, monkeypatch):
    monkeypatch.setenv("NEWSTRADING_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("NEWSTRADING_DIGESTS_DIR", str(tmp_path / "digests"))
    from app.main import build_app
    app = build_app()
    digests_dir = tmp_path / "digests"
    digests_dir.mkdir(parents=True, exist_ok=True)
    (digests_dir / "2026-04-30.md").write_text(
        "# Daily Digest — 2026-04-30\n\n"
        "## AAPL.US\n\n"
        "**Position:** 10\n\n"
        "**Total value:** 2,701.70 USD\n\n"
        "**P/L:** +101.70 (+3.91%)\n\n"
        "**Quote:** 270.17 (-0.20% vs prev close)\n\n"
        "### Upcoming earnings\n"
        "- Report date: **2026-05-01**\n\n"
        "### Source errors\n"
        "- **gemini**: gemini api key not configured\n",
        encoding="utf-8",
    )

    with TestClient(app) as c:
        resp = c.get("/digests/2026-04-30")

    assert resp.status_code == 200
    assert 'data-testid="digest-summary-table"' in resp.text
    assert "AAPL.US" in resp.text
    assert "10" in resp.text
    assert "2,701.70 USD" in resp.text
    assert "+101.70" in resp.text
    assert "270.17" in resp.text
    assert "-0.20%" in resp.text
    assert "2026-05-01" in resp.text
    assert "gemini: gemini api key not configured" in resp.text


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
        resp = c.get("/runs", follow_redirects=True)
    assert resp.status_code == 200
    assert "AAPL.US" in resp.text
    assert "boom" in resp.text
