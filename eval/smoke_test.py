"""Day 25 end-to-end smoke test suite for NotebookLM Clone.

Supports two execution modes:
  - ``--mode live``: Runs against a live Docker Compose stack (FastAPI, ParadeDB,
    Redis, MinIO, Celery workers, and Next.js web) across all 8 smoke stages.
  - ``--mode local``: Runs the exact same HTTP + SSE smoke workflow offline via
    FastAPI ``ASGITransport`` with isolated SQLite + in-memory S3/Redis/Celery
    stubs for deterministic CI verification.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
import uuid
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

_ROOT = Path(__file__).resolve().parent.parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from eval.metrics import is_grounded_refusal
from eval.run_eval import parse_sse_events, stream_sse_chat


class SmokeStageResult(BaseModel):
    """Outcome and timing for one stage of the end-to-end smoke pipeline."""

    name: str
    passed: bool
    duration_ms: float
    details: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class SmokeReport(BaseModel):
    """Aggregate Day 25 end-to-end smoke verification report."""

    mode: Literal["live", "local"]
    api_base_url: str
    web_base_url: str | None
    passed: bool
    total_duration_ms: float
    stages: list[SmokeStageResult]


def build_smoke_pdf_bytes(run_tag: str) -> bytes:
    """Create a deterministic 1-page PDF fixture with verifiable factual anchors."""
    import pymupdf

    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    text_lines = [
        f"Coastal Aquifer Operations Telemetry Bulletin ({run_tag})",
        "",
        "1. Mandvi-W04 Salinity Monitoring",
        (
            "Coastal Monitoring Station Mandvi-W04 recorded 3,420 mg/L TDS salinity "
            "during the 2025 monsoon telemetry cycle, exceeding the 2,000 mg/L baseline."
        ),
        "",
        "2. Reverse Osmosis Backwash Cadence",
        (
            "To preserve membrane permeability under elevated salinity, SWRO pre-filter "
            "backwash intervals were reduced from 12 hours to 8 hours per shift."
        ),
    ]
    y = 72
    for line in text_lines:
        page.insert_text((56, y), line, fontsize=11)
        y += 22
    pdf_bytes = bytes(doc.tobytes())
    doc.close()
    return pdf_bytes


@asynccontextmanager
async def _local_asgi_context() -> AsyncGenerator[
    tuple[httpx.AsyncClient, Callable[[str, bytes], None]],
    None,
]:
    """Mount FastAPI app over in-memory SQLite + isolated S3/Redis/Celery/Chat stubs."""
    os.environ.setdefault("FAST_EMBEDDING_FALLBACK", "1")
    api_dir = str(_ROOT / "apps" / "api")
    if api_dir not in sys.path:
        sys.path.insert(0, api_dir)

    from app.core.config import Settings
    from app.core.rate_limit import (
        InMemoryTokenBucketBackend,
        RateLimiter,
        get_rate_limiter,
    )
    from app.db.session import get_db
    from app.llm.gateway import LLMGateway
    from app.llm.providers.base import ChatProvider, ProviderReply, StreamChunk
    from app.main import app
    from app.models.orm import Artifact, Base, ChildChunk, ParentChunk, Source
    from app.rag.query_cache import RedisQueryCache
    from app.rag.reranker import CrossEncoderReranker, RerankedChunk, RerankResult
    from app.rag.retrieval import HybridRetriever, RetrievalDiagnostics, RetrievedChunk
    from app.routers.chat import get_chat_service
    from app.services import artifact_service, source_service
    from app.services.chat_service import ChatService
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import (
        AsyncSession,
        async_sessionmaker,
        create_async_engine,
    )
    from sqlalchemy.pool import StaticPool

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    def _create_tables(conn: Any) -> None:
        Base.metadata.create_all(conn, checkfirst=True)

    async with engine.begin() as conn:
        await conn.run_sync(_create_tables)

    session_factory = async_sessionmaker(
        bind=engine, class_=AsyncSession, expire_on_commit=False
    )

    object_store: dict[str, bytes] = {}
    fake_cache_store: dict[str, str] = {}

    class _FakeRedisCacheClient:
        async def get(self, key: str) -> str | None:
            return fake_cache_store.get(key)

        async def set(self, key: str, value: str, ex: int | None = None) -> bool:
            _ = ex
            fake_cache_store[key] = value
            return True

    class _LocalChatProvider(ChatProvider):
        name = "openai"

        async def complete(
            self,
            client: httpx.AsyncClient,
            *,
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
        ) -> ProviderReply:
            _ = (client, model, messages, temperature, max_tokens)
            return ProviderReply(text="Mandvi-W04 salinity", input_tokens=40, output_tokens=8)

        async def stream(
            self,
            client: httpx.AsyncClient,
            *,
            model: str,
            messages: list[dict[str, Any]],
            temperature: float,
            max_tokens: int,
        ):
            _ = (client, model, messages, temperature, max_tokens)
            yield StreamChunk(
                text=(
                    "Mandvi-W04 recorded 3,420 mg/L TDS salinity and SWRO pre-filter "
                    "backwash intervals were reduced to 8 hours [1]."
                ),
                input_tokens=160,
                output_tokens=22,
            )

    class _LocalDBRetriever(HybridRetriever):
        async def search_with_diagnostics(
            self,
            session: AsyncSession,
            *,
            notebook_id: uuid.UUID,
            query_text: str,
            query_embedding: list[float] | None,
            embedding_model_id: str,
            source_ids: list[uuid.UUID] | None = None,
            candidate_limit: int = 30,
            limit: int = 8,
            ef_search: int = 100,
            rrf_k: int = 60,
        ) -> tuple[list[RetrievedChunk], RetrievalDiagnostics]:
            _ = (query_embedding, embedding_model_id, candidate_limit, limit, ef_search, rrf_k)
            if "phobos" in query_text.lower() or "lunar titanium" in query_text.lower():
                return [], RetrievalDiagnostics(0, 0, 0, 0)
            stmt = select(ChildChunk).where(ChildChunk.notebook_id == notebook_id)
            if source_ids:
                stmt = stmt.where(ChildChunk.source_id.in_(source_ids))
            rows = list((await session.execute(stmt)).scalars().all())
            chunks = [
                RetrievedChunk(
                    id=r.id,
                    parent_id=r.parent_id,
                    source_id=r.source_id,
                    notebook_id=r.notebook_id,
                    text=r.text,
                    section_path=r.section_path,
                    page_number=r.page_number,
                    bboxes=r.bboxes,
                    char_start=r.char_start,
                    char_end=r.char_end,
                    timestamp_start=r.timestamp_start,
                    timestamp_end=r.timestamp_end,
                    rrf_score=0.032,
                    vector_distance=0.08,
                    bm25_score=6.4,
                    vector_rank=1,
                    bm25_rank=1,
                )
                for r in rows
            ]
            return chunks, RetrievalDiagnostics(len(chunks), len(chunks), len(chunks), len(chunks))

    class _LocalReranker(CrossEncoderReranker):
        def __init__(self) -> None:
            self.min_score = 0.25
            self.top_k = 8

        async def rerank(
            self,
            query: str,
            candidates: list[RetrievedChunk],
            **kwargs: Any,
        ) -> RerankResult:
            _ = (query, kwargs)
            if not candidates:
                return RerankResult(
                    chunks=[],
                    refusal_triggered=True,
                    refusal_message="The provided sources do not contain sufficient evidence to answer this question.",
                    top_score=0.0,
                )
            return RerankResult(
                chunks=[
                    RerankedChunk(chunk=c, rerank_score=0.95, rerank_rank=i + 1)
                    for i, c in enumerate(candidates)
                ],
                refusal_triggered=False,
                top_score=0.95,
            )

    local_chat_service = ChatService(
        llm_gateway=LLMGateway(
            provider="openai",
            model="gpt-4o-mini",
            config=Settings(OPENAI_API_KEY="local-smoke", LLM_MAX_RETRIES=0),
            adapter=_LocalChatProvider(),
        ),
        retriever=_LocalDBRetriever(),
        reranker=_LocalReranker(),
        query_cache=RedisQueryCache(client=_FakeRedisCacheClient(), enabled=True),
    )

    async def _override_get_db() -> AsyncGenerator[AsyncSession, None]:
        async with session_factory() as session:
            try:
                yield session
                await session.commit()
            except Exception:
                await session.rollback()
                raise

    isolated_limiter = RateLimiter(backend=InMemoryTokenBucketBackend())
    prev_overrides = dict(app.dependency_overrides)
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_rate_limiter] = lambda: isolated_limiter
    app.dependency_overrides[get_chat_service] = lambda: local_chat_service

    # Patch S3 presigning/deletion and Celery dispatch in-process
    orig_upload_url = source_service.storage_service.generate_presigned_upload_url
    orig_view_url = source_service.storage_service.generate_presigned_view_url
    orig_delete_obj = source_service.storage_service.delete_object
    orig_art_view_url = artifact_service.storage_service.generate_presigned_view_url
    orig_art_delete = artifact_service.storage_service.delete_object

    def _fake_put_url(key: str, mime_type: str, **kwargs: Any) -> str:
        _ = (mime_type, kwargs)
        return f"http://local-s3.test/upload/{key}"

    def _fake_get_url(key: str, **kwargs: Any) -> str:
        _ = kwargs
        return f"http://local-s3.test/get/{key}"

    def _fake_delete_obj(key: str, **kwargs: Any) -> bool:
        _ = kwargs
        object_store.pop(key, None)
        return True

    source_service.storage_service.generate_presigned_upload_url = _fake_put_url  # type: ignore[method-assign]
    source_service.storage_service.generate_presigned_view_url = _fake_get_url  # type: ignore[method-assign]
    source_service.storage_service.delete_object = _fake_delete_obj  # type: ignore[method-assign]
    artifact_service.storage_service.generate_presigned_view_url = _fake_get_url  # type: ignore[method-assign]
    artifact_service.storage_service.delete_object = _fake_delete_obj  # type: ignore[method-assign]

    import celery as celery_mod

    orig_celery_cls = celery_mod.Celery

    pending_ingest_ids: list[uuid.UUID] = []
    pending_artifact_ids: list[uuid.UUID] = []

    class _LocalCeleryStub:
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            _ = (args, kwargs)

        def send_task(self, task_name: str, args: list[Any], **kwargs: Any) -> None:
            _ = kwargs
            if task_name.endswith("orchestrate_source_ingestion"):
                pending_ingest_ids.append(uuid.UUID(str(args[0])))
            elif task_name.endswith("generate_studio_artifact"):
                pending_artifact_ids.append(uuid.UUID(str(args[0])))

    async def _simulate_ingest(source_id: uuid.UUID) -> None:
        async with session_factory() as db:
            src = (await db.execute(select(Source).where(Source.id == source_id))).scalar_one()
            parent = ParentChunk(
                id=uuid.uuid4(),
                source_id=src.id,
                notebook_id=src.notebook_id,
                ordinal=0,
                text=(
                    "Coastal Monitoring Station Mandvi-W04 recorded 3,420 mg/L TDS salinity "
                    "during the 2025 monsoon telemetry cycle. SWRO pre-filter backwash intervals "
                    "were reduced from 12 hours to 8 hours per shift."
                ),
                section_path="1. Mandvi-W04 Salinity Monitoring",
                page_start=1,
                page_end=1,
                token_count=42,
            )
            child = ChildChunk(
                id=uuid.uuid4(),
                parent_id=parent.id,
                source_id=src.id,
                notebook_id=src.notebook_id,
                ordinal=0,
                section_path="1. Mandvi-W04 Salinity Monitoring",
                text=parent.text,
                embedding_model_id="BAAI/bge-m3",
                page_number=1,
                bboxes=[{"page": 1, "rect": [0.1, 0.15, 0.9, 0.25]}],
                chunk_hash=f"smoke-{src.id}",
            )
            src.status = "ready"
            src.total_units = 2
            src.processed_units = 2
            src.map_summary = {
                "title": src.title,
                "thesis": "Mandvi-W04 reached 3,420 mg/L TDS requiring 8-hour SWRO backwash.",
                "themes": ["Salinity Monitoring", "SWRO Backwash"],
                "entities": ["Mandvi-W04", "SWRO"],
                "key_points": ["3,420 mg/L TDS at Mandvi-W04", "8-hour SWRO backwash"],
                "summary": parent.text,
                "token_count": 42,
                "total_chunks": 1,
            }
            db.add(parent)
            db.add(child)
            await db.commit()

    async def _simulate_artifact(artifact_id: uuid.UUID) -> None:
        async with session_factory() as db:
            art = (await db.execute(select(Artifact).where(Artifact.id == artifact_id))).scalar_one()
            art.status = "ready"
            if art.kind == "audio":
                art.audio_key = f"audio/{art.notebook_id}/{art.id}.mp3"
                object_store[art.audio_key] = b"ID3-MOCK-MP3"
                art.content = {
                    "title": "Mandvi-W04 Audio Overview",
                    "overview": "Two-host briefing on Mandvi-W04.",
                    "script": [],
                    "total_duration_seconds": 90.0,
                }
            else:
                art.content = {
                    "executive_overview": "Mandvi-W04 recorded 3,420 mg/L TDS with 8-hour SWRO backwash.",
                    "key_takeaways": ["3,420 mg/L TDS", "8-hour SWRO backwash"],
                    "themes": ["Salinity", "Membrane Operations"],
                    "entities": ["Mandvi-W04"],
                    "source_attributions": [],
                    "token_count": 24,
                }
            await db.commit()

    celery_mod.Celery = _LocalCeleryStub  # type: ignore[misc, assignment]

    base_transport = httpx.ASGITransport(app=app)

    async def _local_handler(request: httpx.Request) -> httpx.Response:
        while pending_ingest_ids:
            await _simulate_ingest(pending_ingest_ids.pop(0))
        while pending_artifact_ids:
            await _simulate_artifact(pending_artifact_ids.pop(0))
        if request.url.host == "local-s3.test":
            path = request.url.path
            if path.startswith("/upload/"):
                key = path[len("/upload/") :]
                object_store[key] = request.content
                return httpx.Response(200)
            if path.startswith("/get/"):
                key = path[len("/get/") :]
                data = object_store.get(key)
                if data is None:
                    return httpx.Response(404)
                return httpx.Response(200, content=data)
        return await base_transport.handle_async_request(request)

    local_transport = httpx.AsyncBaseTransport()
    local_transport.handle_async_request = _local_handler  # type: ignore[method-assign]

    try:
        async with httpx.AsyncClient(
            transport=local_transport,
            base_url="http://local-api.test",
            timeout=30.0,
        ) as client:
            yield client, lambda k, v: object_store.__setitem__(k, v)
    finally:
        celery_mod.Celery = orig_celery_cls  # type: ignore[misc]
        source_service.storage_service.generate_presigned_upload_url = orig_upload_url  # type: ignore[method-assign]
        source_service.storage_service.generate_presigned_view_url = orig_view_url  # type: ignore[method-assign]
        source_service.storage_service.delete_object = orig_delete_obj  # type: ignore[method-assign]
        artifact_service.storage_service.generate_presigned_view_url = orig_art_view_url  # type: ignore[method-assign]
        artifact_service.storage_service.delete_object = orig_art_delete  # type: ignore[method-assign]
        await isolated_limiter.aclose()
        app.dependency_overrides.clear()
        app.dependency_overrides.update(prev_overrides)
        await engine.dispose()


async def _run_smoke_stages(
    client: httpx.AsyncClient,
    *,
    mode: Literal["live", "local"],
    api_base_url: str,
    web_base_url: str | None,
    max_retrieval_ms: float,
    max_ttft_ms: float,
    include_audio: bool,
    audio_provider: str,
    ingest_timeout_s: float,
    artifact_timeout_s: float,
    metrics_token: str | None,
) -> SmokeReport:
    t_suite_start = time.perf_counter()
    stages: list[SmokeStageResult] = []
    run_tag = uuid.uuid4().hex[:8]
    base = api_base_url.rstrip("/")

    async def _run_stage(name: str, coro: Any) -> Any:
        t0 = time.perf_counter()
        try:
            details = await coro
            stages.append(
                SmokeStageResult(
                    name=name,
                    passed=True,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    details=details if isinstance(details, dict) else {},
                )
            )
            return details
        except Exception as exc:
            stages.append(
                SmokeStageResult(
                    name=name,
                    passed=False,
                    duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
                    error=f"{type(exc).__name__}: {exc}",
                )
            )
            raise

    # Track IDs for best-effort cleanup even on downstream failure
    headers_a: dict[str, str] = {}
    notebook_id: str | None = None
    source_id: str | None = None
    artifact_ids: list[str] = []

    try:
        # Stage 1: Health, Readiness, Web & Prometheus Metrics
        async def _stage_health() -> dict[str, Any]:
            h_resp = await client.get(f"{base}/health")
            h_resp.raise_for_status()
            assert h_resp.json()["status"] == "ok"

            m_headers = {"Authorization": f"Bearer {metrics_token}"} if metrics_token else {}
            m_resp = await client.get(f"{base}/metrics", headers=m_headers)
            m_resp.raise_for_status()
            assert "notebook_http_requests_total" in m_resp.text

            details: dict[str, Any] = {"health": "ok", "metrics_bytes": len(m_resp.text)}
            if mode == "live":
                r_resp = await client.get(f"{base}/health/ready")
                r_resp.raise_for_status()
                assert r_resp.json()["status"] == "ready"
                details["readiness"] = "ready"
                if web_base_url:
                    w_resp = await client.get(f"{web_base_url.rstrip('/')}/api/health")
                    w_resp.raise_for_status()
                    assert w_resp.json()["status"] == "ok"
                    details["web_health"] = "ok"
            return details

        await _run_stage("1_health_readiness_metrics", _stage_health())

        # Stage 2: Auth & Rate-Limit Headers
        headers_b: dict[str, str] = {}

        async def _stage_auth() -> dict[str, Any]:
            nonlocal headers_a, headers_b
            email_a = f"smoke-a-{run_tag}@example.com"
            email_b = f"smoke-b-{run_tag}@example.com"
            pwd = "SmokeTestPassword123!"

            reg_a = await client.post(
                f"{base}/auth/register",
                json={"email": email_a, "password": pwd},
            )
            assert reg_a.status_code in (200, 201), reg_a.text
            assert "X-RateLimit-Limit" in reg_a.headers
            assert "X-RateLimit-Remaining" in reg_a.headers
            headers_a = {"Authorization": f"Bearer {reg_a.json()['token']}"}

            reg_b = await client.post(
                f"{base}/auth/register",
                json={"email": email_b, "password": pwd},
            )
            assert reg_b.status_code in (200, 201), reg_b.text
            headers_b = {"Authorization": f"Bearer {reg_b.json()['token']}"}
            return {
                "rate_limit_limit": reg_a.headers.get("X-RateLimit-Limit"),
                "rate_limit_remaining": reg_a.headers.get("X-RateLimit-Remaining"),
            }

        await _run_stage("2_auth_and_rate_limit_headers", _stage_auth())

        # Stage 3: Notebook CRUD & Cross-Tenant Isolation
        async def _stage_notebook_isolation() -> dict[str, Any]:
            nonlocal notebook_id
            nb_resp = await client.post(
                f"{base}/notebooks",
                headers=headers_a,
                json={"title": f"Day 25 Smoke {run_tag}"},
            )
            nb_resp.raise_for_status()
            notebook_id = nb_resp.json()["id"]

            # User B must not read User A's notebook or usage ledger
            b_nb = await client.get(f"{base}/notebooks/{notebook_id}", headers=headers_b)
            assert b_nb.status_code == 404
            b_usage = await client.get(f"{base}/notebooks/{notebook_id}/usage", headers=headers_b)
            assert b_usage.status_code == 404
            return {"notebook_id": notebook_id, "cross_tenant_blocked": True}

        await _run_stage("3_notebook_crud_and_tenant_isolation", _stage_notebook_isolation())

        # Stage 4: Presigned S3 Upload, Confirm, Async Ingestion, SSE & View URL
        pdf_bytes = build_smoke_pdf_bytes(run_tag)

        async def _stage_upload_ingest() -> dict[str, Any]:
            nonlocal source_id
            up_resp = await client.post(
                f"{base}/notebooks/{notebook_id}/sources/upload-url",
                headers=headers_a,
                json={
                    "filename": f"smoke_{run_tag}.pdf",
                    "size": len(pdf_bytes),
                    "mime_type": "application/pdf",
                },
            )
            up_resp.raise_for_status()
            up_data = up_resp.json()
            source_id = up_data["source_id"]

            put_resp = await client.put(
                up_data["put_url"],
                content=pdf_bytes,
                headers=up_data.get("headers", {"Content-Type": "application/pdf"}),
            )
            put_resp.raise_for_status()

            conf_resp = await client.post(
                f"{base}/sources/{source_id}/confirm",
                headers=headers_a,
                json={},
            )
            conf_resp.raise_for_status()
            assert conf_resp.json()["status"] == "queued"

            deadline = time.monotonic() + ingest_timeout_s
            final_src: dict[str, Any] = {}
            while time.monotonic() < deadline:
                s_resp = await client.get(f"{base}/sources/{source_id}", headers=headers_a)
                s_resp.raise_for_status()
                final_src = s_resp.json()
                if final_src["status"] == "ready":
                    break
                if final_src["status"] == "failed":
                    raise RuntimeError(f"Ingestion failed: {final_src.get('error')}")
                await asyncio.sleep(0.25 if mode == "local" else 1.0)
            else:
                raise TimeoutError(f"Timed out waiting for source {source_id} ingestion")

            if mode == "live":
                sse_resp = await client.get(f"{base}/sources/{source_id}/events", headers=headers_a)
                sse_resp.raise_for_status()
                sse_events = parse_sse_events(sse_resp.text)
                assert any(ev == "source.ready" for ev, _ in sse_events)

            view_resp = await client.get(f"{base}/sources/{source_id}/view-url", headers=headers_a)
            view_resp.raise_for_status()
            get_url = view_resp.json()["get_url"]
            dl_resp = await client.get(get_url)
            dl_resp.raise_for_status()
            assert dl_resp.content.startswith(b"%PDF-")

            if mode == "live":
                cnt_resp = await client.get(f"{base}/sources/{source_id}/content", headers=headers_a)
                cnt_resp.raise_for_status()
                assert "Mandvi-W04" in cnt_resp.json()["content"]

            return {
                "source_id": source_id,
                "status": final_src["status"],
                "pdf_bytes": len(pdf_bytes),
            }

        await _run_stage("4_upload_ingest_and_presigned_view", _stage_upload_ingest())

        # Stage 5: Grounded SSE Chat, Verified Citation & Latency SLA
        smoke_question = (
            "What TDS salinity did Mandvi-W04 record and what is the SWRO backwash interval?"
        )

        async def _stage_chat_sla() -> dict[str, Any]:
            events, client_ttft_ms, wall_ms = await stream_sse_chat(
                client,
                f"{base}/notebooks/{notebook_id}/chat",
                headers=headers_a,
                json_body={"question": smoke_question, "source_ids": [source_id]},
            )
            ev_names = [ev for ev, _ in events]
            assert "stream_start" in ev_names
            assert "token" in ev_names
            assert "done" in ev_names

            answer = "".join(p.get("text", "") for ev, p in events if ev == "token")
            assert "3,420" in answer or "3420" in answer or "Mandvi-W04" in answer
            cites = [p for ev, p in events if ev == "citation_verify"]
            assert any(bool(c.get("verified")) for c in cites), f"No verified citation: {cites}"

            done_payload = next(p for ev, p in events if ev == "done")
            lat = (done_payload.get("usage") or {}).get("latency_ms") or {}
            retrieval_ms = float(lat.get("retrieval", 0.0))
            rerank_ms = float(lat.get("rerank", 0.0))
            server_ttft_ms = float(lat.get("ttft", client_ttft_ms))

            assert retrieval_ms <= max_retrieval_ms, (
                f"retrieval_ms {retrieval_ms} exceeded {max_retrieval_ms}"
            )
            assert server_ttft_ms <= max_ttft_ms, (
                f"server_ttft_ms {server_ttft_ms} exceeded {max_ttft_ms}"
            )
            assert client_ttft_ms <= max_ttft_ms, (
                f"client_ttft_ms {client_ttft_ms:.1f} exceeded {max_ttft_ms}"
            )
            return {
                "retrieval_ms": retrieval_ms,
                "rerank_ms": rerank_ms,
                "server_ttft_ms": server_ttft_ms,
                "client_ttft_ms": round(client_ttft_ms, 2),
                "total_ms": float(lat.get("total", wall_ms)),
                "verified_citations": sum(1 for c in cites if c.get("verified")),
            }

        await _run_stage("5_grounded_sse_chat_and_latency_sla", _stage_chat_sla())

        # Stage 6: Redis Query Cache Replay & Unanswerable Grounded Refusal
        async def _stage_cache_and_refusal() -> dict[str, Any]:
            cached_events, cache_ttft_ms, _ = await stream_sse_chat(
                client,
                f"{base}/notebooks/{notebook_id}/chat",
                headers=headers_a,
                json_body={"question": smoke_question, "source_ids": [source_id]},
            )
            cached_done = next(p for ev, p in cached_events if ev == "done")
            cached_usage = cached_done.get("usage") or {}
            assert cached_usage.get("cache_hit") is True, f"Expected cache_hit=True, got {cached_usage}"
            assert float(cached_usage.get("cost_usd", 1.0)) == 0.0

            unans_events, _, _ = await stream_sse_chat(
                client,
                f"{base}/notebooks/{notebook_id}/chat",
                headers=headers_a,
                json_body={
                    "question": "What was the lunar titanium yield on Phobos Base 9?",
                    "source_ids": [source_id],
                },
            )
            unans_answer = "".join(p.get("text", "") for ev, p in unans_events if ev == "token")
            unans_cites = [p for ev, p in unans_events if ev == "citation_verify"]
            assert is_grounded_refusal(unans_answer), f"Expected refusal, got: {unans_answer}"
            assert not any(c.get("verified") for c in unans_cites)
            return {
                "cache_hit": True,
                "cache_client_ttft_ms": round(cache_ttft_ms, 2),
                "unanswerable_refused": True,
            }

        await _run_stage("6_query_cache_and_grounded_refusal", _stage_cache_and_refusal())

        # Stage 7: Usage Accounting & Studio Artifact Generation
        async def _stage_usage_and_studio() -> dict[str, Any]:
            usage_resp = await client.get(f"{base}/notebooks/{notebook_id}/usage", headers=headers_a)
            usage_resp.raise_for_status()
            u = usage_resp.json()
            assert u["assistant_messages"] >= 2
            assert u["cache_hits"] >= 1
            assert u["avg_ttft_ms"] is not None

            art_resp = await client.post(
                f"{base}/notebooks/{notebook_id}/artifacts",
                headers=headers_a,
                json={"kind": "summary", "source_ids": [source_id]},
            )
            assert art_resp.status_code == 201, art_resp.text
            summary_id = art_resp.json()["artifact_id"]
            artifact_ids.append(summary_id)

            deadline = time.monotonic() + artifact_timeout_s
            summary_out: dict[str, Any] = {}
            while time.monotonic() < deadline:
                poll = await client.get(f"{base}/artifacts/{summary_id}", headers=headers_a)
                poll.raise_for_status()
                summary_out = poll.json()
                if summary_out["status"] == "ready":
                    break
                if summary_out["status"] == "failed":
                    raise RuntimeError(f"Summary artifact failed: {summary_out.get('error')}")
                await asyncio.sleep(0.2 if mode == "local" else 1.0)
            else:
                raise TimeoutError(f"Timed out waiting for summary artifact {summary_id}")

            assert summary_out["content"] and "executive_overview" in summary_out["content"]
            details: dict[str, Any] = {
                "assistant_messages": u["assistant_messages"],
                "cache_hits": u["cache_hits"],
                "avg_ttft_ms": u["avg_ttft_ms"],
                "summary_artifact_id": summary_id,
            }

            if include_audio:
                aud_resp = await client.post(
                    f"{base}/notebooks/{notebook_id}/artifacts",
                    headers=headers_a,
                    json={
                        "kind": "audio",
                        "source_ids": [source_id],
                        "options": {
                            "tts_provider": audio_provider,
                            "target_duration_minutes": 1.5,
                        },
                    },
                )
                assert aud_resp.status_code == 201, aud_resp.text
                audio_id = aud_resp.json()["artifact_id"]
                artifact_ids.append(audio_id)

                deadline = time.monotonic() + max(artifact_timeout_s, 180.0)
                aud_out: dict[str, Any] = {}
                while time.monotonic() < deadline:
                    poll = await client.get(f"{base}/artifacts/{audio_id}", headers=headers_a)
                    poll.raise_for_status()
                    aud_out = poll.json()
                    if aud_out["status"] == "ready":
                        break
                    if aud_out["status"] == "failed":
                        raise RuntimeError(f"Audio artifact failed: {aud_out.get('error')}")
                    await asyncio.sleep(0.2 if mode == "local" else 1.5)
                else:
                    raise TimeoutError(f"Timed out waiting for audio artifact {audio_id}")
                assert aud_out.get("audio_url")
                details["audio_artifact_id"] = audio_id
            return details

        await _run_stage("7_usage_ledger_and_studio_artifacts", _stage_usage_and_studio())

        # Stage 8: Cascade Teardown
        async def _stage_cleanup() -> dict[str, Any]:
            for aid in list(artifact_ids):
                del_a = await client.delete(f"{base}/artifacts/{aid}", headers=headers_a)
                del_a.raise_for_status()
                artifact_ids.remove(aid)
            if source_id:
                del_s = await client.delete(f"{base}/sources/{source_id}", headers=headers_a)
                del_s.raise_for_status()
            if notebook_id:
                del_n = await client.delete(f"{base}/notebooks/{notebook_id}", headers=headers_a)
                del_n.raise_for_status()
                chk = await client.get(f"{base}/notebooks/{notebook_id}", headers=headers_a)
                assert chk.status_code == 404
            return {"cleaned_notebook_id": notebook_id}

        await _run_stage("8_cascade_teardown", _stage_cleanup())

    except (AssertionError, httpx.HTTPError, KeyError, RuntimeError, TimeoutError):
        # Best-effort cleanup if an earlier stage raised after creating resources
        if headers_a:
            for aid in artifact_ids:
                try:
                    await client.delete(f"{base}/artifacts/{aid}", headers=headers_a)
                except httpx.HTTPError as cleanup_exc:
                    print(f"[smoke cleanup warning] artifact {aid}: {cleanup_exc}", file=sys.stderr)
            if notebook_id:
                try:
                    await client.delete(f"{base}/notebooks/{notebook_id}", headers=headers_a)
                except httpx.HTTPError as cleanup_exc:
                    print(
                        f"[smoke cleanup warning] notebook {notebook_id}: {cleanup_exc}",
                        file=sys.stderr,
                    )

    return SmokeReport(
        mode=mode,
        api_base_url=api_base_url,
        web_base_url=web_base_url if mode == "live" else None,
        passed=bool(stages) and all(s.passed for s in stages),
        total_duration_ms=round((time.perf_counter() - t_suite_start) * 1000.0, 2),
        stages=stages,
    )


async def run_smoke_suite(
    *,
    mode: Literal["live", "local"] = "live",
    api_base_url: str = "http://localhost:8000",
    web_base_url: str | None = "http://localhost:3000",
    max_retrieval_ms: float = 400.0,
    max_ttft_ms: float = 2000.0,
    include_audio: bool = False,
    audio_provider: str = "mock",
    ingest_timeout_s: float = 120.0,
    artifact_timeout_s: float = 60.0,
    metrics_token: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> SmokeReport:
    """Run the 8-stage Day 25 end-to-end smoke suite in ``live`` or ``local`` mode."""
    if mode == "local" and client is None:
        async with _local_asgi_context() as (local_client, _):
            return await _run_smoke_stages(
                local_client,
                mode="local",
                api_base_url="http://local-api.test",
                web_base_url=None,
                max_retrieval_ms=max_retrieval_ms,
                max_ttft_ms=max_ttft_ms,
                include_audio=include_audio,
                audio_provider=audio_provider,
                ingest_timeout_s=ingest_timeout_s,
                artifact_timeout_s=artifact_timeout_s,
                metrics_token=metrics_token,
            )

    owns_client = client is None
    active_client = client or httpx.AsyncClient(timeout=120.0)
    try:
        return await _run_smoke_stages(
            active_client,
            mode=mode,
            api_base_url=api_base_url,
            web_base_url=web_base_url,
            max_retrieval_ms=max_retrieval_ms,
            max_ttft_ms=max_ttft_ms,
            include_audio=include_audio,
            audio_provider=audio_provider,
            ingest_timeout_s=ingest_timeout_s,
            artifact_timeout_s=artifact_timeout_s,
            metrics_token=metrics_token,
        )
    finally:
        if owns_client:
            await active_client.aclose()


def format_smoke_summary(report: SmokeReport) -> str:
    """Format human-readable summary of all smoke test stages."""
    lines = [
        f"=== Day 25 End-to-End Smoke Report (mode={report.mode}) ===",
        f"API: {report.api_base_url} | Total Time: {report.total_duration_ms:.1f} ms",
    ]
    for st in report.stages:
        tag = "PASS" if st.passed else "FAIL"
        extra = f" | {json.dumps(st.details)}" if st.details else f" | {st.error}"
        lines.append(f"  [{tag}] {st.name} ({st.duration_ms:.1f} ms){extra}")
    lines.append(f"SMOKE STATUS: {'PASSED' if report.passed else 'FAILED'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Execute Day 25 8-stage end-to-end smoke suite."
    )
    parser.add_argument("--mode", choices=["live", "local"], default="live")
    parser.add_argument("--api-base-url", default="http://localhost:8000")
    parser.add_argument("--web-base-url", default="http://localhost:3000")
    parser.add_argument("--no-web", action="store_true", help="Skip Next.js /api/health probe")
    parser.add_argument("--max-retrieval-ms", type=float, default=400.0)
    parser.add_argument("--max-ttft-ms", type=float, default=2000.0)
    parser.add_argument("--include-audio", action="store_true")
    parser.add_argument("--audio-provider", default="mock")
    parser.add_argument("--ingest-timeout-s", type=float, default=120.0)
    parser.add_argument("--artifact-timeout-s", type=float, default=60.0)
    parser.add_argument("--metrics-token", default=None)
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)

    report = asyncio.run(
        run_smoke_suite(
            mode=args.mode,
            api_base_url=args.api_base_url,
            web_base_url=None if args.no_web else args.web_base_url,
            max_retrieval_ms=args.max_retrieval_ms,
            max_ttft_ms=args.max_ttft_ms,
            include_audio=args.include_audio,
            audio_provider=args.audio_provider,
            ingest_timeout_s=args.ingest_timeout_s,
            artifact_timeout_s=args.artifact_timeout_s,
            metrics_token=args.metrics_token,
        )
    )

    if args.output is not None:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(report.model_dump_json(indent=2))
    else:
        print(format_smoke_summary(report))
    return 0 if report.passed else 1


if __name__ == "__main__":
    sys.exit(main())
