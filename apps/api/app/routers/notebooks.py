"""
apps/api/app/routers/notebooks.py
=================================
Notebook CRUD endpoints and notebook-scoped source upload operations.
"""
from __future__ import annotations

import uuid
from typing import Annotated

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.rate_limit import rate_limit_user
from app.db.session import get_db
from app.models.orm import User
from app.models.schemas import (
    DeleteResponse,
    NotebookCreate,
    NotebookOut,
    NotebookUpdate,
    SourceOut,
    UploadUrlRequest,
    UploadUrlResponse,
    UsageOut,
)
from app.services.notebook_service import (
    create_user_notebook,
    delete_user_notebook,
    get_user_notebook,
    list_user_notebooks,
    update_user_notebook,
)
from app.services.source_service import create_upload_url, list_notebook_sources
from app.services.usage_service import get_notebook_usage

log = structlog.get_logger(__name__)
router = APIRouter()


@router.get(
    "",
    response_model=list[NotebookOut],
    summary="List all notebooks owned by the authenticated user",
)
async def list_notebooks(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[NotebookOut]:
    notebooks = await list_user_notebooks(db=db, user_id=current_user.id)
    return [NotebookOut.model_validate(nb) for nb in notebooks]


@router.post(
    "",
    response_model=NotebookOut,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new notebook",
)
async def create_notebook(
    body: NotebookCreate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NotebookOut:
    notebook = await create_user_notebook(
        db=db,
        user_id=current_user.id,
        title=body.title,
    )
    return NotebookOut.model_validate(notebook)


@router.get(
    "/{id}",
    response_model=NotebookOut,
    summary="Get notebook details by ID",
)
async def get_notebook(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NotebookOut:
    notebook = await get_user_notebook(db=db, notebook_id=id, user_id=current_user.id)
    if not notebook:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )
    return NotebookOut.model_validate(notebook)


@router.patch(
    "/{id}",
    response_model=NotebookOut,
    summary="Rename a notebook",
)
async def update_notebook(
    id: uuid.UUID,
    body: NotebookUpdate,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> NotebookOut:
    notebook = await update_user_notebook(
        db=db,
        notebook_id=id,
        user_id=current_user.id,
        title=body.title,
    )
    if not notebook:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )
    return NotebookOut.model_validate(notebook)


@router.delete(
    "/{id}",
    response_model=DeleteResponse,
    summary="Delete a notebook and cascade all sources/conversations",
)
async def delete_notebook(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DeleteResponse:
    success = await delete_user_notebook(db=db, notebook_id=id, user_id=current_user.id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )
    return DeleteResponse(success=True)


@router.post(
    "/{id}/sources/upload-url",
    response_model=UploadUrlResponse,
    summary="Generate presigned S3 PUT URL for direct document upload",
)
async def get_source_upload_url(
    id: uuid.UUID,
    body: UploadUrlRequest,
    current_user: User = Depends(get_current_user),
    _: None = Depends(rate_limit_user("upload")),
    db: AsyncSession = Depends(get_db),
) -> UploadUrlResponse:
    return await create_upload_url(
        db=db,
        notebook_id=id,
        user_id=current_user.id,
        filename=body.filename,
        size=body.size,
        mime_type=body.mime_type,
    )


@router.get(
    "/{id}/sources",
    response_model=list[SourceOut],
    summary="List all sources within a notebook",
)
async def list_sources(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[SourceOut]:
    sources = await list_notebook_sources(
        db=db,
        notebook_id=id,
        user_id=current_user.id,
    )
    return [SourceOut.model_validate(s) for s in sources]


@router.get(
    "/{id}/usage",
    response_model=UsageOut,
    summary="Aggregate token consumption, USD cost, cache hits, and TTFT for a notebook",
)
async def get_usage(
    id: uuid.UUID,
    current_user: Annotated[User, Depends(get_current_user)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> UsageOut:
    return await get_notebook_usage(
        db=db,
        notebook_id=id,
        user_id=current_user.id,
    )

