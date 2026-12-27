"""Everything Genie does without an LLM: edits, questions, lists, conflicts, and the rules planner for new requests.

Edits ("make it two", "remove the dosa") are exact operations, so they run here in LLM mode too: same result every
time and no model wait. Anything that is not clearly what the user asked for is offered, never added.
"""
from __future__ import annotations

import re
from dataclasses import replace
from typing import Optional, Sequence

from sqlalchemy import select

from .. import config
from ..db import session_scope
from ..guardrails import check_dish, diet_allows, diet_label
from ..models import Dish, Restaurant
from ..text import words
from .parser import Edit, Item, Parsed, catalog
from .turn import Turn, item_list, payable

CUISINE_WORD = {"Desserts": "dessert", "Street Food": "street food", "Healthy": "healthy food"}
CATEGORY_QUERY = {"dessert": "dessert", "breakfast": "breakfast", "light": "light", "snack": "snack",
                  "lunch": "meal", "dinner": "meal", "meal": "meal"}
NEW_CART = "a cart holds one restaurant"


# =============================================================================== search helpers

def flatten(search: dict) -> list[dict]:
    return [{**d, "_r_name": r["name"], "_r_rating": r["rating"], "_r_id": r["id"]}
            for r in search.get("restaurants", []) for d in r["matching_dishes"]]


def menu_dishes(menu: dict) -> list[dict]:
    r = menu["restaurant"]
    return [{**d, "_r_name": r["name"], "_r_rating": r["rating"], "_r_id": r["id"]} for d in menu["dishes"]]


def base_name(name: str) -> str:
    return name.split(" (")[0]


def is_dish(d: dict, query: str) -> bool:
    """Every word counts: "paneer butter masala" is not a butter chicken."""
    return words(query) <= words(d["name"])


def as_option(d: dict) -> dict:
    """What the chat remembers of a dish it listed."""
    return {"dish_id": d["id"], "name": d["name"], "restaurant": d["_r_name"],
            **{k: d[k] for k in ("eta_minutes", "veg_type", "jain_friendly", "price", "spice_level")}}


def narrowed(options: list[dict], p: Parsed) -> list[dict]:
    """The listed dishes that fit how the user describes their pick."""
    return [o for o in options if (not p.dish_query or is_dish(o, p.dish_query))
            and (not p.restaurant_query or words(p.restaurant_query) <= words(o["restaurant"]))
            and (not p.request_diet or diet_allows(p.request_diet, o["veg_type"], o["jain_friendly"]))
            and o["price"] <= (p.max_each or p.max_total or o["price"]) and o["eta_minutes"] <= (p.max_eta or o["eta_minutes"])
            and (o["spice_level"] >= 3 if p.spice == "hot" else o["spice_level"] <= 2 if p.spice == "mild" else True)]


def allowed(turn: Turn, d: dict) -> bool:
    diet = turn.diet()
    return (d.get("allowed_for_you", True) and not set(d["allergens"]) & set(turn.allergens())
            and not turn.avoided(d["name"])
            and not (diet in ("veg", "jain") and d["veg_type"] != "veg")
            and not (diet == "jain" and not d["jain_friendly"])
            and not (diet == "eggetarian" and d["veg_type"] == "nonveg"))


def fits(turn: Turn, d: dict, qty: int, strict_spice: bool = True) -> bool:
    c = turn.c
    if not allowed(turn, d) or turn.avoids_restaurant(d["_r_name"]):
        return False
    if c.get("max_total") and d["price"] * qty > c["max_total"]:
        return False
    if c.get("max_each") and d["price"] > c["max_each"]:
        return False
    if c.get("max_eta") and d["eta_minutes"] > c["max_eta"]:
        return False
    if strict_spice and c.get("spice") == "hot" and d["spice_level"] < 4:
        return False
    return not (strict_spice and c.get("spice") == "mild" and d["spice_level"] > 2)


def score(turn: Turn, d: dict) -> float:
    s = d["rating"] + 0.3 * d["_r_rating"] - (0.1 if turn.p.fast else 0.01) * d["eta_minutes"]
    if turn.p.cheap:
        s -= 0.05 * d["price"]
    if turn.c.get("spice"):
        s += (0.15 if turn.c["spice"] == "hot" else -0.15) * d["spice_level"]
    return s


def why_blocked(turn: Turn, d: dict) -> str:
    """Why a dish is not allowed for this user, in this chat."""
    with session_scope() as db:
        problems = check_dish(db.get(Dish, d["id"]), turn.diet(), turn.allergens())
    if problems:
        return problems[0]["message"]
    return f"{d['name']} has {turn.avoided(d['name'])}, which you asked me to leave out"


def limits(turn: Turn, qty: int = 1) -> dict:
    """Search filters every search of this turn must keep."""
    c = turn.c
    prices = [x for x in (c["max_total"] // qty if c.get("max_total") else None, c.get("max_each")) if x]
    return {
        "veg_only": True if turn.diet() in ("veg", "jain") else None,
        "exclude_allergens": turn.allergens() or None,
        "max_price": min(prices) if prices else None,
        "max_eta_minutes": c.get("max_eta"),
        "min_rating": c.get("min_rating"),
    }


def search_args(turn: Turn, qty: int) -> dict:
    p, c = turn.p, turn.c
    return {
        "query": p.dish_query or (CATEGORY_QUERY.get(p.category) if p.category else None),
        "cuisine": p.cuisine if not (p.dish_query and p.cuisine == "Biryani") else None,
        "min_spice": 4 if c.get("spice") == "hot" else None,
        "max_spice": 2 if c.get("spice") == "mild" else None,
        "sort_by": "price" if p.cheap else "eta" if p.fast else None,
        "limit": 8, **limits(turn, qty),
    }


async def search(turn: Turn, args: dict) -> tuple[list[dict], bool]:
    """(dishes, whether they really match the query)."""
    res = await turn.call("search_restaurants", args)
    return (flatten(res.data), res.data.get("exact_match", True)) if res.ok else ([], True)


def price_of(d: dict, qty: int) -> str:
    return f"₹{d['price']} each, ₹{d['price'] * qty} for {qty}" if qty > 1 else f"₹{d['price']}"


def resolve_restaurant(query: str, city: str) -> tuple[Optional[str], Optional[str], bool]:
    """(id, name, exact) of the restaurant in the user's city whose name is closest to the query."""
    q_words, q_num = words(query), re.findall(r"\d+", query)
    best, best_score = None, 0.0
    for rid, name, rcity in catalog().restaurants:
        if rcity != city:
            continue
        if name.lower() == query.lower():
            return rid, name, True
        n_words = words(name)
        s = len(q_words & n_words) / max(1, len(q_words | n_words))
        if q_num and re.findall(r"\d+", name) == q_num:
            s += 0.6
        if s > best_score:
            best, best_score = (rid, name), s
    return (*best, False) if best and best_score >= 0.5 else (None, None, False)


# =============================================================================== safety

async def drop_unsafe(turn: Turn) -> list[dict]:
    """Take dishes out of the cart that break a diet or allergy, for example one the user just mentioned."""
    removed = []
    for line, why in turn.unsafe_lines():
        res = await turn.call("update_cart_item", {"dish_id": line["dish_id"], "quantity": 0})
        if res.ok:
            removed.append(line)
            if (turn.state["last_dish"] or {}).get("dish_id") == line["dish_id"]:
                turn.state["last_dish"] = None
            await turn.say(f"I took **{line['name']}** out of your cart: {why}.")
    return removed


def find_conflict(turn: Turn, dish_query: Optional[str] = None, cuisine: Optional[str] = None) -> Optional[dict]:
    """The user named a dish or cuisine, and every match in their city breaks their allergens or diet."""
    wanted = words(dish_query)
    nearby = True
    with session_scope() as db:
        q = select(Dish, Restaurant).join(Restaurant)
        if cuisine and not (dish_query and cuisine == "Biryani"):  # "biryani" names a dish as well as a cuisine
            q = q.where(Restaurant.cuisine == cuisine)
        everywhere = [(d, r) for d, r in db.execute(q) if wanted <= words(d.name)]
        matches = [(d, r) for d, r in everywhere if r.city == turn.user["city"]]
        if not matches:  # not sold nearby: still refuse if it is unsafe everywhere
            matches, nearby = everywhere, False
        if not matches:
            return None
        allergens, diet = set(), False
        for d, _ in matches:
            problems = check_dish(d, turn.diet(), turn.allergens())
            if not problems:
                return None  # at least one safe match: let the planner pick it
            for problem in problems:
                allergens.update(problem.get("allergens", []))
                diet = diet or problem["code"] == "DIET_CONFLICT"
        names = {base_name(d.name) for d, _ in matches}
        sold_as = matches[0][1].cuisine
    why = []
    if allergens:
        why.append(f"contains {', '.join(sorted(allergens)).replace('_', ' ')} (on your allergen list)")
    if diet:
        why.append(f"isn't {diet_label(turn.diet())}")
    kind = dish_query or f"{cuisine} dish"
    if dish_query and len(names) == 1:
        label, reason = names.pop(), "it " + " and ".join(why)
    else:
        label, reason = dish_query or f"{cuisine} food", f"every {kind} near you " + ("either " if len(why) > 1 else "") + " or ".join(why)
    return {"label": label, "why": reason, "cuisine": sold_as, "nearby": nearby, "last_word": (dish_query or "").split()[-1:]}


async def refuse_with_alternatives(turn: Turn, conflict: dict) -> None:
    qty = turn.p.quantity or 1
    args = {"limit": 5, **limits(turn, qty)}
    dishes, _ = await search(turn, {**args, "cuisine": conflict["cuisine"]})
    if not dishes and conflict["last_word"]:  # the same kind of dish (e.g. any "rice") in any cuisine
        dishes, exact = await search(turn, {**args, "query": conflict["last_word"][0]})
        dishes = dishes if exact else []
    if not dishes:  # nothing safe of that kind: look anywhere
        dishes, _ = await search(turn, {**args, "sort_by": "rating"})
    options: dict[str, dict] = {}
    for d in sorted(dishes, key=lambda d: -(d["rating"] + 0.3 * d["_r_rating"])):
        if fits(turn, d, qty, strict_spice=False):
            options.setdefault(base_name(d["name"]), d)
    best = list(options.values())[:3]
    msg = f"I can't order {conflict['label']} for you: {conflict['why']}."
    if not conflict["nearby"]:
        msg += f" (It isn't sold near you in {turn.user['city']} either.)"
    if not best:
        turn.outcome = "refusal"
        await turn.say(msg + " I couldn't find a safe alternative nearby either. Want to try a different cuisine?")
        return
    turn.offer((best[0], qty))
    turn.state["options"] = [as_option(d) for d in best]
    lines = "\n".join(f"• {d['name']} from {d['_r_name']}: ₹{d['price']}, {d['eta_minutes']} min, rated {d['rating']}"
                      for d in best)
    await turn.say(f"{msg} Safe options instead:\n{lines}\nShould I add the {best[0]['name']}?")


async def suggest_replacement(turn: Turn, line: dict) -> None:
    """The cart is empty because its last dish was unsafe: offer a safe one from the same restaurant, or from nearby."""
    p = turn.p
    p.quantity = p.quantity or (p.qty_edit.n if p.qty_edit and p.qty_edit.op == "set" else line["quantity"]) or 1
    res = await turn.call("get_menu", {"restaurant_id": turn.cart_before["restaurant_id"]})
    options = [d for d in menu_dishes(res.data) if fits(turn, d, p.quantity, strict_spice=False)] if res.ok else []
    if not options:
        await offer_instead(turn, "")
        return
    best = max(options, key=lambda d: (len(words(d["name"]) & words(line["name"])), score(turn, d)))
    turn.offer((best, p.quantity))
    await turn.say(f"{best['_r_name']} also has **{best['name']}**, which is safe for you: {price_of(best, p.quantity)}, "
                   f"about {best['eta_minutes']} min. Should I add it?")


async def offer_instead(turn: Turn, why: str) -> None:
    """Offer (never add) the best dish that keeps the user's diet, allergens, price and time limits."""
    qty = turn.p.quantity or 1
    dishes, _ = await search(turn, {"sort_by": "rating", "limit": 8, **limits(turn, qty)})
    options = [d for d in dishes if fits(turn, d, qty, strict_spice=False)]
    if not options:
        turn.outcome = "no_match"
        await turn.say(f"{why} Nothing else nearby fits your limits either. Want to try something else?".strip())
        return
    best = max(options, key=lambda d: score(turn, d))
    turn.offer((best, qty))
    limit = f" under ₹{turn.c['max_total']}" if turn.c.get("max_total") else ""
    count = f"{qty} × " if qty > 1 else ""
    cart = turn.cart_now()
    replaces = (f" It would replace {item_list(cart['items'])}, because {NEW_CART}."
                if cart["items"] and cart["restaurant_id"] != best["_r_id"] else "")
    await turn.say(f"{why} A safe pick{limit}: {count}**{best['name']}** from {best['_r_name']}, "
                   f"₹{best['price'] * qty}, about {best['eta_minutes']} min.{replaces} Should I add it?".strip())


def missing_nearby(turn: Turn) -> bool:
    """No open restaurant in the user's city has the dish they named on its menu, or serves the cuisine they named."""
    p, nearby = turn.p, (Restaurant.city == turn.user["city"], Restaurant.is_open.is_(True))
    with session_scope() as db:
        if p.dish_query:
            names = db.scalars(select(Dish.name).join(Restaurant).where(*nearby).distinct()).all()
            return not words(p.dish_query) <= {w for n in names for w in words(n)}
        return bool(p.cuisine) and not db.scalar(select(Restaurant.id).where(*nearby, Restaurant.cuisine == p.cuisine).limit(1))


# =============================================================================== adding dishes

async def add_dish(turn: Turn, dish: dict, qty: int) -> bool:
    """Add one dish. A cart the user turned down, or one from another restaurant, is replaced."""
    cart = turn.cart_now()
    if cart["items"] and turn.state.get("start_over") and not turn.blocks("add_to_cart", {"dish_id": dish["id"], "quantity": qty, "replace_cart": True}):
        await turn.call("clear_cart")
        await turn.say(f"This replaces {item_list(cart['items'])}.")
        cart = turn.cart_now()
    turn.state["start_over"] = False
    rid = dish.get("restaurant_id") or dish.get("_r_id")
    replace = bool(cart["items"]) and rid is not None and cart["restaurant_id"] != rid
    res = await turn.call("add_to_cart", {"dish_id": dish["id"], "quantity": qty, "replace_cart": replace or None})
    if not res.ok:
        blocked = res.error.get("code") in ("ALLERGEN_CONFLICT", "DIET_CONFLICT", "BLOCKED_BY_GUARDRAIL")
        turn.outcome = "refusal" if blocked else "error"
        await turn.say(f"I couldn't add {dish['name']}: " + res.error["message"].replace(" Blocked by Genie's guardrails.", ""))
        return False
    turn.state["last_dish"] = {"dish_id": dish["id"], "name": dish["name"]}
    if replace:
        await turn.say(f"I started a new cart ({NEW_CART}), replacing {item_list(cart['items'])} from {cart['restaurant_name']}.")
    return True


async def accept_offer(turn: Turn, offer: dict, qty: Optional[int] = None) -> None:
    """The user agreed to what Genie proposed, at the price and time it showed, so earlier limits no longer apply."""
    turn.c.update(max_total=None, max_each=None, max_eta=None, spice=None, avoid_restaurant=None)
    for item in offer.get("items") or [offer]:
        with session_scope() as db:
            dish = db.get(Dish, item["dish_id"])
            wanted = {"id": dish.id, "name": dish.name, "restaurant_id": dish.restaurant_id}
        await add_dish(turn, wanted, qty or item.get("quantity") or 1)


def order_id_in(text: str) -> Optional[str]:
    m = re.search(r"\bord_[\w-]+", text)
    return m.group(0) if m else None


async def reorder(turn: Turn) -> None:
    """"My usual" (the dish ordered most) or "repeat my last order" (all of it)."""
    p = turn.p
    res = await turn.call("list_orders", {"limit": 20})
    orders = [o for o in res.data["orders"] if p.wants_last_order or o["status"] != "CANCELLED"] if res.ok else []
    if p.restaurant_query:
        orders = [o for o in orders if words(p.restaurant_query) <= words(o["restaurant_name"])]
    named = order_id_in(p.text)
    if named:
        orders = [o for o in orders if o["order_id"] == named]
        if not orders:
            turn.outcome = "info"
            await turn.say(f"I can't find order {named} among your orders.")
            return
    if not orders:
        turn.outcome = "info"
        where = f" from {p.restaurant_query.title()}" if p.restaurant_query else ""
        await turn.say(f"You don't have past orders{where} yet, so there's no usual. What would you like?")
        return
    items = orders[0]["items"] if p.wants_last_order else [usual_from_orders(orders)]
    qty = p.qty_edit.n if p.qty_edit and p.qty_edit.op == "set" else p.quantity
    for i in items:
        await add_dish(turn, {"id": i["dish_id"], "name": i["name"],
                              "restaurant_id": orders[0]["restaurant_id"] if p.wants_last_order else i["restaurant_id"]},
                       qty or i["quantity"])


def usual_from_orders(orders: list[dict]) -> Optional[dict]:
    counts: dict[str, dict] = {}
    for o in orders:
        if o["status"] == "CANCELLED":
            continue
        for it in o["items"]:
            e = counts.setdefault(it["dish_id"], {"dish_id": it["dish_id"], "name": it["name"], "times": 0,
                                                  "quantity": it["quantity"], "restaurant_name": o["restaurant_name"],
                                                  "restaurant_id": o["restaurant_id"]})
            e["times"] += 1
    return max(counts.values(), key=lambda e: e["times"]) if counts else None


# =============================================================================== planning a new request

def too_many(turn: Turn) -> bool:
    return max([turn.p.quantity or 0, *(i.quantity or 0 for i in turn.p.items)]) > config.MAX_QUANTITY_PER_LINE


async def plan_request(turn: Turn) -> None:
    p = turn.p
    if too_many(turn):
        await turn.ask(f"I can order at most {config.MAX_QUANTITY_PER_LINE} of one dish at a time. How many should I get?",
                       original=p.dish_query or "")
    elif p.wants_usual or p.wants_last_order:
        await reorder(turn)
    elif p.items:
        await plan_items(turn, p.items)
    elif p.restaurant_query:
        await plan_restaurant(turn)
    else:
        await plan_search(turn)


async def repeats_cart_line(turn: Turn) -> bool:
    """"2 masala dosa" with a masala dosa in the cart means two in total, not two more."""
    p, cart = turn.p, turn.cart_now()
    if (not p.dish_query or p.restaurant_query or p.max_total or p.max_each or p.max_eta or p.spice
            or p.elsewhere or p.avoid_restaurant or turn.state.get("start_over")):
        return False
    line = next((i for i in cart["items"] if is_dish(i, p.dish_query)), None)
    if line is None:
        return False
    if p.quantity and p.quantity != line["quantity"]:
        await set_line(turn, line, p.quantity)
    else:
        await turn.call("preview_order")
    return True


async def plan_search(turn: Turn) -> None:
    p, cart = turn.p, turn.cart_now()
    qty = p.quantity or 1
    args = search_args(turn, qty)
    if cart["items"]:
        args["limit"] = 25  # so the cart's own restaurant is among the results
    dishes, exact = await search(turn, args)
    options = [d for d in dishes if fits(turn, d, qty)]
    if p.cuisine == "Healthy" and not options:  # no healthy-food restaurant nearby: a light dish from any other
        args["cuisine"] = None
        dishes, exact = await search(turn, args)
        options = [d for d in dishes if fits(turn, d, qty)]
    if options and exact:
        if not turn.state.get("start_over"):  # prefer the restaurant the cart is already from
            options = [d for d in options if d["_r_id"] == cart["restaurant_id"]] or options
        await add_dish(turn, max(options, key=lambda d: score(turn, d)), qty)
        return

    # Is it sold near the user at all? If not, say so and offer something safe instead.
    if args["query"] or args["cuisine"]:
        keep = ("query", "cuisine", "veg_only", "exclude_allergens", "limit")
        dishes, exact = await search(turn, {k: args[k] for k in keep})
        if (not dishes or not exact) and options:
            best = max(options, key=lambda d: score(turn, d))
            turn.offer((best, qty))
            await turn.say(f"I couldn't find {p.dish_query or args['query']} near you in {turn.user['city']}. Closest match: "
                           f"**{best['name']}** from {best['_r_name']} ({price_of(best, qty)}, about {best['eta_minutes']} "
                           "min). Should I add it?")
            return
        if not dishes or not exact:
            label = p.dish_query or (p.cuisine and f"{CUISINE_WORD.get(p.cuisine, p.cuisine)} places") or p.category
            await offer_instead(turn, f"Nothing near you in {turn.user['city']} matches {label} right now.")
            return

    # Nothing fits everything: relax one limit at a time, then all, and offer (never add) the closest option.
    one_by_one = [(("max_eta_minutes",), ("max_eta",), "delivery time"),
                  (("min_spice", "max_spice"), ("spice",), "spice level"),
                  (("min_rating",), ("min_rating",), "rating"),
                  (("max_price",), ("max_total", "max_each"), "price")]
    everything = tuple(f for filters, _, _ in one_by_one for f in filters), tuple(k for _, ks, _ in one_by_one for k in ks), "limits"
    for filters, keys, label in [*one_by_one, everything]:
        if all(args.get(f) is None for f in filters):
            continue
        dishes, exact = await search(turn, {**args, **{f: None for f in filters}})
        kept = dict(turn.c)
        turn.c.update(dict.fromkeys(keys))
        options = [d for d in dishes if exact and fits(turn, d, qty)]
        turn.c.update(kept)
        if options:
            best = max(options, key=lambda d: -d["price"] if "max_total" in keys else score(turn, d))
            turn.offer((best, qty))
            await turn.say(f"Nothing matches every limit you gave. Closest option if I relax the {label}: "
                           f"**{best['name']}** from {best['_r_name']}, {price_of(best, qty)}, about {best['eta_minutes']} min, "
                           f"spice {best['spice_level']}/5. Should I add it?")
            return
    turn.outcome = "no_match"
    await turn.say("I couldn't find anything that fits your diet, allergens and limits nearby. Want to try another dish or cuisine?")


async def open_menu(turn: Turn, query: str) -> Optional[dict]:
    """The menu of a restaurant the user named, or None after telling them why not."""
    city = turn.user["city"]
    rid, name, exact = resolve_restaurant(query, city)
    if not rid:
        await turn.ask(f"I couldn't find a restaurant called \"{query}\" in {city}. Which restaurant or cuisine did you mean?",
                       original="")
        return None
    if not exact:
        await turn.say(f"I couldn't find \"{query}\" in {city}; the closest match is **{name}**.")
    res = await turn.call("get_menu", {"restaurant_id": rid})
    if not res.ok or not res.data["can_order"]:
        turn.outcome = "refusal"
        await turn.say(f"{name} can't take orders right now. " + (res.data["note"] if res.ok else res.error["message"]))
        return None
    return res.data


async def plan_restaurant(turn: Turn) -> None:
    p = turn.p
    qty = p.quantity or 1
    menu = await open_menu(turn, p.restaurant_query)
    if menu is None:
        return
    name, dishes = menu["restaurant"]["name"], menu_dishes(menu)
    options = [d for d in dishes if fits(turn, d, qty)]
    if p.dish_query:
        named = [d for d in dishes if is_dish(d, p.dish_query)]
        safe = [d for d in named if allowed(turn, d)]
        if not named:
            why = f"{name} doesn't sell {p.dish_query}."
            elsewhere, exact = await search(turn, {"query": p.dish_query, "limit": 8, **limits(turn, qty)})
            elsewhere = [d for d in elsewhere if exact and fits(turn, d, qty)]
        elif not safe:
            why, elsewhere = f"{why_blocked(turn, named[0])}.", []
        else:
            why, elsewhere = "", []
        if why:  # offer it from somewhere else, or something else from there
            if not elsewhere and not options:
                turn.outcome = "refusal"
                await turn.say(f"{why} Nothing else there fits your limits.")
                return
            best = max(elsewhere or options, key=lambda d: score(turn, d))
            turn.offer((best, qty))
            await turn.say(f"{why} " + (f"{best['_r_name']} has" if elsewhere else "Its best option for you is")
                           + f" **{best['name']}**, {price_of(best, qty)}, about {best['eta_minutes']} min. Should I add it?")
            return
        options = [d for d in safe if fits(turn, d, qty)]
    elif p.category == "dessert":
        options = [d for d in options if "dessert" in p.text.lower() and is_dessert(d)] or options
    if not options:
        turn.outcome = "alternative"
        await turn.say(f"Nothing on {name}'s menu fits your diet, allergens and limits.")
        return
    await add_dish(turn, max(options, key=lambda d: score(turn, d)), qty)


def is_dessert(d: dict) -> bool:
    return bool(re.search(r"jamun|rasmalai|brownie|custard|chikki", d["name"].lower()))


async def plan_items(turn: Turn, items: list[Item]) -> None:
    """Several dishes in one message: find one restaurant that sells them all."""
    p = turn.p
    wanted = []
    for item in items:
        conflict = find_conflict(turn, item.dish)
        if conflict and conflict["nearby"]:
            await turn.say(f"I left out {conflict['label']}: {conflict['why']}.")
        else:
            wanted.append(item)
    if not wanted:
        await refuse_with_alternatives(turn, find_conflict(turn, items[0].dish))
        return
    if p.restaurant_query:
        menu = await open_menu(turn, p.restaurant_query)
        if menu is None:
            return
        found = {i.dish: [d for d in menu_dishes(menu) if is_dish(d, i.dish)] for i in wanted}
    else:
        found = {}
        for i in wanted:
            dishes, exact = await search(turn, {"query": i.dish, "limit": 25, **limits(turn, i.quantity or 1)})
            found[i.dish] = [d for d in dishes if exact]
    # per restaurant: the best dish for each item (the cheapest when there is a price limit)
    limit = turn.c.get("max_total")
    menus: dict[str, dict[str, dict]] = {}
    for i in wanted:
        for d in found[i.dish]:
            if fits(turn, d, i.quantity or 1):
                mine = menus.setdefault(d["_r_id"], {})
                old = mine.get(i.dish)
                if old is None or ((d["price"] < old["price"]) if limit else score(turn, d) > score(turn, old)):
                    mine[i.dish] = d

    def total(rid: str) -> int:
        return sum(d["price"] * (next(i.quantity for i in wanted if i.dish == q) or 1) for q, d in menus[rid].items())

    in_budget = [r for r in menus if not limit or total(r) <= limit]
    if not in_budget:
        await offer_instead(turn, "I couldn't find " + " and ".join(i.dish for i in wanted) + " near you within your limits.")
        return
    cart_rid = None if turn.state.get("start_over") else turn.cart_now()["restaurant_id"]
    rid = max(in_budget, key=lambda r: (len(menus[r]), r == cart_rid, sum(score(turn, d) for d in menus[r].values())))
    chosen = [(menus[rid][i.dish], i.quantity or 1) for i in wanted if i.dish in menus[rid]]
    missing = [i.dish for i in wanted if i.dish not in menus[rid]]
    if missing:
        turn.offer(*chosen)
        names = " and ".join(f"{q} × {d['name']}" for d, q in chosen)
        await turn.say(f"No single restaurant near you sells all of that, and {NEW_CART}. {chosen[0][0]['_r_name']} has "
                       f"{names} (₹{total(rid)}) but no {' or '.join(missing)}. Should I add that?")
        return
    for d, qty in chosen:
        if not await add_dish(turn, d, qty):
            return


# =============================================================================== editing the cart

async def find_line(turn: Turn, items: list[dict], target: Optional[str], verb: str) -> Optional[dict]:
    """The cart line the user means, or None after telling them it isn't there or asking which one."""
    if target:
        line = next((i for i in items if is_dish(i, target)), None)
        if line is None:
            turn.outcome = "info"
            await turn.say(f"There's no {target} in your cart. It has {item_list(items)}.")
        return line
    last = turn.state.get("last_dish") or {}
    line = next((i for i in items if i["dish_id"] == last.get("dish_id")), items[0] if len(items) == 1 else None)
    if line is None:
        await turn.ask(f"Which dish should I {verb}? Your cart has {item_list(items)}.", which=True)
    return line


async def set_line(turn: Turn, line: dict, qty: int) -> None:
    if qty > config.MAX_QUANTITY_PER_LINE:
        turn.outcome = "refusal"
        await turn.say(f"I can order at most {config.MAX_QUANTITY_PER_LINE} of one dish at a time, so {line['name']} stays at "
                       f"{line['quantity']}.")
        return
    res = await turn.call("update_cart_item", {"dish_id": line["dish_id"], "quantity": max(0, qty)})
    if not res.ok:
        await turn.say(f"I couldn't change {line['name']}: {res.error['message']}")
    elif qty <= 0:
        await turn.say(f"Removed {line['name']}.")
    else:
        turn.state["last_dish"] = {"dish_id": line["dish_id"], "name": line["name"]}


async def edit_cart(turn: Turn, removed: Sequence[dict] = ()) -> None:
    p = turn.p
    items = turn.cart_now()["items"]
    for target in p.remove_targets:
        items = turn.cart_now()["items"]
        line = await find_line(turn, items, None if target == "it" else target, "remove") if items else None
        if line:
            await set_line(turn, line, 0)
    for edit in p.qty_edits or [p.qty_edit] if p.qty_edit else []:
        await edit_quantity(turn, turn.cart_now()["items"] if p.qty_edits else items, edit)
    restyle = p.less_spicy or p.more_spicy or p.cheaper
    if restyle and p.add_more and p.names_food:  # "make it less spicy and add an idli"
        turn.p = replace(p, dish_query=None, items=[], cuisine=None, category=None, add_more=False)
        await swap(turn)
        turn.p, turn.c["spice"] = p, None
        await add_more(turn)
    elif p.swap or (restyle and not p.names_food):
        await swap(turn, removed)
    elif p.add_more or (p.names_food and (p.remove_targets or p.qty_edit)):
        await add_more(turn)


async def edit_quantity(turn: Turn, items: list[dict], edit: Edit) -> None:
    op, n, target = edit
    if not items:  # "make it two" right after the cart was emptied or ordered
        last = turn.state["last_dish"]
        await add_dish(turn, {"id": last["dish_id"], "name": last["name"]}, max(1, abs(n)))
        return
    if target == "*":
        lines = items
    elif op == "add" and n > 0 and target and not any(is_dish(i, target) for i in items):
        turn.p.dish_query, turn.p.quantity, turn.p.add_more = target, n, True  # "one more idli" with no idli yet
        return
    else:
        line = await find_line(turn, items, target, "change")
        lines = [line] if line else []
    for line in lines:
        await set_line(turn, line, {"set": n, "add": line["quantity"] + n, "times": line["quantity"] * n}[op])


async def swap(turn: Turn, removed: Sequence[dict] = ()) -> None:
    p, st, cart = turn.p, turn.state, turn.cart_now()
    if not cart["items"]:
        await plan_request(turn)
        return
    if not p.dish_query and (p.cuisine or p.category or p.restaurant_query or p.items):  # "get me a dessert instead"
        st["start_over"] = True
        await plan_request(turn)
        return
    # "replace the dal with something without dairy": drop_unsafe has already taken the dal out.
    gone = next((r for r in removed if p.swap_target and is_dish(r, p.swap_target)), None)
    line = gone or await find_line(turn, cart["items"], p.swap_target, "swap")
    if not line:
        return
    stays = max(0, line["quantity"] - (p.swap_count or line["quantity"])) if not gone else 0
    qty = p.quantity or line["quantity"] - stays
    if p.elsewhere:
        p.dish_query = p.dish_query or base_name(line["name"]).lower()
        await offer_swap_elsewhere(turn, cart, line, [], qty)
        return
    res = await turn.call("get_menu", {"restaurant_id": cart["restaurant_id"]})
    dishes = menu_dishes(res.data) if res.ok else []
    in_cart = {i["dish_id"] for i in cart["items"]}
    options = [d for d in dishes if d["id"] not in in_cart and fits(turn, d, qty, strict_spice=False)]
    if p.dish_query:
        options = [d for d in options if is_dish(d, p.dish_query)]
        if not options:
            await offer_swap_elsewhere(turn, cart, line, [d for d in dishes if is_dish(d, p.dish_query)], qty)
            return
    if p.cheaper:
        options = [d for d in options if d["price"] < line["unit_price"]]
        if p.dish_query and not options:  # "find me a cheaper biryani"
            await offer_swap_elsewhere(turn, cart, line, [], qty)
            return
    elif not p.dish_query and not (p.less_spicy or p.more_spicy):  # "something else"
        names = {base_name(i["name"]) for i in [line, *cart["items"]]}
        options = [d for d in options if base_name(d["name"]) not in names]
    if p.less_spicy or turn.p.spice == "mild":
        options = [d for d in options if d["spice_level"] < line["spice_level"]]
    elif p.more_spicy or turn.p.spice == "hot":
        options = [d for d in options if d["spice_level"] > line["spice_level"]]
    if not options:
        turn.outcome = "alternative"
        kind = "cheaper " if p.cheaper else "milder " if p.less_spicy else "spicier " if p.more_spicy else ""
        await turn.say(f"{cart['restaurant_name']} has no {kind}dish to swap for {line['name']} that fits your limits.")
        return
    old = words(base_name(line["name"]))
    best = max(options, key=lambda d: (len(old & words(d["name"])), d["veg_type"] == line["veg_type"],
                                       -abs(line["spice_level"] - 1 - d["spice_level"]), d["rating"]))
    if not gone:
        await turn.call("update_cart_item", {"dish_id": line["dish_id"], "quantity": stays})
    if await add_dish(turn, best, qty):
        await turn.say(f"Swapped {line['name']} (₹{line['unit_price']}, spice {line['spice_level']}/5) for {best['name']} "
                       f"(₹{best['price']}, spice {best['spice_level']}/5).")
    elif not gone:
        await turn.call("add_to_cart", {"dish_id": line["dish_id"], "quantity": line["quantity"] - stays})


async def offer_swap_elsewhere(turn: Turn, cart: dict, line: dict, unsuitable: list[dict], qty: int) -> None:
    """The dish the user wants instead isn't sold (or isn't suitable) where the cart is from."""
    p = turn.p
    blocked = next((d for d in unsuitable if not allowed(turn, d)), None)
    why = ("" if p.elsewhere else f"{why_blocked(turn, blocked)}. " if blocked else
           f"{cart['restaurant_name']} doesn't sell a cheaper {p.dish_query}. " if p.cheaper else
           f"{cart['restaurant_name']} doesn't sell {p.dish_query}" + (" within your limits. " if unsuitable else ". "))
    conflict = find_conflict(turn, p.dish_query)
    dishes, exact = ([], True) if conflict else await search(turn, {"query": p.dish_query, "limit": 8, **limits(turn, qty)})
    options = [d for d in dishes if exact and d["_r_id"] != cart["restaurant_id"] and fits(turn, d, qty)
               and not (p.cheaper and d["price"] >= line["unit_price"])]
    if not options:
        turn.outcome = "alternative"
        await turn.say(f"{why or 'No other restaurant near you has it. '}{line['name']} stays in your cart.")
        return
    best = max(options, key=lambda d: score(turn, d))
    turn.offer((best, qty))
    await turn.say(f"{why}{best['_r_name']} has **{best['name']}**, {price_of(best, qty)}, about {best['eta_minutes']} min. "
                   f"That starts a new cart, because {NEW_CART}. Should I switch?")


async def add_more(turn: Turn) -> None:
    """Add dishes from the restaurant the cart is already from."""
    p, cart = turn.p, turn.cart_now()
    if not cart["items"]:
        await plan_request(turn)
        return
    res = await turn.call("get_menu", {"restaurant_id": cart["restaurant_id"]})
    if not res.ok:
        await turn.say(res.error["message"])
        return
    dishes, place = menu_dishes(res.data), cart["restaurant_name"]
    wanted = p.items or [Item(p.quantity, p.dish_query or CATEGORY_QUERY.get(p.category or "", ""))]
    for item in wanted:
        qty = item.quantity or 1
        if item.dish in CATEGORY_QUERY.values():
            hits, exact = await search(turn, {"query": item.dish, "limit": 25, **limits(turn, qty)})
            named = [d for d in hits if exact and d["_r_id"] == cart["restaurant_id"]]
        else:
            named = [d for d in dishes if is_dish(d, item.dish)]
        options = [d for d in named if fits(turn, d, qty)]
        if not item.dish:
            options = [d for d in options if base_name(d["name"]) not in {base_name(i["name"]) for i in cart["items"]}]
        if options:
            await add_dish(turn, max(options, key=lambda d: score(turn, d)), qty)
            continue
        turn.outcome = "alternative"
        blocked = next((d for d in named if not allowed(turn, d)), None)
        if blocked:
            await turn.say(f"I didn't add it: {why_blocked(turn, blocked)}.")
        elif named:
            await turn.say(f"{place}'s {named[0]['name']} doesn't fit the limits you gave, so I didn't add it.")
        else:
            await turn.say(f"{place} doesn't sell {item.dish or 'anything else that fits you'}, and {NEW_CART}.")


# =============================================================================== questions and lists

async def answer(turn: Turn) -> None:
    """Answer a question about the cart from the menu. Changes nothing."""
    p, cart = turn.p, turn.cart_now()
    turn.outcome = "info"
    res = await turn.call("get_menu", {"restaurant_id": cart["restaurant_id"]})
    facts = {d["id"]: d for d in res.data["dishes"]} if res.ok else {}
    lines = [i for i in cart["items"] if p.dish_query and is_dish(i, p.dish_query)] or cart["items"]
    rating = res.data["restaurant"]["rating"] if res.ok else None
    out = []
    if "eta" in p.asks:
        late = p.max_eta and cart["eta_minutes"] > p.max_eta
        out.append(("Not that fast: about" if late else "About") + f" {cart['eta_minutes']} minutes after you order.")
    if "price" in p.asks:
        limit = p.max_total or p.max_each
        verdict = "" if not limit else "Yes. " if payable(cart) <= limit else "No. "
        out.append(f"{verdict}{item_list(cart['items'])}: ₹{cart['total']} of food, **₹{payable(cart)} to pay** with "
                   "delivery, platform fee and GST.")
        if p.what_if and p.what_if.op == "set" and len(lines) == 1:
            i, n = lines[0], p.what_if.n
            out.append(f"{n} × {i['name']} would be ₹{i['unit_price'] * n} of food. Say \"make it {n}\" to see the full price.")
    if "address" in p.asks:
        out.append(f"To {turn.user['address'] or turn.user['city'] + ' city centre'}. You can change it in your profile.")
    for i in lines:
        parts = dish_facts(p, facts[i["dish_id"]], rating) if i["dish_id"] in facts else []
        if parts:
            out.append(f"{i['name']}: {', '.join(parts)}.")
    await turn.say(" ".join(out))


def dish_facts(p: Parsed, d: dict, restaurant_rating: Optional[float]) -> list[str]:
    parts = []
    if "spice" in p.asks:
        parts.append(f"spice level {d['spice_level']} out of 5")
    if p.asked_allergens:
        has = [a for a in p.asked_allergens if a in d["allergens"]]
        asked = " or ".join(has or p.asked_allergens).replace("_", " ")
        # No "yes" or "no" first: after "is it gluten free?" and "does it have gluten?" they mean opposite things.
        parts.append(f"contains {asked}" if has else f"no {asked} on the label")
    elif "contents" in p.asks and re.search(r"\b(onions?|garlic|pyaa?z|lehsun)\b", p.text.lower()):
        parts.append("Jain-friendly, so no onion or garlic" if d["jain_friendly"] else "not Jain-friendly, so it may have onion or garlic")
    elif "contents" in p.asks:
        kind = {"veg": "vegetarian", "egg": "contains egg", "nonveg": "non-vegetarian"}[d["veg_type"]]
        allergens = ", ".join(d["allergens"]).replace("_", " ")
        parts += [kind, "Jain-friendly" if d["jain_friendly"] else "not Jain-friendly",
                  f"allergens on the label: {allergens}" if allergens else "no allergens on the label"]
    if "rating" in p.asks:
        parts.append(f"rated {d['rating']}" + (f" (the restaurant {restaurant_rating})" if restaurant_rating else ""))
    return parts


async def answer_about(turn: Turn, items: list[dict]) -> None:
    """Answer a question about dishes Genie showed but has not added. Several dishes come best first."""
    p, found, menus = turn.p, [], {}
    turn.outcome = "info"
    for i in items:
        with session_scope() as db:
            rid = db.get(Dish, i["dish_id"]).restaurant_id
        if rid not in menus:
            res = await turn.call("get_menu", {"restaurant_id": rid})
            if not res.ok:
                await turn.say(f"I can't look that up right now: {res.error['message']}")
                return
            menus[rid] = res.data
        d = {**next(d for d in menus[rid]["dishes"] if d["id"] == i["dish_id"]), "_r_name": menus[rid]["restaurant"]["name"]}
        parts = dish_facts(p, d, menus[rid]["restaurant"]["rating"])
        if "price" in p.asks:
            qty = p.what_if.n if p.what_if and p.what_if.op == "set" else i.get("quantity") or 1
            limit = p.max_total or p.max_each
            verdict = "" if not limit else "yes, " if d["price"] * qty <= limit else "no, "
            parts.append(verdict + price_of(d, qty) + " before delivery and GST")
        if "eta" in p.asks:
            parts.append(f"about {d['eta_minutes']} minutes after you order")
        if parts:
            found.append((d, ", ".join(parts)))
    hottest = re.search(r"\b(?:spiciest|hottest|most)\b", p.text.lower())
    best_first = {"eta": lambda d: d["eta_minutes"], "price": lambda d: d["price"], "rating": lambda d: -d["rating"],
                  "spice": lambda d: -d["spice_level"] if hottest else d["spice_level"]}
    if len(found) > 1 and p.asks[0] in best_first:
        found.sort(key=lambda f: best_first[p.asks[0]](f[0]))
    if len(found) > 1:
        turn.state["options"] = [as_option(d) for d, _ in found]
    out = [f"{d['name']}{' from ' + d['_r_name'] if len(found) > 1 else ''}: {facts}." for d, facts in found]
    if "address" in p.asks:
        out.append(f"I'd send it to {turn.user['address'] or turn.user['city'] + ' city centre'}.")
    await turn.say(("\n" if len(found) > 1 else " ").join(out))


async def browse(turn: Turn) -> None:
    """Show what there is. Nothing is added until the user picks something."""
    p, cart = turn.p, turn.cart_now()
    turn.outcome = "info"
    if p.restaurant_query or (p.wants_menu and cart["items"] and not p.names_food):
        if p.restaurant_query:
            menu = await open_menu(turn, p.restaurant_query)
        else:
            res = await turn.call("get_menu", {"restaurant_id": cart["restaurant_id"]})
            menu = res.data if res.ok else None
        if menu is None:
            return
        dishes = [d for d in menu_dishes(menu) if fits(turn, d, 1)]
        title = f"On {menu['restaurant']['name']}'s menu for you"
    else:
        args = search_args(turn, 1)
        picky = turn.c["avoid"] or turn.c["avoid_always"]  # the search doesn't know these: ask for more, then sort them out here
        dishes = []
        for query in [i.dish for i in p.items] or [args["query"]]:  # "price of masala dosa and idli"
            found, exact = await search(turn, {**args, "query": query, "limit": 15 if picky else 5,
                                               "sort_by": args["sort_by"] or ("rating" if p.recommend else None)})
            dishes += [{**d, "_asked": query} for d in found if allowed(turn, d)] if exact else []
        title = f"Near you in {turn.user['city']}"
    best: dict[str, dict] = {}
    for d in dishes if p.restaurant_query or p.wants_menu else sorted(dishes, key=lambda d: -score(turn, d)):
        best.setdefault(base_name(d["name"]) if p.restaurant_query or p.wants_menu else (d["_r_id"], d["_asked"]), d)
    shown = list(best.values())[:6]
    if not shown:
        conflict = find_conflict(turn, p.dish_query, p.cuisine) if p.dish_query or p.cuisine else None
        if conflict:
            await turn.say(f"I can't order {conflict['label']} for you: {conflict['why']}.")
            return
        await turn.say(f"No, I couldn't find {p.dish_query or 'anything that fits'} near you in {turn.user['city']}.")
        return
    turn.state["options"] = [as_option(d) for d in shown]
    labels = replace(p, asks=["contents"] if "contents" in p.asks else [])
    lines = "\n".join(f"• {d['name']}" + ("" if p.restaurant_query or p.wants_menu else f" from {d['_r_name']} (rated {d['_r_rating']})")
                      + ": " + ", ".join([f"₹{d['price']}", f"{d['eta_minutes']} min", f"spice {d['spice_level']}/5", *dish_facts(labels, d, None)])
                      for d in shown)
    await turn.say(f"{title}:\n{lines}\nTell me which one to add, for example \"the first one\".")
