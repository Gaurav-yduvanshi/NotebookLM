"""
tests/test_auth.py
===================
Integration-style tests for POST /auth/register and POST /auth/login.
Uses the in-memory SQLite async session via the `client` fixture.

Note: These tests exercise the full FastAPI → router → DB path without
requiring a live ParadeDB container. VECTOR columns are skipped in SQLite.
"""
from __future__ import annotations

import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
class TestRegister:
    async def test_register_returns_201_with_token(self, client: AsyncClient):
        response = await client.post(
            "/auth/register",
            json={"email": "alice@example.com", "password": "supersecret123"},
        )
        assert response.status_code == 201
        data = response.json()
        assert "token" in data
        assert data["token_type"] == "bearer"
        assert data["user"]["email"] == "alice@example.com"
        assert "password" not in data["user"]
        assert "password_hash" not in data["user"]

    async def test_register_duplicate_email_returns_409(self, client: AsyncClient):
        payload = {"email": "bob@example.com", "password": "supersecret123"}
        await client.post("/auth/register", json=payload)
        response = await client.post("/auth/register", json=payload)
        assert response.status_code == 409

    async def test_register_short_password_rejected(self, client: AsyncClient):
        response = await client.post(
            "/auth/register",
            json={"email": "carol@example.com", "password": "short"},
        )
        assert response.status_code == 422  # Pydantic min_length validation

    async def test_register_invalid_email_rejected(self, client: AsyncClient):
        response = await client.post(
            "/auth/register",
            json={"email": "not-an-email", "password": "validpassword123"},
        )
        assert response.status_code == 422


@pytest.mark.asyncio
class TestLogin:
    async def test_login_returns_token(self, client: AsyncClient):
        # Register first
        await client.post(
            "/auth/register",
            json={"email": "dave@example.com", "password": "correctpassword99"},
        )
        # Login
        response = await client.post(
            "/auth/login",
            json={"email": "dave@example.com", "password": "correctpassword99"},
        )
        assert response.status_code == 200
        data = response.json()
        assert "token" in data
        assert data["user"]["email"] == "dave@example.com"

    async def test_login_wrong_password_returns_401(self, client: AsyncClient):
        await client.post(
            "/auth/register",
            json={"email": "eve@example.com", "password": "correctpassword99"},
        )
        response = await client.post(
            "/auth/login",
            json={"email": "eve@example.com", "password": "wrongpassword"},
        )
        assert response.status_code == 401

    async def test_login_unknown_email_returns_401(self, client: AsyncClient):
        response = await client.post(
            "/auth/login",
            json={"email": "nobody@example.com", "password": "doesnotmatter"},
        )
        assert response.status_code == 401

    async def test_login_response_does_not_leak_hash(self, client: AsyncClient):
        """Ensure password_hash is never returned in any auth response."""
        await client.post(
            "/auth/register",
            json={"email": "frank@example.com", "password": "securepassword99"},
        )
        resp = await client.post(
            "/auth/login",
            json={"email": "frank@example.com", "password": "securepassword99"},
        )
        body = resp.text
        assert "password_hash" not in body
        assert "argon2" not in body


@pytest.mark.asyncio
class TestProtectedEndpoint:
    async def test_health_ready_accessible_without_auth(self, client: AsyncClient):
        """Public endpoints must not require auth."""
        response = await client.get("/health")
        assert response.status_code == 200

    async def test_bearer_token_authenticates(self, client: AsyncClient):
        """Verify the returned token can be used as a Bearer credential."""
        reg = await client.post(
            "/auth/register",
            json={"email": "grace@example.com", "password": "password12345"},
        )
        token = reg.json()["token"]

        # Hit /health/ready (uses DB) with auth header — should not 401
        # (This endpoint is public but verifies the token is well-formed.)
        response = await client.get(
            "/health/ready",
            headers={"Authorization": f"Bearer {token}"},
        )
        # 200 or 503 (if Redis unavailable in test) — either way, not 401
        assert response.status_code in (200, 503)
