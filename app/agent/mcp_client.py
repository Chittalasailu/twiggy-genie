"""Genie's connection to the Twiggy MCP server. Genie uses the same tools any outside MCP client gets."""
from __future__ import annotations

import json
import time
from contextlib import AsyncExitStack
from dataclasses import dataclass, field
from typing import Any, Optional

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

from .. import config


def default_mcp_url() -> str:
    return f"http://127.0.0.1:{config.PORT}/mcp"


def _error_payload(text: str) -> dict:
    """FastMCP prefixes tool errors ("Error executing tool x: {...}"); pull out our JSON error object."""
    start = text.find("{")
    if start >= 0:
        try:
            err = json.loads(text[start:])
            if isinstance(err, dict) and "code" in err:
                return err
        except ValueError:
            pass
    return {"code": "TOOL_ERROR", "message": text}


@dataclass
class ToolResult:
    name: str
    args: dict
    ok: bool
    data: Any = None
    error: Optional[dict] = None
    ms: int = 0

    def short(self) -> str:
        if not self.ok:
            return f"error {self.error.get('code')}: {self.error.get('message')}"
        return "ok"


@dataclass
class McpTools:
    token: str
    url: str = field(default_factory=default_mcp_url)
    calls: list[ToolResult] = field(default_factory=list)
    _stack: Optional[AsyncExitStack] = None
    _session: Optional[ClientSession] = None
    _tools: Optional[list] = None

    async def __aenter__(self) -> "McpTools":
        self._stack = AsyncExitStack()
        http = await self._stack.enter_async_context(httpx.AsyncClient(
            headers={"Authorization": f"Bearer {self.token}"}, timeout=httpx.Timeout(30, read=60)))
        read, write, _ = await self._stack.enter_async_context(streamable_http_client(self.url, http_client=http))
        self._session = await self._stack.enter_async_context(ClientSession(read, write))
        await self._session.initialize()
        return self

    async def __aexit__(self, *exc) -> None:
        if self._stack is not None:
            await self._stack.aclose()

    async def list_tools(self) -> list:
        if self._tools is None:
            self._tools = (await self._session.list_tools()).tools
        return self._tools

    async def call(self, name: str, args: Optional[dict] = None) -> ToolResult:
        args = {k: v for k, v in (args or {}).items() if v is not None}
        start = time.perf_counter()
        res = await self._session.call_tool(name, args)
        ms = int((time.perf_counter() - start) * 1000)
        text = "".join(getattr(c, "text", "") for c in res.content)
        if res.isError:
            err = _error_payload(text)
            out = ToolResult(name, args, False, error=err, ms=ms)
        else:
            data = res.structuredContent
            if data is None:
                try:
                    data = json.loads(text)
                except ValueError:
                    data = text
            out = ToolResult(name, args, True, data=data, ms=ms)
        self.calls.append(out)
        return out
