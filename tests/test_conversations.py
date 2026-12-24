"""Whole conversations with Genie: what ends up in the cart, and what a "yes" is allowed to order."""
from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from app import commerce
from app.agent import genie
from app.agent.parser import parse
from app.db import session_scope
from app.models import User
from test_mcp_and_agent import ScriptedLlm, chat, orders_of


def talk(base_url, make_user, messages, **profile):
    """(what each message led to, {dish without its size: quantity} in the cart at the end, placed orders)."""
    profile = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000, **profile}
    outs, _, uid = chat(base_url, make_user(**profile)["token"], messages)
    with session_scope() as db:
        items = commerce.cart_out(db, db.get(User, uid)).items
    return outs, {i.name.split(" (")[0]: i.quantity for i in items}, orders_of(uid)


@pytest.mark.parametrize("question, answer", [
    ("is there onion in it?", "Medu Vada"), ("how much is it?", "₹341"), ("how long will it take?", "23 minutes"),
    ("is it spicy?", "spice level"), ("is it vegetarian?", "vegetarian"), ("where will it be delivered?", "Test address"),
    ("what's in my cart?", "empty"), ("thanks", "welcome"),
])
def test_a_question_keeps_what_genie_offered(base_url, make_user, question, answer):
    outs, cart, orders = talk(base_url, make_user, ["pizza", question, "ok go ahead"], diet="veg", allergens=["peanut"])
    assert answer in outs[1]["reply"] and "Should I add" in outs[1]["reply"]
    assert outs[2]["outcome"] == "preview" and cart == {"Medu Vada": 1} and not orders


@pytest.mark.parametrize("messages", [["masala dosa for later"], ["masala dosa", "schedule this for later"], ["masala dosa for 8 pm"]])
def test_orders_for_later_are_not_silently_placed_now(base_url, make_user, messages):
    outs, cart, _ = talk(base_url, make_user, messages)
    assert "can't schedule" in outs[-1]["reply"] and cart == {"Masala Dosa": 1}


@pytest.mark.parametrize("question", ["is it gluten free?", "does it have gluten?"])
def test_label_answers_cannot_be_read_as_safe(base_url, make_user, question):
    outs, _, _ = talk(base_url, make_user, ["pav bhaji", question])
    assert "contains gluten" in outs[1]["reply"] and "yes, " not in outs[1]["reply"].lower()


def test_a_question_about_a_listed_dish_does_not_add_it(base_url, make_user):
    talking = ["what do you have for dessert?", "is the second one spicy?", "does the first one have nuts?"]
    outs, cart, _ = talk(base_url, make_user, talking)
    assert "spice level" in outs[1]["reply"] and "Rasmalai" in outs[2]["reply"] and not cart
    assert talk(base_url, make_user, [*talking, "the first one"])[1] == {"Rasmalai": 1}


def test_a_question_is_about_the_offer_and_not_the_cart(base_url, make_user):
    outs, cart, _ = talk(base_url, make_user, ["masala dosa", "pizza too", "is it spicy?", "yes"], diet="veg")
    assert "Medu Vada" in outs[2]["reply"] and cart == {"Masala Dosa": 1, "Medu Vada": 1}


@pytest.mark.parametrize("messages, statuses", [
    (["masala dosa", "cancel everything"], []),
    (["masala dosa", "no wait", "cancel everything"], []),
    (["masala dosa", "no", "cancel my order"], []),
    (["masala dosa", "yes", "idli sambar", "cancel everything"], ["CANCELLED"]),
])
def test_cancel_everything_empties_the_cart(base_url, make_user, monkeypatch, messages, statuses):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 60)  # the order must not reach the kitchen first
    outs, cart, orders = talk(base_url, make_user, messages)
    assert not cart and "emptied your cart" in outs[-1]["reply"] and [o.status for o in orders] == statuses


@pytest.mark.parametrize("messages, cart", [
    (["masala dosa", "make the dosa three"], {"Masala Dosa": 3}),
    (["masala dosa", "one more"], {"Masala Dosa": 2}),
    (["masala dosa", "make it to"], {"Masala Dosa": 2}),  # how speech recognition writes "make it two"
    (["Tu masala dosa"], {"Masala Dosa": 2}),
    (["masala dosa", "add to more"], {"Masala Dosa": 3}),
    (["masala dosa", "make it for"], {"Masala Dosa": 4}),
    (["masala dosa", "and to idli"], {"Masala Dosa": 1, "Idli Sambar": 2}),
    (["masala dosa", "add an idli to my order"], {"Masala Dosa": 1, "Idli Sambar": 1}),
    (["masala dosa for two", "double it"], {"Masala Dosa": 4}),
    (["3 masala dosa", "actually just one"], {"Masala Dosa": 1}),
    (["3 masala dosa", "remove one dosa"], {"Masala Dosa": 2}),
    (["masala dosa", "2 masala dosa"], {"Masala Dosa": 2}),
    (["ek masala dosa chahiye", "do kar do"], {"Masala Dosa": 2}),
    (["masala dosa", "do idli bhi add karo"], {"Masala Dosa": 1, "Idli Sambar": 2}),
    (["masala dosa", "add one more and also an idli"], {"Masala Dosa": 2, "Idli Sambar": 1}),
    (["masala dosa", "also add an idli", "make both two"], {"Masala Dosa": 2, "Idli Sambar": 2}),
    (["2 masala dosa and 1 idli"], {"Masala Dosa": 2, "Idli Sambar": 1}),
    (["masala dosa", "remove dosa and add idli"], {"Idli Sambar": 1}),
    (["masala dosa", "I want 3 idli instead of the dosa"], {"Idli Sambar": 3}),
    (["masala dosa", "no, I meant mysore masala dosa"], {"Mysore Masala Dosa": 1}),
    (["masala dosa", "cancel the dosa"], {}),
    (["masala dosa", "dosa hata do"], {}),
    (["masala dosa", "remove everything"], {}),
    (["masala dosa", "make the idli two"], {"Masala Dosa": 1}),  # there is no idli
    (["masala dosa", "make it 25"], {"Masala Dosa": 1}),  # at most 20
    (["100 masala dosa", "5"], {"Masala Dosa": 5}),
    (["masala dosa", "add extra sambar"], {"Masala Dosa": 1}),
    (["masala dosa", "no", "pav bhaji"], {"Pav Bhaji": 1}),
    (["Royal Co 19 veg manchurian"], {"Veg Manchurian": 1}),  # 19 is not a quantity
    (["masala dosa for 8 pm"], {"Masala Dosa": 1}),
    (["two masala dosas under 300 each"], {"Masala Dosa": 2}),
    (["biryani", "make it two"], {"Medu Vada": 2}),  # accepts the substitute Genie offered
    (["how much is a masala dosa?", "ok get me one"], {"Masala Dosa": 1}),
    (["what do you have for dessert?", "the first one, two of them"], {"Rasmalai": 2}),
    (["what do you have for dessert?", "add the first one, 2 of them"], {"Rasmalai": 2}),
])
def test_cart_after_a_conversation(base_url, make_user, messages, cart):
    _, got, orders = talk(base_url, make_user, messages)
    assert got == cart and not orders


@pytest.mark.parametrize("question, answer", [
    ("how long will it take?", "minutes"), ("is it spicy?", "2 out of 5"), ("what is the total?", "to pay"),
    ("is it gluten free?", "no gluten on the label"), ("kya isme peanut hai?", "no peanut on the label"),
    ("what are the allergens?", "no allergens on the label"),
    ("do you have idli?", "Idli Sambar"), ("where will you deliver it?", "Bengaluru"), ("yes?", "didn't understand"),
])
def test_a_question_changes_nothing_and_the_order_still_waits(base_url, make_user, question, answer):
    outs, cart, orders = talk(base_url, make_user, ["masala dosa", question])
    assert answer in outs[1]["reply"] and cart == {"Masala Dosa": 1} and not orders
    assert "1 × Masala Dosa" in outs[1]["reply"] and outs[1]["awaiting"] == "await_yes"


@pytest.mark.parametrize("dish, message, banned", [
    ("paneer butter masala", "I'm allergic to dairy", "dairy"),
    ("paneer butter masala", "make it two, I'm allergic to dairy", "dairy"),
    ("paneer butter masala", "is there dairy in it? I'm allergic", "dairy"),
    ("paneer butter masala", "I can't do dairy", "dairy"),
    ("lemon rice", "remove the peanuts, I'm allergic", "peanut"),
    ("lemon rice", "mungfali se allergy hai", "peanut"),
    ("lemon rice", "peanuts give me a rash", "peanut"),
])
def test_an_allergy_mentioned_late_still_protects_the_order(base_url, make_user, dish, message, banned):
    outs, _, orders = talk(base_url, make_user, [dish, message, "yes", "yes"])
    assert "out of your cart" in outs[1]["reply"]
    assert orders and all(banned not in i["allergens"] for o in orders for i in o.items)


@pytest.mark.parametrize("messages", [
    ["butter chicken", "I'm vegetarian", "yes", "yes"], ["veg north indian", "yes"], ["we are veg, north indian", "yes"],
    ["sirf veg khana, north indian", "yes"],
])
def test_veg_said_in_chat_means_veg(base_url, make_user, messages):
    _, _, orders = talk(base_url, make_user, messages)
    assert orders and all(i["veg_type"] == "veg" for o in orders for i in o.items)


def test_no_paneer_does_not_offer_paneer_again(base_url, make_user):
    outs, cart, _ = talk(base_url, make_user, ["paneer butter masala", "no paneer", "yes"])
    assert cart and not any("Paneer" in name for name in cart)


def test_an_unnamed_allergy_is_asked_about_before_anything_is_ordered(base_url, make_user):
    outs, cart, orders = talk(base_url, make_user, ["lemon rice", "I have allergies", "peanuts", "yes", "yes"])
    assert outs[1]["outcome"] == "clarify" and outs[1]["awaiting"] is None
    assert orders and "Lemon Rice" not in str(orders[0].items)


def test_cancelling_a_preview_leaves_the_placed_order_alone(base_url, make_user, monkeypatch):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 60)
    outs, _, orders = talk(base_url, make_user, ["masala dosa", "yes", "pav bhaji", "please cancel it"])
    assert outs[3]["outcome"] == "declined" and [o.status for o in orders] == ["PLACED"]


@pytest.mark.parametrize("text", ["yes", "Yes!", "ok place it", "haan kar do", "yes, order it", "👍", "sounds good, place it",
                                  "yes thanks", "looks good", "proceed", "haan bhai order kar do"])
def test_ways_to_say_yes(text):
    assert parse(text).affirm


@pytest.mark.parametrize("text", ["yes?", "no yes", "not yes", "yes cancel it", "yes but make it two", "ok but no onions",
                                  "ok wait", "sure, what else is there", "yes, but how long will it take?", "maybe later",
                                  "ok not now", "yes, I'm allergic to nuts", "haan par ek aur"])
def test_these_are_not_a_yes(text):
    assert not parse(text).affirm


@pytest.mark.parametrize("text, total, each, eta", [
    ("5 paneer butter masala under 1,000", 1000, None, None), ("dinner under 1k for 5", 1000, None, None),
    ("dinner between 200 and 300", 300, None, None), ("dosa ₹300 se kam", 300, None, None),
    ("paneer butter masala, I only have 250 rupees", 250, None, None), ("two dosas under 300 each", None, 300, None),
    ("paneer butter masala, keep it under three hundred", 300, None, None), ("north indian not over 300", 300, None, None),
    ("dinner within 45 minutes under 200", 200, None, 45), ("north indian in half an hour", None, None, 30),
    ("north indian, 30 mins max", None, None, 30), ("north indian, need it in 30", None, None, 30),
])
def test_limits_said_in_words(text, total, each, eta):
    p = parse(text)
    assert (p.max_total, p.max_each, p.max_eta) == (total, each, eta)


@pytest.mark.parametrize("text, quantity", [
    ("a couple of masala dosas", 2), ("masala dosa x2", 2), ("a dozen idli", 12), ("do masala dosa mangwa do", 2),
    ("dinner for me and my 3 friends", 4), ("4 star north indian", None), ("masala dosa for 8 pm", None),
    ("masala dosa under 300", None), ("Royal Co 19 veg manchurian", None),
])
def test_only_quantities_are_quantities(text, quantity):
    assert parse(text).quantity == quantity


# --------------------------------------------------------------------------- with an LLM

def test_edits_and_yes_do_not_wait_for_the_llm(base_url, make_user, monkeypatch):
    scripted = ScriptedLlm([{"calls": [("add_to_cart", {"dish_id": "D0001"})]}, {"content": "Added."}])
    monkeypatch.setattr(genie, "llm_enabled", lambda: True)
    monkeypatch.setattr(genie, "stream_chat", scripted)
    outs, _, orders = talk(base_url, make_user, ["a masala dosa", "make it two", "is it spicy?", "yes"])
    assert len(scripted.seconds) == 2 and [i["quantity"] for i in orders[0].items] == [2]
    assert "Added.\n\nHere's your order" in outs[0]["reply"]


def test_a_yes_to_the_llms_own_question_goes_back_to_it(base_url, make_user, monkeypatch):
    monkeypatch.setattr(genie, "llm_enabled", lambda: True)
    monkeypatch.setattr(genie, "stream_chat", ScriptedLlm([
        {"content": "How about a dosa?"}, {"calls": [("add_to_cart", {"dish_id": "D0001"})]}, {"content": "Added."}]))
    outs, cart, orders = talk(base_url, make_user, ["something south indian", "yes"])
    assert outs[0]["outcome"] == "question" and outs[1]["outcome"] == "preview" and cart and not orders


def test_policy_gate_checks_quantity_price_per_dish_and_time(base_url, make_user, monkeypatch):
    monkeypatch.setattr(genie, "llm_enabled", lambda: True)
    monkeypatch.setattr(genie, "stream_chat", ScriptedLlm([
        {"calls": [("add_to_cart", {"dish_id": "D0001", "quantity": "two"})]}, {"content": "Sorry."},
        {"calls": [("add_to_cart", {"dish_id": "D0001"})]}, {"content": "Sorry."},
        {"calls": [("add_to_cart", {"dish_id": "D0001"})]}, {"content": "Sorry."}]))
    outs, cart, _ = talk(base_url, make_user, ["south indian", "south indian under 50 each", "south indian in 2 minutes"])
    assert [o["blocked_calls"] for o in outs] == [1, 1, 1] and not cart


# --------------------------------------------------------------------------- load

def test_chats_and_web_clicks_at_the_same_time(base_url, make_user):
    """Chat turns once did database work on the server's event loop, which web requests need to commit: with both at
    the same time the server stood still until the lock timed out."""
    users = [{"Authorization": f"Bearer {make_user(city='Bengaluru')['token']}"} for _ in range(8)]
    chatting = threading.Event()
    chatting.set()

    def say(headers):
        done = []
        for text in ("masala dosa", "make it two", "is it spicy?"):
            r = httpx.post(f"{base_url}/api/chat", headers=headers, json={"message": text}, timeout=60)
            done.append([json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")][-1]["outcome"])
        return done

    def click(headers):
        codes = set()
        while chatting.is_set():
            codes.add(httpx.put(f"{base_url}/api/me", headers=headers, json={"budget": 900}, timeout=60).status_code)
        return codes

    with ThreadPoolExecutor(16) as pool:
        clicked = [pool.submit(click, u) for u in users]
        try:
            outcomes = list(pool.map(say, users))
        finally:
            chatting.clear()
        assert all("error" not in o for o in outcomes) and all(f.result() == {200} for f in clicked)


# --------------------------------------------------------------------------- found by trying to break it

@pytest.mark.parametrize("messages, cart", [
    # "don't" is never carried out as the opposite
    (["masala dosa", "don't remove the dosa"], {"Masala Dosa": 1}),
    (["masala dosa", "don't cancel the dosa"], {"Masala Dosa": 1}),
    (["masala dosa", "don't add anything else"], {"Masala Dosa": 1}),
    (["masala dosa", "don't make it two"], {"Masala Dosa": 1}),
    (["masala dosa", "dosa mat hatao"], {"Masala Dosa": 1}),
    (["masala dosa", "don't remove the dosa, just add an idli"], {"Masala Dosa": 1, "Idli Sambar": 1}),
    # both halves of an edit count
    (["2 masala dosa and 2 idli", "remove one idli and one dosa"], {"Masala Dosa": 1, "Idli Sambar": 1}),
    (["masala dosa and idli", "make the dosa 2 and idli 4"], {"Masala Dosa": 2, "Idli Sambar": 4}),
    (["2 masala dosa and 5 idli", "change idli to 2 and dosa to 3"], {"Masala Dosa": 3, "Idli Sambar": 2}),
    (["2 masala dosa and 2 idli", "one less dosa and one more idli"], {"Masala Dosa": 1, "Idli Sambar": 3}),
    # questions, conditions and remarks change nothing
    (["masala dosa", "is it under 200?"], {"Masala Dosa": 1}),
    (["masala dosa", "yes if it's under 100 rupees"], {"Masala Dosa": 1}),
    (["masala dosa", "only if it arrives in 10 minutes"], {"Masala Dosa": 1}),
    (["masala dosa", "how much if I make it two?"], {"Masala Dosa": 1}),
    (["masala dosa", "what if I add an idli?"], {"Masala Dosa": 1}),
    (["masala dosa", "what do you have other than masala dosa?"], {"Masala Dosa": 1}),
    # quantities
    (["pav bhaji 3 plates"], {"Pav Bhaji": 3}),
    (["dosa for 2 adults and 3 kids"], {"Masala Dosa": 5}),
    (["pizza", "yes, two"], {"Medu Vada": 2}),
    (["pizza", "yes but two of them"], {"Medu Vada": 2}),
    # turning an offer down
    (["pizza", "ok i'll pass"], {}),
    (["pizza", "okay let me think"], {}),
    (["pizza", "yes but not that one"], {}),
    (["pizza", "make it zero"], {}),
    (["pizza", "don't add it"], {}),
    # "to" is not always a number
    (["masala dosa", "add to my order an idli"], {"Masala Dosa": 1, "Idli Sambar": 1}),
    (["what do you have for dessert?", "not the first, the second one"], {"Fruit Custard": 1}),
    (["what do you have for dessert?", "the cheapest one"], {"Fruit Custard": 1}),
    (["2 masala dosa and an idli", "remove it", "clear the cart", "masala dosa"], {"Masala Dosa": 1}),
    (["masala dosa and 2 idli", "cancel one of the idlis"], {"Masala Dosa": 1, "Idli Sambar": 1}),
    (["remove one dosa"], {}),
    (["masala dosa", "I can't eat fish"], {"Masala Dosa": 1}),
    (["masala dosa", "I don't want to remove anything"], {"Masala Dosa": 1}),
    (["masala dosa", "don't forget the idli"], {"Masala Dosa": 1, "Idli Sambar": 1}),
    (["how much is a masala dosa?", "two please"], {"Masala Dosa": 2}),
    (["masala dosa", "yes but not from there"], {"Masala Dosa": 1}),
    (["will it reach before 8? masala dosa"], {"Masala Dosa": 1}),
    (["2 masala dosa", "cancel one dosa"], {"Masala Dosa": 1}),
    (["3 masala dosa", "cancel 2 dosa"], {"Masala Dosa": 1}),
    (["masala dosa and idli", "make it 2 each"], {"Masala Dosa": 2, "Idli Sambar": 2}),
    (["2 plate masala dosa 1 plate idli"], {"Masala Dosa": 2, "Idli Sambar": 1}),
    (["masala dosa for 300"], {"Masala Dosa": 1}),
    (["masala dosa", "should I add an idli?"], {"Masala Dosa": 1}),
    (["pizza", "ok first tell me the price"], {}),
    (["pizza", "ok sure, why not"], {"Medu Vada": 1}),
    (["pizza", "sure, no problem"], {"Medu Vada": 1}),
])
def test_cart_after_a_tricky_conversation(base_url, make_user, messages, cart):
    _, got, orders = talk(base_url, make_user, messages)
    assert got == cart and not orders


@pytest.mark.parametrize("before, question, answer", [
    ("masala dosa", "is it under 200?", "No"), ("masala dosa", "is it under 1000?", "Yes"),
    ("masala dosa", "can it come within 10 minutes?", "Not that fast"), ("pizza", "is it under 200?", "No"),
])
def test_conditions_are_checked_against_the_cart_or_offer(base_url, make_user, before, question, answer):
    outs, _, _ = talk(base_url, make_user, [before, question])
    assert outs[1]["reply"].startswith(answer) or f": {answer.lower()}" in outs[1]["reply"].lower()


@pytest.mark.parametrize("answer, food", [
    ("fish", "fish"), ("it's rice", "biryani"), ("peanut", "peanut"), ("sesame", None), ("peanuts and milk", "dairy")])
def test_the_answer_to_which_allergy_is_never_ordered(base_url, make_user, answer, food):
    for first in ([], ["show me peanut dishes"], ["pizza"]):
        outs, cart, orders = talk(base_url, make_user, [*first, "I have an allergy", answer], city="Mumbai")
        assert not cart and not orders
        assert ("can't check" in outs[-1]["reply"]) == (food is None)


def test_nothing_is_ordered_while_an_allergy_is_unclear(base_url, make_user):
    outs, _, orders = talk(base_url, make_user, ["masala dosa", "I have an allergy", "yes", "yes"])
    assert not orders and "Which food" in outs[-1]["reply"]
    outs, _, _ = talk(base_url, make_user, ["masala dosa", "I have an allergy", "no allergy, sorry", "yes"])
    assert outs[-1]["outcome"] == "placed"
    outs, cart, _ = talk(base_url, make_user, ["masala dosa", "I have an allergy", "clear the cart", "I can't eat fish", "yes"])
    assert "which food" in outs[2]["reply"] and not cart


def test_an_allergy_the_menus_do_not_label_is_not_lost_in_a_list(base_url, make_user):
    outs, _, _ = talk(base_url, make_user, ["I'm allergic to peanuts and sesame", "lemon rice"])
    assert "don't label sesame" in outs[0]["reply"] and "peanut" in outs[1]["reply"]


@pytest.mark.parametrize("answer", ["not to peanuts", "I don't know", "is it in my order?", "order it anyway", "wait", "hmm",
                                    "let me think", "one sec", "don't know, let me ask my doctor", "it's for my son"])
def test_the_allergy_question_stays_open_until_it_is_answered(base_url, make_user, answer):
    outs, _, orders = talk(base_url, make_user, ["masala dosa", "I have an allergy", answer, "yes"])
    assert not orders and "Which food" in outs[2]["reply"] and "Which food" in outs[3]["reply"]


@pytest.mark.parametrize("yes", ["yes no changes", "no changes, place it", "yes that's all", "ok place it, thanks"])
def test_a_yes_with_nothing_to_change_places_the_order(base_url, make_user, yes):
    assert talk(base_url, make_user, ["masala dosa", yes])[0][1]["outcome"] == "placed"


def test_cancel_and_order_in_one_message_cancels(base_url, make_user, monkeypatch):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 600)
    outs, _, orders = talk(base_url, make_user, ["masala dosa", "yes", "cancel my previous order and get me an idli"])
    assert orders[0].status == "CANCELLED" and "tell me what" in outs[2]["reply"]


@pytest.mark.parametrize("answer", ["no, it's milk", "nothing serious, just milk", "it's milk", "mushrooms and milk", "dairy"])
def test_an_allergy_answer_in_other_words_is_still_an_allergy(base_url, make_user, answer):
    outs, cart, orders = talk(base_url, make_user, ["I have an allergy, get me a pav bhaji", answer, "yes"])
    assert "Pav Bhaji" not in cart and not orders and "dairy" in outs[1]["reply"]


@pytest.mark.parametrize("messages, food", [
    (["I'm allergic to sesame and dairy", "paneer butter masala"], "Paneer Butter Masala"),
    (["masala dosa", "don't change it because I'm allergic to dairy", "pav bhaji"], "Pav Bhaji"),
    (["mujhe dairy se allergy hai masala dosa mat hatao", "pav bhaji"], "Pav Bhaji"),
    (["get me a dessert but don't add anything with dairy"], "Rasmalai"),
    (["I have an allergy, get me paneer butter masala"], "Masala Dosa"),
])
def test_an_allergy_next_to_other_words_is_not_lost(base_url, make_user, messages, food):
    assert food not in talk(base_url, make_user, messages)[1]


@pytest.mark.parametrize("message", ["replace the chicken biryani with something veg", "change the chicken biryani to a veg dish"])
def test_a_swap_for_something_veg_is_veg(base_url, make_user, message):
    _, cart, _ = talk(base_url, make_user, ["chicken biryani", message], city="Hyderabad")
    assert not any("Mutton" in d or "Chicken" in d for d in cart)


@pytest.mark.parametrize("message, statuses", [
    ("cancel my second order", ["PLACED", "CANCELLED", "PLACED"]), ("cancel my first order", ["CANCELLED", "PLACED", "PLACED"]),
    ("cancel my previous order", ["PLACED", "PLACED", "CANCELLED"]), ("it's my first time here, please cancel my order", ["PLACED", "PLACED", "CANCELLED"]),
    ("every time I order from you it is late, cancel my order", ["PLACED", "PLACED", "CANCELLED"]),
    ("how do I cancel my order?", ["PLACED"] * 3), ("what happens if I cancel my order?", ["PLACED"] * 3),
    ("can I cancel my order later?", ["PLACED"] * 3), ("cancel the dosa in my order", ["PLACED"] * 3),
])
def test_cancel_with_three_orders(base_url, make_user, monkeypatch, message, statuses):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 600)
    _, _, orders = talk(base_url, make_user, ["masala dosa", "yes", "pav bhaji", "yes", "medu vada", "yes", message])
    assert [o.status for o in sorted(orders, key=lambda o: o.placed_at)] == statuses


@pytest.mark.parametrize("message", ["cancel the last item from my order", "cancel both, order pav bhaji instead", "cancel all, I don't want this order",
                                     "cancel all the items in this order", "cancel the idli in my order"])
def test_cancelling_the_preview_leaves_the_placed_order(base_url, make_user, monkeypatch, message):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 600)
    _, _, orders = talk(base_url, make_user, ["masala dosa", "yes", "idli and medu vada", message])
    assert [o.status for o in orders] == ["PLACED"]


@pytest.mark.parametrize("message, cart", [
    ("which one is the cheapest?", {}), ("I want to think about it", {}), ("do you have it less spicy?", {}), ("add that one", {"Masala Dosa": 1})])
def test_talking_about_a_list_adds_nothing(base_url, make_user, message, cart):
    assert talk(base_url, make_user, ["what dosas do you have", message])[1] == cart


def test_remove_from_my_order_only_removes(base_url, make_user):
    assert talk(base_url, make_user, ["masala dosa and idli", "remove the dosa from my order"])[1] == {"Idli Sambar": 1}


def test_an_excluded_restaurant_holds_for_edits_and_not_for_later_offers(base_url, make_user):
    assert talk(base_url, make_user, ["masala dosa", "add an idli but not from Sweet Corner 85"])[1] == {"Masala Dosa": 1}
    outs, cart, _ = talk(base_url, make_user, ["masala dosa", "yes", "pav bhaji not from Sweet Corner 85", "no", "hi", "yes"])
    assert cart == {"Masala Dosa": 1}


def test_laughing_is_not_a_yes(base_url, make_user):
    assert not talk(base_url, make_user, ["masala dosa", "ha ha"])[2]


def test_no_onion_no_garlic_applies_to_the_cart(base_url, make_user):
    outs, cart, _ = talk(base_url, make_user, ["masala dosa", "I'm fasting today, no onion no garlic"])
    assert "Masala Dosa" not in cart and "out of your cart" in outs[1]["reply"]


@pytest.mark.parametrize("message, statuses", [
    ("cancel my first order", ["CANCELLED", "PLACED"]), ("cancel both orders", ["CANCELLED", "CANCELLED"]),
    ("cancel the dosa order", ["CANCELLED", "PLACED"]), ("cancel the pav bhaji order", ["PLACED", "CANCELLED"]),
    ("cancel my order", ["PLACED", "CANCELLED"]), ("cancel one of them", ["PLACED", "PLACED"]),
    ("cancel 2 orders", ["CANCELLED", "CANCELLED"]), ("cancel 3 orders", ["PLACED", "PLACED"]),
])
def test_cancels_the_order_that_was_named(base_url, make_user, monkeypatch, message, statuses):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 600)
    _, _, orders = talk(base_url, make_user, ["masala dosa", "yes", "pav bhaji", "yes", message])
    assert [o.status for o in sorted(orders, key=lambda o: o.placed_at)] == statuses


def test_a_placed_order_is_not_edited(base_url, make_user, monkeypatch):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 600)
    outs, cart, orders = talk(base_url, make_user, ["masala dosa", "yes", "change my order to pav bhaji"])
    assert "already placed" in outs[2]["reply"] and not cart and len(orders) == 1
    outs, cart, _ = talk(base_url, make_user, ["masala dosa", "yes", "add an idli to that order"])
    assert "new order" in outs[2]["reply"] and cart == {"Idli Sambar": 1}
    for message in ("remove the dosa", "cancel one of the dosas"):
        outs, cart, _ = talk(base_url, make_user, ["2 masala dosa", "yes", message])
        assert "already placed" in outs[2]["reply"] and not cart


@pytest.mark.parametrize("message, avoided", [
    ("pav bhaji not from Urban Junction 109", "Urban Junction 109"),
    ("masala dosa, but not from Sweet Corner 85", "Sweet Corner 85"),
    ("anything except from Biryani Express 31, a dessert", "Biryani Express 31"),
    ("masala dosa not from sweet corner", "Sweet Corner"),
])
def test_an_excluded_restaurant_is_left_out(base_url, make_user, message, avoided):
    outs, cart, _ = talk(base_url, make_user, [message])
    assert cart and avoided not in outs[0]["reply"]


def test_veg_in_one_dish_name_does_not_make_the_order_vegetarian(base_url, make_user):
    _, cart, _ = talk(base_url, make_user, ["1 veg biryani and 2 chicken biryani"], city="Hyderabad")
    assert cart == {"Paneer Biryani": 1, "Hyderabadi Chicken Biryani": 2}


def test_veg_said_about_the_cart_takes_meat_out(base_url, make_user):
    ordered = ["1 veg biryani and 2 chicken biryani"]
    outs, cart, _ = talk(base_url, make_user, [*ordered, "veg only please"], city="Hyderabad")
    assert cart == {"Paneer Biryani": 1} and "out of your cart" in outs[1]["reply"]
    outs, cart, _ = talk(base_url, make_user, [*ordered, "make the veg one 2"], city="Hyderabad")
    assert cart == {"Paneer Biryani": 1, "Hyderabadi Chicken Biryani": 2} and "Everything in your cart fits" not in outs[1]["reply"]


def test_someone_elses_food_rule_is_not_a_dish(base_url, make_user):
    outs, cart, _ = talk(base_url, make_user, [
        "Hi! dad is diabetic, mum doesn't eat egg, and I'd like something South Indian for the 3 of us, not too spicy, under 1200 total"])
    assert "matches egg" not in outs[0]["reply"] and list(cart.values()) == [3]
