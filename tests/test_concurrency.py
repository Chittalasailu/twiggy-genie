"""Assistants call tools in parallel, and the simulator, tracking and cancelling write the same orders."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from app import commerce, config
from app.commerce import CommerceError
from app.db import SessionLocal, session_scope
from app.models import Order, User, utcnow

from test_commerce import user


def new_user(**kw) -> str:
    with session_scope() as db:
        return user(db, budget=5000, **kw).id


def as_user(uid, fn, *args, **kwargs):
    with session_scope() as db:
        return fn(db, db.get(User, uid), *args, **kwargs)


def together(calls):
    """Run calls at the same time; returns each result or the exception it raised."""
    def safe(call):
        try:
            return call()
        except Exception as exc:
            return exc
    with ThreadPoolExecutor(len(calls)) as pool:
        return list(pool.map(safe, calls))


def cart(uid):
    return as_user(uid, lambda db, u: commerce.cart_out(db, u))


def test_parallel_adds_keep_every_item():
    for _ in range(5):
        uid = new_user()  # no cart row yet
        results = together([lambda d=d: as_user(uid, commerce.add_to_cart, d) for d in ("D0001", "D0003", "D0001", "D0001")])
        assert not [r for r in results if isinstance(r, Exception)]
        assert {i.dish_id: i.quantity for i in cart(uid).items} == {"D0001": 3, "D0003": 1}


def test_parallel_adds_never_mix_two_restaurants():
    found = as_user(new_user(), lambda db, u: commerce.search_restaurants(db, u, limit=25)).restaurants
    other = next(r for r in found if r.id != "R001").matching_dishes[0].id
    for _ in range(5):
        uid = new_user()
        results = together([lambda d=d: as_user(uid, commerce.add_to_cart, d) for d in ("D0001", other)])
        errors = [r for r in results if isinstance(r, Exception)]
        assert len(errors) == 1 and errors[0].code == "DIFFERENT_RESTAURANT"
        assert len(cart(uid).items) == 1


def test_one_confirmation_places_one_order():
    uid = new_user()
    as_user(uid, commerce.add_to_cart, "D0001")
    cid = as_user(uid, commerce.preview_order).confirmation_id
    results = together([lambda: as_user(uid, commerce.place_order, cid)] * 6)
    assert sum(not isinstance(r, Exception) for r in results) == 1
    assert all(r.code == "CONFIRMATION_USED" for r in results if isinstance(r, Exception))


def _order_placed(seconds_ago: float) -> tuple[str, str]:
    uid = new_user()
    as_user(uid, commerce.add_to_cart, "D0001")
    oid = as_user(uid, commerce.place_order, as_user(uid, commerce.preview_order).confirmation_id).order_id
    with session_scope() as db:
        db.get(Order, oid).placed_at = utcnow() - timedelta(seconds=seconds_ago)
    return uid, oid


def test_a_tick_that_read_the_order_earlier_cannot_undo_a_cancellation(monkeypatch):
    monkeypatch.setattr(config, "SIM_SECONDS_PER_MINUTE", 60)
    uid, oid = _order_placed(120)  # ACCEPTED is due but not saved yet
    late = SessionLocal()
    stale = commerce._load_order(late, late.get(User, uid), oid)
    assert as_user(uid, commerce.cancel_order, oid).status == "CANCELLED"
    commerce._sync(late, stale)
    late.commit()
    late.close()
    final = as_user(uid, commerce.track_order, oid)
    assert final.status == "CANCELLED" and [t.status for t in final.timeline] == ["PLACED", "ACCEPTED", "CANCELLED"]


def test_parallel_tracking_records_each_status_once(monkeypatch):
    monkeypatch.setattr(config, "SIM_SECONDS_PER_MINUTE", 60)
    uid, oid = _order_placed(120)
    results = together([lambda: as_user(uid, commerce.track_order, oid)] * 6)
    assert not [r for r in results if isinstance(r, Exception)]
    assert [t.status for t in as_user(uid, commerce.track_order, oid).timeline] == ["PLACED", "ACCEPTED"]


def test_preview_is_void_after_an_address_or_budget_change(db):
    for change in (dict(address_line="Somewhere else"), dict(budget=100)):
        u = user(db, budget=5000)
        commerce.add_to_cart(db, u, "D0001")
        cid = commerce.preview_order(db, u).confirmation_id
        for k, v in change.items():
            setattr(u, k, v)
        db.flush()
        with pytest.raises(CommerceError) as e:
            commerce.place_order(db, u, cid)
        assert e.value.code == "CART_CHANGED"
