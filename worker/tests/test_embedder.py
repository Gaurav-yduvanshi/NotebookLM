"""
worker/tests/test_embedder.py
=============================
Tests for contextualized embedding batcher and embedding_cache deduplication.
"""
from __future__ import annotations

import hashlib
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.orm import EmbeddingCache
from worker.ingestion.embedder import (
    EmbeddingBatcher,
    EmbeddingModelProvider,
)


def test_build_contextual_input() -> None:
    """Verify contextualized embedding input string format."""
    inp = EmbeddingBatcher.build_contextual_input(
        source_title="Transformer Paper",
        section_path="Architecture > Attention",
        text="The scaled dot-product attention computes softmax weights.",
    )
    expected = "[Document: Transformer Paper | Section: Architecture > Attention] The scaled dot-product attention computes softmax weights."
    assert inp == expected


def test_compute_chunk_hash() -> None:
    """Verify deterministic SHA-256 chunk hash generation."""
    batcher = EmbeddingBatcher(model_id="BAAI/bge-m3")
    text = "[Document: Doc | Section: Sec] Some sample text"
    expected_hash = hashlib.sha256(f"BAAI/bge-m3:{text}".encode()).hexdigest()
    assert batcher.compute_chunk_hash(text) == expected_hash


def test_deterministic_vector_generation() -> None:
    """Ensure fallback provider produces normalized 1024-d unit vectors."""
    provider = EmbeddingModelProvider(model_id="BAAI/bge-m3", dim=1024)
    vectors = provider.compute_embeddings(["Test sentence"])
    assert len(vectors) == 1
    vec = vectors[0]
    assert len(vec) == 1024
    # Check L2 norm is approximately 1.0
    norm = sum(x * x for x in vec) ** 0.5
    assert abs(norm - 1.0) < 1e-3


def test_missing_production_embedding_model_does_not_store_synthetic_vectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("FAST_EMBEDDING_FALLBACK", raising=False)
    provider = EmbeddingModelProvider(model_id="test-unavailable-model", dim=1024)
    monkeypatch.setattr(provider, "_get_sentence_transformer", lambda: None)

    with pytest.raises(RuntimeError, match="refusing to store synthetic vectors"):
        provider.compute_embeddings(["A production document chunk"])


@pytest.mark.asyncio
async def test_embedding_batcher_cache_hit_and_miss(db_session: AsyncSession) -> None:
    """
    Test that the embedding batcher computes missing vectors, writes them to
    embedding_cache, and on subsequent calls reuses the cached vectors.
    """
    provider = EmbeddingModelProvider(model_id="BAAI/bge-m3", dim=1024)
    batcher = EmbeddingBatcher(model_id="BAAI/bge-m3", dim=1024, provider=provider)

    items = [
        {"text": "First chunk text", "section_path": "Intro"},
        {"text": "Second chunk text", "section_path": "Methods"},
    ]

    # First call: cache miss, compute vectors and insert into cache
    results1 = await batcher.get_or_create_embeddings(
        db=db_session,
        items=items,
        source_title="Sample Title",
    )

    assert len(results1) == 2
    for item in items:
        h = item["chunk_hash"]
        assert h in results1
        assert len(results1[h]) == 1024

    # Verify rows exist in embedding_cache table
    stmt = select(EmbeddingCache).where(
        EmbeddingCache.chunk_hash.in_([items[0]["chunk_hash"], items[1]["chunk_hash"]])
    )
    res = await db_session.execute(stmt)
    cached_rows = res.scalars().all()
    assert len(cached_rows) == 2

    # Second call with the same items: must hit the cache!
    results2 = await batcher.get_or_create_embeddings(
        db=db_session,
        items=items,
        source_title="Sample Title",
    )

    assert len(results2) == 2
    for item in items:
        h = item["chunk_hash"]
        assert results2[h] == results1[h]

