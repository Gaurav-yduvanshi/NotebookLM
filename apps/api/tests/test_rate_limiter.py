"""
tests/test_rate_limiter.py
==========================
Unit and integration tests for Day 23 Redis token-bucket rate limiters:
- Atomic token-bucket burst, fractional refill, and capacity capping
- Redis Lua script contract (`TOKEN_BUCKET_LUA`) & optional live Redis execution
- Fail-open vs fail-closed resilience on Redis errors
- X-Forwarded-For anti-spoofing protection
- Endpoint enforcement on /auth/register, /auth/login, /sources/upload-url,
  /sources/{id}/confirm, /notebooks/{id}/chat (pre-SSE + no DB write), and
  /notebooks/{id}/artifacts, with strict per-tenant isolation.
"""
from __future__ import annotations

import uuid
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.rate_limit import (
    TOKEN_BUCKET_LUA,
    InMemoryTokenBucketBackend,
    RateLimiter,
    RateLimitPolicy,
    RedisTokenBucketBackend,
    extract_client_ip,
    get_rate_limiter,
)
from app.main import app
from app.models.orm import Message


class _FakeEvalRedis:
    """In-memory Redis double verifying the exact EVAL contract of TOKEN_BUCKET_LUA."""

    def __init__(self) -> None:
        self.hashes: dict[str, dict[str, str]] = {}
        self.pexpires: dict[str, int] = {}
        self.eval_calls: list[tuple[str, int, tuple[Any, ...]]] = []

    async def eval(self, script: str, numkeys: int, *keys_and_args: Any) -> list[Any]:
        assert script == TOKEN_BUCKET_LUA
        assert numkeys == 1
        key = str(keys_and_args[0])
        capacity = float(keys_and_args[1])
        refill_rate = float(keys_and_args[2])
        now = float(keys_and_args[3])
        cost = float(keys_and_args[4])
        self.eval_calls.append((script, numkeys, keys_and_args))

        bucket = self.hashes.get(key)
        if bucket is None:
            tokens = capacity
        else:
            prev_tokens = float(bucket["tokens"])
            last_refill = float(bucket["last_refill"])
            elapsed = max(0.0, now - last_refill)
            tokens = min(capacity, prev_tokens + elapsed * refill_rate)

        allowed = 0
        retry_after = 0.0
        if tokens >= cost:
            tokens -= cost
            allowed = 1
        else:
            retry_after = (cost - tokens) / refill_rate if refill_rate > 0 else 60.0

        reset_after = max(0.0, (capacity - tokens) / refill_rate) if refill_rate > 0 else 0.0
        ttl_ms = max(1000, int(-(-(capacity / max(refill_rate, 0.0001)) * 2000 // 1)))
        self.hashes[key] = {
            "tokens": f"{tokens:.6f}",
            "last_refill": f"{now:.6f}",
        }
        self.pexpires[key] = ttl_ms
        return [allowed, f"{tokens:.6f}", f"{retry_after:.6f}", f"{reset_after:.6f}"]


class _FailingRedisBackend:
    async def consume(self, key: str, *, capacity: int, refill_rate: float, cost: int = 1) -> Any:
        raise ConnectionError("Redis connection refused")

    async def aclose(self) -> None:
        return None


class _FakeRequest:
    def __init__(self, headers: dict[str, str] | None = None, client_host: str | None = "10.0.0.5"):
        self.headers = headers or {}
        self.client = type("_Client", (), {"host": client_host})() if client_host else None


@pytest.mark.asyncio
async def test_in_memory_token_bucket_burst_refill_and_cap() -> None:
    clock_now = [1000.0]
    backend = InMemoryTokenBucketBackend(clock=lambda: clock_now[0])
    limiter = RateLimiter(
        backend=backend,
        policies={
            "chat": RateLimitPolicy(name="chat", capacity=3, window_seconds=30, scope="user")
        },
        enabled=True,
    )

    # Burst 3 tokens (capacity=3, refill_rate=0.1 tokens/sec)
    d1 = await limiter.check("chat", "user:alice")
    d2 = await limiter.check("chat", "user:alice")
    d3 = await limiter.check("chat", "user:alice")
    assert d1.allowed and d1.remaining == 2
    assert d2.allowed and d2.remaining == 1
    assert d3.allowed and d3.remaining == 0

    # 4th immediate request rejected
    d4 = await limiter.check("chat", "user:alice")
    assert not d4.allowed
    assert d4.remaining == 0
    assert d4.retry_after_seconds == pytest.approx(10.0, rel=1e-2)
    headers = d4.to_headers(include_retry_after=True)
    assert headers["X-RateLimit-Limit"] == "3"
    assert headers["X-RateLimit-Remaining"] == "0"
    assert int(headers["Retry-After"]) >= 10

    # Advance 10 seconds -> 1 token refilled
    clock_now[0] += 10.0
    d5 = await limiter.check("chat", "user:alice")
    assert d5.allowed and d5.remaining == 0

    # Advance 1000 seconds -> capped at capacity (3), consumes 1 -> remaining 2
    clock_now[0] += 1000.0
    d6 = await limiter.check("chat", "user:alice")
    assert d6.allowed and d6.remaining == 2


@pytest.mark.asyncio
async def test_redis_token_bucket_lua_eval_contract() -> None:
    clock_now = [2000.0]
    fake_redis = _FakeEvalRedis()
    backend = RedisTokenBucketBackend(client=fake_redis, clock=lambda: clock_now[0])
    limiter = RateLimiter(
        backend=backend,
        policies={
            "upload": RateLimitPolicy(name="upload", capacity=2, window_seconds=20, scope="user")
        },
        enabled=True,
    )

    r1 = await limiter.check("upload", "user:u1")
    r2 = await limiter.check("upload", "user:u1")
    r3 = await limiter.check("upload", "user:u1")

    assert r1.allowed and r1.remaining == 1
    assert r2.allowed and r2.remaining == 0
    assert not r3.allowed
    assert len(fake_redis.eval_calls) == 3
    key = "rl:tb:upload:user:u1"
    assert key in fake_redis.hashes
    assert fake_redis.pexpires[key] >= 1000

    # Advance 10s -> 1 token refilled (2 / 20s = 0.1/s -> +1.0 token)
    clock_now[0] += 10.0
    r4 = await limiter.check("upload", "user:u1")
    assert r4.allowed


@pytest.mark.asyncio
async def test_rate_limiter_fail_open_and_fail_closed() -> None:
    from fastapi import HTTPException

    policy = {"chat": RateLimitPolicy(name="chat", capacity=5, window_seconds=60)}
    open_limiter = RateLimiter(backend=_FailingRedisBackend(), policies=policy, fail_open=True)
    decision = await open_limiter.check("chat", "user:1")
    assert decision.allowed is True
    assert decision.limit == 5

    closed_limiter = RateLimiter(backend=_FailingRedisBackend(), policies=policy, fail_open=False)
    with pytest.raises(HTTPException) as exc_info:
        await closed_limiter.check("chat", "user:1")
    assert exc_info.value.status_code == 503


@pytest.mark.asyncio
async def test_rate_limiter_disabled_bypass() -> None:
    limiter = RateLimiter(
        backend=_FailingRedisBackend(),
        policies={"chat": RateLimitPolicy(name="chat", capacity=2, window_seconds=60)},
        enabled=False,
    )
    d = await limiter.check("chat", "user:1")
    assert d.allowed is True
    assert d.remaining == 2


def test_extract_client_ip_anti_spoofing() -> None:
    req = _FakeRequest(
        headers={"X-Forwarded-For": "198.51.100.77, 10.0.0.1", "X-Real-IP": "198.51.100.88"},
        client_host="203.0.113.9",
    )
    # Untrusted proxy -> ignores spoofed headers
    assert extract_client_ip(req, trust_proxy_headers=False) == "203.0.113.9"  # type: ignore[arg-type]
    # Trusted proxy -> reads X-Forwarded-For leftmost valid IP
    assert extract_client_ip(req, trust_proxy_headers=True) == "198.51.100.77"  # type: ignore[arg-type]

    # Malformed X-Forwarded-For falls back to valid X-Real-IP / client IP
    bad_req = _FakeRequest(headers={"X-Forwarded-For": "evil;flushall"}, client_host="203.0.113.10")
    assert extract_client_ip(bad_req, trust_proxy_headers=True) == "203.0.113.10"  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_live_redis_lua_execution_if_available() -> None:
    """Execute actual TOKEN_BUCKET_LUA on live Redis if localhost:6379 is running."""
    import redis.asyncio as aioredis

    from app.core.config import settings

    client = aioredis.from_url(settings.REDIS_URL, decode_responses=True, socket_timeout=0.5)
    try:
        await client.ping()
    except Exception:
        await client.aclose()
        pytest.skip("Local Redis is not running; skipping live Lua smoke check")

    test_subject = f"test:{uuid.uuid4()}"
    backend = RedisTokenBucketBackend(client=client)
    limiter = RateLimiter(
        backend=backend,
        policies={"chat": RateLimitPolicy(name="chat", capacity=2, window_seconds=60)},
        enabled=True,
    )
    try:
        d1 = await limiter.check("chat", test_subject)
        d2 = await limiter.check("chat", test_subject)
        d3 = await limiter.check("chat", test_subject)
        assert d1.allowed and d1.remaining == 1
        assert d2.allowed and d2.remaining == 0
        assert not d3.allowed
        assert d3.retry_after_seconds > 0
    finally:
        await client.delete(limiter.build_key("chat", test_subject))
        await client.aclose()


@pytest.mark.asyncio
async def test_auth_endpoints_rate_limited_and_anti_spoofed(client: AsyncClient) -> None:
    clock_now = [3000.0]
    tight_limiter = RateLimiter(
        backend=InMemoryTokenBucketBackend(clock=lambda: clock_now[0]),
        policies={
            "auth_register": RateLimitPolicy(
                "auth_register", capacity=2, window_seconds=60, scope="ip"
            ),
            "auth_login": RateLimitPolicy(
                "auth_login", capacity=2, window_seconds=60, scope="ip"
            ),
        },
        trust_proxy_headers=False,
    )
    app.dependency_overrides[get_rate_limiter] = lambda: tight_limiter

    # Register 2 accounts -> 201 with headers, 3rd -> 429
    r1 = await client.post(
        "/auth/register",
        json={"email": "rl1@example.com", "password": "password123"},
    )
    assert r1.status_code == 201
    assert r1.headers["X-RateLimit-Limit"] == "2"
    assert r1.headers["X-RateLimit-Remaining"] == "1"

    r2 = await client.post(
        "/auth/register",
        json={"email": "rl2@example.com", "password": "password123"},
    )
    assert r2.status_code == 201
    assert r2.headers["X-RateLimit-Remaining"] == "0"

    # Spoofing X-Forwarded-For must NOT bypass IP limit
    r3 = await client.post(
        "/auth/register",
        headers={"X-Forwarded-For": "198.51.100.99"},
        json={"email": "rl3@example.com", "password": "password123"},
    )
    assert r3.status_code == 429
    assert int(r3.headers["Retry-After"]) >= 1
    assert r3.headers["X-RateLimit-Remaining"] == "0"

    # Login endpoint has its own bucket
    l1 = await client.post(
        "/auth/login", json={"email": "rl1@example.com", "password": "wrong"}
    )
    l2 = await client.post(
        "/auth/login", json={"email": "rl1@example.com", "password": "wrong"}
    )
    l3 = await client.post(
        "/auth/login", json={"email": "rl1@example.com", "password": "password123"}
    )
    assert l1.status_code == 401
    assert l2.status_code == 401
    assert l3.status_code == 429
    assert int(l3.headers["Retry-After"]) >= 1

    # Refill 30s -> 1 login token restored
    clock_now[0] += 30.0
    l4 = await client.post(
        "/auth/login", json={"email": "rl1@example.com", "password": "password123"}
    )
    assert l4.status_code == 200


@pytest.mark.asyncio
async def test_upload_confirm_artifact_and_chat_rate_limits_per_tenant(
    client: AsyncClient,
    auth_headers: dict[str, str],
    user_b_headers: dict[str, str],
    db_session: AsyncSession,
) -> None:
    tight_limiter = RateLimiter(
        backend=InMemoryTokenBucketBackend(),
        policies={
            "upload": RateLimitPolicy("upload", capacity=1, window_seconds=60, scope="user"),
            "confirm": RateLimitPolicy("confirm", capacity=1, window_seconds=60, scope="user"),
            "chat": RateLimitPolicy("chat", capacity=1, window_seconds=60, scope="user"),
            "artifact": RateLimitPolicy("artifact", capacity=1, window_seconds=60, scope="user"),
        },
    )
    app.dependency_overrides[get_rate_limiter] = lambda: tight_limiter

    nb_a_resp = await client.post("/notebooks", headers=auth_headers, json={"title": "RL A"})
    nb_a = nb_a_resp.json()["id"]
    nb_b_resp = await client.post("/notebooks", headers=user_b_headers, json={"title": "RL B"})
    nb_b = nb_b_resp.json()["id"]

    # 1. Upload URL quota: User A 1st succeeds, 2nd 429; User B still succeeds (tenant isolated!)
    u1 = await client.post(
        f"/notebooks/{nb_a}/sources/upload-url",
        headers=auth_headers,
        json={"filename": "a.pdf", "size": 1024, "mime_type": "application/pdf"},
    )
    assert u1.status_code == 200
    assert u1.headers["X-RateLimit-Remaining"] == "0"
    src_a = u1.json()["source_id"]

    u2 = await client.post(
        f"/notebooks/{nb_a}/sources/upload-url",
        headers=auth_headers,
        json={"filename": "a2.pdf", "size": 1024, "mime_type": "application/pdf"},
    )
    assert u2.status_code == 429

    ub = await client.post(
        f"/notebooks/{nb_b}/sources/upload-url",
        headers=user_b_headers,
        json={"filename": "b.pdf", "size": 1024, "mime_type": "application/pdf"},
    )
    assert ub.status_code == 200

    # 2. Confirm quota: User A 1st succeeds, 2nd 429
    c1 = await client.post(f"/sources/{src_a}/confirm", headers=auth_headers, json={})
    assert c1.status_code == 200
    c2 = await client.post(f"/sources/{src_a}/confirm", headers=auth_headers, json={})
    assert c2.status_code == 429

    # 3. Chat quota: 1st SSE succeeds with X-RateLimit headers; 2nd returns 429 BEFORE DB persist
    ch1 = await client.post(
        f"/notebooks/{nb_a}/chat",
        headers=auth_headers,
        json={"question": "First question", "source_ids": []},
    )
    assert ch1.status_code == 200
    assert ch1.headers["X-RateLimit-Limit"] == "1"
    assert ch1.headers["X-RateLimit-Remaining"] == "0"

    blocked_q = "Should be blocked before DB write"
    ch2 = await client.post(
        f"/notebooks/{nb_a}/chat",
        headers=auth_headers,
        json={"question": blocked_q, "source_ids": []},
    )
    assert ch2.status_code == 429
    assert int(ch2.headers["Retry-After"]) >= 1

    # Confirm the throttled question was NOT persisted as a user message
    stmt = select(Message).where(Message.content == blocked_q)
    msgs = (await db_session.execute(stmt)).scalars().all()
    assert msgs == []

    # 4. Artifact quota: 1st returns 400 (no ready sources, consumed 1 token), 2nd returns 429
    a1 = await client.post(
        f"/notebooks/{nb_a}/artifacts", headers=auth_headers, json={"kind": "summary"}
    )
    assert a1.status_code == 400
    a2 = await client.post(
        f"/notebooks/{nb_a}/artifacts", headers=auth_headers, json={"kind": "summary"}
    )
    assert a2.status_code == 429
