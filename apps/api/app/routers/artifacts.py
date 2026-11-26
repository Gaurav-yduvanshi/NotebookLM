"""
apps/api/app/routers/artifacts.py
=================================
Studio Artifact endpoints:
- POST /notebooks/{id}/artifacts : Trigger Studio generation or Audio Overview
- GET  /notebooks/{id}/artifacts : List artifacts for a notebook
- GET  /artifacts/tts-models     : Discover available TTS models & compute mode
- GET  /artifacts/{id}           : Poll artifact status, structured content, or audio URL
- DELETE /artifacts/{id}         : Delete an artifact
"""
from __future__ import annotations

import uuid

import structlog
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user
from app.core.rate_limit import rate_limit_user
from app.db.session import get_db
from app.models.orm import User
from app.models.schemas import (
    ArtifactCreateRequest,
    ArtifactCreateResponse,
    ArtifactOut,
    DeleteResponse,
    TTSModelOption,
)
from app.services.artifact_service import (
    create_notebook_artifact,
    delete_artifact,
    get_artifact,
    list_notebook_artifacts,
    serialize_artifact,
)
from app.studio.tts import list_available_tts_models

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
    _: None = Depends(rate_limit_user("artifact")),
    db: AsyncSession = Depends(get_db),
) -> ArtifactCreateResponse:
    """
    Initiate Reduce-phase Studio generation across selected sources.
    Dispatches generation task to Celery worker (`studio_tts` or `studio_tts_gpu`).
    """
    return await create_notebook_artifact(
        db=db,
        notebook_id=id,
        user_id=current_user.id,
        kind=body.kind,
        source_ids=body.source_ids or None,
        options=body.options,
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
    return [serialize_artifact(art) for art in artifacts]


# ── Top-Level Artifact Routes ────────────────────────────────────────────────

@artifacts_router.get(
    "/tts-models",
    response_model=list[TTSModelOption],
    summary="List available TTS models and compute modes for Audio Overview generation",
)
async def get_tts_models(
    current_user: User = Depends(get_current_user),
) -> list[TTSModelOption]:
    """Return selectable TTS providers, availability flags, and active runtime info."""
    return list_available_tts_models(settings)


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
    return serialize_artifact(artifact)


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
