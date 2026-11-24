"""
apps/api/app/routers/artifacts.py
=================================
Studio Artifact endpoints:
- POST /notebooks/{id}/artifacts : Trigger Studio generation or Audio Overview
- GET  /notebooks/{id}/artifacts : List artifacts for a notebook
- GET  /artifacts/{id}           : Poll artifact status, structured content, or audio URL
- DELETE /artifacts/{id}         : Delete an artifact
"""
from __future__ import annotations

import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
import structlog

from app.core.deps import get_current_user
from app.db.session import get_db
from app.models.orm import User
from app.models.schemas import (
    ArtifactCreateRequest,
    ArtifactCreateResponse,
    ArtifactOut,
    DeleteResponse,
)
from app.services.artifact_service import (
    create_notebook_artifact,
    delete_artifact,
    get_artifact,
    list_notebook_artifacts,
)

log = structlog.get_logger(__name__)

# Router for /notebooks/{id}/artifacts
notebook_artifacts_router = APIRouter()

# Router for /artifacts/{id}
artifacts_router = APIRouter()


# ── Notebook-Scoped Artifact Routes ──────────────────────────────────────────

@notebook_artifacts_router.post(
    "/{id}/artifacts",
    response_model=ArtifactCreateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Trigger Studio artifact generation (Summary, FAQ, Study Guide, Timeline, Audio)",
)
async def trigger_artifact_generation(
    id: uuid.UUID,
    body: ArtifactCreateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ArtifactCreateResponse:
    """
    Initiate Reduce-phase Studio generation across selected sources.
    Dispatches generation task to Celery worker on studio_tts queue.
    """
    return await create_notebook_artifact(
        db=db,
        notebook_id=id,
        user_id=current_user.id,
        kind=body.kind,
        source_ids=body.source_ids or None,
    )


@notebook_artifacts_router.get(
    "/{id}/artifacts",
    response_model=list[ArtifactOut],
    summary="List all Studio artifacts generated for a notebook",
)
async def list_artifacts(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ArtifactOut]:
    """Retrieve all artifacts associated with the specified notebook."""
    artifacts = await list_notebook_artifacts(
        db=db,
        notebook_id=id,
        user_id=current_user.id,
    )
    return [ArtifactOut.model_validate(art) for art in artifacts]


# ── Top-Level Artifact Routes ────────────────────────────────────────────────

@artifacts_router.get(
    "/{id}",
    response_model=ArtifactOut,
    summary="Poll status and structured content of a Studio artifact",
)
async def poll_artifact(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ArtifactOut:
    """
    Poll an artifact for completion status ('queued', 'running', 'ready', 'failed'),
    structured JSON output, or signed audio playback URL.
    """
    artifact = await get_artifact(db=db, artifact_id=id, user_id=current_user.id)
    if not artifact:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artifact not found",
        )
    return ArtifactOut.model_validate(artifact)


@artifacts_router.delete(
    "/{id}",
    response_model=DeleteResponse,
    summary="Delete a Studio artifact",
)
async def remove_artifact(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> DeleteResponse:
    """Delete an artifact owned by the authenticated user."""
    success = await delete_artifact(db=db, artifact_id=id, user_id=current_user.id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artifact not found",
        )
    return DeleteResponse(success=True)
