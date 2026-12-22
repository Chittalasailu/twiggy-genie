"""A provider that times out or refuses the connection must surface as LlmError, so Genie falls back to rules,
and the circuit breaker must stop the next turns from waiting on the same broken provider."""
import asyncio
import time

import pytest

from app import config
from app.agent import llm


async def _noop(_):
    pass


def _call():
    return asyncio.run(llm.stream_chat([{"role": "user", "content": "hi"}], [], _noop))


@pytest.fixture(autouse=True)
def broken_provider(monkeypatch):
    monkeypatch.setattr(config, "LLM_BASE_URL", "http://127.0.0.1:9/v1")  # nothing listens on the discard port
    monkeypatch.setattr(config, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(config, "LLM_TIMEOUT_SECONDS", 2.0)
    llm.reset_breaker()
    yield
    llm.reset_breaker()


def test_unreachable_provider_raises_llm_error():
    with pytest.raises(llm.LlmError):
        _call()


def test_breaker_skips_the_provider_after_a_failure(monkeypatch):
    monkeypatch.setattr(config, "LLM_COOLDOWN_SECONDS", 60.0)
    with pytest.raises(llm.LlmError):
        _call()
    assert llm.llm_paused_for() > 50
    started = time.perf_counter()
    with pytest.raises(llm.LlmError, match="paused"):
        _call()
    assert time.perf_counter() - started < 0.1  # no network call while paused


def test_breaker_closes_after_the_cooldown(monkeypatch):
    monkeypatch.setattr(config, "LLM_COOLDOWN_SECONDS", 0.0)
    with pytest.raises(llm.LlmError):
        _call()
    assert llm.llm_paused_for() == 0
    with pytest.raises(llm.LlmError) as exc:
        _call()
    assert "paused" not in str(exc.value)  # it tried the provider again
