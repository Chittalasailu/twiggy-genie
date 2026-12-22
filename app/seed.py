"""Create tables and load the 120 restaurants / 3,000 dishes from data/. Idempotent."""
from __future__ import annotations

import json

from sqlalchemy import func, inspect, select, text

from . import config
from .db import Base, engine, session_scope
from .models import Dish, Restaurant


# Columns added after the first deploy. create_all() makes new tables but never alters existing ones.
_ADDED_COLUMNS = [("orders", "charges", "JSON"), ("confirmations", "charges", "JSON")]


def init_db() -> None:
    Base.metadata.create_all(engine)
    add_missing_columns()
    seed_catalog()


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


if __name__ == "__main__":
    init_db()
    print("database ready:", config.DATABASE_URL.split("@")[-1])
