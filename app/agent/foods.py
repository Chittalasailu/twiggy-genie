"""Foods the user must not or does not want to get, read from a chat message.

"no dairy or nuts", "allergic to X", "X se allergy hai", "I'm vegan", "we are veg", "no paneer". When a message talks
about an allergy in words these patterns don't know, every allergen named in it counts, and if there is none Genie
asks which food it is instead of guessing.
"""
from __future__ import annotations

import re
from functools import lru_cache

from ..guardrails import normalize_allergens

_ALLERGEN = (r"(?:peanuts?|groundnuts?|m(?:oo|u)ng(?:f|ph)ali|tree ?nuts?|nuts?|cashews?|almonds?|pistachios?|walnuts?|kaju|"
             r"badam|dairy|milk|doodh|dudh|dahi|curd|yogh?urt|lactose|cheese|ghee|cream|gluten|wheat|maida|soy|soya|tofu|"
             r"eggs?|anda|shellfish|prawns?|shrimps?|jhinga|crabs?|lobsters?|seafood)(?: products?| items?)?")
_MEAT = r"(?:meat|non[- ]?veg|mansahari)"
_ALLERGY_BEFORE = (r"(?:allergic to|allerg(?:y|ies) (?:to|is|are)|allerg(?:y|ies)\s*:|intolerant (?:to|of)|sensitive to|"
                   r"reaction to|react to)")
_AVOID_BEFORE = (r"(?:no|not|without|avoid|avoiding|exclude|excluding|except|zero|minus|bina|skip|free (?:of|from)|"
                 r"(?:any|every)thing but|other than|leave out|stay away from|"
                 r"nothing (?:with|containing|that has)|"
                 r"(?:can'?t|cannot|can not|don'?t|do not|doesn'?t|does not|never|won'?t)(?: really)? "
                 r"(?:want to eat|have|eat|take|do|handle|tolerate|digest|want|like|add|include|put|use)|"
                 r"hate|dislike|not a fan of)")
_ALLERGY_AFTER = (r"(?:[- ]?free\b|[- ]allerg(?:y|ies|ic)\b|[- ]intoleran(?:t|ce)\b|[- ]sensitiv(?:e|ity)\b|"
                  r" makes? me (?:sick|ill|unwell)\b| (?:se )?(?:allergy|nahi|nahin|mat)\b)")
_NOT_ALLERGIC = re.compile(rf"\b(?:not|no longer) allergic to(?: any)? \w+|\bno {_ALLERGEN} allerg(?:y|ies)\b"
                           r"|\bno allerg(?:y|ies)\b(?: to \w+)?")
_ALLERGY_HINT = re.compile(r"\bal+er+g(?!en)|\brash\b|\bhives\b|\banaphyla|\breaction\b|\bkill me\b|\bswell")
_ANY_ALLERGEN = re.compile(rf"\b(?:{_ALLERGEN}|paneer|butter)\b")

_UNLABELLED = re.compile(r"\b(sesame|til|mustard|sarson|mushrooms?|corn|coconut|onions?|garlic|tomato(?:es)?|celery|lupin|"
                         r"msg|sulphites?|sulfites?|food colou?r(?:ing)?)\b")

_OTHER_PERSON = re.compile(r"\b(?:my|our) (?:friend|wife|husband|partner|mother|mom|mum|father|dad|brother|sister|son|"
                           r"daughter|kid|guest|colleague|boss|roommate|girlfriend|boyfriend)s?\b|\b(?:he|she) is\b|\bthey are\b")
_EATS_EGGS = re.compile(r"\b(?:eat|eats|have|having) eggs?\b|\beggs? (?:is|are) (?:ok|okay|fine)\b")
_VEG_PERSON = re.compile(r"\b(?:vegetarian|shakahari|pure veg|(?:i|we)(?:'m| am|'re| are)(?: \w+)? veg(?:gie)?|veg only|"
                         r"only veg|strictly veg|sirf veg|veg h(?:u|oo|oon|un|ain))\b")
_VEG = re.compile(r"\bveg(?:gie)?\b")
_NOT_VEG = re.compile(r"\bnon[- ]?veg(?:etarian)?\b|\bnot (?:a |pure )?veg(?:etarian)?\b")
_VEGAN = re.compile(r"(?<!not )(?<!not a )\b(vegan|plant[- ]based)\b")

# Common foods the catalog does not have. Words that are in the catalog are ignored, so this stays safe if it grows.
_OFF_MENU = re.compile(
    r"\b(pizzas?|burgers?|sushi|pastas?|spaghetti|lasagn[ae]|ramen|momos?|dumplings?|shawarmas?|sandwich(?:es)?|tacos?|"
    r"burritos?|nachos|kebabs?|kababs?|samosas?|naans?|rotis?|chapatis?|kulchas?|pakoras?|bhajiyas?|poha|uttapams?|"
    r"pongal|appams?|fries|steaks?|soups?|pancakes?|waffles?|do(?:ugh)?nuts?|cakes?|pastr(?:y|ies)|cookies?|"
    r"ice[- ]?creams?|kulfis?|jalebis?|halwa|kheer|laddus?|barfis?|lassis?|coffee|tea|chai|juices?|milkshakes?|"
    r"haleem|korma|vindaloo|rajma|spring rolls?|falafels?|hummus|croissants?|bagels?|hot dogs?|risotto|pad thai|"
    r"coke|coca[- ]?cola|pepsi|sprite|soda|cold ?drinks?|soft drinks?|beer|water)\b")
_NO_ONION_GARLIC = re.compile(r"\b(?:no|without|bina)\s+(?:onions?|pyaaz)\b.{0,12}\b(?:garlic|lehsun)\b"
                              r"|\b(?:no|without|bina)\s+(?:garlic|lehsun)\b.{0,12}\b(?:onions?|pyaaz)\b")
_CUSTOM = re.compile(r"\b(?:no|without|extra|less|skip the|bina)\s+((?:onions?|garlic|pyaaz|lehsun|sugar|salt|ice|oil|sambar|gravy|"
                     r"chutney|coriander|tomato(?:es)?|mayo|sauce|cutlery)(?:\s*(?:,|or|and|no|&)\s*(?:onions?|garlic))*)\b")


def asks_about_labels(t: str) -> bool:
    """A question about the dish ("is it gluten free?"), with nothing said about the person."""
    return not _ALLERGY_HINT.search(t) and not re.search(r"\b(?:i|i'm|we|we're|my|me|our)\b", t)


def read_label_question(p, t: str) -> str:
    p.asked_allergens = normalize_allergens(re.sub(r" (?:products?|items?)$", "", w) for w in _ANY_ALLERGEN.findall(t))
    return _ANY_ALLERGEN.sub(" ; ", t)


@lru_cache(maxsize=4)
def _avoid_patterns(dish_words: frozenset) -> tuple[re.Pattern, re.Pattern, re.Pattern]:
    """(allergy + foods, avoid + foods, foods + allergy). Each `foods` group is a list such as 'eggs, milk or nuts'."""
    dish = r"(?:" + "|".join(sorted(map(re.escape, dish_words), key=len, reverse=True)) + r")(?:e?s)?\b"
    allergen = rf"(?:{_ALLERGEN}|{_MEAT})\b"
    lead = r"(?:(?:any|the|all|both|to|no|with)\s+){0,2}"
    # "no dairy, egg biryani please": an allergen word that starts a dish name is not part of the list.
    more = (rf"(?:\s*(?:,|/|&|\band\b|\bor\b|\bnor\b|\baur\b|\bya\b)+\s*(?:(?:and|or)\s+)?{lead}{allergen}(?!\s+{dish})"
            rf"|\s+n?or\s+{lead}{dish}(?:\s+{dish})*)*")
    first = rf"{lead}(?:{allergen}|{dish}(?:\s+{dish})*)"
    return (re.compile(rf"\b{_ALLERGY_BEFORE}\s*(?P<foods>{first}{more})"),
            re.compile(rf"\b{_AVOID_BEFORE}\s+(?P<foods>{first}{more})"),
            re.compile(rf"\b(?P<foods>{allergen}{more}){_ALLERGY_AFTER}"))


def read_avoided_foods(p, t: str, dish_words: frozenset) -> str:
    """Fill p.allergens, p.avoid, p.avoid_always, p.unchecked_allergy and p.allergy_unclear.
    Returns the text without those phrases, so "no egg" is not read as a dish."""
    denied = bool(_NOT_ALLERGIC.search(t))
    t = _NOT_ALLERGIC.sub(" ; ", t)
    found: list[str] = []

    def read(foods: str, allergy: bool) -> None:
        avoid = p.avoid_always if allergy else p.avoid
        for part in re.split(r",|/|&|\b(?:and|or|nor|aur|ya)\b", foods):
            part = re.sub(r"^\s*(?:(?:any|the|all|both|to|no|with)\s+)*", "", part).strip()
            part = re.sub(r" (?:products?|items?)$", "", part)
            if not part:
                continue
            if re.fullmatch(_MEAT, part):
                p.diet = "veg"
            elif re.fullmatch(_ALLERGEN, part) or (allergy and part in ("paneer", "butter")):
                found.append(part)
                if part == "seafood":  # the shellfish label does not cover fish
                    avoid.append("fish")
            else:
                avoid.append(part)

    whole = t
    allergy_first, avoid_first, allergy_last = _avoid_patterns(dish_words)
    for rx, allergy in ((allergy_first, True), (allergy_last, True), (avoid_first, False)):
        for m in rx.finditer(t):
            read(m.group("foods"), allergy)
        t = rx.sub(" ; ", t)
    if re.search(r"\b(celiac|coeliac)\b", t):
        found.append("gluten")
    if re.search(r"\beggless\b", t):
        found.append("egg")
    unlabelled = _UNLABELLED.findall(t) if _ALLERGY_HINT.search(whole) else []
    if unlabelled:  # "allergic to peanuts and sesame": the sesame must not get lost
        p.unchecked_allergy = " or ".join(dict.fromkeys(unlabelled))
        t = _UNLABELLED.sub(" ; ", t)
    elif _ALLERGY_HINT.search(whole) and not (found or p.avoid_always):
        m = re.search(rf"\b{_ALLERGY_BEFORE}\s*(?:(?:an?|the)\s+)?"
                      r"(?!(?:it|this|that|these|those|something|some|any|in|is|are|and|or|i|me|my|what|which|not)\b)([a-z]+)", t)
        named = _ANY_ALLERGEN.findall(whole)
        if named:  # "is there dairy in it? I'm allergic", "paneer se allergy hai"
            found += [re.sub(r" (?:products?|items?)$", "", w) for w in named]
            t = _ANY_ALLERGEN.sub(" ; ", t)
        elif m:
            p.unchecked_allergy = m.group(1)
            t = t.replace(m.group(0), " ; ")
        elif not denied:
            p.allergy_unclear = True
    p.allergens = normalize_allergens(found)
    m = _NO_ONION_GARLIC.search(t)
    if m:  # that is what the Jain-friendly label means
        p.request_diet, p.no_onion_garlic = "jain", True
        t = t.replace(m.group(0), " ; ")
    m = _CUSTOM.search(t)
    if m:
        p.custom = m.group(0).strip()
        t = t.replace(m.group(0), " ; ")
    return t


def read_diet(p, t: str) -> None:
    """p.diet holds for the whole chat ("I'm vegetarian"); p.request_diet only for this request ("veg biryani")."""
    veg_text = _NOT_VEG.sub(" ", t)
    diet = p.diet
    if re.search(r"\bjain\b", t):
        diet = "jain"
    elif re.search(r"\b(eggetarian|egg ?only)\b", t) or (_VEG_PERSON.search(veg_text) and _EATS_EGGS.search(t)):
        diet = "eggetarian"
    elif _VEG_PERSON.search(veg_text):
        diet = "veg"
    if _VEGAN.search(t):  # no vegan label in the catalog: vegetarian without dairy or egg
        diet = "jain" if diet == "jain" else "veg"
        p.allergens += [a for a in ("dairy", "egg") if a not in p.allergens]
    p.diet = diet
    # In "1 veg biryani and 2 chicken biryani" it is part of a dish name and not a rule for the order.
    if _VEG.search(veg_text) and not re.search(r"\b(?:chicken|mutton|lamb|fish|prawns?|egg|keema)\b", veg_text):
        p.request_diet = p.request_diet or "veg"
    if diet and _OTHER_PERSON.search(t):  # "my friend is Jain, add something for them"
        p.diet, p.request_diet = None, diet


def read_off_menu(p, t: str, dish_words: frozenset) -> str:
    """Foods no Twiggy restaurant sells ("pizza"). Runs before spice, so "hot dog" is not "hot"."""
    for m in _OFF_MENU.finditer(t):
        removing = re.search(r"\b(?:remove|delete|drop)\s+(?:the\s+)?$", t[:m.start()])
        if not removing and not set(re.findall(r"[a-z]+", m.group(0))) & dish_words and m.group(0) not in p.off_menu:
            p.off_menu.append(m.group(0))
    for food in p.off_menu:
        t = t.replace(food, " ")
    return t
