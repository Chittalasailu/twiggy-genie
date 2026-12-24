"""Requests as other clients write them: short filter names, "peanut free" in the query, a plain HTTP client on /mcp."""
import httpx
import pytest

from app.agent.mcp_client import McpTools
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
