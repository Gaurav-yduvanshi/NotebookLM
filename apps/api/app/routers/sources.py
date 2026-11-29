"""
apps/api/app/routers/sources.py
===============================
Source endpoints: confirmation, status retrieval, deletion, and presigned view URLs.
"""
from __future__ import annotations

import json
import uuid
from typing import AsyncGenerator

import redis.asyncio as aioredis
import structlog
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.deps import get_current_user
from app.core.rate_limit import rate_limit_user
from app.db.session import get_db
from app.models.orm import User
from app.models.schemas import (
    ConfirmUploadRequest,
    ConfirmUploadResponse,
    DeleteResponse,
    SourceContentResponse,
    SourceOut,
    SourceViewUrlResponse,
)
from app.services.source_service import (
    confirm_source_upload,
    delete_user_source,
    get_source_content,
    get_source_view_url,
    get_user_source,
    reingest_user_source,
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
    _: None = Depends(rate_limit_user("confirm")),
    db: AsyncSession = Depends(get_db),
) -> ConfirmUploadResponse:
    return await confirm_source_upload(
        db=db,
        source_id=id,
        user_id=current_user.id,
        url=body.url,
    )


@router.post(
    "/{id}/reingest",
    response_model=ConfirmUploadResponse,
    summary="Clear extracted chunks and re-run worker ingestion pipeline for a source",
)
async def reingest_source(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    _: None = Depends(rate_limit_user("confirm")),
    db: AsyncSession = Depends(get_db),
) -> ConfirmUploadResponse:
    return await reingest_user_source(
        db=db,
        source_id=id,
        user_id=current_user.id,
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


@router.get(
    "/{id}/content",
    response_model=SourceContentResponse,
    summary="Get canonical reconstructed text content and metadata of a source",
)
async def get_content(
    id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> SourceContentResponse:
    return await get_source_content(db=db, source_id=id, user_id=current_user.id)


@router.get(
    "/{id}/events",
    summary="Resumable Server-Sent Events (SSE) stream for document ingestion progress",
    response_class=StreamingResponse,
)
async def stream_source_events(
    id: uuid.UUID,
    request: Request,
    last_event_id: str | None = Header(None, alias="Last-Event-ID"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> StreamingResponse:
    """
    Stream live ingestion progress from Redis Stream `source:events:{source_id}`.
    Supports resuming interrupted streams via the `Last-Event-ID` header.
    """
    # 1. Enforce strict tenant boundary
    source = await get_user_source(db=db, source_id=id, user_id=current_user.id)

    async def event_generator() -> AsyncGenerator[str, None]:
        stream_key = f"source:events:{id}"
        current_id = last_event_id or "0-0"
        redis_client = aioredis.from_url(settings.REDIS_URL, decode_responses=True)

        try:
            # Check if source is already completed or failed before streaming
            if source.status == "ready" and current_id == "0-0":
                yield f"event: source.ready\nid: 0-0\ndata: {json.dumps({'source_id': str(id), 'status': 'ready'})}\n\n"
                return
            elif source.status == "failed" and current_id == "0-0":
                yield f"event: source.failed\nid: 0-0\ndata: {json.dumps({'source_id': str(id), 'status': 'failed', 'error': source.error})}\n\n"
                return

            while True:
                if await request.is_disconnected():
                    log.info("sse_client_disconnected", source_id=str(id))
                    break

                # Read from Redis stream with 2-second block timeout
                try:
                    entries = await redis_client.xread(
                        {stream_key: current_id},
                        count=50,
                        block=2000,
                    )
                except Exception as exc:
                    log.warning("redis_xread_error", error=str(exc), source_id=str(id))
                    await request.is_disconnected()
                    break

                if not entries:
                    # Send periodic keepalive comment to prevent proxy timeouts
                    yield ": keepalive\n\n"
                    continue

                terminal_event_received = False
                for _, messages in entries:
                    for msg_id, fields in messages:
                        current_id = msg_id
                        event_name = fields.get("event", "source.progress")
                        data_payload = fields.get("data", "{}")

                        yield f"event: {event_name}\nid: {msg_id}\ndata: {data_payload}\n\n"

                        if event_name in ("source.ready", "source.failed"):
                            terminal_event_received = True
                            break
                    if terminal_event_received:
                        break

                if terminal_event_received:
                    break
        finally:
            await redis_client.aclose()

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )

