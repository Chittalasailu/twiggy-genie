"""Deterministic reading of a user message: constraints, intent, edits and ambiguity.

The agent's safety decisions (confirm, ask again, refuse, ask a clarifying question) are made from this parse in
code, so they do not depend on what the LLM chooses to do. English and common Hinglish phrasings are covered.

`parse` runs a fixed pipeline. Each step removes the words it understood, so a later step cannot misread them:
"Royal Co 19 veg manchurian in 30 minutes under 300" loses the restaurant, then the time, then the price, and no
number is left that could look like a quantity.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, fields
from functools import lru_cache
from typing import NamedTuple, Optional

from sqlalchemy import select

from ..db import session_scope
from ..geo import CITY_CENTERS
from ..models import Dish, Restaurant
from ..text import fix_spelling, stem, words
from .foods import asks_about_labels, read_avoided_foods, read_diet, read_dish_label_question, read_label_question, read_off_menu

_NUMBERS = {
    "one": 1, "single": 1, "ek": 1, "two": 2, "three": 3, "teen": 3, "four": 4, "char": 4, "chaar": 4, "five": 5,
    "paanch": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "dus": 10, "das": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
    "nineteen": 19, "twenty": 20, "half a dozen": 6, "a dozen": 12, "dozen": 12, "a couple of": 2, "couple of": 2,
    "a couple": 2, "a pair of": 2, "a pair": 2, "zero": 0,
}
_ANY_N = r"(?:(?<![\d.])\d{1,3}(?![\d.])|" + "|".join(sorted(_NUMBERS, key=len, reverse=True)) + r")"
_N = f"({_ANY_N})"

_CUISINES = {
    "south indian": "South Indian", "north indian": "North Indian", "chinese": "Chinese", "indo chinese": "Chinese",
    "indo-chinese": "Chinese", "biryani": "Biryani", "street food": "Street Food", "chaat": "Street Food",
    "healthy": "Healthy", "seafood": "Seafood", "sea food": "Seafood", "dessert": "Desserts", "desserts": "Desserts",
    "sweets": "Desserts", "mithai": "Desserts",
}
_CATEGORIES = {  # checked in this order: the first hit wins
    "dessert": "dessert", "desserts": "dessert", "sweet": "dessert", "sweets": "dessert", "meetha": "dessert",
    "breakfast": "breakfast", "nashta": "breakfast", "tiffin": "breakfast",
    "light": "light", "halka": "light", "healthy": "light", "salad": "light",
    "snack": "snack", "snacks": "snack",
    "lunch": "lunch", "dinner": "dinner", "supper": "dinner", "meal": "meal", "thali": "meal",
}

# A yes is a message made only of these words: "yes please", "ok place it", "haan kar do". Anything more
# ("yes but make it two", "yes?") is not a yes.
_YES = (r"(?:yes+|y|yeah|yep|yup|ya|yah|sure|ok|okay|okk|k|confirm(?:ed)?|haan ?ji|haan|haa|ha|han|ji haan|ji|theek hai|"
        r"thik hai|done|perfect|correct|absolutely|definitely|of course|go ahead|go for it|do it|(?:order|place|confirm) "
        r"(?:it|this|that|(?:the |my |this )?order)|(?:sounds|looks|all) good|that'?s (?:right|correct|fine|good)|"
        r"i'?m sure|(?:order )?kar do|kardo|bilkul|chalega|proceed|let'?s (?:do it|go)|i want (?:it|this|that)|👍|👌|✅)")
_POLITE = r"(?:please|bas(?: itna(?: hi)?)?|pls|plz|thanks|thank you|bhai|now|genie|then|no (?:more )?changes?|that'?s (?:all|it))"
_AFFIRM = re.compile(rf"^(?={_POLITE}?[\s,.!]*{_YES})(?:(?:{_YES}|{_POLITE})(?:[\s,.!]+|$))+$")
_DENY = re.compile(
    r"^(?:(?:ok|okay|yes|haan)[ ,]+(?:but )?)?(?:"
    r"(?:no|n|nope|nah|nahi|nahin|na)(?=\s*(?:$|[,.!;]|\b(?:i|make|get|give|add|keep|change|actually|sorry|not|thanks|thank|"
    r"wait|don'?t|please|chahiye|bhai|let'?s|leave|cancel)\b))"
    r"|not (?:now|yet|yes|today)\b|(?:but )?not (?:this|that)(?: one)?\s*[.!]*$|(?:i'?ll )?pass\b|let me think\b|don'?t\b|do not\b|stop\b|wait\b|hold on\b|cancel\b|never ?mind\b|leave it\b|"
    r"forget it\b|rehne do\b|mat karo\b|maybe later\b|later\b)")
_AFFIRM_HINDI = re.compile(r"^(?:(?:जी|हाँ|हां|ठीक है|बिल्कुल|(?:ऑर्डर )?कर दो|yes|haan|ok)(?:[\s,.!।]+|$))+$")
_DENY_HINDI = re.compile(r"^(?:जी )?(?:नहीं|मत करो|रहने दो)[\s,.!।]*$")
_LAUGH = re.compile(r"^(?:ha+[\s,.!]*){2,}$")  # a single "ha" is a Hindi yes
# "don't remove the dosa", "dosa mat hatao": the user wants no change. "don't add peanuts" is a food to avoid instead.
_DONT_CHANGE = re.compile(
    r"\b(?:don'?t|do not|never|no need to)\s+(?:you |dare |even |want (?:you )?to |need to )*(?:(?:remove|drop|delete|cancel|take (?:out|off)|get rid of|change|swap|"
    r"replace|switch|clear|empty|double)\b|add (?:anything(?! (?:with|containing|that|having))|it|that|this|them|one|more|another)\b|(?:make|keep|set) (?:it|that|them|"
    r"the [a-z]+) (?:to )?(?:\d|one|two|three|four|five|six|seven|eight|nine|ten)\b).*?"
    r"(?=[.;,!]|\b(?:but|just|because|since|as i|i am|i'm|i have|we are|my)\b|\band (?:add|make|get|give|order|remove|change)\b|$)"
    r"|(?:\b[a-z]+ ){0,2}\b(?:(?:hata|nikal)\w*|cancel|remove|change) (?:mat|nahin?)\b(?: karo| karna)?"
    r"|(?:\b[a-z]+ ){0,2}\bmat (?:(?:hata|nikal)\w*|cancel|remove|change)\b(?: karo| karna)?")
_DONT_CANCEL = re.compile(r"\b(don'?t|do not|never|not)\s+(?:\w+\s+){0,2}cancel|\bcancel\s+(mat|nahi|nahin)\b")

_QUESTION = re.compile(r"^(?:(?:yes|ok|okay|sure|but|and|so|wait|no|oh|hmm)[ ,]+)*(?:what|what'?s|whats|how|is|are|was|does|do "
                       r"you|do they|did|(?:first |just )?tell me (?:the|what|how|if|whether|about|more)|which|when|where|who|why|will|kya|kitn[aei]|kab|have you|isn'?t)\b"
                       # "price of masala dosa", "masala dosa ka rate", "dosa places near me"
                       r"|^compare\b|^(?:the )?(?:prices?|cost|rates?|spice level) (?:of|for) (?!\d)|\bk[aie] (?:price|rate|daam)(?: batao)?$"
                       r"|(?<!low )(?<!best )(?<!good )(?<!cheap )(?<!any )\b(?:prices?|cost|rates?|spice level)$"
                       r"|^(?!.*\b(?:from|order|get|want|need)\b).*\b(?:places|restaurants)(?: near(?: ?by| me))?$")
_POLITE_REQUEST = re.compile(r"^(?:please )?(?:can|could|would|will) (?:you|we)\b|^(?:can|could|may) i (?:get|have|order)\b")
_OPTION = re.compile(r"\b(?:the )?(first|1st|second|2nd|third|3rd|last)\s+(?:one|option|place|restaurant|dish)\b"
                     r"|^(?:the )?(first|1st|second|2nd|third|3rd|last)$|\b(?:option|number)\s+([1-5])\b")
_REMOVE = r"(?:remove|drop|delete|take (?:out|off)|get rid of|scratch(?! (?:that|it|this)\b))"
_THIS = r"(?:it|this|that|these|they|the food|my order|the order|the \w+(?: \w+)?)"


class Edit(NamedTuple):
    """A quantity edit: op is "set", "add" (n may be negative) or "times"; target is the named dish, if any."""
    op: str
    n: int
    target: Optional[str]


class Item(NamedTuple):
    quantity: Optional[int]
    dish: str


@dataclass
class Parsed:
    text: str
    # intent
    affirm: bool = False
    deny: bool = False
    greeting: bool = False
    thanks: bool = False
    wants_help: bool = False
    wants_track: bool = False
    wants_history: bool = False
    wants_cancel: bool = False
    wants_cart: bool = False
    cancel_which: Optional[str] = None  # "all", "2" of them, "first", "last", "part" of an order, or the dish in it
    asks_cancel: bool = False  # "can I cancel my order?"
    wants_clear: bool = False
    wants_order_change: bool = False  # "change my order"
    keep: bool = False  # "don't remove it"
    hypothetical: bool = False  # "how much if I make it two?"
    what_if: Optional["Edit"] = None  # the change such a question is about
    question: bool = False
    # only from the LLM's reading (reader.py)
    by_llm: bool = False
    form: Optional[dict] = None  # as the LLM sent it, kept when Genie has to ask something first
    lifts: list[str] = field(default_factory=list)  # earlier limits the user takes back: budget, time, spice, food
    picks: bool = False  # chooses from the list Genie showed
    limits_only: bool = False  # "I can't handle heat": holds for the chat, asks for nothing
    whole_cart: bool = False  # "make the lot veg"
    new_cart: bool = False  # "trade everything for lemon rice"
    accepts: bool = False  # agrees to an offer in other words than yes; never enough to place an order
    open_question: bool = False  # a question that is not about price, time, spice, ingredients, rating or address
    wants_address_change: bool = False
    wants_usual: bool = False
    wants_last_order: bool = False
    asks: list[str] = field(default_factory=list)  # about the cart: eta, price, spice, contents, rating, address
    asked_allergens: list[str] = field(default_factory=list)  # "is it gluten free?"
    browse: bool = False  # wants to see what there is, not to order yet
    wants_menu: bool = False
    option: Optional[int] = None  # "the second one", counted from 1; -1 is the last
    # what to order
    quantity: Optional[int] = None
    items: list[Item] = field(default_factory=list)  # two or more dishes in one message
    dish_query: Optional[str] = None
    cuisine: Optional[str] = None
    category: Optional[str] = None
    restaurant_query: Optional[str] = None
    city: Optional[str] = None
    elsewhere: bool = False  # "from another restaurant"
    avoid_restaurant: Optional[str] = None  # "not from Sweet Corner 85"
    off_menu: list[str] = field(default_factory=list)  # foods no restaurant sells ("pizza")
    recommend: bool = False
    order_words: bool = False
    # limits
    max_total: Optional[int] = None
    max_each: Optional[int] = None
    limit_is_total: bool = False
    max_eta: Optional[int] = None
    min_rating: Optional[float] = None
    spice: Optional[str] = None  # "hot" | "mild"
    fast: bool = False
    cheap: bool = False
    scheduled: Optional[str] = None  # "at 8 pm": Twiggy only delivers now
    custom: Optional[str] = None  # "no onions": the kitchen gets no notes
    # safety
    allergens: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)  # dish words to leave out of this request ("no paneer")
    avoid_always: list[str] = field(default_factory=list)  # the same, stated as an allergy
    unchecked_allergy: Optional[str] = None  # an allergy the catalog has no label for ("sesame")
    allergy_unclear: bool = False  # an allergy is mentioned, but not to what
    diet: Optional[str] = None
    request_diet: Optional[str] = None
    no_onion_garlic: bool = False
    # edits to the cart
    qty_edit: Optional[Edit] = None
    qty_edits: list[Edit] = field(default_factory=list)  # two or more in one message; qty_edit is the first
    remove_targets: list[str] = field(default_factory=list)
    swap: bool = False
    swap_target: Optional[str] = None
    swap_count: Optional[int] = None  # how many of them, None for all
    less_spicy: bool = False
    more_spicy: bool = False
    cheaper: bool = False
    add_more: bool = False

    @property
    def names_food(self) -> bool:
        """Something to search for."""
        return bool(self.dish_query or self.items or self.cuisine or self.category or self.restaurant_query)

    @property
    def dish_names(self) -> list[str]:
        return [i.dish for i in self.items] or ([self.dish_query] if self.dish_query else [])

    @property
    def diet_only(self) -> bool:
        """"veg only please" is about everything in the cart; "veg biryani" and "make the veg one 2" are about one dish."""
        if self.by_llm:
            return bool(self.request_diet) and self.whole_cart
        said = set(re.findall(r"[a-z]+", self.text.lower()))
        return bool(self.request_diet) and said <= {"veg", "vegetarian", "jain", "pure", "only", "just", "strictly", "all",
                                                    "everything", "food", "make", "it", "please", "pls", "ok", "okay", "no", "yes"}

    @property
    def states_limits(self) -> bool:
        return bool(self.allergens or self.avoid or self.avoid_always or self.diet or self.request_diet)

    @property
    def has_request(self) -> bool:
        """Specific enough to act on. An allergy or diet alone is a statement, "jain food" is a request."""
        return not self.limits_only and bool(self.names_food or self.spice or self.max_total or self.max_each or self.max_eta or self.min_rating
                    or self.wants_usual or self.wants_last_order or self.off_menu or self.fast or self.cheap
                    or (self.states_limits and self.order_words))

    @property
    def is_edit(self) -> bool:
        """Changes the cart rather than asking for something new."""
        restyle = (self.less_spicy or self.more_spicy or self.cheaper) and not self.names_food
        return bool(self.qty_edit or self.remove_targets or self.swap or self.add_more or restyle)

    def summary(self) -> dict:
        """What was understood, for the LLM's context."""
        skip = {"text", "affirm", "deny", "greeting", "thanks", "order_words", "question", "qty_edits", "by_llm", "form", "accepts",
                "open_question", "picks", "limits_only", "whole_cart", "new_cart"}
        return {f.name: getattr(self, f.name) for f in fields(self)
                if f.name not in skip and getattr(self, f.name) not in (None, [], False)}


class Catalog(NamedTuple):
    dish_words: frozenset  # as written on the menus
    by_stem: dict  # stem -> that word
    dishes: tuple  # the word stems of each dish name
    restaurants: tuple  # (id, name, city)


@lru_cache(maxsize=1)
def catalog() -> Catalog:
    """Dish words and restaurant names (cached; the catalog is seeded once)."""
    with session_scope() as db:
        names = {n.split(" (")[0] for n in db.scalars(select(Dish.name).distinct())}
        rest = db.execute(select(Restaurant.id, Restaurant.name, Restaurant.city)).all()
    generic = {"combo", "large", "regular", "special", "veg", "coastal", "and", "with"}
    dish_words = frozenset(w for n in names for w in re.findall(r"[a-z]+", n.lower()) if w not in generic and len(w) > 2)
    return Catalog(dish_words, {stem(w): w for w in sorted(dish_words)}, tuple(frozenset(words(n)) for n in names),
                   tuple((r.id, r.name, r.city) for r in rest))


def parse(text: str) -> Parsed:
    raw = text.strip().replace("\u2019", "'")
    p = Parsed(text=raw)
    t = _normalise(raw)
    menu = catalog()
    rest = _DONT_CHANGE.sub(" ; ", t)
    p.keep, t = rest != t, rest
    _read_intent(p, t)
    if p.keep:
        p.affirm = False
    t = _NOT_OPTION.sub(" ", t)
    if p.option and not re.search(rf"\b{_REMOVE}\b", t):
        t = " " + _OPTION.sub(" ; ", t.strip()) + " "
    t = _read_restaurant(p, t, menu)
    t = _read_time(p, t)
    t = _read_money(p, t)
    if p.question and asks_about_labels(t):
        t = read_dish_label_question(p, t)
    if p.asked_allergens:
        pass
    elif "contents" in p.asks and asks_about_labels(t):  # "is it gluten free?" is a question, not an allergy
        t = read_label_question(p, t)
    else:
        t = read_avoided_foods(p, t, menu.dish_words)
        read_diet(p, t, menu.dish_words)
    t = read_off_menu(p, t, menu.dish_words)
    _read_spice(p, t)
    t = _read_edits(p, t, menu)
    _read_dishes(p, t, menu)
    if p.option and not p.quantity and not p.qty_edit:  # "add the first one, 2 of them"
        m = re.search(rf"\b{_N}\b", t)
        p.quantity = _num(m.group(1)) if m else None
    if not p.names_food and not re.search(r"\b(something|anything|some|few|kuch|else|dish|thing|item|for (?:him|her|them))\b", t):
        p.add_more = False  # "add it": nothing to add
    _read_pick(p, rest)
    if p.elsewhere and not p.names_food and not p.question and re.search(r"\b(?:it|this|that|same)\b", rest):
        p.swap = True  # "I want it from another restaurant"
    if (_FOR_THE_CHAT.search(rest) and (p.spice == "mild" or p.max_total or p.max_each or p.max_eta) and not p.question
            and not (p.names_food or p.is_edit or p.browse or _GET_ME.search(_NEGATED.sub(" ", rest)))):
        p.limits_only = True
    if p.hypothetical:  # it asks about a change, so the change is not made
        p.what_if = p.qty_edit
        p.qty_edit, p.qty_edits, p.remove_targets, p.swap, p.add_more = None, [], [], False, False
        p.asks = p.asks or ["price"]
    if p.no_onion_garlic and not (p.names_food or p.is_edit or p.asks or p.browse):  # said about the whole meal
        p.diet = p.diet or "jain"
    if _CONDITION.search(raw.lower()) and not p.names_food and not p.is_edit:  # "is it under 200?", "yes if it's below 300"
        p.asks += [a for a, limit in (("price", p.max_total or p.max_each), ("eta", p.max_eta)) if limit and a not in p.asks]
        p.browse = p.browse and not p.asks
    if p.browse and p.question:  # "do you have it less spicy?"
        p.less_spicy = p.more_spicy = p.cheaper = False
    return p


_FOR_THE_CHAT = re.compile(r"\bfrom now on\b|\balways\b|\bi (?:also |really |just )?(?:(?:can'?t|cannot|don'?t|do not|never) "
                           r"(?:eat|have|like|handle|stand|take|tolerate|do|spend)|hate|dislike|avoid|prefer)\b")
_GET_ME = re.compile(r"\b(?:order|get|give|craving|hungry|bhook|khana|send|chahiye|mangwa|book|something|anything|kuch)\b")
_NEGATED = re.compile(r"\b(?:can'?t|cannot|can not|don'?t|do not|doesn'?t|does not|never|won'?t)(?: really)? (?:want to eat|\w+)")


def _read_pick(p: Parsed, t: str) -> None:
    """"the spicy one", "I'll take the veg one", "add 2 of them": one of the dishes Genie just listed."""
    if p.option or p.is_edit or p.question or p.browse or re.search(r"\b(?:not|no|don'?t|without|other|same|else|which|new)\b", t):
        return
    some = re.search(rf"\b{_N} of (?:them|those|these|it|that)\b", t)
    if some:
        p.quantity = _num(some.group(1))
    if some or re.search(r"\bthe (?:[a-z-]+ ){1,3}one(?: please| then| (?:looks|sounds) \w+)?[\s.!]*$", t):
        p.picks = p.accepts = True


_CONDITION = re.compile(r"\b(?:if|is|are|will|does|would|can|could)\b(?: \w+)? (?:it|this|that|they|the (?:total|order|bill|price|food))\b"
                        r"|\bif it'?s\b")
_NOT_OPTION = re.compile(r"\bnot (?:the )?(?:first|1st|second|2nd|third|3rd|last)(?: (?:one|option))?\b")


def _normalise(raw: str) -> str:
    t = fix_spelling(raw)
    t = t.replace("₹", " rs ").replace("w/o", "without")
    t = re.sub(r"\b(?:rs\.|inr\b|rupees?\b|rupaye\b)", " rs ", t)
    t = re.sub(r"(\d),(\d{3})\b", r"\1\2", t)
    t = re.sub(r"\b(\d+(?:\.\d+)?)k\b", lambda m: str(int(float(m.group(1)) * 1000)), t)
    t = re.sub(r"\b(?:don'?t|do not) forget (?:about |to add |to get )?", "also add ", t)
    t = re.sub(r"\b(?:don'?t|do not) make (?:it|them|that) (?:too |very |so )?(?:spicy|hot)\b", "less spicy", t)
    t = _read_heard_numbers(t)
    t = re.sub(rf"\b{_N} kam (?:kar ?do|karo|kar dena)\b", r"\1 less", t)
    # "for 200" is a price; a party that large says "people".
    t = re.sub(r"\bfor (\d{3,4})\b(?!\s*(?:people|persons?|of us|guests?|pax|members|employees|students|log\b))", r"under \1", t)
    t = re.sub(rf"\bcancel (?:just |only )?{_N} (?:of )?(?:the |my |those )?(?=[a-z])(?!of\b|them|these|those|it\b|\w*\s?orders?\b)", r"remove \1 ", t)
    t = re.sub(rf"\b(?:{_DIGIT})\s+(?:hundred|sau)\b", lambda m: str(_hundreds(m.group(1))), t)
    t = re.sub(r"\b(dedh|dhai)\s+sau\b", lambda m: {"dedh": "150", "dhai": "250"}[m.group(1)], t)
    t = re.sub(rf"\b([1-9]00) (?:and )?{_TENS}\b", lambda m: str(int(m.group(1)) + _TENS_VALUE[m.group(2)]), t)
    t = re.sub(rf"\b(under|below|within|less than|up ?to|max)\s+(?:{_DIGIT})\s+{_TENS}\b",
               lambda m: f"{m.group(1)} {_hundreds(m.group(2)) + _TENS_VALUE[m.group(3)]}", t)
    person = r"(?:adults?|people|persons?|men|women|elders?|kids?|children|child)"
    t = re.sub(rf"(?:\bfor )?{_N} {person}\s*(?:and|,|&|\+)\s*{_N} {person}\b",
               lambda m: f" for {_num(m.group(1)) + _num(m.group(2))} people", t)
    return " " + re.sub(r"\s+", " ", t).strip() + " "


_TENS_VALUE = {"ten": 10, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
               "ninety": 90}
_TENS = f"({'|'.join(_TENS_VALUE)})"
_DIGIT = r"([1-9]|one|two|three|four|five|six|seven|eight|nine|ek|do|teen|char|chaar|paanch|panch)"


def _hundreds(digit: str) -> int:
    return 100 * {"do": 2, "panch": 5, **{str(n): n for n in range(1, 10)}, **_NUMBERS}[digit]


def _read_heard_numbers(t: str) -> str:
    """Speech recognition writes "two" as "to", "too" or "tu", "four" as "for", and "teen sau" as "3 sal"."""
    t = re.sub(r"\b(make (?:it|that|them|both)|give me|get me) (?:to|too|tu)(?=\s*(?:please)?[\s.!]*$)", r"\1 two", t)
    t = re.sub(r"\b(make (?:it|that|them|both)) for(?=\s*(?:please)?[\s.!]*$)", r"\1 four", t)
    t = re.sub(r"(^\s*|\b(?:add|get|give me|get me) )(?:to|too|tu) more\b(?! (?:spicy|than|like|options|people))", r"\1two more", t)
    t = re.sub(r"\b([1-9]) (?:sal|saal|so|saw)(?= (?:ke andar|tak|se kam|ke neeche)\b)", r"\1 sau", t)
    counted = re.compile(r"((?:^\s*|\b(?:add|and) )(?=to\b)|(?:^\s*|\b(?:add|order|get|give me|get me|i want|and|have) )(?=too\b|tu\b))"
                         r"(?:to|too|tu) (?=([a-z]+))")
    dish_words = catalog().by_stem
    return counted.sub(lambda m: f"{m.group(1)}two " if stem(m.group(2)) in dish_words else m.group(0), t)


def _num(token: str) -> int:
    return int(token) if token.isdigit() else _NUMBERS[token]


# ------------------------------------------------------------------------------ intent

def _read_intent(p: Parsed, t: str) -> None:
    s = t.strip()
    question = "?" in s or bool(_QUESTION.search(s)) or bool(re.search(r"\bbill\b", s))
    if _POLITE_REQUEST.search(s) and not re.search(r"\bcan i get it\b|\byou do\b", s):
        question = False
    p.question = question and not re.search(rf"\b(?:can|could|will|would) you (?:please )?(?:{_REMOVE}|change|swap|replace|make|leave)\b", s)
    p.affirm = bool(_AFFIRM.match(s) or _AFFIRM_HINDI.match(s)) and not question and not _LAUGH.match(s)
    p.deny = bool(_DENY.match(s) or _DENY_HINDI.match(s)) and not p.affirm
    p.greeting = bool(re.fullmatch(r"(hi+|hello|hey+|namaste|hola|yo|good (morning|evening|afternoon))( genie| there)?[\s!.]*", s))
    p.thanks = bool(re.fullmatch(r"(thanks|thank you|thx|ty|shukriya|dhanyavaad)( so much| a lot| genie| bhai)?[\s!.]*", s))
    p.wants_help = bool(re.fullmatch(r"help( me)?[\s!.?]*|what (can|do) you do[\s?]*|how does this work[\s?]*", s))
    p.wants_cancel = (bool(re.search(r"\bcancel\b", s)) and bool(re.search(r"\border\b|\bit\b|\bthat\b|\bmy\b|^cancel\b", s))
                      or bool(re.search(r"\bdon'?t send\b", s))) and not _DONT_CANCEL.search(s)
    if p.wants_cancel:
        several = re.search(rf"\bcancel (?:my |the |my last |the last )?{_N} orders\b", s)
        which = re.search(r"\bcancel (?:just |only |please )?(?:my |the |that )?(?:most )?(first|1st|earlier|oldest|old|second|2nd|third|3rd|"
                          r"last|latest|recent|newest|previous) (?:placed )?order\b(?! items?)", s)
        p.cancel_which = (str(_num(several.group(1))) if several
                          else "part" if re.search(r"\bcancel (?:just |only )?(?:one|1|two|2|half|some|part) of (?:them|these|those|it|(?:my|the) orders?)\b", s)
                          else "all" if re.search(r"\bcancel (?:both|all)(?: of)?(?: (?:my|the|these|those|placed))* orders\b|\bcancel (?:both|all) of them\b"
                                                  r"|^cancel both[\s.!]*(?:please)?$", s)
                          else {"1st": "first", "earlier": "first", "oldest": "first", "old": "first", "2nd": "second", "3rd": "third",
                                "latest": "last", "recent": "last", "newest": "last", "previous": "last"}.get(which.group(1), which.group(1))
                          if which else None)
    if p.wants_cancel and re.search(r"^(?:(?:ok|okay|so|and|but|wait|hmm)[ ,]+)*(?:how|what|will|when|why|is|do|does|can i|could i|may i|should i)\b"
                                    r"|\bif i cancel\b", s):
        p.wants_cancel, p.asks_cancel = False, True
    p.asks_cancel = p.asks_cancel or bool(re.search(r"\bif i cancel\b[\s?.!]*$", s))
    p.wants_order_change = bool(re.search(r"\b(?:change|edit|modify|update|swap|replace)\s+(?:my |the |that |this )(?:last |placed )?order\b", s))
    p.hypothetical = bool(re.search(r"\b(?:what|how much)\b[^.]*\bif (?:i|we|you)\b|^if (?:i|we)\b.*\bhow much\b"
                                    r"|^should (?:i|we)\b", s))
    p.wants_cart = bool(re.search(r"\b(show|view|what'?s in|what is in|see)\b.*\bcart\b|^(my )?cart\??$", s))
    p.wants_clear = bool(re.search(r"\b(clear|empty)\b.*\b(cart|order)\b|\b(remove|delete|drop) (everything|all|all items)\b"
                                   r"|\bstart (over|again|fresh)\b|\bsab (hata|nikal) do\b", s))
    p.wants_address_change = bool(re.search(r"\b(change|update|set|edit|new|different)\b.*\baddress\b"
                                            r"|\b(deliver|send) (it |this )?to (?!me\b|us\b|my (home|address)\b)\w", s))
    p.wants_last_order = bool(re.search(r"\brepeat\b|\bre-?order\b|\bsame (as|thing) (last|before|again)\b|\blast order again\b|\bsame again\b", s))
    p.wants_usual = not p.wants_last_order and bool(re.search(r"\b(usual|the regular|wahi)\b", s))
    wishes = _NEGATED.sub(" ", s)
    p.order_words = bool(re.search(r"\b(order|get|give|want|craving|hungry|bhook|khana|send|chahiye|mangwa|book|food|eat|"
                                   r"something|anything|kuch)\b", wishes))
    p.recommend = bool(re.search(r"\b(recommend|suggest|whatever|your choice|best|popular|surprise)\b", s))
    p.wants_track = bool(re.search(r"\b(track|where is|where'?s|status|kab aayega|kahan hai)\b", s)) and "address" not in s
    p.wants_history = bool(re.search(r"\border history\b|\b(?:past|previous|old|earlier|recent|all my|my last \w+|my) orders\b"
                                     r"|\bwhat (?:did|have) (?:i|we) (?:order|eat|get|have)(?:ed)?\b", s)) and not (p.wants_cancel or p.wants_track)
    for city in CITY_CENTERS:
        if re.search(rf"\bin {city.lower()}\b", s):
            p.city = city
    m = _OPTION.search(_NOT_OPTION.sub(" ", s).strip(" ,"))
    if m:
        word = m.group(1) or m.group(2) or m.group(3)
        p.option = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "last": -1}.get(word) or int(word)
    if question:
        _read_question(p, s)
    if re.search(r"\b(show|list|see|browse|give) (me )?(the |all |your |some )*(best |top |good |rated |highly |nearby |open |"
                 r"available |cheap |\w+ )*(restaurants?|places|options|menu|dishes|choices)\b", s) and not p.wants_cart:
        p.browse = True
        p.wants_menu = "menu" in s
    elif re.search(r"^(?:please |can you |could you )?(?:show|list)(?: me| us)?\b(?!.*\b(?:cart|order|total|bill)\b)", s):  # "show me desserts"
        p.browse = True


_COMPARES = {"eta": r"\b(?:quick|fast|soon)(?:er|est)?\b", "spice": r"\b(?:spic(?:y|ier|iest)|mild(?:er|est)?|hot(?:ter|test)?)\b",
             "rating": r"\b(?:best|good|better|popular|(?:highest|top|best)[- ]rated)\b"}


def _read_question(p: Parsed, s: str) -> None:
    about_order = {
        "eta": rf"\bhow (long|soon)\b|\bhow much time\b|\bwhen will\b|\beta\b|\bkitn[ai] (time|der)\b|\bkab tak\b|"
               rf"\b(get|have) {_THIS} in \d+",
        "price": r"\bhow much\b(?! time)|\btotal\b|\bprices?\b|\bcosts?\b|\brates?\b|\bdaam\b|\bwhy\b.*\b(?:expensive|costly|much)\b|\bkitn[aei] (ka|ke|ki|hua|hoga|paisa)\b|\bbill\b",
        "spice": rf"\bhow (spicy|hot)\b|\bspice level\b|^(is|are) [\w ]+ (spicy|hot|mild)\s*\?|\b(is|are) {_THIS}( \w+)? (spicy|hot|mild)\b",
        "contents": rf"\bwhat'?s in (it|this|that)\b|\bi[ns]me(in)?\b.*\bhai\b|\bingredients?\b|\b(does|do) {_THIS} (have|contain)\b|\ballergens?\b|"
                    rf"\b(is|are) there (any )?[\w ]+ in (it|this|that|them|the)\b|"
                    rf"\b(is|are) {_THIS} ([\w-]+[- ]free|safe|ok|okay|healthy|veg|non[- ]?veg|vegetarian|vegan|jain)\b|\bis (that|this|it) ok\b",
        "rating": rf"\brat(ing|ed)\b|\breviews?\b|\b(is|are) {_THIS} (any )?(good|nice|tasty|popular)\b",
        "address": r"\bwhere (will|do|are) (you|it)\b.*\b(deliver|come|coming|send)|\bwhich address\b",
    }
    p.asks = [topic for topic, rx in about_order.items() if re.search(rx, s)]
    if re.search(r"\bwhich (?:one|of)\b|\bof (?:these|those|them)\b|\bare (?:these|those|they|any)\b", s):  # the dishes on screen
        p.asks += [topic for topic, rx in _COMPARES.items() if topic not in p.asks and re.search(rx, s)]
    if not p.asks and not p.wants_cart and not p.wants_track:
        p.browse = bool(re.search(r"\b(do (you|they) (have|sell|serve)|have you got|is there|are there|any|anything|which|"
                                  r"what (else|all|are|do you have|dishes|restaurants|is available|options)|what'?s (good|available|there)|"
                                  r"what else|places|restaurants)\b", s)) and not re.search(r"\bcheaper\b", s)
        p.wants_menu = "menu" in s or "what else" in s


# ------------------------------------------------------------------------------ restaurant, time, money

_NOT_FROM = re.compile(r"\b(?:(?:but )?not|except|excluding|other than|(?:any|every)\w* but|avoid|"
                       r"(?:don'?t|do not) (?:order|get|want)(?: (?:it|anything|food))?)\s*$")


def _read_restaurant(p: Parsed, t: str, menu: Catalog) -> str:
    for _id, name, _city in sorted(menu.restaurants, key=lambda r: -len(r[1])):
        m = re.search(r"(?:\b(?:from|at)\s+)?\b" + re.escape(name.lower()) + r"\b", t)
        not_from = m and _NOT_FROM.search(t[:m.start()])
        if not_from:
            p.avoid_restaurant = name.lower()
            t = t[:not_from.start()] + " ; " + t[m.end():]
        elif m:
            p.restaurant_query = name.lower()
            return t.replace(m.group(0), " ; ")
    m = re.search(r"\bfrom\s+(?:the\s+)?([a-z][a-z' ]*?(?:\s+\d+)?)\s*(?=[,.;?!]|$|\b(?:whatever|and|please|for|under|in|with|"
                  r"no|the|within|below|surprise)\b)", t.rstrip())
    if m:
        name = m.group(1).strip()
        known = words(name)
        vague = re.search(r"\b(now|today|tomorrow|there|here|cart|menu|anywhere|somewhere|another|other|same|you|it|this|that|one|option|place|"
                          r"restaurant|order)\b", name)
        not_from = _NOT_FROM.search(t[:m.start()])
        if not_from:  # "not from Sweet Corner", "not from there"
            p.avoid_restaurant, p.elsewhere = None if vague else name, bool(vague)
            return t[:not_from.start()] + " ; " + t[m.end():]
        if not vague and not known <= set(menu.by_stem) | {"nut", "milk", "dairy", "egg"}:
            p.restaurant_query = name
            return t.replace(m.group(0), " ; ")
        if re.search(r"\b(another|other|different)\b", name):
            p.elsewhere = True
            return t.replace(m.group(0), " ; ")
    return t


def _read_time(p: Parsed, t: str) -> str:
    def cut(rx: str):
        nonlocal t
        m = re.search(rx, t)
        if m:
            t = t.replace(m.group(0), " ; ")
        return m

    before = r"(?:\b(?:in|within|under|below|less than|by|max(?:imum)?|at most|about|around)\s+)*"
    after = r"(?:\s*(?:mein|me|ke andar|max(?:imum)?|or less|tak))?"
    m = cut(r"\b(?:at|for|by|around|before)?\s*\d{1,2}(?::\d{2})?\s*(?:am|pm|o'?clock|baje)\b(?: tonight| today| tomorrow)?"
            r"|\b(?:at|before)\s+\d{1,2}(?::\d{2})?\b(?: tonight| today| tomorrow)?(?!\s*(?:rs|star))|\btomorrow\b"
            r"|\b(?:for |some time )?later(?: tonight| today)?\s*(?=[.!;,]|$)|\bschedule (?:it|this|that|the order|an order|my order)\b")
    if m:
        p.scheduled = m.group(0).strip()
    if cut(before + r"\b(?:a |an )?half (?:an |a )?hour\b" + after + r"|\baadh[ae] ghant[ae]\b" + after):
        p.max_eta = 30
    m = cut(before + r"\b(an|one|ek|\d(?:\.\d)?)\s*(?:hours?|hrs?|ghant[ae])\b" + after)
    if m:
        p.max_eta = round(60 * (float(m.group(1)) if m.group(1)[0].isdigit() else 1))
    m = cut(before + r"\b(?:\d{1,3}\s*(?:-|to)\s*)?(\d{1,3})\s*(?:mins?|minutes?)\b" + after) \
        or cut(r"\b(?:in|within)\s+(\d{2})(?=\s*(?:[,.;?!]|$))")  # "need it in 30"
    if m:
        p.max_eta = int(m.group(1))
    if cut(r"\b(?:make it )?(?:fast(?:est)?|quick(?:ly|est)?|asap|jaldi|hurry|urgent(?:ly)?)\b"):
        p.fast = True
    return t


def _read_money(p: Parsed, t: str) -> str:
    amount = r"(?:rs\s*)?(\d{2,6})\b(?:\s*rs\b)?"
    m = re.search(r"\b(\d(?:\.\d)?)\s*\+?\s*(?:stars?|rated|rating)\b|\brat(?:ed|ings?)\s*(?:above|over|of|at least)?\s*(\d(?:\.\d)?)\b", t)
    if m:
        p.min_rating = min(5.0, float(m.group(1) or m.group(2)))
        t = t.replace(m.group(0), " ; ")
    m = (re.search(rf"\b(?:between|from)\s+(?:rs\s*)?\d{{2,6}}\s*(?:rs\s*)?(?:and|to|-)\s*{amount}", t)
         or re.search(r"\b(?:under|below|less than|within|up ?to|max(?:imum)?(?: of)?|at most|(?:not|no|can'?t(?: \w+)?|cannot(?: \w+)?|don'?t(?: \w+)?) (?:more than|above|over|"
                      r"beyond)|cheaper than|around|about|approx(?:imately)?|roughly|budget(?:\s*(?:is|of|:|hai|around))*|only have|"
                      rf"have only|spend)\s*{amount}", t)
         or re.search(rf"(?:\bfor\s+)?{amount}\s*(?:ke andar|se kam|tak|ke neeche|or less|or under|max(?:imum)?|only|budget|"
                      r"(?:in )?total)\b", t)
         or re.search(r"(?:\b(?:in|for)\s+)?(?:rs\s*(\d{2,6})\b|(\d{2,6})\s*rs\b)(?:\s*(?:mein|me)\b)?", t))
    if m:
        limit = int(next(g for g in m.groups() if g))
        rest = t[m.end():]
        each = re.match(r"\s*(?:rs\s*)?(?:each|per (?:plate|person|head|piece|dish)|apiece|a (?:plate|piece))\b", rest)
        if each:
            p.max_each = limit
        else:
            p.max_total = limit
            p.limit_is_total = bool(re.search(r"\b(total|altogether|in all)\b", t))
        t = t[:m.start()] + " ; " + rest[each.end() if each else 0:]
    if re.search(r"\b(cheaper|less expensive|lower price)\b", t):
        p.cheaper = True
    elif re.search(r"\b(cheap(?:est)?|sasta|saste|sasti|budget[- ]friendly|lowest price)\b", t):
        p.cheap = True
    return t


def _read_spice(p: Parsed, t: str) -> None:
    if "spice" in p.asks:
        return
    if re.search(r"\b((?:less|not|not too|no|kam|non)[- ](?:spicy|teekha|tikha|spice|hot)|nothing (?:too )?spicy|mild|"
                 r"(?:don'?t|do not|can'?t|cannot|never) (?:want|like|eat|stand|handle|take|do|have|tolerate) (?:anything |it |too |much |very )*"
                 r"(?:spicy|spice|hot|heat|teekha|tikha)|(?:hate|avoid|not (?:a |much of a )?(?:big )?fan of) (?:too )?(?:spicy|spice|hot|teekha|tikha))\b", t):
        p.spice = "mild"
        p.less_spicy = bool(re.search(r"\bless\b|\bkam\b", t))
    elif re.search(r"\b(more spicy|spicier|extra spicy)\b", t):
        p.spice, p.more_spicy = "hot", True
    elif re.search(r"\b(spicy|hot|teekha|tikha|fiery|chatpata)\b", t):
        p.spice = "hot"


# ------------------------------------------------------------------------------ edits to the cart

_PRONOUNS = {"it", "that", "this", "them", "these", "those", "quantity", "qty", "order", "isko", "iska", "usko", "one", ""}


def _target(phrase: Optional[str], menu: Catalog) -> Optional[str]:
    """The dish words in "the paneer thing", or None for "it"."""
    found = [menu.by_stem[stem(w)] for w in re.findall(r"[a-z]+", phrase or "") if stem(w) in menu.by_stem]
    if found and re.search(r"(?<!non )\bveg\b", phrase) and any(words("veg " + " ".join(found)) <= d for d in menu.dishes):
        found.insert(0, "veg")  # not the chicken biryani
    return " ".join(dict.fromkeys(found)) or None


def _names_nothing(phrase: str) -> bool:
    return set(re.findall(r"[a-z]+", phrase)) - {"the", "my", "a", "an"} <= _PRONOUNS


def _compound_edits(t: str, menu: Catalog) -> list[Edit]:
    """"remove one idli and one dosa", "make the dosa 2 and the idli 4", "one less dosa and one more idli". The verb of
    the first part holds for the next ones. Empty unless every part is such an edit."""
    edits, verb = [], None
    for part in filter(None, (c.strip() for c in re.split(r"[;,&]|\b(?:and|aur)\b", t))):
        part = re.sub(r"^(?:(?:please|also|then|just|ok|okay|actually)\s+)+|\s+(?:please|instead)$", "", part)
        if m := re.fullmatch(rf"(?:(?:add|get|give me)\s+)?{_N}\s+(more|less|extra)\s+([a-z ]+)", part):
            edits.append(Edit("add", -_num(m.group(1)) if m.group(2) == "less" else _num(m.group(1)), _target(m.group(3), menu)))
        elif (m := re.fullmatch(rf"({_REMOVE}\s+)?{_N}\s+([a-z ]+)", part)) and (m.group(1) or verb == "remove"):
            verb = "remove"
            edits.append(Edit("add", -_num(m.group(2)), _target(m.group(3), menu)))
        elif (m := re.fullmatch(rf"((?:make|change|set|update|keep)\s+)?([a-z ]+?)\s+(?:to |into |as )?{_N}", part)) and (m.group(1) or verb == "set"):
            verb = "set"
            edits.append(Edit("set", _num(m.group(3)), _target(m.group(2), menu)))
        else:
            return []
    return edits if len(edits) > 1 and all(e.target for e in edits) else []


def _read_edits(p: Parsed, t: str, menu: Catalog) -> str:
    def cut(m: re.Match) -> None:
        nonlocal t
        t = t[:m.start()] + " ; " + t[m.end():]

    p.qty_edits = _compound_edits(t, menu)
    if p.qty_edits:
        p.qty_edit = p.qty_edits[0]
        return " "

    # ---- quantity
    s = t.strip(" ;")
    m = re.search(rf"\b(?:make|change|set|update|keep|bump)\s+((?:the |my )?[a-z][a-z ]*?)\s+(?:up |down )?(?:to |into |as |for )?{_N}\b", t)
    if m and (_names_nothing(m.group(1)) or m.group(1).strip() in ("both", "all") or _target(m.group(1), menu)):
        after = t[m.end():]
        every = m.group(1).strip() in ("both", "all") or bool(re.match(r"\s*(?:of )?each\b", after))
        cut(m)
        edit = Edit("set", _num(m.group(2)), "*" if every else _target(m.group(1), menu))
        if edit.target is None and _target(t[:m.start()], menu) and not re.search(r"\badd\b", after):
            p.quantity = edit.n  # "masala dosa and make it 2" is one new request
        else:
            p.qty_edit = edit
    else:
        filler = (r"(?:yes|yeah|ok|okay|sure|haan|just|only|actually|no|sorry|wait|but|instead|get me|give me|i (?:want|need|said)|i'?ll (?:take|have)|"
                  r"(?:let'?s )?(?:go with|take|do|have)|[,;\s])*")
        dish = r"((?: (?!(?:and|also|aur|with|to|from|for)\b)[a-z]+){0,4})"
        whole = re.fullmatch(rf"{filler}{_N}\s*(?:of (?:them|those|these|it)|plates?|portions?|please|pls|only|instead|karo|"
                             r"chahiye|[;\s])*", s)
        kar_do = re.search(rf"\b(?:isko |iska |usko |ise )?(?:(do)|{_N})\s+kar\s*(?:do|dena|de)\b", t)
        more = re.search(rf"\b(?:add |get |give me |aur )?(?:(?:{_N}|(do)|a few)\s+(?:more|extra|aur)|(another))\b{dish}", t)
        fewer = re.search(rf"(?:^|;)\s*(?:{_N}|do)\s+([a-z ]+?)\s+kam\s+(?:kar\s*(?:do|dena)?|karo)\b", t)
        less = re.search(rf"\b{_N}\s+less\b|\b(?:reduce|decrease|lower)\b[a-z ]*?\bby\s+{_N}\b|\bremove\s+{_N}\b{dish}", t)
        up = re.search(rf"\bincrease\b[a-z ]*?\bby\s+{_N}\b|\badd one\s*(?=$|;)", t)
        double = re.search(rf"\b(?:double|twice)\b(?:\s+(?:it|that|this|the order|the quantity|everything))?{dish}", t)
        if whole and _num(whole.group(1)) < 100:
            p.qty_edit = Edit("set", _num(whole.group(1)), None)
            t = " "
        elif kar_do:
            p.qty_edit = Edit("set", 2 if kar_do.group(1) else _num(kar_do.group(2)), _target(t[:kar_do.start()], menu))
            t = " "
        elif fewer:  # "ek idli kam kar do"
            p.qty_edit = Edit("add", -(_num(fewer.group(1)) if fewer.group(1) else 2), _target(fewer.group(2), menu))
            cut(fewer)
        elif less:
            n = _num(next(g for g in less.groups()[:3] if g))
            p.qty_edit = Edit("add", -n, _target(less.group(4), menu))
            cut(less)
        elif more and not re.search(r"\b(?:dish|thing|item)(?:es|s)?\b", more.group(4) or ""):  # "one more dish" is a new one
            n = _num(more.group(1)) if more.group(1) else 2 if more.group(2) else 1
            p.qty_edit = Edit("add", n, _target(more.group(4), menu))
            cut(more)
        elif up:
            p.qty_edit = Edit("add", _num(up.group(1)) if up.group(1) else 1, _target(up.group(0), menu))
            cut(up)
        elif double:
            p.qty_edit = Edit("times", 2, _target(double.group(1), menu))
            cut(double)

    # ---- remove
    forget = re.search(r"\b(?:forget(?: about)?|cancel)\s+(?:the |my )?([a-z][a-z ]*?)\s*"
                       r"(?=[.;,]|$|\band (?:add|get|give|order|make|bring|i)\b)", t.rstrip())
    if forget and p.wants_cancel and _target(forget.group(1), menu) \
            and re.fullmatch(r"(?!.*\b(?:in|from|of|and)\b).+ order", forget.group(1)):
        p.cancel_which = _target(forget.group(1), menu)  # "cancel the dosa order"
        cut(forget)
    elif forget and _target(forget.group(1), menu):
        p.remove_targets.append(_target(forget.group(1), menu))
        p.wants_cancel = p.deny = False
        cut(forget)
    m = (re.search(rf"\b{_REMOVE}\s+(.+?)(?:\s*from (?:the |my )?(?:cart|order))?\s*"
                   r"(?=[.;,]|\band (?:add|get|give|order|make|put)\b|$)", t.rstrip())
         or re.search(r"(?:^|;)\s*([a-z ]+?)\s+(?:hata do|hatao|hata dena|nikal do)\b", t))
    karo = re.search(r"(?:^|;)\s*([a-z ]+?)\s+cancel (?:karo|kar ?do|kar dena)\b", t)
    if not m and karo and _target(karo.group(1), menu):  # "dabeli cancel karo"
        m, p.wants_cancel = karo, False
    if m and not p.wants_clear:
        for part in re.split(r"\band\b|&", m.group(1)):
            if re.fullmatch(r"\s*(?:the|my)?\s*", part):
                continue  # "remove the peanuts, I'm allergic": the food was already read as an allergy
            if _names_nothing(part) or re.fullmatch(r"\s*(?:the )?(?:last|first)(?: one)?\s*", part):
                p.remove_targets.append("it")
            else:
                p.remove_targets.append(_target(part, menu) or re.sub(r"^(?:the|my)\s+", "", part.strip()))
        cut(m)

    # ---- swap: what goes out is cut, what comes in stays for _read_dishes
    if not p.wants_address_change:
        out = r"((?:the |my |that |this )?[a-z][a-z ]*?)"
        m = re.search(rf"\b(?:swap|replace|change|switch|exchange)\s+(?:{out}\s+)?(?:out\s+)?(?:for|with|to|into)\b", t) \
            or re.search(rf"\binstead of\s+{out}(?=\s*(?:[,.;?!]|$))", t) \
            or re.search(r"\b(isko|usko)\b(?=.*\bbadal d)", t)
        if m:
            p.swap = True
            goes = re.sub(r"\s+out$", "", m.group(1) or "")
            part = re.match(rf"(?:the |my )?{_N} (?!one\b)(?:of (?:the |my |those |these )?)?(?=[a-z])", goes)
            if part:  # "change one of the dosas to a mysore dosa"
                p.swap_count, goes = _num(part.group(1)), goes[part.end():]
            if goes and not _names_nothing(goes) and goes not in ("isko", "usko"):
                p.swap_target = _target(goes, menu) or goes.strip()
            cut(m)
        elif re.search(r"\b(?:ye|yeh|woh?) nahin?\b|\bnot (?:this|that)(?: one)?\s*[,.]|\b(instead|i mean[t]?|rather|something (?:else|different)|(?:swap|replace) (?:it|that|this)|"
                       r"make (?:it|that) an?)\b", t):
            p.swap = True
    p.add_more = not p.swap and bool(re.search(r"\b(also|add|as well|too|bhi|along with|plus)\b", t))
    return t


# ------------------------------------------------------------------------------ dishes

def _read_dishes(p: Parsed, t: str, menu: Catalog) -> None:
    for key, val in sorted(_CUISINES.items(), key=lambda kv: -len(kv[0])):
        if re.search(rf"\b{re.escape(key)}\b", t):
            p.cuisine = val
            break
    for key, val in _CATEGORIES.items():
        if re.search(rf"\b{key}\b", t):
            p.category = val
            break

    friends = re.search(rf"\bme and (?:my )?{_N}\b|\bme and my (?:wife|husband|friend|partner|mom|dad|brother|sister)\b", t)
    people = re.search(rf"\bfor\s+(?:the\s+)?{_N}\b(?!\s*(?:rs|days?))\s*(?:people|persons|of us|log)?", t)
    if friends:
        p.quantity = p.quantity or 1 + (_num(friends.group(1)) if friends.group(1) else 1)
        t = t.replace(friends.group(0), " ; ")
    elif people:
        p.quantity = p.quantity or _num(people.group(1))
        t = t.replace(people.group(0), " ; ")

    found: list[Item] = []
    # A new number starts a new dish ("2 masala dosa 1 idli"), and so does "and", a comma or a full stop.
    for part in re.split(rf"[,;&+]|\.(?!\d)|\b(?:and|aur|plus|along with|with)\b|(?<=[a-z]) (?={_ANY_N} (?!(?:plates?|pcs?|pieces?|portions?|servings?)\s*"
                         r"(?:$|[,;.]|(?:and|aur|with|from|please|for|under)\b))[a-z])", t):
        dish = _target(part, menu)
        if dish is None and found and re.search(r"\b(dessert|sweet|meetha)\b", part):
            dish = "dessert"
        if dish is None:
            continue
        either = re.split(r"\bor\b", part)[0]
        dish = _target(either, menu) or dish
        if not p.request_diet and re.search(r"(?<!non )(?<!non-)\bveg\b", either) and not dish.startswith("veg "):
            dish = f"veg {dish}"
        found.append(Item(_quantity_in(part, menu), dish))
    if not found:
        q = re.search(rf"\b{_N}\b(?!\s*(?:rs|star))", t)
        if p.quantity is None and q and (p.order_words or p.category or p.cuisine or p.wants_usual):
            p.quantity = _num(q.group(1)) or None
        return
    together = set().union(*(words(i.dish) for i in found))
    one_dish = len(found) == 1 or any(together <= d for d in menu.dishes) or len({i.dish for i in found}) == 1
    if one_dish:
        p.dish_query = " ".join(dict.fromkeys(w for i in found for w in i.dish.split()))
        plates = re.search(rf"\b{_N} (?:plates?|portions?|servings?)\b", t)  # "idli as well, two plates"
        p.quantity = p.quantity or next((i.quantity for i in found if i.quantity), None) or (_num(plates.group(1)) if plates else None)
    else:
        p.items = found


def _quantity_in(part: str, menu: Catalog) -> Optional[int]:
    m = re.search(r"\bx\s*(\d{1,2})\b|\b(\d{1,2})\s*x\b", part)
    if m:
        return int(m.group(1) or m.group(2)) or None
    m = re.search(r"\b(\d+\.\d+)\b", part)
    if m:
        return math.ceil(float(m.group(1)))
    m = re.search(rf"\b{_N}\b", part)
    if m:
        return _num(m.group(1)) or None
    m = re.search(r"\bdo (?:plates? )?([a-z]+)", part)  # Hinglish "do masala dosa" = two
    return 2 if m and stem(m.group(1)) in menu.by_stem else None
