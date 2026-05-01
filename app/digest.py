"""Digest builder: merge SourceResults → markdown file + DB rows.

Earnings rows keyed on (ticker, period). For an upcoming earnings without a
period from yfinance, we synthesize period from the report_date as
'<YYYY>-<MM>'. Post-release rows update the same key.
"""
from __future__ import annotations

import json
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


def _period_from_date(report_date: str | None, period: str | None = None) -> str:
    if period:
        return period
    if not report_date:
        return "UNKNOWN"
    return report_date[:7]  # 'YYYY-MM'


def _surprise_pct(est: float | None, actual: float | None) -> float | None:
    if est in (None, 0) or actual is None:
        return None
    return (actual - est) / abs(est) * 100.0


def _by_source(rs: Iterable[SourceResult]) -> dict[str, SourceResult]:
    return {r.source: r for r in rs}


def _positions_by_ticker(conn: sqlite3.Connection, digest_date: str) -> dict[str, dict]:
    rows = conn.execute(
        "SELECT ticker, quantity, cost_price, currency FROM watchlist WHERE snapshot_date = ?",
        (digest_date,),
    ).fetchall()
    if not rows:
        latest = conn.execute("SELECT MAX(snapshot_date) AS d FROM watchlist").fetchone()
        if latest and latest["d"]:
            rows = conn.execute(
                "SELECT ticker, quantity, cost_price, currency FROM watchlist WHERE snapshot_date = ?",
                (latest["d"],),
            ).fetchall()
    return {
        row["ticker"]: {
            "quantity": row["quantity"],
            "cost_price": row["cost_price"],
            "currency": row["currency"],
        }
        for row in rows
        if row["quantity"] is not None
    }


def _merged_upcoming(lb: SourceResult | None) -> dict | None:
    lb_est = lb.data.get("earnings_estimate") if lb and lb.status == "ok" else None
    if not lb_est:
        return None

    return {
        "report_date": lb_est.get("report_date"),
        "market_time": lb_est.get("market_time"),
        "period": lb_est.get("period"),
        "eps_estimate": lb_est.get("eps_estimate"),
        "revenue_estimate": lb_est.get("revenue_estimate"),
        "currency": lb_est.get("currency"),
        "lb_consensus": lb_est,
    }


def _upsert_upcoming(conn: sqlite3.Connection, ticker: str, upc: dict, commentary: str | None) -> None:
    period = _period_from_date(upc.get("report_date"), upc.get("period"))
    lb_consensus = upc.get("lb_consensus")
    lb_consensus_json = json.dumps(lb_consensus, ensure_ascii=False) if lb_consensus else None
    conn.execute(
        """
        INSERT INTO earnings (
            ticker, period, report_date, eps_estimate, revenue_estimate,
            pre_commentary, lb_consensus_json, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(ticker, period) DO UPDATE SET
            report_date = excluded.report_date,
            eps_estimate = excluded.eps_estimate,
            revenue_estimate = excluded.revenue_estimate,
            pre_commentary = COALESCE(excluded.pre_commentary, earnings.pre_commentary),
            lb_consensus_json = COALESCE(excluded.lb_consensus_json, earnings.lb_consensus_json),
            updated_at = excluded.updated_at
        """,
        (
            ticker,
            period,
            upc.get("report_date"),
            upc.get("eps_estimate"),
            upc.get("revenue_estimate"),
            commentary,
            lb_consensus_json,
            _now_iso(),
        ),
    )


def _upsert_recent(conn: sqlite3.Connection, ticker: str, rec: dict, post_commentary: str | None) -> None:
    period = rec.get("period") or _period_from_date(rec.get("report_date"))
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


def _fmt_quantity(quantity: float) -> str:
    if float(quantity).is_integer():
        return str(int(quantity))
    return f"{quantity:g}"


def _fmt_money(value: float) -> str:
    return f"{value:,.2f}"


def _fmt_compact(value: float | None) -> str:
    if value is None:
        return "—"
    abs_v = abs(value)
    for unit, scale in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("K", 1e3)):
        if abs_v >= scale:
            return f"{value / scale:,.2f}{unit}"
    return f"{value:,.2f}"


def _fmt_eps(value: float | None) -> str:
    if value is None:
        return "—"
    return f"{value:,.4f}".rstrip("0").rstrip(".")


def _render_markdown(
    date: str,
    results: dict[str, list[SourceResult]],
    positions: dict[str, dict] | None = None,
) -> str:
    lines: list[str] = [f"# Daily Digest — {date}", ""]
    positions = positions or {}
    for ticker in sorted(results.keys()):
        rs = _by_source(results[ticker])
        lines.append(f"## {ticker}")
        lines.append("")

        position = positions.get(ticker)
        if position:
            quantity = float(position["quantity"])
            lines.append(f"**Position:** {_fmt_quantity(quantity)}")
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
            if position:
                total_value = quantity * float(q["last_done"])
                currency = position.get("currency") or q.get("currency") or ""
                lines.append(f"**Total value:** {_fmt_money(total_value)}{f' {currency}' if currency else ''}")
                lines.append("")
                cost_price = position.get("cost_price")
                if cost_price not in (None, 0):
                    pnl = (float(q["last_done"]) - float(cost_price)) * quantity
                    pnl_pct = (float(q["last_done"]) - float(cost_price)) / abs(float(cost_price)) * 100.0
                    lines.append(f"**P/L:** {pnl:+,.2f} ({pnl_pct:+.2f}%)")
                    lines.append("")

        # Earnings — upcoming
        gem = rs.get("gemini")
        upc = _merged_upcoming(lb)
        comm = (gem.data.get("earnings_commentary") if gem and gem.status == "ok" else None)
        if upc:
            lines.append("### Upcoming earnings")
            if upc.get("report_date"):
                lines.append(f"- Report date: **{upc.get('report_date')}**")
            if upc.get("period"):
                lines.append(f"- Consensus period: **{upc.get('period')}**")
            if upc.get("eps_estimate") is not None:
                lines.append(f"- EPS estimate: {upc['eps_estimate']} (Longbridge consensus)")
            if upc.get("revenue_estimate") is not None:
                currency = f" {upc['currency']}" if upc.get("currency") else ""
                lines.append(f"- Revenue estimate: {upc['revenue_estimate']:,}{currency}")

            lb_consensus = upc.get("lb_consensus") or {}
            metrics = lb_consensus.get("metrics") or {}
            if metrics:
                ccy = lb_consensus.get("currency") or upc.get("currency") or ""
                lines.append("")
                lines.append(f"**Longbridge consensus — {lb_consensus.get('period') or upc.get('period') or ''}**")
                lines.append("")
                lines.append("| Metric | Estimate | YoY | Actual |")
                lines.append("| --- | ---: | ---: | ---: |")
                for key in ("revenue", "ebit", "net_income", "normalized_net_income", "eps", "normalized_eps"):
                    metric = metrics.get(key)
                    if not metric:
                        continue
                    name = metric.get("name") or key
                    if key in ("eps", "normalized_eps"):
                        est = _fmt_eps(metric.get("estimate"))
                        act = _fmt_eps(metric.get("actual"))
                    else:
                        est_val = _fmt_compact(metric.get("estimate"))
                        act_val = _fmt_compact(metric.get("actual"))
                        suffix = f" {ccy}" if ccy else ""
                        est = f"{est_val}{suffix}" if metric.get("estimate") is not None else "—"
                        act = f"{act_val}{suffix}" if metric.get("actual") is not None else "—"
                    yoy_val = metric.get("yoy_growth_pct")
                    yoy = f"{yoy_val:+.1f}%" if yoy_val is not None else "—"
                    lines.append(f"| {name} ({key}) | {est} | {yoy} | {act} |")

            forward = lb_consensus.get("forward") or []
            if forward:
                lines.append("")
                lines.append("**Forward consensus**")
                lines.append("")
                lines.append("| Period | EPS est | EPS YoY | Revenue est | Rev YoY |")
                lines.append("| --- | ---: | ---: | ---: | ---: |")
                ccy = lb_consensus.get("currency") or upc.get("currency") or ""
                for f in forward:
                    eps_v = _fmt_eps(f.get("eps_estimate"))
                    rev_v = _fmt_compact(f.get("revenue_estimate"))
                    rev_cell = f"{rev_v} {ccy}".rstrip() if f.get("revenue_estimate") is not None else "—"
                    eps_yoy = f"{f['eps_yoy_pct']:+.1f}%" if f.get("eps_yoy_pct") is not None else "—"
                    rev_yoy = f"{f['revenue_yoy_pct']:+.1f}%" if f.get("revenue_yoy_pct") is not None else "—"
                    lines.append(f"| {f.get('period') or '—'} | {eps_v} | {eps_yoy} | {rev_cell} | {rev_yoy} |")

            if comm and comm.get("phase") == "pre" and comm.get("text"):
                lines.append("")
                lines.append(f"**What to watch:** {comm['text']}")
            lines.append("")

        # Earnings — recent (from Longbridge released periods)
        recent = (lb.data.get("recent_earnings") if lb and lb.status == "ok" else []) or []
        recent_with_actual = [r for r in recent if r.get("eps_actual") is not None]
        if recent_with_actual:
            lines.append("### Recent earnings")
            for r in recent_with_actual[:2]:
                est = r.get("eps_estimate")
                act = r.get("eps_actual")
                surp = r.get("surprise_pct")
                yoy = r.get("eps_yoy_pct")
                bullet = f"- {r.get('period')}: EPS est {est} → actual {act}"
                bits = []
                if surp is not None:
                    bits.append(f"surprise {surp:+.1f}%")
                if yoy is not None:
                    bits.append(f"YoY {yoy:+.1f}%")
                if bits:
                    bullet += f" ({', '.join(bits)})"
                lines.append(bullet)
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
    md = _render_markdown(digest_date, results, _positions_by_ticker(conn, digest_date))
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

        yf = rs_by.get("yfinance")  # legacy/back-compat: may be absent
        lb = rs_by.get("longbridge")
        gem = rs_by.get("gemini")
        commentary = gem.data.get("earnings_commentary") if gem and gem.status == "ok" else None
        upc = _merged_upcoming(lb)
        if upc:
            pre = commentary.get("text") if commentary and commentary.get("phase") == "pre" else None
            _upsert_upcoming(conn, ticker, upc, pre)
        if lb and lb.status == "ok":
            for rec in (lb.data.get("recent_earnings") or []):
                if rec.get("eps_actual") is None:
                    continue
                post = commentary.get("text") if commentary and commentary.get("phase") == "post" else None
                _upsert_recent(conn, ticker, rec, post)

        if gem and gem.status == "ok":
            _insert_news(conn, ticker, digest_date, gem.data.get("material_news") or [], "company", "gemini")
            _insert_news(conn, ticker, digest_date, gem.data.get("analyst_actions") or [], "analyst", "gemini")

    return DigestResult(path=path, ok_count=ok_count, fail_count=fail_count)
