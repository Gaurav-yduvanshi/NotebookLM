"""
tests/conftest.py
==================
Shared pytest fixtures for Day 2+ unit and integration tests.

Uses an in-memory SQLite async engine for fast unit tests that don't need
the full ParadeDB stack. Integration tests (marked @pytest.mark.integration)
require a live ParadeDB container and read DATABASE_URL from the environment.
"""
from __future__ import annotations

import asyncio
import os
from collections.abc import AsyncGenerator
from typing import Any
import pytest
import pytest_asyncio

# Ensure fast deterministic embeddings in unit tests
os.environ.setdefault("FAST_EMBEDDING_FALLBACK", "1")
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from app.core.rate_limit import (
    InMemoryTokenBucketBackend,
    RateLimiter,
    get_rate_limiter,
)
from app.db.session import get_db
from app.main import app
from app.models.orm import Base


# ── Async event loop (session-scoped) ─────────────────────────────────────────
@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.new_event_loop()
    yield loop
    loop.close()


# ── In-memory SQLite async engine ─────────────────────────────────────────────
@pytest_asyncio.fixture(scope="function")
async def async_engine():
    """
    Function-scoped SQLite (aiosqlite) in-memory engine.
    Creates all tables fresh for each test and drops them after.
    NOTE: VECTOR and BM25 types are not available in SQLite; tests that
    require them should use @pytest.mark.integration with a real ParadeDB DB.
    """
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    def create_tables(conn):
        """Create all declarative tables for unit tests."""
        Base.metadata.create_all(conn, checkfirst=True)

    async with engine.begin() as conn:
        await conn.run_sync(create_tables)
    yield engine
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()



@pytest_asyncio.fixture(scope="function")
async def db_session(async_engine) -> AsyncGenerator[AsyncSession, None]:
    """Async DB session scoped to a single test function."""
    session_factory = async_sessionmaker(
        bind=async_engine, class_=AsyncSession, expire_on_commit=False
    )
    async with session_factory() as session:
        yield session
        await session.rollback()


# ── FastAPI test client ────────────────────────────────────────────────────────
@pytest_asyncio.fixture(scope="function")
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """AsyncClient with the FastAPI app, DB session overridden for isolation."""
    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        yield db_session

    isolated_limiter = RateLimiter(backend=InMemoryTokenBucketBackend())
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_rate_limiter] = lambda: isolated_limiter
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac
    await isolated_limiter.aclose()
    app.dependency_overrides.clear()


@pytest_asyncio.fixture(scope="function")
async def auth_headers(client: AsyncClient) -> dict[str, str]:
    """Register and authenticate user A, returning auth headers."""
    resp = await client.post(
        "/auth/register",
        json={"email": "alice@example.com", "password": "password123"},
    )
    assert resp.status_code == 201
    token = resp.json()["token"]
    return {"Authorization": f"Bearer {token}"}


@pytest_asyncio.fixture(scope="function")
async def user_b_headers(client: AsyncClient) -> dict[str, str]:
    """Register and authenticate user B, returning auth headers."""
    resp = await client.post(
        "/auth/register",
        json={"email": "bob@example.com", "password": "password123"},
    )
    assert resp.status_code == 201
    token = resp.json()["token"]
    return {"Authorization": f"Bearer {token}"}
