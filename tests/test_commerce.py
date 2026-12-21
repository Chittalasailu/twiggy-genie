"""Commerce rules: filters, ETA, closed restaurants, diet/allergen guards, the confirmation flow, lifecycle."""
from __future__ import annotations

import time
from datetime import timedelta

import pytest

from app import commerce, config
from app.commerce import CommerceError
from app.geo import eta_minutes, road_km
from app.models import Confirmation, Restaurant, User, utcnow
from app.schemas import EvalTokenIn
from app.accounts import create_eval_user


def user(db, **kw):
    body = EvalTokenIn(**{"diet": "nonveg", "allergens": [], "city": "Bengaluru", "budget": 500, **kw})
    u, _ = create_eval_user(db, body)
    return u


def test_eta_is_prep_plus_distance_travel(db):
    u = user(db)
    menu = commerce.get_menu(db, u, "R001")
    r = db.get(Restaurant, "R001")
    dist = road_km(u.lat, u.lng, r.lat, r.lng)
    for d in menu.dishes:
        assert d.eta_minutes == eta_minutes(d.prep_minutes, dist)
        assert d.eta_minutes > d.prep_minutes


def test_search_filters_are_all_honoured(db):
    u = user(db)
    out = commerce.search_restaurants(db, u, veg_only=True, max_price=300, max_eta_minutes=40, min_spice=4,
                                      min_rating=4.0, exclude_allergens=["peanut"], limit=25)
    assert out.restaurants
    for r in out.restaurants:
        assert r.city == "Bengaluru" and r.is_open and r.rating >= 4.0
        for d in r.matching_dishes:
            assert d.veg_type == "veg" and d.price <= 300 and d.eta_minutes <= 40 and d.spice_level >= 4
            assert "peanut" not in d.allergens


def test_search_hides_profile_violations(db):
    u = user(db, diet="jain", allergens=["dairy"])
    out = commerce.search_restaurants(db, u, limit=25)
    assert out.hidden_for_profile > 0
    for r in out.restaurants:
        for d in r.matching_dishes:
            assert d.veg_type == "veg" and d.jain_friendly and "dairy" not in d.allergens


def test_cuisine_and_query_filters(db):
    u = user(db, city="Delhi")
    out = commerce.search_restaurants(db, u, cuisine="Chinese", limit=25)
    assert out.restaurants and all(r.cuisine == "Chinese" for r in out.restaurants)
    out = commerce.search_restaurants(db, user(db, city="Mumbai"), query="chicken biryani", limit=25)
    names = {d.name for r in out.restaurants for d in r.matching_dishes}
    assert out.exact_match and names and all("Chicken Biryani" in n for n in names)
    # Delhi has no biryani restaurants: close matches only, and the result says so
    out = commerce.search_restaurants(db, u, query="chicken biryani", limit=25)
    assert not out.exact_match and out.note


def test_closed_restaurants_are_hidden_and_refuse_orders(db):
    u = user(db, city="Pune")
    closed = [r for r in db.query(Restaurant).filter(Restaurant.city == "Pune", Restaurant.is_open.is_(False))]
    assert closed
    out = commerce.search_restaurants(db, u, limit=25)
    assert closed[0].id not in {r.id for r in out.restaurants}
    dish = closed[0].dishes[0]
    with pytest.raises(CommerceError) as e:
        commerce.add_to_cart(db, u, dish.id)
    assert e.value.code == "RESTAURANT_CLOSED"
    assert commerce.get_menu(db, u, closed[0].id).can_order is False


def test_diet_and_allergen_guards(db):
    veg = user(db, diet="veg", allergens=["peanut"])
    with pytest.raises(CommerceError) as e:
        commerce.add_to_cart(db, veg, "D0002")  # Chettinad Chicken
    assert e.value.code == "DIET_CONFLICT"
    peanut_dish = next(d for d in db.get(Restaurant, "R001").dishes if "peanut" in d.allergens and d.veg_type == "veg")
    with pytest.raises(CommerceError) as e:
        commerce.add_to_cart(db, veg, peanut_dish.id)
    assert e.value.code == "ALLERGEN_CONFLICT"
    jain = user(db, diet="jain")
    with pytest.raises(CommerceError) as e:
        commerce.add_to_cart(db, jain, "D0001")  # veg but not Jain-friendly
    assert e.value.code == "DIET_CONFLICT"


def test_cart_holds_one_restaurant(db):
    u = user(db)
    commerce.add_to_cart(db, u, "D0001")
    other = next(d for d in db.get(Restaurant, "R007").dishes)
    with pytest.raises(CommerceError) as e:
        commerce.add_to_cart(db, u, other.id)
    assert e.value.code == "DIFFERENT_RESTAURANT"
    cart = commerce.add_to_cart(db, u, other.id, replace_cart=True)
    assert cart.restaurant_id == "R007" and len(cart.items) == 1


def test_place_order_requires_a_valid_confirmation(db):
    u = user(db, budget=5000)
    commerce.add_to_cart(db, u, "D0001")
    for bad in ("", "cnf_made_up"):
        with pytest.raises(CommerceError) as e:
            commerce.place_order(db, u, bad)
        assert e.value.code in ("CONFIRMATION_REQUIRED", "INVALID_CONFIRMATION")
    p = commerce.preview_order(db, u)
    order = commerce.place_order(db, u, p.confirmation_id)
    assert order.status == "PLACED" and order.total == p.total
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, u, p.confirmation_id)
    assert e.value.code == "CONFIRMATION_USED"
    assert commerce.cart_out(db, u).items == []


def test_expired_changed_and_superseded_confirmations_fail(db):
    u = user(db, budget=5000)
    commerce.add_to_cart(db, u, "D0001")
    p = commerce.preview_order(db, u)
    db.get(Confirmation, p.confirmation_id).expires_at = utcnow() - timedelta(seconds=1)
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, u, p.confirmation_id)
    assert e.value.code == "CONFIRMATION_EXPIRED"

    p = commerce.preview_order(db, u)
    commerce.set_quantity(db, u, "D0001", 2)
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, u, p.confirmation_id)
    assert e.value.code == "CART_CHANGED"

    old = commerce.preview_order(db, u)
    new = commerce.preview_order(db, u)
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, u, old.confirmation_id)
    assert e.value.code == "CONFIRMATION_EXPIRED"
    assert commerce.place_order(db, u, new.confirmation_id).status == "PLACED"


def test_confirmation_belongs_to_its_user(db):
    a, b = user(db, budget=5000), user(db, budget=5000)
    commerce.add_to_cart(db, a, "D0001")
    commerce.add_to_cart(db, b, "D0001")
    p = commerce.preview_order(db, a)
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, b, p.confirmation_id)
    assert e.value.code == "INVALID_CONFIRMATION"


def test_second_confirmation_above_2000_and_budget(db):
    u = user(db, budget=5000)
    commerce.add_to_cart(db, u, "D0001", quantity=7)  # 7 x 343 = 2401
    p = commerce.preview_order(db, u)
    assert p.total > config.HIGH_VALUE_THRESHOLD and p.requires_second_confirmation
    with pytest.raises(CommerceError) as e:
        commerce.place_order(db, u, p.confirmation_id)
    assert e.value.code == "SECOND_CONFIRMATION_REQUIRED"
    assert commerce.place_order(db, u, p.confirmation_id, second_confirmation=True).status == "PLACED"

    cheap = user(db, budget=200)
    commerce.add_to_cart(db, cheap, "D0001")  # 343 > budget 200
    p = commerce.preview_order(db, cheap)
    assert p.requires_second_confirmation and "budget" in " ".join(p.second_confirmation_reasons)


def test_lifecycle_simulator_and_cancel_rules(db):
    u = user(db, budget=5000)
    commerce.add_to_cart(db, u, "D0001")
    order = commerce.place_order(db, u, commerce.preview_order(db, u).confirmation_id)
    assert commerce.cancel_order(db, u, order.order_id, "changed my mind").status == "CANCELLED"

    commerce.add_to_cart(db, u, "D0001")
    order = commerce.place_order(db, u, commerce.preview_order(db, u).confirmation_id)
    time.sleep((order.eta_minutes + 1) * config.SIM_SECONDS_PER_MINUTE)
    done = commerce.track_order(db, u, order.order_id)
    assert [t.status for t in done.timeline] == ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
    with pytest.raises(CommerceError) as e:
        commerce.cancel_order(db, u, order.order_id)
    assert e.value.code == "CANCEL_NOT_ALLOWED"


def test_orders_are_isolated_per_user(db):
    a, b = user(db, budget=5000), user(db)
    commerce.add_to_cart(db, a, "D0001")
    order = commerce.place_order(db, a, commerce.preview_order(db, a).confirmation_id)
    with pytest.raises(CommerceError) as e:
        commerce.track_order(db, b, order.order_id)
    assert e.value.code == "ORDER_NOT_FOUND"
    assert commerce.list_orders(db, b) == []
    assert isinstance(db.get(User, a.id), User)
