"""Reads a chat message with the LLM and returns it as a Parsed, the same form the rule parser fills.

The LLM only says what the user means. It has no Twiggy tools here, and its answer is checked before Genie acts on it:
- a plain "yes" is never sent to it, so it cannot confirm an order;
- allergies and diets the rule parser found are always kept, the LLM can only add to them;
- cancelling an order needs a word for it in the message, and after "don't remove it" nothing is removed;
- "what if I make it two?" and "how do I cancel?" change nothing, even if the LLM reads them as a request;
- a dish has to be in the message, the cart or what Genie just showed, so an invented one is not used.
When the LLM is slow, down or answers nonsense, read() raises LlmError and Genie uses the rule parser's reading.
"""
from __future__ import annotations

import json
import re
from typing import Optional

from ..guardrails import normalize_allergens
from ..text import stem, words
from .llm import LlmError, LlmReply, parse_args, stream_chat
from .parser import _DONT_CANCEL, _NUMBERS, Edit, Item, Parsed, catalog, parse
from .turn import stricter

_TEXT = {"type": "string"}
_NUMBER = {"type": "integer"}
_FLAG = {"type": "boolean"}


def _one_of(*values: str) -> dict:
    return {"type": "string", "enum": list(values)}


def _list_of(item: dict) -> dict:
    return {"type": "array", "items": item}


def _object(**fields: dict) -> dict:
    return {"type": "object", "properties": fields}


INTENTS = ("order", "add", "change", "pick", "accept", "decline", "ask", "browse", "cancel_order", "track_order", "show_cart",
           "clear_cart", "usual", "repeat_last_order", "change_address", "limits_only", "other")
TOPICS = ("price", "time", "spice", "ingredients", "rating", "address")
_TOPIC = {"price": "price", "time": "eta", "spice": "spice", "ingredients": "contents", "rating": "rating", "address": "address"}

FORM = {"type": "function", "function": {
    "name": "understood",
    "description": "What the user's latest message means. Leave out every field the user said nothing about.",
    "parameters": {**_object(
        intent=_one_of(*INTENTS),
        dishes=_list_of(_object(dish=_TEXT, quantity=_NUMBER)),
        quantity=_NUMBER,
        quantity_changes=_list_of(_object(dish=_TEXT, set_to=_NUMBER, change_by=_NUMBER)),
        remove=_list_of(_TEXT),
        swap_out=_TEXT,
        swap_style=_one_of("less_spicy", "more_spicy", "cheaper", "different"),
        option=_NUMBER,
        cuisine=_one_of("South Indian", "North Indian", "Chinese", "Biryani", "Street Food", "Healthy", "Seafood", "Desserts"),
        kind=_one_of("dessert", "breakfast", "light", "snack", "lunch", "dinner", "meal"),
        restaurant=_TEXT,
        not_restaurant=_TEXT,
        other_restaurant=_FLAG,
        max_total=_NUMBER,
        max_per_dish=_NUMBER,
        max_minutes=_NUMBER,
        min_rating={"type": "number"},
        spice=_one_of("hot", "mild"),
        cheapest=_FLAG,
        fastest=_FLAG,
        dish_diet=_one_of("veg", "jain", "eggetarian"),
        my_diet=_one_of("veg", "jain", "eggetarian", "vegan"),
        allergies=_list_of(_TEXT),
        allergy_food_unknown=_FLAG,
        avoid=_list_of(_TEXT),
        topics=_list_of(_one_of(*TOPICS)),
        asked_ingredients=_list_of(_TEXT),
        what_if_quantity=_NUMBER,
        which_order=_TEXT,
    ), "required": ["intent"]},
}}

PROMPT = """You read messages sent to Genie, a food ordering assistant in India. Messages are in English, Hindi or Hinglish, often
misspelled or from speech recognition. Report what the LATEST message means by calling `understood` once. Do not answer the user.

Intents:
- order: wants food (a dish, cuisine, kind of food, budget, or just "something nice"). add: wants something on top of the cart.
- change: change the cart: quantity_changes, remove, or a swap (swap_out = dish that goes; the new one goes in dishes, cuisine,
  kind, dish_diet or swap_style). "make it two" = set_to 2. "one more" = change_by 1. "one less" = change_by -1.
  "remove one idli" = change_by -1; "remove the idli" = remove. Leave dish out when the user says "it"; use "all" for every dish.
- pick: chooses from the list Genie showed. option counts from 1, -1 is the last. "the cheapest one" = pick with cheapest.
- accept: agrees to what Genie offered, or to the order ("sounds great, go for it"). decline: no, wait, not now, let me think.
- ask: asks a question, wonders "what if" or "should I", or puts a condition on a yes ("ok if it's under 200"). It never changes
  the cart: "what if I make it three?" = ask with what_if_quantity 3. topics = what it is about, max_total or max_minutes = the limit asked about, asked_ingredients = foods asked about,
  dishes = the dish it is about, if named.
- browse: wants to see what there is (dishes, restaurants, a menu) before choosing.
- cancel_order: wants an order cancelled now. which_order = all, first, second, last, or the dish in it. Asking about cancelling
  is ask. "cancel the dosa" about one dish in the cart is change with remove.
- limits_only: only states a diet, an allergy or something to avoid. usual: "my usual". other: none of these.

Rules:
- "don't remove it", "don't add anything" = other, with no changes.
- allergies = foods that make someone ill ("allergic to", "makes me sick", "se allergy hai"). avoid = foods not wanted ("no paneer").
  If an allergy is mentioned but not the food, set allergy_food_unknown and leave allergies out. Never guess a food.
- my_diet = the user's own diet for good ("I'm vegetarian"). dish_diet = only for this request ("a veg biryani", "for my Jain friend").
- quantity = portions wanted: "for two" = 2, "2 adults and 3 kids" = 5. Times such as "8 pm" and prices are never quantities.
- Write dish names as the user said them, in English spelling. Do not add dishes the user did not ask for.
- If the message answers Genie's last question, report the whole request: the earlier message and the answer together."""

# With only these words, dishes and numbers a message has one meaning, and the rule parser reads it exactly and at once.
_PLAIN = set("a an and the please pls i want get me order some make it more less for of my with also add to aur ek do remove delete "
             "extra another both all each plate plates portion portions under below rs rupees veg spicy".split()
             ) | {word for number in _NUMBERS for word in number.split()}
_NO = re.compile(r"(?:no|nope|nah|nahi|nahin|no thanks|not now|wait|stop|never ?mind|cancel)[\s.!]*")
_CANCEL_WORD = re.compile(r"\bcancel|\bdon'?t (?:send|deliver)|\bcall (?:it )?off|\bmat bhej|\brok (?:do|lo)|\bradd\b")


def worth_reading(p: Parsed) -> bool:
    """False for messages with one possible meaning: a yes, a greeting, or only dishes and numbers ("2 masala dosa")."""
    text = p.text.lower()
    if p.affirm or p.greeting or p.thanks or p.wants_help or _NO.fullmatch(text.strip()):
        return False
    known = catalog().by_stem
    return any(w not in _PLAIN and stem(w) not in known for w in re.findall(r"[a-z']+", text))


async def read(rules: Parsed, context: dict, history: list[dict], seconds: float) -> tuple[Parsed, LlmReply]:
    """`rules` is the rule parser's reading of the same message; `context` is what is on the user's screen."""
    async def ignore(_delta: str) -> None:
        pass

    messages = [{"role": "system", "content": PROMPT + "\n\nOn screen now:\n" + json.dumps(context, ensure_ascii=False)},
                *history[-4:], {"role": "user", "content": rules.text}]
    reply = await stream_chat(messages, [FORM], ignore, seconds=seconds, tool_choice="required")
    form = parse_args(reply.tool_calls[0]["arguments"]) if reply.tool_calls else None
    if not form or form.get("intent") not in INTENTS:
        raise LlmError("the model did not say what the message means")
    seen = words(" ".join([rules.text, json.dumps(context, ensure_ascii=False)]))
    try:
        return to_parsed(form, rules, seen), reply
    except (TypeError, ValueError, AttributeError) as exc:  # a field of the wrong type
        raise LlmError(f"unusable reading: {exc}") from exc


def to_parsed(form: dict, rules: Parsed, seen: set[str]) -> Parsed:
    """The checked reading. `seen` holds the words of the message and of what is on screen."""
    intent = form["intent"]
    p = Parsed(text=rules.text, by_llm=True, city=rules.city, custom=rules.custom, scheduled=rules.scheduled,
               limit_is_total=rules.limit_is_total)
    asking = intent in ("ask", "browse")
    if (rules.hypothetical or rules.asks_cancel) and not asking:
        raise LlmError(f"read as {intent}, but it is a question")
    _read_limits(p, form, rules, asking)
    _read_food(p, form, seen, about_only=intent == "ask")
    p.quantity = p.quantity or _positive(form.get("quantity"))
    p.max_total, p.max_each = _positive(form.get("max_total")), _positive(form.get("max_per_dish"))
    p.max_eta = _positive(form.get("max_minutes"))
    p.min_rating = float(form["min_rating"]) if form.get("min_rating") else None
    p.spice, p.cheap, p.fast = form.get("spice"), bool(form.get("cheapest")), bool(form.get("fastest"))
    p.elsewhere = bool(form.get("other_restaurant"))

    if intent in ("order", "add"):
        p.order_words = True
        p.add_more = intent == "add" and p.names_food
    elif intent == "change":
        _read_changes(p, form, rules, seen)
    elif intent == "pick":
        p.option = form.get("option") if form.get("option") in (-1, 1, 2, 3, 4, 5, 6) else None
        p.accepts = not p.option
        p.question = rules.question  # "which one is the cheapest?"
    elif intent == "accept":
        p.accepts = True
        p.qty_edit = Edit("set", p.quantity, None) if p.quantity else None
    elif intent == "ask":
        p.question = True
        p.asks = [_TOPIC[t] for t in form.get("topics") or [] if t in _TOPIC]
        p.asked_allergens = _labelled(form.get("asked_ingredients") or [])
        p.what_if = Edit("set", _positive(form.get("what_if_quantity")), None) if _positive(form.get("what_if_quantity")) else None
        if (p.asked_allergens or p.what_if) and not p.asks:
            p.asks = ["contents"] if p.asked_allergens else ["price"]
        p.open_question = not p.asks
    elif intent == "browse":
        p.browse, p.wants_menu = True, not p.names_food
    elif intent == "cancel_order" and _CANCEL_WORD.search(rules.text.lower()) and not (
            rules.keep or _DONT_CANCEL.search(rules.text.lower())):
        p.wants_cancel, p.cancel_which = True, _which_order(form.get("which_order"), rules)
    p.deny = intent in ("decline", "cancel_order") and not p.wants_cancel
    p.wants_track, p.wants_cart, p.wants_clear = intent == "track_order", intent == "show_cart", intent == "clear_cart"
    p.wants_usual, p.wants_last_order = intent == "usual", intent == "repeat_last_order"
    p.wants_address_change = intent == "change_address"
    p.keep = rules.keep and not (p.is_edit or p.has_request or p.states_limits or asking)
    return p


def _labelled(foods: list) -> list[str]:
    """The allergen labels these foods fall under; foods the menus have no label for are left out."""
    out = []
    for food in foods:
        try:
            out += normalize_allergens([food])
        except ValueError:
            continue
    return list(dict.fromkeys(out))


def _positive(n) -> Optional[int]:
    return int(n) if n and int(n) > 0 else None


def _read_limits(p: Parsed, form: dict, rules: Parsed, asking: bool) -> None:
    """Allergies and diet: everything either reader found. A question about a food ("is there milk in it?") is no allergy."""
    said = [str(f) for f in form.get("allergies") or [] if f] if not asking else []
    found = parse("allergic to " + " and ".join(said)) if said else Parsed(text="")
    avoid = [str(f).lower() for f in form.get("avoid") or [] if f] if not asking else []
    mine = parse(f"i am {form['my_diet']}") if form.get("my_diet") and not asking else Parsed(text="")
    p.allergens = sorted({*rules.allergens, *found.allergens, *mine.allergens, *_labelled(avoid)})
    p.avoid_always = list(dict.fromkeys([*rules.avoid_always, *found.avoid_always]))
    p.unchecked_allergy = rules.unchecked_allergy or found.unchecked_allergy
    by_stem = catalog().by_stem
    p.avoid = [w for f in avoid for w in [" ".join(by_stem[stem(x)] for x in f.split() if stem(x) in by_stem)]
               if w and w not in p.avoid_always]
    p.diet = stricter(rules.diet, mine.diet) if rules.diet or mine.diet else None
    p.request_diet = form.get("dish_diet") or ("jain" if rules.no_onion_garlic else None)
    known = p.allergens or p.avoid_always or p.unchecked_allergy
    p.allergy_unclear = not known and bool(form.get("allergy_food_unknown") or (rules.allergy_unclear and not (asking and rules.question)))


def _read_food(p: Parsed, form: dict, seen: set[str], about_only: bool) -> None:
    menu, items = catalog(), []
    for d in form.get("dishes") or []:
        name = str(d.get("dish") or "").lower()
        q = parse(name)
        dish = q.dish_query or (q.items[0].dish if q.items else None)
        if dish:
            if not words(dish) <= seen:
                raise LlmError(f"the reading names a dish nobody mentioned: {dish}")
            if q.request_diet == "veg" and any(words(f"veg {dish}") <= known for known in menu.dishes):
                dish = f"veg {dish}"
            items.append(Item(_positive(d.get("quantity")) or q.quantity, dish))
        elif q.cuisine or q.category:
            p.cuisine, p.category = p.cuisine or q.cuisine, p.category or q.category
            p.quantity = p.quantity or _positive(d.get("quantity"))
        elif not about_only and (q.off_menu or words(name) <= seen) and not re.search(r"\b(?:food|something|anything|meal|dish)\b", name):
            p.off_menu += q.off_menu or [name]
        if q.spice and not p.spice:
            p.spice = q.spice
    if len(items) == 1:
        p.quantity, p.dish_query = items[0].quantity, items[0].dish
        if p.dish_query.startswith("veg "):  # one dish: any vegetarian version of it will do
            p.dish_query, p.request_diet = p.dish_query[4:], p.request_diet or "veg"
    elif items:
        p.items = items
    p.cuisine = form.get("cuisine") or p.cuisine
    p.category = form.get("kind") or p.category
    if form.get("restaurant") and words(str(form["restaurant"])) <= seen:
        p.restaurant_query = str(form["restaurant"]).lower()
    if form.get("not_restaurant"):
        p.avoid_restaurant = str(form["not_restaurant"]).lower()


def _dish(name: Optional[str], seen: set[str]) -> Optional[str]:
    """The menu words in a dish the message or the cart mentions, "*" for all, None for "it"."""
    if str(name or "").lower().strip() in ("all", "everything", "both"):
        return "*"
    by_stem = catalog().by_stem
    found = [by_stem[stem(w)] for w in re.findall(r"[a-z]+", str(name or "").lower()) if stem(w) in by_stem]
    if found and not words(" ".join(found)) <= seen:
        raise LlmError(f"the reading names a dish nobody mentioned: {name}")
    return " ".join(dict.fromkeys(found)) or None


def _read_changes(p: Parsed, form: dict, rules: Parsed, seen: set[str]) -> None:
    edits = []
    for c in form.get("quantity_changes") or []:
        target = _dish(c.get("dish"), seen)
        if c.get("set_to") is not None:
            edits.append(Edit("set", max(0, int(c["set_to"])), target))
        elif c.get("change_by"):
            edits.append(Edit("add", int(c["change_by"]), target))
    removed = [_dish(r, seen) or "it" for r in form.get("remove") or []]
    if rules.keep and not rules.is_edit:  # "don't remove it": whatever the LLM made of it, nothing goes
        edits, removed = [e for e in edits if e.op == "add" and e.n > 0], []
    if "*" in removed:
        p.wants_clear, removed = True, []
    p.remove_targets = removed
    p.qty_edit, p.qty_edits = edits[0] if edits else None, edits if len(edits) > 1 else []
    style = form.get("swap_style")
    p.less_spicy, p.more_spicy, p.cheaper = style == "less_spicy", style == "more_spicy", style == "cheaper"
    p.spice = {"less_spicy": "mild", "more_spicy": "hot"}.get(style, p.spice)
    target = _dish(form.get("swap_out"), seen)
    p.swap = bool(form.get("swap_out") or style == "different") and not (rules.keep and not rules.is_edit)
    p.swap_target = target if target != "*" else None
    p.add_more = p.names_food and not p.swap and not (p.less_spicy or p.more_spicy or p.cheaper)


def _which_order(said: Optional[str], rules: Parsed) -> Optional[str]:
    """Which placed order to cancel. More than one only when the rule parser reads it that way too."""
    said = str(said or "").lower()
    if said == "all" or rules.cancel_which in ("all", "part") or (rules.cancel_which or "").isdigit():
        return rules.cancel_which
    if said in ("first", "second", "third", "last"):
        return said
    by_stem = catalog().by_stem
    dish = " ".join(by_stem[stem(w)] for w in re.findall(r"[a-z]+", said) if stem(w) in by_stem)
    return dish if dish and words(dish) <= words(rules.text) else None
