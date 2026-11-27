"""
worker/tasks/studio_tasks.py
=============================
Studio artifact generation tasks on the `studio_tts` (CPU / Cloud) and
`studio_tts_gpu` (CUDA Kokoro) queues.

Handles:
- Map-reduce artifact generation (Summary, FAQ, Study Guide, Timeline)
- Two-host concurrent podcast TTS & FFmpeg -16 LUFS audio pipeline
"""
from __future__ import annotations

import asyncio
import re
import time
import uuid
from collections.abc import Callable, Coroutine
from typing import Any

import boto3
import structlog
from app.core.config import settings
from app.core.metrics import instrument_celery_task, record_studio_artifact
from app.core.tracing import start_span
from app.db.session import AsyncSessionLocal
from app.models.orm import Artifact, ParentChunk, Source
from app.studio.audio_mixer import AudioMixer, WpmCalibrator
from app.studio.podcast import PodcastDialogueReducer
from app.studio.reducers import (
    ExecutiveSummaryReducer,
    FAQReducer,
    StudyGuideReducer,
    TimelineReducer,
)
from app.studio.tts import (
    ConcurrentTTSSynthesizer,
    create_tts_provider,
    resolve_voices_for_provider,
)
from botocore.config import Config
from botocore.exceptions import ClientError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from worker.celery_app import app

log = structlog.get_logger(__name__)

_TOPIC_TOKEN_RE = re.compile(r"\b[a-zA-Z0-9_-]{4,}\b")


def run_async(coro: Coroutine[Any, Any, Any]) -> Any:
    """Run an async coroutine inside Celery synchronous worker or test runner."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coro).result()


def upload_audio_to_s3(
    key: str,
    audio_bytes: bytes,
    *,
    bucket: str | None = None,
    content_type: str = "audio/mpeg",
) -> str:
    """Upload synthesized podcast MP3 to MinIO / S3 audio bucket."""
    bucket_name = bucket or settings.S3_BUCKET_AUDIO
    client = boto3.client(
        "s3",
        endpoint_url=settings.S3_ENDPOINT_URL,
        aws_access_key_id=settings.S3_ACCESS_KEY_ID,
        aws_secret_access_key=settings.S3_SECRET_ACCESS_KEY,
        region_name=settings.S3_REGION,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    try:
        client.head_bucket(Bucket=bucket_name)
    except ClientError:
        try:
            client.create_bucket(Bucket=bucket_name)
        except Exception:
            pass

    client.put_object(
        Bucket=bucket_name,
        Key=key,
        Body=audio_bytes,
        ContentType=content_type,
    )
    log.info(
        "studio_audio.s3_uploaded",
        bucket=bucket_name,
        key=key,
        bytes=len(audio_bytes),
    )
    return key


async def _fetch_focused_excerpts(
    session: AsyncSession,
    source_uuids: list[uuid.UUID],
    query_text: str | None,
    limit: int = 6,
) -> list[str]:
    """Retrieve relevant ParentChunk excerpts when user specifies custom topic rules."""
    if not query_text or not query_text.strip() or not source_uuids:
        return []

    terms = {t.lower() for t in _TOPIC_TOKEN_RE.findall(query_text)}
    if not terms:
        return []

    stmt = (
        select(ParentChunk)
        .where(ParentChunk.source_id.in_(source_uuids))
        .order_by(ParentChunk.ordinal.asc())
        .limit(120)
    )
    res = await session.execute(stmt)
    chunks = list(res.scalars().all())
    if not chunks:
        return []

    scored: list[tuple[int, int, str]] = []
    for chunk in chunks:
        haystack = f"{chunk.section_path or ''} {chunk.text}".lower()
        hits = sum(1 for term in terms if term in haystack)
        if hits > 0:
            sec = f"[{chunk.section_path}] " if chunk.section_path else ""
            scored.append((hits, -chunk.ordinal, f"{sec}{chunk.text[:900]}"))

    scored.sort(reverse=True)
    return [item[2] for item in scored[:limit]]


async def _generate_audio_artifact(
    *,
    session: AsyncSession,
    artifact: Artifact,
    sources: list[Source],
    source_uuids: list[uuid.UUID],
    gateway: Any | None = None,
    options: dict[str, Any] | None = None,
    tts_provider_override: Any | None = None,
    audio_uploader: Callable[[str, bytes], str] | None = None,
) -> dict[str, Any]:
    """Execute the full Day 19 Two-Host Podcast pipeline."""
    req_opts: dict[str, Any] = {}
    if isinstance(artifact.content, dict) and isinstance(
        artifact.content.get("request_options"), dict
    ):
        req_opts.update(artifact.content["request_options"])
    if isinstance(options, dict):
        req_opts.update(options)

    provider_name = str(req_opts.get("tts_provider") or settings.TTS_PROVIDER).lower()
    model_name = req_opts.get("tts_model")
    duration_min = req_opts.get("target_duration_minutes")
    custom_instructions = req_opts.get("custom_instructions")
    style = req_opts.get("style")
    rules = req_opts.get("rules") or []

    calibrator = WpmCalibrator(baseline_wpm=settings.PODCAST_BASELINE_WPM)
    calibrated_wpm = calibrator.get_wpm(provider_name)

    focus_query_parts = [str(r) for r in rules if r]
    if custom_instructions:
        focus_query_parts.append(str(custom_instructions))
    extra_excerpts = await _fetch_focused_excerpts(
        session,
        source_uuids,
        " ".join(focus_query_parts),
    )

    provider = tts_provider_override or create_tts_provider(
        provider_name,
        model_name=model_name,
    )
    try:
        voices = resolve_voices_for_provider(provider.name)
        dialogue_reducer = PodcastDialogueReducer(gateway=gateway)
        podcast = await dialogue_reducer.reduce(
            sources,
            target_duration_minutes=duration_min,
            wpm=calibrated_wpm,
            custom_instructions=custom_instructions,
            style=style,
            rules=rules,
            extra_excerpts=extra_excerpts,
            voice_host_1=voices["host_1"],
            voice_host_2=voices["host_2"],
        )

        synthesizer = ConcurrentTTSSynthesizer(
            provider=provider,
            max_concurrency=settings.TTS_CONCURRENCY,
            max_retries_per_turn=settings.TTS_MAX_RETRIES_PER_TURN,
            voice_map=voices,
        )
        clips = await synthesizer.synthesize_script(podcast.script)

        mixer = AudioMixer(
            target_lufs=settings.PODCAST_TARGET_LUFS,
            crossfade_ms=settings.PODCAST_CROSSFADE_MS,
        )
        with start_span(
            "studio.audio.mix",
            tracer_name="notebook_clone.studio",
            attributes={"artifact.id": str(artifact.id), "studio.turns": len(podcast.script)},
        ):
            mixed = await asyncio.to_thread(
                mixer.mix_and_normalize,
                podcast.script,
                clips,
                target_duration_seconds=podcast.target_duration_seconds,
            )

        audio_key = f"podcasts/{artifact.notebook_id}/{artifact.id}.mp3"
        uploader = audio_uploader or (lambda k, b: upload_audio_to_s3(k, b))
        await asyncio.to_thread(uploader, audio_key, mixed.mp3_bytes)

        if mixed.measured_wpm:
            calibrator.update_wpm(provider.name, mixed.measured_wpm)

        podcast.script = mixed.turns
        podcast.word_count = sum(len(t.text.split()) for t in mixed.turns)
        podcast.total_duration_seconds = mixed.total_duration_sec
        podcast.measured_wpm = mixed.measured_wpm
        podcast.loudness_lufs = mixed.target_lufs
        podcast.tts_provider = provider.name
        podcast.tts_model = provider.model_id
        podcast.runtime_device = getattr(provider, "runtime_device", "cpu")

        artifact.audio_key = audio_key
        artifact.content = podcast.model_dump()
        artifact.status = "ready"
        artifact.error = None
        return artifact.content
    finally:
        if settings.TTS_UNLOAD_AFTER_TASK and hasattr(provider, "unload"):
            try:
                provider.unload()
            except Exception as exc:
                log.warning("tts_provider.unload_failed", error=str(exc))


async def _generate_artifact_with_session(
    session: AsyncSession,
    artifact_id: str,
    notebook_id: str,
    kind: str,
    source_ids: list[str],
    gateway: Any | None = None,
    options: dict[str, Any] | None = None,
    tts_provider_override: Any | None = None,
    audio_uploader: Callable[[str, bytes], str] | None = None,
    is_final_attempt: bool = True,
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
    t_art_start = time.perf_counter()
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
            record_studio_artifact(kind, "failed", time.perf_counter() - t_art_start)
            return None

        # 4. Check for missing map_summary and generate on-the-fly if needed
        for s in sources:
            if not s.map_summary:
                chunks_stmt = (
                    select(ParentChunk)
                    .where(ParentChunk.source_id == s.id)
                    .order_by(ParentChunk.ordinal.asc())
                )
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

        # 5. Execute reducer / podcast pipeline
        with start_span(
            "studio.artifact.generate",
            tracer_name="notebook_clone.studio",
            attributes={
                "artifact.id": artifact_id,
                "artifact.kind": kind,
                "studio.source_count": len(sources),
            },
        ):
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
                await _generate_audio_artifact(
                    session=session,
                    artifact=artifact,
                    sources=sources,
                    source_uuids=source_uuids,
                    gateway=gateway,
                    options=options,
                    tts_provider_override=tts_provider_override,
                    audio_uploader=audio_uploader,
                )
            else:
                artifact.status = "failed"
                artifact.error = f"Unsupported artifact kind: '{kind}'."

        await session.commit()
        await session.refresh(artifact)
        record_studio_artifact(kind, artifact.status, time.perf_counter() - t_art_start)
        log.info(
            "generate_studio_artifact.completed",
            artifact_id=artifact_id,
            kind=kind,
            status=artifact.status,
        )
        return artifact.content

    except Exception as exc:
        record_studio_artifact(kind, "failed", time.perf_counter() - t_art_start)
        log.error(
            "generate_studio_artifact.failed",
            artifact_id=artifact_id,
            kind=kind,
            is_final_attempt=is_final_attempt,
            error=str(exc),
        )
        if is_final_attempt:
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
    options: dict[str, Any] | None = None,
    tts_provider_override: Any | None = None,
    audio_uploader: Callable[[str, bytes], str] | None = None,
    is_final_attempt: bool = True,
) -> dict[str, Any] | None:
    """
    Async implementation of studio artifact generation.
    Retrieves precomputed map_summaries and invokes the appropriate reducer/pipeline.
    """
    if session is not None:
        return await _generate_artifact_with_session(
            session=session,
            artifact_id=artifact_id,
            notebook_id=notebook_id,
            kind=kind,
            source_ids=source_ids,
            gateway=gateway,
            options=options,
            tts_provider_override=tts_provider_override,
            audio_uploader=audio_uploader,
            is_final_attempt=is_final_attempt,
        )

    async with AsyncSessionLocal() as new_session:
        return await _generate_artifact_with_session(
            session=new_session,
            artifact_id=artifact_id,
            notebook_id=notebook_id,
            kind=kind,
            source_ids=source_ids,
            gateway=gateway,
            options=options,
            tts_provider_override=tts_provider_override,
            audio_uploader=audio_uploader,
            is_final_attempt=is_final_attempt,
        )


@app.task(
    queue="studio_tts",
    bind=True,
    max_retries=2,
    name="worker.tasks.studio_tasks.generate_studio_artifact",
)
@instrument_celery_task("generate_studio_artifact", "studio_tts")
def generate_studio_artifact(
    self: Any,
    artifact_id: str,
    notebook_id: str,
    kind: str,
    source_ids: list[str],
    options: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """
    Celery task: Reduce-phase artifact generation (Summary, FAQ, Study Guide, Timeline, Audio).
    Dispatched to `studio_tts` (CPU/Cloud) or `studio_tts_gpu` (CUDA Kokoro).
    """
    is_final = not (self and hasattr(self, "request") and self.request.retries < self.max_retries)
    log.info(
        "generate_studio_artifact.start",
        artifact_id=artifact_id,
        kind=kind,
        is_final_attempt=is_final,
    )
    try:
        return run_async(
            _async_generate_studio_artifact(
                artifact_id=artifact_id,
                notebook_id=notebook_id,
                kind=kind,
                source_ids=source_ids,
                options=options,
                is_final_attempt=is_final,
            )
        )
    except Exception as exc:
        if not is_final:
            raise self.retry(exc=exc, countdown=5) from exc
        raise


@app.task(
    queue="studio_tts",
    bind=True,
    max_retries=2,
    name="worker.tasks.studio_tasks.generate_audio_overview",
)
@instrument_celery_task("generate_audio_overview", "studio_tts")
def generate_audio_overview(
    self: Any,
    artifact_id: str,
    notebook_id: str,
    source_ids: list[str],
    options: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Dedicated entrypoint for Two-Host Audio Overview synthesis."""
    is_final = not (self and hasattr(self, "request") and self.request.retries < self.max_retries)
    log.info("generate_audio_overview.start", artifact_id=artifact_id, is_final_attempt=is_final)
    try:
        return run_async(
            _async_generate_studio_artifact(
                artifact_id=artifact_id,
                notebook_id=notebook_id,
                kind="audio",
                source_ids=source_ids,
                options=options,
                is_final_attempt=is_final,
            )
        )
    except Exception as exc:
        if not is_final:
            raise self.retry(exc=exc, countdown=5) from exc
        raise
