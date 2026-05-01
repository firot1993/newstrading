"""Gemini source: grounded web search for material news + analyst actions + earnings commentary."""
from __future__ import annotations

import asyncio
import json
from typing import Any

from app.sources.base import now_ms
from app.models import SourceResult


SOURCE = "gemini"
DEFAULT_MODEL = "gemini-2.0-flash"  # has google_search grounding
# Backwards-compat alias for tests / external callers.
MODEL = DEFAULT_MODEL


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


def _generate(api_key: str, ticker: str, today: str, model: str) -> str:
    from google.genai import types
    client = _client(api_key)
    resp = client.models.generate_content(
        model=model,
        contents=_build_prompt(ticker, today),
        config=types.GenerateContentConfig(
            tools=[types.Tool(google_search=types.GoogleSearch())],
            response_mime_type="application/json",
            temperature=0.2,
        ),
    )
    return resp.text or ""


async def fetch(
    ticker: str,
    *,
    today: str,
    api_key: str | None,
    model: str | None = None,
) -> SourceResult:
    started = now_ms()
    if not api_key:
        return SourceResult.failure(
            source=SOURCE,
            ticker=ticker,
            error="gemini api key not configured (see /settings)",
            duration_ms=now_ms() - started,
        )
    chosen_model = model or DEFAULT_MODEL
    try:
        text = await asyncio.to_thread(_generate, api_key, ticker, today, chosen_model)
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
