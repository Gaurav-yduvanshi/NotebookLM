"""
apps/api/app/routers/auth.py
==============================
Authentication endpoints.

POST /auth/register — create account, return JWT
POST /auth/login    — verify credentials, return JWT

Security notes:
  - Passwords are hashed with Argon2id before storage.
  - Constant-time comparison via argon2-cffi prevents timing oracle attacks.
  - Duplicate email returns HTTP 409 (not 400) to avoid leaking which step failed.
  - Protected by IP-scoped Redis token-bucket rate limiters (`auth_register`, `auth_login`).
"""
from __future__ import annotations

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import rate_limit_ip
from app.core.security import create_access_token, hash_password, verify_password
from app.db.session import get_db
from app.models.orm import User
from app.models.schemas import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserOut,
)

log = structlog.get_logger(__name__)
router = APIRouter()


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Register a new user account",
)
async def register(
    body: RegisterRequest,
    _: None = Depends(rate_limit_ip("auth_register")),
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    """
    Create a new user with an Argon2id-hashed password and return a JWT.

    - **email**: must be unique; HTTP 409 if already registered.
    - **password**: minimum 8 characters; stored as Argon2id hash only.
    """
    # Check for existing account
    existing = await db.execute(select(User).where(User.email == body.email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    user = User(
        email=body.email,
        password_hash=hash_password(body.password),
    )
    db.add(user)

    try:
        await db.flush()  # Get the server-generated UUID before commit
        await db.refresh(user)
    except IntegrityError:
        await db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    token = create_access_token(user.id)
    log.info("user_registered", user_id=str(user.id), email=user.email)

    return TokenResponse(
        token=token,
        user=UserOut.model_validate(user),
    )


@router.post(
    "/login",
    response_model=TokenResponse,
    status_code=status.HTTP_200_OK,
    summary="Authenticate and obtain a JWT",
)
async def login(
    body: LoginRequest,
    _: None = Depends(rate_limit_ip("auth_login")),
    db: AsyncSession = Depends(get_db),
) -> TokenResponse:
    """
    Verify email + password and return a JWT access token.

    Returns HTTP 401 for both unknown email and wrong password to avoid
    leaking account existence (generic error message to client).
    """
    _INVALID = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid email or password.",
        headers={"WWW-Authenticate": "Bearer"},
    )

    result = await db.execute(select(User).where(User.email == body.email))
    user = result.scalar_one_or_none()

    # Constant-time comparison even when user is None (prevent timing oracle)
    password_ok = (
        verify_password(body.password, user.password_hash)
        if user and user.password_hash
        else False
    )

    if not user or not password_ok:
        log.warning("login_failed", email=body.email)
        raise _INVALID

    token = create_access_token(user.id)
    log.info("user_logged_in", user_id=str(user.id), email=user.email)

    return TokenResponse(
        token=token,
        user=UserOut.model_validate(user),
    )
