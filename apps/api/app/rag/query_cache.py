"""
apps/api/app/rag/query_cache.py
===============================
Version-aware Redis query cache for RAG answers & verified citations (Day 20).

Key format:
    rag:qcache:{notebook_id}:{notebook_version}:{query_hash}

Auto-invalidates in O(1) whenever `notebooks.notebook_version` increments on:
- Source ingestion completion (`finalize_source_ingestion`)
- Source deletion (`delete_user_source`)
- Notebook metadata update (`update_user_notebook`)

Fails open on Redis outages so chat traffic never breaks if Redis is unavailable.
"""
from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

import redis.asyncio as aioredis
import structlog

from app.core.config import settings
from app.core.metrics import record_rag_cache

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CachedQueryResult:
    """Serialized RAG answer + verified citations stored in Redis."""

    answer_text: str
    sse_citations: list[dict[str, Any]]
    db_citations: list[dict[str, Any]]
    prompt_tokens: int
    completion_tokens: int
    original_cost_usd: float
    status: str  # "answered" | "refused"
    cached_at: str

    def to_json(self) -> str:
        return json.dumps(asdict(self))

    @classmethod
    def from_json(cls, raw: str) -> CachedQueryResult:
        data = json.loads(raw)
        return cls(
            answer_text=str(data["answer_text"]),
            sse_citations=list(data.get("sse_citations") or []),
            db_citations=list(data.get("db_citations") or []),
            prompt_tokens=int(data.get("prompt_tokens") or 0),
            completion_tokens=int(data.get("completion_tokens") or 0),
            original_cost_usd=float(data.get("original_cost_usd") or 0.0),
            status=str(data.get("status") or "answered"),
            cached_at=str(data.get("cached_at") or ""),
        )


class RedisQueryCache:
    """Async fail-open Redis cache scoped by (notebook_id, notebook_version, query_hash)."""

    KEY_PREFIX = "rag:qcache"
    PROMPT_VERSION = "v1"

    def __init__(
        self,
        redis_url: str | None = None,
        *,
        ttl_seconds: int | None = None,
        enabled: bool | None = None,
        client: Any | None = None,
    ) -> None:
        self.redis_url = redis_url or settings.REDIS_URL
        self.ttl_seconds = (
            ttl_seconds if ttl_seconds is not None else settings.QUERY_CACHE_TTL_SECONDS
        )
        self.enabled = enabled if enabled is not None else settings.QUERY_CACHE_ENABLED
        self._injected_client = client

    @staticmethod
    def build_query_hash(
        *,
        rewritten_query: str,
        source_ids: Sequence[uuid.UUID] | None,
        intent: str,
        embedding_model_id: str,
        llm_provider: str,
        llm_model: str,
    ) -> str:
        """Compute deterministic SHA-256 digest over query and retrieval scope."""
        normalized_query = " ".join(rewritten_query.strip().lower().split())
        source_scope = (
            "all"
            if source_ids is None
            else ",".join(sorted(str(sid) for sid in set(source_ids)))
        )
        canonical = json.dumps(
            {
                "q": normalized_query,
                "sources": source_scope,
                "intent": intent,
                "emb": embedding_model_id,
                "provider": llm_provider,
                "model": llm_model,
                "pv": RedisQueryCache.PROMPT_VERSION,
            },
            sort_keys=True,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    @classmethod
    def build_cache_key(
        cls,
        notebook_id: uuid.UUID,
        notebook_version: int,
        query_hash: str,
    ) -> str:
        return f"{cls.KEY_PREFIX}:{notebook_id}:{notebook_version}:{query_hash}"

    async def _with_client(self) -> tuple[Any, bool]:
        if self._injected_client is not None:
            return self._injected_client, False
        client = aioredis.from_url(
            self.redis_url,
            decode_responses=True,
            socket_timeout=1.5,
            socket_connect_timeout=1.5,
        )
        return client, True

    async def get(
        self,
        notebook_id: uuid.UUID,
        notebook_version: int,
        query_hash: str,
    ) -> CachedQueryResult | None:
        """Lookup cached RAG payload; returns None on miss or Redis outage."""
        if not self.enabled:
            return None

        key = self.build_cache_key(notebook_id, notebook_version, query_hash)
        client: Any | None = None
        should_close = False
        try:
            client, should_close = await self._with_client()
            raw = await client.get(key)
            if not raw:
                record_rag_cache("miss")
                return None
            record_rag_cache("hit")
            return CachedQueryResult.from_json(raw)
        except Exception as exc:
            record_rag_cache("error")
            log.warning("query_cache.get_failed", key=key, error=str(exc))
            return None
        finally:
            if should_close and client is not None:
                try:
                    await client.aclose()
                except Exception:
                    pass

    async def set(
        self,
        notebook_id: uuid.UUID,
        notebook_version: int,
        query_hash: str,
        result: CachedQueryResult,
    ) -> bool:
        """Store RAG response in Redis with TTL; fails open on errors."""
        if not self.enabled:
            return False

        key = self.build_cache_key(notebook_id, notebook_version, query_hash)
        client: Any | None = None
        should_close = False
        try:
            client, should_close = await self._with_client()
            await client.set(key, result.to_json(), ex=self.ttl_seconds)
            return True
        except Exception as exc:
            log.warning("query_cache.set_failed", key=key, error=str(exc))
            return False
        finally:
            if should_close and client is not None:
                try:
                    await client.aclose()
                except Exception:
                    pass


def now_iso_utc() -> str:
    return datetime.now(UTC).isoformat()
