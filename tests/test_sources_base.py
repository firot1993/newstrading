import asyncio
import pytest
from app.sources.base import run_with_retry, MissingApiKey


@pytest.mark.asyncio
async def test_run_with_retry_returns_first_success():
    calls = {"n": 0}

    async def f():
        calls["n"] += 1
        return "ok"

    assert await run_with_retry(f, max_attempts=3) == "ok"
    assert calls["n"] == 1


@pytest.mark.asyncio
async def test_run_with_retry_retries_then_succeeds():
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("boom")
        return "ok"

    assert await run_with_retry(flaky, max_attempts=3, base_delay=0.0) == "ok"
    assert calls["n"] == 3


@pytest.mark.asyncio
async def test_run_with_retry_raises_after_exhaustion():
    async def always_fails():
        raise RuntimeError("nope")

    with pytest.raises(RuntimeError, match="nope"):
        await run_with_retry(always_fails, max_attempts=2, base_delay=0.0)


@pytest.mark.asyncio
async def test_run_with_retry_does_not_retry_on_non_retriable():
    calls = {"n": 0}

    async def auth_err():
        calls["n"] += 1
        raise MissingApiKey("gemini")

    with pytest.raises(MissingApiKey):
        await run_with_retry(auth_err, max_attempts=3, base_delay=0.0)
    assert calls["n"] == 1
