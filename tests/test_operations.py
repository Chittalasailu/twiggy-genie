"""What the free hosting depends on: no database traffic while idle, and working test logins."""
from __future__ import annotations

import httpx
from sqlalchemy import event, select

from app import commerce, seed
from app.db import engine, session_scope
from app.models import User

from test_commerce import user


def test_idle_service_does_not_poll_the_database(db, monkeypatch):
    monkeypatch.setattr(commerce, "_watch_until", 0.0)
    assert not commerce.orders_in_progress()
    u = user(db)
    commerce.add_to_cart(db, u, "D0001")
    commerce.place_order(db, u, commerce.preview_order(db, u).confirmation_id)
    assert commerce.orders_in_progress()


def test_health_does_not_touch_the_database(base_url, monkeypatch):
    monkeypatch.setattr(commerce, "_watch_until", 0.0)  # no simulator tick in between
    queries = []

    def count(*args):
        queries.append(args[2])

    event.listen(engine, "before_cursor_execute", count)
    try:
        assert httpx.get(f"{base_url}/api/health").json()["ok"]
    finally:
        event.remove(engine, "before_cursor_execute", count)
    assert not queries


def test_demo_logins_work_and_get_their_profile_back_on_start(base_url):
    seed.seed_demo_logins()
    with session_scope() as db:
        db.scalar(select(User).where(User.email == seed._DEMO_USERS[0]["email"])).diet = "nonveg"  # a visitor edited it
    seed.seed_demo_logins()
    for u in seed._DEMO_USERS:
        r = httpx.post(f"{base_url}/api/auth/login", json={"email": u["email"], "password": seed.DEMO_PASSWORD})
        assert r.status_code == 200 and r.json()["profile"]["diet"] == u["diet"]


def test_browsers_check_for_a_new_web_app_after_a_deploy(base_url):
    for path in ("/", "/app.js", "/styles.css", "/group.html"):
        r = httpx.get(base_url + path)
        assert r.headers["cache-control"] == "no-cache"
        assert httpx.get(base_url + path, headers={"If-None-Match": r.headers["etag"]}).status_code == 304
