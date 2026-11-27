"""
tests/test_cross_tenant_security.py
===================================
Day 23 Cross-Tenant Security & Isolation Integration Suite.

Verifies zero cross-tenant data leakage or privilege escalation across:
1. JWT forgery / alg=none / expired / unknown-sub / malformed UUID validation
2. Notebooks & Sources CRUD, upload-url, confirm, view-url, content, SSE events, delete
3. Path-traversal & dot-only filename sanitization
4. Cross-tenant BOLA parameter tampering (foreign source_ids / foreign conversation_id)
5. Studio Artifacts & presigned MinIO audio isolation
6. HybridRetriever SQL/ParadeDB pushdown, preload_parent_context notebook isolation,
   and RedisQueryCache cross-tenant key separation.
"""
from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from httpx import AsyncClient
from jose import jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.orm import ChildChunk, Conversation, Message, ParentChunk, Source, User
from app.rag.parent_context import preload_parent_context
from app.rag.query_cache import RedisQueryCache
from app.rag.reranker import RerankedChunk
from app.rag.retrieval import HybridRetriever, RetrievedChunk
from app.services.source_service import sanitize_filename


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


async def _create_tenant_workspace(
    client: AsyncClient,
    db_session: AsyncSession,
    headers: dict[str, str],
    *,
    title: str,
    secret_text: str,
) -> dict[str, str]:
    nb_resp = await client.post("/notebooks", headers=headers, json={"title": title})
    assert nb_resp.status_code == 201
    nb_id = nb_resp.json()["id"]

    up_resp = await client.post(
        f"/notebooks/{nb_id}/sources/upload-url",
        headers=headers,
        json={"filename": "confidential.pdf", "size": 2048, "mime_type": "application/pdf"},
    )
    assert up_resp.status_code == 200
    src_id = up_resp.json()["source_id"]

    # Populate ready parent/child chunks + conversation + message directly in DB
    source = await db_session.get(Source, uuid.UUID(src_id))
    assert source is not None
    source.status = "ready"
    source.map_summary = {
        "title": "confidential.pdf",
        "thesis": secret_text,
        "themes": ["Confidential"],
        "entities": ["SecretProject"],
        "key_points": [secret_text],
        "summary": secret_text,
    }

    parent = ParentChunk(
        source_id=source.id,
        notebook_id=uuid.UUID(nb_id),
        ordinal=0,
        text=secret_text,
        section_path="Confidential Section",
        page_start=1,
        page_end=1,
        token_count=20,
    )
    db_session.add(parent)
    await db_session.flush()

    child = ChildChunk(
        parent_id=parent.id,
        source_id=source.id,
        notebook_id=uuid.UUID(nb_id),
        ordinal=0,
        text=secret_text,
        section_path="Confidential Section",
        page_number=1,
        bboxes=[{"x0": 0.1, "y0": 0.1, "x1": 0.8, "y1": 0.2}],
        embedding=[0.0] * 1024,
        embedding_model_id="BAAI/bge-m3",
        chunk_hash=f"hash-{uuid.uuid4()}",
    )
    db_session.add(child)

    conv = Conversation(notebook_id=uuid.UUID(nb_id), title="Secret Discussion")
    db_session.add(conv)
    await db_session.flush()

    msg = Message(
        conversation_id=conv.id,
        role="assistant",
        content=f"Confidential answer: {secret_text}",
        citations=[],
        selected_source_ids=[src_id],
        usage={},
    )
    db_session.add(msg)
    await db_session.commit()

    return {
        "notebook_id": nb_id,
        "source_id": src_id,
        "parent_id": str(parent.id),
        "child_id": str(child.id),
        "conversation_id": str(conv.id),
    }


@pytest.mark.asyncio
class TestAuthAndTokenForgeryMatrix:
    async def test_unauthenticated_requests_rejected_across_protected_routes(
        self, client: AsyncClient
    ) -> None:
        rand_id = str(uuid.uuid4())
        endpoints = [
            ("GET", "/notebooks"),
            ("POST", "/notebooks"),
            ("GET", f"/notebooks/{rand_id}"),
            ("PATCH", f"/notebooks/{rand_id}"),
            ("DELETE", f"/notebooks/{rand_id}"),
            ("GET", f"/notebooks/{rand_id}/sources"),
            ("POST", f"/notebooks/{rand_id}/sources/upload-url"),
            ("GET", f"/sources/{rand_id}"),
            ("POST", f"/sources/{rand_id}/confirm"),
            ("DELETE", f"/sources/{rand_id}"),
            ("GET", f"/sources/{rand_id}/view-url"),
            ("GET", f"/sources/{rand_id}/content"),
            ("GET", f"/sources/{rand_id}/events"),
            ("POST", f"/notebooks/{rand_id}/chat"),
            ("GET", f"/notebooks/{rand_id}/messages"),
            ("GET", f"/notebooks/{rand_id}/usage"),
            ("POST", f"/notebooks/{rand_id}/artifacts"),
            ("GET", f"/notebooks/{rand_id}/artifacts"),
            ("GET", "/artifacts/tts-models"),
            ("GET", f"/artifacts/{rand_id}"),
            ("DELETE", f"/artifacts/{rand_id}"),
        ]
        for method, path in endpoints:
            resp = await client.request(method, path)
            assert resp.status_code == 401, f"{method} {path} returned {resp.status_code}"

    async def test_jwt_forgery_alg_none_expired_and_unknown_user_rejected(
        self, client: AsyncClient, db_session: AsyncSession, auth_headers: dict[str, str]
    ) -> None:
        from sqlalchemy import select

        alice = (
            await db_session.execute(select(User).where(User.email == "alice@example.com"))
        ).scalar_one()

        # 1. alg=none unsigned JWT claiming Alice's ID
        header = _b64url(json.dumps({"alg": "none", "typ": "JWT"}).encode())
        exp = int((datetime.now(UTC) + timedelta(minutes=30)).timestamp())
        payload = _b64url(json.dumps({"sub": str(alice.id), "exp": exp}).encode())
        alg_none_token = f"{header}.{payload}."
        assert (
            await client.get("/notebooks", headers={"Authorization": f"Bearer {alg_none_token}"})
        ).status_code == 401

        # 2. Signed with wrong secret
        wrong_secret_tok = jwt.encode(
            {"sub": str(alice.id), "exp": exp},
            "attacker-controlled-secret",
            algorithm="HS256",
        )
        assert (
            await client.get("/notebooks", headers={"Authorization": f"Bearer {wrong_secret_tok}"})
        ).status_code == 401

        # 3. Expired token
        past_exp = int((datetime.now(UTC) - timedelta(minutes=5)).timestamp())
        expired_tok = jwt.encode(
            {"sub": str(alice.id), "exp": past_exp},
            settings.JWT_SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )
        assert (
            await client.get("/notebooks", headers={"Authorization": f"Bearer {expired_tok}"})
        ).status_code == 401

        # 4. Non-existent UUID sub
        ghost_tok = jwt.encode(
            {"sub": str(uuid.uuid4()), "exp": exp},
            settings.JWT_SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )
        assert (
            await client.get("/notebooks", headers={"Authorization": f"Bearer {ghost_tok}"})
        ).status_code == 401

        # 5. Malformed sub
        bad_sub_tok = jwt.encode(
            {"sub": "not-a-uuid", "exp": exp},
            settings.JWT_SECRET_KEY,
            algorithm=settings.JWT_ALGORITHM,
        )
        assert (
            await client.get("/notebooks", headers={"Authorization": f"Bearer {bad_sub_tok}"})
        ).status_code == 401

        # 6. Malformed path UUID returns 422 validation error, never 500
        bad_path = await client.get("/notebooks/not-a-valid-uuid", headers=auth_headers)
        assert bad_path.status_code == 422

        # 7. SSE ?token= rejects forged JWT
        sse_forged = await client.get(f"/sources/{uuid.uuid4()}/events?token={wrong_secret_tok}")
        assert sse_forged.status_code == 401


@pytest.mark.asyncio
class TestCrossTenantResourceIsolation:
    async def test_user_b_cannot_read_modify_or_delete_user_a_sources_or_storage(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
    ) -> None:
        tenant_a = await _create_tenant_workspace(
            client,
            db_session,
            auth_headers,
            title="Tenant A Vault",
            secret_text="TENANT_A_ALPHA_KEY_9941",
        )
        nb_a = tenant_a["notebook_id"]
        src_a = tenant_a["source_id"]

        # List sources on User A's notebook -> 404
        assert (
            await client.get(f"/notebooks/{nb_a}/sources", headers=user_b_headers)
        ).status_code == 404

        # Upload URL on User A's notebook -> 404
        assert (
            await client.post(
                f"/notebooks/{nb_a}/sources/upload-url",
                headers=user_b_headers,
                json={"filename": "intrude.pdf", "size": 512, "mime_type": "application/pdf"},
            )
        ).status_code == 404

        # Get, confirm, view-url, content, events (both header and ?token=) -> 404
        assert (await client.get(f"/sources/{src_a}", headers=user_b_headers)).status_code == 404
        assert (
            await client.post(f"/sources/{src_a}/confirm", headers=user_b_headers, json={})
        ).status_code == 404
        assert (
            await client.get(f"/sources/{src_a}/view-url", headers=user_b_headers)
        ).status_code == 404

        content_resp = await client.get(f"/sources/{src_a}/content", headers=user_b_headers)
        assert content_resp.status_code == 404
        assert "TENANT_A_ALPHA_KEY_9941" not in content_resp.text

        token_b = user_b_headers["Authorization"].split(" ")[1]
        assert (
            await client.get(f"/sources/{src_a}/events", headers=user_b_headers)
        ).status_code == 404
        assert (
            await client.get(f"/sources/{src_a}/events?token={token_b}")
        ).status_code == 404

        # Delete User A's source -> 404 AND S3 delete_object is NEVER called
        with patch("app.services.source_service.storage_service.delete_object") as mock_del:
            del_resp = await client.delete(f"/sources/{src_a}", headers=user_b_headers)
            assert del_resp.status_code == 404
            mock_del.assert_not_called()

        # Verify User A still retains full access to source content
        a_content = await client.get(f"/sources/{src_a}/content", headers=auth_headers)
        assert a_content.status_code == 200
        assert "TENANT_A_ALPHA_KEY_9941" in a_content.json()["content"]

    async def test_parameter_tampering_foreign_source_and_conversation_ids_rejected(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
    ) -> None:
        tenant_a = await _create_tenant_workspace(
            client,
            db_session,
            auth_headers,
            title="Tenant A Research",
            secret_text="TENANT_A_TOP_SECRET_OMEGA",
        )
        tenant_b = await _create_tenant_workspace(
            client,
            db_session,
            user_b_headers,
            title="Tenant B Research",
            secret_text="TENANT_B_NORMAL_DATA",
        )
        nb_a, src_a, conv_a = (
            tenant_a["notebook_id"],
            tenant_a["source_id"],
            tenant_a["conversation_id"],
        )
        nb_b = tenant_b["notebook_id"]

        # 1. User B passes User A's source_id inside User B's own notebook chat -> 400
        chat_bola = await client.post(
            f"/notebooks/{nb_b}/chat",
            headers=user_b_headers,
            json={"question": "Summarize this", "source_ids": [src_a]},
        )
        assert chat_bola.status_code == 400
        assert "TENANT_A_TOP_SECRET_OMEGA" not in chat_bola.text

        # 2. User B passes User A's conversation_id inside User B's own notebook chat -> 404
        conv_bola = await client.post(
            f"/notebooks/{nb_b}/chat",
            headers=user_b_headers,
            json={"question": "Continue conversation", "conversation_id": conv_a},
        )
        assert conv_bola.status_code == 404

        # 3. User B queries User B's messages passing User A's conversation_id -> empty []
        msg_bola = await client.get(
            f"/notebooks/{nb_b}/messages?conversation_id={conv_a}",
            headers=user_b_headers,
        )
        assert msg_bola.status_code == 200
        assert msg_bola.json() == []

        # 4. User B queries User A's notebook messages or usage directly -> 404
        assert (
            await client.get(f"/notebooks/{nb_a}/messages", headers=user_b_headers)
        ).status_code == 404
        assert (
            await client.get(f"/notebooks/{nb_a}/usage", headers=user_b_headers)
        ).status_code == 404

        # 5. User B passes User A's source_id inside User B's own notebook artifact -> 400
        art_bola = await client.post(
            f"/notebooks/{nb_b}/artifacts",
            headers=user_b_headers,
            json={"kind": "summary", "source_ids": [src_a]},
        )
        assert art_bola.status_code == 400

    async def test_artifact_and_presigned_audio_isolation(
        self,
        client: AsyncClient,
        db_session: AsyncSession,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
    ) -> None:
        tenant_a = await _create_tenant_workspace(
            client,
            db_session,
            auth_headers,
            title="Tenant A Audio Vault",
            secret_text="SECRET_AUDIO_TRANSCRIPT",
        )
        nb_a = tenant_a["notebook_id"]
        src_a = tenant_a["source_id"]

        art_resp = await client.post(
            f"/notebooks/{nb_a}/artifacts",
            headers=auth_headers,
            json={"kind": "audio", "source_ids": [src_a]},
        )
        assert art_resp.status_code == 201
        art_id = art_resp.json()["artifact_id"]

        # User B cannot trigger, list, poll, or delete User A's artifact
        assert (
            await client.post(
                f"/notebooks/{nb_a}/artifacts",
                headers=user_b_headers,
                json={"kind": "summary"},
            )
        ).status_code == 404
        assert (
            await client.get(f"/notebooks/{nb_a}/artifacts", headers=user_b_headers)
        ).status_code == 404
        assert (
            await client.get(f"/artifacts/{art_id}", headers=user_b_headers)
        ).status_code == 404
        assert (
            await client.delete(f"/artifacts/{art_id}", headers=user_b_headers)
        ).status_code == 404


def test_sanitize_filename_blocks_path_traversal() -> None:
    assert sanitize_filename("../../etc/passwd") == "passwd"
    assert sanitize_filename("..\\..\\secret.pdf") == "secret.pdf"
    assert sanitize_filename("..") == "uploaded_document"
    assert sanitize_filename("....") == "uploaded_document"
    assert sanitize_filename(".env") == "env"
    assert sanitize_filename("") == "uploaded_document"
    assert sanitize_filename("Q4 Financial Report (2025).pdf") == "Q4 Financial Report _2025_.pdf"


@pytest.mark.asyncio
async def test_preload_parent_context_enforces_notebook_boundary_defense_in_depth(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
    user_b_headers: dict[str, str],
) -> None:
    tenant_a = await _create_tenant_workspace(
        client,
        db_session,
        auth_headers,
        title="Notebook A",
        secret_text="TENANT_A_ONLY_CHUNK",
    )
    tenant_b = await _create_tenant_workspace(
        client,
        db_session,
        user_b_headers,
        title="Notebook B",
        secret_text="TENANT_B_ONLY_CHUNK",
    )

    nb_a = uuid.UUID(tenant_a["notebook_id"])
    nb_b = uuid.UUID(tenant_b["notebook_id"])

    # Simulate a misbehaving retriever injecting Tenant A's chunk into Tenant B's query
    foreign_chunk = RetrievedChunk(
        id=uuid.uuid4(),
        parent_id=uuid.UUID(tenant_a["parent_id"]),
        source_id=uuid.UUID(tenant_a["source_id"]),
        notebook_id=nb_a,
        text="TENANT_A_ONLY_CHUNK",
        section_path="Secret",
        page_number=1,
        bboxes=None,
        char_start=None,
        char_end=None,
        timestamp_start=None,
        timestamp_end=None,
        rrf_score=0.5,
        vector_distance=0.1,
        bm25_score=9.0,
        vector_rank=1,
        bm25_rank=1,
    )
    own_chunk = RetrievedChunk(
        id=uuid.uuid4(),
        parent_id=uuid.UUID(tenant_b["parent_id"]),
        source_id=uuid.UUID(tenant_b["source_id"]),
        notebook_id=nb_b,
        text="TENANT_B_ONLY_CHUNK",
        section_path="Public",
        page_number=1,
        bboxes=None,
        char_start=None,
        char_end=None,
        timestamp_start=None,
        timestamp_end=None,
        rrf_score=0.4,
        vector_distance=0.2,
        bm25_score=7.0,
        vector_rank=2,
        bm25_rank=2,
    )

    preloaded = await preload_parent_context(
        db_session,
        [RerankedChunk(foreign_chunk, 0.99, 0), RerankedChunk(own_chunk, 0.85, 1)],
        notebook_id=nb_b,
    )
    assert len(preloaded.parents) == 1
    assert preloaded.parents[0].notebook_id == nb_b
    assert preloaded.parents[0].citation_index == 1
    assert "TENANT_A_ONLY_CHUNK" not in preloaded.parents[0].text

    # Also verify SQL pushdown clauses on HybridRetriever bind notebook_id unconditionally
    vec_sql = str(HybridRetriever._vector_statement(None))
    bm25_sql = str(HybridRetriever._bm25_statement(None))
    assert "notebook_id = :notebook_id" in vec_sql
    assert "paradedb.term('notebook_id', CAST(:notebook_term AS text))" in bm25_sql
    assert "AND notebook_id = :notebook_id" in bm25_sql


def test_redis_query_cache_keys_isolate_identical_queries_across_tenants() -> None:
    nb_a = uuid.uuid4()
    nb_b = uuid.uuid4()
    q_hash = RedisQueryCache.build_query_hash(
        rewritten_query="What is the Q4 budget?",
        source_ids=None,
        intent="factual",
        embedding_model_id="BAAI/bge-m3",
        llm_provider="nvidia",
        llm_model="test-model",
    )
    key_a = RedisQueryCache.build_cache_key(nb_a, 1, q_hash)
    key_b = RedisQueryCache.build_cache_key(nb_b, 1, q_hash)
    assert key_a != key_b
    assert str(nb_a) in key_a
    assert str(nb_b) in key_b
