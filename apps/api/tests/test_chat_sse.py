"""
tests/test_chat_sse.py
======================
Unit and integration tests for Day 9:
- POST /notebooks/{id}/chat SSE streaming endpoint
- stream_start pre-allocated message_id
- Incremental token streaming & done usage payload
- User & Assistant message persistence
- Selected-source filtering and validation
- Tenant boundary enforcement
- GET /notebooks/{id}/messages conversation history
"""
from __future__ import annotations

import json
import uuid
from typing import Any

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.llm.gateway import LLMGateway
from app.main import app
from app.models.orm import ParentChunk, Source
from app.rag.embeddings import QueryEmbeddingProvider
from app.rag.reranker import (
    GROUNDED_REFUSAL_MESSAGE,
    CrossEncoderReranker,
    RerankedChunk,
    RerankResult,
)
from app.rag.retrieval import HybridRetriever, RetrievalDiagnostics, RetrievedChunk
from app.routers.chat import get_chat_service
from app.services.chat_service import ChatService


def _parse_sse_events(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    """Parse raw SSE body into list of (event_name, data_dict) tuples."""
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


class _MockRetriever(HybridRetriever):
    """Stub retriever returning sample chunks."""

    def __init__(self, chunks: list[RetrievedChunk] | None = None) -> None:
        self.chunks = chunks or []
        self.last_search_kwargs: dict[str, Any] = {}

    async def search(self, *args: Any, **kwargs: Any) -> list[RetrievedChunk]:
        source_ids = kwargs.get("source_ids")
        if source_ids == []:
            return []
        return self.chunks

    async def search_with_diagnostics(
        self,
        *args: Any,
        **kwargs: Any,
    ) -> tuple[list[RetrievedChunk], RetrievalDiagnostics]:
        self.last_search_kwargs = kwargs
        chunks = await self.search(*args, **kwargs)
        return chunks, RetrievalDiagnostics(
            vector_results=len(chunks),
            bm25_results=len(chunks),
            merged_results=len(chunks) * 2,
            unique_chunks=len(chunks),
        )

    async def search_representative_with_diagnostics(
        self,
        *args: Any,
        **kwargs: Any,
    ) -> tuple[list[RetrievedChunk], RetrievalDiagnostics]:
        chunks = await self.search(*args, **kwargs)
        return chunks, RetrievalDiagnostics(0, 0, len(chunks), len(chunks))


class _MockReranker(CrossEncoderReranker):
    """Stub reranker returning scored candidates or refusal."""

    def __init__(self, score: float = 0.85) -> None:
        self.score = score

    async def rerank(
        self,
        query: str,
        candidates: list[RetrievedChunk],
        **kwargs: Any,
    ) -> RerankResult:
        if not candidates or self.score < 0.25:
            return RerankResult(
                chunks=[],
                refusal_triggered=True,
                refusal_message=GROUNDED_REFUSAL_MESSAGE,
                top_score=self.score,
            )
        reranked = [
            RerankedChunk(chunk=c, rerank_score=self.score, rerank_rank=i)
            for i, c in enumerate(candidates)
        ]
        return RerankResult(
            chunks=reranked,
            refusal_triggered=False,
            top_score=self.score,
        )


def _make_sample_chunk(
    notebook_id: uuid.UUID,
    source_id: uuid.UUID,
    parent_id: uuid.UUID | None = None,
) -> RetrievedChunk:
    return RetrievedChunk(
        id=uuid.uuid4(),
        parent_id=parent_id or uuid.uuid4(),
        source_id=source_id,
        notebook_id=notebook_id,
        text="Sample context for test query.",
        section_path="Introduction",
        page_number=1,
        bboxes=None,
        char_start=None,
        char_end=None,
        timestamp_start=None,
        timestamp_end=None,
        rrf_score=0.016,
        vector_distance=0.1,
        bm25_score=2.5,
        vector_rank=1,
        bm25_rank=1,
    )


@pytest.mark.asyncio
async def test_chat_stream_start_preallocated_id_and_token_streaming(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FAST_EMBEDDING_FALLBACK", "1")

    # 1. Create a notebook
    nb_res = await client.post("/notebooks", headers=auth_headers, json={"title": "RAG Chat Notebook"})
    assert nb_res.status_code == 201
    nb_id = nb_res.json()["id"]

    # Insert a Source and ParentChunk so preload_parent_context has real data
    source = Source(
        notebook_id=uuid.UUID(nb_id),
        type="pdf",
        title="Test Source",
        status="ready",
    )
    db_session.add(source)
    await db_session.flush()

    parent = ParentChunk(
        source_id=source.id,
        notebook_id=uuid.UUID(nb_id),
        ordinal=0,
        text="Parent context about coastal salinization.",
        section_path="Geology",
        page_start=1,
        page_end=1,
        token_count=10,
    )
    db_session.add(parent)
    await db_session.commit()

    # 2. Setup mock gateway that streams tokens
    sse_llm = (
        b"data: {\"choices\": [{\"delta\": {\"content\": \"According to sources, \"}}]}\n\n"
        b"data: {\"choices\": [{\"delta\": {\"content\": \"salinization increased [1].\"}}]}\n\n"
        b"data: {\"choices\": [], \"usage\": {\"prompt_tokens\": 120, \"completion_tokens\": 8}}\n\n"
        b"data: [DONE]\n\n"
    )

    def respond(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sse_llm)

    gateway = LLMGateway(
        provider="openai",
        model="gpt-4o-mini",
        config=Settings(OPENAI_API_KEY="test", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(respond),
    )

    sample_chunk = _make_sample_chunk(uuid.UUID(nb_id), source.id, parent_id=parent.id)
    retriever = _MockRetriever([sample_chunk])

    class _UnavailableEmbeddingProvider(QueryEmbeddingProvider):
        def get_query_embedding_optional(self, query: str) -> list[float] | None:
            return None

    mock_service = ChatService(
        llm_gateway=gateway,
        retriever=retriever,
        reranker=_MockReranker(score=0.9),
        embedding_provider=_UnavailableEmbeddingProvider(model_id="BAAI/bge-m3"),
    )

    app.dependency_overrides[get_chat_service] = lambda: mock_service
    try:
        chat_res = await client.post(
            f"/notebooks/{nb_id}/chat",
            headers=auth_headers,
            json={"question": "What happened to coastal salinization?"},
        )
        assert chat_res.status_code == 200
        assert "text/event-stream" in chat_res.headers["content-type"]

        events = _parse_sse_events(chat_res.text)
        assert len(events) >= 3

        # Event 1: stream_start
        ev_start, data_start = events[0]
        assert ev_start == "stream_start"
        preallocated_msg_id = data_start["message_id"]
        conv_id = data_start["conversation_id"]
        assert uuid.UUID(preallocated_msg_id)
        assert uuid.UUID(conv_id)

        # Token events
        token_texts = [d["text"] for ev, d in events if ev == "token"]
        full_streamed = "".join(token_texts)
        assert full_streamed == "According to sources, salinization increased [1]."

        # Event last: done
        ev_done, data_done = events[-1]
        assert ev_done == "done"
        assert data_done["message_id"] == preallocated_msg_id
        assert data_done["usage"]["prompt_tokens"] == 120
        assert data_done["usage"]["completion_tokens"] == 8
        assert "latency_ms" in data_done["usage"]
        assert retriever.last_search_kwargs["query_embedding"] is None

        # 3. Verify messages persisted in DB via GET /notebooks/{id}/messages
        hist_res = await client.get(
            f"/notebooks/{nb_id}/messages?conversation_id={conv_id}",
            headers=auth_headers,
        )
        assert hist_res.status_code == 200
        messages = hist_res.json()
        assert len(messages) == 2

        # User message
        assert messages[0]["role"] == "user"
        assert messages[0]["content"] == "What happened to coastal salinization?"
        assert messages[0]["conversation_id"] == conv_id

        # Assistant message matches pre-allocated ID
        assert messages[1]["role"] == "assistant"
        assert messages[1]["id"] == preallocated_msg_id
        assert messages[1]["content"] == full_streamed
        assert messages[1]["usage"]["prompt_tokens"] == 120

    finally:
        app.dependency_overrides.pop(get_chat_service, None)


@pytest.mark.asyncio
async def test_chat_grounded_refusal_when_no_sources_selected(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    nb_res = await client.post("/notebooks", headers=auth_headers, json={"title": "Refusal Test"})
    nb_id = nb_res.json()["id"]

    chat_res = await client.post(
        f"/notebooks/{nb_id}/chat",
        headers=auth_headers,
        json={"question": "Tell me about quantum physics", "source_ids": []},
    )
    assert chat_res.status_code == 200
    events = _parse_sse_events(chat_res.text)

    # 1. stream_start
    assert events[0][0] == "stream_start"
    msg_id = events[0][1]["message_id"]
    conv_id = events[0][1]["conversation_id"]

    # 2. Refusal token
    assert events[1][0] == "token"
    assert events[1][1]["text"] == GROUNDED_REFUSAL_MESSAGE

    # 3. Done event
    assert events[-1][0] == "done"
    assert events[-1][1]["message_id"] == msg_id

    # 4. Verify message persisted with refusal text
    hist_res = await client.get(
        f"/notebooks/{nb_id}/messages?conversation_id={conv_id}",
        headers=auth_headers,
    )
    assert hist_res.status_code == 200
    msgs = hist_res.json()
    assert len(msgs) == 2
    assert msgs[1]["content"] == GROUNDED_REFUSAL_MESSAGE


@pytest.mark.asyncio
async def test_chat_rejects_unowned_source_id(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    nb_res = await client.post("/notebooks", headers=auth_headers, json={"title": "Source Filter Test"})
    nb_id = nb_res.json()["id"]

    fake_source_id = str(uuid.uuid4())
    chat_res = await client.post(
        f"/notebooks/{nb_id}/chat",
        headers=auth_headers,
        json={"question": "Question", "source_ids": [fake_source_id]},
    )
    assert chat_res.status_code == 400
    assert "do not belong to this notebook" in chat_res.json()["detail"]


@pytest.mark.asyncio
async def test_chat_tenant_isolation(
    client: AsyncClient,
    auth_headers: dict[str, str],
    user_b_headers: dict[str, str],
) -> None:
    # User A creates notebook
    nb_res = await client.post("/notebooks", headers=auth_headers, json={"title": "Alice's Secret Notebook"})
    nb_id = nb_res.json()["id"]

    # User B attempts to chat
    chat_res = await client.post(
        f"/notebooks/{nb_id}/chat",
        headers=user_b_headers,
        json={"question": "Can I read your notes?"},
    )
    assert chat_res.status_code == 404

    # User B attempts to read messages
    hist_res = await client.get(
        f"/notebooks/{nb_id}/messages",
        headers=user_b_headers,
    )
    assert hist_res.status_code == 404


@pytest.mark.asyncio
async def test_conversation_continuity_appends_turns(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    nb_res = await client.post("/notebooks", headers=auth_headers, json={"title": "Multi-turn Notebook"})
    nb_id = nb_res.json()["id"]

    # Turn 1
    res1 = await client.post(
        f"/notebooks/{nb_id}/chat",
        headers=auth_headers,
        json={"question": "Turn 1 question", "source_ids": []},
    )
    events1 = _parse_sse_events(res1.text)
    conv_id = events1[0][1]["conversation_id"]

    # Turn 2 using the same conversation_id
    res2 = await client.post(
        f"/notebooks/{nb_id}/chat",
        headers=auth_headers,
        json={"question": "Turn 2 question", "conversation_id": conv_id, "source_ids": []},
    )
    events2 = _parse_sse_events(res2.text)
    assert events2[0][1]["conversation_id"] == conv_id

    # Verify conversation history has 4 messages in chronological order
    hist_res = await client.get(
        f"/notebooks/{nb_id}/messages?conversation_id={conv_id}",
        headers=auth_headers,
    )
    messages = hist_res.json()
    assert len(messages) == 4
    assert messages[0]["role"] == "user"
    assert messages[0]["content"] == "Turn 1 question"
    assert messages[1]["role"] == "assistant"
    assert messages[2]["role"] == "user"
    assert messages[2]["content"] == "Turn 2 question"
    assert messages[3]["role"] == "assistant"


@pytest.mark.asyncio
async def test_chat_emits_citation_verify_event_and_persists_citations(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that sentence-level citations emit citation_verify events and persist in DB."""
    from app.models.orm import ChildChunk

    monkeypatch.setenv("FAST_EMBEDDING_FALLBACK", "1")

    # 1. Create a notebook
    nb_res = await client.post("/notebooks", headers=auth_headers, json={"title": "Citation Verify Notebook"})
    assert nb_res.status_code == 201
    nb_id = nb_res.json()["id"]

    source = Source(
        notebook_id=uuid.UUID(nb_id),
        type="pdf",
        title="Hydrogeology Study",
        status="ready",
    )
    db_session.add(source)
    await db_session.flush()

    parent = ParentChunk(
        source_id=source.id,
        notebook_id=uuid.UUID(nb_id),
        ordinal=0,
        text="Coastal aquifer salinization expanded by 18.5% over the monitoring cycle.",
        section_path="Salinization",
        page_start=3,
        page_end=3,
        token_count=12,
    )
    db_session.add(parent)
    await db_session.flush()

    child = ChildChunk(
        parent_id=parent.id,
        source_id=source.id,
        notebook_id=uuid.UUID(nb_id),
        ordinal=0,
        text="Coastal aquifer salinization expanded by 18.5% over the monitoring cycle.",
        section_path="Salinization",
        page_number=3,
        bboxes=[{"x0": 0.1, "y0": 0.2, "x1": 0.9, "y1": 0.3}],
        char_start=0,
        char_end=72,
        embedding=[0.0] * 1024,
        embedding_model_id="BAAI/bge-m3",
        chunk_hash="hash-child-1",
    )
    db_session.add(child)
    await db_session.commit()

    sse_llm = (
        b"data: {\"choices\": [{\"delta\": {\"content\": \"Coastal aquifer salinization \"}}]}\n\n"
        b"data: {\"choices\": [{\"delta\": {\"content\": \"expanded by 18.5% over the monitoring cycle [1]. \"}}]}\n\n"
        b"data: {\"choices\": [], \"usage\": {\"prompt_tokens\": 150, \"completion_tokens\": 14}}\n\n"
        b"data: [DONE]\n\n"
    )

    def respond(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sse_llm)

    gateway = LLMGateway(
        provider="openai",
        model="gpt-4o-mini",
        config=Settings(OPENAI_API_KEY="test", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(respond),
    )

    sample_chunk = _make_sample_chunk(uuid.UUID(nb_id), source.id, parent_id=parent.id)
    mock_service = ChatService(
        llm_gateway=gateway,
        retriever=_MockRetriever([sample_chunk]),
        reranker=_MockReranker(score=0.95),
    )

    app.dependency_overrides[get_chat_service] = lambda: mock_service
    try:
        chat_res = await client.post(
            f"/notebooks/{nb_id}/chat",
            headers=auth_headers,
            json={"question": "What happened to salinization?"},
        )
        assert chat_res.status_code == 200
        events = _parse_sse_events(chat_res.text)

        # Check that citation_verify event was emitted
        citation_events = [data for ev, data in events if ev == "citation_verify"]
        assert len(citation_events) >= 1
        cite = citation_events[0]
        assert cite["marker"] == 1
        assert cite["verified"] is True
        assert cite["page"] == 3
        assert cite["child_chunk_id"] == str(child.id)
        assert cite["parent_chunk_id"] == str(parent.id)
        assert cite["bboxes"] == [[0.1, 0.2, 0.9, 0.3]]

        # Check messages endpoint to verify citation persistence
        conv_id = events[0][1]["conversation_id"]
        hist_res = await client.get(
            f"/notebooks/{nb_id}/messages?conversation_id={conv_id}",
            headers=auth_headers,
        )
        assert hist_res.status_code == 200
        messages = hist_res.json()
        assert len(messages) == 2
        assistant_msg = messages[1]
        assert len(assistant_msg["citations"]) >= 1
        saved_cite = assistant_msg["citations"][0]
        assert saved_cite["marker"] == 1
        assert saved_cite["verified"] is True
        assert saved_cite["locator"]["page"] == 3
        assert saved_cite["locator"]["bboxes"] == [[0.1, 0.2, 0.9, 0.3]]

    finally:
        app.dependency_overrides.pop(get_chat_service, None)

