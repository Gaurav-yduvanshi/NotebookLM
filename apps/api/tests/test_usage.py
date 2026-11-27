"""
tests/test_usage.py
===================
Day 24 tests for tenant-isolated GET /notebooks/{id}/usage aggregation endpoint.
"""
from __future__ import annotations

import uuid

import pytest
from app.models.orm import Conversation, Message, Notebook, User
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession


@pytest.mark.asyncio
async def test_notebook_usage_empty_and_aggregated_across_conversations(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
) -> None:
    alice = (
        await db_session.execute(select(User).where(User.email == "alice@example.com"))
    ).scalar_one()

    nb = Notebook(user_id=alice.id, title="Usage Ledger NB", notebook_version=1)
    db_session.add(nb)
    await db_session.flush()

    # Empty notebook returns zeroed usage
    empty_resp = await client.get(f"/notebooks/{nb.id}/usage", headers=auth_headers)
    assert empty_resp.status_code == 200
    assert empty_resp.json() == {
        "notebook_id": str(nb.id),
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "cost_usd": 0.0,
        "assistant_messages": 0,
        "cache_hits": 0,
        "avg_ttft_ms": None,
    }

    conv1 = Conversation(notebook_id=nb.id, title="Conv 1")
    conv2 = Conversation(notebook_id=nb.id, title="Conv 2")
    db_session.add_all([conv1, conv2])
    await db_session.flush()

    # User messages must be ignored; assistant messages aggregated across conversations
    db_session.add_all(
        [
            Message(
                conversation_id=conv1.id,
                role="user",
                content="Question 1",
                citations=[],
                selected_source_ids=[],
                usage={"prompt_tokens": 999, "cost_usd": 99.0},
            ),
            Message(
                conversation_id=conv1.id,
                role="assistant",
                content="Answer 1",
                citations=[],
                selected_source_ids=[],
                usage={
                    "prompt_tokens": 1200,
                    "completion_tokens": 180,
                    "cost_usd": 0.00125,
                    "latency_ms": {"retrieval": 45, "rerank": 80, "ttft": 320, "total": 900},
                },
            ),
            Message(
                conversation_id=conv2.id,
                role="assistant",
                content="Cached answer 2",
                citations=[],
                selected_source_ids=[],
                usage={
                    "prompt_tokens": 800,
                    "completion_tokens": 120,
                    "cost_usd": 0.0,
                    "cache_hit": True,
                    "latency_ms": {"cache": 3, "ttft": 8, "total": 12},
                },
            ),
            Message(
                conversation_id=conv2.id,
                role="assistant",
                content="Partial usage row",
                citations=[],
                selected_source_ids=[],
                usage={"prompt_tokens": "bad", "latency_ms": {"ttft": "nan_str"}},
            ),
        ]
    )
    await db_session.commit()

    resp = await client.get(f"/notebooks/{nb.id}/usage", headers=auth_headers)
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["notebook_id"] == str(nb.id)
    assert payload["prompt_tokens"] == 2000
    assert payload["completion_tokens"] == 300
    assert payload["total_tokens"] == 2300
    assert payload["cost_usd"] == pytest.approx(0.00125)
    assert payload["assistant_messages"] == 3
    assert payload["cache_hits"] == 1
    assert payload["avg_ttft_ms"] == pytest.approx(164.0)


@pytest.mark.asyncio
async def test_notebook_usage_auth_missing_and_cross_tenant_blocked(
    client: AsyncClient,
    db_session: AsyncSession,
    auth_headers: dict[str, str],
    user_b_headers: dict[str, str],
) -> None:
    nb_resp = await client.post("/notebooks", headers=auth_headers, json={"title": "Private NB"})
    assert nb_resp.status_code == 201
    nb_id = nb_resp.json()["id"]

    assert (await client.get(f"/notebooks/{nb_id}/usage")).status_code == 401
    assert (
        await client.get(f"/notebooks/{nb_id}/usage", headers=user_b_headers)
    ).status_code == 404
    assert (
        await client.get(f"/notebooks/{uuid.uuid4()}/usage", headers=auth_headers)
    ).status_code == 404
    assert (
        await client.get("/notebooks/not-a-uuid/usage", headers=auth_headers)
    ).status_code == 422
