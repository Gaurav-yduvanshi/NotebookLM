"""Query embedding provider for hybrid search vector retrieval."""
from __future__ import annotations

import asyncio
import hashlib
import math
import os
from contextlib import nullcontext
from typing import Any

import structlog

from app.core.config import settings

log = structlog.get_logger(__name__)

_PROCESS_MODEL_CACHE: dict[str, Any] = {}


class EmbeddingModelUnavailable(RuntimeError):
    """Raised when a real query embedding cannot be generated."""


class QueryEmbeddingProvider:
    """Computes dense query embeddings for pgvector hybrid retrieval.

    Loads the same SentenceTransformer model used by ingestion. Deterministic
    embeddings are available only when explicitly enabled for tests.
    """

    def __init__(
        self,
        model_id: str | None = None,
        dim: int | None = None,
    ) -> None:
        self.model_id = model_id or settings.EMBEDDING_MODEL_ID
        self.dim = dim or settings.EMBEDDING_DIM
        self._model: Any = None
        self._load_attempted = False

    def _get_sentence_transformer(self) -> Any:
        if self.model_id in _PROCESS_MODEL_CACHE:
            return _PROCESS_MODEL_CACHE[self.model_id]

        if self._load_attempted:
            return self._model

        self._load_attempted = True
        try:
            import torch
            from sentence_transformers import SentenceTransformer  # type: ignore[import]

            cpu_threads = max(1, min(8, (os.cpu_count() or 4) // 2))
            torch.set_num_threads(cpu_threads)
            cache_folder = os.getenv("HF_HOME") or os.getenv("SENTENCE_TRANSFORMERS_HOME")
            log.info(
                "loading_query_sentence_transformer",
                model=self.model_id,
                device="cpu",
                cache_dir=cache_folder,
            )
            model = SentenceTransformer(
                self.model_id,
                device="cpu",
                cache_folder=cache_folder,
            )
            _PROCESS_MODEL_CACHE[self.model_id] = model
            self._model = model
            log.info("query_sentence_transformer_loaded", model=self.model_id)
        except Exception as exc:
            log.exception(
                "query_sentence_transformer_unavailable",
                error_type=type(exc).__name__,
                model=self.model_id,
                cache_dir=os.getenv("HF_HOME") or os.getenv("SENTENCE_TRANSFORMERS_HOME"),
            )
            self._model = None
            _PROCESS_MODEL_CACHE[self.model_id] = None

        return self._model

    def get_query_embedding(self, query: str) -> list[float]:
        """Compute a normalized 1024-d embedding vector for a search query string."""
        if not query.strip():
            return [0.0] * self.dim

        if os.getenv("FAST_EMBEDDING_FALLBACK") == "1":
            return self._generate_deterministic_vector(query.strip())

        model = self._get_sentence_transformer()
        if model is None:
            raise EmbeddingModelUnavailable(
                f"Embedding model {self.model_id!r} is unavailable; vector search cannot run"
            )
        try:
            try:
                import torch
                inference_ctx: Any = torch.inference_mode()
            except ImportError:
                inference_ctx = nullcontext()
            with inference_ctx:
                raw_emb = model.encode(query, normalize_embeddings=True)
            vec = [float(v) for v in raw_emb]
        except Exception as exc:
            log.exception("query_model_encode_failed", model=self.model_id)
            raise EmbeddingModelUnavailable(
                f"Embedding model {self.model_id!r} failed to encode the query"
            ) from exc
        if len(vec) != self.dim:
            raise EmbeddingModelUnavailable(
                f"Embedding model {self.model_id!r} returned {len(vec)} dimensions; "
                f"expected {self.dim}"
            )
        return vec

    def get_query_embedding_optional(self, query: str) -> list[float] | None:
        """Return None when model inference is unavailable so callers can use BM25."""
        try:
            return self.get_query_embedding(query)
        except EmbeddingModelUnavailable:
            return None

    async def aget_query_embedding_optional(self, query: str) -> list[float] | None:
        """Offload CPU query embedding inference off the asyncio event loop."""
        if not query.strip() or os.getenv("FAST_EMBEDDING_FALLBACK") == "1":
            return self.get_query_embedding_optional(query)
        return await asyncio.to_thread(self.get_query_embedding_optional, query)

    def warmup(self) -> bool:
        """Pre-load the query SentenceTransformer model and run a warmup pass."""
        if os.getenv("FAST_EMBEDDING_FALLBACK") == "1":
            return True
        try:
            vec = self.get_query_embedding("warmup query")
            return len(vec) == self.dim
        except EmbeddingModelUnavailable:
            return False

    def _generate_deterministic_vector(self, text: str) -> list[float]:
        """Generate a deterministic 1024-d unit vector from text sha256."""
        seed_hash = hashlib.sha256(f"{self.model_id}:{text}".encode()).digest()
        vec: list[float] = []
        for i in range(self.dim):
            byte_val = seed_hash[(i * 7) % len(seed_hash)]
            val = math.sin((i + 1) * (byte_val + 1))
            vec.append(val)

        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [round(x / norm, 6) for x in vec]


_DEFAULT_PROVIDER: QueryEmbeddingProvider | None = None


def get_embedding_provider() -> QueryEmbeddingProvider:
    """Return application-wide singleton query embedding provider."""
    global _DEFAULT_PROVIDER
    if _DEFAULT_PROVIDER is None:
        _DEFAULT_PROVIDER = QueryEmbeddingProvider()
    return _DEFAULT_PROVIDER
