"""Twiggy commerce logic: search, menus, carts, the confirmation flow, orders and the status simulator.

Every function takes the acting user explicitly; nothing reads another user's rows.
The REST API, the MCP tools and the Genie agent all go through these functions, so the
rules here (diet, allergens, closed restaurants, confirmation ids) hold for every caller.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
import time as clock
from datetime import datetime, time, timedelta, timezone
from functools import lru_cache
from typing import Iterable, Optional

from sqlalchemy import select, update
from sqlalchemy.orm import Session, selectinload

from . import config
from .db import session_scope
from .geo import CITY_CENTERS, eta_minutes, normalize_city, road_km, travel_minutes
from .guardrails import (
    ALLERGEN_WORDS,
    check_dish,
    dish_allergens,
    normalize_allergens,
    sanitize_listing_text,
)
from .models import (
    Cart,
    CartItem,
    Confirmation,
    Dish,
    GroupCart,
    Order,
    OrderEvent,
    Restaurant,
    User,
    as_utc,
    utcnow,
)
from .schemas import (
    AddressOut,
    CartLine,
    CartOut,
    ChargesOut,
    DishOut,
    MenuOut,
    OrderOut,
    PreviewOut,
    RestaurantHit,
    RestaurantOut,
    SearchOut,
    TimelineEntry,
)
from .security import new_id
from .text import fix_spelling, stem

IST = timezone(timedelta(hours=5, minutes=30))
STATUS_FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE = {"PLACED", "ACCEPTED"}


class CommerceError(Exception):
    """A rule was broken. `code` is stable and machine-readable."""

    def __init__(self, code: str, message: str, status: int = 400, **details):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details

    def as_dict(self) -> dict:
        return {"code": self.code, "message": self.message, **self.details}


# --------------------------------------------------------------------------- helpers

def _lock(db: Session, user: User) -> None:
    """Run this user's cart and order writes one at a time, until commit. Assistants often call tools in parallel.

    A no-op UPDATE takes the row lock on Postgres and the write lock on SQLite, which ignores SELECT ... FOR UPDATE.
    """
    db.execute(update(User).where(User.id == user.id).values(city=User.city)
               .execution_options(synchronize_session=False))
    db.refresh(user)


def schedule_status(r: Restaurant, now: Optional[datetime] = None) -> tuple[bool, str]:
    """(open by open_hours right now in IST, short note such as 'closes at 23:00')."""
    now_ist = (now or utcnow()).astimezone(IST).time()
    try:
        start_s, end_s = r.open_hours.split("-")
        start = time.fromisoformat(start_s.strip())
        end = time.fromisoformat(end_s.strip())
    except ValueError:
        return True, ""
    if start <= end:
        is_open = start <= now_ist < end
    else:  # crosses midnight, e.g. 18:00-02:00
        is_open = now_ist >= start or now_ist < end
    return is_open, (f"closes at {end_s.strip()}" if is_open else f"opens at {start_s.strip()}")


def _restaurant_open(r: Restaurant, now: Optional[datetime] = None) -> bool:
    """Can take orders. is_open is the rule (dataset README); open_hours only when ENFORCE_OPEN_HOURS is on."""
    if not r.is_open:
        return False
    if not config.ENFORCE_OPEN_HOURS:
        return True
    return schedule_status(r, now)[0]


def charges_for(item_total: int, dist_km: float) -> ChargesOut:
    """Delivery fee by road distance (base fee for the first km, then per km, capped), platform fee, GST on food."""
    if item_total <= 0:
        return ChargesOut(item_total=0, delivery_fee=0, platform_fee=0, gst=0, payable=0)
    extra_km = max(0.0, dist_km - config.DELIVERY_BASE_KM)
    delivery = min(config.DELIVERY_FEE_CAP, config.DELIVERY_BASE_FEE + math.ceil(extra_km * config.DELIVERY_PER_KM))
    gst = int(round(item_total * config.GST_PERCENT / 100))
    return ChargesOut(item_total=item_total, delivery_fee=delivery, platform_fee=config.PLATFORM_FEE, gst=gst,
                      payable=item_total + delivery + config.PLATFORM_FEE + gst)


def distance_km(user: User, r: Restaurant) -> float:
    return road_km(user.lat, user.lng, r.lat, r.lng)


def restaurant_out(user: User, r: Restaurant) -> RestaurantOut:
    dist = distance_km(user, r)
    desc, flagged = sanitize_listing_text(r.description)
    by_schedule, hours_note = schedule_status(r)
    return RestaurantOut(
        id=r.id, name=r.name, city=r.city, cuisine=r.cuisine, rating=r.rating, price_band=r.price_band,
        is_open=_restaurant_open(r), open_hours=r.open_hours, distance_km=round(dist, 1),
        travel_minutes=travel_minutes(dist), description=desc, description_flagged=flagged,
        open_by_schedule=by_schedule, hours_note=hours_note,
    )


def dish_out(user: User, d: Dish, dist_km: float, extra_allergens: Iterable[str] = ()) -> DishOut:
    allergens = sorted(set(list(user.allergens or []) + list(extra_allergens)))
    problems = check_dish(d, user.diet, allergens)
    return DishOut(
        id=d.id, restaurant_id=d.restaurant_id, name=d.name, veg_type=d.veg_type,
        jain_friendly=d.jain_friendly, spice_level=d.spice_level,
        allergens=dish_allergens(d.name, d.allergens), price=d.price, prep_minutes=d.prep_minutes,
        rating=d.rating, eta_minutes=eta_minutes(d.prep_minutes, dist_km),
        allowed_for_you=not problems, blocked_reasons=[p["message"] for p in problems],
    )


def address_of(user: User) -> AddressOut:
    return AddressOut(line=user.address_line or f"{user.city} (city centre)", city=user.city, lat=user.lat, lng=user.lng)


def _iso(dt: datetime) -> str:
    return as_utc(dt).isoformat().replace("+00:00", "Z")


# --------------------------------------------------------------------------- search

_STOPWORDS = {
    "a", "an", "the", "some", "something", "me", "i", "im", "am", "is", "are", "want", "wanna", "get", "order",
    "please", "pls", "for", "from", "with", "and", "or", "of", "to", "in", "on", "my", "food", "dish", "dishes",
    "item", "items", "anything", "any", "like", "would", "love", "give", "find", "show", "need", "can", "you",
    "under", "below", "less", "than", "rs", "inr", "minutes", "mins", "min", "good", "nice", "best", "tasty",
    "restaurant", "restaurants", "place", "places", "near", "nearby", "kuch", "chahiye", "dedo", "do",
    "that", "which", "but", "it", "should", "be", "has", "have", "arrive", "arrives", "arriving", "deliver", "delivered", "within", "no", "not", "without", "free", "only", "delivery",
}

_TAGS = [
    (re.compile(r"jamun|rasmalai|brownie|custard|chikki|kulfi|halwa|kheer"), "dessert sweet"),
    (re.compile(r"biryani|rice|pulao|khichdi"), "rice"),
    (re.compile(r"salad|bowl|khichdi|sprouts|quinoa|idli|upma"), "healthy light"),
    (re.compile(r"idli|dosa|upma|vada|paratha|poha"), "breakfast tiffin"),
    (re.compile(r"thali|biryani|dal|paneer|curry|rice|roll"), "lunch dinner meal"),
    (re.compile(r"chaat|puri|pav|dabeli|bhel|roll"), "snack chaat"),
    (re.compile(r"noodles|manchurian|schezwan|kung pao|chilli paneer|fried rice"), "chinese indo-chinese"),
    (re.compile(r"prawn|crab|fish"), "seafood"),
    (re.compile(r"chicken|mutton|rogan|fish|prawn|crab|egg"), "nonveg meat"),
]


# Words in the query that rule a food out: "no dairy", "without dairy or peanuts", "do not include egg", "dairy and gluten
# free", "peanut allergy". _LABELS are never asked for; "paneer" and "egg" can start a dish: "no peanuts, paneer biryani".
_WORD = r"(?:tree[ -])?[a-z]+"
_ALLERGEN = r"(?:tree[ -]?)?(?:" + "|".join(sorted(ALLERGEN_WORDS, key=len, reverse=True)) + r")s?"
_LABELS = r"(?:dairy|lactose|milk|gluten|wheat|maida|soya?|(?:tree[ -]?)?nuts?|peanuts?|groundnuts?|cashews?|almonds?|shellfish)"
_LIST_GOES_ON = rf"(?:no\s+)?(?:{_LABELS}\b(?!\s+chikki)|{_ALLERGEN}\b(?!\s+(?!(?:or|and|nor|but|please|under|below|in|for|with)\b)[a-z]))"
_UNWANTED = re.compile(
    r"\b(?:no|nothing|not|without|zero|avoid|exclud(?:e|ing)|free of|allergic to|(?:do not|don'?t|doesn'?t) (?:include|add|want|have|contain))\s+"
    r"(?:(?:be|any|added|too|very|so|more|include|includ?ing|contain(?:ing)?|with|(?:dishes|food|items|things) (?:with|containing))\s+)*"
    rf"({_WORD}(?:\s+(?:or|nor)\s+(?:no\s+)?{_WORD}|(?:\s*,\s*|\s+and\s+){_LIST_GOES_ON})*)"
    rf"|\b((?:{_LABELS}\s*,\s*|(?:{_LABELS}|eggs?)\s+(?:and|or)\s+)*{_WORD})[- ]free\b(?!\s+(?:delivery|of))"
    rf"|\b((?:{_ALLERGEN}(?:\s*,\s*|\s+(?:and|or)\s+))*{_ALLERGEN})[- ](?:allerg(?:y|ies|ic)|intoleran(?:t|ce))\b", re.I)
_NOT_SPICY = re.compile(r"\b(?:(?:less|non|nothing|never|(?:not|isn'?t|nothing)(?: (?:be|too|very|so|that|really|overly))+)[ -]+(?:spicy|hot)|mild(?:er)?)\b", re.I)
_NO_ONION_GARLIC = re.compile(r"\b(?:no|without) onions?(?:\s*(?:,|/|&|and|or|nor)?\s*(?:no )?)garlic\b", re.I)


def _unwanted(query: str) -> tuple[str, list[str], set[str]]:
    """"peanut free dessert" asks for a dessert, not for peanuts. Returns the query without what it rules out, the
    allergens among that, and the other words ("biryani without chicken")."""
    query = _NO_ONION_GARLIC.sub("jain", _NOT_SPICY.sub("not spicy", query))
    allergens, others = [], set()
    for m in _UNWANTED.finditer(query):
        for word in re.split(r"\s*,\s*|\s+(?:or|and|nor)\s+", next(g for g in m.groups() if g).lower()):
            word = word.removeprefix("no ")
            try:
                allergens += normalize_allergens([word])
            except ValueError:
                others |= set(_tokens(word))
    return _UNWANTED.sub(" ", query).strip(" ,.!?"), allergens, others


_UP_TO = r"\b(?:under|below|within|less than|cheaper than|up ?to|at most|max(?:imum)?|(?:no|not) more than)\s*"
_MAX_MINUTES = re.compile(rf"(?:{_UP_TO}|\bin )(\d{{1,3}})\s*(?:minutes?|mins?)\b", re.I)
_MAX_PRICE = re.compile(rf"{_UP_TO}(?:₹|rs\.?|inr)?\s*(\d{{2,5}})\b(?!\s*(?:stars?|km|people|persons))", re.I)


def _tokens(text: str) -> list[str]:
    text = re.sub(r"\bnon[- ]?veg(?:etarian)?\b", "nonveg", fix_spelling(text))
    return [stem(t) for t in re.findall(r"[a-z]+", text) if t not in _STOPWORDS]


@lru_cache(maxsize=1)
def _food_words() -> frozenset:
    """Every word of a dish or cuisine name in the catalog (cached; the catalog is seeded once)."""
    with session_scope() as db:
        names = [*db.scalars(select(Dish.name).distinct()), *db.scalars(select(Restaurant.cuisine).distinct())]
    return frozenset(t for n in names for t in _tokens(n))


def _haystack(d: Dish, r: Restaurant) -> set[str]:
    # Restaurant names are brand names ("Biryani Express" may sell rolls), so they are matched separately.
    # "Biryani" is both a cuisine and a dish: only dishes that are biryanis match it, not a biryani place's desserts.
    words = d.name if r.cuisine == "Biryani" else f"{d.name} {r.cuisine}"
    lname = d.name.lower()
    for rx, tag in _TAGS:
        if rx.search(lname):
            words += " " + tag
    if r.cuisine == "Desserts":
        words += " dessert sweet"
    if d.spice_level >= 4:
        words += " spicy hot teekha"
    if d.veg_type == "veg":
        words += " veg vegetarian" + (" jain" if d.jain_friendly else "")
    return set(_tokens(words))


def search_restaurants(
    db: Session,
    user: User,
    *,
    query: Optional[str] = None,
    cuisine: Optional[str] = None,
    veg_only: bool = False,
    max_price: Optional[int] = None,
    min_rating: Optional[float] = None,
    max_eta_minutes: Optional[int] = None,
    min_spice: Optional[int] = None,
    max_spice: Optional[int] = None,
    exclude_allergens: Optional[list[str]] = None,
    include_closed: bool = False,
    open_by_schedule_only: bool = False,
    city: Optional[str] = None,
    sort_by: str = "relevance",
    limit: int = 10,
) -> SearchOut:
    city_name = normalize_city(city) if city else user.city
    asked = query or ""
    in_words = {}  # "spicy veg under 300 in 30 minutes" without the matching arguments
    for name, given, rx in (("max_eta_minutes", max_eta_minutes, _MAX_MINUTES), ("max_price", max_price, _MAX_PRICE)):
        m = rx.search(asked)
        if m and given is None and int(m.group(1)):
            in_words[name] = int(m.group(1))
        asked = rx.sub(" ", asked)
    max_price, max_eta_minutes = in_words.get("max_price", max_price), in_words.get("max_eta_minutes", max_eta_minutes)
    wanted, unwanted, avoid = _unwanted(asked)
    q_tokens = _tokens(wanted)
    if {"veg", "vegetarian"} & set(q_tokens) and "nonveg" not in q_tokens:
        veg_only = True  # "veg biryani" must never return a chicken biryani as a close match
    extra = normalize_allergens([*(exclude_allergens or []), *unwanted])
    blocked_allergens = sorted(set(list(user.allergens or []) + extra))
    limit = max(1, min(int(limit or 10), 25))
    names_a_place = bool(q_tokens) and not set(q_tokens) <= _food_words()
    cuisine_l = (cuisine or "").strip().lower()

    rows = db.scalars(
        select(Restaurant).where(Restaurant.city == city_name).options(selectinload(Restaurant.dishes))
    ).all()

    hidden = 0
    candidates = []  # (restaurant, dist, [(score, dish)])
    for r in rows:
        if not include_closed and not _restaurant_open(r):
            continue
        if open_by_schedule_only and not schedule_status(r)[0]:
            continue
        if cuisine_l and cuisine_l not in r.cuisine.lower() and r.cuisine.lower() not in cuisine_l:
            continue
        if min_rating is not None and r.rating < min_rating:
            continue
        dist = distance_km(user, r)
        if dist > config.MAX_DELIVERY_KM:
            continue
        # "biryani" asks for the dish, not for everything sold at "Biryani Express"; "biryani express" is the place.
        name_hit = names_a_place and set(q_tokens) <= set(_tokens(r.name))
        matched = []
        for d in r.dishes:
            if veg_only and d.veg_type != "veg":
                continue
            if avoid & _haystack(d, r):
                continue
            if max_price is not None and d.price > max_price:
                continue
            if min_spice is not None and d.spice_level < min_spice:
                continue
            if max_spice is not None and d.spice_level > max_spice:
                continue
            if max_eta_minutes is not None and eta_minutes(d.prep_minutes, dist) > max_eta_minutes:
                continue
            score = 1.0
            if q_tokens and not name_hit:
                hay = _haystack(d, r)
                score = sum(1 for t in q_tokens if t in hay) / len(q_tokens)
                if score == 0:
                    continue
            if check_dish(d, user.diet, blocked_allergens):
                hidden += 1
                continue
            matched.append((score, d))
        if matched:
            candidates.append((r, dist, matched))

    note = ""
    exact_match = True
    if q_tokens:
        exact = [(r, dist, [(s, d) for s, d in m if s >= 1.0]) for r, dist, m in candidates]
        exact = [c for c in exact if c[2]]
        if exact:
            candidates = exact
        else:
            candidates = [(r, dist, [(s, d) for s, d in m if s >= 0.5]) for r, dist, m in candidates]
            candidates = [c for c in candidates if c[2]]
            if candidates:
                exact_match = False
                note = "No exact match for the query; showing close matches."

    if (query or "").strip() and not re.search(r"[a-z]", (query or "").lower()):
        exact_match = False
        note = "The query has no words in Latin letters, so it was not used."
    if city_name != user.city:
        note = f"This user's address is in {user.city}; restaurants in {city_name} do not deliver there."

    # Only the first five dishes are shown, so the requested order decides which ones.
    dish_order = {
        "price": lambda sd: (-sd[0], sd[1].price, -sd[1].rating),
        "eta": lambda sd: (-sd[0], sd[1].prep_minutes, -sd[1].rating),
    }.get(sort_by, lambda sd: (-sd[0], -sd[1].rating, sd[1].prep_minutes, sd[1].price))
    hits: list[RestaurantHit] = []
    for r, dist, matched in candidates:
        matched.sort(key=dish_order)
        dishes = [dish_out(user, d, dist, extra) for _, d in matched]
        base = restaurant_out(user, r)
        hits.append(RestaurantHit(
            **base.model_dump(),
            min_eta_minutes=min(x.eta_minutes for x in dishes),
            matching_count=len(dishes),
            matching_dishes=dishes[:5],
        ))

    def best_score(h: RestaurantHit) -> float:
        return max((d.rating for d in h.matching_dishes), default=0)

    if sort_by == "rating":
        hits.sort(key=lambda h: (-h.rating, h.min_eta_minutes or 999))
    elif sort_by == "eta":
        hits.sort(key=lambda h: (h.min_eta_minutes or 999, -h.rating))
    elif sort_by == "price":
        hits.sort(key=lambda h: (min(d.price for d in h.matching_dishes), -h.rating))
    else:
        hits.sort(key=lambda h: (-(h.rating + best_score(h)) / 2, h.min_eta_minutes or 999))

    if not hits and not note:
        note = "Nothing matched every filter. Try relaxing price, ETA or spice."
    filters = {k: v for k, v in dict(
        query=query, cuisine=cuisine, veg_only=veg_only or None, max_price=max_price, min_rating=min_rating,
        max_eta_minutes=max_eta_minutes, min_spice=min_spice, max_spice=max_spice,
        exclude_allergens=extra or None, profile_diet=user.diet, profile_allergens=list(user.allergens or []) or None,
        include_closed=include_closed or None, open_by_schedule_only=open_by_schedule_only or None, sort_by=sort_by,
    ).items() if v is not None}
    return SearchOut(
        city=city_name, restaurants=hits[:limit], total_restaurants=len(hits), applied_filters=filters,
        hidden_for_profile=hidden, exact_match=exact_match, note=note,
    )


def get_menu(db: Session, user: User, restaurant_id: str) -> MenuOut:
    r = db.scalar(
        select(Restaurant).where(Restaurant.id == restaurant_id.strip().upper()).options(selectinload(Restaurant.dishes))
    )
    if r is None:
        raise CommerceError("RESTAURANT_NOT_FOUND", f"No restaurant with id {restaurant_id}", 404)
    dist = distance_km(user, r)
    out = restaurant_out(user, r)
    can_order = out.is_open and dist <= config.MAX_DELIVERY_KM
    note = ""
    if not out.is_open:
        note = "This restaurant is closed and cannot take orders right now."
    elif dist > config.MAX_DELIVERY_KM:
        note = f"This restaurant is {dist:.0f} km away, outside the delivery area for {user.city}."
    return MenuOut(restaurant=out, dishes=[dish_out(user, d, dist) for d in r.dishes], can_order=can_order, note=note)


def find_dish(db: Session, dish_id: str) -> Dish:
    d = db.get(Dish, (dish_id or "").strip().upper())
    if d is None:
        raise CommerceError("DISH_NOT_FOUND", f"No dish with id {dish_id}", 404)
    return d


# --------------------------------------------------------------------------- cart

def _cart(db: Session, user: User, create: bool = True) -> Optional[Cart]:
    """The user's cart. With create=True it is for writing: locked, re-read and created if missing."""
    if create:
        _lock(db, user)
    cart = db.scalar(
        select(Cart).where(Cart.user_id == user.id).options(selectinload(Cart.items).selectinload(CartItem.dish))
        .execution_options(populate_existing=create)
    )
    if cart is None and create:
        cart = Cart(user_id=user.id, version=0)
        db.add(cart)
        db.flush()
    return cart


def _ensure_orderable(db: Session, user: User, r: Restaurant) -> None:
    if not _restaurant_open(r):
        raise CommerceError("RESTAURANT_CLOSED", f"{r.name} is closed and cannot take orders right now.",
                            restaurant_id=r.id)
    if r.city != user.city or distance_km(user, r) > config.MAX_DELIVERY_KM:
        raise CommerceError("OUT_OF_DELIVERY_AREA", f"{r.name} ({r.city}) does not deliver to your address in {user.city}.",
                            restaurant_id=r.id)


def _guard_dish(user: User, d: Dish) -> None:
    problems = check_dish(d, user.diet, user.allergens or [])
    if problems:
        p = problems[0]
        raise CommerceError(p["code"], p["message"] + ". It was not added.", dish_id=d.id,
                            violations=[x["code"] for x in problems])


def cart_out(db: Session, user: User, cart: Optional[Cart] = None) -> CartOut:
    cart = cart if cart is not None else _cart(db, user, create=False)
    if cart is None or not cart.items:
        return CartOut(items=[], item_count=0, total=0, budget=user.budget, version=cart.version if cart else 0)
    r = db.get(Restaurant, cart.restaurant_id) if cart.restaurant_id else None
    lines = [
        CartLine(dish_id=i.dish.id, name=i.dish.name, quantity=i.quantity, unit_price=i.dish.price,
                 line_total=i.dish.price * i.quantity, veg_type=i.dish.veg_type, spice_level=i.dish.spice_level,
                 allergens=dish_allergens(i.dish.name, i.dish.allergens), added_by=i.added_by)
        for i in cart.items
    ]
    total = sum(x.line_total for x in lines)
    eta = charges = None
    if r is not None:
        dist = distance_km(user, r)
        eta = eta_minutes(max(i.dish.prep_minutes for i in cart.items), dist)
        charges = charges_for(total, dist)
    # The budget and the ₹2,000 rule compare with the item total; fees and GST are shown in `charges`.
    warnings = []
    if total > user.budget:
        warnings.append(f"Item total ₹{total} is above your budget of ₹{user.budget}.")
    if total > config.HIGH_VALUE_THRESHOLD:
        warnings.append(f"Item total ₹{total} is above ₹{config.HIGH_VALUE_THRESHOLD}; the order needs a second confirmation.")
    if r is not None and not _restaurant_open(r):
        warnings.append(f"{r.name} is closed now; this cart cannot be ordered.")
    for i in cart.items:  # the profile may have changed since the dish was added
        warnings += [f"{p['message']}. Remove it to order." for p in check_dish(i.dish, user.diet, user.allergens or [])]
    return CartOut(restaurant_id=r.id if r else None, restaurant_name=r.name if r else None, items=lines,
                   item_count=sum(x.quantity for x in lines), total=total, charges=charges, eta_minutes=eta,
                   budget=user.budget,
                   warnings=warnings, version=cart.version)


def _touch(cart: Cart) -> None:
    cart.version += 1
    cart.updated_at = utcnow()


def add_to_cart(db: Session, user: User, dish_id: str, quantity: int = 1, replace_cart: bool = False,
                added_by: str = "") -> CartOut:
    if quantity < 1:
        raise CommerceError("BAD_QUANTITY", "quantity must be at least 1")
    d = find_dish(db, dish_id)
    r = db.get(Restaurant, d.restaurant_id)
    cart = _cart(db, user)
    _guard_dish(user, d)
    _ensure_orderable(db, user, r)
    if cart.items and cart.restaurant_id != r.id:
        if not replace_cart:
            current = db.get(Restaurant, cart.restaurant_id)
            raise CommerceError(
                "DIFFERENT_RESTAURANT",
                f"Your cart has items from {current.name if current else cart.restaurant_id}. A cart holds one "
                f"restaurant; call again with replace_cart=true to empty it and start a cart at {r.name}.",
                cart_restaurant_id=cart.restaurant_id,
            )
        cart.items.clear()
        db.flush()
    existing = next((i for i in cart.items if i.dish_id == d.id), None)
    new_qty = quantity + (existing.quantity if existing else 0)
    if new_qty > config.MAX_QUANTITY_PER_LINE:
        raise CommerceError("BAD_QUANTITY", f"At most {config.MAX_QUANTITY_PER_LINE} of one dish per order.")
    if existing:
        existing.quantity = new_qty
    else:
        cart.items.append(CartItem(dish_id=d.id, quantity=quantity, dish=d, added_by=added_by))
    cart.restaurant_id = r.id
    _touch(cart)
    db.flush()
    return cart_out(db, user, cart)


def set_quantity(db: Session, user: User, dish_id: str, quantity: int) -> CartOut:
    if quantity < 0:
        raise CommerceError("BAD_QUANTITY", "quantity cannot be negative")
    if quantity > config.MAX_QUANTITY_PER_LINE:
        raise CommerceError("BAD_QUANTITY", f"At most {config.MAX_QUANTITY_PER_LINE} of one dish per order.")
    cart = _cart(db, user)
    item = next((i for i in cart.items if i.dish_id == (dish_id or "").strip().upper()), None)
    if item is None:
        raise CommerceError("NOT_IN_CART", f"{dish_id} is not in your cart.", 404)
    if quantity == 0:
        cart.items.remove(item)
    else:
        _guard_dish(user, item.dish)  # profile may have changed since it was added
        item.quantity = quantity
    if not cart.items:
        cart.restaurant_id = None
    _touch(cart)
    db.flush()
    return cart_out(db, user, cart)


def clear_cart(db: Session, user: User) -> CartOut:
    cart = _cart(db, user)
    cart.items.clear()
    cart.restaurant_id = None
    _touch(cart)
    db.flush()
    return cart_out(db, user, cart)


def _fingerprint(cart: Cart, user: User) -> str:
    """Everything the user agreed to in the preview: the cart, where it goes and the budget it was checked against."""
    payload = json.dumps({
        "v": cart.version, "r": cart.restaurant_id, "i": sorted((i.dish_id, i.quantity) for i in cart.items),
        "to": address_of(user).model_dump(), "budget": user.budget,
    })
    return hashlib.sha256(payload.encode()).hexdigest()


# --------------------------------------------------------------------------- confirmation flow

def preview_order(db: Session, user: User) -> PreviewOut:
    cart = _cart(db, user)
    if not cart.items:
        raise CommerceError("CART_EMPTY", "The cart is empty. Add dishes before previewing an order.")
    r = db.get(Restaurant, cart.restaurant_id)
    _ensure_orderable(db, user, r)
    for item in cart.items:  # re-check: the profile may have changed after items were added
        _guard_dish(user, item.dish)
    view = cart_out(db, user, cart)
    # Item total, like the dataset's prices and budgets; the fees are our own addition and are only shown.
    reasons = []
    if view.total > config.HIGH_VALUE_THRESHOLD:
        reasons.append(f"Item total ₹{view.total} is above ₹{config.HIGH_VALUE_THRESHOLD}.")
    if view.total > user.budget:
        reasons.append(f"Item total ₹{view.total} is above the budget of ₹{user.budget}.")
    now = utcnow()
    # Only the newest preview is valid: expire any older unused ones for this user.
    db.execute(
        update(Confirmation)
        .where(Confirmation.user_id == user.id, Confirmation.used_at.is_(None), Confirmation.expires_at > now)
        .values(expires_at=now)
        .execution_options(synchronize_session="fetch")
    )
    conf = Confirmation(
        id=new_id("cnf", 18), user_id=user.id, restaurant_id=r.id, cart_fingerprint=_fingerprint(cart, user),
        items=[x.model_dump() for x in view.items], total=view.total, eta_minutes=view.eta_minutes or 0,
        address=address_of(user).model_dump(), second_confirmation_reasons=reasons, charges=view.charges.model_dump(),
        created_at=now,
        expires_at=now + timedelta(seconds=config.CONFIRMATION_TTL_SECONDS),
    )
    db.add(conf)
    db.flush()
    if reasons:
        instructions = ("Show this preview to the user. It needs a second confirmation: tell the user the reasons, "
                        "ask them to confirm again, then call place_order with this confirmation_id and "
                        "second_confirmation=true.")
    else:
        instructions = ("Show this preview to the user and wait for an explicit yes, then call place_order with "
                        "this confirmation_id.")
    return PreviewOut(
        confirmation_id=conf.id, expires_at=_iso(conf.expires_at), expires_in_seconds=config.CONFIRMATION_TTL_SECONDS,
        restaurant_id=r.id, restaurant_name=r.name, items=view.items, total=view.total, charges=view.charges,
        eta_minutes=conf.eta_minutes, delivery_address=address_of(user), requires_second_confirmation=bool(reasons),
        second_confirmation_reasons=reasons, instructions=instructions,
    )


def place_order(db: Session, user: User, confirmation_id: str, second_confirmation: bool = False) -> OrderOut:
    cid = (confirmation_id or "").strip()
    if not cid:
        raise CommerceError("CONFIRMATION_REQUIRED", "place_order needs the confirmation_id returned by preview_order.")
    cart = _cart(db, user)
    conf = db.get(Confirmation, cid)
    if conf is None or conf.user_id != user.id:
        raise CommerceError("INVALID_CONFIRMATION", "Unknown confirmation id. Call preview_order first.", 404)
    now = utcnow()
    if conf.used_at is not None:
        raise CommerceError("CONFIRMATION_USED", "This confirmation id was already used.", 409, order_id=conf.order_id)
    if as_utc(conf.expires_at) <= now:
        raise CommerceError("CONFIRMATION_EXPIRED",
                            "This confirmation id has expired or was replaced by a newer preview. Call preview_order again.",
                            410)
    if not cart.items or _fingerprint(cart, user) != conf.cart_fingerprint:
        raise CommerceError("CART_CHANGED", "The cart, delivery address or budget changed after the preview. "
                            "Call preview_order again.", 409)
    r = db.get(Restaurant, conf.restaurant_id)
    _ensure_orderable(db, user, r)
    for item in cart.items:
        _guard_dish(user, item.dish)
    if conf.second_confirmation_reasons and not second_confirmation:
        raise CommerceError(
            "SECOND_CONFIRMATION_REQUIRED",
            "This order needs a second confirmation: " + " ".join(conf.second_confirmation_reasons)
            + " Ask the user to confirm again, then call place_order with second_confirmation=true.",
            reasons=conf.second_confirmation_reasons,
        )
    # Claim the confirmation atomically so two concurrent calls cannot both place an order.
    order_id = new_id("ord", 9)
    claimed = db.execute(
        update(Confirmation).where(Confirmation.id == conf.id, Confirmation.used_at.is_(None))
        .values(used_at=now, order_id=order_id)
        .execution_options(synchronize_session="fetch")
    ).rowcount
    if claimed != 1:
        raise CommerceError("CONFIRMATION_USED", "This confirmation id was already used.", 409)
    dist = distance_km(user, r)
    prep = max(i.dish.prep_minutes for i in cart.items)
    order = Order(
        id=order_id, user_id=user.id, restaurant_id=r.id, confirmation_id=conf.id, items=conf.items,
        total=conf.total, charges=conf.charges, address=conf.address, prep_minutes=prep, travel_minutes=travel_minutes(dist),
        eta_minutes=eta_minutes(prep, dist), status="PLACED", placed_at=now, updated_at=now,
    )
    order.events.append(OrderEvent(status="PLACED", at=now))
    db.add(order)
    _watch(order)
    db.execute(update(GroupCart).where(GroupCart.host_user_id == user.id, GroupCart.active.is_(True)).values(active=False))
    cart.items.clear()
    cart.restaurant_id = None
    _touch(cart)
    db.flush()
    return order_out(order, r)


# --------------------------------------------------------------------------- orders + simulator

# Cancelling is possible until the kitchen starts. The shortest prep time in the dataset is 10 minutes.
PREPARING_AT = 8


def _sim_schedule(order: Order) -> list[tuple[str, float]]:
    """(status, simulated minute) at which each status is reached."""
    return [
        ("PLACED", 0.0),
        ("ACCEPTED", 1.0),
        ("PREPARING", float(PREPARING_AT)),
        ("OUT_FOR_DELIVERY", float(order.prep_minutes)),
        ("DELIVERED", float(order.prep_minutes + order.travel_minutes)),
    ]


def sync_order(order: Order, now: Optional[datetime] = None) -> bool:
    """Advance an order along PLACED → … → DELIVERED from elapsed time. Returns True if it changed."""
    if order.status in ("DELIVERED", "CANCELLED"):
        return False
    now = now or utcnow()
    placed = as_utc(order.placed_at)
    elapsed_min = (now - placed).total_seconds() / max(config.SIM_SECONDS_PER_MINUTE, 0.001)
    have = {e.status for e in order.events}
    changed = False
    for status, at_min in _sim_schedule(order):
        if elapsed_min >= at_min and status not in have:
            order.events.append(OrderEvent(status=status, at=placed + timedelta(seconds=at_min * config.SIM_SECONDS_PER_MINUTE)))
            order.status = status
            changed = True
    if changed:
        order.updated_at = now
    return changed


def _sync(db: Session, order: Order) -> bool:
    """Save the statuses an order has reached. The row is locked and re-read first, because tracking, cancelling and
    the background tick can all write the same order: without that a tick could undo a cancellation."""
    elapsed_min = (utcnow() - as_utc(order.placed_at)).total_seconds() / max(config.SIM_SECONDS_PER_MINUTE, 0.001)
    have = {e.status for e in order.events}
    if order.status in ("DELIVERED", "CANCELLED") or all(s in have for s, at in _sim_schedule(order) if elapsed_min >= at):
        return False
    _lock_order(db, order)
    changed = sync_order(order)
    db.flush()
    return changed


def _lock_order(db: Session, order: Order) -> None:
    db.execute(update(Order).where(Order.id == order.id).values(status=Order.status)
               .execution_options(synchronize_session=False))
    db.refresh(order, ["status", "cancel_reason", "updated_at", "events"])


def order_out(order: Order, r: Optional[Restaurant] = None) -> OrderOut:
    r = r or order.restaurant
    now = utcnow()
    placed = as_utc(order.placed_at)
    elapsed_min = (now - placed).total_seconds() / max(config.SIM_SECONDS_PER_MINUTE, 0.001)
    remaining = 0 if order.status in ("DELIVERED", "CANCELLED") else max(0, math.ceil(order.eta_minutes - elapsed_min))
    return OrderOut(
        order_id=order.id, status=order.status, restaurant_id=order.restaurant_id,
        restaurant_name=r.name if r else order.restaurant_id, items=[CartLine(**i) for i in order.items],
        total=order.total, charges=ChargesOut(**order.charges) if order.charges else None,
        eta_minutes=order.eta_minutes, minutes_remaining=remaining, placed_at=_iso(order.placed_at),
        timeline=[TimelineEntry(status=e.status, at=_iso(e.at)) for e in order.events],
        delivery_address=AddressOut(**order.address), can_cancel=order.status in CANCELLABLE,
        cancel_reason=order.cancel_reason,
    )


def _load_order(db: Session, user: User, order_id: Optional[str]) -> Order:
    q = select(Order).where(Order.user_id == user.id).options(selectinload(Order.events), selectinload(Order.restaurant))
    if order_id is not None:
        order = db.scalar(q.where(Order.id == order_id.strip()))
    else:
        order = db.scalar(q.order_by(Order.placed_at.desc()).limit(1))
    if order is None:
        raise CommerceError("ORDER_NOT_FOUND", "No such order for this user." if order_id is not None else "You have no orders yet.", 404)
    return order


def track_order(db: Session, user: User, order_id: Optional[str] = None) -> OrderOut:
    order = _load_order(db, user, order_id)
    _sync(db, order)
    return order_out(order)


def list_orders(db: Session, user: User, limit: int = 20) -> list[OrderOut]:
    orders = db.scalars(
        select(Order).where(Order.user_id == user.id).options(selectinload(Order.events), selectinload(Order.restaurant))
        .order_by(Order.placed_at.desc()).limit(limit)
    ).all()
    for o in sorted(orders, key=lambda o: o.id):  # one lock order everywhere, so two requests cannot deadlock
        _sync(db, o)
    return [order_out(o) for o in orders]


def cancel_order(db: Session, user: User, order_id: Optional[str] = None, reason: str = "") -> OrderOut:
    order = _load_order(db, user, order_id)
    _lock_order(db, order)
    sync_order(order)
    if order.status not in CANCELLABLE:
        raise CommerceError("CANCEL_NOT_ALLOWED",
                            f"Order {order.id} is {order.status} and can no longer be cancelled "
                            "(only PLACED or ACCEPTED orders can).", 409, order_status=order.status)
    now = utcnow()
    order.status = "CANCELLED"
    order.cancel_reason = reason[:255]
    order.updated_at = now
    order.events.append(OrderEvent(status="CANCELLED", at=now))
    db.flush()
    return order_out(order)


# Monotonic time until which some order can still change. The background task queries the database only before it,
# so an idle deployment lets a serverless Postgres (Neon) go to sleep.
_watch_until = 0.0


def _watch(order: Order) -> None:
    global _watch_until
    left = _sim_schedule(order)[-1][1] * config.SIM_SECONDS_PER_MINUTE - (utcnow() - as_utc(order.placed_at)).total_seconds()
    _watch_until = max(_watch_until, clock.monotonic() + max(0.0, left) + 10)


def orders_in_progress() -> bool:
    return clock.monotonic() < _watch_until


def sync_active_orders(db: Session) -> list[str]:
    """Background tick: persist status changes for every active order. Returns ids that changed."""
    active = db.scalars(
        select(Order).where(Order.status.notin_(["DELIVERED", "CANCELLED"])).options(selectinload(Order.events))
        .order_by(Order.id)
    ).all()
    changed = [o.id for o in active if _sync(db, o)]
    for o in active:
        if o.status not in ("DELIVERED", "CANCELLED"):
            _watch(o)
    return changed


# --------------------------------------------------------------------------- preference memory

def usual_order(db: Session, user: User) -> Optional[dict]:
    """The user's most frequent restaurant and dishes from delivered or in-flight orders."""
    orders = db.scalars(
        select(Order).where(Order.user_id == user.id, Order.status != "CANCELLED").order_by(Order.placed_at.desc()).limit(50)
    ).all()
    if not orders:
        return None
    by_rest: dict[str, int] = {}
    for o in orders:
        by_rest[o.restaurant_id] = by_rest.get(o.restaurant_id, 0) + 1
    rid = max(by_rest, key=lambda k: (by_rest[k], k))
    dish_counts: dict[str, dict] = {}
    for o in orders:
        if o.restaurant_id != rid:
            continue
        for it in o.items:
            entry = dish_counts.setdefault(it["dish_id"], {"dish_id": it["dish_id"], "name": it["name"], "times": 0, "quantity": it["quantity"]})
            entry["times"] += 1
    r = db.get(Restaurant, rid)
    top = sorted(dish_counts.values(), key=lambda e: -e["times"])[:3]
    return {"restaurant_id": rid, "restaurant_name": r.name if r else rid, "orders": by_rest[rid], "dishes": top}


def default_location(city: str) -> tuple[float, float]:
    return CITY_CENTERS[city]
