"""
apps/api/app/services/artifact_service.py
=========================================
Service layer for Studio Artifact operations.
Handles tenant isolation, source readiness validation, TTS provider validation,
artifact lifecycle, presigned audio_url signing, and Celery dispatch to
`studio_tts` (CPU/Cloud) or `studio_tts_gpu` (CUDA Kokoro).
"""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
import structlog

from app.core.config import settings
from app.core.tracing import inject_trace_headers
from app.models.orm import Artifact, Notebook, Source
from app.models.schemas import (
    ArtifactCreateResponse,
    ArtifactOut,
    AudioGenerationOptions,
)
from app.services.storage_service import storage_service
from app.studio.tts import validate_tts_provider_config

log = structlog.get_logger(__name__)


def serialize_artifact(artifact: Artifact) -> ArtifactOut:
    """Convert ORM Artifact to ArtifactOut, signing audio_url when audio_key exists."""
    out = ArtifactOut.model_validate(artifact)
    if artifact.audio_key:
        try:
            out.audio_url = storage_service.generate_presigned_view_url(
                artifact.audio_key,
                bucket=settings.S3_BUCKET_AUDIO,
                expires_in=settings.S3_AUDIO_URL_EXPIRY,
            )
        except Exception as exc:
            log.warning(
                "artifact_audio_presign_failed",
                artifact_id=str(artifact.id),
                audio_key=artifact.audio_key,
                error=str(exc),
            )
    return out


def resolve_artifact_queue(kind: str, tts_provider: str | None = None) -> str:
    """Route local CUDA Kokoro tasks to `studio_tts_gpu`, everything else to `studio_tts`."""
    if kind == "audio" and (tts_provider or settings.TTS_PROVIDER).lower() == "kokoro":
        if settings.TTS_GPU_ENABLED:
            return "studio_tts_gpu"
    return "studio_tts"


async def create_notebook_artifact(
    db: AsyncSession,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
    kind: str,
    source_ids: list[uuid.UUID] | None = None,
    options: AudioGenerationOptions | None = None,
) -> ArtifactCreateResponse:
    """
    Validate tenant ownership, resolve sources, validate TTS provider if audio,
    create queued artifact, and dispatch Celery task.
    """
    # 1. Verify notebook exists and belongs to user
    nb_stmt = select(Notebook).where(Notebook.id == notebook_id, Notebook.user_id == user_id)
    nb_res = await db.execute(nb_stmt)
    notebook = nb_res.scalar_one_or_none()
    if not notebook:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )

    # 2. Validate TTS provider configuration upfront for audio artifacts
    options_dict: dict[str, Any] | None = None
    effective_provider: str | None = None
    if kind == "audio":
        effective_provider = (
            options.tts_provider if (options and options.tts_provider) else settings.TTS_PROVIDER
        ).lower()
        avail, reason = validate_tts_provider_config(effective_provider, settings)
        if not avail:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=reason or f"TTS provider '{effective_provider}' is not available",
            )
        options_dict = options.model_dump(exclude_none=True) if options else {}
        options_dict.setdefault("tts_provider", effective_provider)

    # 3. Resolve sources
    if source_ids:
        src_stmt = select(Source).where(
            Source.id.in_(source_ids),
            Source.notebook_id == notebook_id,
        )
        src_res = await db.execute(src_stmt)
        sources = list(src_res.scalars().all())

        if len(sources) != len(source_ids):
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
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="No eligible sources available to generate this artifact",
        )

    selected_source_ids = [str(s.id) for s in sources]

    # 4. Create Artifact record in DB (store request_options cleanly while queued)
    initial_content = {"request_options": options_dict} if options_dict else None
    artifact = Artifact(
        notebook_id=notebook_id,
        kind=kind,
        source_ids=selected_source_ids,
        content=initial_content,
        status="queued",
    )
    db.add(artifact)
    await db.commit()
    await db.refresh(artifact)

    # 5. Dispatch Celery task to appropriate CPU or GPU queue
    target_queue = resolve_artifact_queue(kind, effective_provider)
    try:
        from celery import Celery

        broker_url = (
            getattr(settings, "CELERY_BROKER_URL", None)
            or settings.REDIS_URL.replace("/0", "/1")
        )
        celery_client = Celery("notebook_clone", broker=broker_url)
        task_kwargs = {"options": options_dict} if options_dict else {}
        celery_client.send_task(
            "worker.tasks.studio_tasks.generate_studio_artifact",
            args=[str(artifact.id), str(notebook_id), kind, selected_source_ids],
            kwargs=task_kwargs,
            queue=target_queue,
            headers=inject_trace_headers(),
        )
        log.info(
            "studio_artifact_task_dispatched",
            artifact_id=str(artifact.id),
            kind=kind,
            queue=target_queue,
            tts_provider=effective_provider,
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
    nb_stmt = select(Notebook).where(Notebook.id == notebook_id, Notebook.user_id == user_id)
    nb_res = await db.execute(nb_stmt)
    notebook = nb_res.scalar_one_or_none()
    if not notebook:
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
    """Delete an artifact and any associated MP3 audio object in MinIO/S3."""
    artifact = await get_artifact(db, artifact_id, user_id)
    if not artifact:
        return False

    if artifact.audio_key:
        storage_service.delete_object(artifact.audio_key, bucket=settings.S3_BUCKET_AUDIO)

    await db.delete(artifact)
    await db.commit()
    return True


async def generate_artifact_direct(
    db: AsyncSession,
    artifact_id: uuid.UUID,
    user_id: uuid.UUID,
    gateway: Any | None = None,
    *,
    tts_provider_override: Any | None = None,
    audio_uploader: Callable[[str, bytes], str] | None = None,
) -> ArtifactOut:
    """
    Direct synchronous generation helper (useful for unit tests and local evaluation).
    """
    artifact = await get_artifact(db, artifact_id, user_id)
    if not artifact:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Artifact not found",
        )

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
    elif artifact.kind == "audio":
        import asyncio
        from app.studio.audio_mixer import AudioMixer
        from app.studio.podcast import PodcastDialogueReducer
        from app.studio.tts import (
            ConcurrentTTSSynthesizer,
            create_tts_provider,
            resolve_voices_for_provider,
        )

        req_opts = (
            artifact.content.get("request_options", {})
            if isinstance(artifact.content, dict)
            else {}
        )
        provider_name = str(req_opts.get("tts_provider") or settings.TTS_PROVIDER).lower()
        provider = tts_provider_override or create_tts_provider(
            provider_name,
            model_name=req_opts.get("tts_model"),
        )
        voices = resolve_voices_for_provider(provider.name)
        podcast_reducer = PodcastDialogueReducer(gateway=gateway)
        podcast = await podcast_reducer.reduce(
            sources,
            target_duration_minutes=req_opts.get("target_duration_minutes"),
            custom_instructions=req_opts.get("custom_instructions"),
            style=req_opts.get("style"),
            rules=req_opts.get("rules"),
            voice_host_1=voices["host_1"],
            voice_host_2=voices["host_2"],
        )
        synthesizer = ConcurrentTTSSynthesizer(provider=provider, voice_map=voices)
        clips = await synthesizer.synthesize_script(podcast.script)
        mixer = AudioMixer()
        mixed = await asyncio.to_thread(
            mixer.mix_and_normalize,
            podcast.script,
            clips,
            target_duration_seconds=podcast.target_duration_seconds,
        )
        audio_key = f"podcasts/{artifact.notebook_id}/{artifact.id}.mp3"
        uploader = audio_uploader or (
            lambda k, b: storage_service.put_bytes(
                k, b, "audio/mpeg", bucket=settings.S3_BUCKET_AUDIO
            )
        )
        await asyncio.to_thread(uploader, audio_key, mixed.mp3_bytes)
        podcast.script = mixed.turns
        podcast.total_duration_seconds = mixed.total_duration_sec
        podcast.measured_wpm = mixed.measured_wpm
        podcast.tts_provider = provider.name
        podcast.tts_model = provider.model_id
        artifact.audio_key = audio_key
        artifact.content = podcast.model_dump()
        artifact.status = "ready"
        artifact.error = None
    else:
        artifact.status = "failed"
        artifact.error = f"Unsupported artifact kind '{artifact.kind}'"

    await db.commit()
    await db.refresh(artifact)
    return serialize_artifact(artifact)
