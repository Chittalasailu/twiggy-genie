"""Minimal streaming client for any OpenAI-compatible chat completions API (Groq, Gemini, OpenRouter...)."""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Optional

import httpx

from .. import config


@dataclass
class LlmReply:
    content: str = ""
    tool_calls: list[dict] = field(default_factory=list)
    input_tokens: int = 0
    output_tokens: int = 0
    model: str = ""
    cost_usd: float = 0.0
    skipped: list[str] = field(default_factory=list)  # "model: error" for models that failed before this one


class LlmError(RuntimeError):
    pause: Optional[float] = None  # seconds until the provider says a retry can work


class LlmTimeout(LlmError):
    """The model was too slow, which says less about its next reply than an error does: shorter pause.
    `limit` is the time it had if that was cut short; missing a short limit says even less."""

    def __init__(self, message: str, limit: Optional[float] = None):
        super().__init__(message)
        self.limit = limit


class LlmBusy(LlmTimeout):
    """HTTP 503, "high demand": comes back at once and is usually over in seconds, so it is worth another try."""


# Model fallback plus a circuit breaker per model. Models are tried in order (LLM_MODEL, then
# LLM_FALLBACK_MODELS). A model that fails (overloaded, rate-limited, unknown) is skipped for
# LLM_COOLDOWN_SECONDS, or for LLM_TIMEOUT_COOLDOWN_SECONDS or less if it only timed out, so one bad model costs
# one slow call, not one per message. When every model is paused or failing, LlmError reaches Genie, which goes on
# with the rule parser and the rules planner.
_paused_until: dict[str, float] = {}
BUSY_WAIT_SECONDS = 0.7
BUSY_RETRIES = 2
MIN_ATTEMPT_SECONDS = 1.0  # with less time left than this, don't start another model


def models() -> list[str]:
    out = []
    for m in [config.LLM_MODEL, *config.LLM_FALLBACK_MODELS]:
        if m and m not in out:
            out.append(m)
    return out


def _model_paused_for(model: str) -> float:
    return max(0.0, _paused_until.get(model, 0.0) - time.monotonic())


def llm_paused_for() -> float:
    """Seconds until some model can be tried again (0 when at least one is available)."""
    return min(_model_paused_for(m) for m in models())


def _trip(model: str, exc: LlmError) -> None:
    pause = config.LLM_COOLDOWN_SECONDS
    if isinstance(exc, LlmTimeout):
        pause = min(pause, config.LLM_TIMEOUT_COOLDOWN_SECONDS, 2 * exc.limit if exc.limit else pause)
    elif exc.pause:
        pause = min(pause, exc.pause)
    _paused_until[model] = time.monotonic() + pause


def reset_breaker() -> None:
    _paused_until.clear()


def llm_enabled() -> bool:
    if config.AGENT_MODE == "rules":
        return False
    if config.AGENT_MODE == "llm":
        return True
    return bool(config.LLM_API_KEY)


def _prices(model: str) -> tuple[float, float]:
    return config.LLM_MODEL_PRICES.get(model, (config.LLM_PRICE_IN_PER_M, config.LLM_PRICE_OUT_PER_M))


def cost_usd(input_tokens: int, output_tokens: int, model: str = "") -> float:
    price_in, price_out = _prices(model or config.LLM_MODEL)
    return input_tokens / 1e6 * price_in + output_tokens / 1e6 * price_out


async def stream_chat(messages: list[dict], tools: list[dict], on_text, prefer: Optional[str] = None,
                      seconds: Optional[float] = None, tool_choice: str = "auto") -> LlmReply:
    """Stream one completion from the first model that answers. Calls `await on_text(delta)` for content
    tokens; returns the full reply. Falls through to the next model only if nothing was streamed yet.
    `seconds` limits the whole call, all models together."""
    deadline = None if seconds is None else time.monotonic() + seconds
    available = [m for m in models() if not _model_paused_for(m)]
    if prefer in available:
        available.remove(prefer)
        available.insert(0, prefer)
    if not available:
        raise LlmError(f"LLM paused for {llm_paused_for():.0f}s after recent failures of every model")
    errors = []
    for model in available:  # grows by a model that was only busy: two more tries, after the others
        left = None if deadline is None else deadline - time.monotonic()
        if left is not None and left < MIN_ATTEMPT_SECONDS:
            errors.append("time limit for this message reached")
            break
        streamed = {"any": False}

        async def relay(delta: str, _s=streamed) -> None:
            _s["any"] = True
            await on_text(delta)

        try:
            try:
                async with asyncio.timeout(left):
                    reply = await _stream_once(model, messages, tools, relay, tool_choice)
            except TimeoutError as exc:
                raise LlmTimeout(f"no full reply within the {left:.0f}s left for this message", left) from exc
            reply.skipped = errors
            _paused_until.pop(model, None)
            return reply
        except LlmError as exc:
            _trip(model, exc)
            errors.append(f"{model}: {exc}")
            if isinstance(exc, LlmBusy) and available.count(model) <= BUSY_RETRIES:
                available.append(model)
                await asyncio.sleep(BUSY_WAIT_SECONDS)
            if streamed["any"]:
                break  # text already reached the user; a second model would repeat it
    raise LlmError("; ".join(errors)[:600])


async def _stream_once(model: str, messages: list[dict], tools: list[dict], on_text, tool_choice: str = "auto") -> LlmReply:
    body = {
        "model": model,
        "messages": messages,
        "tools": tools,
        "tool_choice": tool_choice,
        "temperature": 0.2,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    if config.LLM_REASONING_EFFORT.get(model):
        body["reasoning_effort"] = config.LLM_REASONING_EFFORT[model]
    headers = {"Authorization": f"Bearer {config.LLM_API_KEY}", "Content-Type": "application/json"}
    reply = LlmReply(model=model)
    calls: dict[int, dict] = {}
    wait = config.LLM_MODEL_TIMEOUTS.get(model, config.LLM_TIMEOUT_SECONDS)
    timeout = httpx.Timeout(wait, connect=min(5.0, wait))
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            for attempt in range(2):
                async with client.stream("POST", f"{config.LLM_BASE_URL}/chat/completions", json=body, headers=headers) as r:
                    if r.status_code == 400 and attempt == 0 and "stream_options" in body:
                        await r.aread()
                        body.pop("stream_options")  # some providers reject it
                        continue
                    if r.status_code == 503:
                        raise LlmBusy(f"HTTP 503: {_error_text(await r.aread())}", 5)
                    if r.status_code >= 400:
                        raw = await r.aread()
                        error = LlmError(f"HTTP {r.status_code}: {_error_text(raw)}")
                        error.pause = _retry_after(raw) if r.status_code == 429 else None
                        raise error
                    async for line in _sse_lines(r):
                        if line == "[DONE]":
                            break
                        chunk = json.loads(line)
                        usage = chunk.get("usage") or (chunk.get("x_groq") or {}).get("usage")
                        if usage:
                            reply.input_tokens = usage.get("prompt_tokens", reply.input_tokens)
                            reply.output_tokens = usage.get("completion_tokens", reply.output_tokens)
                        for choice in chunk.get("choices") or []:
                            delta = choice.get("delta") or {}
                            if delta.get("content"):
                                reply.content += delta["content"]
                                await on_text(delta["content"])
                            for tc in delta.get("tool_calls") or []:
                                slot = calls.setdefault(tc.get("index", len(calls)), {"id": "", "name": "", "arguments": ""})
                                slot["id"] = tc.get("id") or slot["id"]
                                fn = tc.get("function") or {}
                                slot["name"] += fn.get("name") or ""
                                slot["arguments"] += fn.get("arguments") or ""
                                if tc.get("extra_content"):  # Gemini thought signature; must be sent back as is
                                    slot["extra_content"] = tc["extra_content"]
                break
    except httpx.ReadTimeout as exc:  # connected, then silent; an unreachable provider is an ordinary failure
        raise LlmTimeout(f"{type(exc).__name__}: {str(exc)[:200]}") from exc
    except httpx.HTTPError as exc:  # refused and dropped connections count as "LLM unavailable" too
        raise LlmError(f"{type(exc).__name__}: {str(exc)[:200]}") from exc
    except ValueError as exc:  # malformed stream chunk
        raise LlmError(f"malformed data: {str(exc)[:200]}") from exc
    for i in sorted(calls):
        c = calls[i]
        c["id"] = c["id"] or f"call_{i}"
        reply.tool_calls.append(c)
    if not reply.input_tokens:  # rough estimate when the provider sends no usage
        reply.input_tokens = sum(len(json.dumps(m)) for m in messages) // 4
        reply.output_tokens = (len(reply.content) + sum(len(c["arguments"]) for c in reply.tool_calls)) // 4
    reply.cost_usd = cost_usd(reply.input_tokens, reply.output_tokens, model)
    return reply


def _retry_after(raw: bytes) -> Optional[float]:
    """Gemini's rate limit errors end with "Please retry in 27.4s"."""
    m = re.search(rb"retry in (?:(\d+)m)?([\d.]+)(m?s)", raw)
    return int(m[1] or 0) * 60 + float(m[2]) / (1000 if m[3] == b"ms" else 1) + 1 if m else None


def _error_text(raw: bytes) -> str:
    """The provider's own error message ({"error": {"status", "message"}}, possibly in a list), else raw text."""
    text = raw.decode(errors="replace")
    try:
        data = json.loads(text)
        err = (data[0] if isinstance(data, list) and data else data).get("error") or {}
        message = err.get("message") or ""
        quota = re.search(r"metric: \S*?(\w+), limit: \d+", message)  # which limit was hit; the message starts with generic help
        return f"{err.get('status') or err.get('type') or ''} {quota[0] if quota else message}".strip()[:160] or text[:160]
    except (ValueError, AttributeError):
        return " ".join(text.split())[:160]


async def _sse_lines(response) -> AsyncIterator[str]:
    async for line in response.aiter_lines():
        line = line.strip()
        if line.startswith("data:"):
            yield line[5:].strip()


def openai_tools(mcp_tools: list, exclude: set[str]) -> list[dict]:
    out = []
    for t in mcp_tools:
        if t.name in exclude:
            continue
        schema = dict(t.inputSchema or {"type": "object", "properties": {}})
        schema.pop("title", None)
        out.append({"type": "function", "function": {
            "name": t.name, "description": (t.description or "")[:900], "parameters": schema}})
    return out


def parse_args(raw: str) -> Optional[dict]:
    try:
        val = json.loads(raw or "{}")
        return val if isinstance(val, dict) else None
    except ValueError:
        return None
