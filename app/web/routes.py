"""FastAPI routes."""
from __future__ import annotations

import re
import sqlite3
from datetime import date as _date
from pathlib import Path

import markdown as md_lib
from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config import Settings
from app.digest_summary import parse_digest_summary, summarize_portfolio
from app.runner import run_daily, run_gemini_enrichment


_H2_RE = re.compile(r"<h2>([^<]+)</h2>")


# Order in which market sections are rendered on the today page.
_MARKET_ORDER = ("US", "HK", "SH", "SZ", "SG", "Other")
_MARKET_LABELS = {
    "US": "US market",
    "HK": "Hong Kong",
    "SH": "Shanghai",
    "SZ": "Shenzhen",
    "SG": "Singapore",
    "Other": "Other",
}


def _market_for(ticker: str) -> str:
    if "." in ticker:
        suffix = ticker.rsplit(".", 1)[1].upper()
        if suffix in _MARKET_ORDER:
            return suffix
    return "Other"


def _group_rows_by_market(rows):
    buckets: dict[str, list] = {}
    for row in rows:
        buckets.setdefault(_market_for(row.ticker), []).append(row)
    return [
        {
            "key": key,
            "label": _MARKET_LABELS[key],
            "rows": buckets[key],
            "summary": summarize_portfolio(buckets[key]),
        }
        for key in _MARKET_ORDER
        if buckets.get(key)
    ]


def _slug(ticker: str) -> str:
    return "t-" + re.sub(r"[^A-Za-z0-9]+", "-", ticker).strip("-")


def _inject_ticker_anchors(html: str) -> str:
    return _H2_RE.sub(
        lambda m: f'<h2 id="{_slug(m.group(1).strip())}">{m.group(1)}</h2>',
        html,
    )


SETTINGS_KEYS = [
    "gemini_api_key",
    "gemini_model",
    "longbridge_app_key",
    "longbridge_app_secret",
    "longbridge_access_token",
    "longbridge_login_file",
    "schedule_cron",
    "schedule_tz",
    "schedule_enabled",
    "max_concurrency",
    "section_earnings",
    "section_company",
    "section_analyst",
]


def make_router(
    *,
    conn: sqlite3.Connection,
    digests_dir: Path,
    templates: Jinja2Templates,
    on_settings_changed=None,
) -> APIRouter:
    r = APIRouter()

    @r.get("/", response_class=HTMLResponse)
    async def index(request: Request):
        latest = conn.execute(
            "SELECT digest_date, digest_path, finished_at FROM runs "
            "WHERE digest_path IS NOT NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        digest_html = None
        digest_date = None
        digest_rows = []
        portfolio = None
        last_run = None
        if latest:
            digest_date = latest["digest_date"]
            last_run = latest["finished_at"]
            p = Path(latest["digest_path"])
            if p.exists():
                digest_md = p.read_text(encoding="utf-8")
                digest_rows = parse_digest_summary(digest_md)
                portfolio = summarize_portfolio(digest_rows)
                digest_html = _inject_ticker_anchors(
                    md_lib.markdown(digest_md, extensions=["extra"])
                )
        market_groups = _group_rows_by_market(digest_rows)
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "digest_html": digest_html,
                "digest_rows": digest_rows,
                "market_groups": market_groups,
                "portfolio": portfolio,
                "digest_date": digest_date,
                "last_run": last_run,
            },
        )

    @r.post("/runs/start", response_class=HTMLResponse)
    async def runs_start():
        outcome = await run_daily(
            conn=conn,
            digest_date=_date.today().isoformat(),
            digests_dir=digests_dir,
            trigger="manual",
        )
        return HTMLResponse(
            f"<span class='text-emerald-400'>market data ok</span> "
            f"— {outcome.ok_count} ok / {outcome.fail_count} fail "
            f"<a class='underline ml-2' href='/'>refresh</a>"
        )

    @r.post("/runs/gemini", response_class=HTMLResponse)
    async def runs_gemini():
        latest = conn.execute(
            "SELECT digest_date FROM runs WHERE digest_path IS NOT NULL ORDER BY id DESC LIMIT 1"
        ).fetchone()
        digest_date = latest["digest_date"] if latest else _date.today().isoformat()
        outcome = await run_gemini_enrichment(
            conn=conn,
            digest_date=digest_date,
            digests_dir=digests_dir,
            trigger="gemini",
        )
        return HTMLResponse(
            f"<span class='text-emerald-400'>gemini ok</span> "
            f"— {outcome.ok_count} ok / {outcome.fail_count} fail "
            f"<a class='underline ml-2' href='/'>refresh</a>"
        )

    @r.get("/calendar", response_class=HTMLResponse)
    async def calendar(request: Request):
        from calendar import Calendar
        from datetime import datetime, timedelta

        today = _date.today()
        upcoming_rows = conn.execute(
            "SELECT * FROM earnings WHERE eps_actual IS NULL AND (report_date IS NULL OR report_date >= ?) "
            "ORDER BY report_date ASC",
            (today.isoformat(),),
        ).fetchall()
        recent_rows = conn.execute(
            "SELECT * FROM earnings WHERE eps_actual IS NOT NULL "
            "ORDER BY report_date DESC LIMIT 50"
        ).fetchall()

        def _row_keys(row):
            try:
                return row.keys()
            except AttributeError:
                return row.__class__.__dict__

        def _info_score(row):
            keys = ("eps_estimate", "revenue_estimate", "pre_commentary", "report_time")
            score = sum(1 for k in keys if row[k] is not None)
            try:
                if row["lb_consensus_json"]:
                    score += 5  # rich Longbridge data wins
            except (KeyError, IndexError):
                pass
            return score

        def _decode_consensus(row):
            try:
                raw = row["lb_consensus_json"]
            except (KeyError, IndexError):
                return None
            if not raw:
                return None
            try:
                import json
                return json.loads(raw)
            except (ValueError, TypeError):
                return None

        # Dedupe (ticker, report_date) — keep the most informative row.
        # Rows without report_date are still kept (keyed by period) so the
        # "Upcoming details" cards can show consensus data even when the
        # report date hasn't been published yet.
        upcoming_dedup: dict[tuple[str, str], dict] = {}
        for row in upcoming_rows:
            key = (row["ticker"], row["report_date"] or row["period"])
            existing = upcoming_dedup.get(key)
            if existing is None or _info_score(row) > existing["_score"]:
                d = dict(row)
                d["_score"] = _info_score(row)
                upcoming_dedup[key] = d

        recent_dedup: dict[tuple[str, str], dict] = {}
        for row in recent_rows:
            if not row["report_date"]:
                continue
            key = (row["ticker"], row["report_date"])
            existing = recent_dedup.get(key)
            if existing is None or _info_score(row) > existing["_score"]:
                d = dict(row)
                d["_score"] = _info_score(row)
                recent_dedup[key] = d

        # Build month grids: current + next.
        cal = Calendar(firstweekday=0)  # Monday
        by_date: dict[str, list[dict]] = {}
        for row in upcoming_dedup.values():
            if row["report_date"]:
                by_date.setdefault(row["report_date"], []).append(row)

        def build_month(year: int, month: int):
            weeks = []
            for week in cal.monthdatescalendar(year, month):
                cells = []
                for d in week:
                    iso = d.isoformat()
                    cells.append({
                        "date": d,
                        "iso": iso,
                        "in_month": d.month == month,
                        "is_today": d == today,
                        "events": sorted(by_date.get(iso, []), key=lambda r: r["ticker"]),
                    })
                weeks.append(cells)
            return {
                "year": year,
                "month": month,
                "name": d.replace(day=1).strftime("%B %Y") if (d := datetime(year, month, 1).date()) else "",
                "weeks": weeks,
            }

        next_month_first = (today.replace(day=28) + timedelta(days=4)).replace(day=1)
        months = [
            build_month(today.year, today.month),
            build_month(next_month_first.year, next_month_first.month),
        ]

        upcoming = sorted(
            upcoming_dedup.values(),
            key=lambda r: (r["report_date"] or "9999-99-99", r["ticker"]),
        )
        for row in upcoming:
            if row["report_date"]:
                try:
                    row["days_until"] = (datetime.fromisoformat(row["report_date"]).date() - today).days
                except (TypeError, ValueError):
                    row["days_until"] = "—"
            else:
                row["days_until"] = None
            row["lb_consensus"] = _decode_consensus(row)
            anchor_key = row["report_date"] or row["period"] or "tbd"
            row["anchor"] = "ev-" + re.sub(r"[^A-Za-z0-9]+", "-", f"{row['ticker']}-{anchor_key}").strip("-")

        recent = sorted(recent_dedup.values(), key=lambda r: r["report_date"], reverse=True)
        for row in recent:
            row["lb_consensus"] = _decode_consensus(row)

        return templates.TemplateResponse(
            request,
            "calendar.html",
            {
                "months": months,
                "upcoming": upcoming,
                "recent": recent,
                "weekday_names": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
            },
        )

    @r.get("/digests", response_class=HTMLResponse)
    async def digests_list(request: Request):
        runs = list(conn.execute(
            "SELECT * FROM runs ORDER BY id DESC LIMIT 100"
        ))
        run_ids = [run["id"] for run in runs]
        items_by_run: dict[int, list] = {rid: [] for rid in run_ids}
        if run_ids:
            placeholders = ",".join("?" * len(run_ids))
            for it in conn.execute(
                f"SELECT * FROM run_items WHERE run_id IN ({placeholders}) ORDER BY ticker, source",
                tuple(run_ids),
            ):
                items_by_run[it["run_id"]].append(it)
        return templates.TemplateResponse(
            request,
            "digests.html",
            {"runs": runs, "items_by_run": items_by_run},
        )

    @r.get("/digests/{digest_date}", response_class=HTMLResponse)
    async def digest_detail(request: Request, digest_date: str):
        path = digests_dir / f"{digest_date}.md"
        if not path.exists():
            return HTMLResponse(f"Digest not found: {digest_date}", status_code=404)
        digest_md = path.read_text(encoding="utf-8")
        digest_html = _inject_ticker_anchors(md_lib.markdown(digest_md, extensions=["extra"]))
        digest_rows = parse_digest_summary(digest_md)
        portfolio = summarize_portfolio(digest_rows)
        return templates.TemplateResponse(
            request,
            "digest_view.html",
            {
                "digest_html": digest_html,
                "digest_rows": digest_rows,
                "portfolio": portfolio,
                "digest_date": digest_date,
            },
        )

    @r.get("/ticker/{symbol}", response_class=HTMLResponse)
    async def ticker_page(request: Request, symbol: str):
        earnings = list(conn.execute(
            "SELECT * FROM earnings WHERE ticker = ? ORDER BY report_date DESC", (symbol,),
        ))
        news = list(conn.execute(
            "SELECT * FROM news WHERE ticker = ? ORDER BY digest_date DESC, id DESC LIMIT 100", (symbol,),
        ))
        return templates.TemplateResponse(
            request,
            "ticker.html",
            {"ticker": symbol, "earnings": earnings, "news": news},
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

    @r.get("/settings", response_class=HTMLResponse)
    async def settings_get(request: Request, saved: int = 0):
        from app.config import GEMINI_MODELS
        s = Settings(conn)
        return templates.TemplateResponse(
            request,
            "settings.html",
            {
                "s": {k: s.get(k) for k in SETTINGS_KEYS},
                "saved": bool(saved),
                "gemini_models": GEMINI_MODELS,
            },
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

    @r.get("/runs", response_class=HTMLResponse)
    async def runs_page(request: Request):
        # Merged into /digests; keep route as redirect for old links/tests.
        return RedirectResponse(url="/digests", status_code=307)

    return r
