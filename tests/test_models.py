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
