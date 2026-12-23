"""Deterministic reading of a user message: constraints, intent and ambiguity.

The agent's safety decisions (confirm, ask again, refuse, ask a clarifying question) are made from
this parse in code, so they do not depend on what the LLM chooses to do. English and common
Hinglish phrasings are covered.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Optional

from sqlalchemy import select

from ..db import session_scope
from ..guardrails import normalize_allergens
from ..models import Dish, Restaurant

NUMBER_WORDS = {
    "one": 1, "a": 1, "an": 1, "single": 1, "ek": 1,
    "two": 2, "couple": 2, "pair": 2, "do": 2, "both": 2,
    "three": 3, "teen": 3, "four": 4, "char": 4, "chaar": 4, "five": 5, "paanch": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "dus": 10, "das": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
}
_NUM = r"(\d+|" + "|".join(sorted((k for k in NUMBER_WORDS if len(k) > 2), key=len, reverse=True)) + r")"

CUISINES = {
    "south indian": "South Indian", "north indian": "North Indian", "chinese": "Chinese", "indo chinese": "Chinese",
    "indo-chinese": "Chinese", "biryani": "Biryani", "street food": "Street Food", "chaat": "Street Food",
    "healthy": "Healthy", "seafood": "Seafood", "sea food": "Seafood", "dessert": "Desserts", "desserts": "Desserts",
    "sweets": "Desserts", "mithai": "Desserts",
}
CATEGORIES = {  # checked in this order: the first hit wins
    "dessert": "dessert", "desserts": "dessert", "sweet": "dessert", "sweets": "dessert", "meetha": "dessert",
    "breakfast": "breakfast", "nashta": "breakfast", "tiffin": "breakfast",
    "light": "light", "healthy": "light", "salad": "light",
    "snack": "snack", "snacks": "snack",
    "lunch": "lunch", "dinner": "dinner", "supper": "dinner", "khana": "meal", "meal": "meal", "thali": "meal",
}
AFFIRM = re.compile(
    r"^\s*(yes|y|yeah|yep|yup|ya|yah|sure|ok|okay|okk|k|confirm(ed)?|place( it| the order)?|go ahead|go for it|"
    r"haan|haa|ha|han|haanji|ji haan|ji|theek hai|thik hai|done|do it|order it|sounds good|perfect|correct|"
    r"absolutely|of course|yes please|yes,? place it|yes confirm|yes,? go ahead|yes i'?m sure|i'?m sure|sure,? go ahead)"
    r"[\s.!,]*(please|pls|bhai|ji|yes|confirm|go ahead)?[\s.!]*$",
    re.IGNORECASE,
)
DENY = re.compile(r"^\s*(no|n|nope|nah|nahi|nahin|na|don'?t|do not|stop|wait|hold on|not now|cancel( it| that)?|never ?mind|leave it|rehne do)\b", re.IGNORECASE)


_DONT_CANCEL = re.compile(r"\b(don'?t|do not|never|not)\s+(?:\w+\s+){0,2}cancel|\bcancel\s+(mat|nahi|nahin)\b")

# ---- foods to avoid
_ALLERGEN_WORD = (r"(?:peanuts?|groundnuts?|tree ?nuts?|nuts?|cashews?|almonds?|pistachios?|walnuts?|kaju|badam|dairy|milk|"
                  r"lactose|cheese|ghee|cream|gluten|wheat|maida|soy|soya|tofu|eggs?|anda|shellfish|prawns?|shrimps?|crabs?|"
                  r"lobsters?|seafood)")
_MEAT = r"(?:meat|non[- ]?veg)"
_ALLERGY_BEFORE = (r"(?:allergic to|allerg(?:y|ies) (?:to|is|are)|allerg(?:y|ies)\s*:|intolerant (?:to|of)|sensitive to|"
                   r"reaction to|react to)")
_AVOID_BEFORE = (r"(?:no|not|without|avoid|avoiding|exclude|excluding|except|zero|minus|bina|skip|free (?:of|from)|"
                 r"(?:any|every)thing but|other than|leave out|stay away from|"
                 r"nothing (?:with|containing|that has)|"
                 r"(?:can'?t|cannot|can not|don'?t|do not|never|won'?t)(?: really)? "
                 r"(?:want to eat|have|eat|take|tolerate|digest|want|like|add|include|put|use)|hate|dislike|not a fan of)")
_ALLERGY_AFTER = (r"(?:[- ]?free\b|[- ]allerg(?:y|ies|ic)\b|[- ]intoleran(?:t|ce)\b|[- ]sensitiv(?:e|ity)\b|"
                  r" makes? me (?:sick|ill|unwell)\b| (?:se )?(?:allergy|nahi|nahin|mat)\b)")
_NOT_ALLERGIC = re.compile(rf"\b(?:not|no longer) allergic to(?: any)? \w+|\bno {_ALLERGEN_WORD} allerg(?:y|ies)\b"
                           r"|\bno allerg(?:y|ies)\b(?: to \w+)?")
_VEG = re.compile(r"\b(vegetarian|pure veg|i am veg|i'?m veg|veg only|only veg|shakahari)\b")
_NOT_VEG = re.compile(r"\bnon[- ]?veg(?:etarian)?\b|\bnot (?:a |pure )?veg(?:etarian)?\b")
_VEGAN = re.compile(r"(?<!not )(?<!not a )\b(vegan|plant[- ]based)\b")

# Common foods the catalog does not have. Words that are in the catalog are ignored, so this stays safe if it grows.
_OFF_MENU = re.compile(
    r"\b(pizzas?|burgers?|sushi|pastas?|spaghetti|lasagn[ae]|ramen|momos?|dumplings?|shawarmas?|sandwich(?:es)?|tacos?|"
    r"burritos?|nachos|kebabs?|kababs?|samosas?|naans?|rotis?|chapatis?|kulchas?|pakoras?|bhajiyas?|poha|uttapams?|"
    r"pongal|appams?|fries|steaks?|soups?|pancakes?|waffles?|do(?:ugh)?nuts?|cakes?|pastr(?:y|ies)|cookies?|"
    r"ice[- ]?creams?|kulfis?|jalebis?|halwa|kheer|laddus?|barfis?|lassis?|coffee|tea|chai|juices?|milkshakes?|"
    r"haleem|korma|vindaloo|rajma|spring rolls?|falafels?|hummus|croissants?|bagels?|hot dogs?|risotto|pad thai)\b")


@lru_cache(maxsize=4)
def _avoid_patterns(dish_words: frozenset) -> tuple[re.Pattern, re.Pattern, re.Pattern]:
    """(allergy + foods, avoid + foods, foods + allergy). Each `foods` group is a list such as 'eggs, milk or nuts'."""
    dish = r"(?:" + "|".join(sorted(map(re.escape, dish_words), key=len, reverse=True)) + r")(?:e?s)?\b"
    allergen = rf"(?:{_ALLERGEN_WORD}|{_MEAT})\b"
    lead = r"(?:(?:any|the|all|to|no|with)\s+){0,2}"
    # "no dairy, egg biryani please": an allergen word that starts a dish name is not part of the list.
    more = (rf"(?:\s*(?:,|/|&|\band\b|\bor\b|\bnor\b|\baur\b|\bya\b)+\s*(?:(?:and|or)\s+)?{lead}{allergen}(?!\s+{dish})"
            rf"|\s+n?or\s+{lead}{dish}(?:\s+{dish})*)*")
    first = rf"{lead}(?:{allergen}|{dish}(?:\s+{dish})*)"
    return (re.compile(rf"\b{_ALLERGY_BEFORE}\s*(?P<foods>{first}{more})"),
            re.compile(rf"\b{_AVOID_BEFORE}\s+(?P<foods>{first}{more})"),
            re.compile(rf"\b(?P<foods>{allergen}{more}){_ALLERGY_AFTER}"))


def _read_avoided_foods(p: "Parsed", t: str, dish_words: frozenset) -> str:
    """Fill p.allergens, p.avoid, p.avoid_always and p.diet from "no X", "allergic to X, Y and Z", "X makes me sick"...
    Returns the text without those phrases."""
    t = _NOT_ALLERGIC.sub(" ; ", t)
    found: list[str] = []

    def read(foods: str, allergy: bool) -> None:
        avoid = p.avoid_always if allergy else p.avoid
        for part in re.split(r",|/|&|\b(?:and|or|nor|aur|ya)\b", foods):
            part = re.sub(r"^\s*(?:(?:any|the|all|to|no|with)\s+)*", "", part).strip()
            if not part:
                continue
            if re.fullmatch(_MEAT, part):
                p.diet = "veg"
            elif re.fullmatch(_ALLERGEN_WORD, part):
                found.append(part)
                if part == "seafood":  # the shellfish label does not cover fish
                    avoid.append("fish")
            elif allergy and part in ("paneer", "butter"):
                found.append(part)
            else:
                avoid.append(part)

    allergy_first, avoid_first, allergy_last = _avoid_patterns(dish_words)
    for rx, allergy in ((allergy_first, True), (allergy_last, True), (avoid_first, False)):
        for m in rx.finditer(t):
            read(m.group("foods"), allergy)
        t = rx.sub(" ; ", t)
    m = re.search(rf"\b{_ALLERGY_BEFORE}\s*([a-z]+)", t)
    if m:
        p.unchecked_allergy = m.group(1)
        t = t.replace(m.group(0), " ; ")
    if re.search(r"\b(celiac|coeliac)\b", t):
        found.append("gluten")
    if re.search(r"\beggless\b", t):
        found.append("egg")
    singular = [w if w in ("tree nuts", "nuts") else re.sub(r"(?<=[a-z]{2})s$", "", w) for w in found]
    p.allergens = normalize_allergens(["tree nut" if w == "treenut" else w for w in singular])
    return t


@dataclass
class Parsed:
    text: str
    affirm: bool = False
    deny: bool = False
    wants_track: bool = False
    wants_cancel: bool = False
    wants_cart: bool = False
    wants_usual: bool = False
    wants_clear: bool = False
    greeting: bool = False
    quantity: Optional[int] = None
    quantity_is_modifier: bool = False
    max_total: Optional[int] = None
    max_eta: Optional[int] = None
    spice: Optional[str] = None  # "hot" | "mild"
    less_spicy: bool = False
    more_spicy: bool = False
    allergens: list[str] = field(default_factory=list)
    avoid: list[str] = field(default_factory=list)  # dish words to leave out of this request ("no paneer")
    avoid_always: list[str] = field(default_factory=list)  # the same, stated as an allergy
    unchecked_allergy: Optional[str] = None  # an allergy the catalog has no label for ("sesame")
    off_menu: list[str] = field(default_factory=list)  # foods no restaurant sells ("pizza")
    diet: Optional[str] = None
    cuisine: Optional[str] = None
    category: Optional[str] = None
    dish_query: Optional[str] = None
    restaurant_query: Optional[str] = None
    swap_target: Optional[str] = None
    remove_target: Optional[str] = None
    add_more: bool = False
    recommend: bool = False
    order_words: bool = False

    @property
    def has_food_anchor(self) -> bool:
        return bool(self.cuisine or self.category or self.dish_query or self.restaurant_query or self.spice
                     or self.wants_usual or self.diet or self.allergens or self.max_total or self.max_eta
                     or self.avoid or self.avoid_always or self.off_menu)

    @property
    def is_modification(self) -> bool:
        return bool(self.quantity_is_modifier or self.swap_target or self.remove_target or self.add_more
                    or self.less_spicy or self.more_spicy)

    def summary(self) -> dict:
        keys = ["quantity", "max_total", "max_eta", "spice", "allergens", "diet", "cuisine", "category", "dish_query",
                "restaurant_query", "swap_target", "remove_target", "avoid", "avoid_always", "off_menu"]
        return {k: getattr(self, k) for k in keys if getattr(self, k) not in (None, [], False)}


@lru_cache(maxsize=1)
def catalog_vocab() -> tuple[frozenset, tuple]:
    """Dish words and restaurant names from the catalog (cached)."""
    with session_scope() as db:
        names = db.scalars(select(Dish.name).distinct()).all()
        rest = db.execute(select(Restaurant.id, Restaurant.name, Restaurant.city)).all()
    generic = {"combo", "large", "regular", "special", "veg", "coastal", "and", "with"}
    words = set()
    for n in names:
        for w in re.findall(r"[a-z]+", n.lower()):
            if w not in generic and len(w) > 2:
                words.add(w)
    return frozenset(words), tuple((r.id, r.name, r.city) for r in rest)


def _num(tok: str) -> Optional[int]:
    tok = tok.lower()
    if tok.isdigit():
        return int(tok)
    return NUMBER_WORDS.get(tok)


def _stem(w: str) -> str:
    for suf in ("ies", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)] + ("y" if suf == "ies" else "")
    return w


def parse(text: str) -> Parsed:
    raw = text.strip().replace("\u2019", "'")
    t = " " + re.sub(r"\s+", " ", raw.lower().replace("₹", " rs ").replace("rs.", "rs ")) + " "
    p = Parsed(text=raw)

    p.affirm = bool(AFFIRM.match(raw))
    p.deny = bool(DENY.match(raw)) and not p.affirm
    p.greeting = bool(re.match(r"^\s*(hi|hello|hey|namaste|hola|yo|good (morning|evening|afternoon))\b[\s!.]*$", raw, re.I))
    p.wants_track = bool(re.search(r"\b(track|where is|where's|status|kab aayega|kahan hai|how long|eta of my)\b", t))
    p.wants_cancel = bool(re.search(r"\bcancel\b", t)) and bool(re.search(r"\border\b|\bit\b|\bthat\b|\bmy\b", t)) \
        and not _DONT_CANCEL.search(t)
    p.wants_cart = bool(re.search(r"\b(show|view|what'?s in|see)\b.*\bcart\b|^\s*cart\s*$", t))
    p.wants_clear = bool(re.search(r"\b(clear|empty)\b.*\bcart\b", t))
    p.wants_usual = bool(re.search(r"\b(usual|same as (last|before)|repeat (my )?(last )?order|wahi|the regular)\b", t))
    p.order_words = bool(re.search(r"\b(order|get me|want|craving|hungry|bhook|khana|send|deliver|chahiye|mangwa|book)\b", t))
    p.recommend = bool(re.search(r"\b(recommend|suggest|whatever|your choice|best|popular|surprise)\b", t))

    # ---- money and time
    m = re.search(r"\b(?:under|below|less than|within|upto|up to|max(?:imum)?|budget(?: of| is)?|not more than|no more than)\s*(?:rs\s*)?(\d{2,6})\b", t) \
        or re.search(r"\b(?:rs\s*)?(\d{2,6})\s*(?:rs|rupees|inr)?\s*(?:ke andar|se kam|tak|ke neeche|or less|max)\b", t)
    if m and not re.match(r"\s*(min|mins|minutes)\b", t[m.end():]):
        p.max_total = int(m.group(1))
    m = re.search(r"\b(?:in|within|under|below|less than)\s*(\d{1,3})\s*(?:min|mins|minute|minutes)\b", t) \
        or re.search(r"\b(\d{1,3})\s*(?:min|mins|minute|minutes)\s*(?:mein|me|ke andar)\b", t)
    if m:
        p.max_eta = int(m.group(1))

    # ---- foods to avoid (the phrases are stripped so 'no egg' is not read as a dish)
    dish_words, restaurants = catalog_vocab()
    t = _read_avoided_foods(p, t, dish_words)

    # ---- diet
    if re.search(r"\bjain\b", t):
        p.diet = "jain"
    elif re.search(r"\b(eggetarian|egg ?only)\b", t):
        p.diet = "eggetarian"
    elif _VEG.search(_NOT_VEG.sub(" ", t)):
        p.diet = "veg"
    if _VEGAN.search(t):  # no vegan label in the catalog: vegetarian without dairy or egg
        p.diet = p.diet if p.diet == "jain" else "veg"
        p.allergens += [a for a in ("dairy", "egg") if a not in p.allergens]

    # ---- foods no Twiggy restaurant sells ("pizza"), read before spice so "hot dog" is not "hot"
    for m in _OFF_MENU.finditer(t):
        if not set(re.findall(r"[a-z]+", m.group(0))) & dish_words and m.group(0) not in p.off_menu:
            p.off_menu.append(m.group(0))
    for food in p.off_menu:
        t = t.replace(food, " ")

    # ---- spice
    if re.search(r"\b(less spicy|not spicy|not too spicy|nothing (?:too )?spicy|(?:don'?t|do not) (?:want|like) (?:anything |it )?(?:too )?spicy|non[- ]spicy|mild|less teekha|kam teekha|kam spicy|no spice)\b", t):
        p.spice = "mild"
        p.less_spicy = bool(re.search(r"\bless\b|\bkam\b", t))
    elif re.search(r"\b(more spicy|spicier|extra spicy)\b", t):
        p.spice = "hot"
        p.more_spicy = True
    elif re.search(r"\b(spicy|hot|teekha|tikha|fiery|chatpata)\b", t):
        p.spice = "hot"

    # ---- modifications
    m = re.search(rf"\b(?:make it|make that|make them|change (?:it|that|the quantity) to|instead make it|kar do|karo)\s+{_NUM}\b", t) \
        or re.fullmatch(rf"\s*{_NUM}\s*(?:of them|kar do|please|pls)?\s*", t)
    if m:
        n = _num(m.group(1))
        if n:
            p.quantity, p.quantity_is_modifier = n, True
    m = re.search(r"\b(?:swap|replace|change|switch)\s+(?:the\s+|my\s+)?([a-z ]+?)\s+(?:for|with|to)\b", t)
    if m:
        p.swap_target = m.group(1).strip()
    m = re.search(r"\b(?:remove|drop|delete|take out|hatao|hata do)\s+(?:the\s+|my\s+)?([a-z ]+?)\s*(?:from (?:the |my )?cart)?\s*$", t.strip() + " ")
    if m and not p.swap_target:
        p.remove_target = m.group(1).strip()
    p.add_more = bool(re.search(r"\b(also add|add (?:a|an|one|some)|and (?:a|an) .* too|as well|bhi)\b", t))

    # ---- quantity for a new request
    if p.quantity is None:
        m = re.search(rf"\bfor\s+{_NUM}\s*(?:people|persons|of us|log)?\b", t) or re.search(rf"\b{_NUM}\s+(?:plates?|portions?|servings?|x)\b", t)
        if m and _num(m.group(1)):
            p.quantity = _num(m.group(1))
        else:
            m = re.search(r"\b(\d{1,3})\s+([a-z]+)", t)
            if m and m.group(2) not in ("min", "mins", "minute", "minutes", "rs", "rupees", "km") and int(m.group(1)) <= 50:
                p.quantity = int(m.group(1))
            else:
                m = re.search(r"\b(two|three|four|five|six|seven|eight|nine|ten|dus|das|teen)\s+[a-z]+", t)
                if m:
                    p.quantity = NUMBER_WORDS[m.group(1)]

    # ---- restaurant
    m = re.search(r"\bfrom\s+([a-z][a-z' ]+?\s*\d*)\s*(?:,|\.|$|\bwhatever\b|\band\b|\bplease\b|\bfor\b)", t.strip() + " ")
    if m:
        p.restaurant_query = m.group(1).strip()
    else:
        for rid, name, _city in restaurants:
            if re.search(r"\b" + re.escape(name.lower()) + r"\b", t):
                p.restaurant_query = name.lower()
                break

    # ---- cuisine, category, dish words
    for key, val in sorted(CUISINES.items(), key=lambda kv: -len(kv[0])):
        if re.search(r"\b" + re.escape(key) + r"\b", t):
            p.cuisine = val
            break
    for key, val in CATEGORIES.items():
        if re.search(r"\b" + re.escape(key) + r"\b", t):
            p.category = val
            break
    target_words = set((p.swap_target or "").split()) | set((p.remove_target or "").split())
    rq_words = set((p.restaurant_query or "").split())
    tokens = []
    for w in re.findall(r"[a-z]+", t):
        sw = _stem(w)
        if (w in dish_words or sw in dish_words) and w not in target_words and w not in rq_words and sw not in tokens:
            tokens.append(sw if sw in dish_words else w)
    if tokens:
        p.dish_query = " ".join(tokens)
    return p
