"""Unit coverage for query embedding generation."""
from __future__ import annotations

import math
from unittest.mock import patch

import pytest

from app.rag.embeddings import (
    EmbeddingModelUnavailable,
    QueryEmbeddingProvider,
    get_embedding_provider,
)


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


def test_missing_embedding_model_does_not_return_pseudo_vectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("FAST_EMBEDDING_FALLBACK", raising=False)
    provider = QueryEmbeddingProvider(model_id="test-unavailable-model")
    monkeypatch.setattr(provider, "_get_sentence_transformer", lambda: None)

    with pytest.raises(EmbeddingModelUnavailable, match="vector search cannot run"):
        provider.get_query_embedding("relevant question")
    assert provider.get_query_embedding_optional("relevant question") is None


def test_real_model_embedding_keeps_exact_dimensions(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("FAST_EMBEDDING_FALLBACK", raising=False)

    class _FakeModel:
        def encode(self, query: str, *, normalize_embeddings: bool) -> list[float]:
            assert query == "relevant question"
            assert normalize_embeddings is True
            return [0.25] * 1024

    provider = QueryEmbeddingProvider(model_id="test-query-embedding-model")
    with patch.object(provider, "_get_sentence_transformer", return_value=_FakeModel()):
        embedding = provider.get_query_embedding("relevant question")

    assert embedding == [0.25] * 1024
