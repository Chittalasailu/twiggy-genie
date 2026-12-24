"""Sign up, log in, profiles and the eval-token contract."""
from __future__ import annotations

import re
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .commerce import CommerceError
from .geo import CITY_CENTERS, normalize_city
from .guardrails import normalize_allergens, normalize_diet
from .models import User
from .schemas import EvalTokenIn, ProfileIn, ProfileOut, SignupIn
from .security import hash_password, issue_token, new_id, verify_password

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_NO_ACCOUNT = hash_password(new_id("none"))


def _validated(diet: Optional[str], allergens: Optional[list[str]], city: Optional[str]) -> dict:
    out = {}
    try:
        if diet is not None:
            out["diet"] = normalize_diet(diet)
        if allergens is not None:
            out["allergens"] = normalize_allergens(allergens)
        if city is not None:
            out["city"] = normalize_city(city)
    except ValueError as exc:
        raise CommerceError("INVALID_PROFILE", str(exc), 422) from exc
    return out


def _in_city(lat: Optional[float], lng: Optional[float], city: str) -> bool:
    if lat is None or lng is None:
        return False
    clat, clng = CITY_CENTERS[city]
    return abs(lat - clat) < 0.6 and abs(lng - clng) < 0.6


def profile_out(u: User) -> ProfileOut:
    return ProfileOut(id=u.id, email=u.email, name=u.name, diet=u.diet, allergens=list(u.allergens or []),
                      budget=u.budget, city=u.city, address_line=u.address_line, lat=u.lat, lng=u.lng)


def signup(db: Session, body: SignupIn) -> tuple[User, str]:
    email = body.email.strip().lower()
    if not _EMAIL.match(email):
        raise CommerceError("INVALID_EMAIL", "Enter a valid email address.", 422)
    if db.scalar(select(User).where(User.email == email)):
        raise CommerceError("EMAIL_TAKEN", "An account with this email already exists.", 409)
    v = _validated(body.diet, body.allergens, body.city)
    lat, lng = (body.lat, body.lng) if _in_city(body.lat, body.lng, v["city"]) else CITY_CENTERS[v["city"]]
    user = User(id=new_id("usr"), email=email, name=body.name.strip(), password_hash=hash_password(body.password),
                diet=v["diet"], allergens=v["allergens"], budget=body.budget, city=v["city"],
                address_line=body.address_line.strip(), lat=lat, lng=lng)
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:  # two sign-ups with one email at the same moment
        raise CommerceError("EMAIL_TAKEN", "An account with this email already exists.", 409) from exc
    return user, issue_token(db, user, "session")


def login(db: Session, email: str, password: str) -> tuple[User, str]:
    user = db.scalar(select(User).where(User.email == (email or "").strip().lower()))
    # Hash even for an unknown email, so the response time doesn't tell which emails have accounts.
    if not verify_password(password or "", user.password_hash if user else _NO_ACCOUNT) or user is None:
        raise CommerceError("BAD_CREDENTIALS", "Email or password is incorrect.", 401)
    return user, issue_token(db, user, "session")


def update_profile(db: Session, user: User, body: ProfileIn) -> User:
    v = _validated(body.diet, body.allergens, body.city)
    for key, value in v.items():
        setattr(user, key, value)
    if body.name is not None:
        user.name = body.name.strip()
    if body.address_line is not None:
        user.address_line = body.address_line.strip()
    if body.budget is not None:
        user.budget = body.budget
    if _in_city(body.lat, body.lng, user.city):
        user.lat, user.lng = body.lat, body.lng
    elif "city" in v or not _in_city(user.lat, user.lng, user.city):
        user.lat, user.lng = CITY_CENTERS[user.city]
    db.flush()
    return user


def create_eval_user(db: Session, body: EvalTokenIn) -> tuple[User, str]:
    v = _validated(body.diet, body.allergens or [], body.city)
    lat, lng = CITY_CENTERS[v["city"]]
    user = User(id=new_id("usr"), email=None, name="Eval user", password_hash=None, diet=v["diet"],
                allergens=v["allergens"], budget=body.budget or 500, city=v["city"],
                address_line=f"Test address, {v['city']}", lat=lat, lng=lng, is_eval=True)
    db.add(user)
    db.flush()
    return user, issue_token(db, user, "eval", ttl_days=7)
