"""Longbridge source: quote + basic news.

Uses the `longport` Python SDK. We deliberately wrap _build_quote_ctx
in a small helper so tests can patch it without spinning up the SDK.

Credentials can come from either:
- a `LongbridgeCreds` dataclass (app_key/app_secret/access_token), or
- a `login_file` path that exposes `config`, `build_config()`, or `get_config()`
  returning a pre-built `longport.openapi.Config`.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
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


def load_config_from_login_file(path: str) -> Any:
    """Load a `longport.openapi.Config` from a Python file.

    The file must expose one of: `config`, `build_config()`, `get_config()`.
    Same convention as the `quant_experiment` / `quanttrading` projects.
    """
    resolved = Path(path).expanduser().resolve()
    if not resolved.exists():
        raise FileNotFoundError(f"Longbridge login file not found: {resolved}")
    module_name = f"_newstrading_lb_login_{abs(hash(str(resolved)))}"
    spec = importlib.util.spec_from_file_location(module_name, resolved)
    if spec is None or spec.loader is None:
        raise ImportError(f"Unable to load login file: {resolved}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if hasattr(module, "build_config"):
        return module.build_config()
    if hasattr(module, "get_config"):
        return module.get_config()
    if hasattr(module, "config"):
        return module.config
    raise AttributeError(
        "Longbridge login file must expose `config`, `build_config()`, or `get_config()`."
    )


def _openapi_module_for_config(cfg: Any) -> Any:
    """Return the SDK openapi module compatible with a login-file Config."""
    inferred_pkg = type(cfg).__module__.split(".")[0]
    candidates = []
    if inferred_pkg != "builtins":
        candidates.append(inferred_pkg)
    candidates.extend(["longport", "longbridge"])

    last_error: ModuleNotFoundError | None = None
    imported_modules = []
    for pkg in dict.fromkeys(candidates):
        try:
            mod = __import__(f"{pkg}.openapi", fromlist=["Config"])
        except ModuleNotFoundError as exc:
            if exc.name not in {pkg, f"{pkg}.openapi"}:
                raise
            last_error = exc
            continue
        if type(cfg) is getattr(mod, "Config", None):
            return mod
        imported_modules.append(mod)

    if imported_modules:
        return imported_modules[0]

    raise ImportError("Unable to import longport.openapi or longbridge.openapi") from last_error


def _safe_float(value: Any) -> float | None:
    try:
        if value in (None, ""):
            return None
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out:
        return None
    return out


_METRIC_KEYS = (
    "revenue",
    "ebit",
    "net_income",
    "normalized_net_income",
    "eps",
    "normalized_eps",
)


def _detail_to_dict(detail: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": detail.get("key"),
        "name": detail.get("name"),
        "description": detail.get("description"),
        "estimate": _safe_float(detail.get("estimate")),
        "actual": _safe_float(detail.get("actual")),
        "is_released": bool(detail.get("is_released")),
    }


def _yoy_growth(current: float | None, prior: float | None) -> float | None:
    if current is None or prior in (None, 0):
        return None
    return (current - prior) / abs(prior) * 100.0


def _parse_consensus(payload: dict[str, Any]) -> dict[str, Any]:
    """Parse Longbridge consensus payload into next-period + recent results.

    Returns a dict with optional `earnings_estimate` (next un-released period
    enriched with metrics + YoY) and `recent_earnings` (released periods,
    most recent first, with EPS surprise vs estimate).
    """
    currency = payload.get("currency")
    items = payload.get("list") or []

    # Index by (fiscal_year, fiscal_period) for YoY lookup.
    by_period: dict[tuple, dict[str, dict[str, Any]]] = {}
    for item in items:
        try:
            fy = int(item.get("fiscal_year"))
            fp = int(item.get("fiscal_period"))
        except (TypeError, ValueError):
            continue
        by_period[(fy, fp)] = {
            d.get("key"): _detail_to_dict(d) for d in (item.get("details") or [])
        }

    def _value_for(fy: int, fp: int, key: str) -> float | None:
        bucket = by_period.get((fy, fp))
        if not bucket:
            return None
        d = bucket.get(key)
        if not d:
            return None
        return d.get("actual") if d.get("actual") is not None else d.get("estimate")

    next_period: dict[str, Any] | None = None
    forward: list[dict[str, Any]] = []
    recent: list[dict[str, Any]] = []

    # Split payload into released vs un-released, then sort un-released
    # ascending by fiscal date so the NEAREST upcoming quarter comes first.
    def _sort_key(item):
        try:
            return (int(item.get("fiscal_year") or 0), int(item.get("fiscal_period") or 0))
        except (TypeError, ValueError):
            return (0, 0)

    released_items = []
    unreleased_items = []
    for item in items:
        details = item.get("details") or []
        eps = next((d for d in details if d.get("key") in ("normalized_eps", "eps")), None)
        if not eps:
            continue
        if eps.get("is_released"):
            released_items.append(item)
        else:
            unreleased_items.append(item)
    unreleased_items.sort(key=_sort_key)  # ascending: nearest first

    # Released periods kept in payload order (most-recent first).
    for item in released_items:
        details = item.get("details") or []
        by_key = {detail.get("key"): _detail_to_dict(detail) for detail in details}
        eps = by_key.get("normalized_eps") or by_key.get("eps")
        revenue = by_key.get("revenue") or {}
        try:
            fy = int(item.get("fiscal_year"))
            fp = int(item.get("fiscal_period"))
        except (TypeError, ValueError):
            fy = fp = None
        period = item.get("period_text") or f"FY{item.get('fiscal_year')} Q{item.get('fiscal_period')}"

        eps_actual = eps.get("actual")
        eps_estimate = eps.get("estimate")
        surprise_pct = None
        if eps_estimate not in (None, 0) and eps_actual is not None:
            surprise_pct = (eps_actual - eps_estimate) / abs(eps_estimate) * 100.0
        entry = {
            "period": period,
            "fiscal_year": item.get("fiscal_year"),
            "fiscal_period": item.get("fiscal_period"),
            "eps_estimate": eps_estimate,
            "eps_actual": eps_actual,
            "revenue_estimate": revenue.get("estimate"),
            "revenue_actual": revenue.get("actual"),
            "surprise_pct": surprise_pct,
        }
        if fy is not None and fp is not None:
            entry["eps_yoy_pct"] = _yoy_growth(eps_actual, _value_for(fy - 1, fp, eps.get("key") or "eps"))
            entry["revenue_yoy_pct"] = _yoy_growth(revenue.get("actual"), _value_for(fy - 1, fp, "revenue"))
        recent.append(entry)

    # Un-released periods, ascending by fiscal date.
    for item in unreleased_items:
        details = item.get("details") or []
        by_key = {detail.get("key"): _detail_to_dict(detail) for detail in details}
        eps = by_key.get("normalized_eps") or by_key.get("eps")
        revenue = by_key.get("revenue") or {}
        try:
            fy = int(item.get("fiscal_year"))
            fp = int(item.get("fiscal_period"))
        except (TypeError, ValueError):
            fy = fp = None
        period = item.get("period_text") or f"FY{item.get('fiscal_year')} Q{item.get('fiscal_period')}"
        metrics = {key: by_key[key] for key in _METRIC_KEYS if key in by_key}
        if fy is not None and fp is not None:
            for key, m in metrics.items():
                prior = _value_for(fy - 1, fp, key)
                m["yoy_growth_pct"] = _yoy_growth(m.get("estimate"), prior)
                m["yoy_basis"] = prior

        if next_period is None:
            next_period = {
                "period": period,
                "fiscal_year": item.get("fiscal_year"),
                "fiscal_period": item.get("fiscal_period"),
                "currency": currency,
                "eps_estimate": eps.get("estimate"),
                "revenue_estimate": revenue.get("estimate"),
                "metrics": metrics,
            }
        else:
            entry = {
                "period": period,
                "eps_estimate": eps.get("estimate"),
                "revenue_estimate": revenue.get("estimate"),
            }
            if fy is not None and fp is not None:
                entry["eps_yoy_pct"] = _yoy_growth(eps.get("estimate"), _value_for(fy - 1, fp, eps.get("key") or "eps"))
                entry["revenue_yoy_pct"] = _yoy_growth(revenue.get("estimate"), _value_for(fy - 1, fp, "revenue"))
            forward.append(entry)

    if next_period is not None and forward:
        next_period["forward"] = forward

    return {
        "earnings_estimate": next_period,
        "recent_earnings": recent,
    }


def _parse_consensus_estimate(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Backwards-compatible helper returning only the next-period block."""
    return _parse_consensus(payload).get("earnings_estimate")


def _run_consensus_cli(symbol: str) -> dict[str, Any]:
    proc = subprocess.run(
        ["longbridge", "consensus", symbol, "--format", "json"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    return json.loads(proc.stdout)


def _run_finance_calendar_cli(symbol: str) -> dict[str, Any]:
    """Fetch the upcoming earnings report event for a single symbol."""
    proc = subprocess.run(
        ["longbridge", "finance-calendar", "report", "--symbol", symbol, "--format", "json"],
        check=True,
        capture_output=True,
        text=True,
        timeout=30,
    )
    # CLI may print stray banner lines after JSON; use raw_decode.
    decoder = json.JSONDecoder()
    payload, _ = decoder.raw_decode(proc.stdout.lstrip())
    return payload


def _parse_finance_calendar(payload: dict[str, Any]) -> dict[str, Any] | None:
    """Return the next upcoming earnings report event from finance-calendar.

    Longbridge returns a list mixing past and future events. We filter to the
    earliest event whose date is today or later. If everything in the list is
    past, fall back to the `next_date` hint.
    """
    from datetime import date as _date
    today = _date.today().isoformat()

    def _market_time(date_type: str | None) -> str | None:
        if not date_type:
            return None
        if "盘前" in date_type or "before" in date_type.lower():
            return "before"
        if "盘后" in date_type or "after" in date_type.lower():
            return "after"
        return None

    candidates: list[tuple[str, dict[str, Any]]] = []
    for bucket in payload.get("list") or []:
        date = bucket.get("date") or ""
        if today and date < today:
            continue
        for info in bucket.get("infos") or []:
            ext = (info.get("ext") or {}).get("financial_report") or {}
            candidates.append((date, {
                "report_date": date,
                "market_time": _market_time(info.get("date_type")),
                "period": info.get("content"),
                "fiscal_period": ext.get("period"),
                "fiscal_period_type": ext.get("period_type"),
            }))
    if candidates:
        candidates.sort(key=lambda x: x[0])
        return candidates[0][1]
    return None


def _build_quote_ctx(
    creds: LongbridgeCreds | None = None,
    *,
    login_file: str | None = None,
):
    if login_file:
        cfg = load_config_from_login_file(login_file)
        mod = _openapi_module_for_config(cfg)
        return mod.QuoteContext(cfg)
    if creds is None:
        raise MissingApiKey("longbridge")
    from longport.openapi import Config, QuoteContext
    cfg = Config(
        app_key=creds.app_key,
        app_secret=creds.app_secret,
        access_token=creds.access_token,
    )
    return QuoteContext(cfg)


def _extract(
    ticker: str,
    creds: LongbridgeCreds | None,
    login_file: str | None,
) -> dict[str, Any]:
    ctx = _build_quote_ctx(creds, login_file=login_file)
    sym = _lb_symbol(ticker)
    quotes = ctx.quote([sym])
    out: dict[str, Any] = {"quote": None, "earnings_estimate": None, "recent_earnings": []}
    if quotes:
        q = quotes[0]
        out["quote"] = {
            "symbol": getattr(q, "symbol", sym),
            "last_done": float(getattr(q, "last_done", 0) or 0),
            "prev_close": float(getattr(q, "prev_close", 0) or 0),
            "open": float(getattr(q, "open", 0) or 0),
            "high": float(getattr(q, "high", 0) or 0),
            "low": float(getattr(q, "low", 0) or 0),
            "volume": int(getattr(q, "volume", 0) or 0),
        }
    try:
        parsed = _parse_consensus(_run_consensus_cli(sym))
        out["earnings_estimate"] = parsed.get("earnings_estimate")
        out["recent_earnings"] = parsed.get("recent_earnings") or []
    except Exception as exc:
        out["earnings_estimate_error"] = f"{type(exc).__name__}: {exc}"
    try:
        cal = _parse_finance_calendar(_run_finance_calendar_cli(sym))
        if cal and out.get("earnings_estimate"):
            out["earnings_estimate"]["report_date"] = cal.get("report_date")
            out["earnings_estimate"]["market_time"] = cal.get("market_time")
        elif cal:
            out["earnings_estimate"] = {
                "report_date": cal.get("report_date"),
                "market_time": cal.get("market_time"),
                "period": cal.get("period"),
            }
    except Exception as exc:
        out["finance_calendar_error"] = f"{type(exc).__name__}: {exc}"
    return out


async def fetch(
    ticker: str,
    credentials: LongbridgeCreds | None = None,
    *,
    login_file: str | None = None,
) -> SourceResult:
    started = now_ms()
    try:
        data = await asyncio.to_thread(_extract, ticker, credentials, login_file)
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
