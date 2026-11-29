"""
tests/test_sources.py
=====================
Unit and integration tests for source upload-url, confirm, and source management.
Verifies presigned S3 URL structure, status state machine, and tenant boundary.
"""
from __future__ import annotations

import uuid
import pytest
from httpx import AsyncClient


@pytest.fixture
async def user_a_notebook(client: AsyncClient, auth_headers: dict[str, str]) -> str:
    """Helper to create a notebook for User A and return its ID."""
    resp = await client.post(
        "/notebooks",
        headers=auth_headers,
        json={"title": "Sources Test Notebook"},
    )
    assert resp.status_code == 201
    return resp.json()["id"]


@pytest.mark.asyncio
class TestSourceUploadUrl:
    async def test_upload_url_generation_success(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook: str,
    ):
        payload = {
            "filename": "quarterly_report.pdf",
            "size": 524288,
            "mime_type": "application/pdf",
        }
        resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=auth_headers,
            json=payload,
        )
        assert resp.status_code == 200
        data = resp.json()
        assert "source_id" in data
        assert "put_url" in data
        assert "X-Amz-Signature" in data["put_url"]
        assert "X-Amz-Algorithm=AWS4-HMAC-SHA256" in data["put_url"]
        assert data["headers"]["Content-Type"] == "application/pdf"

        # Check source record created with status pending_upload
        source_resp = await client.get(f"/sources/{data['source_id']}", headers=auth_headers)
        assert source_resp.status_code == 200
        sdata = source_resp.json()
        assert sdata["status"] == "pending_upload"
        assert sdata["type"] == "pdf"
        assert sdata["title"] == "quarterly_report.pdf"

    async def test_upload_url_file_too_large(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook: str,
    ):
        payload = {
            "filename": "huge_file.pdf",
            "size": 250 * 1024 * 1024,  # 250 MB > 200 MB limit
            "mime_type": "application/pdf",
        }
        resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=auth_headers,
            json=payload,
        )
        assert resp.status_code in (413, 422)

    async def test_upload_url_invalid_notebook(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
    ):
        random_id = str(uuid.uuid4())
        resp = await client.post(
            f"/notebooks/{random_id}/sources/upload-url",
            headers=auth_headers,
            json={
                "filename": "test.pdf",
                "size": 1024,
                "mime_type": "application/pdf",
            },
        )
        assert resp.status_code == 404

    async def test_upload_url_tenant_isolation(
        self,
        client: AsyncClient,
        user_b_headers: dict[str, str],
        user_a_notebook: str,
    ):
        # User B cannot request upload URL for User A's notebook
        resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=user_b_headers,
            json={
                "filename": "unauthorized.pdf",
                "size": 1024,
                "mime_type": "application/pdf",
            },
        )
        assert resp.status_code == 404


@pytest.mark.asyncio
class TestSourceConfirm:
    async def test_confirm_upload_success(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook: str,
    ):
        # 1. Get upload URL
        upload_resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=auth_headers,
            json={
                "filename": "meeting_notes.docx",
                "size": 2048,
                "mime_type": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            },
        )
        assert upload_resp.status_code == 200
        source_id = upload_resp.json()["source_id"]

        # 2. Confirm upload
        confirm_resp = await client.post(
            f"/sources/{source_id}/confirm",
            headers=auth_headers,
            json={},
        )
        assert confirm_resp.status_code == 200
        assert confirm_resp.json() == {"status": "queued"}

        # 3. Verify status changed to queued
        source_resp = await client.get(f"/sources/{source_id}", headers=auth_headers)
        assert source_resp.status_code == 200
        assert source_resp.json()["status"] == "queued"
        assert source_resp.json()["type"] == "docx"

    async def test_confirm_external_url_source(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook: str,
    ):
        upload_resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=auth_headers,
            json={
                "filename": "web_article.html",
                "size": 1024,
                "mime_type": "text/html",
            },
        )
        source_id = upload_resp.json()["source_id"]

        confirm_resp = await client.post(
            f"/sources/{source_id}/confirm",
            headers=auth_headers,
            json={"url": "https://en.wikipedia.org/wiki/Artificial_intelligence"},
        )
        assert confirm_resp.status_code == 200

        source_resp = await client.get(f"/sources/{source_id}", headers=auth_headers)
        assert source_resp.json()["type"] == "url"
        assert source_resp.json()["meta"]["url"] == "https://en.wikipedia.org/wiki/Artificial_intelligence"

    async def test_confirm_ssrf_prohibited_url(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook: str,
    ):
        upload_resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=auth_headers,
            json={
                "filename": "web_article.html",
                "size": 1024,
                "mime_type": "text/html",
            },
        )
        source_id = upload_resp.json()["source_id"]

        # Confirm with private IP URL should be rejected with 400
        confirm_resp = await client.post(
            f"/sources/{source_id}/confirm",
            headers=auth_headers,
            json={"url": "http://169.254.169.254/latest/meta-data/"},
        )
        assert confirm_resp.status_code == 400
        assert "Invalid or prohibited URL" in confirm_resp.json()["detail"]

    async def test_confirm_tenant_isolation(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
        user_a_notebook: str,
    ):
        upload_resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=auth_headers,
            json={
                "filename": "secret.pdf",
                "size": 1024,
                "mime_type": "application/pdf",
            },
        )
        source_id = upload_resp.json()["source_id"]

        # User B attempts to confirm User A's source
        confirm_resp = await client.post(
            f"/sources/{source_id}/confirm",
            headers=user_b_headers,
            json={},
        )
        assert confirm_resp.status_code == 404


@pytest.mark.asyncio
class TestSourceManagement:
    async def test_list_sources(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook: str,
    ):
        # Create two sources
        for name in ["doc1.pdf", "doc2.pdf"]:
            await client.post(
                f"/notebooks/{user_a_notebook}/sources/upload-url",
                headers=auth_headers,
                json={"filename": name, "size": 1024, "mime_type": "application/pdf"},
            )

        resp = await client.get(f"/notebooks/{user_a_notebook}/sources", headers=auth_headers)
        assert resp.status_code == 200
        sources = resp.json()
        assert len(sources) == 2
        assert {s["title"] for s in sources} == {"doc1.pdf", "doc2.pdf"}

    async def test_delete_source(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook: str,
    ):
        from unittest.mock import patch

        upload_resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=auth_headers,
            json={"filename": "to_delete.pdf", "size": 1024, "mime_type": "application/pdf"},
        )
        source_id = upload_resp.json()["source_id"]

        with patch("app.services.source_service.storage_service.delete_object") as mock_del:
            del_resp = await client.delete(f"/sources/{source_id}", headers=auth_headers)
            assert del_resp.status_code == 200
            assert del_resp.json() == {"success": True}
            mock_del.assert_called_once()

        # Verify not found
        get_resp = await client.get(f"/sources/{source_id}", headers=auth_headers)
        assert get_resp.status_code == 404

    async def test_get_view_url(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook: str,
    ):
        upload_resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=auth_headers,
            json={"filename": "viewable.pdf", "size": 1024, "mime_type": "application/pdf"},
        )
        source_id = upload_resp.json()["source_id"]

        view_resp = await client.get(f"/sources/{source_id}/view-url", headers=auth_headers)
        assert view_resp.status_code == 200
        assert "get_url" in view_resp.json()
        assert "X-Amz-Signature" in view_resp.json()["get_url"]

    async def test_get_source_content(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_a_notebook: str,
    ):
        upload_resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=auth_headers,
            json={"filename": "notes.txt", "size": 1024, "mime_type": "text/plain"},
        )
        source_id = upload_resp.json()["source_id"]

        content_resp = await client.get(f"/sources/{source_id}/content", headers=auth_headers)
        assert content_resp.status_code == 200
        data = content_resp.json()
        assert data["id"] == source_id
        assert data["title"] == "notes.txt"
        assert data["type"] == "text"
        assert "content" in data
        assert "meta" in data

    async def test_reingest_source_clears_chunks_and_dispatches(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
        user_a_notebook: str,
    ):
        from unittest.mock import patch

        upload_resp = await client.post(
            f"/notebooks/{user_a_notebook}/sources/upload-url",
            headers=auth_headers,
            json={"filename": "scanned.pdf", "size": 2048, "mime_type": "application/pdf"},
        )
        source_id = upload_resp.json()["source_id"]

        # Unconfirmed source cannot be reingested
        pending_resp = await client.post(
            f"/sources/{source_id}/reingest",
            headers=auth_headers,
        )
        assert pending_resp.status_code == 400

        # Confirm upload first
        confirm_resp = await client.post(
            f"/sources/{source_id}/confirm",
            headers=auth_headers,
            json={},
        )
        assert confirm_resp.status_code == 200

        # Tenant isolation check
        unauth_resp = await client.post(
            f"/sources/{source_id}/reingest",
            headers=user_b_headers,
        )
        assert unauth_resp.status_code == 404

        with patch("app.services.source_service._dispatch_ingestion_task") as mock_dispatch:
            reingest_resp = await client.post(
                f"/sources/{source_id}/reingest",
                headers=auth_headers,
            )
            assert reingest_resp.status_code == 200
            assert reingest_resp.json() == {"status": "queued"}
            mock_dispatch.assert_called_once_with(uuid.UUID(source_id))

        source_resp = await client.get(f"/sources/{source_id}", headers=auth_headers)
        assert source_resp.status_code == 200
        assert source_resp.json()["status"] == "queued"
        assert source_resp.json()["processed_units"] == 0
