"""
apps/api/app/db/migrations/env.py
===================================
Alembic environment — wires the async SQLAlchemy engine and ORM metadata
so `alembic revision --autogenerate` detects model changes correctly.

Key decisions:
  - run_migrations_online uses AsyncEngine.connect() for async DBAPI (asyncpg).
  - All ORM models are imported here so Alembic metadata knows about them.
  - include_object filters out the pgvector-specific HNSW / BM25 indexes
    which cannot be auto-generated (they use raw DDL text in the initial migration).
"""
from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.ext.asyncio import async_engine_from_config

# Import Base + all models so autogenerate sees them
from app.models.orm import Base  # noqa: F401
import app.models.orm  # noqa: F401 — ensures all model classes register with metadata

# Alembic Config object (gives access to values in alembic.ini)
config = context.config

# Set up Python logging from alembic.ini [loggers] section
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# Metadata for autogenerate support
target_metadata = Base.metadata


def get_url() -> str:
    """
    Prefer DATABASE_URL from environment; fall back to alembic.ini sqlalchemy.url.
    asyncpg requires the postgresql+asyncpg:// scheme.
    """
    import os
    return os.getenv(
        "DATABASE_URL",
        config.get_main_option("sqlalchemy.url", "postgresql+asyncpg://postgres:secretpassword@localhost:5432/notebooklm"),
    )


def include_object(object, name, type_, reflected, compare_to):  # type: ignore[no-untyped-def]
    """
    Prevent Alembic autogenerate from touching ParadeDB-specific index types
    (HNSW, BM25) that are created via raw DDL in the initial migration.
    """
    if type_ == "index" and name in (
        "idx_child_chunks_hnsw_cosine",
        "idx_child_chunks_bm25",
    ):
        return False
    return True


def run_migrations_offline() -> None:
    """
    Run migrations in 'offline' mode — generates SQL script without a live DB connection.
    Useful for review and dry-run CI pipelines.
    """
    url = get_url()
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_object=include_object,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection) -> None:  # type: ignore[no-untyped-def]
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        include_object=include_object,
        compare_type=True,
        compare_server_default=True,
        # Render AS TIMEZONE in comparisons
        render_as_batch=False,
    )
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    """Run migrations using an async engine (required for asyncpg dialect)."""
    connectable = async_engine_from_config(
        {"sqlalchemy.url": get_url()},
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)
    await connectable.dispose()


def run_migrations_online() -> None:
    """Entry point for online (live DB) migrations."""
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
