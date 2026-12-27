"""REST API for the Genie web app, plus the eval-token contract and live order streams."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import secrets
import time
from collections import defaultdict, deque
from typing import Literal, Optional

import anyio
from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import commerce, config
from .accounts import create_eval_user, login, profile_out, signup, update_profile
from .agent.genie import run_turn
from .agent.llm import llm_enabled
from .commerce import CommerceError
from .db import get_db, session_scope
from .guardrails import looks_like_injection
from .models import ChatSession, GroupCart, User
from .schemas import (
    AddItemIn,
    CancelIn,
    ChatIn,
    EvalTokenIn,
    GroupAddIn,
    LoginIn,
    PlaceOrderIn,
    ProfileIn,
    SetQuantityIn,
    SignupIn,
)
from .security import bearer_from_header, issue_token, revoke_token, user_for_token

router = APIRouter(prefix="/api")
log = logging.getLogger("twiggy.api")
# Commit before the response is sent, so a token returned to the client is already usable.
DbDep = Depends(get_db, scope="function")


def agent_mcp_url(request: Request) -> str:
    """Genie calls the MCP endpoint of this same process over loopback (works behind any proxy)."""
    if config.AGENT_MCP_URL:
        return config.AGENT_MCP_URL
    server = request.scope.get("server") or ("127.0.0.1", config.PORT)
    return f"http://127.0.0.1:{server[1] or config.PORT}/mcp"

# ------------------------------------------------------------------ small in-memory rate limiter

_hits: dict[str, deque] = defaultdict(deque)
MAX_TRACKED_KEYS = 10_000


def rate_limit(request: Request, bucket: str, limit: int, per_seconds: int = 60, who: Optional[str] = None) -> None:
    """`limit` calls per window for `who`, by default the client address (which a caller can fake behind a proxy)."""
    key = f"{bucket}:{who or (request.client.host if request.client else 'x')}"
    now = time.monotonic()
    if len(_hits) > MAX_TRACKED_KEYS:
        for k in [k for k, q in _hits.items() if not q or now - q[-1] > per_seconds]:
            del _hits[k]
    q = _hits[key]
    while q and now - q[0] > per_seconds:
        q.popleft()
    if len(q) >= limit:
        raise CommerceError("RATE_LIMITED", "Too many requests, try again in a minute.", 429)
    q.append(now)


# ------------------------------------------------------------------ auth dependency

def current_user(authorization: Optional[str] = Header(default=None), db: Session = DbDep) -> User:
    user = user_for_token(db, bearer_from_header(authorization))
    if user is None:
        raise CommerceError("UNAUTHORIZED", "Log in first (missing or invalid bearer token).", 401)
    return user


def bearer(authorization: Optional[str] = Header(default=None)) -> str:
    return bearer_from_header(authorization) or ""


# ------------------------------------------------------------------ auth + profile

@router.post("/auth/signup", status_code=201)
def api_signup(body: SignupIn, request: Request, db: Session = DbDep):
    rate_limit(request, "signup", 20)
    user, token = signup(db, body)
    return {"token": token, "profile": profile_out(user)}


@router.post("/auth/login")
def api_login(body: LoginIn, request: Request, db: Session = DbDep):
    rate_limit(request, "login", 20)
    rate_limit(request, "login-email", 10, who=body.email.strip().lower()[:254])
    user, token = login(db, body.email, body.password)
    return {"token": token, "profile": profile_out(user)}


@router.post("/auth/logout")
def api_logout(token: str = Depends(bearer), db: Session = DbDep):
    if token:
        revoke_token(db, token)
    return {"ok": True}


@router.get("/me")
def api_me(user: User = Depends(current_user)):
    return profile_out(user)


@router.put("/me")
def api_update_me(body: ProfileIn, user: User = Depends(current_user), db: Session = DbDep):
    return profile_out(update_profile(db, user, body))


@router.post("/me/mcp-token")
def api_mcp_token(request: Request, user: User = Depends(current_user), db: Session = DbDep):
    token = issue_token(db, user, "mcp")
    base = config.PUBLIC_BASE_URL or str(request.base_url).rstrip("/")
    return {"token": token, "mcp_url": f"{base}/mcp",
            "client_config": {"mcpServers": {"twiggy": {"url": f"{base}/mcp",
                                                        "headers": {"Authorization": f"Bearer {token}"}}}}}


@router.post("/eval/token")
def api_eval_token(body: EvalTokenIn, request: Request, db: Session = DbDep):
    if not config.EVAL_TOKEN_ENABLED:
        raise CommerceError("DISABLED", "Eval tokens are disabled on this deployment.", 404)
    rate_limit(request, "eval", 600)
    user, token = create_eval_user(db, body)
    return {"token": token, "user_id": user.id, "profile": profile_out(user)}


# ------------------------------------------------------------------ catalog

@router.get("/restaurants")
def api_search(
    query: Optional[str] = Query(default=None, max_length=commerce.MAX_QUERY_CHARS), cuisine: Optional[str] = None, veg_only: bool = False,
    max_price: Optional[int] = Query(default=None, ge=1), min_rating: Optional[float] = Query(default=None, ge=0, le=5),
    max_eta_minutes: Optional[int] = Query(default=None, ge=1), min_spice: Optional[int] = Query(default=None, ge=0, le=5),
    max_spice: Optional[int] = Query(default=None, ge=0, le=5), exclude_allergens: Optional[str] = None,
    include_closed: bool = False, open_by_schedule_only: bool = False, city: Optional[str] = None,
    sort_by: Literal["relevance", "rating", "eta", "price"] = "relevance",
    veg: bool = False, price: Optional[int] = Query(default=None, ge=1), rating: Optional[float] = Query(default=None, ge=0, le=5),
    max_eta: Optional[int] = Query(default=None, ge=1),  # short names for the four main filters
    limit: int = Query(default=10, ge=1, le=25), user: User = Depends(current_user), db: Session = DbDep,
):
    try:
        return commerce.search_restaurants(
            db, user, query=query, cuisine=cuisine, veg_only=veg_only or veg, max_price=max_price or price,
            min_rating=min_rating or rating, max_eta_minutes=max_eta_minutes or max_eta, city=city, min_spice=min_spice, max_spice=max_spice,
            exclude_allergens=[a for a in (exclude_allergens or "").split(",") if a.strip()],
            include_closed=include_closed, open_by_schedule_only=open_by_schedule_only, sort_by=sort_by, limit=limit)
    except ValueError as exc:
        raise CommerceError("INVALID_INPUT", str(exc), 422) from exc


@router.get("/restaurants/{restaurant_id}/menu")
def api_menu(restaurant_id: str, user: User = Depends(current_user), db: Session = DbDep):
    return commerce.get_menu(db, user, restaurant_id)


# ------------------------------------------------------------------ cart

@router.get("/cart")
def api_cart(user: User = Depends(current_user), db: Session = DbDep):
    return commerce.cart_out(db, user)


@router.post("/cart/items")
def api_add(body: AddItemIn, user: User = Depends(current_user), db: Session = DbDep):
    return commerce.add_to_cart(db, user, body.dish_id, body.quantity, body.replace_cart)


@router.put("/cart/items/{dish_id}")
def api_set_qty(dish_id: str, body: SetQuantityIn, user: User = Depends(current_user), db: Session = DbDep):
    return commerce.set_quantity(db, user, dish_id, body.quantity)


@router.delete("/cart")
def api_clear(user: User = Depends(current_user), db: Session = DbDep):
    return commerce.clear_cart(db, user)


# ------------------------------------------------------------------ orders

@router.post("/orders/preview")
def api_preview(user: User = Depends(current_user), db: Session = DbDep):
    return commerce.preview_order(db, user)


@router.post("/orders", status_code=201)
def api_place(body: PlaceOrderIn, user: User = Depends(current_user), db: Session = DbDep):
    return commerce.place_order(db, user, body.confirmation_id, body.second_confirmation)


@router.get("/orders")
def api_orders(user: User = Depends(current_user), db: Session = DbDep):
    return {"orders": commerce.list_orders(db, user)}


@router.get("/orders/{order_id}")
def api_order(order_id: str, user: User = Depends(current_user), db: Session = DbDep):
    return commerce.track_order(db, user, order_id)


@router.post("/orders/{order_id}/cancel")
def api_cancel(order_id: str, body: CancelIn = CancelIn(), user: User = Depends(current_user), db: Session = DbDep):
    return commerce.cancel_order(db, user, order_id, body.reason)


@router.get("/orders/{order_id}/stream")
async def api_order_stream(order_id: str, token: str = Depends(bearer)):
    """Server-sent events with each new status or ETA until the order is delivered or cancelled."""

    def snapshot():
        with session_scope() as db:
            user = user_for_token(db, token)
            if user is None:
                raise CommerceError("UNAUTHORIZED", "Log in first.", 401)
            return commerce.track_order(db, user, order_id).model_dump()

    first = await anyio.to_thread.run_sync(snapshot)

    async def events():
        last = None
        snap = first
        for _ in range(3600):
            if (snap["status"], snap["minutes_remaining"]) != last:
                last = (snap["status"], snap["minutes_remaining"])
                yield f"event: status\ndata: {json.dumps(snap)}\n\n"
                if snap["status"] in ("DELIVERED", "CANCELLED"):
                    return
            else:
                yield ": keep-alive\n\n"
            await asyncio.sleep(1)
            snap = await anyio.to_thread.run_sync(snapshot)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ Genie chat

_turn_threads = anyio.CapacityLimiter(40)  # separate from the default pool, where the turns' own tool calls run
_turns: set[asyncio.Task] = set()  # keeps running turns from being garbage collected


@router.post("/chat")
async def api_chat(body: ChatIn, request: Request, token: str = Depends(bearer)):
    """Stream one Genie turn as server-sent events: session, tool_call, tool_result, text, cart, preview, order, done."""

    def who():
        with session_scope() as db:
            user = user_for_token(db, token)
            return user.id if user else None

    user_id = await anyio.to_thread.run_sync(who)
    if user_id is None:
        raise CommerceError("UNAUTHORIZED", "Log in first.", 401)
    rate_limit(request, "chat", 60, who=user_id)
    mcp_url = agent_mcp_url(request)
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue = asyncio.Queue()

    def put(event: Optional[dict]) -> None:
        loop.call_soon_threadsafe(queue.put_nowait, event)

    async def emit(event: dict) -> None:
        put(event)

    def turn() -> None:
        try:
            asyncio.run(run_turn(user_id=user_id, token=token, message=body.message, emit=emit,
                                 session_id=body.session_id, mcp_url=mcp_url))
        except Exception:  # surface failures to the client instead of ending the stream silently
            log.exception("Genie turn failed")
            put({"type": "error", "message": "Something went wrong on our side. Please send that again."})
            put({"type": "done", "outcome": "error", "tool_calls": 0, "latency_ms": 0})
        finally:
            put(None)

    # The turn runs in a thread of its own: its database calls would block the server's event loop, which other
    # requests need to commit and release their locks. If the client leaves, the turn still finishes and is saved.
    task = asyncio.create_task(anyio.to_thread.run_sync(turn, limiter=_turn_threads))
    _turns.add(task)
    task.add_done_callback(_turns.discard)

    async def stream():
        while (event := await queue.get()) is not None:
            yield f"event: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/chat/{session_id}")
def api_chat_history(session_id: str, user: User = Depends(current_user), db: Session = DbDep):
    chat = db.get(ChatSession, session_id)
    if chat is None or chat.user_id != user.id:
        raise CommerceError("NOT_FOUND", "No such chat.", 404)
    st = chat.state or {}
    return {"session_id": chat.id, "messages": st.get("messages", []),
            "awaiting": (st.get("pending") or {}).get("stage")}


# ------------------------------------------------------------------ group orders (bonus)

@router.post("/group")
def api_group_create(user: User = Depends(current_user), db: Session = DbDep):
    existing = db.scalar(select(GroupCart).where(GroupCart.host_user_id == user.id, GroupCart.active.is_(True)))
    if existing is None:
        existing = GroupCart(code=secrets.token_urlsafe(9), host_user_id=user.id)
        db.add(existing)
        db.flush()
    return {"code": existing.code, "path": f"/group.html?code={existing.code}"}


_HOST_ONLY = {"budget", "warnings"}  # cart fields that guests don't get


def _group_host(db: Session, code: str) -> User:
    g = db.get(GroupCart, code)
    if g is None or not g.active:
        raise CommerceError("NOT_FOUND", "This group order was placed or closed. Ask your friend for a new link.", 404)
    return db.get(User, g.host_user_id)


@router.get("/group/{code}")
def api_group_view(code: str, db: Session = DbDep):
    host = _group_host(db, code)
    cart = commerce.cart_out(db, host)
    menu = commerce.get_menu(db, host, cart.restaurant_id) if cart.restaurant_id else None
    return {"host": (host.name or "Your friend").split(" ")[0], "city": host.city,
            "rules": {"diet": host.diet, "allergens": host.allergens},
            "cart": cart.model_dump(exclude=_HOST_ONLY),
            "menu": menu.model_dump() if menu else None}


def _guest_name(name: str) -> str:
    """Anyone with the link chooses this name and the host's assistant reads it, so it gets the listing-text rules."""
    clean = re.sub(r"[^\w .'-]", "", name).strip()[:40]
    return "A friend" if not clean or looks_like_injection(name) else clean


@router.post("/group/{code}/items")
def api_group_add(code: str, body: GroupAddIn, request: Request, db: Session = DbDep):
    rate_limit(request, "group", 60)
    host = _group_host(db, code)
    cart = commerce.cart_out(db, host)
    dish = commerce.find_dish(db, body.dish_id)
    if not cart.restaurant_id:
        raise CommerceError("CART_EMPTY", "The host has to pick the restaurant first by adding a dish.")
    if dish.restaurant_id != cart.restaurant_id:
        raise CommerceError("DIFFERENT_RESTAURANT", "Group carts can only add from the host's restaurant.")
    cart = commerce.add_to_cart(db, host, body.dish_id, body.quantity, added_by=_guest_name(body.friend_name))
    return cart.model_dump(exclude=_HOST_ONLY)


@router.delete("/group")
def api_group_close(user: User = Depends(current_user), db: Session = DbDep):
    for g in db.scalars(select(GroupCart).where(GroupCart.host_user_id == user.id, GroupCart.active.is_(True))):
        g.active = False
    return {"ok": True}


@router.get("/health")
def api_health():
    """Liveness only. It is polled around the clock, and a query here would keep a serverless Postgres awake."""
    return {"ok": True, "agent_mode": "llm" if llm_enabled() else "rules"}


def error_response(exc: CommerceError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"error": exc.code, "message": exc.message, **exc.details})
