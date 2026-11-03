"""
apps/api/app/routers/sources.py
===============================
Source endpoints: confirmation, status retrieval, deletion, and presigned view URLs.
"""
from __future__ import annotations

import uuid
import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.orm import User
from app.models.schemas import (
    ConfirmUploadRequest,
    ConfirmUploadResponse,
    DeleteResponse,
    SourceOut,
    SourceViewUrlResponse,
)
from app.services.source_service import (
    confirm_source_upload,
    delete_user_source,
    get_source_view_url,
    get_user_source,
)

log = structlog.get_logger(__name__)
router = APIRouter()


@router.post(
    "/{id}/confirm",
    response_model=ConfirmUploadResponse,
    summary="Confirm S3 upload and dispatch worker ingestion pipeline",
)
async def confirm_upload(
    id: uuid.UUID,
    body: ConfirmUploadRequest = ConfirmUploadRequest(),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ConfirmUploadResponse:
    return await confirm_source_upload(
        db=db,
        source_id=id,
        user_id=current_user.id,
        url=body.url,
    )


@router.get(
    "/{id}",
    response_model=SourceOut,
    summary="Get source details and processing progress",
)
async def get_source(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SourceOut:
    source = await get_user_source(db=db, source_id=id, user_id=current_user.id)
    return SourceOut.model_validate(source)


@router.delete(
    "/{id}",
    response_model=DeleteResponse,
    summary="Delete a source, its S3 file, and all associated chunks",
)
async def delete_source(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DeleteResponse:
    await delete_user_source(db=db, source_id=id, user_id=current_user.id)
    return DeleteResponse(success=True)


@router.get(
    "/{id}/view-url",
    response_model=SourceViewUrlResponse,
    summary="Generate a short-lived presigned GET URL for viewing or streaming the raw source",
)
async def get_view_url(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SourceViewUrlResponse:
    return await get_source_view_url(db=db, source_id=id, user_id=current_user.id)

