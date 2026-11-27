"""
tests/test_tracing.py
=====================
Day 24 OpenTelemetry distributed tracing, W3C propagation, SSE span lifecycle,
and structlog log-correlation verification suite.
"""
from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
import structlog
from app.core.config import Settings
from app.core.logging import add_trace_context
from app.core.tracing import (
    configure_tracing,
    inject_trace_headers,
    reset_tracing_for_tests,
    start_span,
)
from app.llm.gateway import LLMGateway
from app.main import app
from app.models.orm import ChildChunk, Notebook, ParentChunk, Source, User
from app.rag.query_cache import RedisQueryCache
from app.rag.reranker import CrossEncoderReranker, RerankedChunk, RerankResult
from app.rag.retrieval import HybridRetriever, RetrievalDiagnostics, RetrievedChunk
from app.routers.chat import get_chat_service
from app.services.chat_service import ChatService
from app.studio.podcast import DialogueTurn
from app.studio.tts import ConcurrentTTSSynthesizer, MockTTSProvider
from httpx import AsyncClient
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.fixture()
def memory_spans() -> InMemorySpanExporter:
    exporter = InMemorySpanExporter()
    configure_tracing(span_exporter=exporter, force=True)
    yield exporter
    exporter.clear()
    reset_tracing_for_tests()


@pytest.mark.asyncio
async def test_http_middleware_propagates_traceparent_and_sets_trace_id_header(
    client: AsyncClient,
    memory_spans: InMemorySpanExporter,
) -> None:
    incoming_trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"
    incoming_parent_id = "00f067aa0ba902b7"
    traceparent = f"00-{incoming_trace_id}-{incoming_parent_id}-01"

    resp = await client.get("/health", headers={"traceparent": traceparent})
    assert resp.status_code == 200
    assert resp.headers.get("X-Trace-Id") == incoming_trace_id

    spans = memory_spans.get_finished_spans()
    http_spans = [s for s in spans if s.name == "GET /health"]
    assert len(http_spans) == 1
    span = http_spans[0]
    assert f"{span.context.trace_id:032x}" == incoming_trace_id
    assert span.parent is not None
    assert f"{span.parent.span_id:016x}" == incoming_parent_id
    assert span.attributes["http.response.status_code"] == 200


@pytest.mark.asyncio
async def test_sse_chat_creates_full_parent_child_span_tree_and_log_correlation(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
    memory_spans: InMemorySpanExporter,
) -> None:
    from sqlalchemy import select

    alice = (
        await db_session.execute(select(User).where(User.email == "alice@example.com"))
    ).scalar_one()
    nb = Notebook(user_id=alice.id, title="Trace NB", notebook_version=1)
    db_session.add(nb)
    await db_session.flush()

    src = Source(notebook_id=nb.id, type="pdf", title="trace.pdf", status="ready")
    db_session.add(src)
    await db_session.flush()

    parent = ParentChunk(
        source_id=src.id,
        notebook_id=nb.id,
        ordinal=0,
        text="OpenTelemetry propagates W3C traceparent headers across RAG and LLM stages.",
        section_path="Telemetry",
        page_start=1,
        page_end=1,
        token_count=16,
    )
    db_session.add(parent)
    await db_session.flush()

    child = ChildChunk(
        parent_id=parent.id,
        source_id=src.id,
        notebook_id=nb.id,
        ordinal=0,
        text="OpenTelemetry propagates W3C traceparent headers across RAG and LLM stages.",
        section_path="Telemetry",
        page_number=1,
        bboxes=[{"x0": 0.1, "y0": 0.1, "x1": 0.8, "y1": 0.2}],
        embedding=[0.0] * 1024,
        embedding_model_id="BAAI/bge-m3",
        chunk_hash=f"tr-{uuid.uuid4()}",
    )
    db_session.add(child)
    await db_session.commit()

    class _StubRetriever(HybridRetriever):
        async def search_with_diagnostics(
            self, *args: Any, **kwargs: Any
        ) -> tuple[list[RetrievedChunk], RetrievalDiagnostics]:
            c = RetrievedChunk(
                id=child.id,
                parent_id=parent.id,
                source_id=src.id,
                notebook_id=nb.id,
                text=child.text,
                section_path="Telemetry",
                page_number=1,
                bboxes=child.bboxes,
                char_start=None,
                char_end=None,
                timestamp_start=None,
                timestamp_end=None,
                rrf_score=0.03,
                vector_distance=0.1,
                bm25_score=2.5,
                vector_rank=1,
                bm25_rank=1,
            )
            return [c], RetrievalDiagnostics(1, 1, 2, 1)

    class _StubReranker(CrossEncoderReranker):
        def __init__(self) -> None:
            pass

        async def rerank(
            self,
            query: str,
            candidates: list[RetrievedChunk],
            **kwargs: Any,
        ) -> RerankResult:
            return RerankResult(
                chunks=[
                    RerankedChunk(chunk=c, rerank_score=0.9, rerank_rank=1)
                    for c in candidates
                ],
                refusal_triggered=False,
                top_score=0.9,
                reranker_type="stub",
            )

    def _stream_handler(request: httpx.Request) -> httpx.Response:
        msg = (
            'data: {"choices":[{"delta":{"content":'
            '"OpenTelemetry propagates W3C traceparent headers [1]."}}]}\n\n'
        )
        sse = (
            msg
            + 'data: {"choices":[],"usage":{"prompt_tokens":30,"completion_tokens":10}}\n\n'
            + "data: [DONE]\n\n"
        )
        return httpx.Response(
            200,
            content=sse.encode(),
            headers={"Content-Type": "text/event-stream"},
        )

    gw = LLMGateway(
        provider="openai",
        model="gpt-4o-mini",
        config=Settings(OPENAI_API_KEY="test-key", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(_stream_handler),
    )

    class _DisabledCache(RedisQueryCache):
        def __init__(self) -> None:
            super().__init__(enabled=False)

    app.dependency_overrides[get_chat_service] = lambda: ChatService(
        llm_gateway=gw,
        retriever=_StubRetriever(),
        reranker=_StubReranker(),
        query_cache=_DisabledCache(),
    )

    memory_spans.clear()
    resp = await client.post(
        f"/notebooks/{nb.id}/chat",
        headers=auth_headers,
        json={"question": "How does OpenTelemetry propagate trace headers?"},
    )
    assert resp.status_code == 200
    trace_id_hdr = resp.headers.get("X-Trace-Id")
    assert trace_id_hdr is not None and len(trace_id_hdr) == 32

    spans = memory_spans.get_finished_spans()
    by_name = {s.name: s for s in spans}
    for expected_span in (
        "POST /notebooks/{id}/chat",
        "rag.chat.stream",
        "rag.query_rewrite",
        "rag.query_cache.get",
        "rag.embed_query",
        "rag.retrieval.hybrid",
        "rag.rerank",
        "rag.parent_preload",
        "rag.prompt_build",
        "llm.stream",
    ):
        assert expected_span in by_name, f"Missing span {expected_span}; got {list(by_name)}"

    # Every RAG & LLM span shares the HTTP request's trace_id
    http_span = by_name["POST /notebooks/{id}/chat"]
    http_trace_id = http_span.context.trace_id
    assert f"{http_trace_id:032x}" == trace_id_hdr
    assert by_name["rag.chat.stream"].context.trace_id == http_trace_id
    assert by_name["rag.chat.stream"].parent.span_id == http_span.context.span_id
    assert by_name["llm.stream"].context.trace_id == http_trace_id
    assert by_name["llm.stream"].attributes["gen_ai.usage.input_tokens"] == 30
    assert by_name["llm.stream"].attributes["gen_ai.usage.output_tokens"] == 10
    assert any(evt.name == "rag.first_token" for evt in by_name["rag.chat.stream"].events)


def test_structlog_processor_and_w3c_header_injection(
    memory_spans: InMemorySpanExporter,
) -> None:
    with start_span("parent.op") as span:
        assert span is not None
        headers = inject_trace_headers()
        assert "traceparent" in headers
        record = add_trace_context(structlog.get_logger("test"), "info", {"event": "hello"})
        ctx = span.get_span_context()
        assert record["trace_id"] == f"{ctx.trace_id:032x}"
        assert record["span_id"] == f"{ctx.span_id:016x}"


@pytest.mark.asyncio
async def test_tts_synthesizer_emits_script_and_turn_spans(
    memory_spans: InMemorySpanExporter,
) -> None:
    synth = ConcurrentTTSSynthesizer(provider=MockTTSProvider(), max_concurrency=2)
    await synth.synthesize_script(
        [
            DialogueTurn(index=0, speaker="host_1", speaker_name="Alex", text="Turn one."),
            DialogueTurn(index=1, speaker="host_2", speaker_name="Maya", text="Turn two."),
        ]
    )
    names = [s.name for s in memory_spans.get_finished_spans()]
    assert "tts.synthesize_script" in names
    assert names.count("tts.synthesize_turn") == 2
