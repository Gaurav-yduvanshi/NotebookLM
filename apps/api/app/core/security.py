"""
apps/api/app/core/security.py
==============================
Password hashing (Argon2id) and JWT token utilities.

Argon2id is preferred over bcrypt per OWASP 2023 recommendations:
  - Memory-hard to resist GPU/ASIC cracking.
  - Uses argon2-cffi which wraps the reference C implementation.

JWT:
  - HS256 signed with JWT_SECRET_KEY from settings.
  - Sub claim = user UUID string.
  - Exp claim = issued_at + ACCESS_TOKEN_EXPIRE_MINUTES.
"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from jose import JWTError, jwt

from app.core.config import settings

# ── Argon2id hasher (OWASP recommended parameters) ───────────────────────────
# time_cost=3 (iterations), memory_cost=65536 (64 MB), parallelism=4
_ph = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)


def hash_password(plain: str) -> str:
    """Hash a plain-text password using Argon2id. Returns the encoded hash string."""
    return _ph.hash(plain)


def verify_password(plain: str, hashed: str) -> bool:
    """
    Verify a plain-text password against an Argon2id hash.
    Returns True if correct, False otherwise. Never raises.
    """
    try:
        return _ph.verify(hashed, plain)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def needs_rehash(hashed: str) -> bool:
    """True if the hash was generated with older Argon2 params and should be rehashed."""
    return _ph.check_needs_rehash(hashed)


# ── JWT ───────────────────────────────────────────────────────────────────────

def create_access_token(user_id: uuid.UUID) -> str:
    """
    Create a signed JWT access token.

    Payload:
      sub: str(user_id)
      iat: issued-at (UTC)
      exp: expiry  (UTC, iat + ACCESS_TOKEN_EXPIRE_MINUTES)
    """
    now = datetime.now(tz=timezone.utc)
    expire = now + timedelta(minutes=settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES)
    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": expire,
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> str:
    """
    Decode and validate a JWT token.

    Returns:
        str: The user UUID extracted from the `sub` claim.

    Raises:
        JWTError: If the token is expired, tampered, or otherwise invalid.
    """
    payload = jwt.decode(
        token,
        settings.JWT_SECRET_KEY,
        algorithms=[settings.JWT_ALGORITHM],
    )
    sub: str | None = payload.get("sub")
    if sub is None:
        raise JWTError("Token missing 'sub' claim")
    return sub
