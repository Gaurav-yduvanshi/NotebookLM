"""Cross-encoder reranking and lexical fallback for retrieved candidates.

Reranks fused hybrid candidates using cross-encoder scoring (supporting
BAAI/bge-reranker-v2-m3, Cohere Rerank, and a transparent lexical fallback.
Evidence sufficiency is evaluated separately so backend scores are not conflated.
"""
from __future__ import annotations

import math
import os
import re
import threading
from dataclasses import dataclass
from typing import Any, Protocol

import structlog

from app.core.config import settings
from app.rag.retrieval import RetrievedChunk

logger = structlog.get_logger(__name__)

GROUNDED_REFUSAL_MESSAGE = (
    "The provided sources do not contain sufficient evidence to answer this question."
)
DEFAULT_REFUSAL_THRESHOLD = 0.25
DEFAULT_TOP_K = 8
_LOCAL_MODEL_CACHE: dict[tuple[str, str, str, bool, int], Any | None] = {}
_MODEL_LOAD_LOCK = threading.Lock()
_MODEL_INFERENCE_LOCK = threading.Lock()
_HEURISTIC_STOP_WORDS = {
    "a", "about", "an", "and", "are", "as", "at", "be", "by", "can", "does", "explain",
    "for", "from", "how", "in", "is", "it", "me", "of", "on", "or", "that", "the", "this",
    "to", "what", "which", "who", "why", "with", "you",
}


@dataclass(frozen=True, slots=True)
class RerankedChunk:
    """A retrieved chunk enriched with cross-encoder relevance scoring."""

    chunk: RetrievedChunk
    rerank_score: float
    rerank_rank: int


@dataclass(frozen=True, slots=True)
class RerankResult:
    """Ranked candidates and backend metadata for separate evidence evaluation."""

    chunks: list[RerankedChunk]
    refusal_triggered: bool
    refusal_message: str | None = None
    top_score: float | None = None
    reranker_type: str = "cross_encoder"
    min_score: float = DEFAULT_REFUSAL_THRESHOLD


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
    """Lexical score used only as a transparent reranking fallback."""

    backend_name = "heuristic"

    async def score_pairs(self, query: str, texts: list[str]) -> list[float]:
        query_tokens = set(re.findall(r"\w+", query.lower())) - _HEURISTIC_STOP_WORDS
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

    backend_name = "cohere"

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

    backend_name = "cross_encoder"

    def __init__(
        self,
        model_name: str | None = None,
        *,
        device: str | None = None,
        batch_size: int | None = None,
        max_length: int | None = None,
        local_files_only: bool | None = None,
    ) -> None:
        self.model_name = model_name or settings.RERANKER_MODEL_ID
        self.device = device or settings.RERANKER_DEVICE
        self.batch_size = batch_size or settings.RERANKER_BATCH_SIZE
        self.max_length = max_length or settings.RERANKER_MAX_LENGTH
        self.local_files_only = (
            settings.RERANKER_LOCAL_FILES_ONLY
            if local_files_only is None
            else local_files_only
        )
        self._model_key = (
            self.model_name,
            self.device,
            os.getenv("HF_HOME") or os.getenv("SENTENCE_TRANSFORMERS_HOME") or "",
            self.local_files_only,
            self.max_length,
        )
        self._using_fallback = False

    def _get_model(self) -> Any:
        model = _LOCAL_MODEL_CACHE.get(self._model_key)
        if self._model_key not in _LOCAL_MODEL_CACHE:
            with _MODEL_LOAD_LOCK:
                model = _LOCAL_MODEL_CACHE.get(self._model_key)
                if self._model_key not in _LOCAL_MODEL_CACHE:
                    model = self._load_model()
                    _LOCAL_MODEL_CACHE[self._model_key] = model
        self._using_fallback = model is None
        return model

    def _load_model(self) -> Any | None:
        cache_folder = self._model_key[2] or None
        try:
            import torch
            from sentence_transformers import CrossEncoder

            if self.device == "auto":
                device = "cuda" if torch.cuda.is_available() else "cpu"
            else:
                device = self.device
            if device.startswith("cpu"):
                torch.set_num_threads(max(1, min(8, (os.cpu_count() or 4) // 2)))
            logger.info(
                "loading_cross_encoder",
                model=self.model_name,
                device=device,
                cache_dir=cache_folder,
                local_files_only=self.local_files_only,
            )
            model = CrossEncoder(
                self.model_name,
                device=device,
                cache_folder=cache_folder,
                local_files_only=self.local_files_only,
                max_length=self.max_length,
                activation_fn=torch.nn.Identity(),
            )
            logger.info("cross_encoder_loaded", model=self.model_name, device=device)
            return model
        except Exception as exc:
            logger.exception(
                "cross_encoder_load_failed_using_lexical_fallback",
                model=self.model_name,
                device=self.device,
                cache_dir=cache_folder,
                local_files_only=self.local_files_only,
                error_type=type(exc).__name__,
            )
            return None

    @property
    def active_backend_name(self) -> str:
        return "heuristic" if self._using_fallback else self.backend_name

    def warmup(self) -> bool:
        """Pre-load the local cross-encoder weights and run a warmup pass."""
        model = self._get_model()
        if model is None:
            return False
        try:
            self._predict(model, [["warmup query", "warmup document passage"]], 1)
        except Exception as exc:
            logger.warning("cross_encoder_warmup_predict_failed", error=str(exc))
            return False
        return True

    @staticmethod
    def _predict(model: Any, pairs: list[list[str]], batch_size: int) -> list[float]:
        import torch

        with _MODEL_INFERENCE_LOCK, torch.inference_mode():
            predictions = model.predict(
                pairs,
                batch_size=batch_size,
                show_progress_bar=False,
                activation_fn=torch.nn.Identity(),
                convert_to_numpy=True,
            )
        return [float(score) for score in predictions.reshape(-1)]

    async def score_pairs(self, query: str, texts: list[str]) -> list[float]:
        model = self._get_model()
        if model is None:
            return await HeuristicRerankBackend().score_pairs(query, texts)

        pairs = [[query, text] for text in texts]
        import asyncio

        raw_scores = await asyncio.to_thread(self._predict, model, pairs, self.batch_size)
        return [_sigmoid(score) for score in raw_scores]


class CrossEncoderReranker:
    """Re-scores candidate chunks; evidence sufficiency is evaluated separately."""

    def __init__(
        self,
        backend: RerankBackend | None = None,
        min_score: float | None = None,
        top_k: int | None = None,
    ) -> None:
        if backend is not None:
            self.backend = backend
        elif settings.COHERE_API_KEY:
            self.backend = CohereRerankBackend(api_key=settings.COHERE_API_KEY)
        else:
            self.backend = LocalCrossEncoderBackend()
        self.min_score = settings.RERANKER_MIN_SCORE if min_score is None else min_score
        self.top_k = settings.RERANKER_TOP_K if top_k is None else top_k
        if not 0.0 <= self.min_score <= 1.0:
            raise ValueError("min_score must be between 0 and 1")
        if self.top_k < 1:
            raise ValueError("top_k must be positive")

    async def rerank(
        self,
        query: str,
        candidates: list[RetrievedChunk],
        *,
        top_k: int | None = None,
        min_score: float | None = None,
    ) -> RerankResult:
        """Rank candidates without applying a score threshold from another backend."""
        effective_top_k = top_k if top_k is not None else self.top_k
        effective_min_score = min_score if min_score is not None else self.min_score
        if effective_top_k < 1:
            raise ValueError("top_k must be positive")
        if not 0.0 <= effective_min_score <= 1.0:
            raise ValueError("min_score must be between 0 and 1")

        if not candidates:
            return RerankResult(
                chunks=[],
                refusal_triggered=True,
                refusal_message=GROUNDED_REFUSAL_MESSAGE,
                top_score=0.0,
                reranker_type=self._active_backend_name(),
                min_score=effective_min_score,
            )

        texts = [chunk.text for chunk in candidates]
        try:
            scores = await self.backend.score_pairs(query, texts)
            if len(scores) != len(candidates) or not all(math.isfinite(score) for score in scores):
                raise ValueError("reranker returned invalid scores")
            reranker_type = self._active_backend_name()
        except Exception as exc:
            logger.exception(
                "reranker_inference_failed_using_lexical_fallback",
                error_type=type(exc).__name__,
                candidates=len(candidates),
            )
            scores = await HeuristicRerankBackend().score_pairs(query, texts)
            reranker_type = "heuristic"

        scored_candidates: list[tuple[RetrievedChunk, float]] = list(
            zip(candidates, scores, strict=True)
        )
        scored_candidates.sort(key=lambda pair: pair[1], reverse=True)
        top_score = scored_candidates[0][1] if scored_candidates else 0.0

        reranked_chunks = [
            RerankedChunk(chunk=chunk, rerank_score=score, rerank_rank=rank)
            for rank, (chunk, score) in enumerate(scored_candidates[:effective_top_k], start=1)
        ]

        return RerankResult(
            chunks=reranked_chunks,
            refusal_triggered=False,
            refusal_message=None,
            top_score=top_score,
            reranker_type=reranker_type,
            min_score=effective_min_score,
        )

    def _active_backend_name(self) -> str:
        return str(
            getattr(
                self.backend,
                "active_backend_name",
                getattr(self.backend, "backend_name", "cross_encoder"),
            )
        )
