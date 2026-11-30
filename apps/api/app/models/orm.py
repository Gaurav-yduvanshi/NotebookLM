"""
apps/api/app/models/orm.py
===========================
SQLAlchemy 2.0 async declarative ORM models.

Covers every table defined in the master DDL:
  users, notebooks, sources, parent_chunks, child_chunks, embedding_cache,
  conversations, messages, artifacts

Custom PostgreSQL types (ENUM, VECTOR) are declared via TypeDecorator /
sqlalchemy.dialects.postgresql to ensure Alembic autogenerate works correctly.

Design notes:
  - UUIDs are server-generated via uuid_generate_v4() for consistency with
    ParadeDB; the Python side uses uuid.UUID for type safety.
  - All TIMESTAMPTZ columns set server_default=func.now() so the DB clock is
    authoritative.
  - child_chunks.embedding uses pgvector's VECTOR type via sqlalchemy-pgvector;
    the dimension (1024) must match EMBEDDING_DIM in config.
  - JSONB columns use sqlalchemy's JSON type which maps to jsonb in PostgreSQL.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

# pgvector SQLAlchemy integration
try:
    from pgvector.sqlalchemy import Vector
except ImportError:
    # Fallback: store as JSON if pgvector package not installed locally
    # The actual VECTOR column is still created correctly in the DB via Alembic DDL.
    from sqlalchemy import JSON as Vector  # type: ignore[assignment]


# ── Enum types (mirror PostgreSQL CREATE TYPE) ────────────────────────────────

SourceTypeEnum = Enum(
    "pdf", "docx", "pptx", "url", "youtube", "text", "image", "audio",
    name="source_type",
    native_enum=False,   # VARCHAR in SQLite, native ENUM in PostgreSQL via migration
)

SourceStatusEnum = Enum(
    "pending_upload", "queued", "parsing", "ocr", "chunking",
    "embedding", "summarizing", "ready", "failed",
    name="source_status",
    native_enum=False,
)

MessageRoleEnum = Enum(
    "user", "assistant",
    name="message_role",
    native_enum=False,
)

ArtifactKindEnum = Enum(
    "summary", "faq", "study_guide", "timeline", "audio",
    name="artifact_kind",
    native_enum=False,
)

ArtifactStatusEnum = Enum(
    "queued", "running", "ready", "failed",
    name="artifact_status",
    native_enum=False,
)


# ── Base ──────────────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    """Common declarative base for all ORM models."""
    pass


# ── Users ─────────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.uuid_generate_v4(),
    )
    email: Mapped[str] = mapped_column(Text, unique=True, nullable=False, index=True)
    password_hash: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    notebooks: Mapped[list["Notebook"]] = relationship(
        "Notebook", back_populates="user", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<User id={self.id} email={self.email}>"


# ── Notebooks ─────────────────────────────────────────────────────────────────

class Notebook(Base):
    __tablename__ = "notebooks"
    __table_args__ = (
        Index("idx_notebooks_user_updated", "user_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.uuid_generate_v4(),
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    notebook_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Relationships
    user: Mapped["User"] = relationship("User", back_populates="notebooks")
    sources: Mapped[list["Source"]] = relationship(
        "Source", back_populates="notebook", cascade="all, delete-orphan"
    )
    conversations: Mapped[list["Conversation"]] = relationship(
        "Conversation", back_populates="notebook", cascade="all, delete-orphan"
    )
    artifacts: Mapped[list["Artifact"]] = relationship(
        "Artifact", back_populates="notebook", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Notebook id={self.id} title={self.title!r}>"


# ── Sources ───────────────────────────────────────────────────────────────────

class Source(Base):
    __tablename__ = "sources"
    __table_args__ = (
        Index("idx_sources_notebook", "notebook_id", "created_at"),
        Index("idx_sources_content_hash", "notebook_id", "content_hash"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.uuid_generate_v4(),
    )
    notebook_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notebooks.id", ondelete="CASCADE"),
        nullable=False,
    )
    type: Mapped[str] = mapped_column(SourceTypeEnum, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    storage_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        SourceStatusEnum, nullable=False, server_default="pending_upload"
    )
    total_units: Mapped[int] = mapped_column(Integer, nullable=True, default=0)
    processed_units: Mapped[int] = mapped_column(Integer, nullable=True, default=0)
    # 400-token LLM summary: {"themes": [...], "entities": [...], "thesis": "..."}
    map_summary: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Arbitrary metadata (MIME type, page count, URL, etc.)
    meta: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Relationships
    notebook: Mapped["Notebook"] = relationship("Notebook", back_populates="sources")
    parent_chunks: Mapped[list["ParentChunk"]] = relationship(
        "ParentChunk", back_populates="source", cascade="all, delete-orphan"
    )
    child_chunks: Mapped[list["ChildChunk"]] = relationship(
        "ChildChunk", back_populates="source", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Source id={self.id} title={self.title!r} status={self.status}>"


# ── Parent Chunks ─────────────────────────────────────────────────────────────

class ParentChunk(Base):
    """
    600–800 token chunks providing full context for LLM prompts.
    Heading path stored in section_path as " > ".join(heading_path).
    Never used directly for retrieval — child chunks point back here.
    """
    __tablename__ = "parent_chunks"
    __table_args__ = (
        Index("idx_parent_chunks_source_ord", "source_id", "ordinal"),
        Index("idx_parent_chunks_notebook", "notebook_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.uuid_generate_v4(),
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    notebook_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notebooks.id", ondelete="CASCADE"),
        nullable=False,
    )
    # Global document ordinal (0, 1, 2, ...) — preserved across page batches
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # Breadcrumb path: "Chapter 1 > Methods > Sampling"
    section_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_count: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    source: Mapped["Source"] = relationship("Source", back_populates="parent_chunks")
    child_chunks: Mapped[list["ChildChunk"]] = relationship(
        "ChildChunk", back_populates="parent", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<ParentChunk id={self.id} ordinal={self.ordinal} tokens={self.token_count}>"


# ── Child Chunks ──────────────────────────────────────────────────────────────

class ChildChunk(Base):
    """
    150–200 token chunks for dense retrieval and exact locators.

    Key design invariants:
      - `text`: clean, unprefixed source text — used for BM25, NLI, and quote display.
      - `section_path`: stored separately; prepended to text only during embedding.
      - `embedding`: 1024-d dense vector from BAAI/bge-m3 (or configured model).
      - `bboxes`: normalized [0,1] PDF coords after applying page.rotation_matrix.
      - `chunk_hash`: sha256 of "{model_id}:{section_path} {text}" for cache lookup.
    """
    __tablename__ = "child_chunks"
    __table_args__ = (
        Index("idx_child_chunks_filter", "notebook_id", "source_id"),
        Index("idx_child_chunks_parent", "parent_id", "ordinal"),
        # HNSW and BM25 indexes are created separately in the Alembic migration
        # via DDL text (SQLAlchemy cannot express USING hnsw / USING bm25).
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.uuid_generate_v4(),
    )
    parent_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("parent_chunks.id", ondelete="CASCADE"),
        nullable=False,
    )
    source_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("sources.id", ondelete="CASCADE"),
        nullable=False,
    )
    notebook_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notebooks.id", ondelete="CASCADE"),
        nullable=False,
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    section_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    # 1024-d cosine embedding — type handled by pgvector extension
    embedding: Mapped[Any] = mapped_column(Vector(1024), nullable=True)
    embedding_model_id: Mapped[str] = mapped_column(Text, nullable=False)
    # PDF locators
    page_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # [{"page": 1, "rect": [x0, y0, x1, y1]}] — normalized [0,1] space
    bboxes: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    # Text/HTML locators
    char_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    char_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Audio/video locators (seconds)
    timestamp_start: Mapped[float | None] = mapped_column(Float, nullable=True)
    timestamp_end: Mapped[float | None] = mapped_column(Float, nullable=True)
    # sha256("{model_id}:{embedding_input}") for embedding cache dedup
    chunk_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    parent: Mapped["ParentChunk"] = relationship(
        "ParentChunk", back_populates="child_chunks"
    )
    source: Mapped["Source"] = relationship("Source", back_populates="child_chunks")

    def __repr__(self) -> str:
        return f"<ChildChunk id={self.id} ordinal={self.ordinal} hash={self.chunk_hash[:8]}>"


# ── Embedding Cache ───────────────────────────────────────────────────────────

class EmbeddingCache(Base):
    """
    Deduplication table: if chunk_hash already exists, reuse its embedding
    instead of re-calling the embedding model API.
    """
    __tablename__ = "embedding_cache"

    chunk_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    embedding_model_id: Mapped[str] = mapped_column(Text, nullable=False)
    embedding: Mapped[Any] = mapped_column(Vector(1024), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    def __repr__(self) -> str:
        return f"<EmbeddingCache hash={self.chunk_hash[:8]} model={self.embedding_model_id}>"


# ── Conversations ─────────────────────────────────────────────────────────────

class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (
        Index("idx_conversations_notebook", "notebook_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.uuid_generate_v4(),
    )
    notebook_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notebooks.id", ondelete="CASCADE"),
        nullable=False,
    )
    title: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Relationships
    notebook: Mapped["Notebook"] = relationship(
        "Notebook", back_populates="conversations"
    )
    messages: Mapped[list["Message"]] = relationship(
        "Message", back_populates="conversation", cascade="all, delete-orphan"
    )

    def __repr__(self) -> str:
        return f"<Conversation id={self.id} title={self.title!r}>"


# ── Messages ──────────────────────────────────────────────────────────────────

class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        Index("idx_messages_conversation", "conversation_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.uuid_generate_v4(),
    )
    conversation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("conversations.id", ondelete="CASCADE"),
        nullable=False,
    )
    role: Mapped[str] = mapped_column(MessageRoleEnum, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    # [{marker, verified, child_chunk_id, source_id, locator, quote}]
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    # UUIDs of sources user had selected when issuing the query
    selected_source_ids: Mapped[list[str]] = mapped_column(
        JSONB, nullable=False, server_default="[]"
    )
    # [{id, storage_key, mime_type, filename, size, width, height}]
    attachments: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, nullable=False, default=list, server_default="[]"
    )
    # {"prompt_tokens": N, "completion_tokens": M, "cost_usd": 0.001, "latency_ms": {...}}
    usage: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, server_default="{}"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    # Relationships
    conversation: Mapped["Conversation"] = relationship(
        "Conversation", back_populates="messages"
    )

    def __repr__(self) -> str:
        return f"<Message id={self.id} role={self.role}>"


# ── Studio Artifacts ──────────────────────────────────────────────────────────

class Artifact(Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        Index("idx_artifacts_notebook", "notebook_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        default=uuid.uuid4,
        server_default=func.uuid_generate_v4(),
    )
    notebook_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("notebooks.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[str] = mapped_column(ArtifactKindEnum, nullable=False)
    # List of source UUIDs used to generate this artifact
    source_ids: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    # Structured output: {"sections": [...]} / {"qa": [...]} / {"script": [...]}
    content: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # MinIO key for the final MP3 (audio artifacts only)
    audio_key: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(
        ArtifactStatusEnum, nullable=False, server_default="queued"
    )
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Relationships
    notebook: Mapped["Notebook"] = relationship("Notebook", back_populates="artifacts")

    def __repr__(self) -> str:
        return f"<Artifact id={self.id} kind={self.kind} status={self.status}>"
