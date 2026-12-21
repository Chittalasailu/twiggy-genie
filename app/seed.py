"""Create tables and load the 120 restaurants / 3,000 dishes from data/. Idempotent."""
from __future__ import annotations

import json

from sqlalchemy import func, select

from . import config
from .db import Base, engine, session_scope
from .models import Dish, Restaurant


def init_db() -> None:
    Base.metadata.create_all(engine)
    seed_catalog()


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
