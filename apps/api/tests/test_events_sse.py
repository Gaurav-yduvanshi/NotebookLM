"""
tests/test_events_sse.py
========================
Tests for GET /sources/{id}/events Server-Sent Events (SSE) bridge.
Verifies SSE stream structure, Last-Event-ID resume, and tenant isolation.
"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient


@pytest.fixture
async def user_a_source(client: AsyncClient, auth_headers: dict[str, str]) -> str:
    """Helper to create a notebook and source for User A."""
    nb_resp = await client.post(
        "/notebooks",
        headers=auth_headers,
        json={"title": "SSE Test Notebook"},
    )
    nb_id = nb_resp.json()["id"]

    src_resp = await client.post(
        f"/notebooks/{nb_id}/sources/upload-url",
        headers=auth_headers,
        json={"filename": "sse_document.pdf", "size": 1024, "mime_type": "application/pdf"},
    )
    return src_resp.json()["source_id"]


@pytest.mark.asyncio
class TestSourceEventsSSE:
    async def test_sse_requires_auth(self, client: AsyncClient, user_a_source: str) -> None:
        """SSE endpoint must reject unauthenticated requests with 401."""
        resp = await client.get(f"/sources/{user_a_source}/events")
        assert resp.status_code == 401

    async def test_sse_query_param_auth(
        self, client: AsyncClient, auth_headers: dict[str, str], user_a_source: str
    ) -> None:
        """SSE endpoint must authenticate when JWT token is supplied in ?token= query parameter."""
        token = auth_headers["Authorization"].split(" ")[1]
        mock_redis = AsyncMock()
        mock_redis.xread.return_value = [
            (
                f"source:events:{user_a_source}",
                [
                    (
                        "1717148000-0",
                        {
                            "event": "source.ready",
                            "data": json.dumps({"source_id": user_a_source, "status": "ready"}),
                        },
                    )
                ],
            )
        ]

        with patch("redis.asyncio.from_url", return_value=mock_redis):
            # No Authorization header provided, only ?token=...
            resp = await client.get(f"/sources/{user_a_source}/events?token={token}")
            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]

    async def test_sse_tenant_isolation(
        self,
        client: AsyncClient,
        user_b_headers: dict[str, str],
        user_a_source: str,
    ) -> None:
        """User B must not be able to subscribe to User A's source events (404)."""
        resp = await client.get(
            f"/sources/{user_a_source}/events",
            headers=user_b_headers,
        )
        assert resp.status_code == 404

    async def test_sse_stream_from_redis(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_source: str,
    ) -> None:
        """Verify SSE stream emits formatted events and closes on terminal event."""
        mock_redis = AsyncMock()

        # Simulated Redis Stream response:
        # 1st read: progress event
        # 2nd read: terminal ready event
        fake_events_1 = [
            (
                f"source:events:{user_a_source}",
                [
                    (
                        "1717148000-0",
                        {
                            "event": "source.progress",
                            "data": json.dumps(
                                {
                                    "source_id": user_a_source,
                                    "status": "parsing",
                                    "processed_units": 10,
                                    "total_units": 50,
                                    "percent": 20.0,
                                }
                            ),
                        },
                    )
                ],
            )
        ]
        fake_events_2 = [
            (
                f"source:events:{user_a_source}",
                [
                    (
                        "1717148025-0",
                        {
                            "event": "source.ready",
                            "data": json.dumps(
                                {
                                    "source_id": user_a_source,
                                    "status": "ready",
                                    "total_chunks": 42,
                                }
                            ),
                        },
                    )
                ],
            )
        ]

        mock_redis.xread.side_effect = [fake_events_1, fake_events_2]

        with patch("redis.asyncio.from_url", return_value=mock_redis):
            resp = await client.get(
                f"/sources/{user_a_source}/events",
                headers=auth_headers,
            )

            assert resp.status_code == 200
            assert "text/event-stream" in resp.headers["content-type"]
            body = resp.text

            # Check that both SSE events are formatted correctly
            assert "event: source.progress" in body
            assert "id: 1717148000-0" in body
            assert '"percent": 20.0' in body

            assert "event: source.ready" in body
            assert "id: 1717148025-0" in body
            assert '"total_chunks": 42' in body

    async def test_sse_last_event_id_resume(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_source: str,
    ) -> None:
        """Verify that Last-Event-ID header is forwarded to Redis xread."""
        mock_redis = AsyncMock()
        mock_redis.xread.return_value = [
            (
                f"source:events:{user_a_source}",
                [
                    (
                        "1717148050-0",
                        {
                            "event": "source.ready",
                            "data": json.dumps({"source_id": user_a_source, "status": "ready"}),
                        },
                    )
                ],
            )
        ]

        with patch("redis.asyncio.from_url", return_value=mock_redis):
            resp = await client.get(
                f"/sources/{user_a_source}/events",
                headers={**auth_headers, "Last-Event-ID": "1717148025-0"},
            )

            assert resp.status_code == 200
            # Ensure xread called with the provided Last-Event-ID
            call_args = mock_redis.xread.call_args[0][0]
            assert call_args[f"source:events:{user_a_source}"] == "1717148025-0"
