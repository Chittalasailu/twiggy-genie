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

import difflib
import json
import re
from typing import Any, Optional

from ..guardrails import normalize_allergens
from ..text import stem, words
from .foods import ALLERGY_DISMISSED
from .llm import LlmError, LlmReply, parse_args, stream_chat
from .parser import _DONT_CANCEL, _NUMBERS, Edit, Item, Parsed, _names_nothing, _target, catalog, parse
from .rules import CATEGORY_QUERY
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
        lift_limits=_list_of(_one_of("budget", "time", "spice", "food")),
    ), "required": ["intent"]},
}}

PROMPT = """You read messages sent to Genie, a food ordering assistant in India. Messages are in English, Hindi or Hinglish, often
misspelled or from speech recognition. Report what the LATEST message means by calling `understood` once. Do not answer the user.

Intents:
- order: wants food (a dish, cuisine, kind of food, budget, "jain food, gluten free"). "something nice" = order and no other field. add: wants something on top of the cart.
- change: change the cart: quantity_changes, remove, or a swap (swap_out = dish that goes; the new one goes in dishes, cuisine,
  kind, dish_diet or swap_style). "make it two" = set_to 2. "one more" = change_by 1. "one less" = change_by -1.
  "remove one idli" = change_by -1; "remove the idli" = remove. Leave dish out when the user says "it"; use "all" for every dish.
- pick: chooses from the list Genie showed. "the cheapest one" = pick with cheapest. option is the number in that list, from 1,
  -1 for the last; also set it when the user asks about "the second one".
- accept: agrees to what Genie offered, or to the order ("sounds great, go for it"). decline: no, wait, not now, let me think.
- ask: asks a question, wonders "what if" or "should I", or puts a condition on a yes ("ok if it's under 200"). It never changes
  the cart: "what if I make it three?" = ask with what_if_quantity 3. topics = what it is about, max_total or max_minutes = the limit asked about, asked_ingredients = foods asked about,
  dishes = the dish it is about, if named.
- browse: wants to see what there is (dishes, restaurants, a menu) before choosing.
- cancel_order: wants an order cancelled now. which_order = all, first, second, last, or the dish in it. Asking about cancelling
  is ask. "cancel the dosa" about one dish in the cart is change with remove.
- limits_only: only states a diet, an allergy or something to avoid, and asks for no food. usual: "my usual". other: none of these.

Rules:
- "don't remove it", "don't add anything" = other, with no changes.
- lift_limits = earlier limits the user takes back ("forget the budget", "actually spicy is fine").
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
_ASKING = re.compile(r"\?|\b(?:what|which|how|is|are|does|do|can|could|will|would|should|if|when|where|why|who|show|list|see|menus?|options?|"
                     r"any|have|price|cost|rate|spice level|compare|cheaper|places?|restaurants?|near(?:by)?|details?|about|not sure|batao|suggest|tell|recommend|choices?|browse|wonder\w*|kya|kitn\w+|kaisa|dikha\w*)\b")
_ABOUT_ME = re.compile(r"\b(?:i|i'm|im|my|we|never|ever|always)\b")
_CANCEL_WORD = re.compile(r"\bcan[cs](?:el|le)|\bscrap\b|\bdon'?t (?:send|deliver)|\bcall (?:\w+ ){0,3}off\b|\bmat bhej|\brok (?:do|lo)|\bradd\b")


def worth_reading(p: Parsed) -> bool:
    """False for messages with one possible meaning: a yes, a greeting, or only dishes and numbers ("2 masala dosa")."""
    text = p.text.lower()
    if p.affirm or p.greeting or p.thanks or p.wants_help or (p.wants_history and not p.names_food) or _NO.fullmatch(text.strip()):
        return False
    if any(c.isalpha() and not c.isascii() for c in text):  # "मसाला डोसा": the rules read only English letters
        return True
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
    shown = " ".join([json.dumps(context, ensure_ascii=False), *(m["content"] for m in history[-4:])])
    # A message in another script ("मसाला डोसा") can't be compared with the English menus.
    seen = None if re.search(r"[\u0900-\u0dff]", rules.text) else words(f"{rules.text} {shown}")
    try:
        return to_parsed(form, rules, seen), reply
    except (TypeError, ValueError, AttributeError, OverflowError) as exc:  # a field of the wrong type
        raise LlmError(f"unusable reading: {exc}") from exc


def to_parsed(form: dict, rules: Parsed, seen: Optional[set[str]]) -> Parsed:
    """The checked reading. `seen` holds the words of the message and of what is on screen, None if they can't be compared."""
    intent = form["intent"]
    plain_request = rules.has_request and not (rules.asks or rules.browse or rules.is_edit or _ASKING.search(rules.text.lower()))
    if (intent == "limits_only" and rules.order_words and rules.has_request and not _ABOUT_ME.search(rules.text.lower())) or (intent in ("ask", "browse") and plain_request):
        intent = "order"  # "jain food, gluten free" and "a dessert under 150" ask for food, not for information
    names_food = form.get("dishes") or form.get("cuisine")
    if rules.limits_only and intent in ("order", "add", "change", "other") and not names_food:
        intent = "limits_only"  # "I don't like spicy food" asks for nothing
    if intent in ("accept", "add") and (form.get("remove") or form.get("quantity_changes")):
        intent = "change"
    asking = intent in ("ask", "browse")
    if (rules.hypothetical or rules.asks_cancel) and not asking:
        raise LlmError(f"read as {intent}, but it is a question")
    p = Parsed(text=rules.text, by_llm=True, form=form, city=rules.city, custom=rules.custom, scheduled=rules.scheduled,
               limit_is_total=rules.limit_is_total, wants_order_change=rules.wants_order_change)
    _read_limits(p, form, rules, asking)
    if intent != "limits_only":
        _read_food(p, form, rules, seen)
    if intent in ("order", "other") and rules.order_words and rules.names_food and not (rules.keep or p.names_food or p.off_menu):
        raise LlmError("the reading leaves out the food")
    p.quantity = p.quantity or _positive(form.get("quantity"))
    p.max_total, p.max_each = _positive(form.get("max_total")), _positive(form.get("max_per_dish"))
    p.max_eta = _positive(form.get("max_minutes"))
    p.min_rating = float(form["min_rating"]) if form.get("min_rating") else None
    p.spice = p.spice or (form["spice"] if form.get("spice") in ("hot", "mild") else None)
    p.cheap, p.fast, p.elsewhere = bool(form.get("cheapest")), bool(form.get("fastest")), bool(form.get("other_restaurant"))
    p.lifts = [t for t in _list(form.get("lift_limits")) if t in ("budget", "time", "spice", "food")]
    if intent in ("pick", "ask", "add", "order"):
        option = _number(form.get("option"))
        p.option = option if option in (-1, 1, 2, 3, 4, 5, 6) else None

    if intent in ("order", "add"):
        p.order_words = True
        p.add_more = intent == "add" and (p.names_food or not p.off_menu)
        if p.add_more and not (p.names_food or p.option) and rules.qty_edit and rules.qty_edit.op == "add":
            p.qty_edit, p.quantity, p.add_more = rules.qty_edit, None, False  # "one more for my friend": more of the same
    elif intent == "change":
        _read_changes(p, form, rules, seen)
    elif intent == "pick":
        p.picks, p.accepts = True, not p.option
        p.question = rules.question  # "which one is the cheapest?"
    elif intent == "accept":
        p.accepts = True
        p.qty_edit = Edit("set", p.quantity, None) if p.quantity else None
        if not p.names_food:
            _check_limits_only(p)
    elif intent == "ask":
        _read_question(p, form, rules)
    elif intent == "browse":
        p.browse, p.wants_menu = True, not (p.names_food or p.elsewhere)
    elif intent == "limits_only":
        p.limits_only = True
    elif intent == "cancel_order" and not (rules.keep or _DONT_CANCEL.search(rules.text.lower())):
        if _CANCEL_WORD.search(rules.text.lower()):
            p.wants_cancel, p.cancel_which = True, _which_order(form.get("which_order"), rules)
        else:
            p.asks_cancel = True  # not sure enough to cancel: Genie names the order and says how
    p.whole_cart = intent in ("change", "limits_only") and not (p.is_edit or p.names_food)
    p.deny = intent == "decline"
    if (rules.swap and not (rules.names_food or p.names_food or p.option) and (intent == "add" or not p.is_edit)
            and intent in ("order", "add", "change", "accept", "decline", "limits_only", "other")):
        # "swap it for something less spicy", read as a no and a new wish: the words say what to do with the cart.
        p.swap, p.less_spicy, p.more_spicy, p.cheaper = True, rules.less_spicy, rules.more_spicy, rules.cheaper
        p.deny = p.accepts = p.add_more = p.limits_only = p.whole_cart = False
    p.wants_track, p.wants_cart, p.wants_clear = intent == "track_order", intent == "show_cart", p.wants_clear or intent == "clear_cart"
    p.wants_usual, p.wants_last_order = intent == "usual", intent == "repeat_last_order"
    p.wants_address_change = intent == "change_address"
    p.keep = rules.keep and not (p.is_edit or p.has_request or p.states_limits or asking)
    return p


# ---- values as the LLM sends them: one value instead of a list, nulls, numbers as text

def _list(value: Any) -> list:
    return [v for v in (value if isinstance(value, list) else [value]) if v not in (None, "")]


def _number(n: Any) -> Optional[int]:
    return None if n is None or n == "" else max(-10**6, min(int(float(n)), 10**6))


def _positive(n: Any) -> Optional[int]:
    n = _number(n)
    return n if n and n > 0 else None


# Hindi words for what the menus have in English
_HINDI = {"murgh": "chicken", "murg": "chicken", "murga": "chicken", "ande": "egg", "machli": "fish", "machhli": "fish", "anda": "egg", "gosht": "mutton", "chawal": "rice"}


def _mentioned(name: str, seen: Optional[set[str]]) -> bool:
    """Every word is in the message or on screen, allowing for spelling ("kadhai paneer" is Kadai Paneer)."""
    if seen is None:
        return True
    known = seen | {stem(english) for hindi, english in _HINDI.items() if stem(hindi) in seen}
    if "".join(re.findall(r"[a-z]+", name.lower())) in seen:  # "gulabjamun"
        return True
    return all(w in known or difflib.get_close_matches(w, known, 1, 0.75) for w in words(name))


def _labelled(foods: list) -> list[str]:
    """The allergen labels these foods fall under; foods the menus have no label for are left out."""
    out = []
    for food in foods:
        try:
            out += normalize_allergens([food])
        except ValueError:
            continue
    return list(dict.fromkeys(out))


def _read_limits(p: Parsed, form: dict, rules: Parsed, asking: bool) -> None:
    """Allergies and diet: everything either reader found. The LLM only names the foods; what they mean is looked up by
    the same code that reads "allergic to ..." and "no ..."."""
    asked = _labelled(_list(form.get("asked_ingredients")))  # "is there milk in it?" is no allergy
    allergies = [f for f in _list(form.get("allergies")) if not (_labelled([f]) and set(_labelled([f])) <= set(asked))]
    avoid = [str(f).lower() for f in _list(form.get("avoid"))]
    foods = [parse(f"allergic to {f}") for f in allergies]
    unwanted = [parse("no " + " or ".join(avoid))] if avoid else []
    mine = [parse(f"i am {form['my_diet']}")] if form.get("my_diet") else []
    dish = [parse(f"{form['dish_diet']} food")] if form.get("dish_diet") else []

    p.allergens = sorted({a for q in [rules, *foods, *unwanted, *mine, *dish] for a in q.allergens})
    p.avoid_always = list(dict.fromkeys(f for q in [rules, *foods] for f in q.avoid_always))
    p.unchecked_allergy = " or ".join(dict.fromkeys(q.unchecked_allergy for q in [rules, *foods] if q.unchecked_allergy)) or None
    p.avoid = [f for q in unwanted for f in q.avoid if f not in p.avoid_always]
    diets = [q.diet for q in [rules, *mine] if q.diet]
    p.diet = stricter(*diets) if diets else None
    diets = [d for q in [*unwanted, *dish] for d in (q.diet, q.request_diet) if d] + (["jain"] if rules.no_onion_garlic else [])
    p.request_diet = stricter(*diets) if diets else None
    known = p.allergens or p.avoid_always or p.unchecked_allergy
    guessed = rules.allergy_unclear and rules.text.isascii() and not any(words(str(f)) & words(rules.text) for f in allergies)  # "I'm allergic btw": ask
    unclear = form.get("allergy_food_unknown") or (rules.allergy_unclear and not (asking and rules.question))
    p.allergy_unclear = bool(unclear and (guessed or not known) and not ALLERGY_DISMISSED.search(rules.text.lower()))


def _read_food(p: Parsed, form: dict, rules: Parsed, seen: Optional[set[str]]) -> None:
    items = []
    dishes = [d if isinstance(d, dict) else {"dish": d} for d in _list(form.get("dishes"))]
    dishes = [d for d in dishes if str(d.get("dish") or "").strip()]
    for d in dishes:
        name = str(d["dish"]).lower().strip()
        stated = re.match(r"(\d+)\s+(?=[a-z])", name)
        quantity = _positive(d.get("quantity")) or (int(stated.group(1)) if stated else None)
        name = name[stated.end():] if stated else name
        q = parse(name)
        named = [i.dish for i in q.items] or ([q.dish_query] if q.dish_query else [])
        for dish in named:
            if not _mentioned(dish, seen):
                raise LlmError(f"the reading names a dish nobody mentioned: {dish}")
            items.append(Item(quantity, f"veg {dish}" if q.request_diet == "veg" and not dish.startswith("veg ") else dish))
        if q.diet and not p.request_diet:
            p.request_diet = q.diet  # "a jain thali"
        if not named and q.category and len(dishes) > 1:
            items.append(Item(quantity, CATEGORY_QUERY[q.category]))
        elif not named and (q.cuisine or q.category):
            p.cuisine, p.category, p.quantity = p.cuisine or q.cuisine, p.category or q.category, p.quantity or quantity
        elif not named and not re.search(r"\b(?:food|something|anything|meal|dish|it|one|this|that)\b", name):
            if not (q.off_menu or _mentioned(name, seen)):
                raise LlmError(f"the reading names a dish nobody mentioned: {name}")
            p.off_menu += q.off_menu or [name]
        p.spice = p.spice or q.spice
    if len(items) == 1:
        p.quantity, p.dish_query = items[0]
        if p.dish_query.startswith("veg "):  # one dish: any vegetarian version of it will do
            p.dish_query, p.request_diet = p.dish_query[4:], p.request_diet or "veg"
        elif rules.dish_query == p.dish_query and not words(p.dish_query) & {"chicken", "mutton", "fish", "egg", "prawn"}:
            p.request_diet = p.request_diet or rules.request_diet
    elif items:
        p.items = items
    else:  # a named dish says enough
        cuisines = FORM["function"]["parameters"]["properties"]["cuisine"]["enum"]
        p.cuisine = form["cuisine"] if form.get("cuisine") in cuisines else p.cuisine
        p.category = form["kind"] if form.get("kind") in CATEGORY_QUERY else p.category
        if p.category == "meal" and not rules.category:  # any food is a meal: "something nice" still needs the question
            p.category = None
    if form.get("restaurant") and _mentioned(str(form["restaurant"]), seen):
        p.restaurant_query = str(form["restaurant"]).lower()
    if form.get("not_restaurant"):
        p.avoid_restaurant = str(form["not_restaurant"]).lower()


def _read_question(p: Parsed, form: dict, rules: Parsed) -> None:
    p.question, p.asks_cancel = True, rules.asks_cancel
    p.asks = [_TOPIC[t] for t in _list(form.get("topics")) if t in _TOPIC] or list(rules.asks)
    p.asked_allergens = _labelled(_list(form.get("asked_ingredients"))) or list(rules.asked_allergens)
    if not p.names_food and rules.asks:  # the form left out which dishes the question is about
        p.dish_query, p.items = rules.dish_query, list(rules.items)
    n = _positive(form.get("what_if_quantity"))
    p.what_if = Edit("set", n, None) if n else None
    if p.asked_allergens and "contents" not in p.asks:
        p.asks.append("contents")
    if (p.what_if or p.max_total or p.max_each) and "price" not in p.asks:
        p.asks.append("price")
    if p.max_eta and "eta" not in p.asks:
        p.asks.append("eta")
    p.open_question = not (p.asks or p.asks_cancel or p.off_menu or p.restaurant_query)


def _dish(name: Any, seen: Optional[set[str]]) -> Optional[str]:
    """The dish of a cart change in menu words, "*" for all, None for "it". One the menus don't have stays as said, so
    Genie answers that it isn't in the cart."""
    said = str(name or "").lower().strip()
    if said in ("all", "everything", "both", "the lot"):
        return "*"
    if _names_nothing(said):
        return None
    target = _target(said, catalog()) or re.sub(r"^(?:the|my)\s+", "", said)
    if not _mentioned(target, seen):
        raise LlmError(f"the reading names a dish nobody mentioned: {name}")
    return target


def _read_changes(p: Parsed, form: dict, rules: Parsed, seen: Optional[set[str]]) -> None:
    edits = []
    for c in _list(form.get("quantity_changes")):
        target, to, by = _dish(c.get("dish"), seen), _number(c.get("set_to")), _number(c.get("change_by"))
        if to is not None:
            edits.append(Edit("set", max(0, to), target))
        elif by:
            edits.append(Edit("add", by, target))
    removed = [_dish(r, seen) or "it" for r in _list(form.get("remove"))]
    goes = _dish(form.get("swap_out"), seen) if form.get("swap_out") else None
    keep = rules.keep and not rules.is_edit
    if keep:  # "don't remove it": whatever the LLM made of it, nothing goes
        edits, removed = [e for e in edits if e.op == "add" and e.n > 0], []
    if "*" in removed:
        p.wants_clear, removed = True, []
    p.remove_targets = removed
    p.swap_count = rules.swap_count
    for e in [e for e in edits if goes and e.target == goes and (rules.swap_count or e.op == "add" and e.n < 0)]:
        edits.remove(e)  # "change one of the dosas", said twice: one less dosa, and a swap
        p.swap_count = p.swap_count or -e.n
    p.qty_edit, p.qty_edits = edits[0] if edits else None, edits if len(edits) > 1 else []
    style = form.get("swap_style")
    p.less_spicy, p.more_spicy, p.cheaper = style == "less_spicy", style == "more_spicy", style == "cheaper"
    p.spice = {"less_spicy": "mild", "more_spicy": "hot"}.get(style, p.spice)
    if goes == "*" and p.names_food and not keep:  # "trade the lot for lemon rice"
        p.new_cart = p.order_words = True
        return
    p.swap = bool(form.get("swap_out") or style == "different" or p.elsewhere or (p.cheaper and p.names_food)) and not keep
    p.swap_target = None if goes == "*" else goes
    p.add_more = p.names_food and not p.swap and (rules.add_more or not (p.less_spicy or p.more_spicy or p.cheaper))
    if not (p.is_edit or p.names_food or keep):
        p.cheaper, p.less_spicy, p.more_spicy = p.cheap, p.spice == "mild", p.spice == "hot"
        if not p.is_edit:
            _check_limits_only(p)


def _check_limits_only(p: Parsed) -> None:
    """"make it quicker", "yes, but nothing spicy": no other dish was asked for, so the cart is compared with the limit."""
    p.asks = [topic for topic, limit in (("price", p.max_total or p.max_each), ("eta", p.max_eta or (p.fast and not p.accepts)),
                                         ("spice", p.spice)) if limit]
    p.accepts, p.question = p.accepts and not p.asks, bool(p.asks)
    p.fast = p.cheap = False
    p.spice = None


def _which_order(said: Any, rules: Parsed) -> Optional[str]:
    """Which placed order to cancel. More than one only when the rule parser reads it that way too."""
    said = str(said or "").lower()
    if said == "all" or rules.cancel_which in ("all", "part") or (rules.cancel_which or "").isdigit():
        return rules.cancel_which
    if said in ("first", "second", "third", "last"):
        return said
    dish = _target(said, catalog())
    return dish if dish and words(dish) <= words(rules.text) else None
