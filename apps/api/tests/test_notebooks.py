"""
tests/test_notebooks.py
=======================
Unit and integration tests for Notebook CRUD endpoints.
Verifies HTTP contract, version incrementing, and strict tenant isolation.
"""
from __future__ import annotations

import uuid
import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
class TestNotebooksCRUD:
    async def test_list_notebooks_empty(self, client: AsyncClient, auth_headers: dict[str, str]):
        response = await client.get("/notebooks", headers=auth_headers)
        assert response.status_code == 200
        assert response.json() == []

    async def test_create_notebook_success(self, client: AsyncClient, auth_headers: dict[str, str]):
        response = await client.post(
            "/notebooks",
            headers=auth_headers,
            json={"title": "Q4 Financial Analysis"},
        )
        assert response.status_code == 201
        data = response.json()
        assert "id" in data
        assert data["title"] == "Q4 Financial Analysis"
        assert data["notebook_version"] == 1
        assert "created_at" in data
        assert "updated_at" in data

    async def test_create_notebook_requires_auth(self, client: AsyncClient):
        response = await client.post("/notebooks", json={"title": "Unauthenticated Notebook"})
        assert response.status_code == 401

    async def test_get_notebook_by_id(self, client: AsyncClient, auth_headers: dict[str, str]):
        create_resp = await client.post(
            "/notebooks",
            headers=auth_headers,
            json={"title": "Deep Learning Architecture"},
        )
        notebook_id = create_resp.json()["id"]

        get_resp = await client.get(f"/notebooks/{notebook_id}", headers=auth_headers)
        assert get_resp.status_code == 200
        data = get_resp.json()
        assert data["id"] == notebook_id
        assert data["title"] == "Deep Learning Architecture"

    async def test_get_notebook_not_found(self, client: AsyncClient, auth_headers: dict[str, str]):
        random_id = str(uuid.uuid4())
        response = await client.get(f"/notebooks/{random_id}", headers=auth_headers)
        assert response.status_code == 404

    async def test_patch_notebook_rename(self, client: AsyncClient, auth_headers: dict[str, str]):
        create_resp = await client.post(
            "/notebooks",
            headers=auth_headers,
            json={"title": "Initial Title"},
        )
        notebook_id = create_resp.json()["id"]
        assert create_resp.json()["notebook_version"] == 1

        patch_resp = await client.patch(
            f"/notebooks/{notebook_id}",
            headers=auth_headers,
            json={"title": "Renamed Title"},
        )
        assert patch_resp.status_code == 200
        data = patch_resp.json()
        assert data["id"] == notebook_id
        assert data["title"] == "Renamed Title"
        assert data["notebook_version"] == 2

    async def test_delete_notebook(self, client: AsyncClient, auth_headers: dict[str, str]):
        create_resp = await client.post(
            "/notebooks",
            headers=auth_headers,
            json={"title": "Temporary Notebook"},
        )
        notebook_id = create_resp.json()["id"]

        delete_resp = await client.delete(f"/notebooks/{notebook_id}", headers=auth_headers)
        assert delete_resp.status_code == 200
        assert delete_resp.json() == {"success": True}

        # Verify it no longer exists
        get_resp = await client.get(f"/notebooks/{notebook_id}", headers=auth_headers)
        assert get_resp.status_code == 404


@pytest.mark.asyncio
class TestNotebookTenantIsolation:
    async def test_user_cannot_list_other_users_notebooks(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
    ):
        # User A creates a notebook
        await client.post(
            "/notebooks",
            headers=auth_headers,
            json={"title": "User A Private Notes"},
        )

        # User B lists notebooks
        resp = await client.get("/notebooks", headers=user_b_headers)
        assert resp.status_code == 200
        notebooks = resp.json()
        assert len(notebooks) == 0

    async def test_user_cannot_get_other_users_notebook(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
    ):
        create_resp = await client.post(
            "/notebooks",
            headers=auth_headers,
            json={"title": "User A Secret Notebook"},
        )
        notebook_id = create_resp.json()["id"]

        resp = await client.get(f"/notebooks/{notebook_id}", headers=user_b_headers)
        assert resp.status_code == 404

    async def test_user_cannot_patch_other_users_notebook(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
    ):
        create_resp = await client.post(
            "/notebooks",
            headers=auth_headers,
            json={"title": "User A Original"},
        )
        notebook_id = create_resp.json()["id"]

        patch_resp = await client.patch(
            f"/notebooks/{notebook_id}",
            headers=user_b_headers,
            json={"title": "Hacked by User B"},
        )
        assert patch_resp.status_code == 404

    async def test_user_cannot_delete_other_users_notebook(
        self,
        client: AsyncClient,
        auth_headers: dict[str, str],
        user_b_headers: dict[str, str],
    ):
        create_resp = await client.post(
            "/notebooks",
            headers=auth_headers,
            json={"title": "User A Important Data"},
        )
        notebook_id = create_resp.json()["id"]

        del_resp = await client.delete(f"/notebooks/{notebook_id}", headers=user_b_headers)
        assert del_resp.status_code == 404

