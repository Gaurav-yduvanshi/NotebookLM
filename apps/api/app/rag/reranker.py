"""Cross-encoder reranking and calibrated grounded refusal for retrieved candidates.

Reranks fused hybrid candidates using cross-encoder scoring (supporting
BAAI/bge-reranker-v2-m3, Cohere Rerank, and fast heuristic fallback). Short-circuits
with a grounded refusal if the top candidate score falls below the 0.25 calibrated
confidence threshold.
"""
from __future__ import annotations

import logging
import math
import re
from dataclasses import dataclass
from typing import Any, Protocol

from app.core.config import settings
from app.rag.retrieval import RetrievedChunk

logger = logging.getLogger(__name__)

GROUNDED_REFUSAL_MESSAGE = (
    "The provided sources do not contain sufficient evidence to answer this question."
)
DEFAULT_REFUSAL_THRESHOLD = 0.25
DEFAULT_TOP_K = 8


@dataclass(frozen=True, slots=True)
class RerankedChunk:
    """A retrieved chunk enriched with cross-encoder relevance scoring."""

    chunk: RetrievedChunk
    rerank_score: float
    rerank_rank: int


@dataclass(frozen=True, slots=True)
class RerankResult:
    """Outcome of cross-encoder reranking including refusal short-circuit status."""

    chunks: list[RerankedChunk]
    refusal_triggered: bool
    refusal_message: str | None = None
    top_score: float | None = None


def _sigmoid(x: float) -> float:
    """Numerically stable sigmoid function mapping raw logits to [0, 1]."""
    if x >= 0:
        z = math.exp(-x)
        return 1.0 / (1.0 + z)
    z = math.exp(x)
    return z / (1.0 + z)


class RerankBackend(Protocol):
    """Protocol for scoring (query, candidate_text) pairs."""

    async def score_pairs(self, query: str, texts: list[str]) -> list[float]:
        """Return confidence scores in [0.0, 1.0] for each candidate text."""
        ...


class HeuristicRerankBackend:
    """Lexical token-overlap scoring used for test environments or lightweight fallback."""

    async def score_pairs(self, query: str, texts: list[str]) -> list[float]:
        query_tokens = set(re.findall(r"\w+", query.lower()))
        if not query_tokens:
            return [0.0] * len(texts)

        scores: list[float] = []
        for text in texts:
            text_lower = text.lower()
            text_tokens = set(re.findall(r"\w+", text_lower))
            if not text_tokens:
                scores.append(0.0)
                continue

            overlap = len(query_tokens & text_tokens)
            recall = overlap / len(query_tokens)
            exact_phrase_bonus = 0.25 if query.lower() in text_lower else 0.0
            raw_score = (0.75 * recall) + exact_phrase_bonus
            scores.append(min(1.0, max(0.0, raw_score)))
        return scores


class CohereRerankBackend:
    """Reranking backend using Cohere's /v2/rerank API."""

    def __init__(self, api_key: str, model: str = "rerank-v3.5") -> None:
        self.api_key = api_key
        self.model = model

    async def score_pairs(self, query: str, texts: list[str]) -> list[float]:
        if not texts:
            return []
        import httpx

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self.model,
            "query": query,
            "documents": texts,
            "return_documents": False,
        }
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                "https://api.cohere.com/v2/rerank",
                headers=headers,
                json=payload,
            )
            resp.raise_for_status()
            data = resp.json()

        scores = [0.0] * len(texts)
        for item in data.get("results", []):
            idx = item["index"]
            scores[idx] = float(item["relevance_score"])
        return scores


class LocalCrossEncoderBackend:
    """Local transformer cross-encoder backend (e.g. BAAI/bge-reranker-v2-m3)."""

    def __init__(self, model_name: str = "BAAI/bge-reranker-v2-m3") -> None:
        self.model_name = model_name
        self._model: Any = None

    def _get_model(self) -> Any:
        if self._model is None:
            try:
                from sentence_transformers import CrossEncoder

                self._model = CrossEncoder(self.model_name)
            except Exception as exc:
                logger.warning(
                    "Failed to load local CrossEncoder (%s); falling back to heuristic: %s",
                    self.model_name,
                    exc,
                )
        return self._model

    async def score_pairs(self, query: str, texts: list[str]) -> list[float]:
        model = self._get_model()
        if model is None:
            return await HeuristicRerankBackend().score_pairs(query, texts)

        pairs = [[query, text] for text in texts]
        import asyncio

        loop = asyncio.get_running_loop()
        raw_scores = await loop.run_in_executor(None, model.predict, pairs)
        return [_sigmoid(float(s)) for s in raw_scores]


class CrossEncoderReranker:
    """Re-scores candidate chunks and applies refusal threshold."""

    def __init__(
        self,
        backend: RerankBackend | None = None,
        min_score: float = DEFAULT_REFUSAL_THRESHOLD,
        top_k: int = DEFAULT_TOP_K,
    ) -> None:
        if backend is not None:
            self.backend = backend
        elif settings.COHERE_API_KEY:
            self.backend = CohereRerankBackend(api_key=settings.COHERE_API_KEY)
        else:
            self.backend = LocalCrossEncoderBackend()
        self.min_score = min_score
        self.top_k = top_k

    async def rerank(
        self,
        query: str,
        candidates: list[RetrievedChunk],
        *,
        top_k: int | None = None,
        min_score: float | None = None,
    ) -> RerankResult:
        """Rerank fused candidates, dropping below threshold or short-circuiting."""
        effective_top_k = top_k if top_k is not None else self.top_k
        effective_min_score = min_score if min_score is not None else self.min_score

        if not candidates:
            return RerankResult(
                chunks=[],
                refusal_triggered=True,
                refusal_message=GROUNDED_REFUSAL_MESSAGE,
                top_score=0.0,
            )

        texts = [chunk.text for chunk in candidates]
        scores = await self.backend.score_pairs(query, texts)

        scored_candidates: list[tuple[RetrievedChunk, float]] = list(
            zip(candidates, scores, strict=True)
        )
        scored_candidates.sort(key=lambda pair: pair[1], reverse=True)

        top_score = scored_candidates[0][1] if scored_candidates else 0.0

        if top_score < effective_min_score:
            logger.info(
                "Cross-encoder top score %.4f is below threshold %.4f; short-circuiting refusal",
                top_score,
                effective_min_score,
            )
            return RerankResult(
                chunks=[],
                refusal_triggered=True,
                refusal_message=GROUNDED_REFUSAL_MESSAGE,
                top_score=top_score,
            )

        accepted_candidates = [
            pair for pair in scored_candidates if pair[1] >= effective_min_score
        ][:effective_top_k]

        reranked_chunks = [
            RerankedChunk(chunk=chunk, rerank_score=score, rerank_rank=rank)
            for rank, (chunk, score) in enumerate(accepted_candidates, start=1)
        ]

        return RerankResult(
            chunks=reranked_chunks,
            refusal_triggered=False,
            refusal_message=None,
            top_score=top_score,
        )
