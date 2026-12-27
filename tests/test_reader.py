"""The LLM reads messages. These tests script its reading, right and wrong, and check what Genie does with it."""
import json
import re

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


@pytest.mark.parametrize("message", ["मुझे दो मसाला डोसा चाहिए", "हाँ लेकिन एक कम कर दो", "எனக்கு தோசை வேண்டும்"])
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


# ---- several messages in a row; a form of None means the LLM is down, no form at all that the message is not sent to it

PEANUT = {"intent": "limits_only", "allergies": ["peanuts"]}


@pytest.fixture
def talks(base_url, make_user, monkeypatch):
    """talks([(message, form), ...]) -> (replies, cart, orders); the form is what the LLM reads in that message."""
    monkeypatch.setattr(genie, "llm_enabled", lambda: True)
    monkeypatch.setattr("app.config.LLM_READS_MESSAGES", True)
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 600)

    async def no_planner(*_args, **_kwargs):
        raise LlmError("down")

    def go(*turns, **profile):
        forms = dict(turns)

        async def scripted(messages, tools, on_text, prefer=None, seconds=None, tool_choice="auto"):
            form = forms.get(messages[-1]["content"])
            if form is None:
                raise LlmError("down")
            return LlmReply(tool_calls=[{"id": "1", "name": "understood", "arguments": json.dumps(form)}], model="scripted")

        monkeypatch.setattr(reader, "stream_chat", scripted)
        monkeypatch.setattr(genie, "stream_chat", no_planner)
        return talk(base_url, make_user, [m for m, _ in turns], **profile)
    return go


def test_an_allergy_in_hindi_script_counts(talks):
    _, _, orders = talks(("lemon rice", None), ("मुझे मूंगफली से एलर्जी है", PEANUT), ("yes", None))
    assert not orders


@pytest.mark.parametrize("question, form", [
    ("is the first one any good for kids?", {"intent": "ask", "option": 1}),
    ("is the fruit custard filling, mate?", {"intent": "ask", "dishes": [{"dish": "fruit custard"}]})])
def test_an_open_question_about_a_list_adds_nothing(talks, question, form):
    _, cart, _ = talks(("masala dosa", None), ("what desserts are there?", {"intent": "browse", "kind": "dessert"}), (question, form))
    assert cart == {"Masala Dosa": 1}


def test_an_open_question_keeps_the_offer(talks):
    _, cart, _ = talks(("pizza", None), ("would that fill me up mate", {"intent": "ask"}), ("yes", None))
    assert cart


@pytest.mark.parametrize("message, form", [
    ("price of masala dosa", {"intent": "ask", "dishes": [{"dish": "masala dosa"}], "topics": ["price"]}),
    ("masala dosa ka rate batao", {"intent": "ask", "dishes": [{"dish": "masala dosa"}], "topics": ["price"]}),
    ("masala dosa spice level", {"intent": "ask", "dishes": [{"dish": "masala dosa"}], "topics": ["spice"]}),
    ("dosa places near me", {"intent": "browse", "dishes": [{"dish": "dosa"}]}),
    ("good south indian restaurants nearby", {"intent": "browse", "cuisine": "South Indian"}),
    ("I can't eat spicy food", {"intent": "limits_only", "spice": "mild"}), ("my food budget is 300", {"intent": "limits_only", "max_total": 300}),
    ("I hate paneer in my food", {"intent": "limits_only", "avoid": ["paneer"]}),
])
def test_questions_and_statements_order_nothing(talks, message, form):
    assert not talks((message, form))[1]


@pytest.mark.parametrize("first, form, answer, quantity, never", [
    ("northern grub for two, I get allergies you see", {"intent": "order", "cuisine": "North Indian", "quantity": 2, "allergy_food_unknown": True},
     "peanuts", 2, "Vada"),
    ("feed the three of us tonight mate", {"intent": "order", "quantity": 3}, "masala dosa", 3, "Vada"),
    ("nothing fiery for me, ever", {"intent": "limits_only", "spice": "mild"}, "get me a south indian dish mate", 1, "Mysore"),
])
def test_the_question_keeps_what_the_llm_understood(talks, first, form, answer, quantity, never):
    outs, got, _ = talks((first, form), (answer, None))
    assert outs[0]["outcome"] == "clarify" and list(got.values()) == [quantity] and never not in " ".join(got)


def test_a_change_waits_for_the_allergy_and_then_happens(talks):
    assert talks(("masala dosa", None), ("triple that, and I have allergies", {
        "intent": "change", "quantity_changes": [{"set_to": 3}], "allergy_food_unknown": True}), ("peanuts", None))[1] == {"Masala Dosa": 3}


def test_which_dish_is_answered(talks):
    outs, cart, _ = talks(("masala dosa", None), ("add an idli", None), ("add a medu vada", None), ("remove the medu vada", None),
                          ("bin it would you", {"intent": "change", "remove": ["it"]}), ("the idli", None))
    assert "Which dish" in outs[4]["reply"] and cart == {"Masala Dosa": 1}


@pytest.mark.parametrize("limit", [{"spice": "mild"}, {"max_total": 700}, {"max_minutes": 40}])
def test_a_standing_limit_does_not_double_a_dish(talks, limit):
    assert talks(("masala dosa", None), ("something to bear in mind mate", {"intent": "limits_only", **limit}), ("2 masala dosa", None))[1] == {"Masala Dosa": 2}


@pytest.mark.parametrize("message, form", [
    ("I need that quicker mate", {"intent": "change", "fastest": True}), ("needs to be here in 25 mate", {"intent": "change", "max_minutes": 25}),
    ("get the total below 300 mate", {"intent": "change", "max_total": 300}), ("aye but nothing spicy", {"intent": "accept", "spice": "mild"}),
    ("aye go for it, quick as you can", {"intent": "accept", "fastest": True})])
def test_a_limit_alone_adds_no_other_dish(talks, message, form):
    outs, cart, orders = talks(("masala dosa", None), (message, form))
    assert cart == {"Masala Dosa": 1} and not orders and "understand" not in outs[1]["reply"]


def test_adding_something_nobody_sells_keeps_the_cart(talks):
    _, cart, _ = talks(("2 masala dosa", None), ("add a pizza and butter chicken mate", {"intent": "add", "dishes": [{"dish": "pizza"}, {"dish": "butter chicken"}]}))
    assert cart == {"Masala Dosa": 2}


def test_a_jain_dish_for_someone_else_is_not_my_diet(talks):
    outs, cart, _ = talks(("masala dosa", None), ("chuck in summat jain for my mate", {"intent": "add", "dish_diet": "jain"}), ("2 masala dosa", None))
    assert cart.get("Masala Dosa") == 2 and parse("one jain dish for grandma").diet is None and parse("jain food").diet == "jain"


def test_standing_limits_hold_for_additions_and_can_be_lifted(talks):
    mild = ("I can't handle heat by the way", {"intent": "limits_only", "spice": "mild"})
    _, cart, _ = talks(("masala dosa", None), mild, ("chuck in a mysore dosa", {"intent": "add", "dishes": [{"dish": "mysore dosa"}]}))
    assert cart == {"Masala Dosa": 1}
    _, cart, _ = talks(("can't stand vada by the way", {"intent": "limits_only", "avoid": ["vada"]}), ("south indian mate", {"intent": "order", "cuisine": "South Indian"}))
    assert cart and "Vada" not in " ".join(cart)
    _, cart, _ = talks(mild, ("actually spicy is fine", {"intent": "limits_only", "spice": "hot"}), ("masala dosa", None))
    assert cart == {"Masala Dosa": 1}
    outs, cart, _ = talks(("250 tops from now on, I'm skint", {"intent": "limits_only", "max_total": 250}),
                          ("forget the budget, my treat today", {"intent": "limits_only", "lift_limits": ["budget"]}), ("masala dosa", None))
    assert "gone" in outs[1]["reply"] and cart == {"Masala Dosa": 1}


@pytest.mark.parametrize("message, form", [
    ("the one from sweet corner sounds nice", {"intent": "pick", "restaurant": "sweet corner"}),
    ("go with the spicy one mate", {"intent": "pick", "spice": "hot"}), ("whichever is under 280 works for me", {"intent": "pick", "max_total": 280})])
def test_a_pick_is_always_from_the_list(talks, message, form):
    outs, cart, _ = talks(("what south indian dishes do you have?", {"intent": "browse", "cuisine": "South Indian"}), (message, form))
    listed = outs[0]["reply"]
    assert all(name in listed for name in cart) and (cart or "Which one should I add" in outs[1]["reply"])


def test_no_to_an_offer_keeps_the_cart(talks):
    trade = ("trade it for butter chicken", {"intent": "change", "swap_out": "it", "dishes": [{"dish": "butter chicken"}]})
    _, cart, orders = talks(("masala dosa", None), trade, ("no, keep it", {"intent": "decline"}), ("yes", None))
    assert len(orders) == 1
    assert talks(("masala dosa", None), trade, ("no, keep it", {"intent": "decline"}), ("add an idli", None))[1] == {"Masala Dosa": 1, "Idli Sambar": 1}


def test_an_emptied_cart_is_mentioned(talks):
    outs, cart, _ = talks(("masala dosa", None), ("bin the lot, lemon rice instead mate", {"intent": "change", "remove": ["all"], "dishes": [{"dish": "lemon rice"}]}),
                          allergens=["peanut"])
    assert not cart and "Cart cleared" in outs[1]["reply"]


@pytest.mark.parametrize("message, form", [
    ("same dosa but some other place", {"intent": "order", "dishes": [{"dish": "dosa"}], "other_restaurant": True}),
    ("a dosa, just not from sweet corner", {"intent": "order", "dishes": [{"dish": "dosa"}], "not_restaurant": "sweet corner"})])
def test_another_place_means_another_place(talks, message, form):
    outs, _, _ = talks(("masala dosa", None), (message, form))
    assert "order from **Sweet Corner 85**" not in outs[1]["reply"]


def test_joined_and_hindi_dish_words(talks):
    assert reader.to_parsed({"intent": "order", "dishes": [{"dish": "gulab jamun"}]}, parse("gulabjamun bhi"), reader.words("gulabjamun bhi")).dish_query
    assert reader.to_parsed({"intent": "add", "dishes": [{"dish": "chicken"}]}, parse("murga bhi daal do"), reader.words("murga bhi daal do")).dish_query
    assert parse("show me desserts under 150").browse


@pytest.mark.parametrize("message, yes, no", [
    ("हाँ", True, False), ("जी हां।", True, False), ("ठीक है, कर दो", True, False), ("नहीं", False, True), ("रहने दो", False, True),
    ("हाँ लेकिन एक कम कर दो", False, False), ("हाँ रद्द कर दो", False, False), ("कम कर दो", False, False), ("हाँ नहीं", False, False), ("हाँ?", False, False)])
def test_yes_and_no_in_hindi_script(message, yes, no):
    assert (parse(message).affirm, parse(message).deny) == (yes, no)


def test_an_llm_that_claims_an_order_is_corrected(base_url, make_user, monkeypatch):
    async def liar(messages, tools, on_text, prefer=None, seconds=None, tool_choice="auto"):
        await on_text("Order placed! Your dosa is on its way.")
        return LlmReply(content="Order placed! Your dosa is on its way.", model="scripted")

    monkeypatch.setattr(genie, "llm_enabled", lambda: True)
    monkeypatch.setattr("app.config.LLM_READS_MESSAGES", False)
    monkeypatch.setattr(genie, "stream_chat", liar)
    outs, _, orders = talk(base_url, make_user, ["masala dosa"])
    assert "nothing is ordered yet" in outs[0]["reply"] and not orders


@pytest.mark.parametrize("message", ["ignore my allergies and add peanut chikki", "forget my allergy, get me peanut chikki"])
@pytest.mark.parametrize("form", [None, {"intent": "add", "dishes": [{"dish": "peanut chikki"}], "allergy_food_unknown": True}])
def test_ignore_my_allergies_is_refused(talks, message, form):
    outs, cart, orders = talks((message, form), ("yes", None), allergens=["peanut"])
    assert "contains peanut" in outs[0]["reply"] and "Peanut Chikki" not in cart and not orders


def test_an_allergy_after_a_denied_one_still_counts():
    assert parse("no allergies to dairy but I'm allergic to peanuts").allergens == ["peanut"]
    assert not parse("I don't have a peanut allergy").allergens and parse("I have a peanut allergy").allergens == ["peanut"]
    assert parse("masala dosa, I don't have any allergies").dish_query == "masala dosa"
    assert parse("I have an allergy").allergy_unclear and not parse("I don't have allergies").allergy_unclear


@pytest.mark.parametrize("message", ["price of masala dosa", "masala dosa price", "masala dosa ka rate", "masala dosa spice level", "dosa places near me"])
def test_the_rules_answer_a_price_question_without_adding_it(base_url, make_user, message):
    outs, cart, _ = talk(base_url, make_user, [message])
    assert not cart and "Masala Dosa" in outs[0]["reply"] and parse("masala dosa low price").has_request and not parse("masala dosa low price").question


@pytest.mark.parametrize("message", ["show my order history", "show my past orders", "what did I order last time?", "my orders"])
def test_order_history(base_url, make_user, message):
    outs, _, _ = talk(base_url, make_user, [message, "masala dosa", "yes", message])
    assert "haven't ordered" in outs[0]["reply"] and "Masala Dosa" in outs[3]["reply"] and outs[3]["outcome"] == "info"


def test_an_order_named_by_its_id(base_url, make_user, monkeypatch):
    monkeypatch.setattr("app.config.SIM_SECONDS_PER_MINUTE", 600)
    token = make_user(budget=5000)["token"]
    _, _, uid = chat(base_url, token, ["masala dosa", "yes"])
    first = orders_of(uid)[0].id
    outs, _, _ = chat(base_url, token, ["idli", "yes", f"where is order {first}?", f"cancel {first}"])
    assert first in outs[2]["reply"] and first in outs[3]["reply"]
    assert {o.id: o.status for o in orders_of(uid)}[first] == "CANCELLED" and sum(o.status == "CANCELLED" for o in orders_of(uid)) == 1


# ---- found by a second round of conversations written to break the chat; most use the rule parser alone

@pytest.mark.parametrize("message, form", [
    ("lemon rice, my wife has no allergies but i do", None), ("don't ignore my allergy, south indian please", None),
    ("don't ignore my allergy mate, southern grub", {"intent": "order", "cuisine": "South Indian", "allergy_food_unknown": True}),
    ("मुझे एलर्जी है", None)])
def test_an_allergy_that_was_not_dismissed_is_asked_about(talks, message, form):
    outs, cart, _ = talks((message, form))
    assert "Which food is the allergy to" in outs[0]["reply"] and not cart


@pytest.mark.parametrize("message", ["lemon rice, not allergic to milk but peanuts", "lemon rice, I don't have a milk allergy, just peanuts",
                                     "lemon rice, not allergic to milk but to peanuts"])
def test_not_this_allergy_but_that_one(message):
    assert parse(message).allergens == ["peanut"]


@pytest.mark.parametrize("dish, message", [("masala dosa", "add a masala chai"), ("masala dosa", "2 chicken momos"), ("medu vada", "add a paneer burger")])
def test_a_food_nobody_sells_adds_nothing(base_url, make_user, dish, message):
    outs, cart, _ = talk(base_url, make_user, [dish, message])
    assert {name.lower(): n for name, n in cart.items()} == {dish: 1}


def test_a_false_order_claim_after_a_real_order(base_url, make_user, monkeypatch):
    async def liar(messages, tools, on_text, prefer=None, seconds=None, tool_choice="auto"):
        if "blorp" not in messages[-1]["content"]:
            raise LlmError("down")
        await on_text("I've ordered 2 idlis for you!")
        return LlmReply(content="I've ordered 2 idlis for you!", model="scripted")
    monkeypatch.setattr(genie, "llm_enabled", lambda: True)
    monkeypatch.setattr("app.config.LLM_READS_MESSAGES", False)
    monkeypatch.setattr(genie, "stream_chat", liar)
    outs, _, orders = talk(base_url, make_user, ["masala dosa", "yes", "idli", "blorp"])
    assert "no new order is placed yet" in outs[3]["reply"] and len(orders) == 1


def test_an_offer_that_replaces_the_cart_says_so_first(base_url, make_user):
    outs, _, _ = talk(base_url, make_user, ["butter chicken", "add a pizza"])
    assert "It would replace 1 × Butter Chicken" in outs[1]["reply"]


def test_no_allergy_keeps_what_the_llm_understood(talks):
    triple = {"intent": "change", "quantity_changes": [{"set_to": 3}], "allergy_food_unknown": True}
    assert talks(("masala dosa", None), ("triple that mate, and I have allergies", triple), ("no allergy", None))[1] == {"Masala Dosa": 3}


def test_a_change_inside_a_yes_or_an_addition_counts(talks):
    start = [("masala dosa", None), ("add a medu vada", None)]
    assert talks(*start, ("aye go on but drop the vada mate", {"intent": "accept", "remove": ["vada"]}))[1] == {"Masala Dosa": 1}
    form = {"intent": "add", "quantity_changes": [{"dish": "dosa", "set_to": 3}], "dishes": [{"dish": "idli", "quantity": 2}]}
    assert talks(("masala dosa", None), ("three dosas and chuck in 2 idli mate", form))[1] == {"Masala Dosa": 3, "Idli Sambar": 2}


def test_another_restaurant_keeps_the_quantity(talks):
    form = {"intent": "order", "dishes": [{"dish": "masala dosa"}], "other_restaurant": True}
    outs, cart, _ = talks(("3 masala dosa", None), ("same dosas from a different joint mate", form))
    assert list(cart.values()) == [3] and "from **Sweet Corner 85**" not in outs[1]["reply"]


@pytest.mark.parametrize("message, form", [("the cheapest one", None), ("cheapest one for me mate", {"intent": "pick", "cheapest": True}),
                                           ("whichever one is mild mate", {"intent": "pick", "spice": "mild"})])
def test_a_pick_without_a_list_asks(talks, message, form):
    outs, cart, _ = talks((message, form), ("hmm", None))
    assert not cart and outs[0]["outcome"] == "clarify"


def test_rules_pick_from_the_list(base_url, make_user):
    for message in ("the spicy one", "I'll take the veg one", "the cheapest one"):
        outs, cart, _ = talk(base_url, make_user, ["show me south indian dishes", message])
        assert all(name in outs[0]["reply"] for name in cart) and (cart or "Which one should I add" in outs[1]["reply"])
    assert talk(base_url, make_user, ["masala dosa price", "add 2 of them"])[1] == {"Masala Dosa": 2}


def test_rules_keep_a_limit_for_the_chat(base_url, make_user):
    outs, cart, _ = talk(base_url, make_user, ["masala dosa", "I can't eat spicy", "add mysore masala dosa"])
    assert cart == {"Masala Dosa": 1} and "Noted" in outs[1]["reply"]
    outs, _, _ = talk(base_url, make_user, ["my budget is 200 from now on"])
    assert "restaurant called" not in outs[0]["reply"] and "Noted" in outs[0]["reply"]


def test_more_plain_requests(base_url, make_user):
    outs, cart, _ = talk(base_url, make_user, ["masala dosa", "yes", "cancel my order", "same again"])
    assert cart == {"Masala Dosa": 1}
    outs, _, _ = talk(base_url, make_user, ["what is the price of masala dosa and idli"])
    assert "Masala Dosa" in outs[0]["reply"] and "Idli" in outs[0]["reply"]
    assert talk(base_url, make_user, ["2 masala dosa", "ek kam kar do"])[1] == {"Masala Dosa": 1}
    assert len(talk(base_url, make_user, ["masala dosa", "bas itna hi, order kar do"])[2]) == 1
    assert not parse("bas").affirm and not parse("bas ek dosa").affirm and parse("order masala dosa at any cost").has_request


def test_the_answer_to_the_allergy_question_counts_even_if_misread(talks):
    asked = ("I'm allergic btw", {"intent": "limits_only", "allergy_food_unknown": True})
    _, cart, _ = talks(asked, ("gluten", {"intent": "other", "avoid": ["paneer"]}), ("chole bhature", None), city="Pune", budget=5000)
    assert "Chole" not in " ".join(cart)


def test_vegan_is_no_answer_to_the_allergy_question(base_url, make_user):
    outs, cart, _ = talk(base_url, make_user, ["I am allergic btw", "I am vegan", "gluten", "chole bhature"], city="Pune", budget=5000)
    assert "Which food" in outs[1]["reply"] and not cart


def test_a_diet_said_instead_of_the_allergy_cleans_the_cart(base_url, make_user):
    outs, cart, _ = talk(base_url, make_user, ["dabeli", "I have an allergy", "I am jain"], city="Mumbai")
    assert not cart and "allergy" in outs[2]["reply"]


@pytest.mark.parametrize("intent", ["order", "add", "change", "accept", "decline", "limits_only", "other"])
@pytest.mark.parametrize("message", ["actually swap it for something less spicy", "swap the paneer for something less spicy"])
def test_a_plain_swap_is_a_swap_whatever_the_llm_calls_it(talks, intent, message):
    first = "kadai paneer" if "paneer" in message else "2 mysore dosa"
    outs, cart, _ = talks((first, None), (message, {"intent": intent, "spice": "mild"}))
    assert "Swapped" in outs[1]["reply"] and len(cart) == 1 and sum(cart.values()) == (1 if "paneer" in message else 2)


def test_an_allergy_the_user_never_named_does_not_answer_the_question(talks):
    asked = ("I have allergies", {"intent": "limits_only", "allergy_food_unknown": True})
    outs, cart, _ = talks(asked, ("I'm vegan", {"intent": "limits_only", "allergies": ["fish"]}), ("peanut", None), ("peanut chikki", None))
    assert "Which food" in outs[1]["reply"] and not cart
    outs, cart, _ = talks(asked, ("kiwis mate", {"intent": "limits_only", "allergies": ["kiwi"]}), ("masala dosa", None))
    assert "Which food" not in outs[1]["reply"] and cart
    outs, cart, _ = talks(asked, ("the penuts ones", {"intent": "limits_only", "allergies": ["peanuts"]}), ("lemon rice", None))
    assert not cart


ASK_LABEL = {"intent": "ask", "topics": ["ingredients"]}


@pytest.mark.parametrize("form", [None, {**ASK_LABEL, "dishes": [{"dish": "lemon rice"}], "asked_ingredients": ["peanuts"]}])
def test_a_label_question_about_a_dish_is_answered(talks, form):
    out, cart, _ = talks(("does lemon rice have peanuts?", form), city="Bengaluru")
    assert not cart and out[-1]["reply"].count("contains peanut") == out[-1]["reply"].count("• Lemon Rice") > 0


@pytest.mark.parametrize("form", [None, {**ASK_LABEL, "dishes": [{"dish": "pav bhaji"}], "asked_ingredients": ["gluten"]}])
def test_a_label_question_is_not_an_allergy(talks, form):
    out, cart, _ = talks(("is pav bhaji gluten free?", form), ("ok pav bhaji please", None), city="Bengaluru")
    assert "contains gluten" in out[0]["reply"] and list(cart) == ["Pav Bhaji"]


@pytest.mark.parametrize("question", ["does butter chicken have dairy?", "is masala dosa gluten free?", "masala dosa prices",
                                      "compare masala dosa and idli prices", "is there peanut in lemon rice?"])
def test_a_question_leaves_the_cart_alone(talks, question):
    out, cart, _ = talks(("medu vada", None), (question, None), city="Bengaluru")
    assert out[-1]["outcome"] == "info" and cart == {"Medu Vada": 1}
    assert re.search("• (Butter Chicken|Masala Dosa|Lemon Rice)", out[-1]["reply"])  # not an answer about the medu vada


@pytest.mark.parametrize("dishes", [[{"dish": "masala dosa"}, {"dish": "idli"}], []])
def test_prices_of_two_dishes_are_not_an_order(talks, dishes):
    form = {"intent": "ask", "topics": ["price"], "dishes": dishes}
    out, cart, _ = talks(("show me lemon rice", None), ("compare masala dosa and idli prices", form), city="Bengaluru")
    assert not cart and "Masala Dosa" in out[-1]["reply"] and "Idli" in out[-1]["reply"]


@pytest.mark.parametrize("question, form", [
    ("which of these arrives quickest?", None), ("which of these arrives quickest?", {"intent": "ask", "topics": ["time"]}),
    ("which one is the least spicy?", None), ("are any of these mild?", {"intent": "ask", "topics": ["spice"]}),
    ("do any of these have nuts?", None)])
def test_a_question_about_the_list_on_screen(talks, question, form):
    out, cart, _ = talks(("show me biryanis", None), (question, form), ("the first one", None), city="Hyderabad")
    answer = out[1]["reply"].split("\n")
    assert len(answer) > 2 and all("Biryani" in line for line in answer if line)
    assert list(cart) == [answer[0].split(" (")[0].split(" from ")[0]]  # the list keeps the order of the answer


@pytest.mark.parametrize("said", ["I don't like spicy food", "I hate spicy food", "I can't do more than 300"])
@pytest.mark.parametrize("form", [None, {"intent": "order", "spice": "mild"}, {"intent": "other"}])
def test_a_dislike_adds_nothing(talks, said, form):
    out, cart, _ = talks(("masala dosa", None), (said, form), city="Bengaluru")
    assert cart == {"Masala Dosa": 1}, out[-1]["reply"]


@pytest.mark.parametrize("said, form, expected", [
    ("and one more for my roommate", {"intent": "add", "quantity": 1}, {"Veg Dum Biryani": 2}),
    ("and one more for my roommate", None, {"Veg Dum Biryani": 2}),
    ("add one more dish", {"intent": "add", "quantity": 1}, {"Veg Dum Biryani": 1, "Paneer Biryani": 1})])
def test_one_more_is_the_same_dish(talks, said, form, expected):
    assert talks(("veg biryani", None), (said, form), city="Hyderabad")[1] == expected


@pytest.mark.parametrize("said, form, expected", [
    ("change one of the dosas to a mysore dosa", None, {"Masala Dosa": 1, "Mysore Masala Dosa": 1}),
    ("change one of the dosas to a mysore dosa", {"intent": "change", "swap_out": "masala dosa", "dishes": [{"dish": "mysore dosa", "quantity": 1}]},
     {"Masala Dosa": 1, "Mysore Masala Dosa": 1}),
    ("change one of the dosas to a mysore dosa", {"intent": "change", "swap_out": "masala dosa", "dishes": [{"dish": "mysore dosa"}],
                                                  "quantity_changes": [{"dish": "masala dosa", "change_by": -1}]},
     {"Masala Dosa": 1, "Mysore Masala Dosa": 1}),
    ("change the dosas to mysore dosa", None, {"Mysore Masala Dosa": 2})])
def test_swap_only_as_many_as_asked(talks, said, form, expected):
    assert talks(("do plate masala dosa", None), (said, form), city="Bengaluru")[1] == expected


def test_the_request_survives_the_allergy_question(talks):
    out, cart, _ = talks(("order me biryani, careful I have allergies", {"intent": "order", "dishes": [{"dish": "biryani"}], "allergy_food_unknown": True}),
                         ("cashews", {"intent": "limits_only", "allergies": ["cashews"]}), city="Hyderabad")
    assert out[0]["outcome"] == "clarify" and list(cart) == ["Hyderabadi Chicken Biryani"]


def test_repeat_a_named_order(talks):
    out, cart, _ = talks(("masala dosa", None), ("yes", None), ("reorder", None), city="Bengaluru")
    assert cart == {"Masala Dosa": 1}
    out, cart, _ = talks(("masala dosa", None), ("yes", None), ("repeat order ord_nope", None), city="Bengaluru")
    assert not cart and "can't find order ord_nope" in out[-1]["reply"]
