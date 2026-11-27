"""
worker/ingestion/embedder.py
============================
Contextualized embedding batcher with persistent database deduplication cache.

Key invariants:
- Embedding dimension: 1024-d (matches pgvector(1024) schema and BAAI/bge-m3).
- Contextualized embedding input:
    f"[Document: {source_title} | Section: {section_path}] {child.text}"
- Deterministic chunk_hash:
    sha256(f"{embedding_model_id}:{embedding_input}")
- Database cache lookup:
    Queries `embedding_cache` by `chunk_hash` before running model inference.
    Cache hits bypass model inference entirely (zero compute cost).
- Missing embeddings are computed in batches and bulk-inserted into `embedding_cache`
  with ON CONFLICT DO NOTHING for idempotent cache warming.
"""
from __future__ import annotations

import hashlib
import math
import os
from typing import Any, Sequence

import structlog
from app.core.metrics import record_embedding_cache
from app.models.orm import EmbeddingCache
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

log = structlog.get_logger(__name__)

DEFAULT_EMBEDDING_MODEL_ID = os.getenv("EMBEDDING_MODEL_ID", "BAAI/bge-m3")
DEFAULT_EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "1024"))

# Process-level singleton cache so worker child processes don't reload model weights per task
_PROCESS_MODEL_CACHE: dict[str, Any] = {}


class EmbeddingModelProvider:
    """Provider for computing dense text embeddings."""

    def __init__(self, model_id: str = DEFAULT_EMBEDDING_MODEL_ID, dim: int = DEFAULT_EMBEDDING_DIM) -> None:
        self.model_id = model_id
        self.dim = dim
        self._model: Any = None
        self._model_load_attempted = False
        self._model_load_error: Exception | None = None

    def _get_sentence_transformer(self) -> Any:
        """Lazily load SentenceTransformer model if available with process-level caching."""
        if os.getenv("FAST_EMBEDDING_FALLBACK") == "1":
            return None

        if self.model_id in _PROCESS_MODEL_CACHE:
            return _PROCESS_MODEL_CACHE[self.model_id]

        if self._model_load_attempted:
            return self._model

        self._model_load_attempted = True
        try:
            import torch
            cpu_threads = max(1, min(4, (os.cpu_count() or 4) // 2))
            torch.set_num_threads(cpu_threads)
            from sentence_transformers import SentenceTransformer  # type: ignore[import]
            # Load model; in development or test, allow falling back to synthetic if offline
            log.info("loading_sentence_transformer", model=self.model_id)
            model = SentenceTransformer(self.model_id, device="cpu")
            _PROCESS_MODEL_CACHE[self.model_id] = model
            self._model = model
            log.info("sentence_transformer_loaded", model=self.model_id)
        except Exception as exc:
            log.warning(
                "sentence_transformer_load_failed",
                error_type=type(exc).__name__,
                model=self.model_id,
            )
            self._model_load_error = exc
            self._model = None
            _PROCESS_MODEL_CACHE[self.model_id] = None

        return self._model

    def compute_embeddings(self, texts: list[str]) -> list[list[float]]:
        """Compute dense embedding vectors for a batch of strings."""
        if not texts:
            return []

        model = self._get_sentence_transformer()
        if model is None:
            if os.getenv("FAST_EMBEDDING_FALLBACK") == "1":
                return [self._generate_deterministic_vector(t) for t in texts]
            raise RuntimeError(
                f"Embedding model {self.model_id!r} is unavailable; refusing to store "
                "synthetic vectors under the production model ID"
            ) from self._model_load_error

        try:
            raw_embeddings = model.encode(texts, normalize_embeddings=True)
            vectors = [[float(v) for v in emb] for emb in raw_embeddings]
        except Exception as exc:
            log.exception(
                "embedding_model_encode_failed",
                model=self.model_id,
                error_type=type(exc).__name__,
            )
            if os.getenv("FAST_EMBEDDING_FALLBACK") == "1":
                return [self._generate_deterministic_vector(t) for t in texts]
            raise RuntimeError(
                f"Embedding model {self.model_id!r} failed to generate document vectors"
            ) from exc

        if any(len(vector) != self.dim for vector in vectors):
            raise RuntimeError(
                f"Embedding model {self.model_id!r} returned a vector with an "
                f"unexpected dimension (expected {self.dim})"
            )
        return vectors

    def _generate_deterministic_vector(self, text: str) -> list[float]:
        """Generate a deterministic 1024-d unit vector from text sha256."""
        seed_hash = hashlib.sha256(f"{self.model_id}:{text}".encode()).digest()
        vec: list[float] = []
        for i in range(self.dim):
            # Mix hash bytes to create pseudo-continuous floats in [-1.0, 1.0]
            byte_val = seed_hash[(i * 7) % len(seed_hash)]
            val = math.sin((i + 1) * (byte_val + 1))
            vec.append(val)

        # L2 normalize
        norm = math.sqrt(sum(x * x for x in vec)) or 1.0
        return [round(x / norm, 6) for x in vec]


class EmbeddingBatcher:
    """
    Contextualized embedding batcher with two-tier lookup:
    1. Query persistent `embedding_cache` by chunk_hash.
    2. Compute embeddings only for cache misses.
    3. Bulk warm `embedding_cache` with newly computed vectors.
    """

    def __init__(
        self,
        model_id: str = DEFAULT_EMBEDDING_MODEL_ID,
        dim: int = DEFAULT_EMBEDDING_DIM,
        provider: EmbeddingModelProvider | None = None,
    ) -> None:
        self.model_id = model_id
        self.dim = dim
        self.provider = provider or EmbeddingModelProvider(model_id=model_id, dim=dim)

    @staticmethod
    def build_contextual_input(source_title: str, section_path: str | None, text: str) -> str:
        """Format contextualized embedding input string."""
        section = section_path if section_path else "General"
        return f"[Document: {source_title} | Section: {section}] {text.strip()}"

    def compute_chunk_hash(self, embedding_input: str) -> str:
        """Compute sha256 hash for embedding cache deduplication."""
        return hashlib.sha256(f"{self.model_id}:{embedding_input}".encode()).hexdigest()

    async def get_or_create_embeddings(
        self,
        db: AsyncSession,
        items: list[dict[str, Any]],
        source_title: str,
    ) -> dict[str, list[float]]:
        """
        Resolve embeddings for a batch of child chunk dicts.

        Args:
            db: Async SQLAlchemy database session.
            items: List of dicts with 'text', optional 'section_path', and optional 'chunk_hash'.
            source_title: Title of parent document.

        Returns:
            dict[str, list[float]]: Mapping of chunk_hash -> 1024-d float vector.
        """
        if not items:
            return {}

        # 1. Prepare embedding inputs and hashes
        prepared_items: list[tuple[str, str]] = []  # [(chunk_hash, embedding_input)]
        for item in items:
            text = item.get("text", "")
            sec = item.get("section_path")
            emb_input = item.get("embedding_input") or self.build_contextual_input(source_title, sec, text)
            chash = item.get("chunk_hash") or self.compute_chunk_hash(emb_input)
            item["chunk_hash"] = chash
            item["embedding_input"] = emb_input
            prepared_items.append((chash, emb_input))

        all_hashes = [p[0] for p in prepared_items]
        unique_hashes = list(dict.fromkeys(all_hashes))

        # 2. Check embedding_cache in database
        results_map: dict[str, list[float]] = {}
        stmt = select(EmbeddingCache.chunk_hash, EmbeddingCache.embedding).where(
            EmbeddingCache.chunk_hash.in_(unique_hashes),
            EmbeddingCache.embedding_model_id == self.model_id,
        )
        db_res = await db.execute(stmt)
        for row in db_res.all():
            chash, emb = row[0], row[1]
            # Convert vector to list of floats if needed
            if hasattr(emb, "tolist"):
                results_map[chash] = emb.tolist()
            elif isinstance(emb, (list, tuple)):
                results_map[chash] = [float(v) for v in emb]
            else:
                results_map[chash] = list(emb)

        cache_hits = len(results_map)
        missing_pairs = [p for p in prepared_items if p[0] not in results_map]
        record_embedding_cache("hit", cache_hits)
        record_embedding_cache("miss", len(missing_pairs))

        log.info(
            "embedding_cache_lookup",
            total_items=len(prepared_items),
            cache_hits=cache_hits,
            cache_misses=len(missing_pairs),
        )

        # 3. Compute missing embeddings via model provider
        if missing_pairs:
            # Deduplicate missing inputs by chunk_hash
            unique_missing: dict[str, str] = {}
            for chash, emb_in in missing_pairs:
                if chash not in unique_missing:
                    unique_missing[chash] = emb_in

            missing_hashes = list(unique_missing.keys())
            missing_texts = list(unique_missing.values())

            computed_vectors = self.provider.compute_embeddings(missing_texts)

            # 4. Save newly computed vectors to embedding_cache
            cache_records = [
                {
                    "chunk_hash": chash,
                    "embedding_model_id": self.model_id,
                    "embedding": vec,
                }
                for chash, vec in zip(missing_hashes, computed_vectors, strict=False)
            ]

            # Upsert into embedding_cache with savepoint isolation
            try:
                async with db.begin_nested():
                    insert_stmt = pg_insert(EmbeddingCache).values(cache_records)
                    upsert_stmt = insert_stmt.on_conflict_do_nothing(index_elements=["chunk_hash"])
                    await db.execute(upsert_stmt)
                    await db.flush()
            except Exception as exc:
                try:
                    async with db.begin_nested():
                        for rec in cache_records:
                            db.add(EmbeddingCache(**rec))
                        await db.flush()
                except Exception as inner_exc:
                    log.warning("embedding_cache_insert_skipped", error=str(inner_exc))

            for chash, vec in zip(missing_hashes, computed_vectors, strict=False):
                results_map[chash] = vec

        return results_map
