"""Requests as other clients write them: short filter names, "peanut free" in the query, a plain HTTP client on /mcp."""
import json
import time
from pathlib import Path

import httpx
import pytest

from app import commerce
from app.agent.mcp_client import McpTools
from app.text import words
from app.geo import CITY_CENTERS
from tests.test_mcp_and_agent import run


def call(base_url, token, name, **args):
    async def go():
        async with McpTools(token=token, url=f"{base_url}/mcp") as tools:
            return await tools.call(name, args)
    return run(go())


def dishes(result):
    return [d for r in result.data["restaurants"] for d in r["matching_dishes"]]


def test_jain_is_a_search_word(base_url, make_user):
    token = make_user(diet="nonveg", city="Mumbai")["token"]
    found = dishes(call(base_url, token, "search_restaurants", query="jain food"))
    assert found and all(d["jain_friendly"] and d["veg_type"] == "veg" for d in found)


@pytest.mark.parametrize("query", ["peanut free dessert", "dessert without peanut", "dessert no peanuts", "peanut-free dessert"])
def test_a_food_the_query_rules_out_is_left_out(base_url, make_user, query):
    found = dishes(call(base_url, make_user(diet="nonveg")["token"], "search_restaurants", query=query, limit=25))
    assert found and not any("peanut" in d["allergens"] for d in found)


def test_short_argument_names(base_url, make_user):
    token = make_user(diet="nonveg", budget=5000)["token"]
    found = dishes(call(base_url, token, "search_restaurants", veg=True, price=200, rating=4, max_eta=40))
    assert found and all(d["veg_type"] == "veg" and d["price"] <= 200 and d["eta_minutes"] <= 40 for d in found)
    assert call(base_url, token, "add_to_cart", dish_id=found[0]["id"], qty=3).data["items"][0]["quantity"] == 3
    assert not call(base_url, token, "search_restaurants", colour="red").ok
    r = httpx.get(f"{base_url}/api/restaurants", params={"veg": True, "price": 200}, headers={"Authorization": f"Bearer {token}"}).json()
    assert all(d["veg_type"] == "veg" and d["price"] <= 200 for x in r["restaurants"] for d in x["matching_dishes"])


def test_an_allergen_is_named_even_when_the_restaurant_cannot_deliver(base_url, make_user):
    res = call(base_url, make_user(diet="nonveg", allergens=["shellfish"])["token"], "add_to_cart", dish_id="D0576")  # in Chennai
    assert not res.ok and res.error["code"] == "ALLERGEN_CONFLICT"


def test_a_plain_http_client_can_use_mcp(base_url, make_user):
    r = httpx.post(f"{base_url}/mcp", headers={"Authorization": f"Bearer {make_user()['token']}"},
                   json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 200 and any(t["name"] == "place_order" for t in r.json()["result"]["tools"])


def test_lenient_request_bodies(base_url):
    r = httpx.post(f"{base_url}/api/eval/token", json={"budget": None})
    assert r.status_code == 200 and r.json()["profile"]["budget"] == 500
    h = {"Authorization": f"Bearer {r.json()['token']}"}
    httpx.put(f"{base_url}/api/me", json={"address": "12 MG Road"}, headers=h).raise_for_status()
    assert httpx.get(f"{base_url}/api/me", headers=h).json()["address_line"] == "12 MG Road"
    assert httpx.post(f"{base_url}/api/orders/ord_none/cancel", headers=h).status_code == 404


@pytest.mark.parametrize("query, never", [
    ("dessert without dairy or peanut", {"dairy", "peanut"}), ("dessert, no dairy, peanuts", {"dairy", "peanut"}),
    ("dessert without any peanut", {"peanut"}), ("do not include egg", {"egg"}), ("allergic to peanuts and dairy", {"peanut", "dairy"}),
])
def test_every_allergen_the_query_rules_out(base_url, make_user, query, never):
    found = dishes(call(base_url, make_user(diet="nonveg")["token"], "search_restaurants", query=query, limit=25))
    assert not any(never & set(d["allergens"]) for d in found)
    assert found or never == {"dairy", "peanut"} and "dessert" in query  # every dessert has one of the two


def test_other_words_the_query_rules_out(base_url, make_user):
    token = make_user(diet="nonveg", city="Mumbai")["token"]
    found = dishes(call(base_url, token, "search_restaurants", query="biryani without chicken"))
    assert found and all("Biryani" in d["name"] and "Chicken" not in d["name"] for d in found)
    found = dishes(call(base_url, token, "search_restaurants", query="not spicy"))
    assert found and all(d["spice_level"] < 4 for d in found)
    assert dishes(call(base_url, token, "search_restaurants", query="biryani free delivery"))
    assert not call(base_url, token, "add_to_cart", dish_id=found[0]["id"], qty=3, quantity=1).ok


@pytest.mark.parametrize("query, wanted, allergens, words", [
    ("less spicy paneer", "paneer", [], {"spicy"}), ("nothing too spicy", "", [], {"spicy"}), ("mild biryani", "biryani", [], {"spicy"}),
    ("no peanuts, paneer biryani", "paneer biryani", ["peanut"], set()), ("not spicy, egg biryani", "egg biryani", [], {"spicy"}),
    ("without peanuts, butter chicken", "butter chicken", ["peanut"], set()), ("paneer, gluten free", "paneer", ["gluten"], set()),
    ("dairy and gluten free dessert", "dessert", ["dairy", "gluten"], set()), ("no egg, dairy, soy", "", ["egg", "dairy", "soy"], set()),
    ("biryani without chicken or mutton", "biryani", [], {"chicken", "mutton"}), ("dessert, no dishes with peanuts", "dessert", ["peanut"], set()),
    ("dessert, peanut allergy", "dessert", ["peanut"], set()), ("noodles free of soy", "noodles", ["soy"], set()),
    ("dessert not containing dairy", "dessert", ["dairy"], set()), ("not chicken but paneer", "paneer", [], {"chicken"}),
    ("anything but butter chicken", "", [], {"butter chicken"}), ("anything except dairy products", "", ["dairy"], set()),
    ("anything except biryani and dosa", "", [], {"biryani", "dosa"}), ("anything except biryani, peanut free", "", ["peanut"], {"biryani"}),
    ("anything except biryani peanut free", "", ["peanut"], {"biryani"}), ("any dessert but no peanuts", "dessert", ["peanut"], set()),
    ("nothing but biryani", "biryani", [], set()), ("I don't want anything except biryani", "biryani", [], set()),
    ("kam teekha biryani", "biryani", [], {"spicy"}), ("biryani with less spice", "biryani", [], {"spicy"}),
    ("dal, no onion no garlic", "dal jain", [], set()), ("peanut chikki", "peanut chikki", [], set()), ("free delivery", "", [], set()),
])
def test_what_a_query_wants_and_rules_out(query, wanted, allergens, words):
    left, found, others = commerce._unwanted(query)
    assert (commerce._tokens(left), set(found), others) == (commerce._tokens(wanted), set(allergens), words)


def test_limits_written_in_the_query(base_url, make_user):
    token = make_user(diet="nonveg", city="Mumbai")["token"]
    found = call(base_url, token, "search_restaurants", query="spicy veg under ₹300 in 40 minutes", limit=25)
    assert dishes(found) and all(d["price"] <= 300 and d["eta_minutes"] <= 40 and d["veg_type"] == "veg" and d["spice_level"] >= 4 for d in dishes(found))
    assert found.data["applied_filters"]["max_price"] == 300 and found.data["applied_filters"]["max_eta_minutes"] == 40
    found = dishes(call(base_url, token, "search_restaurants", query="paneer under 100", max_price=400, limit=25))
    assert any(d["price"] > 100 for d in found)  # the argument counts


def test_quantity_by_other_names_and_nulls(base_url, make_user):
    token = make_user(diet="nonveg", budget=5000)["token"]
    dish = dishes(call(base_url, token, "search_restaurants", max_price=None, price=300))[0]["id"]
    assert call(base_url, token, "add_to_cart", dish_id=dish, count=3).data["items"][0]["quantity"] == 3
    assert call(base_url, token, "update_cart_item", dish_id=dish, amount=2, quantity=None).data["items"][0]["quantity"] == 2


DATA = Path(__file__).resolve().parent.parent / "data"
RESTAURANTS = {r["id"]: r for r in json.loads((DATA / "restaurants.json").read_text())}
DISHES = json.loads((DATA / "dishes.json").read_text())


def search(base_url, make_user, query, city="Hyderabad", diet="nonveg", allergens=(), **args):
    token = make_user(diet=diet, city=city, allergens=allergens)["token"]
    return call(base_url, token, "search_restaurants", query=query, limit=25, **args).data


def test_a_long_query_is_refused_and_a_full_one_is_fast(base_url, make_user):
    token = make_user()["token"]
    res = call(base_url, token, "search_restaurants", query="dairy, " * 1400)
    assert not res.ok and res.error["code"] == "INVALID_INPUT" and "500" in res.error["message"]
    r = httpx.get(f"{base_url}/api/restaurants", params={"query": "a" * 501}, headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 422 and r.json()["error"] == "INVALID_INPUT"
    start = time.perf_counter()
    for text in ("dairy, ", "anything but a ", "except a ", "100-", "under 200 to ", "dosa junction "):
        assert call(base_url, token, "search_restaurants", query=(text * 500)[:500]).ok
    assert time.perf_counter() - start < 3


def test_null_is_not_sent_for_every_optional_argument(base_url, make_user):
    token = make_user(diet="nonveg", budget=300)["token"]
    nothing = dict.fromkeys(("query", "cuisine", "veg_only", "max_price", "min_rating", "max_eta_minutes", "min_spice", "max_spice", "city",
                             "exclude_allergens", "include_closed", "open_by_schedule_only", "sort_by", "limit"))
    dish = next(d for d in dishes(call(base_url, token, "search_restaurants", **nothing)) if d["price"] > 150)["id"]
    assert call(base_url, token, "add_to_cart", dish_id=dish, quantity=2, replace_cart=None).ok
    for name, args in (("get_menu", {"restaurant_id": None}), ("add_to_cart", {"dish_id": None}),
                       ("update_cart_item", {"dish_id": dish, "quantity": None}), ("place_order", {"confirmation_id": None})):
        assert call(base_url, token, name, **args).error["code"] == "INVALID_INPUT"
    preview = call(base_url, token, "preview_order").data
    assert preview["requires_second_confirmation"]
    refused = call(base_url, token, "place_order", confirmation_id=preview["confirmation_id"], second_confirmation=None)
    assert refused.error["code"] == "SECOND_CONFIRMATION_REQUIRED"
    assert call(base_url, token, "place_order", confirmation_id=preview["confirmation_id"], second_confirmation=True).ok
    assert call(base_url, token, "list_orders", limit=None).ok and call(base_url, token, "track_order", order_id=None).ok
    assert call(base_url, token, "cancel_order", order_id=None, reason=None).ok


def test_every_name_in_the_catalog_finds_itself(db):
    users = {}
    for city in {r["city"] for r in RESTAURANTS.values()}:
        users[city] = commerce.User(diet="nonveg", allergens=[], city=city, budget=500,
                                    lat=CITY_CENTERS[city][0], lng=CITY_CENTERS[city][1])
    for r in RESTAURANTS.values():
        for query in (r["name"], f"{r['name']} menu", f"order from {r['name']}, whatever they recommend", f"{r['name']} special"):
            found = commerce.search_restaurants(db, users[r["city"]], query=query, include_closed=True).restaurants
            assert [x.id for x in found] == [r["id"]], query
        other = next(c for c in users if c != r["city"])
        assert not commerce.search_restaurants(db, users[other], query=f"{r['name']} menu", include_closed=True).restaurants
    for name, city in {(d["name"], RESTAURANTS[d["restaurant_id"]]["city"]) for d in DISHES}:
        out = commerce.search_restaurants(db, users[city], query=name, include_closed=True, limit=25)
        assert out.exact_match and out.restaurants, (name, city)
        assert all(name.split(" (")[0] in d.name for r in out.restaurants for d in r.matching_dishes), (name, city)


def test_a_number_no_restaurant_has_is_not_an_exact_match(base_url, make_user):
    found = search(base_url, make_user, "order from Spice House 7, whatever they recommend")
    assert not found["exact_match"] and found["note"]
    found = search(base_url, make_user, "anything but Dosa Junction 7", city="Bengaluru")
    assert found["restaurants"] and "R007" not in [r["id"] for r in found["restaurants"]]


@pytest.mark.parametrize("query, price, minutes", [
    ("biryani under 300rs", 300, None), ("biryani under rupees 300", 300, None), ("biryani budget 300", 300, None),
    ("biryani between 200 and 300", 300, None), ("biryani ₹200-300", 300, None), ("biryani under 1,200", 1200, None),
    ("biryani 300 tak", 300, None), ("biryani not more than 300", 300, None), ("biryani in 30-40 minutes", None, 40),
    ("biryani between 30 and 40 minutes", None, 40), ("30 min biryani", None, 30), ("biryani within half an hour", None, 30),
    ("biryani under 300 and 40 min", 300, 40), ("biryani under 500 calories", None, None), ("biryani not less than 200", None, None),
    ("biryani not under 100", None, None), ("biryani above 200", None, None), ("biryani at least 30 minutes", None, None),
    ("Masala Point 100", None, None), ("max Masala Point 100", None, None), ("Tiffin Express 76 under 300", 300, None),
])
def test_which_numbers_are_limits(base_url, make_user, query, price, minutes):
    found = search(base_url, make_user, query)
    assert (found["applied_filters"].get("max_price"), found["applied_filters"].get("max_eta_minutes")) == (price, minutes)
    found = [d for r in found["restaurants"] for d in r["matching_dishes"]]
    assert found and all(d["price"] <= (price or 9999) and d["eta_minutes"] <= (minutes or 999) for d in found)


@pytest.mark.parametrize("query, word", [
    ("chicken biryani for two", "Chicken Biryani"), ("biryani under 300 rupees", "Biryani"), ("biryani for 2 people under 600", "Biryani"),
    ("chicken biryani in Hyderabad", "Chicken Biryani"), ("cheapest biryani", "Biryani"), ("ek biryani chahiye", "Biryani"),
    ("top rated biryani", "Biryani"), ("biryani within half an hour", "Biryani"), ("I'd like biryani", "Biryani"),
])
def test_filler_words_do_not_spoil_an_exact_match(base_url, make_user, query, word):
    found = search(base_url, make_user, query)
    assert found["exact_match"] and found["restaurants"]
    assert all(word in d["name"] for r in found["restaurants"] for d in r["matching_dishes"])


def test_words_that_match_nothing_are_not_an_exact_match(base_url, make_user):
    found = search(base_url, make_user, "sushi platter")
    assert not found["restaurants"] and not found["exact_match"]
    found = search(base_url, make_user, "biryani under 10")
    assert not found["restaurants"] and found["exact_match"]  # the words matched, the price did not
    found = search(base_url, make_user, "kuch teekha khana hai")
    assert found["exact_match"] and all(d["spice_level"] >= 4 for r in found["restaurants"] for d in r["matching_dishes"])
    assert not search(base_url, make_user, "chicken biryani in Hyderabad", city="Mumbai")["exact_match"]


def test_filler_words_are_in_no_catalog_name():
    names = " ".join(x["name"] for x in [*DISHES, *RESTAURANTS.values()])
    assert not commerce._STOPWORDS & words(names)


@pytest.mark.parametrize("query, never", [("anything but biryani", "Biryani"), ("anything except paneer", "Paneer"),
                                          ("anything except masala dosa", "Masala Dosa")])
def test_all_but_one_food(base_url, make_user, query, never):
    found = [d for r in search(base_url, make_user, query)["restaurants"] for d in r["matching_dishes"]]
    assert found and not any(never in d["name"] for d in found)


@pytest.mark.parametrize("query", ["kam teekha biryani", "biryani with less spice", "biryani, zyada teekha nahi"])
def test_less_spice(base_url, make_user, query):
    found = [d for r in search(base_url, make_user, query)["restaurants"] for d in r["matching_dishes"]]
    assert found and all("Biryani" in d["name"] and d["spice_level"] < 4 for d in found)


@pytest.mark.parametrize("query, profile, reason", [
    ("prawn curry", {"diet": "nonveg", "allergens": ["shellfish"]}, "shellfish"), ("chicken", {"diet": "veg"}, "veg"),
])
def test_the_note_says_the_profile_hid_everything(base_url, make_user, query, profile, reason):
    found = search(base_url, make_user, query, **profile, cuisine="Seafood" if query == "prawn curry" else "Biryani")
    assert not found["restaurants"] and found["hidden_for_profile"] > 0
    assert reason in found["note"] and "relax" not in found["note"].lower()
