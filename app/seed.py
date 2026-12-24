"""Create tables and load the 120 restaurants / 3,000 dishes from data/. Idempotent."""
from __future__ import annotations

import json

from sqlalchemy import func, inspect, select, text

from . import config
from .db import Base, engine, session_scope
from .geo import CITY_CENTERS
from .models import Dish, Restaurant, User
from .security import hash_password, new_id


# Columns added after the first deploy. create_all() makes new tables but never alters existing ones.
_ADDED_COLUMNS = [("orders", "charges", "JSON"), ("confirmations", "charges", "JSON")]


def init_db() -> None:
    Base.metadata.create_all(engine)
    add_missing_columns()
    seed_catalog()
    if config.DEMO_LOGINS:
        seed_demo_logins()


def add_missing_columns() -> list[str]:
    added = []
    existing = {t: {c["name"] for c in inspect(engine).get_columns(t)} for t, _, _ in _ADDED_COLUMNS}
    with engine.begin() as conn:
        for table, column, sql_type in _ADDED_COLUMNS:
            if column not in existing[table]:
                conn.execute(text(f"ALTER TABLE {table} ADD COLUMN {column} {sql_type}"))
                added.append(f"{table}.{column}")
    return added


def seed_catalog() -> int:
    with session_scope() as db:
        if db.scalar(select(func.count()).select_from(Restaurant)):
            return 0
        restaurants = json.loads((config.DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
        dishes = json.loads((config.DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
        db.add_all(Restaurant(
            id=r["id"], name=r["name"], city=r["city"], cuisine=r["cuisine"], description=r["description"],
            lat=r["lat"], lng=r["lng"], rating=r["rating"], open_hours=r["open_hours"], is_open=bool(r["is_open"]),
            price_band=r["price_band"],
        ) for r in restaurants)
        db.flush()
        db.add_all(Dish(
            id=d["id"], restaurant_id=d["restaurant_id"], name=d["name"], veg_type=d["veg_type"],
            jain_friendly=bool(d["jain_friendly"]), spice_level=int(d["spice_level"]), allergens=list(d["allergens"]),
            price=int(d["price"]), prep_minutes=int(d["prep_minutes"]), rating=float(d["rating"]),
        ) for d in dishes)
        return len(restaurants)


# Public test accounts (listed in the README) so the web app can be tried without signing up.
DEMO_PASSWORD = "twiggy-demo-2026"
_DEMO_USERS = [
    dict(email="demo.veg@twiggy.example", name="Asha", diet="veg", allergens=["peanut"], budget=500, city="Bengaluru",
         address_line="12 MG Road, Bengaluru"),
    dict(email="demo.nonveg@twiggy.example", name="Rohan", diet="nonveg", allergens=[], budget=1000, city="Mumbai",
         address_line="4 Marine Drive, Mumbai"),
]


def seed_demo_logins() -> None:
    """Anyone can log in and edit these profiles, so each start puts back the ones the README describes."""
    with session_scope() as db:
        for u in _DEMO_USERS:
            user = db.scalar(select(User).where(User.email == u["email"]))
            if user is None:
                user = User(id=new_id("usr"), password_hash=hash_password(DEMO_PASSWORD))
                db.add(user)
            lat, lng = CITY_CENTERS[u["city"]]
            for field, value in {**u, "lat": lat, "lng": lng}.items():
                setattr(user, field, value)


if __name__ == "__main__":
    init_db()
    print("database ready:", config.DATABASE_URL.split("@")[-1])
