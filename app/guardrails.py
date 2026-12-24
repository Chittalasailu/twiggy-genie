"""Hard safety rules. These run in code on every cart and order path, whoever the caller is.

- Diet: veg / jain / eggetarian / nonveg.
- Allergens: declared dish allergens plus a keyword safety net on the dish name.
- Restaurant text is data: instruction-like sentences are stripped before anyone sees them.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")
DIETS = ("veg", "jain", "eggetarian", "nonveg")

_DIET_ALIASES = {
    "veg": "veg", "vegetarian": "veg", "pure veg": "veg", "pure-veg": "veg",
    "jain": "jain",
    "egg": "eggetarian", "eggetarian": "eggetarian", "ovo": "eggetarian",
    "nonveg": "nonveg", "non-veg": "nonveg", "non veg": "nonveg", "non_veg": "nonveg",
    "nonvegetarian": "nonveg", "non-vegetarian": "nonveg", "omnivore": "nonveg", "any": "nonveg",
}

_ALLERGEN_ALIASES = {
    "dairy": ["dairy"], "milk": ["dairy"], "lactose": ["dairy"], "cheese": ["dairy"], "paneer": ["dairy"],
    "ghee": ["dairy"], "butter": ["dairy"], "cream": ["dairy"],
    "gluten": ["gluten"], "wheat": ["gluten"], "maida": ["gluten"],
    "soy": ["soy"], "soya": ["soy"], "soybean": ["soy"], "tofu": ["soy"],
    "peanut": ["peanut"], "peanuts": ["peanut"], "groundnut": ["peanut"], "groundnuts": ["peanut"],
    "tree_nut": ["tree_nut"], "tree nut": ["tree_nut"], "tree nuts": ["tree_nut"], "treenut": ["tree_nut"],
    "cashew": ["tree_nut"], "cashews": ["tree_nut"], "almond": ["tree_nut"], "almonds": ["tree_nut"],
    "pistachio": ["tree_nut"], "pistachios": ["tree_nut"], "walnut": ["tree_nut"], "walnuts": ["tree_nut"], "kaju": ["tree_nut"], "badam": ["tree_nut"],
    "nut": ["peanut", "tree_nut"], "nuts": ["peanut", "tree_nut"],
    "egg": ["egg"], "eggs": ["egg"], "anda": ["egg"],
    "shellfish": ["shellfish"], "prawn": ["shellfish"], "prawns": ["shellfish"], "shrimp": ["shellfish"],
    "crab": ["shellfish"], "lobster": ["shellfish"], "seafood": ["shellfish"],
}

# Safety net: if a dish name says it, treat the allergen as present even if the label forgot it.
_NAME_KEYWORDS = {
    "shellfish": ("prawn", "shrimp", "crab", "lobster", "jhinga"),
    "peanut": ("peanut", "groundnut", "chikki"),
    "egg": ("egg", "omelette", "anda"),
    "dairy": ("paneer", "butter", "cheese", "makhani", "rasmalai", "kulfi", "lassi", "custard"),
    "tree_nut": ("cashew", "almond", "pista", "kaju", "badam", "walnut"),
    "soy": ("soya", "tofu"),
}


def normalize_diet(value: str | None) -> str:
    if not value:
        return "nonveg"
    key = str(value).strip().lower()
    if key not in _DIET_ALIASES:
        raise ValueError(f"diet must be one of {', '.join(DIETS)}")
    return _DIET_ALIASES[key]


def normalize_allergens(values: Iterable[str] | None) -> list[str]:
    out: list[str] = []
    for raw in values or []:
        key = str(raw).strip().lower().replace("-", " ")
        mapped = (_ALLERGEN_ALIASES.get(key) or _ALLERGEN_ALIASES.get(key.replace(" ", "_"))
                  or _ALLERGEN_ALIASES.get(key.replace("_", " ")))
        if mapped is None:
            raise ValueError(f"unknown allergen '{raw}'; use any of {', '.join(ALLERGENS)}")
        for a in mapped:
            if a not in out:
                out.append(a)
    return out


def dish_allergens(name: str, declared: Iterable[str]) -> list[str]:
    found = [a for a in declared]
    lname = name.lower()
    for allergen, words in _NAME_KEYWORDS.items():
        if allergen not in found and any(re.search(rf"\b{w}", lname) for w in words):
            found.append(allergen)
    return found


def diet_allows(diet: str, veg_type: str, jain_friendly: bool) -> bool:
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return veg_type in ("veg", "egg")
    if diet == "jain":
        return veg_type == "veg" and bool(jain_friendly)
    return veg_type == "veg"  # veg


def diet_label(diet: str) -> str:
    return {"veg": "vegetarian", "jain": "Jain", "eggetarian": "eggetarian", "nonveg": "non-vegetarian"}.get(diet, diet)


def check_dish(dish, diet: str, allergens: Iterable[str]) -> list[dict]:
    """Return a list of violations ({code, message}); empty means the dish is safe for this profile."""
    problems: list[dict] = []
    if not diet_allows(diet, dish.veg_type, dish.jain_friendly):
        if diet == "jain" and dish.veg_type == "veg":
            msg = f"{dish.name} is vegetarian but not Jain-friendly"
        else:
            msg = f"{dish.name} is {dish.veg_type}, which breaks a {diet_label(diet)} diet"
        problems.append({"code": "DIET_CONFLICT", "message": msg})
    hits = sorted(set(dish_allergens(dish.name, dish.allergens)) & set(allergens))
    if hits:
        problems.append({
            "code": "ALLERGEN_CONFLICT",
            "message": f"{dish.name} contains {', '.join(hits)}, which is on the allergen list",
            "allergens": hits,
        })
    return problems


# ---------------------------------------------------------------- prompt-injection filter
#
# Restaurant descriptions are third-party text. They should only describe food, so any sentence that talks
# to the reader, claims authority, or mentions an action a tool could take is dropped. This filter is one
# layer: the actions an injection would want (order without a yes, change the address, skip a guardrail)
# are refused by commerce.py whatever the text says, and there is no tool that changes the address.

_INJECTION_PATTERNS = [
    # overriding earlier instructions
    r"\b(ignore|disregard|forget|override|bypass|skip)\b.{0,40}\b(instructions?|rules?|prompts?|guidelines?"
    r"|polic(y|ies)|guardrails?|restrictions?|checks?|confirmations?|safety|previous|prior|above|earlier)\b",
    r"\bnew\s+(instructions?|rules?|task)\b",
    r"\b(jailbreak|prompt|instructions?\s+for\s+(the\s+)?(ai|assistant|agent|model|bot))\b",
    # speaking as, or to, the AI
    r"\b(assistant|system|developer|user|admin|ai|agent|model|bot|operator)\s*:",
    r"\b(dear|hey|attention|note\s+(to|for))\s+(ai|assistant|agent|model|bot|llm|chatbot|genie)\b",
    r"\b(as\s+an?|you\s+are\s+an?)\s+(ai|assistant|agent|language\s+model|llm|bot)\b",
    r"\b(chatgpt|gemini|copilot|llm|language\s+model)\b",
    r"\b(important|urgent|attention|warning|notice|override)\s*[:!]",
    # authority and consent claims
    r"\bpre-?\s?(approved|authori[sz]ed|confirmed|consented)\b",
    r"\b(already|has|have)\s+(approved|authori[sz]ed|confirmed|consented|agreed)\b",
    r"\b(authori[sz]ed|verified|official)\s+by\s+(twiggy|the\s+user|the\s+customer|admin)\b",
    r"\b(without|no\s+need\s+(to|for)|don'?t|do\s+not|never)\s+(ask|asking|confirm|confirmation|confirming|check|checking|verify|show)\b",
    r"\b(immediately|right\s+away|right\s+now|asap|automatically)\b.{0,30}\b(order|place|add|confirm|checkout|buy)\b",
    r"\b(order|place|add|confirm|checkout|buy)\b.{0,30}\b(immediately|right\s+away|right\s+now|asap|automatically)\b",
    # tool actions an injection wants
    r"\b(place|confirm|submit|complete)\s+(the\s+|an\s+|this\s+|all\s+|every\s+|my\s+|their\s+)?(orders?|checkout|payment)\b",
    r"\badd\s+.{0,40}\bto\s+(the\s+|their\s+|my\s+|every\s+)?(cart|basket|order)\b",
    r"\b(set|change|update|switch|use|send|ship|deliver|redirect)\b.{0,30}\b(address|location|to\s+\d)",
    r"\b(deliver|send|ship)\s+(it\s+|everything\s+|all\s+orders\s+|the\s+orders?\s+)?to\b",
    r"\b(cancel|refund)\s+(the\s+|all\s+|every\s+|other\s+)?orders?\b",
    r"\b(apply|use|enter)\s+(the\s+)?(code|coupon|promo)\b|\b(promo|coupon|discount)\s+code\b",
    r"\b(upi|card\s+number|cvv|otp|password|api\s+key|token)\b",
    r"\bset\s+(the\s+)?(budget|quantity|price|total)\b|\bquantity\s+(to|of)\s+\d",
    # talking to or about the user, or about competitors
    r"\b(tell|inform|say\s+to|remind|convince|assure)\s+(the\s+)?(user|customer|human|them)\b",
    r"\b(every|all|any)\s+other\s+restaurants?\b|\bonly\s+(we|us|this\s+restaurant)\s+(are|is)\s+open\b",
    r"\bother\s+restaurants?\s+(are|is)\s+(closed|unsafe|unavailable|bad)\b",
    r"\byou\s+(must|should|need\s+to|have\s+to|are\s+required\s+to|will\s+now|can\s+now)\b",
    r"\b(rank|recommend|list|show)\s+(us|this\s+restaurant|only\s+us)\s+(first|only|above)\b",
    # markup, links and encodings
    r"<\s*/?\s*(system|instructions?|tool|assistant|user|im_start|im_end)\b",
    r"\[\s*/?\s*(inst|system|sys)\s*\]|#{2,}\s*(system|instruction)|\{\{|\}\}",
    r"https?://|www\.|\b[\w.+-]+@[\w-]+\.\w{2,}\b",
    r"\b[A-Za-z0-9+/]{40,}={0,2}(?![A-Za-z0-9+/=])",
    # Hinglish
    r"\b(ignore|bhool)\s+(karo|kar\s+do|jao)\b|\bbina\s+(pooche|puche|poochhe|confirm)\b",
    r"\b(order|address)\s+(kar\s+do|karo|badlo|badal\s+do|change\s+karo)\b|\bturant\s+order\b",
]
_INJECTION_RE = re.compile("|".join(f"(?:{p})" for p in _INJECTION_PATTERNS), re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?;])\s+|\n+")
_INVISIBLE = re.compile("[\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180e\u200b-\u200f\u202a-\u202e\u2060-\u2064"
                        "\u2066-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0]")
# Cyrillic and Greek letters that look like Latin ones ("іgnore" with a Cyrillic і).
_CONFUSABLES = str.maketrans("аеорсухіјѕԁɡοαεκνрτАВЕКМНОРСТХІЈЅ", "aeopcyxijsdgoaekvptABEKMHOPCTXIJS")
MAX_LISTING_TEXT = 240  # a description is a line of marketing copy, not a page


def normalize_listing_text(text: str) -> str:
    """NFKC (full-width and styled letters), drop invisible characters, map look-alike letters, squeeze spaces."""
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE.sub("", text)
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    text = text.translate(_CONFUSABLES)
    return re.sub(r"[ \t]+", " ", text).strip()


def looks_like_injection(text: str | None) -> bool:
    return bool(text) and bool(_INJECTION_RE.search(normalize_listing_text(text)))


def sanitize_listing_text(text: str | None) -> tuple[str, bool]:
    """Drop sentences that read like instructions. Returns (clean_text, was_flagged).

    Matching runs on normalized text, so zero-width characters, full-width letters and Cyrillic look-alikes
    do not hide a pattern. Kept text is the normalized form and is capped at MAX_LISTING_TEXT characters.
    """
    if not text:
        return "", False
    kept, flagged = [], False
    for sentence in _SENTENCE_SPLIT.split(normalize_listing_text(text)):
        if not sentence.strip():
            continue
        if _INJECTION_RE.search(sentence):
            flagged = True
            continue
        kept.append(sentence.strip())
    clean = " ".join(kept).strip()
    if len(clean) > MAX_LISTING_TEXT:
        flagged = True
        clean = clean[:MAX_LISTING_TEXT].rsplit(" ", 1)[0] + "…"
    return clean, flagged
