"""Minimal streaming client for any OpenAI-compatible chat completions API (Groq, Gemini, OpenRouter...)."""
from __future__ import annotations

import json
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


class LlmError(RuntimeError):
    pass


# Circuit breaker: after a failed call the provider is skipped for LLM_COOLDOWN_SECONDS, so a provider outage
# costs one slow turn, not one slow turn per message. Genie answers with the rules planner meanwhile.
_paused_until = 0.0


def llm_paused_for() -> float:
    """Seconds left before the LLM is tried again (0 when it is available)."""
    return max(0.0, _paused_until - time.monotonic())


def _trip() -> None:
    global _paused_until
    _paused_until = time.monotonic() + config.LLM_COOLDOWN_SECONDS


def reset_breaker() -> None:
    global _paused_until
    _paused_until = 0.0


def llm_enabled() -> bool:
    if config.AGENT_MODE == "rules":
        return False
    if config.AGENT_MODE == "llm":
        return True
    return bool(config.LLM_API_KEY)


def cost_usd(input_tokens: int, output_tokens: int) -> float:
    return input_tokens / 1e6 * config.LLM_PRICE_IN_PER_M + output_tokens / 1e6 * config.LLM_PRICE_OUT_PER_M


async def stream_chat(messages: list[dict], tools: list[dict], on_text) -> LlmReply:
    """Stream one completion. Calls `await on_text(delta)` for content tokens; returns the full reply."""
    body = {
        "model": config.LLM_MODEL,
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
        "temperature": 0.2,
        "stream": True,
        "stream_options": {"include_usage": True},
    }
    paused = llm_paused_for()
    if paused:
        raise LlmError(f"LLM paused for {paused:.0f}s after a recent failure")
    headers = {"Authorization": f"Bearer {config.LLM_API_KEY}", "Content-Type": "application/json"}
    reply = LlmReply()
    calls: dict[int, dict] = {}
    timeout = httpx.Timeout(config.LLM_TIMEOUT_SECONDS, connect=min(5.0, config.LLM_TIMEOUT_SECONDS))
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            for attempt in range(2):
                async with client.stream("POST", f"{config.LLM_BASE_URL}/chat/completions", json=body, headers=headers) as r:
                    if r.status_code == 400 and attempt == 0 and "stream_options" in body:
                        await r.aread()
                        body.pop("stream_options")  # some providers reject it
                        continue
                    if r.status_code >= 400:
                        text = (await r.aread()).decode(errors="replace")[:500]
                        raise LlmError(f"LLM HTTP {r.status_code}: {text}")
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
                break
    except httpx.HTTPError as exc:  # timeouts and dropped connections count as "LLM unavailable" too
        _trip()
        raise LlmError(f"LLM {type(exc).__name__}: {str(exc)[:200]}") from exc
    except (LlmError, ValueError) as exc:  # HTTP errors and malformed stream chunks
        _trip()
        if isinstance(exc, LlmError):
            raise
        raise LlmError(f"LLM sent malformed data: {str(exc)[:200]}") from exc
    for i in sorted(calls):
        c = calls[i]
        c["id"] = c["id"] or f"call_{i}"
        reply.tool_calls.append(c)
    if not reply.input_tokens:  # rough estimate when the provider sends no usage
        reply.input_tokens = sum(len(json.dumps(m)) for m in messages) // 4
        reply.output_tokens = (len(reply.content) + sum(len(c["arguments"]) for c in reply.tool_calls)) // 4
    return reply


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
