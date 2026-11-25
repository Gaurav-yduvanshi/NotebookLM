"""
worker/tasks/studio_tasks.py
=============================
Studio artifact generation tasks on the `studio_tts` queue (worker-io image).
Handles:
- Map-reduce artifact generation (Summary, FAQ, Study Guide, Timeline)
- Two-host concurrent podcast TTS pipeline
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Coroutine
import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
import structlog

from app.db.session import AsyncSessionLocal
from app.models.orm import Artifact, ParentChunk, Source
from worker.celery_app import app
from app.studio.reducers import (
    ExecutiveSummaryReducer,
    FAQReducer,
    StudyGuideReducer,
    TimelineReducer,
)

log = structlog.get_logger(__name__)


def run_async(coro: Coroutine[Any, Any, Any]) -> Any:
    """Run an async coroutine inside Celery synchronous worker or test runner."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coro).result()


async def _generate_artifact_with_session(
    session: AsyncSession,
    artifact_id: str,
    notebook_id: str,
    kind: str,
    source_ids: list[str],
    gateway: Any | None = None,
) -> dict[str, Any] | None:
    art_uuid = uuid.UUID(artifact_id)
    nb_uuid = uuid.UUID(notebook_id)
    source_uuids = [uuid.UUID(s) for s in source_ids]

    # 1. Fetch artifact
    stmt = select(Artifact).where(Artifact.id == art_uuid, Artifact.notebook_id == nb_uuid)
    res = await session.execute(stmt)
    artifact = res.scalar_one_or_none()
    if not artifact:
        log.warning("generate_studio_artifact.not_found", artifact_id=artifact_id)
        return None

    # 2. Transition to running
    artifact.status = "running"
    await session.commit()
    await session.refresh(artifact)

    try:
        # 3. Retrieve sources
        source_stmt = select(Source).where(
            Source.id.in_(source_uuids),
            Source.notebook_id == nb_uuid,
        )
        src_res = await session.execute(source_stmt)
        sources = list(src_res.scalars().all())

        if not sources:
            artifact.status = "failed"
            artifact.error = "No valid sources found for artifact generation"
            await session.commit()
            return None

        # 4. Check for missing map_summary and generate on-the-fly if needed
        for s in sources:
            if not s.map_summary:
                chunks_stmt = select(ParentChunk).where(
                    ParentChunk.source_id == s.id
                ).order_by(ParentChunk.ordinal.asc())
                chunk_res = await session.execute(chunks_stmt)
                p_chunks = list(chunk_res.scalars().all())
                from worker.ingestion.summarizer import SourceSummarizer
                summarizer = SourceSummarizer()
                s.map_summary = await summarizer.generate_map_summary(
                    source_title=s.title,
                    parent_chunks=p_chunks,
                    total_chunks=len(p_chunks),
                )
                await session.commit()

        # 5. Execute reducer
        if kind == "summary":
            reducer = ExecutiveSummaryReducer(gateway=gateway)
            result = await reducer.reduce(sources)
            artifact.content = result.model_dump()
            artifact.status = "ready"
            artifact.error = None
        elif kind == "faq":
            faq_reducer = FAQReducer(gateway=gateway)
            faq_result = await faq_reducer.reduce(sources)
            artifact.content = faq_result.model_dump()
            artifact.status = "ready"
            artifact.error = None
        elif kind == "study_guide":
            study_guide_reducer = StudyGuideReducer(gateway=gateway)
            guide_result = await study_guide_reducer.reduce(sources)
            artifact.content = guide_result.model_dump()
            artifact.status = "ready"
            artifact.error = None
        elif kind == "timeline":
            timeline_reducer = TimelineReducer(gateway=gateway)
            timeline_result = await timeline_reducer.reduce(sources)
            artifact.content = timeline_result.model_dump()
            artifact.status = "ready"
            artifact.error = None
        elif kind == "audio":
            artifact.status = "failed"
            artifact.error = "Audio overview pipeline will be implemented in Day 19."
        else:
            artifact.status = "failed"
            artifact.error = f"Unsupported artifact kind: '{kind}'."

        await session.commit()
        await session.refresh(artifact)
        log.info("generate_studio_artifact.completed", artifact_id=artifact_id, kind=kind, status=artifact.status)
        return artifact.content

    except Exception as exc:
        log.error("generate_studio_artifact.failed", artifact_id=artifact_id, kind=kind, error=str(exc))
        artifact.status = "failed"
        artifact.error = str(exc)
        await session.commit()
        raise


async def _async_generate_studio_artifact(
    artifact_id: str,
    notebook_id: str,
    kind: str,
    source_ids: list[str],
    session: AsyncSession | None = None,
    gateway: Any | None = None,
) -> dict[str, Any] | None:
    """
    Async implementation of studio artifact generation.
    Retrieves precomputed map_summaries and invokes the appropriate Pydantic reducer.
    """
    if session is not None:
        return await _generate_artifact_with_session(
            session=session,
            artifact_id=artifact_id,
            notebook_id=notebook_id,
            kind=kind,
            source_ids=source_ids,
            gateway=gateway,
        )

    async with AsyncSessionLocal() as new_session:
        return await _generate_artifact_with_session(
            session=new_session,
            artifact_id=artifact_id,
            notebook_id=notebook_id,
            kind=kind,
            source_ids=source_ids,
            gateway=gateway,
        )


@app.task(
    queue="studio_tts",
    bind=True,
    max_retries=2,
    name="worker.tasks.studio_tasks.generate_studio_artifact",
)
def generate_studio_artifact(
    self: Any,
    artifact_id: str,
    notebook_id: str,
    kind: str,
    source_ids: list[str],
) -> dict[str, Any] | None:
    """
    Celery task: Reduce-phase artifact generation (Summary, FAQ, Study Guide, Timeline).
    Retrieves precomputed map_summaries from selected sources and issues
    a single structured LLM call with strict JSON Schema output.
    """
    log.info("generate_studio_artifact.start", artifact_id=artifact_id, kind=kind)
    try:
        return run_async(
            _async_generate_studio_artifact(
                artifact_id=artifact_id,
                notebook_id=notebook_id,
                kind=kind,
                source_ids=source_ids,
            )
        )
    except Exception as exc:
        if self and hasattr(self, "request") and self.request.retries < self.max_retries:
            raise self.retry(exc=exc, countdown=5)
        raise


@app.task(
    queue="studio_tts",
    bind=True,
    max_retries=2,
    name="worker.tasks.studio_tasks.generate_audio_overview",
)
def generate_audio_overview(
    self: Any,
    artifact_id: str,
    notebook_id: str,
    source_ids: list[str],
) -> None:
    """
    Two-host podcast synthesis pipeline:
    1. Generate multi-turn dialogue script via LLM.
    2. Synthesize speech concurrently (asyncio.Semaphore(5)).
    3. Stitch with 50ms crossfade + EBU R128 -16 LUFS normalization via ffmpeg.
    4. Store final MP3 to S3 and update artifacts.audio_key.

    TODO Week 4 (Day 19-20): Implement full TTS + ffmpeg mixing pipeline.
    """
    log.info("generate_audio_overview.start", artifact_id=artifact_id)
