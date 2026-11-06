"""
apps/api/app/core/deps.py
==========================
FastAPI dependency providers.

Key dependencies:
  - get_db:           Async DB session (from db/session.py)
  - get_current_user: Validates Bearer JWT and returns the authenticated User.

Tenant isolation guarantee:
  Every route that operates on notebooks, sources, conversations, or artifacts
  MUST call get_current_user (or a sub-dependency) and then scope all DB queries
  with `WHERE user_id = current_user.id`. Bypassing this is explicitly forbidden.
"""
from __future__ import annotations

import uuid

import structlog
from fastapi import Depends, HTTPException, Query, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_access_token
from app.db.session import get_db
from app.models.orm import User

log = structlog.get_logger(__name__)

# HTTPBearer extracts the token from the "Authorization: Bearer <token>" header
# auto_error=False allows falling back to query parameter token (for SSE EventSource)
_bearer = HTTPBearer(auto_error=False)

_CREDENTIALS_EXCEPTION = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)


async def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    token: str | None = Query(None),
    db: AsyncSession = Depends(get_db),
) -> User:
    """
    Validate the Bearer JWT and return the authenticated User row.
    Accepts token from either:
      1. 'Authorization: Bearer <token>' header
      2. '?token=<token>' query parameter (essential for browser EventSource SSE)

    Raises HTTP 401 if:
      - The token is missing, expired, or tampered.
      - The user UUID in `sub` does not exist in the database.

    Tenant isolation:
      The returned `User` object is the only legitimate source of truth for the
      authenticated user's `id`. All subsequent DB queries MUST scope by this id.
    """
    raw_token = credentials.credentials if credentials else token
    if not raw_token:
        raise _CREDENTIALS_EXCEPTION

    try:
        user_id_str = decode_access_token(raw_token)
        user_id = uuid.UUID(user_id_str)
    except (JWTError, ValueError) as exc:
        log.warning("jwt_validation_failed", error=str(exc))
        raise _CREDENTIALS_EXCEPTION from exc

    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user is None:
        log.warning("jwt_user_not_found", user_id=str(user_id))
        raise _CREDENTIALS_EXCEPTION

    return user


async def get_current_user_id(
    current_user: User = Depends(get_current_user),
) -> uuid.UUID:
    """Convenience dependency: returns just the authenticated user's UUID."""
    return current_user.id
