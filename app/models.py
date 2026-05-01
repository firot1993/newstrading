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
