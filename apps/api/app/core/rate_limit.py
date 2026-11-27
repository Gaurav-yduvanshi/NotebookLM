"""
apps/api/app/core/rate_limit.py
===============================
Atomic Redis Token-Bucket Rate Limiter for FastAPI endpoints (Day 23).

Design:
- Executes an atomic Lua script against Redis Hash keys (`rl:tb:{policy}:{subject}`)
  tracking floating-point `tokens` and `last_refill` timestamps with automatic `PEXPIRE`
  cleanup so idle keys never leak memory.
- Supports IP-scoped quotas (for unauthenticated auth routes before Argon2id hashing)
  and tenant-scoped (`user:{user_id}`) quotas (for upload, confirm, chat, and artifacts).
- Protects against `X-Forwarded-For` spoofing unless `RATE_LIMIT_TRUST_PROXY_HEADERS=True`.
- Emits standard `X-RateLimit-Limit`, `X-RateLimit-Remaining`, `X-RateLimit-Reset`, and
  `Retry-After` (on HTTP 429) headers.
- Fails open cleanly by default on transient Redis outages (`RATE_LIMIT_FAIL_OPEN=True`).
"""
from __future__ import annotations

import asyncio
import ipaddress
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Any, Literal, Protocol

import redis.asyncio as aioredis
import structlog
from fastapi import Depends, HTTPException, Request, status

from app.core.config import Settings, settings
from app.core.deps import get_current_user
from app.core.metrics import record_rate_limit_decision
from app.models.orm import User

log = structlog.get_logger(__name__)

# Atomic token-bucket Lua script.
# KEYS[1] = bucket key
# ARGV[1] = capacity (float/int)
# ARGV[2] = refill_rate (tokens per second)
# ARGV[3] = now (epoch seconds, float)
# ARGV[4] = cost (tokens consumed per request)
# Returns: {allowed (0|1), remaining_tokens_str, retry_after_sec_str, reset_after_sec_str}
TOKEN_BUCKET_LUA = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill_rate = tonumber(ARGV[2])
local now = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])

local data = redis.call("HMGET", key, "tokens", "last_refill")
local tokens = tonumber(data[1])
local last_refill = tonumber(data[2])

if tokens == nil or last_refill == nil then
    tokens = capacity
    last_refill = now
else
    local elapsed = math.max(0, now - last_refill)
    tokens = math.min(capacity, tokens + (elapsed * refill_rate))
    last_refill = now
end

local allowed = 0
local retry_after = 0.0
if tokens >= cost then
    tokens = tokens - cost
    allowed = 1
else
    local deficit = cost - tokens
    if refill_rate > 0 then
        retry_after = deficit / refill_rate
    else
        retry_after = 60.0
    end
end

local reset_after = 0.0
if refill_rate > 0 then
    reset_after = math.max(0.0, (capacity - tokens) / refill_rate)
end

local ttl_ms = math.max(1000, math.ceil((capacity / math.max(refill_rate, 0.0001)) * 2000))
redis.call(
    "HSET",
    key,
    "tokens", string.format("%.6f", tokens),
    "last_refill", string.format("%.6f", last_refill)
)
redis.call("PEXPIRE", key, ttl_ms)

return {
    allowed,
    string.format("%.6f", tokens),
    string.format("%.6f", retry_after),
    string.format("%.6f", reset_after)
}
"""


@dataclass(frozen=True, slots=True)
class RateLimitPolicy:
    """Token-bucket quota specification for a protected endpoint family."""

    name: str
    capacity: int
    window_seconds: int
    scope: Literal["ip", "user"] = "user"
    cost: int = 1

    @property
    def refill_rate(self) -> float:
        return self.capacity / max(1, self.window_seconds)


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    """Outcome of one token-bucket consumption check."""

    allowed: bool
    limit: int
    remaining: int
    retry_after_seconds: float
    reset_after_seconds: float

    def to_headers(self, *, include_retry_after: bool = False) -> dict[str, str]:
        headers = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(0, self.remaining)),
            "X-RateLimit-Reset": str(max(0, math.ceil(self.reset_after_seconds))),
        }
        if include_retry_after and not self.allowed:
            headers["Retry-After"] = str(max(1, math.ceil(self.retry_after_seconds)))
        return headers


class TokenBucketBackend(Protocol):
    """Abstract async token-bucket storage backend."""

    async def consume(
        self,
        key: str,
        *,
        capacity: int,
        refill_rate: float,
        cost: int = 1,
    ) -> RateLimitDecision:
        ...

    async def aclose(self) -> None:
        ...


class RedisTokenBucketBackend:
    """Atomic Redis Lua token-bucket backend."""

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        client: Any | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        self.redis_url = redis_url or settings.REDIS_URL
        self._injected_client = client
        self._owned_client: Any | None = None
        self._clock = clock or time.time

    async def _get_client(self) -> Any:
        if self._injected_client is not None:
            return self._injected_client
        if self._owned_client is None:
            self._owned_client = aioredis.from_url(
                self.redis_url,
                decode_responses=True,
                socket_timeout=1.5,
                socket_connect_timeout=1.5,
            )
        return self._owned_client

    async def consume(
        self,
        key: str,
        *,
        capacity: int,
        refill_rate: float,
        cost: int = 1,
    ) -> RateLimitDecision:
        client = await self._get_client()
        now = float(self._clock())
        raw_res = await client.eval(
            TOKEN_BUCKET_LUA,
            1,
            key,
            str(capacity),
            f"{refill_rate:.8f}",
            f"{now:.6f}",
            str(cost),
        )
        allowed = bool(int(raw_res[0]))
        remaining_tokens = float(raw_res[1])
        retry_after = float(raw_res[2])
        reset_after = float(raw_res[3])
        return RateLimitDecision(
            allowed=allowed,
            limit=capacity,
            remaining=max(0, int(math.floor(remaining_tokens + 1e-9))),
            retry_after_seconds=max(0.0, retry_after),
            reset_after_seconds=max(0.0, reset_after),
        )

    async def aclose(self) -> None:
        if self._owned_client is not None:
            try:
                await self._owned_client.aclose()
            except Exception:
                pass
            finally:
                self._owned_client = None


class InMemoryTokenBucketBackend:
    """Thread/async-safe in-memory token-bucket mirror for isolated tests."""

    def __init__(self, *, clock: Callable[[], float] | None = None) -> None:
        self._clock = clock or time.time
        self._lock = asyncio.Lock()
        # key -> (tokens, last_refill, expires_at)
        self._buckets: dict[str, tuple[float, float, float]] = {}

    async def consume(
        self,
        key: str,
        *,
        capacity: int,
        refill_rate: float,
        cost: int = 1,
    ) -> RateLimitDecision:
        now = float(self._clock())
        async with self._lock:
            # Prune expired buckets opportunistically
            expired = [k for k, (_, _, exp) in self._buckets.items() if exp <= now]
            for k in expired:
                del self._buckets[k]

            entry = self._buckets.get(key)
            if entry is None:
                tokens = float(capacity)
            else:
                prev_tokens, last_refill, _ = entry
                elapsed = max(0.0, now - last_refill)
                tokens = min(float(capacity), prev_tokens + elapsed * refill_rate)

            allowed = False
            retry_after = 0.0
            if tokens >= cost:
                tokens -= cost
                allowed = True
            else:
                deficit = cost - tokens
                retry_after = (deficit / refill_rate) if refill_rate > 0 else 60.0

            reset_after = max(0.0, (capacity - tokens) / refill_rate) if refill_rate > 0 else 0.0
            ttl_sec = max(1.0, (capacity / max(refill_rate, 0.0001)) * 2.0)
            self._buckets[key] = (tokens, now, now + ttl_sec)

            return RateLimitDecision(
                allowed=allowed,
                limit=capacity,
                remaining=max(0, int(math.floor(tokens + 1e-9))),
                retry_after_seconds=max(0.0, retry_after),
                reset_after_seconds=reset_after,
            )

    async def aclose(self) -> None:
        self._buckets.clear()


def build_policy_registry(app_settings: Settings | None = None) -> dict[str, RateLimitPolicy]:
    """Construct the canonical policy registry from application settings."""
    cfg = app_settings or settings
    return {
        "auth_register": RateLimitPolicy(
            name="auth_register",
            capacity=cfg.RATE_LIMIT_AUTH_REGISTER_CAPACITY,
            window_seconds=cfg.RATE_LIMIT_AUTH_REGISTER_WINDOW_SECONDS,
            scope="ip",
        ),
        "auth_login": RateLimitPolicy(
            name="auth_login",
            capacity=cfg.RATE_LIMIT_AUTH_LOGIN_CAPACITY,
            window_seconds=cfg.RATE_LIMIT_AUTH_LOGIN_WINDOW_SECONDS,
            scope="ip",
        ),
        "upload": RateLimitPolicy(
            name="upload",
            capacity=cfg.RATE_LIMIT_UPLOAD_CAPACITY,
            window_seconds=cfg.RATE_LIMIT_UPLOAD_WINDOW_SECONDS,
            scope="user",
        ),
        "confirm": RateLimitPolicy(
            name="confirm",
            capacity=cfg.RATE_LIMIT_CONFIRM_CAPACITY,
            window_seconds=cfg.RATE_LIMIT_CONFIRM_WINDOW_SECONDS,
            scope="user",
        ),
        "chat": RateLimitPolicy(
            name="chat",
            capacity=cfg.RATE_LIMIT_CHAT_CAPACITY,
            window_seconds=cfg.RATE_LIMIT_CHAT_WINDOW_SECONDS,
            scope="user",
        ),
        "artifact": RateLimitPolicy(
            name="artifact",
            capacity=cfg.RATE_LIMIT_ARTIFACT_CAPACITY,
            window_seconds=cfg.RATE_LIMIT_ARTIFACT_WINDOW_SECONDS,
            scope="user",
        ),
    }


def extract_client_ip(request: Request, *, trust_proxy_headers: bool | None = None) -> str:
    """
    Extract canonical client IP while preventing `X-Forwarded-For` header spoofing
    unless running behind a trusted reverse proxy (`RATE_LIMIT_TRUST_PROXY_HEADERS=True`).
    """
    trust = (
        settings.RATE_LIMIT_TRUST_PROXY_HEADERS
        if trust_proxy_headers is None
        else trust_proxy_headers
    )
    if trust:
        forwarded_for = request.headers.get("X-Forwarded-For", "")
        if forwarded_for:
            candidate = forwarded_for.split(",")[0].strip()
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
        real_ip = request.headers.get("X-Real-IP", "").strip()
        if real_ip:
            try:
                return str(ipaddress.ip_address(real_ip))
            except ValueError:
                pass

    if request.client and request.client.host:
        host = request.client.host.strip()
        try:
            return str(ipaddress.ip_address(host))
        except ValueError:
            return host[:64]

    return "unknown"


class RateLimiter:
    """High-level coordinator evaluating token-bucket policies with fail-open support."""

    KEY_PREFIX = "rl:tb"

    def __init__(
        self,
        *,
        backend: TokenBucketBackend | None = None,
        policies: dict[str, RateLimitPolicy] | None = None,
        enabled: bool | None = None,
        fail_open: bool | None = None,
        trust_proxy_headers: bool | None = None,
    ) -> None:
        self.backend: TokenBucketBackend = backend or RedisTokenBucketBackend()
        self.policies = policies or build_policy_registry()
        self.enabled = settings.RATE_LIMIT_ENABLED if enabled is None else enabled
        self.fail_open = settings.RATE_LIMIT_FAIL_OPEN if fail_open is None else fail_open
        self.trust_proxy_headers = (
            settings.RATE_LIMIT_TRUST_PROXY_HEADERS
            if trust_proxy_headers is None
            else trust_proxy_headers
        )

    @classmethod
    def build_key(cls, policy_name: str, subject: str) -> str:
        return f"{cls.KEY_PREFIX}:{policy_name}:{subject}"

    def get_policy(self, policy_name: str) -> RateLimitPolicy:
        if policy_name not in self.policies:
            raise KeyError(f"Unknown rate limit policy: {policy_name}")
        return self.policies[policy_name]

    async def check(self, policy_name: str, subject: str) -> RateLimitDecision:
        policy = self.get_policy(policy_name)
        if not self.enabled:
            return RateLimitDecision(
                allowed=True,
                limit=policy.capacity,
                remaining=policy.capacity,
                retry_after_seconds=0.0,
                reset_after_seconds=0.0,
            )

        key = self.build_key(policy.name, subject)
        try:
            decision = await self.backend.consume(
                key,
                capacity=policy.capacity,
                refill_rate=policy.refill_rate,
                cost=policy.cost,
            )
            record_rate_limit_decision(
                policy.name,
                "allowed" if decision.allowed else "rejected",
            )
            return decision
        except Exception as exc:
            log.warning(
                "rate_limit.backend_error",
                policy=policy.name,
                subject=subject,
                fail_open=self.fail_open,
                error=str(exc),
            )
            if self.fail_open:
                record_rate_limit_decision(policy.name, "fail_open_error")
                return RateLimitDecision(
                    allowed=True,
                    limit=policy.capacity,
                    remaining=policy.capacity,
                    retry_after_seconds=0.0,
                    reset_after_seconds=0.0,
                )
            record_rate_limit_decision(policy.name, "backend_error")
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Rate limiting backend temporarily unavailable",
            ) from exc

    async def aclose(self) -> None:
        await self.backend.aclose()


def get_rate_limiter(request: Request) -> RateLimiter:
    """Resolve singleton RateLimiter from app.state (overrideable in FastAPI tests)."""
    limiter = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        limiter = RateLimiter()
        request.app.state.rate_limiter = limiter
    return limiter


async def _enforce_decision(
    request: Request,
    limiter: RateLimiter,
    policy_name: str,
    subject: str,
) -> None:
    decision = await limiter.check(policy_name, subject)
    request.state.rate_limit_headers = decision.to_headers(include_retry_after=not decision.allowed)
    if not decision.allowed:
        retry_after = max(1, math.ceil(decision.retry_after_seconds))
        log.warning(
            "rate_limit.exceeded",
            policy=policy_name,
            subject=subject,
            limit=decision.limit,
            retry_after_seconds=retry_after,
            path=request.url.path,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded for {policy_name}. Retry in {retry_after} seconds.",
            headers=decision.to_headers(include_retry_after=True),
        )


def rate_limit_ip(policy_name: str) -> Any:
    """FastAPI dependency enforcing an IP-scoped token-bucket limit."""

    async def _dependency(
        request: Request,
        limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    ) -> None:
        client_ip = extract_client_ip(
            request, trust_proxy_headers=limiter.trust_proxy_headers
        )
        await _enforce_decision(request, limiter, policy_name, f"ip:{client_ip}")

    return _dependency


def rate_limit_user(policy_name: str) -> Any:
    """FastAPI dependency enforcing a tenant-scoped (`user:{id}`) token-bucket limit."""

    async def _dependency(
        request: Request,
        current_user: Annotated[User, Depends(get_current_user)],
        limiter: Annotated[RateLimiter, Depends(get_rate_limiter)],
    ) -> None:
        await _enforce_decision(request, limiter, policy_name, f"user:{current_user.id}")

    return _dependency
