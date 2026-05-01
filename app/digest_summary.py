"""Parse generated digest markdown into rows for compact web tables."""
from __future__ import annotations

import re
from dataclasses import dataclass, field


@dataclass
class DigestSummaryRow:
    ticker: str
    position: str | None = None
    total_value: str | None = None
    total_value_num: float | None = None
    currency: str | None = None
    pnl: str | None = None
    pnl_pct: str | None = None
    pnl_num: float | None = None
    quote: str | None = None
    move_pct: str | None = None
    move_num: float | None = None
    earnings_date: str | None = None
    material_news: int = 0
    analyst_actions: int = 0
    errors: list[str] = field(default_factory=list)


def _parse_money(text: str) -> tuple[float | None, str | None]:
    """Extract leading numeric and trailing currency code from a string like '2,701.70 USD' or '+101.70'."""
    if not text:
        return None, None
    parts = text.strip().split()
    num_str = parts[0].replace(",", "").replace("+", "")
    try:
        value = float(num_str)
    except ValueError:
        value = None
    currency = parts[1] if len(parts) > 1 and parts[1].isalpha() else None
    return value, currency


def _parse_pct(text: str) -> float | None:
    if not text:
        return None
    try:
        return float(text.replace("%", "").replace("+", "").replace(",", ""))
    except ValueError:
        return None


_TICKER_RE = re.compile(r"^##\s+(.+?)\s*$")
_POSITION_RE = re.compile(r"^\*\*Position:\*\*\s+(.+)$")
_TOTAL_VALUE_RE = re.compile(r"^\*\*Total value:\*\*\s+(.+)$")
_PNL_RE = re.compile(r"^\*\*P/L:\*\*\s+([^(]+)\s+\(([-+0-9.]+%)\)$")
_QUOTE_RE = re.compile(r"^\*\*Quote:\*\*\s+([^\s]+)\s+\(([-+0-9.]+%)\s+vs prev close\)")
_REPORT_DATE_RE = re.compile(r"^-\s+Report date:\s+\*\*([^*]+)\*\*")
_ERROR_RE = re.compile(r"^-\s+\*\*([^*]+)\*\*:\s+(.+)$")


def parse_digest_summary(markdown_text: str) -> list[DigestSummaryRow]:
    rows: list[DigestSummaryRow] = []
    current: DigestSummaryRow | None = None
    section: str | None = None

    for raw_line in markdown_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue

        ticker_match = _TICKER_RE.match(line)
        if ticker_match:
            current = DigestSummaryRow(ticker=ticker_match.group(1))
            rows.append(current)
            section = None
            continue

        if current is None:
            continue

        position_match = _POSITION_RE.match(line)
        if position_match:
            current.position = position_match.group(1)
            continue

        total_value_match = _TOTAL_VALUE_RE.match(line)
        if total_value_match:
            current.total_value = total_value_match.group(1)
            current.total_value_num, current.currency = _parse_money(total_value_match.group(1))
            continue

        pnl_match = _PNL_RE.match(line)
        if pnl_match:
            current.pnl = pnl_match.group(1).strip()
            current.pnl_pct = pnl_match.group(2)
            current.pnl_num, _ = _parse_money(current.pnl)
            continue

        if line.startswith("### "):
            section = line[4:].strip().lower()
            continue

        quote_match = _QUOTE_RE.match(line)
        if quote_match:
            current.quote = quote_match.group(1)
            current.move_pct = quote_match.group(2)
            current.move_num = _parse_pct(quote_match.group(2))
            continue

        report_match = _REPORT_DATE_RE.match(line)
        if report_match:
            current.earnings_date = report_match.group(1)
            continue

        if line.startswith("- "):
            if section == "material news":
                current.material_news += 1
            elif section == "analyst actions":
                current.analyst_actions += 1
            elif section == "source errors":
                error_match = _ERROR_RE.match(line)
                if error_match:
                    current.errors.append(f"{error_match.group(1)}: {error_match.group(2)}")
                else:
                    current.errors.append(line[2:])

    return sorted(rows, key=lambda row: row.ticker)


@dataclass
class PortfolioSummary:
    ticker_count: int = 0
    position_count: int = 0
    total_value_by_ccy: dict[str, float] = field(default_factory=dict)
    total_pnl_by_ccy: dict[str, float] = field(default_factory=dict)
    cost_basis_by_ccy: dict[str, float] = field(default_factory=dict)
    movers_up: int = 0
    movers_down: int = 0
    top_gainer: DigestSummaryRow | None = None
    top_loser: DigestSummaryRow | None = None
    news_count: int = 0
    analyst_count: int = 0
    upcoming_earnings_count: int = 0
    error_count: int = 0

    def pnl_pct_by_ccy(self) -> dict[str, float]:
        result: dict[str, float] = {}
        for ccy, pnl in self.total_pnl_by_ccy.items():
            cost = self.cost_basis_by_ccy.get(ccy)
            if cost:
                result[ccy] = pnl / cost * 100.0
        return result


def summarize_portfolio(rows: list[DigestSummaryRow]) -> PortfolioSummary:
    s = PortfolioSummary()
    s.ticker_count = len(rows)
    for row in rows:
        if row.position:
            s.position_count += 1
        if row.total_value_num is not None:
            ccy = row.currency or ""
            s.total_value_by_ccy[ccy] = s.total_value_by_ccy.get(ccy, 0.0) + row.total_value_num
        if row.pnl_num is not None:
            ccy = row.currency or ""
            s.total_pnl_by_ccy[ccy] = s.total_pnl_by_ccy.get(ccy, 0.0) + row.pnl_num
            # cost basis = total_value - pnl
            if row.total_value_num is not None:
                cost = row.total_value_num - row.pnl_num
                s.cost_basis_by_ccy[ccy] = s.cost_basis_by_ccy.get(ccy, 0.0) + cost
        if row.move_num is not None:
            if row.move_num > 0:
                s.movers_up += 1
                if s.top_gainer is None or (row.move_num > (s.top_gainer.move_num or 0)):
                    s.top_gainer = row
            elif row.move_num < 0:
                s.movers_down += 1
                if s.top_loser is None or (row.move_num < (s.top_loser.move_num or 0)):
                    s.top_loser = row
        s.news_count += row.material_news
        s.analyst_count += row.analyst_actions
        if row.earnings_date:
            s.upcoming_earnings_count += 1
        if row.errors:
            s.error_count += 1
    return s
