from app.digest_summary import parse_digest_summary


def test_parse_digest_summary_extracts_table_rows():
    md = """# Daily Digest — 2026-04-30

## AAPL.US

**Position:** 10

**Total value:** 2,701.70 USD

**P/L:** +101.70 (+3.91%)

**Quote:** 270.17 (-0.20% vs prev close)

### Upcoming earnings
- Report date: **2026-05-01**

### Material news
- Apple ships X
- Apple expands Y

### Source errors
- **gemini**: gemini api key not configured

## 0700.HK

**Quote:** 467.80 (-2.38% vs prev close)

### Analyst actions
- Broker cuts target
"""

    rows = parse_digest_summary(md)

    assert len(rows) == 2
    assert rows[0].ticker == "0700.HK"
    assert rows[0].quote == "467.80"
    assert rows[0].move_pct == "-2.38%"
    assert rows[0].analyst_actions == 1
    assert rows[1].ticker == "AAPL.US"
    assert rows[1].position == "10"
    assert rows[1].total_value == "2,701.70 USD"
    assert rows[1].pnl == "+101.70"
    assert rows[1].pnl_pct == "+3.91%"
    assert rows[1].earnings_date == "2026-05-01"
    assert rows[1].material_news == 2
    assert rows[1].errors == ["gemini: gemini api key not configured"]
