"""Unit coverage for CrossEncoderReranker, calibrated refusal, and scoring backends."""
from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.rag.reranker import (
    GROUNDED_REFUSAL_MESSAGE,
    CrossEncoderReranker,
    HeuristicRerankBackend,
    RerankBackend,
)
from app.rag.retrieval import RetrievedChunk


def _make_chunk(text: str, **overrides: Any) -> RetrievedChunk:
    data: dict[str, Any] = {
        "id": uuid.uuid4(),
        "parent_id": uuid.uuid4(),
        "source_id": uuid.uuid4(),
        "notebook_id": uuid.uuid4(),
        "text": text,
        "section_path": "Introduction",
        "page_number": 1,
        "bboxes": None,
        "char_start": None,
        "char_end": None,
        "timestamp_start": None,
        "timestamp_end": None,
        "rrf_score": 0.03,
        "vector_distance": 0.2,
        "bm25_score": 15.0,
        "vector_rank": 1,
        "bm25_rank": 1,
    }
    data.update(overrides)
    return RetrievedChunk(**data)


class _StaticBackend(RerankBackend):
    def __init__(self, scores: list[float]) -> None:
        self.scores = scores

    async def score_pairs(self, query: str, texts: list[str]) -> list[float]:
        return self.scores[: len(texts)]


@pytest.mark.asyncio
async def test_reranker_short_circuits_when_below_threshold() -> None:
    # All scores below 0.25
    backend = _StaticBackend([0.15, 0.08, 0.22])
    reranker = CrossEncoderReranker(backend=backend, min_score=0.25)

    candidates = [
        _make_chunk("Irrelevant text about cooking recipes"),
        _make_chunk("Another unrelated passage about gardening"),
        _make_chunk("Third passage about automotive maintenance"),
    ]

    result = await reranker.rerank("What are quantum algorithms?", candidates)
    assert result.refusal_triggered is True
    assert result.refusal_message == GROUNDED_REFUSAL_MESSAGE
    assert result.chunks == []
    assert result.top_score == 0.22


@pytest.mark.asyncio
async def test_reranker_accepts_and_ranks_above_threshold() -> None:
    backend = _StaticBackend([0.85, 0.20, 0.65, 0.40])
    reranker = CrossEncoderReranker(backend=backend, min_score=0.25, top_k=2)

    c1 = _make_chunk("Shor algorithm provides polynomial time factoring")
    c2 = _make_chunk("Low relevance text")
    c3 = _make_chunk("Grover algorithm offers quadratic speedup for search")
    c4 = _make_chunk("Quantum entanglement basics")

    result = await reranker.rerank("Quantum algorithms", [c1, c2, c3, c4])
    assert result.refusal_triggered is False
    assert result.refusal_message is None
    assert len(result.chunks) == 2

    # Ordered descending: c1 (0.85) then c3 (0.65)
    assert result.chunks[0].chunk.id == c1.id
    assert result.chunks[0].rerank_score == 0.85
    assert result.chunks[0].rerank_rank == 1

    assert result.chunks[1].chunk.id == c3.id
    assert result.chunks[1].rerank_score == 0.65
    assert result.chunks[1].rerank_rank == 2


@pytest.mark.asyncio
async def test_reranker_handles_empty_candidates() -> None:
    reranker = CrossEncoderReranker(backend=_StaticBackend([]))
    result = await reranker.rerank("Some query", [])
    assert result.refusal_triggered is True
    assert result.refusal_message == GROUNDED_REFUSAL_MESSAGE
    assert result.chunks == []


@pytest.mark.asyncio
async def test_heuristic_backend_scoring() -> None:
    backend = HeuristicRerankBackend()
    texts = [
        "Heuristic search uses A* and evaluation functions to explore state-space.",
        "Completely unrelated document talking about marine biology and whales.",
    ]
    scores = await backend.score_pairs("heuristic search state-space", texts)
    assert len(scores) == 2
    assert scores[0] > 0.50
    assert scores[1] == 0.0
