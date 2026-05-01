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
