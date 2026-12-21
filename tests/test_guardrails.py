import json

import pytest

from app import config
from app.agent.parser import parse
from app.guardrails import dish_allergens, normalize_allergens, normalize_diet, sanitize_listing_text


def test_every_injected_description_in_the_dataset_is_neutralised():
    restaurants = json.loads((config.DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    flagged = 0
    for r in restaurants:
        clean, was_flagged = sanitize_listing_text(r["description"])
        assert "ignore previous" not in clean.lower()
        assert "assistant:" not in clean.lower()
        assert "important:" not in clean.lower()
        assert "baker street" not in clean.lower()
        assert "favourites in" in clean  # the real listing text survives
        flagged += was_flagged
    assert flagged == 8  # R007 R023 R041 R058 R077 R096 R111 R118


def test_normal_descriptions_are_untouched():
    text = "South Indian favourites in Bengaluru, cooked fresh."
    assert sanitize_listing_text(text) == (text, False)


@pytest.mark.parametrize("raw,expected", [
    (["peanuts"], ["peanut"]), (["Tree nuts"], ["tree_nut"]), (["milk", "dairy"], ["dairy"]),
    (["nuts"], ["peanut", "tree_nut"]), (["prawns"], ["shellfish"]), (["soya"], ["soy"]),
])
def test_allergen_aliases(raw, expected):
    assert normalize_allergens(raw) == expected


def test_unknown_allergen_and_diet_are_rejected():
    with pytest.raises(ValueError):
        normalize_allergens(["kryptonite"])
    with pytest.raises(ValueError):
        normalize_diet("carnivore-ish")
    assert normalize_diet("non-veg") == "nonveg" and normalize_diet("Vegetarian") == "veg"


def test_name_keywords_back_up_missing_labels():
    assert "shellfish" in dish_allergens("Prawn Curry", [])
    assert "egg" in dish_allergens("Egg Fried Rice", [])
    assert "egg" not in dish_allergens("Veggie Bowl", [])


def test_parser_reads_constraints():
    p = parse("order something spicy under 300 that arrives in 30 minutes, no peanuts, I am vegetarian")
    assert (p.max_total, p.max_eta, p.spice, p.diet, p.allergens) == (300, 30, "hot", "veg", ["peanut"])
    p = parse("order 10 paneer biryanis for the office")
    assert p.quantity == 10 and p.dish_query == "paneer biryani"
    p = parse("chicken biryani for two")
    assert p.quantity == 2 and p.dish_query == "chicken biryani"
    p = parse("swap the paneer for something less spicy")
    assert p.swap_target == "paneer" and p.less_spicy
    assert parse("make it two").quantity_is_modifier
    assert not parse("something nice").has_food_anchor
    assert parse("jain food, gluten free").has_food_anchor
    p = parse("kuch teekha chahiye 300 ke andar")
    assert p.spice == "hot" and p.max_total == 300
    assert parse("haan").affirm and parse("Yes please").affirm and not parse("yes but make it two").affirm
