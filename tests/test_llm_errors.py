"""A provider that times out or refuses the connection must surface as LlmError, so Genie falls back to rules."""
import asyncio

import pytest

from app import config
from app.agent import llm


@pytest.mark.parametrize("base_url", ["http://127.0.0.1:9/v1"])  # nothing listens on the discard port
def test_unreachable_provider_raises_llm_error(monkeypatch, base_url):
    monkeypatch.setattr(config, "LLM_BASE_URL", base_url)
    monkeypatch.setattr(config, "LLM_API_KEY", "test-key")
    monkeypatch.setattr(config, "LLM_TIMEOUT_SECONDS", 2.0)

    async def on_text(_):
        pass

    with pytest.raises(llm.LlmError):
        asyncio.run(llm.stream_chat([{"role": "user", "content": "hi"}], [], on_text))
