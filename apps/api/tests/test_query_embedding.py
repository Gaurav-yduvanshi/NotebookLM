"""Unit coverage for query embedding generation."""
from __future__ import annotations

import math
import pytest

from app.rag.embeddings import QueryEmbeddingProvider, get_embedding_provider


def test_query_embedding_provider_deterministic() -> None:
    provider = QueryEmbeddingProvider(model_id="test-model", dim=1024)
    emb = provider.get_query_embedding("What are the findings?")

    assert len(emb) == 1024
    assert all(math.isfinite(x) for x in emb)

    # Unit norm verification
    norm = math.sqrt(sum(x * x for x in emb))
    assert abs(norm - 1.0) < 1e-4

    # Determinism verification
    emb2 = provider.get_query_embedding("What are the findings?")
    assert emb == emb2


def test_empty_query_embedding() -> None:
    provider = QueryEmbeddingProvider(model_id="test-model", dim=1024)
    emb = provider.get_query_embedding("   ")
    assert len(emb) == 1024
    assert all(x == 0.0 for x in emb)


def test_singleton_factory() -> None:
    p1 = get_embedding_provider()
    p2 = get_embedding_provider()
    assert p1 is p2
