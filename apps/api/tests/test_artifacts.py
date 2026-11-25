"""
tests/test_artifacts.py
=======================
Unit and integration tests for Studio Artifacts API:
- POST /notebooks/{id}/artifacts : create queued artifact
- GET  /notebooks/{id}/artifacts : list notebook artifacts
- GET  /artifacts/{id}           : poll artifact status and structured JSON
- DELETE /artifacts/{id}         : remove artifact
- Tenant boundary enforcement between User A and User B
- Direct generation validation
"""
from __future__ import annotations

import uuid
import pytest
from httpx import AsyncClient
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import Source
from app.services.artifact_service import generate_artifact_direct


SAMPLE_MAP_SUMMARY = {
    "title": "Quantum Computing Principles",
    "thesis": "Quantum computers utilize superposition and entanglement to solve specific computational problems exponentially faster.",
    "themes": ["Qubits", "Quantum Gates", "Error Correction"],
    "entities": ["Qubit", "Shor's Algorithm", "Grover's Algorithm"],
    "key_points": [
        "Qubits can exist in a superposition of states |0> and |1>.",
        "Quantum entanglement enables instant state correlation across spatial distances.",
        "Quantum error correction requires significant physical qubit overhead.",
    ],
    "summary": "Quantum computing represents a paradigm shift in computation utilizing superposition and entanglement.",
    "token_count": 320,
    "total_chunks": 10,
}


@pytest.fixture
async def user_a_notebook_with_source(
    client: AsyncClient,
    auth_headers: dict[str, str],
    db_session: AsyncSession,
) -> tuple[str, str]:
    """Create a notebook for User A with one ready source that has a map_summary."""
    # 1. Create notebook
    nb_resp = await client.post(
        "/notebooks",
        headers=auth_headers,
        json={"title": "Physics & Quantum Notebook"},
    )
    assert nb_resp.status_code == 201
    nb_id = nb_resp.json()["id"]

    # 2. Get upload URL for source
    up_resp = await client.post(
        f"/notebooks/{nb_id}/sources/upload-url",
        headers=auth_headers,
        json={
            "filename": "quantum.pdf",
            "size": 1024,
            "mime_type": "application/pdf",
        },
    )
    assert up_resp.status_code == 200
    src_id = up_resp.json()["source_id"]

    # 3. Confirm source
    await client.post(
        f"/sources/{src_id}/confirm",
        headers=auth_headers,
        json={},
    )

    # 4. In DB, mark source as ready and set precomputed map_summary
    await db_session.execute(
        update(Source)
        .where(Source.id == uuid.UUID(src_id))
        .values(status="ready", map_summary=SAMPLE_MAP_SUMMARY)
    )
    await db_session.commit()

    return nb_id, src_id


@pytest.mark.asyncio
class TestArtifactsAPI:
    async def test_trigger_executive_summary_success(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook_with_source: tuple[str, str],
    ):
        nb_id, src_id = user_a_notebook_with_source

        resp = await client.post(
            f"/notebooks/{nb_id}/artifacts",
            headers=auth_headers,
            json={
                "kind": "summary",
                "source_ids": [src_id],
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert "artifact_id" in data
        assert data["status"] == "queued"

        # Poll artifact
        art_id = data["artifact_id"]
        poll_resp = await client.get(f"/artifacts/{art_id}", headers=auth_headers)
        assert poll_resp.status_code == 200
        poll_data = poll_resp.json()
        assert poll_data["id"] == art_id
        assert poll_data["kind"] == "summary"
        assert poll_data["status"] == "queued"
        assert poll_data["source_ids"] == [src_id]

    async def test_trigger_faq_success(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook_with_source: tuple[str, str],
    ):
        nb_id, src_id = user_a_notebook_with_source

        resp = await client.post(
            f"/notebooks/{nb_id}/artifacts",
            headers=auth_headers,
            json={
                "kind": "faq",
                "source_ids": [src_id],
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "queued"

        art_id = data["artifact_id"]
        poll_resp = await client.get(f"/artifacts/{art_id}", headers=auth_headers)
        assert poll_resp.status_code == 200
        assert poll_resp.json()["kind"] == "faq"

    async def test_trigger_study_guide_success(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook_with_source: tuple[str, str],
    ):
        nb_id, src_id = user_a_notebook_with_source

        resp = await client.post(
            f"/notebooks/{nb_id}/artifacts",
            headers=auth_headers,
            json={
                "kind": "study_guide",
                "source_ids": [src_id],
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "queued"

        art_id = data["artifact_id"]
        poll_resp = await client.get(f"/artifacts/{art_id}", headers=auth_headers)
        assert poll_resp.status_code == 200
        assert poll_resp.json()["kind"] == "study_guide"

    async def test_trigger_timeline_success(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook_with_source: tuple[str, str],
    ):
        nb_id, src_id = user_a_notebook_with_source

        resp = await client.post(
            f"/notebooks/{nb_id}/artifacts",
            headers=auth_headers,
            json={
                "kind": "timeline",
                "source_ids": [src_id],
            },
        )
        assert resp.status_code == 201
        data = resp.json()
        assert data["status"] == "queued"

        art_id = data["artifact_id"]
        poll_resp = await client.get(f"/artifacts/{art_id}", headers=auth_headers)
        assert poll_resp.status_code == 200
        assert poll_resp.json()["kind"] == "timeline"

    async def test_trigger_artifact_defaults_to_all_ready_sources(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook_with_source: tuple[str, str],
    ):
        nb_id, src_id = user_a_notebook_with_source

        # Omit source_ids
        resp = await client.post(
            f"/notebooks/{nb_id}/artifacts",
            headers=auth_headers,
            json={"kind": "summary"},
        )
        assert resp.status_code == 201
        art_id = resp.json()["artifact_id"]

        poll_resp = await client.get(f"/artifacts/{art_id}", headers=auth_headers)
        assert poll_resp.status_code == 200
        assert poll_resp.json()["source_ids"] == [src_id]

    async def test_trigger_artifact_rejects_foreign_or_missing_source(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook_with_source: tuple[str, str],
    ):
        nb_id, _ = user_a_notebook_with_source
        fake_uuid = str(uuid.uuid4())

        resp = await client.post(
            f"/notebooks/{nb_id}/artifacts",
            headers=auth_headers,
            json={
                "kind": "summary",
                "source_ids": [fake_uuid],
            },
        )
        assert resp.status_code == 400
        assert "do not exist or belong to another notebook" in resp.json()["detail"]

    async def test_trigger_artifact_tenant_isolation(
        self,
        client: AsyncClient,
        user_b_headers: dict[str, str],
        user_a_notebook_with_source: tuple[str, str],
    ):
        nb_id, src_id = user_a_notebook_with_source

        # User B attempts to create artifact on User A's notebook
        resp = await client.post(
            f"/notebooks/{nb_id}/artifacts",
            headers=user_b_headers,
            json={"kind": "summary", "source_ids": [src_id]},
        )
        assert resp.status_code == 404

    async def test_poll_and_list_artifacts_tenant_isolation(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
        user_a_notebook_with_source: tuple[str, str],
    ):
        nb_id, src_id = user_a_notebook_with_source

        create_resp = await client.post(
            f"/notebooks/{nb_id}/artifacts",
            headers=auth_headers,
            json={"kind": "summary", "source_ids": [src_id]},
        )
        art_id = create_resp.json()["artifact_id"]

        # User B cannot poll User A's artifact
        b_poll = await client.get(f"/artifacts/{art_id}", headers=user_b_headers)
        assert b_poll.status_code == 404

        # User B cannot list User A's notebook artifacts
        b_list = await client.get(f"/notebooks/{nb_id}/artifacts", headers=user_b_headers)
        assert b_list.status_code == 404

        # User A can list
        a_list = await client.get(f"/notebooks/{nb_id}/artifacts", headers=auth_headers)
        assert a_list.status_code == 200
        assert len(a_list.json()) >= 1
        assert any(a["id"] == art_id for a in a_list.json())

    async def test_delete_artifact(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
        user_a_notebook_with_source: tuple[str, str],
    ):
        nb_id, src_id = user_a_notebook_with_source

        create_resp = await client.post(
            f"/notebooks/{nb_id}/artifacts",
            headers=auth_headers,
            json={"kind": "summary", "source_ids": [src_id]},
        )
        art_id = create_resp.json()["artifact_id"]

        # User B cannot delete User A's artifact
        b_del = await client.delete(f"/artifacts/{art_id}", headers=user_b_headers)
        assert b_del.status_code == 404

        # User A deletes
        a_del = await client.delete(f"/artifacts/{art_id}", headers=auth_headers)
        assert a_del.status_code == 200
        assert a_del.json() == {"success": True}

        # Subsequent poll returns 404
        get_again = await client.get(f"/artifacts/{art_id}", headers=auth_headers)
        assert get_again.status_code == 404


@pytest.mark.asyncio
async def test_direct_artifact_generation(
    client: AsyncClient,
    auth_headers: dict[str, str],
    user_a_notebook_with_source: tuple[str, str],
    db_session: AsyncSession,
):
    nb_id, src_id = user_a_notebook_with_source

    create_resp = await client.post(
        f"/notebooks/{nb_id}/artifacts",
        headers=auth_headers,
        json={"kind": "summary", "source_ids": [src_id]},
    )
    art_id = uuid.UUID(create_resp.json()["artifact_id"])

    # Query current user ID from DB
    from app.models.orm import User
    from sqlalchemy import select
    res = await db_session.execute(select(User).where(User.email == "alice@example.com"))
    user = res.scalar_one()

    # Create mock gateway to avoid external network calls during unit test
    from unittest.mock import AsyncMock, MagicMock
    from app.llm.gateway import LLMResponse, TokenUsage
    mock_gateway = MagicMock()
    mock_gateway.complete = AsyncMock(
        return_value=LLMResponse(
            text=(
                '{\n'
                '  "title": "Quantum Computing Principles & Systems",\n'
                '  "executive_overview": "Quantum computation harnesses state superposition and entanglement.",\n'
                '  "key_takeaways": ["Qubits enable exponential computational acceleration in specific domains."],\n'
                '  "themes": [\n'
                '    {\n'
                '      "theme": "Quantum Mechanics",\n'
                '      "summary": "Core principles of quantum physics in computation.",\n'
                '      "bullet_points": ["Superposition and entanglement"],\n'
                '      "source_titles": ["Quantum Computing Principles"]\n'
                '    }\n'
                '  ],\n'
                '  "entities": ["Qubits", "Quantum Gates"],\n'
                '  "source_attributions": []\n'
                '}'
            ),
            provider="openai",
            model="gpt-4o",
            usage=TokenUsage(
                input_tokens=200,
                output_tokens=100,
                total_tokens=300,
                cost_usd=0.001,
                estimated_tokens=False,
                pricing_known=True,
            ),
        )
    )

    # Generate artifact directly using the service helper
    out = await generate_artifact_direct(
        db=db_session,
        artifact_id=art_id,
        user_id=user.id,
        gateway=mock_gateway,
    )

    assert out.status == "ready"
    assert out.content is not None
    assert "executive_overview" in out.content
    assert "Quantum Computing" in out.content["title"]
    assert len(out.content["key_takeaways"]) > 0


@pytest.mark.asyncio
async def test_direct_study_guide_generation(
    client: AsyncClient,
    auth_headers: dict[str, str],
    user_a_notebook_with_source: tuple[str, str],
    db_session: AsyncSession,
):
    nb_id, src_id = user_a_notebook_with_source

    create_resp = await client.post(
        f"/notebooks/{nb_id}/artifacts",
        headers=auth_headers,
        json={"kind": "study_guide", "source_ids": [src_id]},
    )
    art_id = uuid.UUID(create_resp.json()["artifact_id"])

    from app.models.orm import User
    from sqlalchemy import select
    res = await db_session.execute(select(User).where(User.email == "alice@example.com"))
    user = res.scalar_one()

    from unittest.mock import AsyncMock, MagicMock
    from app.llm.gateway import LLMResponse, TokenUsage
    import json

    mock_sg_json = {
        "title": "Study Guide: Quantum Mechanics & Computation",
        "overview": "Key principles of quantum computation.",
        "glossary": [
            {
                "term": "Qubit",
                "definition": "The basic unit of quantum information.",
                "source_titles": ["Quantum Computing Principles"],
            }
        ],
        "core_concepts": [
            {
                "concept": "Superposition",
                "explanation": "Ability of a quantum system to be in multiple states simultaneously.",
                "key_takeaways": ["Enables exponential computational speedup"],
                "source_titles": ["Quantum Computing Principles"],
            }
        ],
        "quiz_questions": [
            {
                "question": "What enables exponential computational speedup?",
                "options": ["A) Entanglement & superposition", "B) Higher clock speeds", "C) Binary switches", "D) Analog resistors"],
                "correct_answer": "A) Entanglement & superposition",
                "explanation": "Quantum states allow parallel amplitude exploration.",
                "source_titles": ["Quantum Computing Principles"],
            }
        ],
        "essay_prompts": [
            {
                "prompt": "Explain how quantum error correction mitigates environmental decoherence.",
                "guidance": "Discuss physical qubit overhead and syndrome measurement.",
                "source_titles": ["Quantum Computing Principles"],
            }
        ],
        "source_attributions": [],
    }

    mock_gateway = MagicMock()
    mock_gateway.complete = AsyncMock(
        return_value=LLMResponse(
            text=json.dumps(mock_sg_json),
            provider="openai",
            model="gpt-4o",
            usage=TokenUsage(
                input_tokens=220,
                output_tokens=150,
                total_tokens=370,
                cost_usd=0.001,
                estimated_tokens=False,
                pricing_known=True,
            ),
        )
    )

    out = await generate_artifact_direct(
        db=db_session,
        artifact_id=art_id,
        user_id=user.id,
        gateway=mock_gateway,
    )

    assert out.status == "ready"
    assert out.content is not None
    assert "Study Guide:" in out.content["title"]
    assert len(out.content["glossary"]) == 1
    assert out.content["glossary"][0]["term"] == "Qubit"
    assert len(out.content["quiz_questions"]) == 1
    assert out.content["quiz_questions"][0]["correct_answer"].startswith("A)")


@pytest.mark.asyncio
async def test_direct_timeline_generation(
    client: AsyncClient,
    auth_headers: dict[str, str],
    user_a_notebook_with_source: tuple[str, str],
    db_session: AsyncSession,
):
    nb_id, src_id = user_a_notebook_with_source

    create_resp = await client.post(
        f"/notebooks/{nb_id}/artifacts",
        headers=auth_headers,
        json={"kind": "timeline", "source_ids": [src_id]},
    )
    art_id = uuid.UUID(create_resp.json()["artifact_id"])

    from app.models.orm import User
    from sqlalchemy import select
    res = await db_session.execute(select(User).where(User.email == "alice@example.com"))
    user = res.scalar_one()

    from unittest.mock import AsyncMock, MagicMock
    from app.llm.gateway import LLMResponse, TokenUsage
    import json

    mock_tl_json = {
        "title": "Timeline of Quantum Discoveries",
        "overview": "Historical milestones in quantum computer science.",
        "eras": [
            {
                "name": "Foundational Era",
                "time_range": "1980–1994",
                "summary": "Feynman and Shor establish theoretical foundations.",
            }
        ],
        "events": [
            {
                "date": "1994",
                "title": "Shor's Algorithm Published",
                "description": "Peter Shor demonstrates polynomial-time integer factorization on a quantum machine.",
                "significance": "Proved theoretical quantum supremacy over classical cryptography.",
                "era": "Foundational Era",
                "source_titles": ["Quantum Computing Principles"],
            }
        ],
        "total_events": 1,
        "source_attributions": [],
    }

    mock_gateway = MagicMock()
    mock_gateway.complete = AsyncMock(
        return_value=LLMResponse(
            text=json.dumps(mock_tl_json),
            provider="openai",
            model="gpt-4o",
            usage=TokenUsage(
                input_tokens=200,
                output_tokens=140,
                total_tokens=340,
                cost_usd=0.001,
                estimated_tokens=False,
                pricing_known=True,
            ),
        )
    )

    out = await generate_artifact_direct(
        db=db_session,
        artifact_id=art_id,
        user_id=user.id,
        gateway=mock_gateway,
    )

    assert out.status == "ready"
    assert out.content is not None
    assert "Timeline of Quantum" in out.content["title"]
    assert len(out.content["events"]) == 1
    assert out.content["events"][0]["date"] == "1994"
    assert out.content["events"][0]["significance"] is not None
