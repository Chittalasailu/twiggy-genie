"""The LLM reads messages. These tests script its reading, right and wrong, and check what Genie does with it."""
import json

import pytest

from app.agent import genie, reader
from app.agent.llm import LlmError, LlmReply
from app.agent.parser import parse
from tests.test_chat_understanding import chat, orders_of


@pytest.fixture
def reads(monkeypatch):
    """reads(form, ...): the readings the LLM returns, in order. None, or no reading left, is a failed call."""
    monkeypatch.setattr(genie, "llm_enabled", lambda: True)
    monkeypatch.setattr("app.config.LLM_READS_MESSAGES", True)
    forms = []

    async def scripted(messages, tools, on_text, prefer=None, seconds=None, tool_choice="auto"):
        assert tools == [reader.FORM] and tool_choice == "required"
        form = forms.pop(0) if forms else None
        if form is None:
            raise LlmError("down")
        return LlmReply(tool_calls=[{"id": "1", "name": "understood", "arguments": json.dumps(form)}], model="scripted")

    async def no_planner(*_args, **_kwargs):
        raise LlmError("not part of this test")

    monkeypatch.setattr(reader, "stream_chat", scripted)
    monkeypatch.setattr(genie, "stream_chat", no_planner)
    return lambda *f: forms.extend(f) or forms


def talk(base_url, make_user, messages, **profile):
    profile = {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 5000, **profile}
    outs, events, uid = chat(base_url, make_user(**profile)["token"], messages)
    cart = next((e["cart"] for e in reversed(events) if e["type"] == "cart"), {"items": []})
    return outs, {i["name"].split(" (")[0]: i["quantity"] for i in cart["items"]}, orders_of(uid)


@pytest.mark.parametrize("message, form, cart", [
    ("bump the dosas up to four", {"intent": "change", "quantity_changes": [{"dish": "dosa", "set_to": 4}]}, {"Masala Dosa": 4}),
    ("scratch that dosa, I fancy idlis", {"intent": "change", "swap_out": "dosa", "dishes": [{"dish": "idli"}]}, {"Idli Sambar": 1}),
    ("chuck in a couple of vadas", {"intent": "add", "dishes": [{"dish": "vada", "quantity": 2}]}, {"Masala Dosa": 1, "Medu Vada": 2}),
    ("I'm not feeling the dosa anymore", {"intent": "change", "remove": ["dosa"]}, {}),
    ("is that a lot for one person?", {"intent": "ask"}, {"Masala Dosa": 1}),
])
def test_phrases_the_rules_do_not_know(base_url, make_user, reads, message, form, cart):
    reads(form)
    outs, got, orders = talk(base_url, make_user, ["masala dosa", message])
    assert got == cart and not orders and outs[1]["read_by"] == "llm"


def test_an_order_with_every_kind_of_limit(base_url, make_user, reads):
    reads({"intent": "order", "max_total": 400, "max_minutes": 45, "spice": "hot", "my_diet": "veg", "allergies": ["groundnuts"]})
    outs, cart, _ = talk(base_url, make_user, ["craving a kick of heat, four hundred max, 45 mins tops, veggie here, groundnuts could kill me"])
    assert outs[0]["understood"]["allergens"] == ["peanut"] and outs[0]["understood"]["diet"] == "veg" and cart


# ---- a wrong reading must stay harmless

@pytest.mark.parametrize("message", ["sounds great, send it over!", "brilliant, off you go", "why not"])
def test_only_a_plain_yes_places_an_order(base_url, make_user, reads, message):
    reads({"intent": "accept"})
    outs, _, orders = talk(base_url, make_user, ["masala dosa", message, "yes"])
    assert outs[1]["outcome"] != "placed" and "Reply **yes**" in outs[1]["reply"]
    assert outs[2]["outcome"] == "placed" and len(orders) == 1


def test_an_allergy_the_llm_misses_is_kept(base_url, make_user, reads):
    reads({"intent": "order", "dishes": [{"dish": "lemon rice"}]})
    outs, cart, _ = talk(base_url, make_user, ["yo lemon rice pronto, I'm allergic to peanuts"])
    assert "Lemon Rice" not in cart and "peanut" in outs[0]["reply"]


@pytest.mark.parametrize("message, form", [
    ("what happens if I cancel my order?", {"intent": "cancel_order"}), ("where has my order got to?", {"intent": "cancel_order", "which_order": "all"}),
    ("please do not cancel the order", {"intent": "cancel_order"})])
def test_nothing_is_cancelled_unless_the_user_says_so(base_url, make_user, reads, monkeypatch, message, form):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 600)
    reads(form)
    assert talk(base_url, make_user, ["masala dosa", "yes", message])[2][0].status == "PLACED"


@pytest.mark.parametrize("message, form", [
    ("don't you dare remove the dosa", {"intent": "change", "remove": ["dosa"]}),
    ("don't remove it buddy", {"intent": "change", "remove": ["dosa"]}),
    ("how much if I make it two buddy?", {"intent": "change", "quantity_changes": [{"set_to": 2}]}),
    ("hello there my friend", {"intent": "add", "dishes": [{"dish": "butter chicken"}]}),
    ("hello there my friend", {"intent": "dance"}), ("hello there my friend", {"intent": "add", "quantity": "lots"}),
    ("hello there my friend", None),
])
def test_a_wrong_or_missing_reading_changes_nothing(base_url, make_user, reads, message, form):
    reads(form)
    outs, cart, orders = talk(base_url, make_user, ["masala dosa", message])
    assert cart == {"Masala Dosa": 1} and not orders and outs[1]["reply"]


@pytest.mark.parametrize("message", ["yes", "ok", "no", "hi", "thanks", "2 masala dosa and an idli", "make it two", "remove one idli and one dosa"])
def test_plain_messages_do_not_wait_for_the_llm(message):
    assert not reader.worth_reading(parse(message))


@pytest.mark.parametrize("message", ["मुझे दो मसाला डोसा चाहिए", "हाँ", "எனக்கு தோசை வேண்டும்"])
def test_other_scripts_always_go_to_the_llm(message):
    assert reader.worth_reading(parse(message))


def test_the_answer_to_genies_question_comes_with_the_question(base_url, make_user, reads):
    forms = reads({"intent": "order"}, {"intent": "order", "cuisine": "South Indian", "quantity": 2})
    outs, cart, _ = talk(base_url, make_user, ["fix me up with nice grub for two", "the southern kind"])
    assert outs[0]["outcome"] == "clarify" and list(cart.values()) == [2] and not forms


def test_a_message_the_llm_understood_needs_no_second_llm_call(base_url, make_user, reads):
    reads({"intent": "order", "cuisine": "South Indian", "max_total": 400})
    outs, cart, _ = talk(base_url, make_user, ["fancy some proper southern grub, four hundred tops"])
    assert cart and not outs[0]["llm_errors"] and not outs[0]["llm_planned"]


# ---- findings of the review of the reader: (city, plain messages before, message, form, what to check)

def run(base_url, make_user, reads, before, message, *forms, after=(), **profile):
    reads(*(None for m in before if reader.worth_reading(parse(m))), *forms)
    outs, cart, orders = talk(base_url, make_user, [*before, message, *after], **profile)
    return outs, " ".join(cart), cart, orders


@pytest.mark.parametrize("form, never", [
    ({"intent": "browse", "cuisine": "North Indian", "allergies": ["dairy"]}, "Butter Chicken"),
    ({"intent": "browse", "my_diet": "veg"}, "Chicken"),
    ({"intent": "browse", "cuisine": "North Indian", "avoid": ["paneer"]}, "Paneer"),
    ({"intent": "order", "cuisine": "Biryani", "avoid": ["meat"]}, "Chicken"),
    ({"intent": "order", "dishes": [{"dish": "veg kathi roll"}]}, "Chicken Kathi"),
    ({"intent": "order", "dishes": [{"dish": "veg fried rice"}]}, "Egg Fried"),
])
def test_limits_in_any_kind_of_message_hold(base_url, make_user, reads, form, never):
    for city in ("Bengaluru", "Hyderabad"):
        reads(form)
        outs, cart, _ = talk(base_url, make_user, ["yo what tasty grub fits, veg kathi roll or fried rice maybe"], city=city)
        listed = "\n".join(line for line in outs[0]["reply"].splitlines() if line.startswith("•"))
        assert outs[0]["read_by"] == "llm" and never not in listed + " ".join(cart), outs[0]["reply"]


def test_every_allergy_in_a_list_counts(base_url, make_user, reads):
    outs, *_ = run(base_url, make_user, reads, [], "some dosa mate, peanuts and cinnamon make my throat close",
                   {"intent": "order", "dishes": [{"dish": "dosa"}], "allergies": ["peanuts", "cinnamon"]})
    assert "cinnamon" in outs[0]["reply"] and outs[0]["understood"]["allergens"] == ["peanut"]
    assert parse("allergic to peanuts and cinnamon").unchecked_allergy == "cinnamon"


def test_not_feeling_paneer_is_no_allergy(base_url, make_user, reads):
    outs, *_ = run(base_url, make_user, reads, [], "not feeling paneer today, northern grub please",
                   {"intent": "order", "cuisine": "North Indian", "avoid": ["paneer"]})
    assert "allergens" not in outs[0]["understood"] and outs[0]["understood"]["avoid"] == ["paneer"]


@pytest.mark.parametrize("message, status", [
    ("cancle my order mate", "CANCELLED"), ("call the order off would you", "CANCELLED"), ("I regret that order massively", "PLACED")])
def test_cancelling_in_other_words(base_url, make_user, reads, monkeypatch, message, status):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 600)
    outs, _, _, orders = run(base_url, make_user, reads, ["masala dosa", "yes"], message, {"intent": "cancel_order"})
    assert orders[0].status == status and (status == "CANCELLED" or "cancel my order" in outs[2]["reply"])


def test_a_diet_given_with_the_allergy_is_kept(base_url, make_user, reads):
    outs, cart, _, _ = run(base_url, make_user, reads, ["I have an allergy"], "peanuts, plus I've given up meat",
                           {"intent": "limits_only", "allergies": ["peanuts"], "my_diet": "veg"}, after=["butter chicken"])
    assert "Butter Chicken" not in cart and outs[2]["outcome"] != "placed"


def test_the_answer_about_the_allergy_continues_the_request(base_url, make_user, reads):
    _, _, cart, _ = run(base_url, make_user, reads, [], "northern grub for two, I get allergies you see",
                        {"intent": "order", "cuisine": "North Indian", "quantity": 2, "allergy_food_unknown": True},
                        {"intent": "order", "cuisine": "North Indian", "quantity": 2, "allergies": ["peanuts"]},
                        after=["it's peanuts matey"])
    assert list(cart.values()) == [2] and "Vada" not in " ".join(cart)


@pytest.mark.parametrize("form", [
    {"intent": "order", "dish_diet": "vegan"}, {"intent": "order", "dish_diet": "non-veg"}, {"intent": "order", "max_total": float("inf")},
    {"intent": "pick", "option": 2.0}, {"intent": "pick", "option": "2"}, {"intent": "change", "remove": [None]},
    {"intent": "order", "dishes": [{"quantity": 2}]}, {"intent": "order", "dishes": [None, 3, {"dish": None}]},
    {"intent": "ask", "topics": "price"}, {"intent": "order", "allergies": "cashews"}, {"intent": "order", "quantity": 1e30},
])
def test_odd_values_never_break_the_chat(base_url, make_user, reads, form):
    outs, _, cart, orders = run(base_url, make_user, reads, ["masala dosa"], "hey so what about it then", form)
    assert outs[1]["reply"] and not orders and "Masala Dosa" in " ".join(cart)


DOSA_IDLI = ["masala dosa", "add an idli"]


@pytest.mark.parametrize("before, message, form, cart", [
    (DOSA_IDLI, "bin the naan would you", {"intent": "change", "remove": ["naan"]}, {"Masala Dosa": 1, "Idli Sambar": 1}),
    (DOSA_IDLI, "bin the dosa would you", {"intent": "change", "remove": "dosa"}, {"Idli Sambar": 1}),
    (DOSA_IDLI, "trade the lot for lemon rice", {"intent": "change", "swap_out": "all", "dishes": [{"dish": "lemon rice"}]}, {"Lemon Rice": 1}),
    (["masala dosa"], "bump the naan right up to three", {"intent": "change", "quantity_changes": [{"dish": "naan", "set_to": 3}]}, {"Masala Dosa": 1}),
    (["masala dosa"], "I can't handle heat by the way", {"intent": "limits_only", "spice": "mild"}, {"Masala Dosa": 1}),
    (["masala dosa"], "my wallet says 300 tops", {"intent": "limits_only", "max_total": 300}, {"Masala Dosa": 1}),
    (["masala dosa", "yes"], "bump the dosa right up to three", {"intent": "change", "quantity_changes": [{"dish": "dosa", "set_to": 3}]}, {"Masala Dosa": 3}),
])
def test_cart_changes(base_url, make_user, reads, before, message, form, cart):
    assert run(base_url, make_user, reads, before, message, form)[2] == cart


def test_a_quantity_for_a_dish_already_ordered_is_not_doubled(base_url, make_user):
    assert talk(base_url, make_user, ["masala dosa", "yes", "make the dosa three"])[1] == {"Masala Dosa": 3}


def test_veg_biryani_is_not_the_chicken_one(base_url, make_user, reads):
    assert parse("remove the veg biryani").remove_targets == ["veg biryani"] and parse("remove the biryani").remove_targets == ["biryani"]
    assert [i.dish for i in parse("veg kathi roll and chicken biryani").items] == ["veg kathi roll", "chicken biryani"]


@pytest.mark.parametrize("message, form", [
    ("show me cheaper grub", {"intent": "browse", "cheapest": True}), ("is the second one a hot one, mate?", {"intent": "ask", "option": 2, "topics": ["spice"]}),
    ("how much would a pizza set me back?", {"intent": "ask", "dishes": [{"dish": "pizza"}], "topics": ["price"]}),
])
def test_questions_and_lists_add_nothing(base_url, make_user, reads, message, form):
    outs, _, cart, _ = run(base_url, make_user, reads, ["what dosas do you have?"], message, form)
    assert not cart and "cart is empty" not in outs[1]["reply"]
    assert "pizza" not in message or "No restaurant on Twiggy sells pizza" in outs[1]["reply"]


def test_picks_choose_from_the_list(base_url, make_user, reads):
    outs, _, cart, _ = run(base_url, make_user, reads, ["what do you have for dessert?"], "whichever gets here soonest matey",
                           {"intent": "pick", "fastest": True})
    lines = [line.split("•")[1] for line in outs[0]["reply"].splitlines() if "•" in line]
    soonest = min(lines, key=lambda line: int(line.split(" min")[0].split(", ")[-1]))
    assert len(cart) == 1 and next(iter(cart)) in soonest


@pytest.mark.parametrize("message, dish", [("kadhai paneer bhijwa do yaar", "kadai paneer"), ("chhole bhatoore bhijwa do yaar", "chole bhature"),
                                           ("मुझे मसाला डोसा चाहिए", "masala dosa")])
def test_other_spellings_and_scripts_are_understood(message, dish):
    seen = None if "\u0900" < message[0] < "\u0dff" else reader.words(message)
    assert reader.to_parsed({"intent": "order", "dishes": [{"dish": dish}]}, parse(message), seen).dish_query


def test_a_shrug_accepts_an_offer_and_a_condition_does_not(base_url, make_user, reads):
    assert run(base_url, make_user, reads, ["pizza"], "sure mate, why not?", {"intent": "accept"})[2]
    outs, _, cart, orders = run(base_url, make_user, reads, ["masala dosa"], "aight if it's below 500", {"intent": "ask", "max_total": 500})
    assert "Yes." in outs[1]["reply"] and cart and not orders


def test_a_dish_and_a_kind_of_food_together(base_url, make_user, reads):
    outs, _, cart, _ = run(base_url, make_user, reads, [], "dosa then summat sweet matey", {"intent": "order", "dishes": [{"dish": "dosa"}, {"dish": "dessert"}]})
    assert "Masala Dosa" in " ".join(cart) or "Dosa" in outs[0]["reply"]


def test_add_without_a_dish_keeps_the_cart(base_url, make_user, reads):
    _, _, cart, _ = run(base_url, make_user, reads, ["dinner"], "chuck in something for my jain mate", {"intent": "add", "dish_diet": "jain"})
    assert len(cart) == 2


def test_a_cheaper_version_and_a_veg_cart(base_url, make_user, reads):
    outs, _, cart, _ = run(base_url, make_user, reads, ["chicken biryani"], "make the lot veg this time matey", {"intent": "change", "dish_diet": "veg"}, city="Hyderabad")
    assert "Chicken" not in " ".join(cart) and "understand" not in outs[1]["reply"]
    outs, *_ = run(base_url, make_user, reads, ["masala dosa"], "find me a cheaper dosa instead matey",
                   {"intent": "change", "dishes": [{"dish": "dosa"}], "swap_style": "cheaper"})
    assert "cheaper" in outs[1]["reply"] or "Swapped" in outs[1]["reply"]


def test_a_guessed_allergy_does_not_answer_the_question(base_url, make_user, reads):
    outs, *_ = run(base_url, make_user, reads, ["masala dosa"], "I'm allergic btw", {"intent": "limits_only", "allergies": ["fish"]})
    assert "Which food is the allergy to?" in outs[1]["reply"]


def test_make_it_zero_on_an_empty_cart_adds_nothing(base_url, make_user):
    assert not talk(base_url, make_user, ["masala dosa", "remove it", "make it zero"])[1]


@pytest.mark.parametrize("message, form, outcome", [
    ("jain food, gluten free", {"intent": "limits_only", "my_diet": "jain", "allergies": ["gluten"]}, "preview"),
    ("a dessert under 150", {"intent": "ask", "kind": "dessert", "max_total": 150, "topics": ["price"]}, "preview"),
    ("street food under 200, gluten free", {"intent": "browse", "cuisine": "Street Food", "max_total": 200, "allergies": ["gluten"]}, "preview"),
    ("chinese food, I am allergic to milk", {"intent": "other", "allergies": ["milk"]}, "preview"),
    ("any dessert under 150?", {"intent": "browse", "kind": "dessert", "max_total": 150}, "info"),
    ("something nice", {"intent": "order", "kind": "meal"}, "clarify"), ("something nice", {"intent": "order", "recommend": True}, "clarify"),
])
def test_readings_the_live_evals_found(base_url, make_user, reads, message, form, outcome):
    reads(form)
    assert talk(base_url, make_user, [message])[0][0]["outcome"] == outcome
