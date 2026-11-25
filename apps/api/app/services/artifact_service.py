"""
apps/api/app/services/artifact_service.py
=========================================
Service layer for Studio Artifact operations.
Handles tenant isolation, source readiness validation, artifact lifecycle,
and Celery background dispatch to the studio_tts queue.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Any
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
import structlog

from app.core.config import settings
from app.models.orm import Artifact, Notebook, Source
from app.models.schemas import ArtifactCreateResponse, ArtifactOut

log = structlog.get_logger(__name__)


async def create_notebook_artifact(
    db: AsyncSession,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
    kind: str,
    source_ids: list[uuid.UUID] | None = None,
) -> ArtifactCreateResponse:
    """
    Validate tenant ownership, resolve sources, create queued artifact, and dispatch Celery task.
    """
    # 1. Verify notebook exists and belongs to user
    nb_stmt = select(Notebook).where(Notebook.id == notebook_id, Notebook.user_id == user_id)
    nb_res = await db.execute(nb_stmt)
    notebook = nb_res.scalar_one_or_none()
    if not notebook:
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )

    # 2. Resolve sources
    if source_ids:
        src_stmt = select(Source).where(
            Source.id.in_(source_ids),
            Source.notebook_id == notebook_id,
        )
        src_res = await db.execute(src_stmt)
        sources = list(src_res.scalars().all())

        if len(sources) != len(source_ids):
            from fastapi import HTTPException, status
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="One or more specified source_ids do not exist or belong to another notebook",
            )
    else:
        # Default to all ready sources in notebook
        src_stmt = select(Source).where(
            Source.notebook_id == notebook_id,
            Source.status == "ready",
        )
        src_res = await db.execute(src_stmt)
        sources = list(src_res.scalars().all())

    if not sources:
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No eligible sources available to generate this artifact",
        )

    selected_source_ids = [str(s.id) for s in sources]

    # 3. Create Artifact record in DB
    artifact = Artifact(
        notebook_id=notebook_id,
        kind=kind,
        source_ids=selected_source_ids,
        status="queued",
    )
    db.add(artifact)
    await db.commit()
    await db.refresh(artifact)

    # 4. Dispatch Celery task
    try:
        from celery import Celery

        broker_url = (
            getattr(settings, "CELERY_BROKER_URL", None)
            or settings.REDIS_URL.replace("/0", "/1")
        )
        celery_client = Celery("notebook_clone", broker=broker_url)
        celery_client.send_task(
            "worker.tasks.studio_tasks.generate_studio_artifact",
            args=[str(artifact.id), str(notebook_id), kind, selected_source_ids],
            queue="studio_tts",
        )
        log.info(
            "studio_artifact_task_dispatched",
            artifact_id=str(artifact.id),
            kind=kind,
            source_count=len(selected_source_ids),
        )
    except Exception as exc:
        log.warning(
            "celery_dispatch_skipped",
            artifact_id=str(artifact.id),
            reason=str(exc),
        )

    return ArtifactCreateResponse(artifact_id=artifact.id, status=artifact.status)


async def get_artifact(
    db: AsyncSession,
    artifact_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Artifact | None:
    """Fetch artifact by ID, ensuring strict tenant isolation via notebook ownership."""
    stmt = (
        select(Artifact)
        .join(Notebook, Artifact.notebook_id == Notebook.id)
        .where(
            Artifact.id == artifact_id,
            Notebook.user_id == user_id,
        )
    )
    res = await db.execute(stmt)
    return res.scalar_one_or_none()


async def list_notebook_artifacts(
    db: AsyncSession,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Sequence[Artifact]:
    """List all artifacts for a notebook owned by user."""
    # First verify notebook ownership
    nb_stmt = select(Notebook).where(Notebook.id == notebook_id, Notebook.user_id == user_id)
    nb_res = await db.execute(nb_stmt)
    notebook = nb_res.scalar_one_or_none()
    if not notebook:
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )

    stmt = (
        select(Artifact)
        .where(Artifact.notebook_id == notebook_id)
        .order_by(Artifact.created_at.desc())
    )
    res = await db.execute(stmt)
    return res.scalars().all()


async def delete_artifact(
    db: AsyncSession,
    artifact_id: uuid.UUID,
    user_id: uuid.UUID,
) -> bool:
    """Delete an artifact if owned by user."""
    artifact = await get_artifact(db, artifact_id, user_id)
    if not artifact:
        return False
    await db.delete(artifact)
    await db.commit()
    return True


async def generate_artifact_direct(
    db: AsyncSession,
    artifact_id: uuid.UUID,
    user_id: uuid.UUID,
    gateway: Any | None = None,
) -> ArtifactOut:
    """
    Direct synchronous generation helper (useful for unit tests and local evaluation).
    """
    artifact = await get_artifact(db, artifact_id, user_id)
    if not artifact:
        from fastapi import HTTPException, status
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artifact not found",
        )

    # Fetch sources
    source_uuids = [uuid.UUID(s) for s in artifact.source_ids]
    src_stmt = select(Source).where(
        Source.id.in_(source_uuids),
        Source.notebook_id == artifact.notebook_id,
    )
    res = await db.execute(src_stmt)
    sources = list(res.scalars().all())

    if artifact.kind == "summary":
        from app.studio.reducers import ExecutiveSummaryReducer
        reducer = ExecutiveSummaryReducer(gateway=gateway)
        res_data = await reducer.reduce(sources)
        artifact.content = res_data.model_dump()
        artifact.status = "ready"
        artifact.error = None
    elif artifact.kind == "faq":
        from app.studio.reducers import FAQReducer
        faq_reducer = FAQReducer(gateway=gateway)
        faq_data = await faq_reducer.reduce(sources)
        artifact.content = faq_data.model_dump()
        artifact.status = "ready"
        artifact.error = None
    elif artifact.kind == "study_guide":
        from app.studio.reducers import StudyGuideReducer
        guide_reducer = StudyGuideReducer(gateway=gateway)
        guide_data = await guide_reducer.reduce(sources)
        artifact.content = guide_data.model_dump()
        artifact.status = "ready"
        artifact.error = None
    elif artifact.kind == "timeline":
        from app.studio.reducers import TimelineReducer
        time_reducer = TimelineReducer(gateway=gateway)
        time_data = await time_reducer.reduce(sources)
        artifact.content = time_data.model_dump()
        artifact.status = "ready"
        artifact.error = None
    else:
        artifact.status = "failed"
        artifact.error = f"Unsupported artifact kind '{artifact.kind}'"

    await db.commit()
    await db.refresh(artifact)
    return ArtifactOut.model_validate(artifact)
