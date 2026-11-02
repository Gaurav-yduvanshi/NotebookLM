"""Initial schema: all tables, enums, standard indexes, HNSW vector index, ParadeDB BM25 index

Revision ID: 0001_initial_schema
Revises: (none)
Create Date: 2026-11-01

Notes:
  - Requires paradedb/paradedb:latest-pg16 image with vector + pg_search extensions.
  - HNSW and BM25 index creation uses raw DDL text (Alembic cannot express
    USING hnsw / USING bm25 natively).
  - upgrade() is fully idempotent: uses CREATE IF NOT EXISTS / CREATE EXTENSION IF NOT EXISTS.
  - downgrade() drops tables in reverse dependency order (CASCADE handles FKs).
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "0001_initial_schema"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()

    # ── Extensions ────────────────────────────────────────────────────────────
    conn.execute(sa.text('CREATE EXTENSION IF NOT EXISTS "uuid-ossp"'))
    conn.execute(sa.text('CREATE EXTENSION IF NOT EXISTS "vector"'))
    conn.execute(sa.text('CREATE EXTENSION IF NOT EXISTS "pg_search"'))

    # ── ENUM types ────────────────────────────────────────────────────────────
    conn.execute(sa.text("""
        DO $$ BEGIN
            CREATE TYPE source_type AS ENUM
                ('pdf','docx','pptx','url','youtube','text','image','audio');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """))
    conn.execute(sa.text("""
        DO $$ BEGIN
            CREATE TYPE source_status AS ENUM
                ('pending_upload','queued','parsing','ocr','chunking',
                 'embedding','summarizing','ready','failed');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """))
    conn.execute(sa.text("""
        DO $$ BEGIN
            CREATE TYPE message_role AS ENUM ('user', 'assistant');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """))
    conn.execute(sa.text("""
        DO $$ BEGIN
            CREATE TYPE artifact_kind AS ENUM
                ('summary','faq','study_guide','timeline','audio');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """))
    conn.execute(sa.text("""
        DO $$ BEGIN
            CREATE TYPE artifact_status AS ENUM ('queued','running','ready','failed');
        EXCEPTION WHEN duplicate_object THEN NULL;
        END $$
    """))

    # ── users ─────────────────────────────────────────────────────────────────
    op.create_table(
        "users",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("email", sa.Text(), nullable=False, unique=True),
        sa.Column("password_hash", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_users_email", "users", ["email"], unique=True)

    # ── notebooks ─────────────────────────────────────────────────────────────
    op.create_table(
        "notebooks",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("notebook_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_notebooks_user_updated", "notebooks", ["user_id", sa.text("updated_at DESC")])

    # ── sources ───────────────────────────────────────────────────────────────
    op.create_table(
        "sources",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("notebook_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("notebooks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("type", sa.Enum("pdf","docx","pptx","url","youtube","text","image","audio", name="source_type", create_type=False), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(64), nullable=True),
        sa.Column("status", sa.Enum("pending_upload","queued","parsing","ocr","chunking","embedding","summarizing","ready","failed", name="source_status", create_type=False), nullable=False, server_default="pending_upload"),
        sa.Column("total_units", sa.Integer(), nullable=True, server_default="0"),
        sa.Column("processed_units", sa.Integer(), nullable=True, server_default="0"),
        sa.Column("map_summary", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("meta", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_sources_notebook", "sources", ["notebook_id", "created_at"])
    op.create_index("idx_sources_content_hash", "sources", ["notebook_id", "content_hash"])

    # ── parent_chunks ─────────────────────────────────────────────────────────
    op.create_table(
        "parent_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("notebook_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("notebooks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("section_path", sa.Text(), nullable=True),
        sa.Column("page_start", sa.Integer(), nullable=True),
        sa.Column("page_end", sa.Integer(), nullable=True),
        sa.Column("token_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_parent_chunks_source_ord", "parent_chunks", ["source_id", "ordinal"])
    op.create_index("idx_parent_chunks_notebook", "parent_chunks", ["notebook_id"])

    # ── child_chunks ──────────────────────────────────────────────────────────
    op.create_table(
        "child_chunks",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("parent_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("parent_chunks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("source_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("sources.id", ondelete="CASCADE"), nullable=False),
        sa.Column("notebook_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("notebooks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("section_path", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        # embedding is a VECTOR(1024) column — created via raw DDL below
        sa.Column("embedding_model_id", sa.Text(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("bboxes", postgresql.JSONB(), nullable=True),
        sa.Column("char_start", sa.Integer(), nullable=True),
        sa.Column("char_end", sa.Integer(), nullable=True),
        sa.Column("timestamp_start", sa.Float(), nullable=True),
        sa.Column("timestamp_end", sa.Float(), nullable=True),
        sa.Column("chunk_hash", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )

    # Add VECTOR(1024) column via raw DDL (pgvector type not natively in SA Column)
    conn.execute(sa.text("ALTER TABLE child_chunks ADD COLUMN IF NOT EXISTS embedding VECTOR(1024)"))

    op.create_index("idx_child_chunks_filter", "child_chunks", ["notebook_id", "source_id"])
    op.create_index("idx_child_chunks_parent", "child_chunks", ["parent_id", "ordinal"])

    # HNSW cosine-distance vector index (pgvector 0.8+)
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS idx_child_chunks_hnsw_cosine
        ON child_chunks
        USING hnsw (embedding vector_cosine_ops)
        WITH (m = 16, ef_construction = 64)
    """))

    # ParadeDB BM25 full-text index with native boolean filter pushdown
    # Includes notebook_id + source_id as term fields for fast pre-filtering
    conn.execute(sa.text("""
        CREATE INDEX IF NOT EXISTS idx_child_chunks_bm25
        ON child_chunks
        USING bm25 (id, notebook_id, source_id, section_path, text)
        WITH (
            key_field = 'id',
            text_fields = '{
                "text": {"tokenizer": {"type": "icu"}},
                "section_path": {"tokenizer": {"type": "icu"}}
            }'
        )
    """))

    # ── embedding_cache ───────────────────────────────────────────────────────
    op.create_table(
        "embedding_cache",
        sa.Column("chunk_hash", sa.String(64), primary_key=True),
        sa.Column("embedding_model_id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    conn.execute(sa.text("ALTER TABLE embedding_cache ADD COLUMN IF NOT EXISTS embedding VECTOR(1024) NOT NULL"))

    # ── conversations ─────────────────────────────────────────────────────────
    op.create_table(
        "conversations",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("notebook_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("notebooks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("title", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_conversations_notebook", "conversations", ["notebook_id", sa.text("updated_at DESC")])

    # ── messages ──────────────────────────────────────────────────────────────
    op.create_table(
        "messages",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("conversation_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("conversations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role", sa.Enum("user", "assistant", name="message_role", create_type=False), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("citations", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("selected_source_ids", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("usage", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_messages_conversation", "messages", ["conversation_id", "created_at"])

    # ── artifacts ─────────────────────────────────────────────────────────────
    op.create_table(
        "artifacts",
        sa.Column("id", postgresql.UUID(as_uuid=True), server_default=sa.text("uuid_generate_v4()"), primary_key=True),
        sa.Column("notebook_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("notebooks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("kind", sa.Enum("summary","faq","study_guide","timeline","audio", name="artifact_kind", create_type=False), nullable=False),
        sa.Column("source_ids", postgresql.JSONB(), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=True),
        sa.Column("audio_key", sa.Text(), nullable=True),
        sa.Column("status", sa.Enum("queued","running","ready","failed", name="artifact_status", create_type=False), nullable=False, server_default="queued"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("idx_artifacts_notebook", "artifacts", ["notebook_id", sa.text("created_at DESC")])


def downgrade() -> None:
    """Drop all tables and ENUM types in reverse dependency order."""
    conn = op.get_bind()

    # Tables (reverse FK order)
    for tbl in ["artifacts", "messages", "conversations", "embedding_cache",
                "child_chunks", "parent_chunks", "sources", "notebooks", "users"]:
        conn.execute(sa.text(f"DROP TABLE IF EXISTS {tbl} CASCADE"))

    # ENUM types
    for enum in ["artifact_status", "artifact_kind", "message_role",
                 "source_status", "source_type"]:
        conn.execute(sa.text(f"DROP TYPE IF EXISTS {enum}"))
