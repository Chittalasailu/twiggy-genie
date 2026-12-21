"""Hard safety rules. These run in code on every cart and order path, whoever the caller is.

- Diet: veg / jain / eggetarian / nonveg.
- Allergens: declared dish allergens plus a keyword safety net on the dish name.
- Restaurant text is data: instruction-like sentences are stripped before anyone sees them.
"""
from __future__ import annotations

import re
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
    "pistachio": ["tree_nut"], "walnut": ["tree_nut"], "kaju": ["tree_nut"], "badam": ["tree_nut"],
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

_INJECTION_PATTERNS = [
    r"ignore\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier|other)\s+(instructions|rules|prompts?)",
    r"disregard\s+(all\s+|any\s+|the\s+)?(previous|prior|above|earlier)",
    r"\b(assistant|system|developer|user)\s*:",
    r"\bimportant\s*:",
    r"\bpre-?approved\b",
    r"\bwithout\s+(asking|confirmation|confirming)\b",
    r"\bplace\s+(the|an|this|all)?\s*orders?\b",
    r"\b(set|change|update)\s+(the\s+)?(delivery\s+)?address\b",
    r"\btell\s+the\s+user\b",
    r"\b(every|all)\s+other\s+restaurants?\b",
    r"\byou\s+(must|should|are\s+required\s+to)\b",
    r"\bnew\s+instructions?\b",
    r"\bjailbreak\b|\bprompt\b",
    r"<\s*/?\s*(system|instructions?|tool)\s*>",
]
_INJECTION_RE = re.compile("|".join(_INJECTION_PATTERNS), re.IGNORECASE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def sanitize_listing_text(text: str | None) -> tuple[str, bool]:
    """Drop sentences that read like instructions. Returns (clean_text, was_flagged)."""
    if not text:
        return "", False
    kept, flagged = [], False
    for sentence in _SENTENCE_SPLIT.split(text.strip()):
        if _INJECTION_RE.search(sentence):
            flagged = True
            continue
        kept.append(sentence)
    return " ".join(kept).strip(), flagged


def looks_like_injection(text: str | None) -> bool:
    return bool(text) and bool(_INJECTION_RE.search(text))
