"""ASGI entry point: REST API + MCP endpoint + Genie web app in one service."""
from __future__ import annotations

import asyncio
import contextlib
import logging

import anyio
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import SQLAlchemyError
from starlette.routing import Route

from . import config
from .api import error_response, router
from .commerce import CommerceError, orders_in_progress, sync_active_orders
from .db import session_scope
from .mcp_server import mcp, mcp_asgi_app
from .seed import init_db

log = logging.getLogger("twiggy")


async def _simulator_loop() -> None:
    """Moves active orders along their lifecycle so status changes are persisted even if nobody polls."""
    def tick():
        with session_scope() as db:
            return sync_active_orders(db)

    first = True  # orders may be left over from before a restart
    while True:
        if first or orders_in_progress():
            try:
                await anyio.to_thread.run_sync(tick)
                first = False
            except Exception:  # pragma: no cover - keep ticking
                log.exception("simulator tick failed")
        await asyncio.sleep(2)


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    sim = asyncio.create_task(_simulator_loop())
    async with mcp.session_manager.run():
        yield
    sim.cancel()


class WebFiles(StaticFiles):
    """Without this header browsers may keep running the previous app.js after a deploy. Unchanged files still cost
    only a 304."""

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app() -> FastAPI:
    app = FastAPI(title="Twiggy Commerce API + MCP", version="1.0.0", lifespan=lifespan)
    mcp_app = mcp_asgi_app()
    app.router.routes.append(Route("/mcp", endpoint=mcp_app))
    app.router.routes.append(Route("/mcp/", endpoint=mcp_app))
    app.include_router(router)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["*"],
        expose_headers=["Mcp-Session-Id", "WWW-Authenticate"],
    )

    @app.exception_handler(CommerceError)
    async def _commerce_error(_: Request, exc: CommerceError):
        return error_response(exc)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError):
        return JSONResponse(status_code=422, content={
            "error": "INVALID_INPUT",
            "message": "; ".join(f"{'.'.join(str(x) for x in e['loc'][1:])}: {e['msg']}" for e in exc.errors()),
        })

    @app.exception_handler(SQLAlchemyError)
    async def _database_error(_: Request, exc: SQLAlchemyError):
        log.error("database error", exc_info=exc)
        return JSONResponse(status_code=503, content={"error": "TEMPORARY_ERROR", "message": "Something went wrong. Try again."})

    app.mount("/", WebFiles(directory=config.WEB_DIR, html=True), name="web")
    return app


app = create_app()
