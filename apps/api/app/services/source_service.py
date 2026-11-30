"""
apps/api/app/services/source_service.py
======================================
Source lifecycle operations: presigned S3 upload, confirmation, and listing.
"""
from __future__ import annotations

import re
import uuid
from collections.abc import Sequence

import structlog
from fastapi import HTTPException, status
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.tracing import inject_trace_headers
from app.models.orm import ChildChunk, Notebook, ParentChunk, Source
from app.models.schemas import (
    ConfirmUploadResponse,
    SourceContentResponse,
    SourceViewUrlResponse,
    UploadUrlResponse,
)
from app.services.notebook_service import get_user_notebook
from app.services.storage_service import storage_service

log = structlog.get_logger(__name__)


def infer_source_type(filename: str, mime_type: str) -> str:
    """
    Map uploaded MIME types and file extensions to the supported SourceTypeEnum:
    'pdf', 'docx', 'pptx', 'url', 'youtube', 'text', 'image', 'audio'.
    """
    mime = (mime_type or "").lower()
    fn = (filename or "").lower()

    if "pdf" in mime or fn.endswith(".pdf"):
        return "pdf"
    if "wordprocessingml" in mime or "msword" in mime or fn.endswith((".docx", ".doc")):
        return "docx"
    if "presentationml" in mime or "powerpoint" in mime or fn.endswith((".pptx", ".ppt")):
        return "pptx"
    if mime.startswith("audio/") or fn.endswith((".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac")):
        return "audio"
    if (
        (mime.startswith("image/") and "svg" not in mime)
        or fn.endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff"))
    ):
        return "image"
    if "html" in mime or fn.endswith((".html", ".htm")):
        return "url"
    if mime.startswith("text/") or fn.endswith((".txt", ".md", ".csv", ".json")):
        return "text"

    # Default fallback
    return "text"


def sanitize_filename(filename: str) -> str:
    """Sanitize filename to prevent path traversal, dot-only names, or unsafe chars."""
    basename = re.split(r"[/\\]", filename or "")[-1]
    clean = re.sub(r"[^\w\s\.-]", "_", basename).strip().lstrip(".")
    if not clean or set(clean) <= {"."}:
        return "uploaded_document"
    return clean[:255]


async def create_upload_url(
    db: AsyncSession,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
    filename: str,
    size: int,
    mime_type: str,
) -> UploadUrlResponse:
    """
    Validate notebook ownership and quotas, create a Source record in 'pending_upload'
    status, and generate a presigned S3 PUT URL for direct-to-storage upload.
    """
    # Tenant verification
    notebook = await get_user_notebook(db, notebook_id=notebook_id, user_id=user_id)
    if not notebook:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )

    if size > settings.MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File exceeds maximum allowed size of {settings.MAX_UPLOAD_SIZE_BYTES // (1024 * 1024)} MB",
        )

    clean_name = sanitize_filename(filename)
    source_id = uuid.uuid4()
    source_type = infer_source_type(clean_name, mime_type)
    storage_key = f"uploads/{notebook_id}/{source_id}/{clean_name}"

    put_url = storage_service.generate_presigned_upload_url(
        key=storage_key,
        mime_type=mime_type,
    )

    source = Source(
        id=source_id,
        notebook_id=notebook_id,
        type=source_type,
        title=clean_name,
        storage_key=storage_key,
        status="pending_upload",
        total_units=0,
        processed_units=0,
        meta={
            "filename": clean_name,
            "original_filename": filename,
            "size": size,
            "mime_type": mime_type,
        },
    )
    db.add(source)
    await db.flush()
    await db.refresh(source)

    log.info(
        "source_upload_url_generated",
        source_id=str(source.id),
        notebook_id=str(notebook_id),
        user_id=str(user_id),
        storage_key=storage_key,
    )

    return UploadUrlResponse(
        source_id=source.id,
        put_url=put_url,
        headers={"Content-Type": mime_type},
    )


async def confirm_source_upload(
    db: AsyncSession,
    source_id: uuid.UUID,
    user_id: uuid.UUID,
    url: str | None = None,
) -> ConfirmUploadResponse:
    """
    Confirm an S3 upload or external URL source and transition status to 'queued'.
    Dispatches Celery ingestion chord orchestrator.
    """
    stmt = (
        select(Source)
        .join(Notebook, Source.notebook_id == Notebook.id)
        .where(Source.id == source_id, Notebook.user_id == user_id)
    )
    result = await db.execute(stmt)
    source = result.scalar_one_or_none()

    if not source:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source not found",
        )

    if url:
        from app.core.ssrf_transport import (
            SSRFProtectionError,
            async_resolve_and_validate_hostname,
            validate_target_url,
        )

        try:
            _, hostname, port = validate_target_url(url)
            await async_resolve_and_validate_hostname(hostname, port)
        except SSRFProtectionError as exc:
            log.warning("source_url_ssrf_blocked", url=url, reason=str(exc))
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Invalid or prohibited URL: {exc}",
            ) from exc

        current_meta = dict(source.meta or {})
        current_meta["url"] = url
        source.meta = current_meta
        if "youtube.com" in url or "youtu.be" in url or "youtube-nocookie.com" in url:
            source.type = "youtube"
        else:
            source.type = "url"

    source.status = "queued"
    await db.commit()
    await db.refresh(source)

    _dispatch_ingestion_task(source.id)
    return ConfirmUploadResponse(status="queued")


def _dispatch_ingestion_task(source_id: uuid.UUID) -> None:
    """Dispatch Celery background ingestion task without importing worker modules."""
    try:
        from celery import Celery

        broker_url = (
            getattr(settings, "CELERY_BROKER_URL", None)
            or settings.REDIS_URL.replace("/0", "/1")
        )
        celery_client = Celery("notebook_clone", broker=broker_url)
        celery_client.send_task(
            "worker.tasks.ingestion_tasks.orchestrate_source_ingestion",
            args=[str(source_id)],
            queue="ingest_io",
            headers=inject_trace_headers(),
        )
        log.info("ingestion_task_dispatched", source_id=str(source_id))
    except Exception as exc:
        # Don't fail the HTTP request if Celery broker is temporarily unreachable
        log.warning(
            "celery_dispatch_skipped",
            source_id=str(source_id),
            reason=str(exc),
        )


async def reingest_user_source(
    db: AsyncSession,
    source_id: uuid.UUID,
    user_id: uuid.UUID,
) -> ConfirmUploadResponse:
    """Clear stored chunks/summary for a source, invalidate cache, and re-run ingestion."""
    source = await get_user_source(db, source_id=source_id, user_id=user_id)

    has_url = bool(source.type in ("url", "youtube") and source.meta and source.meta.get("url"))
    if source.status == "pending_upload":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Source upload has not been confirmed yet",
        )
    if not source.storage_key and not has_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Source does not have an associated file or URL to reingest",
        )

    await db.execute(delete(ChildChunk).where(ChildChunk.source_id == source.id))
    await db.execute(delete(ParentChunk).where(ParentChunk.source_id == source.id))

    source.status = "queued"
    source.total_units = 0
    source.processed_units = 0
    source.error = None
    source.map_summary = None

    await db.execute(
        update(Notebook)
        .where(Notebook.id == source.notebook_id)
        .values(notebook_version=Notebook.notebook_version + 1)
    )
    await db.commit()
    await db.refresh(source)

    _dispatch_ingestion_task(source.id)
    log.info(
        "source_reingest_queued",
        source_id=str(source.id),
        notebook_id=str(source.notebook_id),
        user_id=str(user_id),
    )
    return ConfirmUploadResponse(status="queued")


async def list_notebook_sources(
    db: AsyncSession,
    notebook_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Sequence[Source]:
    """List all sources in a notebook owned by the user."""
    notebook = await get_user_notebook(db, notebook_id=notebook_id, user_id=user_id)
    if not notebook:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Notebook not found",
        )

    stmt = (
        select(Source)
        .where(Source.notebook_id == notebook_id)
        .order_by(Source.created_at.asc())
    )
    result = await db.execute(stmt)
    return result.scalars().all()


async def get_user_source(
    db: AsyncSession,
    source_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Source:
    """Retrieve a single source verifying tenant ownership."""
    stmt = (
        select(Source)
        .join(Notebook, Source.notebook_id == Notebook.id)
        .where(Source.id == source_id, Notebook.user_id == user_id)
    )
    result = await db.execute(stmt)
    source = result.scalar_one_or_none()
    if not source:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Source not found",
        )
    return source


async def delete_user_source(
    db: AsyncSession,
    source_id: uuid.UUID,
    user_id: uuid.UUID,
) -> bool:
    """Delete a source, its S3 object, and bump notebook_version to invalidate caches."""
    source = await get_user_source(db, source_id=source_id, user_id=user_id)
    notebook_id = source.notebook_id

    if source.storage_key:
        storage_service.delete_object(source.storage_key)

    await db.delete(source)
    await db.execute(
        update(Notebook)
        .where(Notebook.id == notebook_id)
        .values(notebook_version=Notebook.notebook_version + 1)
    )
    await db.flush()
    log.info(
        "source_deleted",
        source_id=str(source_id),
        notebook_id=str(notebook_id),
        user_id=str(user_id),
    )
    return True


async def get_source_view_url(
    db: AsyncSession,
    source_id: uuid.UUID,
    user_id: uuid.UUID,
) -> SourceViewUrlResponse:
    """Generate a short-lived presigned GET URL to view/stream raw source."""
    source = await get_user_source(db, source_id=source_id, user_id=user_id)
    if not source.storage_key:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Source does not have an associated file in storage",
        )

    view_url = storage_service.generate_presigned_view_url(source.storage_key)
    return SourceViewUrlResponse(get_url=view_url)


async def get_source_content(
    db: AsyncSession,
    source_id: uuid.UUID,
    user_id: uuid.UUID,
) -> SourceContentResponse:
    """Retrieve canonical reconstructed text content and metadata of a source."""
    source = await get_user_source(db, source_id=source_id, user_id=user_id)

    from app.models.orm import ParentChunk

    stmt = (
        select(ParentChunk)
        .where(ParentChunk.source_id == source_id)
        .order_by(ParentChunk.ordinal.asc())
    )
    result = await db.execute(stmt)
    parents = result.scalars().all()

    content = "\n\n".join(p.text for p in parents) if parents else ""

    return SourceContentResponse(
        id=source.id,
        title=source.title,
        type=source.type,
        content=content,
        meta=source.meta or {},
    )


