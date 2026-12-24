"""The LLM reads messages. These tests script its reading, right and wrong, and check what Genie does with it."""
import json

import pytest

from app.agent import genie, reader
from app.agent.llm import LlmError, LlmReply
from app.agent.parser import parse
from tests.test_chat_understanding import chat, orders_of


@pytest.fixture
def reads(monkeypatch):
    """reads(form, ...): the readings the LLM returns, in order. None is a failed call."""
    monkeypatch.setattr(genie, "llm_enabled", lambda: True)
    monkeypatch.setattr("app.config.LLM_READS_MESSAGES", True)
    forms = []

    async def scripted(messages, tools, on_text, prefer=None, seconds=None, tool_choice="auto"):
        assert tools == [reader.FORM] and tool_choice == "required"
        form = forms.pop(0)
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
    ("hello there my friend", {"intent": "dance"}), ("hello there my friend", {"intent": "add", "dishes": "dosa"}),
    ("hello there my friend", None),
])
def test_a_wrong_or_missing_reading_changes_nothing(base_url, make_user, reads, message, form):
    reads(form)
    outs, cart, orders = talk(base_url, make_user, ["masala dosa", message])
    assert cart == {"Masala Dosa": 1} and not orders and outs[1]["reply"]


@pytest.mark.parametrize("message", ["yes", "ok", "no", "hi", "thanks", "2 masala dosa and an idli", "make it two", "remove one idli and one dosa"])
def test_plain_messages_do_not_wait_for_the_llm(message):
    assert not reader.worth_reading(parse(message))


def test_the_answer_to_genies_question_comes_with_the_question(base_url, make_user, reads):
    forms = reads({"intent": "order"}, {"intent": "order", "cuisine": "South Indian", "quantity": 2})
    outs, cart, _ = talk(base_url, make_user, ["fix me up with nice grub for two", "the southern kind"])
    assert outs[0]["outcome"] == "clarify" and list(cart.values()) == [2] and not forms


def test_a_message_the_llm_understood_needs_no_second_llm_call(base_url, make_user, reads):
    reads({"intent": "order", "cuisine": "South Indian", "max_total": 400})
    outs, cart, _ = talk(base_url, make_user, ["fancy some proper southern grub, four hundred tops"])
    assert cart and not outs[0]["llm_errors"] and not outs[0]["llm_planned"]
