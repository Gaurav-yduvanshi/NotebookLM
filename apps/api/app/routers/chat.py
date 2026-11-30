"""
apps/api/app/routers/chat.py
============================
Streaming chat endpoint and conversation message history.
"""
from __future__ import annotations

import uuid

import structlog
from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.rate_limit import rate_limit_user
from app.db.session import get_db
from app.models.orm import User
from app.models.schemas import (
    ChatAttachmentOut,
    ChatAttachmentUploadUrlRequest,
    ChatAttachmentUploadUrlResponse,
    ChatRequest,
    MessageOut,
)
from app.services.chat_service import (
    ChatService,
    create_chat_attachment_upload_url,
    hydrate_attachment_urls,
    list_conversation_messages,
)

log = structlog.get_logger(__name__)
router = APIRouter()


def get_chat_service() -> ChatService:
    return ChatService()


@router.post(
    "/{id}/chat/attachments/upload-url",
    response_model=ChatAttachmentUploadUrlResponse,
    summary="Generate a presigned S3 upload URL for a pasted/attached chat image",
)
async def create_chat_attachment_upload(
    id: uuid.UUID,
    body: ChatAttachmentUploadUrlRequest,
    current_user: User = Depends(get_current_user),
    _: None = Depends(rate_limit_user("upload")),
    db: AsyncSession = Depends(get_db),
) -> ChatAttachmentUploadUrlResponse:
    return await create_chat_attachment_upload_url(
        db=db,
        notebook_id=id,
        user_id=current_user.id,
        filename=body.filename,
        size=body.size,
        mime_type=body.mime_type,
    )


@router.post(
    "/{id}/chat",
    summary="Stream chat response using Server-Sent Events (SSE)",
    response_class=StreamingResponse,
    status_code=status.HTTP_200_OK,
)
async def chat_endpoint(
    id: uuid.UUID,
    body: ChatRequest,
    current_user: User = Depends(get_current_user),
    _: None = Depends(rate_limit_user("chat")),
    db: AsyncSession = Depends(get_db),
    service: ChatService = Depends(get_chat_service),
) -> StreamingResponse:
    """Stream grounded chat tokens with pre-allocated message_id and selected-source filtering."""
    # Validate tenant ownership, source IDs, and persist user message before sending HTTP 200 headers
    ctx = await service.prepare_chat_session(
        db,
        notebook_id=id,
        user_id=current_user.id,
        question=body.question,
        conversation_id=body.conversation_id,
        source_ids=body.source_ids,
        tts_provider=body.tts_provider,
        attachments=body.attachments,
    )
    return StreamingResponse(
        service.stream_chat_events(db, ctx),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/{id}/messages",
    response_model=list[MessageOut],
    summary="Get chat history for a notebook conversation",
)
async def get_messages(
    id: uuid.UUID,
    conversation_id: uuid.UUID | None = Query(default=None),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[MessageOut]:
    """Retrieve all messages in a notebook conversation enforcing tenant boundaries."""
    messages = await list_conversation_messages(
        db=db,
        notebook_id=id,
        user_id=current_user.id,
        conversation_id=conversation_id,
    )
    out: list[MessageOut] = []
    for msg in messages:
        validated = MessageOut.model_validate(msg)
        if msg.attachments:
            hydrated = [
                ChatAttachmentOut.model_validate(item)
                for item in hydrate_attachment_urls(msg.attachments)
            ]
            validated = validated.model_copy(update={"attachments": hydrated})
        out.append(validated)
    return out
