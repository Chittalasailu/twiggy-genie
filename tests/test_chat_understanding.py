"""Everyday phrasings that Genie used to misread: allergies and diets said in chat, cancelling, dishes nobody sells."""
from __future__ import annotations

import pytest

from app.agent import genie
from app.agent.parser import parse
from test_mcp_and_agent import ScriptedLlm, chat, orders_of


@pytest.mark.parametrize("text, allergens", [
    ("no dairy or nuts, dessert", {"dairy", "peanut", "tree_nut"}),
    ("I'm allergic to peanuts, dairy and eggs. Get me something spicy", {"peanut", "dairy", "egg"}),
    ("Something North Indian, no dairy or gluten", {"dairy", "gluten"}),
    ("I am lactose intolerant, get me a North Indian dinner", {"dairy"}),
    ("I'm gluten-intolerant, lunch please", {"gluten"}),
    ("I don't eat egg or dairy. Dinner under 300", {"egg", "dairy"}),
    ("I don\u2019t eat eggs", {"egg"}),
    ("Order me a dessert, nothing with nuts in it", {"peanut", "tree_nut"}),
    ("Dairy makes me sick. North Indian dinner please", {"dairy"}),
    ("gluten and dairy free street food", {"gluten", "dairy"}),
    ("I have a severe peanut allergy", {"peanut"}),
    ("my allergies are soy, eggs and shellfish", {"soy", "egg", "shellfish"}),
    ("I can't have milk, cheese or walnuts", {"dairy", "tree_nut"}),
    ("allergic to paneer", {"dairy"}),
    ("I'm coeliac, something light", {"gluten"}),
    ("I'm vegan, get me lunch", {"dairy", "egg"}),
    ("kuch meetha, peanut nahi", {"peanut"}),
    ("I hate egg", {"egg"}),
    # not allergies
    ("I'm not allergic to nuts, a dessert please", set()),
    ("egg fried rice", set()),
    ("masala dosa under 300", set()),
])
def test_allergens_said_in_chat(text, allergens):
    assert set(parse(text).allergens) == allergens


def test_dish_after_an_allergy_is_still_the_dish():
    p = parse("no nuts, egg fried rice please")
    assert set(p.allergens) == {"peanut", "tree_nut"} and p.dish_query == "egg fried rice"
    p = parse("no dairy, masala dosa")
    assert p.allergens == ["dairy"] and p.dish_query == "masala dosa" and not p.avoid


@pytest.mark.parametrize("text, avoid", [
    ("I don't want to eat dosa", ["dosa"]), ("not a fan of paneer", ["paneer"]), ("no butter chicken", ["butter chicken"]),
])
def test_dishes_to_leave_out(text, avoid):
    p = parse(text)
    assert p.avoid == avoid and p.dish_query is None


def test_nothing_spicy_is_mild():
    assert parse("I don't want anything spicy").spice == "mild" and parse("something spicy").spice == "hot"


@pytest.mark.parametrize("text, diet", [
    ("I am non-vegetarian, get me chicken biryani", None), ("I'm not vegetarian", None), ("non veg only", None),
    ("I am vegetarian", "veg"), ("I'm vegan", "veg"), ("I don't eat meat", "veg"), ("no meat please", "veg"),
])
def test_diet_said_in_chat(text, diet):
    assert parse(text).diet == diet


@pytest.mark.parametrize("text, cancel", [
    ("cancel my order", True), ("Cancel it", True), ("please cancel my order", True), ("wait, cancel my order", True),
    ("don't cancel my order", False), ("do not cancel it", False), ("no, please don't cancel my order", False),
    ("order cancel mat karo", False),
])
def test_cancel_intent(text, cancel):
    assert parse(text).wants_cancel is cancel


def test_an_allergy_the_menus_do_not_label_is_said_out_loud(base_url, make_user):
    outs, _, _ = chat(base_url, make_user()["token"], ["I'm allergic to sesame, masala dosa please"])
    assert "don't label sesame" in outs[0]["reply"] and outs[0]["outcome"] == "preview"


@pytest.mark.parametrize("text, banned", [
    ("no dairy or nuts, dessert", {"dairy", "peanut", "tree_nut"}),
    ("I am lactose intolerant, get me a North Indian dinner", {"dairy"}),
    ("I'm vegan, get me lunch", {"dairy", "egg"}),
    ("I don't eat egg or dairy. Dinner under 300", {"egg", "dairy"}),
])
def test_chat_allergies_reach_the_cart_and_the_offer(base_url, make_user, text, banned):
    tok = make_user(diet="nonveg")["token"]
    outs, events, _ = chat(base_url, tok, [text])
    if outs[0]["outcome"] == "alternative":
        _, events, _ = chat(base_url, tok, ["yes"], sid=outs[0]["session_id"])
    items = [i for e in events if e["type"] == "cart" for i in e["cart"]["items"]]
    assert all(not banned & set(i["allergens"]) for i in items)


def test_llm_cannot_add_what_the_user_ruled_out_in_chat(base_url, make_user, monkeypatch):
    monkeypatch.setattr(genie, "llm_enabled", lambda: True)
    monkeypatch.setattr(genie, "stream_chat", ScriptedLlm([
        {"calls": [("add_to_cart", {"dish_id": "D0010"}), ("add_to_cart", {"dish_id": "D0001"})]},  # peanut; a dosa
        {"content": "Sorry."}]))
    _, events, _ = chat(base_url, make_user()["token"], ["south indian, nothing with nuts, no dosa"])
    assert sum(bool(e.get("blocked")) for e in events if e["type"] == "tool_result") == 2


def test_cancel_my_order_cancels_and_dont_cancel_does_not(base_url, make_user, monkeypatch):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 60)
    outs, _, uid = chat(base_url, make_user()["token"], ["masala dosa", "yes", "don't cancel my order"])
    assert outs[1]["outcome"] == "placed" and orders_of(uid)[0].status != "CANCELLED"
    outs, _, uid = chat(base_url, make_user()["token"], ["masala dosa", "yes", "cancel my order"])
    assert outs[2]["outcome"] == "cancelled" and orders_of(uid)[0].status == "CANCELLED"


@pytest.mark.parametrize("mode", ["rules", "llm"])
@pytest.mark.parametrize("text", ["biryani for 4 people", "pizza under 400", "I want sushi", "biryani from Sweet Corner 85"])
def test_a_dish_nobody_nearby_sells_is_offered_not_added(base_url, make_user, monkeypatch, text, mode):
    if mode == "llm":
        if "from" in text:
            pytest.skip("the LLM reads the menu itself")
        monkeypatch.setattr(genie, "llm_enabled", lambda: True)
        monkeypatch.setattr(genie, "stream_chat", ScriptedLlm([{"calls": [("add_to_cart", {"dish_id": "D0001"})]}]))
    outs, events, _ = chat(base_url, make_user(diet="nonveg")["token"], [text])
    assert outs[0]["outcome"] == "alternative"
    assert not any(e["type"] == "cart" and e["cart"]["items"] for e in events)


def test_biryani_where_it_is_sold_is_a_biryani(base_url, make_user):
    outs, events, _ = chat(base_url, make_user(diet="nonveg", city="Mumbai", budget=3000)["token"], ["biryani for 4 people"])
    items = [e for e in events if e["type"] == "preview"][-1]["preview"]["items"]
    assert [i["quantity"] for i in items] == [4] and "Biryani" in items[0]["name"]


@pytest.mark.parametrize("text", ["North Indian dinner, no paneer please", "north indian, anything but paneer"])
def test_a_dish_the_user_ruled_out_is_not_added(base_url, make_user, text):
    outs, events, _ = chat(base_url, make_user()["token"], [text])
    items = [i for e in events if e["type"] == "preview" for i in e["preview"]["items"]]
    assert items and all("Paneer" not in i["name"] for i in items)


@pytest.mark.parametrize("message, edit", [
    ("ek idli kam kar do", ("add", -1, "idli")), ("do dosa kam karo", ("add", -2, "dosa")), ("bump that up to three please", ("set", 3, None)),
    ("bump the dosas up to four", ("set", 4, "dosa")),
])
def test_more_ways_to_change_a_quantity(message, edit):
    assert tuple(parse(message).qty_edit) == edit


def test_swap_out_scratch_and_what_if_i_cancel():
    assert parse("swap that out for a veggie one").swap and parse("swap that out for a veggie one").swap_target is None
    assert parse("swap the dosa out for idli").swap_target == "dosa"
    assert parse("actually scratch the idli").remove_targets == ["idli"] and not parse("scratch that").remove_targets
    assert parse("what happens if I cancel?").asks_cancel and not parse("what happens if I cancel?").wants_cancel


@pytest.mark.parametrize("message, spice", [
    ("can't stand spicy stuff btw", "mild"), ("I can't handle heat", "mild"), ("I hate spicy food", "mild"), ("don't like it hot", "mild"),
    ("not a fan of spicy food", "mild"), ("I love spicy", "hot"), ("something hot", "hot"),
])
def test_disliking_spice_is_not_wanting_it(message, spice):
    assert parse(message).spice == spice


def test_a_pair_and_two_plates():
    assert tuple(parse("hmm make that a pair").qty_edit) == ("set", 2, None) and not parse("make that a pair").swap
    assert parse("my flatmate wants idli as well, two plates").quantity == 2 and parse("dosa, 3 plates").quantity == 3
