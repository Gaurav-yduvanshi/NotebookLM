"""
apps/api/app/services/notebook_service.py
=========================================
Notebook business logic and tenant-isolated database operations.
"""
from __future__ import annotations

import uuid
from typing import Sequence

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import Conversation, Message, Notebook
from app.services.storage_service import storage_service

log = structlog.get_logger(__name__)


async def list_user_notebooks(
    db: AsyncSession,
    user_id: uuid.UUID,
) -> Sequence[Notebook]:
    """
    Retrieve all notebooks belonging to the authenticated user.
    Results are ordered by updated_at descending.
    """
    stmt = (
        select(Notebook)
        .where(Notebook.user_id == user_id)
        .order_by(Notebook.updated_at.desc())
    )
    result = await db.execute(stmt)
    return result.scalars().all()


async def get_user_notebook(
    db: AsyncSession,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Notebook | None:
    """
    Retrieve a single notebook belonging to the user.
    Enforces strict tenant boundary.
    """
    stmt = (
        select(Notebook)
        .where(Notebook.id == notebook_id, Notebook.user_id == user_id)
    )
    result = await db.execute(stmt)
    return result.scalar_one_or_none()


async def create_user_notebook(
    db: AsyncSession,
    user_id: uuid.UUID,
    title: str,
) -> Notebook:
    """Create a new notebook owned by the authenticated user."""
    notebook = Notebook(
        user_id=user_id,
        title=title.strip(),
        notebook_version=1,
    )
    db.add(notebook)
    await db.flush()
    await db.refresh(notebook)
    log.info("notebook_created", notebook_id=str(notebook.id), user_id=str(user_id), title=notebook.title)
    return notebook


async def update_user_notebook(
    db: AsyncSession,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
    title: str,
) -> Notebook | None:
    """
    Update a notebook's title and increment notebook_version.
    Returns None if the notebook doesn't exist or is not owned by user.
    """
    notebook = await get_user_notebook(db, notebook_id=notebook_id, user_id=user_id)
    if not notebook:
        return None

    notebook.title = title.strip()
    notebook.notebook_version += 1
    await db.flush()
    await db.refresh(notebook)
    log.info(
        "notebook_updated",
        notebook_id=str(notebook.id),
        user_id=str(user_id),
        version=notebook.notebook_version,
    )
    return notebook


async def delete_user_notebook(
    db: AsyncSession,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
) -> bool:
    """
    Delete a user's notebook and cascade all dependent entities.
    Returns True if deleted, False if not found.
    """
    notebook = await get_user_notebook(db, notebook_id=notebook_id, user_id=user_id)
    if not notebook:
        return False

    # Best-effort cleanup of stored chat attachment objects before cascade delete
    att_stmt = (
        select(Message.attachments)
        .join(Conversation, Message.conversation_id == Conversation.id)
        .where(Conversation.notebook_id == notebook_id)
    )
    att_res = await db.execute(att_stmt)
    for att_list in att_res.scalars().all():
        if not isinstance(att_list, list):
            continue
        for att in att_list:
            key = att.get("storage_key") if isinstance(att, dict) else None
            if isinstance(key, str) and key:
                storage_service.delete_object(key)

    await db.delete(notebook)
    await db.flush()
    log.info("notebook_deleted", notebook_id=str(notebook_id), user_id=str(user_id))
    return True

