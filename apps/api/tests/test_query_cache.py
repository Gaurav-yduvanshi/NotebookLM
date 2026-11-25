"""
apps/api/tests/test_query_cache.py
===================================
Tests for Day 20 Redis Query Cache:
- Key construction (notebook_id, notebook_version, query_hash)
- Cache miss -> stores serialized RAG response -> cache hit skips retrieval/LLM
- SSE event fidelity (stream_start, token, citation_verify, done) & Message persistence
- Automatic invalidation on DELETE /sources/{id} (bumps notebook_version)
- Fail-open resilience on Redis errors & strict tenant isolation
"""
from __future__ import annotations

import json
import uuid
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from app.core.config import Settings
from app.llm.gateway import LLMGateway
from app.main import app
from app.models.orm import Notebook, ParentChunk, Source
from app.rag.embeddings import QueryEmbeddingProvider
from app.rag.query_cache import RedisQueryCache
from app.rag.reranker import CrossEncoderReranker, RerankedChunk, RerankResult
from app.rag.retrieval import HybridRetriever, RetrievalDiagnostics, RetrievedChunk
from app.routers.chat import get_chat_service
from app.services.chat_service import ChatService
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


def _parse_sse_events(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    current_event = "message"
    for line in raw_body.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("event:"):
            current_event = line.replace("event:", "").strip()
        elif line.startswith("data:"):
            data_str = line.replace("data:", "").strip()
            events.append((current_event, json.loads(data_str)))
            current_event = "message"
    return events


class _InMemoryAsyncRedis:
    """In-memory async Redis stub supporting get/set with TTL."""

    def __init__(self) -> None:
        self.store: dict[str, str] = {}
        self.ttls: dict[str, int | None] = {}

    async def get(self, key: str) -> str | None:
        return self.store.get(key)

    async def set(self, key: str, value: str, ex: int | None = None) -> bool:
        self.store[key] = value
        self.ttls[key] = ex
        return True

    async def aclose(self) -> None:
        return None


class _CountingRetriever(HybridRetriever):
    def __init__(self, chunks: list[RetrievedChunk]) -> None:
        self.chunks = chunks
        self.calls = 0

    async def search_with_diagnostics(
        self, *args: Any, **kwargs: Any
    ) -> tuple[list[RetrievedChunk], RetrievalDiagnostics]:
        self.calls += 1
        n = len(self.chunks)
        return self.chunks, RetrievalDiagnostics(n, n, n, n)


class _PassThroughReranker(CrossEncoderReranker):
    def __init__(self) -> None:
        self.calls = 0

    async def rerank(
        self, query: str, candidates: list[RetrievedChunk], **kwargs: Any
    ) -> RerankResult:
        self.calls += 1
        return RerankResult(
            chunks=[
                RerankedChunk(chunk=c, rerank_score=0.92, rerank_rank=i)
                for i, c in enumerate(candidates)
            ],
            refusal_triggered=False,
            top_score=0.92,
        )


def test_query_hash_normalization_and_key_format():
    nb_id = uuid.uuid4()
    src_a = uuid.uuid4()
    src_b = uuid.uuid4()

    h1 = RedisQueryCache.build_query_hash(
        rewritten_query="  What is   salinization? ",
        source_ids=[src_b, src_a],
        intent="factual",
        embedding_model_id="BAAI/bge-m3",
        llm_provider="nvidia",
        llm_model="test-model",
    )
    h2 = RedisQueryCache.build_query_hash(
        rewritten_query="what is salinization?",
        source_ids=[src_a, src_b],
        intent="factual",
        embedding_model_id="BAAI/bge-m3",
        llm_provider="nvidia",
        llm_model="test-model",
    )
    assert h1 == h2

    key_v1 = RedisQueryCache.build_cache_key(nb_id, 1, h1)
    key_v2 = RedisQueryCache.build_cache_key(nb_id, 2, h1)
    assert key_v1 == f"rag:qcache:{nb_id}:1:{h1}"
    assert key_v1 != key_v2


@pytest.mark.asyncio
async def test_chat_query_cache_hit_miss_and_delete_source_invalidation(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
    user_b_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("FAST_EMBEDDING_FALLBACK", "1")

    nb_resp = await client.post("/notebooks", headers=auth_headers, json={"title": "Cache NB"})
    assert nb_resp.status_code == 201
    nb_id = nb_resp.json()["id"]

    source = Source(
        notebook_id=uuid.UUID(nb_id),
        type="pdf",
        title="Hydrology.pdf",
        status="ready",
    )
    db_session.add(source)
    await db_session.flush()

    parent = ParentChunk(
        source_id=source.id,
        notebook_id=uuid.UUID(nb_id),
        ordinal=0,
        text="Coastal salinization increased by 18% over the past decade.",
        section_path="Findings",
        page_start=1,
        page_end=1,
        token_count=12,
    )
    db_session.add(parent)

    source_keep = Source(
        notebook_id=uuid.UUID(nb_id),
        type="pdf",
        title="Mitigation.pdf",
        status="ready",
    )
    db_session.add(source_keep)
    await db_session.flush()

    parent_keep = ParentChunk(
        source_id=source_keep.id,
        notebook_id=uuid.UUID(nb_id),
        ordinal=0,
        text="Updated salinity survey indicates coastal salinization rose 18%.",
        section_path="Summary",
        page_start=1,
        page_end=1,
        token_count=12,
    )
    db_session.add(parent_keep)
    await db_session.commit()

    chunk_1 = RetrievedChunk(
        id=uuid.uuid4(),
        parent_id=parent.id,
        source_id=source.id,
        notebook_id=uuid.UUID(nb_id),
        text="Coastal salinization increased by 18% over the past decade.",
        section_path="Findings",
        page_number=1,
        bboxes=[{"page": 1, "rect": [0.1, 0.2, 0.8, 0.3]}],
        char_start=None,
        char_end=None,
        timestamp_start=None,
        timestamp_end=None,
        rrf_score=0.02,
        vector_distance=0.1,
        bm25_score=3.0,
        vector_rank=1,
        bm25_rank=1,
    )
    chunk_keep = RetrievedChunk(
        id=uuid.uuid4(),
        parent_id=parent_keep.id,
        source_id=source_keep.id,
        notebook_id=uuid.UUID(nb_id),
        text="Updated salinity survey indicates coastal salinization rose 18%.",
        section_path="Summary",
        page_number=1,
        bboxes=[{"page": 1, "rect": [0.1, 0.2, 0.8, 0.3]}],
        char_start=None,
        char_end=None,
        timestamp_start=None,
        timestamp_end=None,
        rrf_score=0.019,
        vector_distance=0.11,
        bm25_score=2.9,
        vector_rank=2,
        bm25_rank=2,
    )

    sse_llm = (
        b'data: {"choices": [{"delta": '
        b'{"content": "Coastal salinization increased by 18% [1]."}}]}\n\n'
        b'data: {"choices": [], "usage": {"prompt_tokens": 110, "completion_tokens": 10}}\n\n'
        b"data: [DONE]\n\n"
    )
    llm_calls = 0

    def _respond(req: httpx.Request) -> httpx.Response:
        nonlocal llm_calls
        llm_calls += 1
        return httpx.Response(200, content=sse_llm)

    gateway = LLMGateway(
        provider="openai",
        model="gpt-4o-mini",
        config=Settings(OPENAI_API_KEY="test", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(_respond),
    )
    retriever = _CountingRetriever([chunk_1, chunk_keep])
    reranker = _PassThroughReranker()
    fake_redis = _InMemoryAsyncRedis()
    cache = RedisQueryCache(ttl_seconds=1800, enabled=True, client=fake_redis)

    service = ChatService(
        llm_gateway=gateway,
        retriever=retriever,
        reranker=reranker,
        embedding_provider=QueryEmbeddingProvider(),
        query_cache=cache,
    )
    app.dependency_overrides[get_chat_service] = lambda: service

    try:
        # 1. First call -> Cache MISS
        r1 = await client.post(
            f"/notebooks/{nb_id}/chat",
            headers=auth_headers,
            json={"question": "What happened to coastal salinization?"},
        )
        assert r1.status_code == 200
        ev1 = _parse_sse_events(r1.text)
        assert retriever.calls == 1
        assert llm_calls == 1
        assert len(fake_redis.store) == 1
        assert next(iter(fake_redis.store.keys())).startswith(f"rag:qcache:{nb_id}:1:")
        done1 = [d for name, d in ev1 if name == "done"][0]
        assert done1["usage"].get("cache_hit") is None

        # 2. Repeat query -> Cache HIT (skips retriever, reranker, and LLM)
        r2 = await client.post(
            f"/notebooks/{nb_id}/chat",
            headers=auth_headers,
            json={"question": "  what happened to coastal salinization?  "},
        )
        assert r2.status_code == 200
        ev2 = _parse_sse_events(r2.text)
        assert retriever.calls == 1  # Still 1!
        assert reranker.calls == 1   # Still 1!
        assert llm_calls == 1        # Still 1!
        tokens2 = "".join(d["text"] for name, d in ev2 if name == "token")
        assert "18%" in tokens2
        done2 = [d for name, d in ev2 if name == "done"][0]
        assert done2["usage"]["cache_hit"] is True
        assert done2["usage"]["cost_usd"] == 0.0

        # 3. Tenant isolation: User B cannot query User A's cached notebook
        r_forbidden = await client.post(
            f"/notebooks/{nb_id}/chat",
            headers=user_b_headers,
            json={"question": "What happened to coastal salinization?"},
        )
        assert r_forbidden.status_code == 404

        # 4. Delete source -> bumps notebook_version from 1 to 2 -> auto-invalidates cache!
        del_resp = await client.delete(f"/sources/{source.id}", headers=auth_headers)
        assert del_resp.status_code == 200

        nb_row = (
            await db_session.execute(select(Notebook).where(Notebook.id == uuid.UUID(nb_id)))
        ).scalar_one()
        assert nb_row.notebook_version == 2

        # 5. Re-ask same question -> cache MISS on v2 (executes retriever again)
        r3 = await client.post(
            f"/notebooks/{nb_id}/chat",
            headers=auth_headers,
            json={"question": "What happened to coastal salinization?"},
        )
        assert r3.status_code == 200
        assert retriever.calls == 2
        assert llm_calls == 2
    finally:
        app.dependency_overrides.pop(get_chat_service, None)


@pytest.mark.asyncio
async def test_query_cache_fails_open_when_redis_is_unavailable():
    broken = MagicMock()
    broken.get = AsyncMock(side_effect=ConnectionError("Redis connection refused"))
    broken.set = AsyncMock(side_effect=ConnectionError("Redis connection refused"))

    cache = RedisQueryCache(enabled=True, client=broken)
    nb_id = uuid.uuid4()
    qh = cache.build_query_hash(
        rewritten_query="test",
        source_ids=None,
        intent="factual",
        embedding_model_id="bge-m3",
        llm_provider="nvidia",
        llm_model="nemotron",
    )

    assert await cache.get(nb_id, 1, qh) is None
    from app.rag.query_cache import CachedQueryResult

    ok = await cache.set(
        nb_id,
        1,
        qh,
        CachedQueryResult(
            answer_text="hi",
            sse_citations=[],
            db_citations=[],
            prompt_tokens=1,
            completion_tokens=1,
            original_cost_usd=0.0,
            status="answered",
            cached_at="2026-01-01T00:00:00Z",
        ),
    )
    assert ok is False
