"""Unit coverage for CrossEncoderReranker, calibrated refusal, and scoring backends."""
from __future__ import annotations

import sys
import uuid
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from app.rag.evidence import EvidenceEvaluator
from app.rag.reranker import (
    GROUNDED_REFUSAL_MESSAGE,
    CrossEncoderReranker,
    HeuristicRerankBackend,
    LocalCrossEncoderBackend,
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
async def test_reranker_preserves_low_score_candidates_for_evidence_evaluation() -> None:
    backend = _StaticBackend([0.15, 0.08, 0.22])
    reranker = CrossEncoderReranker(backend=backend, min_score=0.25)

    candidates = [
        _make_chunk("Irrelevant text about cooking recipes"),
        _make_chunk("Another unrelated passage about gardening"),
        _make_chunk("Third passage about automotive maintenance"),
    ]

    result = await reranker.rerank("What are quantum algorithms?", candidates)
    assert result.refusal_triggered is False
    assert result.reranker_type == "cross_encoder"
    assert len(result.chunks) == len(candidates)
    assert result.top_score == 0.22
    assert result.min_score == 0.25
    decision = EvidenceEvaluator().evaluate("What are quantum algorithms?", result)
    assert decision.sufficient is False
    assert decision.reason == "insufficient_relevance"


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
async def test_local_cross_encoder_loads_cpu_model_and_scores_logits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeModel:
        def __init__(self) -> None:
            self.predict_kwargs: dict[str, Any] = {}

        def predict(self, pairs: list[list[str]], **kwargs: Any) -> np.ndarray:
            self.predict_kwargs = kwargs
            assert pairs == [["query", "first"], ["query", "second"]]
            return np.asarray([-2.0, 2.0])

    fake_model = _FakeModel()
    constructor_args: dict[str, Any] = {}

    def fake_cross_encoder(model_name: str, **kwargs: Any) -> _FakeModel:
        constructor_args.update(model_name=model_name, **kwargs)
        return fake_model

    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        SimpleNamespace(CrossEncoder=fake_cross_encoder),
    )
    backend = LocalCrossEncoderBackend(
        "test/local-cross-encoder",
        device="cpu",
        batch_size=2,
        max_length=128,
        local_files_only=True,
    )

    scores = await backend.score_pairs("query", ["first", "second"])

    assert backend.active_backend_name == "cross_encoder"
    assert constructor_args["model_name"] == "test/local-cross-encoder"
    assert constructor_args["device"] == "cpu"
    assert constructor_args["local_files_only"] is True
    assert constructor_args["max_length"] == 128
    assert fake_model.predict_kwargs["batch_size"] == 2
    assert fake_model.predict_kwargs["show_progress_bar"] is False
    assert scores[0] == pytest.approx(0.1192, abs=1e-4)
    assert scores[1] == pytest.approx(0.8808, abs=1e-4)


@pytest.mark.asyncio
async def test_missing_sentence_transformers_uses_heuristic_without_ce_threshold(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setitem(sys.modules, "sentence_transformers", None)
    chunk = _make_chunk("Breadth-first search (BFS) explores a graph level by level.")
    backend = LocalCrossEncoderBackend(
        "test/missing-sentence-transformers",
        device="cpu",
        local_files_only=True,
    )
    result = await CrossEncoderReranker(
        backend=backend,
        min_score=0.99,
    ).rerank("Explain BFS", [chunk])

    assert result.refusal_triggered is False
    assert result.reranker_type == "heuristic"
    assert result.chunks[0].rerank_score < 0.99
    assert EvidenceEvaluator().evaluate("Explain BFS", result).sufficient is True


@pytest.mark.asyncio
async def test_missing_model_weights_uses_heuristic_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def unavailable_model(model_name: str, **kwargs: Any) -> Any:
        raise OSError("model weights unavailable")

    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        SimpleNamespace(CrossEncoder=unavailable_model),
    )
    backend = LocalCrossEncoderBackend(
        "test/missing-model-weights",
        device="cpu",
        local_files_only=True,
    )
    result = await CrossEncoderReranker(backend=backend).rerank(
        "Explain BFS",
        [_make_chunk("Breadth-first search uses a queue to visit graph nodes.")],
    )

    assert result.reranker_type == "heuristic"
    assert result.chunks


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
