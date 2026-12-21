"""Password hashing (scrypt) and opaque bearer tokens (stored only as SHA-256 hashes)."""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import config
from .models import AuthToken, User, as_utc, utcnow

_SCRYPT = dict(n=2**14, r=8, p=1, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, **_SCRYPT)
    return "scrypt$" + base64.b64encode(salt).decode() + "$" + base64.b64encode(digest).decode()


def verify_password(password: str, stored: Optional[str]) -> bool:
    if not stored or not stored.startswith("scrypt$"):
        return False
    _, salt_b64, digest_b64 = stored.split("$", 2)
    digest = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), **_SCRYPT)
    return hmac.compare_digest(digest, base64.b64decode(digest_b64))


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def issue_token(db: Session, user: User, kind: str = "session", ttl_days: Optional[int] = None) -> str:
    token = "tw_" + secrets.token_urlsafe(32)
    db.add(AuthToken(
        user_id=user.id,
        token_hash=_hash_token(token),
        kind=kind,
        expires_at=utcnow() + timedelta(days=ttl_days or config.TOKEN_TTL_DAYS),
    ))
    db.flush()
    return token


def user_for_token(db: Session, token: Optional[str]) -> Optional[User]:
    if not token:
        return None
    row = db.scalar(select(AuthToken).where(AuthToken.token_hash == _hash_token(token.strip())))
    if row is None or row.revoked or as_utc(row.expires_at) < utcnow():
        return None
    return db.get(User, row.user_id)


def revoke_token(db: Session, token: str) -> None:
    row = db.scalar(select(AuthToken).where(AuthToken.token_hash == _hash_token(token.strip())))
    if row is not None:
        row.revoked = True


def bearer_from_header(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    parts = value.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip() or None
    return None


def new_id(prefix: str, nbytes: int = 9) -> str:
    return f"{prefix}_{secrets.token_urlsafe(nbytes).replace('-', 'x').replace('_', 'y')}"
