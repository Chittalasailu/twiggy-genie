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


def _fake_provider(monkeypatch, behaviour):
    """behaviour: model -> "ok" | "fail" | "fail_after_text". Records which models were called."""
    called = []

    async def fake_once(model, messages, tools, on_text, tool_choice="auto"):
        called.append(model)
        if behaviour[model] == "fail_after_text":
            await on_text("Looking")
            raise llm.LlmError("stream dropped")
        if behaviour[model] == "fail":
            raise llm.LlmError("HTTP 503: overloaded")
        return llm.LlmReply(content="ok", input_tokens=1000, output_tokens=100, model=model,
                            cost_usd=llm.cost_usd(1000, 100, model))

    monkeypatch.setattr(llm, "_stream_once", fake_once)
    return called


def test_overloaded_model_falls_through_to_the_next(monkeypatch):
    monkeypatch.setattr(config, "LLM_MODEL", "big")
    monkeypatch.setattr(config, "LLM_FALLBACK_MODELS", ["lite"])
    monkeypatch.setattr(config, "LLM_COOLDOWN_SECONDS", 60.0)
    called = _fake_provider(monkeypatch, {"big": "fail", "lite": "ok"})
    reply = _call()
    assert reply.model == "lite" and called == ["big", "lite"]
    assert reply.skipped and reply.skipped[0].startswith("big: ")
    assert llm.llm_paused_for() == 0  # lite is still available
    called.clear()
    assert _call().model == "lite" and called == ["lite"]  # big is skipped while paused


def test_no_second_model_after_text_reached_the_user(monkeypatch):
    monkeypatch.setattr(config, "LLM_MODEL", "big")
    monkeypatch.setattr(config, "LLM_FALLBACK_MODELS", ["lite"])
    called = _fake_provider(monkeypatch, {"big": "fail_after_text", "lite": "ok"})
    with pytest.raises(llm.LlmError):
        _call()
    assert called == ["big"]


def test_cost_uses_the_price_of_the_model_that_answered(monkeypatch):
    monkeypatch.setattr(config, "LLM_MODEL_PRICES", {"big": (1.0, 10.0), "lite": (0.1, 1.0)})
    assert llm.cost_usd(1_000_000, 100_000, "big") == pytest.approx(2.0)
    assert llm.cost_usd(1_000_000, 100_000, "lite") == pytest.approx(0.2)
    assert config._model_prices("a=0.3/2.5, b=1.5/7.5") == {"a": (0.3, 2.5), "b": (1.5, 7.5)}


def test_gemini_thought_signature_is_kept_and_sent_back(monkeypatch):
    """Gemini 3 rejects the next request unless each tool call's thought signature is echoed back."""
    import json as _json

    import httpx

    sig = {"google": {"thought_signature": "c2lnLTEyMw=="}}
    chunks = [
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "extra_content": sig,
                                               "function": {"name": "view_cart", "arguments": "{}"}}]}}]},
        {"choices": [], "usage": {"prompt_tokens": 10, "completion_tokens": 2}},
    ]
    body = "".join(f"data: {_json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
    seen = []

    def handler(request):
        seen.append(_json.loads(request.content))
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(config, "LLM_MODEL", "gemini-test")
    monkeypatch.setattr(config, "LLM_FALLBACK_MODELS", [])
    reply = _call()
    assert reply.tool_calls[0]["extra_content"] == sig


def test_reasoning_effort_and_timeout_are_set_per_model(monkeypatch):
    import json as _json

    import httpx

    body = 'data: {"choices": [{"delta": {"content": "hi"}}]}\n\ndata: [DONE]\n\n'
    sent, timeouts = [], []

    def handler(request):
        sent.append(_json.loads(request.content))
        timeouts.append(request.extensions["timeout"]["read"])
        return httpx.Response(200, text=body, headers={"content-type": "text/event-stream"})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    monkeypatch.setattr(config, "LLM_FALLBACK_MODELS", [])
    monkeypatch.setattr(config, "LLM_REASONING_EFFORT", {"thinker": "minimal"})
    monkeypatch.setattr(config, "LLM_MODEL_TIMEOUTS", {"thinker": 30.0})
    monkeypatch.setattr(config, "LLM_MODEL", "thinker")
    _call()
    monkeypatch.setattr(config, "LLM_MODEL", "plain")
    _call()
    assert sent[0]["reasoning_effort"] == "minimal" and "reasoning_effort" not in sent[1]
    assert timeouts == [30.0, 2.0]  # the fixture sets the default to 2 s
    assert config._per_model("a=low, b = minimal") == {"a": "low", "b": "minimal"}


def _slow_provider(monkeypatch, delay):
    called = []

    async def slow_once(model, messages, tools, on_text, tool_choice="auto"):
        called.append(model)
        await asyncio.sleep(delay)
        return llm.LlmReply(content="late", model=model)

    monkeypatch.setattr(llm, "_stream_once", slow_once)
    return called


def test_time_limit_covers_all_models_together(monkeypatch):
    monkeypatch.setattr(config, "LLM_MODEL", "a")
    monkeypatch.setattr(config, "LLM_FALLBACK_MODELS", ["b", "c"])
    called = _slow_provider(monkeypatch, 5.0)
    started = time.perf_counter()
    with pytest.raises(llm.LlmError, match="time limit for this message"):
        asyncio.run(llm.stream_chat([{"role": "user", "content": "hi"}], [], _noop, seconds=1.2))
    assert time.perf_counter() - started < 2.5
    assert called == ["a"]  # the first model used up the time, so the others were not tried or paused
    assert llm._model_paused_for("a") > 0 and llm._model_paused_for("b") == 0


def test_a_timeout_pauses_a_model_for_less_time_than_an_error(monkeypatch):
    import httpx

    monkeypatch.setattr(config, "LLM_COOLDOWN_SECONDS", 120.0)
    monkeypatch.setattr(config, "LLM_TIMEOUT_COOLDOWN_SECONDS", 30.0)
    monkeypatch.setattr(config, "LLM_MODEL", "slow")
    monkeypatch.setattr(config, "LLM_FALLBACK_MODELS", ["overloaded"])

    def handler(request):
        if b'"slow"' in request.content:
            raise httpx.ReadTimeout("", request=request)
        return httpx.Response(503, json={"error": {"status": "UNAVAILABLE", "message": "high demand"}})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(llm.LlmError, match="ReadTimeout.*503"):
        _call()
    assert 25 < llm._model_paused_for("slow") <= 30
    assert 5 < llm._model_paused_for("overloaded") <= 10


def test_a_busy_model_gets_a_second_try(monkeypatch):
    import httpx

    monkeypatch.setattr(config, "LLM_MODEL", "busy")
    monkeypatch.setattr(config, "LLM_FALLBACK_MODELS", [])
    calls = []

    def handler(request):
        calls.append(request)
        if len(calls) == 1:
            return httpx.Response(503, json={"error": {"status": "UNAVAILABLE", "message": "high demand"}})
        return httpx.Response(200, text='data: {"choices": [{"delta": {"content": "hello"}}]}\n\ndata: [DONE]\n\n')

    real_client = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    assert _call().content == "hello" and len(calls) == 2
    assert not llm._model_paused_for("busy")  # it answered, so the next message can use it


def test_a_rate_limit_pauses_a_model_until_the_provider_says(monkeypatch):
    import httpx

    monkeypatch.setattr(config, "LLM_COOLDOWN_SECONDS", 120.0)
    monkeypatch.setattr(config, "LLM_MODEL", "limited")
    monkeypatch.setattr(config, "LLM_FALLBACK_MODELS", ["unknown"])
    message = ("You exceeded your current quota, please check your plan and billing details. For more information on this error, head to: "
               "https://ai.google.dev. \\n* Quota exceeded for metric: generativelanguage.googleapis.com/generate_content_free_tier_requests, "
               "limit: 15, model: limited\\nPlease retry in 27.4s.")

    def handler(request):
        if b'"limited"' in request.content:
            return httpx.Response(429, json=[{"error": {"status": "RESOURCE_EXHAUSTED", "message": message}}])
        return httpx.Response(404, json={"error": {"message": "no such model"}})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(llm.httpx, "AsyncClient",
                        lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))
    with pytest.raises(llm.LlmError, match="free_tier_requests, limit: 15"):
        _call()
    assert 25 < llm._model_paused_for("limited") <= 28.4 and llm._model_paused_for("unknown") > 110
