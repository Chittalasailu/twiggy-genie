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


# ------------------------------------------------------------------ charges, budget on item total, opening hours

def test_charges_add_up_and_scale_with_distance(monkeypatch):
    monkeypatch.setattr(config, "DELIVERY_BASE_FEE", 25)
    monkeypatch.setattr(config, "DELIVERY_BASE_KM", 3.0)
    monkeypatch.setattr(config, "DELIVERY_PER_KM", 7.0)
    monkeypatch.setattr(config, "DELIVERY_FEE_CAP", 75)
    monkeypatch.setattr(config, "PLATFORM_FEE", 5)
    monkeypatch.setattr(config, "GST_PERCENT", 5.0)
    near = commerce.charges_for(400, 2.0)
    assert (near.delivery_fee, near.platform_fee, near.gst, near.payable) == (25, 5, 20, 450)
    far = commerce.charges_for(400, 6.5)  # 3.5 km over the base: 25 + ceil(24.5)
    assert far.delivery_fee == 50 and far.payable == 400 + 50 + 5 + 20
    assert commerce.charges_for(400, 40.0).delivery_fee == 75  # capped
    assert commerce.charges_for(0, 5.0).payable == 0


def test_preview_and_order_carry_the_same_charges(db):
    u = user(db, budget=5000)
    commerce.add_to_cart(db, u, "D0001", 2)
    cart = commerce.cart_out(db, u)
    prev = commerce.preview_order(db, u)
    c = prev.charges
    assert prev.total == cart.total == c.item_total  # `total` stays the item total
    assert c.payable == c.item_total + c.delivery_fee + c.platform_fee + c.gst
    order = commerce.place_order(db, u, prev.confirmation_id)
    assert order.total == prev.total and order.charges == c


def test_fees_do_not_trigger_the_second_confirmation(db):
    """Item total inside the budget, payable above it because of fees and GST: one yes is enough."""
    probe = user(db, budget=5000)
    commerce.add_to_cart(db, probe, "D0001", 1)
    c = commerce.preview_order(db, probe).charges
    u = user(db, budget=c.item_total)  # exactly on budget; same city and address, so the same charges
    commerce.add_to_cart(db, u, "D0001", 1)
    assert not commerce.cart_out(db, u).warnings
    prev = commerce.preview_order(db, u)
    assert prev.total == u.budget < prev.charges.payable
    assert not prev.requires_second_confirmation
    assert commerce.place_order(db, u, prev.confirmation_id).status == "PLACED"

    over = user(db, budget=c.item_total - 1)  # one rupee of food over budget: ask again
    commerce.add_to_cart(db, over, "D0001", 1)
    prev, u = commerce.preview_order(db, over), over
    assert prev.requires_second_confirmation
    with pytest.raises(CommerceError) as exc:
        commerce.place_order(db, u, prev.confirmation_id)
    assert exc.value.code == "SECOND_CONFIRMATION_REQUIRED"
    assert commerce.place_order(db, u, prev.confirmation_id, second_confirmation=True).status == "PLACED"


def test_schedule_status_handles_midnight(db):
    from datetime import datetime, timezone
    r = Restaurant(id="RX", name="Late", city="Pune", cuisine="X", description="", lat=0, lng=0, rating=4,
                   open_hours="18:00-02:00", is_open=True, price_band=1)
    at = lambda hh, mm: datetime(2026, 12, 22, hh, mm, tzinfo=commerce.IST).astimezone(timezone.utc)
    assert commerce.schedule_status(r, at(1, 30)) == (True, "closes at 02:00")
    assert commerce.schedule_status(r, at(10, 0)) == (False, "opens at 18:00")
    assert commerce.schedule_status(r, at(19, 0))[0]


def test_open_by_schedule_is_information_unless_enforced(db, monkeypatch):
    u = user(db)
    everyone = commerce.search_restaurants(db, u, limit=25)
    by_hours = commerce.search_restaurants(db, u, open_by_schedule_only=True, limit=25)
    assert all(r.open_by_schedule for r in by_hours.restaurants)
    assert {r.id for r in by_hours.restaurants} <= {r.id for r in everyone.restaurants}
    assert all(r.hours_note for r in everyone.restaurants)
    assert all(r.is_open for r in everyone.restaurants)  # is_open decides ordering, not the schedule


def test_missing_columns_are_added_to_an_old_database(tmp_path):
    """The live Postgres was created before `charges` existed; startup must add the column."""
    from sqlalchemy import create_engine, inspect, text

    from app import seed
    old = create_engine(f"sqlite:///{(tmp_path / 'old.db').as_posix()}")
    with old.begin() as conn:
        conn.execute(text("CREATE TABLE orders (id VARCHAR(40) PRIMARY KEY, total INTEGER)"))
        conn.execute(text("CREATE TABLE confirmations (id VARCHAR(48) PRIMARY KEY, total INTEGER)"))
    real = seed.engine
    try:
        seed.engine = old
        assert sorted(seed.add_missing_columns()) == ["confirmations.charges", "orders.charges"]
        assert seed.add_missing_columns() == []  # idempotent
    finally:
        seed.engine = real
    assert "charges" in {c["name"] for c in inspect(old).get_columns("orders")}


@pytest.mark.parametrize("city, query", [("Hyderabad", "veg biryani"), ("Chennai", "veg curry"), ("Bengaluru", "veg roll")])
def test_a_veg_query_never_returns_meat(db, city, query):
    out = commerce.search_restaurants(db, user(db, city=city), query=query, limit=25)
    assert all(d.veg_type == "veg" for r in out.restaurants for d in r.matching_dishes)
    out = commerce.search_restaurants(db, user(db, city=city), query="non-veg", limit=25)
    assert out.restaurants and all(d.veg_type != "veg" for r in out.restaurants for d in r.matching_dishes)


def test_price_sort_shows_the_cheapest_dishes(db):
    out = commerce.search_restaurants(db, user(db), cuisine="South Indian", sort_by="price", limit=25)
    for r in out.restaurants:
        allowed = [d.price for d in commerce.get_menu(db, user(db), r.id).dishes]
        assert r.matching_dishes[0].price == min(allowed)
    firsts = [r.matching_dishes[0].price for r in out.restaurants]
    assert firsts == sorted(firsts)


@pytest.mark.parametrize("a, b", [("noodle", "noodles"), ("chicken biriyani", "chicken biryani"), ("brownies", "brownie"),
                                  ("idly", "idli"), ("golgappa", "pani puri")])
def test_plurals_and_spellings_find_the_same_dishes(db, a, b):
    for city in ("Mumbai", "Delhi", "Chennai", "Bengaluru", "Pune", "Hyderabad"):
        u = user(db, city=city)
        found = [commerce.search_restaurants(db, u, query=q, limit=25).total_restaurants for q in (a, b)]
        assert found[0] == found[1]


def test_an_empty_order_id_is_not_the_latest_order(db):
    u = user(db)
    commerce.add_to_cart(db, u, "D0001")
    commerce.place_order(db, u, commerce.preview_order(db, u).confirmation_id)
    with pytest.raises(CommerceError) as e:
        commerce.cancel_order(db, u, "")
    assert e.value.code == "ORDER_NOT_FOUND"


def test_cart_warns_when_the_profile_changed(db):
    u = user(db)
    commerce.add_to_cart(db, u, "D0010")  # contains peanut
    u.allergens = ["peanut"]
    assert any("peanut" in w for w in commerce.cart_out(db, u).warnings)
