"""
apps/api/app/models/schemas.py
================================
Pydantic v2 request/response schemas for the API.

Covers Day 2 scope (auth) plus stubs for Day 3+ endpoints so the
router layer can import cleanly throughout the week.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field, model_validator

from app.studio.tts import TTSModelOption as TTSModelOption
from app.studio.tts import TTSProviderName as TTSProviderName

# ── Shared base ────────────────────────────────────────────────────────────────

class OrmBase(BaseModel):
    """Common config: ORM mode + strict types."""
    model_config = {"from_attributes": True}


# ─────────────────────────────────────────────────────────────────────────────
# AUTH
# ─────────────────────────────────────────────────────────────────────────────

class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=128)


class UserOut(OrmBase):
    id: uuid.UUID
    email: str
    created_at: datetime


class TokenResponse(BaseModel):
    token: str
    token_type: str = "bearer"
    user: UserOut


# ─────────────────────────────────────────────────────────────────────────────
# NOTEBOOKS
# ─────────────────────────────────────────────────────────────────────────────

class NotebookCreate(BaseModel):
    title: str = Field(min_length=1, max_length=255)


class NotebookUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=255)


class NotebookOut(OrmBase):
    id: uuid.UUID
    title: str
    notebook_version: int
    created_at: datetime
    updated_at: datetime


class DeleteResponse(BaseModel):
    success: bool = True


# ─────────────────────────────────────────────────────────────────────────────
# SOURCES
# ─────────────────────────────────────────────────────────────────────────────

class UploadUrlRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=512)
    size: int = Field(gt=0, le=200 * 1024 * 1024, description="File size in bytes")
    mime_type: str = Field(min_length=1, max_length=128)


class UploadUrlResponse(BaseModel):
    source_id: uuid.UUID
    put_url: str
    headers: dict[str, str] = {}


class ConfirmUploadRequest(BaseModel):
    url: str | None = None  # Optional: for URL-based sources


class ConfirmUploadResponse(BaseModel):
    status: str = "queued"


class SourceOut(OrmBase):
    id: uuid.UUID
    notebook_id: uuid.UUID
    type: str
    title: str
    status: str
    total_units: int | None = 0
    processed_units: int | None = 0
    storage_key: str | None = None
    meta: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    created_at: datetime
    updated_at: datetime


class SourceViewUrlResponse(BaseModel):
    get_url: str


class SourceContentResponse(BaseModel):
    id: uuid.UUID
    title: str
    type: str
    content: str
    meta: dict[str, Any] = Field(default_factory=dict)


# ─────────────────────────────────────────────────────────────────────────────
# CHAT
# ─────────────────────────────────────────────────────────────────────────────

class AudioGenerationOptions(BaseModel):
    tts_provider: TTSProviderName | None = None
    tts_model: str | None = None
    target_duration_minutes: float | None = Field(default=None, ge=1.0, le=15.0)
    custom_instructions: str | None = Field(default=None, max_length=2000)
    style: str | None = Field(default=None, max_length=64)
    rules: list[str] = Field(default_factory=list)

class ChatAttachmentUploadUrlRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    size: int = Field(gt=0, le=15 * 1024 * 1024, description="Image size in bytes (max 15 MB)")
    mime_type: Literal["image/png", "image/jpeg", "image/webp", "image/gif"]


class ChatAttachmentUploadUrlResponse(BaseModel):
    attachment_id: uuid.UUID
    storage_key: str
    put_url: str
    view_url: str
    headers: dict[str, str] = {}


class ChatAttachmentIn(BaseModel):
    id: uuid.UUID
    storage_key: str = Field(min_length=1, max_length=512)
    mime_type: Literal["image/png", "image/jpeg", "image/webp", "image/gif"]
    filename: str = Field(min_length=1, max_length=255)
    size: int | None = Field(default=None, ge=1)
    width: int | None = Field(default=None, ge=1)
    height: int | None = Field(default=None, ge=1)


class ChatAttachmentOut(ChatAttachmentIn):
    view_url: str | None = None


class ChatRequest(BaseModel):
    question: str = Field(default="", max_length=4096)
    conversation_id: uuid.UUID | None = None
    source_ids: list[uuid.UUID] | None = None
    tts_provider: TTSProviderName | None = None
    attachments: list[ChatAttachmentIn] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def _require_question_or_attachment(self) -> ChatRequest:
        if not self.question.strip() and not self.attachments:
            raise ValueError("Provide a text question or attach at least one image.")
        return self


class CitationLocator(BaseModel):
    type: Literal["pdf", "docx", "pptx", "url", "audio", "youtube", "text", "image"]
    page: int | None = None
    bboxes: list[Any] | None = None
    char_start: int | None = None
    char_end: int | None = None
    timestamp_start: float | None = None
    timestamp_end: float | None = None


class CitationOut(BaseModel):
    marker: int
    verified: bool
    confidence: float | None = None
    parent_chunk_id: uuid.UUID | None = None
    child_chunk_id: uuid.UUID | None = None
    source_id: uuid.UUID | None = None
    locator: CitationLocator | None = None
    quote: str | None = None


class MessageOut(OrmBase):
    id: uuid.UUID
    conversation_id: uuid.UUID
    role: str
    content: str
    citations: list[CitationOut] = []
    selected_source_ids: list[str] = []
    attachments: list[ChatAttachmentOut] = Field(default_factory=list)
    usage: dict[str, Any] = {}
    created_at: datetime


# ─────────────────────────────────────────────────────────────────────────────
# STUDIO ARTIFACTS
# ─────────────────────────────────────────────────────────────────────────────

class ArtifactCreateRequest(BaseModel):
    kind: Literal["summary", "faq", "study_guide", "timeline", "audio"]
    source_ids: list[uuid.UUID] = Field(default_factory=list)
    options: AudioGenerationOptions | None = None


class ArtifactCreateResponse(BaseModel):
    artifact_id: uuid.UUID
    status: str = "queued"


class ArtifactOut(OrmBase):
    id: uuid.UUID
    notebook_id: uuid.UUID
    kind: str
    source_ids: list[str]
    content: dict[str, Any] | None = None
    audio_url: str | None = None
    status: str
    error: str | None = None
    created_at: datetime
    updated_at: datetime


# ─────────────────────────────────────────────────────────────────────────────
# USAGE
# ─────────────────────────────────────────────────────────────────────────────

class UsageOut(BaseModel):
    notebook_id: uuid.UUID | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    assistant_messages: int = 0
    cache_hits: int = 0
    avg_ttft_ms: float | None = None
