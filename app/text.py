"""Word matching shared by search and the chat parser: plurals and common spellings of Indian dishes."""
from __future__ import annotations

import re

_SPELLINGS = {
    "biriyani": "biryani", "briyani": "biryani", "biriani": "biryani", "biryanis": "biryani", "panner": "paneer",
    "panneer": "paneer", "idly": "idli", "idlis": "idli", "dosai": "dosa", "dosas": "dosa", "vadai": "vada",
    "wada": "vada", "puchka": "pani puri", "golgappa": "pani puri", "golgappe": "pani puri", "panipuri": "pani puri",
    "vadapav": "vada pav", "pavbhaji": "pav bhaji", "bhelpuri": "bhel puri", "schezuan": "schezwan",
    "szechuan": "schezwan", "makhni": "makhani", "noodle": "noodles", "khichri": "khichdi",
}
_SPELLING_RE = re.compile(r"\b(" + "|".join(sorted(_SPELLINGS, key=len, reverse=True)) + r")\b")


def fix_spelling(text: str) -> str:
    """Lower-case text with common alternative spellings mapped to the ones the menus use."""
    return _SPELLING_RE.sub(lambda m: _SPELLINGS[m.group(1)], text.lower())


def stem(word: str) -> str:
    """Same stem for singular and plural: noodle(s), dish(es), brownie(s), curry/curries. A matching key, not a word."""
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        word = word[:-1]
    if len(word) > 3 and word.endswith("ie"):
        return word[:-2] + "y"
    if len(word) > 3 and word.endswith("e"):
        return word[:-1]
    return word


def words(text: str | None) -> set[str]:
    return {stem(w) for w in re.findall(r"[a-z]+", fix_spelling(text or ""))}
