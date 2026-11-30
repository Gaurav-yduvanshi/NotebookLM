"""
tests/test_chat_attachments.py
==============================
Tests for multimodal chat image pasting & attachments:
- POST /notebooks/{id}/chat/attachments/upload-url validation & tenant boundaries
- Direct image-only and mixed image+source chat queries (refusal bypass when images attached)
- Cross-tenant storage_key tampering rejection
- GET /notebooks/{id}/messages presigned view_url hydration
- Ollama multimodal message normalization & SVG upload safety
"""
from __future__ import annotations

import io
import json
import uuid
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest
from httpx import AsyncClient
from PIL import Image
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.llm.gateway import LLMGateway
from app.llm.providers.ollama import _normalize_ollama_messages
from app.main import app
from app.models.orm import ChildChunk, ParentChunk, Source
from app.rag.citation_verifier import CitationVerifier
from app.rag.embeddings import QueryEmbeddingProvider
from app.rag.parent_context import preload_parent_context
from app.rag.reranker import CrossEncoderReranker, RerankedChunk, RerankResult
from app.rag.retrieval import HybridRetriever, RetrievalDiagnostics, RetrievedChunk
from app.routers.chat import get_chat_service
from app.services.chat_service import ChatService
from app.services.source_service import infer_source_type


def _sample_png_bytes(width: int = 40, height: int = 30) -> bytes:
    img = Image.new("RGB", (width, height), (20, 90, 200))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _parse_sse(raw_body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    cur = "message"
    for line in raw_body.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("event:"):
            cur = s[6:].strip()
        elif s.startswith("data:"):
            events.append((cur, json.loads(s[5:].strip())))
            cur = "message"
    return events


class _EmptyRetriever(HybridRetriever):
    async def search_with_diagnostics(self, *args: Any, **kwargs: Any) -> tuple[list[RetrievedChunk], RetrievalDiagnostics]:
        return [], RetrievalDiagnostics(0, 0, 0, 0)

    async def search_representative_with_diagnostics(
        self, *args: Any, **kwargs: Any
    ) -> tuple[list[RetrievedChunk], RetrievalDiagnostics]:
        return [], RetrievalDiagnostics(0, 0, 0, 0)


class _EmptyReranker(CrossEncoderReranker):
    async def rerank(self, query: str, candidates: list[RetrievedChunk], **kwargs: Any) -> RerankResult:
        return RerankResult(chunks=[], refusal_triggered=True, refusal_message="no text", top_score=0.0)


class _StubEmbeddingProvider(QueryEmbeddingProvider):
    def get_query_embedding_optional(self, query: str) -> list[float] | None:
        return None


@pytest.mark.asyncio
async def test_chat_attachment_upload_url_validation_and_tenant_isolation(
    client: AsyncClient,
    auth_headers: dict[str, str],
    user_b_headers: dict[str, str],
) -> None:
    nb_res = await client.post("/notebooks", headers=auth_headers, json={"title": "Visual Notebook"})
    assert nb_res.status_code == 201
    nb_id = nb_res.json()["id"]

    with patch("app.services.chat_service.storage_service") as mock_s3:
        mock_s3.generate_presigned_upload_url.return_value = "http://s3/put-url"
        mock_s3.generate_presigned_view_url.return_value = "http://s3/view-url"

        ok = await client.post(
            f"/notebooks/{nb_id}/chat/attachments/upload-url",
            headers=auth_headers,
            json={"filename": "screenshot.png", "size": 2048, "mime_type": "image/png"},
        )
        assert ok.status_code == 200
        body = ok.json()
        assert body["storage_key"].startswith(f"chat-attachments/{nb_id}/")
        assert body["put_url"] == "http://s3/put-url"
        assert body["view_url"] == "http://s3/view-url"

        # Foreign user cannot mint upload URL
        forbidden = await client.post(
            f"/notebooks/{nb_id}/chat/attachments/upload-url",
            headers=user_b_headers,
            json={"filename": "screenshot.png", "size": 2048, "mime_type": "image/png"},
        )
        assert forbidden.status_code == 404

    # SVG / non-image MIME types rejected cleanly
    bad_mime = await client.post(
        f"/notebooks/{nb_id}/chat/attachments/upload-url",
        headers=auth_headers,
        json={"filename": "xss.svg", "size": 512, "mime_type": "image/svg+xml"},
    )
    assert bad_mime.status_code == 422


@pytest.mark.asyncio
async def test_chat_direct_image_only_query_bypasses_refusal_and_hydrates_messages(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    nb_res = await client.post("/notebooks", headers=auth_headers, json={"title": "Empty Visual NB"})
    nb_id = nb_res.json()["id"]
    att_id = str(uuid.uuid4())
    storage_key = f"chat-attachments/{nb_id}/{att_id}/pasted-image.png"
    png_bytes = _sample_png_bytes()

    captured_payloads: list[dict[str, Any]] = []

    def respond(req: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(req.content.decode("utf-8")))
        sse = (
            b'data: {"choices": [{"delta": {"content": "This image shows a blue rectangle."}}]}\n\n'
            b'data: {"choices": [], "usage": {"prompt_tokens": 90, "completion_tokens": 7}}\n\n'
            b"data: [DONE]\n\n"
        )
        return httpx.Response(200, content=sse)

    gateway = LLMGateway(
        provider="openai",
        model="gpt-4o-mini",
        config=Settings(OPENAI_API_KEY="test-key", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(respond),
    )
    service = ChatService(
        llm_gateway=gateway,
        retriever=_EmptyRetriever(),
        reranker=_EmptyReranker(),
        embedding_provider=_StubEmbeddingProvider(model_id="BAAI/bge-m3"),
    )

    mock_s3_client = MagicMock()
    mock_s3_client.get_object.return_value = {"Body": io.BytesIO(png_bytes)}
    mock_storage = MagicMock()
    mock_storage.client = mock_s3_client
    mock_storage.generate_presigned_view_url.return_value = "http://minio.local/signed-image.png"

    app.dependency_overrides[get_chat_service] = lambda: service
    try:
        with patch("app.services.chat_service.storage_service", mock_storage):
            # Empty question + attached pasted image should succeed without refusal!
            res = await client.post(
                f"/notebooks/{nb_id}/chat",
                headers=auth_headers,
                json={
                    "question": "",
                    "attachments": [
                        {
                            "id": att_id,
                            "storage_key": storage_key,
                            "mime_type": "image/png",
                            "filename": "pasted-image.png",
                            "size": len(png_bytes),
                            "width": 40,
                            "height": 30,
                        }
                    ],
                },
            )
            assert res.status_code == 200
            events = _parse_sse(res.text)
            assert events[0][0] == "stream_start"
            assert events[0][1]["attachments"][0]["view_url"] == "http://minio.local/signed-image.png"
            tokens = "".join(d["text"] for ev, d in events if ev == "token")
            assert "blue rectangle" in tokens

            # Reload persisted history and confirm hydrated view_url
            hist = await client.get(f"/notebooks/{nb_id}/messages", headers=auth_headers)
            assert hist.status_code == 200
            msgs = hist.json()
            assert len(msgs) == 2
            assert msgs[0]["role"] == "user"
            assert msgs[0]["attachments"][0]["view_url"] == "http://minio.local/signed-image.png"
    finally:
        app.dependency_overrides.pop(get_chat_service, None)

    assert len(captured_payloads) == 1
    user_msg_content = captured_payloads[0]["messages"][-1]["content"]
    assert isinstance(user_msg_content, list)
    assert user_msg_content[0]["type"] == "text"
    assert user_msg_content[1]["type"] == "image_url"
    assert user_msg_content[1]["image_url"]["url"].startswith("data:image/png;base64,")


@pytest.mark.asyncio
async def test_chat_rejects_foreign_notebook_attachment_key_and_text_plus_image_bypasses_refusal(
    client: AsyncClient,
    auth_headers: dict[str, str],
) -> None:
    nb_a = (await client.post("/notebooks", headers=auth_headers, json={"title": "NB A"})).json()["id"]
    nb_b = (await client.post("/notebooks", headers=auth_headers, json={"title": "NB B"})).json()["id"]

    # Reject tampering with another notebook's attachment key
    bad = await client.post(
        f"/notebooks/{nb_a}/chat",
        headers=auth_headers,
        json={
            "question": "What is this?",
            "attachments": [
                {
                    "id": str(uuid.uuid4()),
                    "storage_key": f"chat-attachments/{nb_b}/{uuid.uuid4()}/leak.png",
                    "mime_type": "image/png",
                    "filename": "leak.png",
                }
            ],
        },
    )
    assert bad.status_code == 400

    # Text question + attached image when notebook has zero matching chunks should STILL answer visually
    png_bytes = _sample_png_bytes()

    def respond(req: httpx.Request) -> httpx.Response:
        sse = (
            b'data: {"choices": [{"delta": {"content": "Visual explanation."}}]}\n\n'
            b"data: [DONE]\n\n"
        )
        return httpx.Response(200, content=sse)

    gateway = LLMGateway(
        provider="openai",
        model="gpt-4o-mini",
        config=Settings(OPENAI_API_KEY="test-key", LLM_MAX_RETRIES=0),
        http_transport=httpx.MockTransport(respond),
    )
    service = ChatService(
        llm_gateway=gateway,
        retriever=_EmptyRetriever(),
        reranker=_EmptyReranker(),
        embedding_provider=_StubEmbeddingProvider(model_id="BAAI/bge-m3"),
    )
    mock_s3_client = MagicMock()
    mock_s3_client.get_object.return_value = {"Body": io.BytesIO(png_bytes)}
    mock_storage = MagicMock()
    mock_storage.client = mock_s3_client
    mock_storage.generate_presigned_view_url.return_value = "http://s3/ok"

    app.dependency_overrides[get_chat_service] = lambda: service
    try:
        with patch("app.services.chat_service.storage_service", mock_storage):
            res = await client.post(
                f"/notebooks/{nb_a}/chat",
                headers=auth_headers,
                json={
                    "question": "Explain this error screenshot",
                    "attachments": [
                        {
                            "id": str(uuid.uuid4()),
                            "storage_key": f"chat-attachments/{nb_a}/{uuid.uuid4()}/err.png",
                            "mime_type": "image/png",
                            "filename": "err.png",
                        }
                    ],
                },
            )
            assert res.status_code == 200
            tokens = "".join(d["text"] for ev, d in _parse_sse(res.text) if ev == "token")
            assert "Visual explanation." in tokens
    finally:
        app.dependency_overrides.pop(get_chat_service, None)


def test_ollama_normalizes_multimodal_image_parts() -> None:
    messages = [
        {"role": "system", "content": "sys"},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "What is shown?"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
            ],
        },
    ]
    out = _normalize_ollama_messages(messages)
    assert out[0] == {"role": "system", "content": "sys"}
    assert out[1] == {"role": "user", "content": "What is shown?", "images": ["QUJD"]}


def test_infer_source_type_handles_raster_images_and_ignores_svg() -> None:
    assert infer_source_type("diagram.webp", "image/webp") == "image"
    assert infer_source_type("anim.gif", "image/gif") == "image"
    assert infer_source_type("vector.svg", "image/svg+xml") == "text"


@pytest.mark.asyncio
async def test_preload_parent_context_preserves_image_source_type_and_verifier_locator(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    nb_res = await client.post("/notebooks", headers=auth_headers, json={"title": "Image Citation NB"})
    nb_id = uuid.UUID(nb_res.json()["id"])

    img_src = Source(notebook_id=nb_id, type="image", title="diagram.png", status="ready")
    db_session.add(img_src)
    await db_session.flush()

    parent = ParentChunk(
        source_id=img_src.id,
        notebook_id=nb_id,
        ordinal=0,
        text="Redis caches grounded RAG answers between requests.",
        section_path="Visual Summary",
        page_start=1,
        page_end=1,
        token_count=12,
    )
    db_session.add(parent)
    await db_session.flush()

    child = ChildChunk(
        parent_id=parent.id,
        source_id=img_src.id,
        notebook_id=nb_id,
        ordinal=0,
        section_path="Visual Summary",
        text="Redis caches grounded RAG answers between requests.",
        embedding_model_id="BAAI/bge-m3",
        page_number=1,
        bboxes=[{"page": 1, "rect": [0.05, 0.2, 0.95, 0.45]}],
        chunk_hash="hash-img-1",
    )
    db_session.add(child)
    await db_session.commit()

    reranked = RerankedChunk(
        chunk=RetrievedChunk(
            id=child.id,
            parent_id=parent.id,
            source_id=img_src.id,
            notebook_id=nb_id,
            text=child.text,
            section_path=child.section_path,
            page_number=1,
            bboxes=child.bboxes,
            char_start=None,
            char_end=None,
            timestamp_start=None,
            timestamp_end=None,
            rrf_score=0.03,
            vector_distance=0.1,
            bm25_score=3.0,
            vector_rank=1,
            bm25_rank=1,
        ),
        rerank_score=0.95,
        rerank_rank=0,
    )
    preloaded = await preload_parent_context(db_session, [reranked], notebook_id=nb_id)
    assert preloaded.parents[0].source_type == "image"

    verifier = CitationVerifier(embedding_provider=_StubEmbeddingProvider(model_id="BAAI/bge-m3"))
    results = verifier.verify_sentence("Redis caches grounded RAG answers [1].", preloaded)
    assert len(results) == 1
    assert results[0].verified is True
    assert results[0].locator_type() == "image"
    assert results[0].normalized_bboxes() == [[0.05, 0.2, 0.95, 0.45]]
