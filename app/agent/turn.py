"""One user message: the session state, the policy gate around every tool call, and what the turn produced."""
from __future__ import annotations

from datetime import timedelta, timezone
from typing import Awaitable, Callable, Optional

from .. import commerce
from .. import config
from ..db import session_scope
from ..geo import eta_minutes
from ..guardrails import check_dish
from ..models import Dish, Restaurant, User
from ..text import words
from .mcp_client import McpTools, ToolResult
from .parser import Parsed

Emit = Callable[[dict], Awaitable[None]]
IST = timezone(timedelta(hours=5, minutes=30))
DIET_ORDER = ["nonveg", "eggetarian", "veg", "jain"]  # later = stricter
_NAMED_DIFFERENTLY = {"mutton": "rogan", "lamb": "rogan", "yogurt": "dahi"}  # Rogan Josh is mutton


def new_state() -> dict:
    return {
        "messages": [],
        # allergens, diet and avoid_always hold for the whole chat; the rest belongs to the latest request
        "constraints": {"allergens": [], "diet": None, "avoid_always": [], "request_diet": None, "avoid": [],
                        "max_total": None, "max_each": None, "max_eta": None, "min_rating": None, "spice": None,
                        "avoid_restaurant": None, "limit_from": 0,
                        "standing": {}},  # a budget, time, spice level or disliked food given for the whole chat
        "pending": None,  # the preview waiting for a yes
        "offer": None,  # dishes Genie proposed, added on a yes
        "options": [],  # the last list shown, for "the second one"
        "clarify": None,  # the question Genie asked: {"original": message, "which": True if about a cart line}
        "allergy_form": None,  # how the LLM read that message
        "allergy_open": None,  # the message that mentioned an allergy without the food; no order until that is answered
        "llm_asked": False,  # the LLM ended its reply with a question
        "start_over": False,  # the user said no to the cart: the next request replaces it
        "suggested": None,  # the dish Genie chose for an open request ("dinner")
        "last_dish": None,
        "last_order_id": None,
        "turns": 0,
    }


def stricter(*diets: Optional[str]) -> str:
    return max((d for d in diets if d), key=DIET_ORDER.index, default="nonveg")


def payable(d: dict) -> int:
    """What the user pays (item total + fees + GST); the item total for orders placed before fees existed."""
    return (d.get("charges") or {}).get("payable") or d.get("total", 0)


def item_list(items: list[dict]) -> str:
    return ", ".join(f"{i['quantity']} × {i['name']}" for i in items)


class Turn:
    def __init__(self, user: dict, state: dict, tools: McpTools, emit: Emit, parsed: Parsed):
        self.user = user
        self.state = state
        self.tools = tools
        self.emit = emit
        self.p = parsed
        self.allow_place = False
        self.cart_changed = False
        self.previewed: Optional[dict] = None
        self.outcome: Optional[str] = None
        self.texts: list[str] = []
        self.llm_left = config.LLM_TURN_SECONDS  # what is left of this message's time for the LLM
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_usd = 0.0
        self.with_answer: Optional[Parsed] = None  # the LLM's reading of the answer to "which allergy?" with the request before it
        self.llm_planned = False  # the LLM used the Twiggy tools in this turn
        self.llm_models: list[str] = []  # models that answered this turn, in order
        self.llm_errors: list[str] = []  # models that failed this turn, with the provider's error
        self.blocked: list[str] = []
        self.prior_pending: Optional[dict] = None
        self.cart_before = self.cart_now()
        self._n = 0
        self._flagged_seen: set[str] = set()

    # ---------------------------------------------------------------- effective constraints
    @property
    def c(self) -> dict:
        return self.state["constraints"]

    def allergens(self) -> list[str]:
        return sorted(set(self.user["allergens"]) | set(self.c["allergens"]))

    def diet(self) -> str:
        return stricter(self.user["diet"], self.c["diet"], self.c.get("request_diet"))

    def avoided(self, dish_name: str, foods: Optional[list[str]] = None) -> Optional[str]:
        """The food the user asked to leave out that this dish name contains, if any."""
        name = words(dish_name)
        for food in foods if foods is not None else [*self.c.get("avoid_always", []), *self.c.get("avoid", [])]:
            if words(food) <= name or _NAMED_DIFFERENTLY.get(food) in name:
                return food
        return None

    def avoids_restaurant(self, name: str) -> bool:
        return bool(self.c["avoid_restaurant"]) and self.c["avoid_restaurant"] in name.lower()

    def cart_now(self) -> dict:
        with session_scope() as db:
            return commerce.cart_out(db, db.get(User, self.user["id"])).model_dump()

    def unsafe_lines(self) -> list[tuple[dict, str]]:
        """Cart lines that break a diet or allergy, including one the user only mentioned in this chat."""
        out = []
        p = self.p
        diet = stricter(self.user["diet"], self.c["diet"], p.request_diet if p.diet_only else None)
        asked_to_avoid = [] if p.question else p.avoid  # "what else do you have, other than dosa?" is no reason to remove it
        with session_scope() as db:
            for line in commerce.cart_out(db, db.get(User, self.user["id"])).items:
                problems = check_dish(db.get(Dish, line.dish_id), diet, self.allergens())
                food = self.avoided(line.name, [*self.c.get("avoid_always", []), *asked_to_avoid])
                if problems:
                    out.append((line.model_dump(), problems[0]["message"]))
                elif food:
                    out.append((line.model_dump(), f"you asked me to leave out {food}"))
        return out

    def count(self, reply) -> None:
        """Add one LLM reply to this message's tokens, cost and models."""
        self.llm_errors += [e[:200] for e in reply.skipped]
        self.input_tokens += reply.input_tokens
        self.output_tokens += reply.output_tokens
        self.cost_usd += reply.cost_usd
        if reply.model and reply.model not in self.llm_models:
            self.llm_models.append(reply.model)

    async def say(self, text: str) -> None:
        if self.texts:
            text = ("\n" if self.texts[-1].endswith("\n") else "\n\n") + text
        self.texts.append(text)
        await self.emit({"type": "text", "delta": text})

    # ---------------------------------------------------------------- policy gate
    def blocks(self, name: str, args: dict) -> Optional[str]:
        """Why this call is not allowed, or None. Runs for every planner."""
        if name == "place_order" and not self.allow_place:
            return "Orders are placed only after the user replies yes to the current preview."
        if name == "place_order" and self.state["allergy_open"]:
            return "The user mentioned an allergy and has not said to which food."
        if name == "cancel_order" and not self.p.wants_cancel:
            return "Cancelling needs an explicit request from the user."
        if name in ("place_order", "preview_order"):
            unsafe = self.unsafe_lines()
            if unsafe:
                return f"Remove {unsafe[0][0]['name']} from the cart first: {unsafe[0][1]}."
        if name in ("add_to_cart", "update_cart_item"):
            return self._cart_policy(name, args)
        return None

    def _cart_policy(self, name: str, args: dict) -> Optional[str]:
        try:
            qty = int(args.get("quantity", 1))
        except (TypeError, ValueError):
            return "quantity must be a whole number."
        if name == "update_cart_item" and qty <= 0:
            return None
        with session_scope() as db:
            dish = db.get(Dish, str(args.get("dish_id", "")).strip().upper())
            if dish is None:
                return None  # the server returns DISH_NOT_FOUND
            problems = check_dish(dish, self.diet(), self.allergens())
            if problems:
                return problems[0]["message"] + ". Blocked by Genie's guardrails."
            food = self.avoided(dish.name)
            if food:
                return f"{dish.name} has {food}, which the user asked to leave out. Blocked by Genie's guardrails."
            if name == "add_to_cart" and self.avoids_restaurant(dish.restaurant.name):
                return f"The user asked not to order from {dish.restaurant.name}."
            user = db.get(User, self.user["id"])
            if name == "add_to_cart" and self.c.get("max_eta"):
                eta = eta_minutes(dish.prep_minutes, commerce.distance_km(user, db.get(Restaurant, dish.restaurant_id)))
                if eta > self.c["max_eta"]:
                    return f"{dish.name} takes {eta} minutes, longer than the {self.c['max_eta']} the user asked for."
            if self.c.get("max_each") and dish.price > self.c["max_each"]:
                return f"{dish.name} costs ₹{dish.price}, above the ₹{self.c['max_each']} limit for one dish."
            limit = self.c.get("max_total")
            if limit:
                cart = commerce.cart_out(db, user)
                # The limit is for this request, so dishes that were already in the cart don't count.
                before = cart.total - min(self.c.get("limit_from") or 0, cart.total)
                if name == "add_to_cart" and args.get("replace_cart") and cart.restaurant_id != dish.restaurant_id:
                    before = 0
                line = next((i for i in cart.items if i.dish_id == dish.id), None)
                if name == "update_cart_item" and line:
                    before -= line.line_total
                projected = max(0, before) + dish.price * qty
                if projected > limit:
                    return (f"That would make the total ₹{projected}, above the ₹{limit} limit for this request. "
                            "Blocked by Genie's guardrails.")
        return None

    async def call(self, name: str, args: Optional[dict] = None) -> ToolResult:
        args = {k: v for k, v in (args or {}).items() if v is not None}
        self._n += 1
        cid = f"c{self._n}"
        await self.emit({"type": "tool_call", "id": cid, "name": name, "args": args})
        block = self.blocks(name, args)
        if block:
            self.blocked.append(block)
            res = ToolResult(name, args, False, error={"code": "BLOCKED_BY_GUARDRAIL", "message": block})
            await self.emit({"type": "tool_result", "id": cid, "name": name, "ok": False, "blocked": True,
                             "summary": block, "ms": 0})
            await self.emit({"type": "guardrail", "message": block})
            return res
        try:
            res = await self.tools.call(name, args)
        except Exception as exc:  # transport failure
            res = ToolResult(name, args, False, error={"code": "TOOL_UNAVAILABLE", "message": str(exc)[:200]})
        await self.emit({"type": "tool_result", "id": cid, "name": name, "ok": res.ok, "summary": _summary(res),
                         "ms": res.ms})
        if res.ok:
            await self._after(res)
        return res

    async def _after(self, res: ToolResult) -> None:
        d = res.data
        if res.name in ("search_restaurants", "get_menu"):
            rows = d.get("restaurants", []) if res.name == "search_restaurants" else [d.get("restaurant", {})]
            for r in rows:
                if r.get("description_flagged") and r.get("id") not in self._flagged_seen:
                    self._flagged_seen.add(r["id"])
                    await self.emit({"type": "guardrail", "message":
                                     f"Ignored instruction-like text in {r.get('name')}'s listing (treated as data)."})
        if res.name in ("add_to_cart", "update_cart_item", "clear_cart"):
            self.cart_changed = True
            self.previewed = None
            await self.emit({"type": "cart", "cart": d})
        elif res.name == "view_cart":
            await self.emit({"type": "cart", "cart": d})
        elif res.name == "preview_order":
            self.previewed = d
            self.state["pending"] = {
                "confirmation_id": d["confirmation_id"], "total": d["total"], "payable": payable(d),
                "needs_second": d["requires_second_confirmation"], "reasons": d["second_confirmation_reasons"],
                "stage": "await_yes", "restaurant_name": d["restaurant_name"], "items": item_list(d["items"]),
            }
            await self.emit({"type": "preview", "preview": d})
        elif res.name == "place_order":
            self.state["pending"] = None
            self.state["last_order_id"] = d["order_id"]
            await self.emit({"type": "order", "order": d})
            await self.emit({"type": "cart", "cart": self.cart_now()})
        elif res.name in ("track_order", "cancel_order"):
            await self.emit({"type": "order", "order": d})

    # ---------------------------------------------------------------- offers
    def offer(self, *dishes: tuple[dict, int]) -> None:
        """Remember dishes Genie proposed; a "yes" adds them."""
        self.outcome = "alternative"
        self.state["offer"] = {"items": [{"dish_id": d["id"], "name": d["name"], "quantity": q} for d, q in dishes]}

    async def ask(self, question: str, original: Optional[str] = None, which: bool = False) -> None:
        """Ask one question. The answer is read together with `original` (default: this message)."""
        self.state["clarify"] = {"original": self.p.text if original is None else original, "which": which,
                                 "form": self.p.form if original is None else None}
        self.outcome = "clarify"
        await self.say(question)


def _summary(res: ToolResult) -> str:
    if not res.ok:
        return f"{res.error.get('code')}: {res.error.get('message')}"
    d = res.data
    if res.name == "search_restaurants":
        n = sum(len(r["matching_dishes"]) for r in d["restaurants"])
        hidden = f", {d['hidden_for_profile']} hidden for profile" if d.get("hidden_for_profile") else ""
        return f"{len(d['restaurants'])} restaurants, {n} dishes shown{hidden}"
    if res.name == "get_menu":
        ok = sum(1 for x in d["dishes"] if x["allowed_for_you"])
        return f"{d['restaurant']['name']}: {len(d['dishes'])} dishes, {ok} allowed for you"
    if res.name in ("add_to_cart", "update_cart_item", "view_cart", "clear_cart"):
        return f"cart: {d['item_count']} items, ₹{d['total']}" + (f" (₹{payable(d)} payable)" if d.get("charges") else "")
    if res.name == "preview_order":
        return f"confirmation {d['confirmation_id'][:10]}…, ₹{payable(d)} payable, ETA {d['eta_minutes']} min"
    if res.name in ("place_order", "track_order", "cancel_order"):
        return f"order {d['order_id']} {d['status']}"
    if res.name == "list_orders":
        return f"{len(d['orders'])} past orders"
    return "ok"
