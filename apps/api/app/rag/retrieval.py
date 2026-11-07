"""Filtered hybrid child-chunk retrieval using pgvector and ParadeDB BM25.

Vector search uses pgvector's iterative HNSW scan. Lexical search uses
ParadeDB's ``paradedb.boolean`` query so notebook/source constraints are pushed
into the BM25 index as well as enforced by ordinary SQL predicates. Candidate
lists are fused with Reciprocal Rank Fusion (RRF).
"""
from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

EMBEDDING_DIMENSION = 1024

_SELECT_FIELDS = """
    id,
    parent_id,
    source_id,
    notebook_id,
    section_path,
    text,
    page_number,
    bboxes,
    char_start,
    char_end,
    timestamp_start,
    timestamp_end
"""


@dataclass(frozen=True, slots=True)
class RetrievedChunk:
    """A child chunk and its hybrid retrieval diagnostics."""

    id: uuid.UUID
    parent_id: uuid.UUID
    source_id: uuid.UUID
    notebook_id: uuid.UUID
    text: str
    section_path: str | None
    page_number: int | None
    bboxes: list[dict[str, Any]] | None
    char_start: int | None
    char_end: int | None
    timestamp_start: float | None
    timestamp_end: float | None
    rrf_score: float
    vector_distance: float | None
    bm25_score: float | None
    vector_rank: int | None
    bm25_rank: int | None


def _validate_search_options(
    query_embedding: list[float], candidate_limit: int, limit: int, ef_search: int, rrf_k: int
) -> None:
    if len(query_embedding) != EMBEDDING_DIMENSION:
        raise ValueError(f"query_embedding must have {EMBEDDING_DIMENSION} dimensions")
    if not all(math.isfinite(value) for value in query_embedding):
        raise ValueError("query_embedding values must all be finite")
    if candidate_limit < 1 or limit < 1 or ef_search < 1 or rrf_k < 1:
        raise ValueError("candidate_limit, limit, ef_search, and rrf_k must be positive")


class HybridRetriever:
    """Search child chunks with filtered HNSW and ParadeDB BM25, then RRF-fuse.

    ``source_ids=None`` searches every source in the notebook. An empty source
    sequence explicitly requests no sources and returns an empty result without
    querying the database.
    """

    async def search(
        self,
        session: AsyncSession,
        *,
        notebook_id: uuid.UUID,
        query_text: str,
        query_embedding: list[float],
        embedding_model_id: str,
        source_ids: list[uuid.UUID] | None = None,
        candidate_limit: int = 30,
        limit: int = 8,
        ef_search: int = 100,
        rrf_k: int = 60,
    ) -> list[RetrievedChunk]:
        """Return the top ``limit`` chunks for a notebook-scoped query.

        Caller owns the session/transaction lifetime. ``set_config(..., true)``
        makes the HNSW options transaction-local, avoiding cross-request session
        setting leaks.
        """
        _validate_search_options(query_embedding, candidate_limit, limit, ef_search, rrf_k)
        if not query_text.strip():
            raise ValueError("query_text must not be empty")

        normalized_source_ids = (
            list(dict.fromkeys(source_ids)) if source_ids is not None else None
        )
        if normalized_source_ids == []:
            return []

        await session.execute(
            text("SELECT set_config('hnsw.iterative_scan', 'relaxed_order', true)")
        )
        await session.execute(
            text("SELECT set_config('hnsw.ef_search', :ef_search, true)"),
            {"ef_search": str(ef_search)},
        )

        vector_statement = self._vector_statement(normalized_source_ids)
        vector_statement = vector_statement.bindparams(
            bindparam("query_embedding", type_=Vector(EMBEDDING_DIMENSION))
        )
        vector_rows = (
            await session.execute(
                vector_statement,
                {
                    "notebook_id": notebook_id,
                    "source_ids": normalized_source_ids,
                    "embedding_model_id": embedding_model_id,
                    "query_embedding": query_embedding,
                    "candidate_limit": candidate_limit,
                },
            )
        ).mappings().all()

        bm25_statement = self._bm25_statement(normalized_source_ids)
        bm25_rows = (
            await session.execute(
                bm25_statement,
                {
                    "notebook_id": notebook_id,
                    "notebook_term": str(notebook_id),
                    "source_ids": normalized_source_ids,
                    "source_terms": [str(value) for value in normalized_source_ids]
                    if normalized_source_ids is not None
                    else None,
                    "query_text": query_text,
                    "candidate_limit": candidate_limit,
                },
            )
        ).mappings().all()

        fused: dict[uuid.UUID, dict[str, Any]] = {}
        self._add_ranked_rows(fused, vector_rows, "vector", rrf_k)
        self._add_ranked_rows(fused, bm25_rows, "bm25", rrf_k)

        ordered = sorted(
            fused.values(),
            key=lambda item: (-item["rrf_score"], str(item["id"])),
        )[:limit]
        return [RetrievedChunk(**item) for item in ordered]

    @staticmethod
    def _vector_statement(source_ids: list[uuid.UUID] | None):
        source_filter = (
            "AND source_id = ANY(CAST(:source_ids AS uuid[]))" if source_ids is not None else ""
        )
        return text(f"""
            SELECT {_SELECT_FIELDS},
                   embedding <=> :query_embedding AS vector_distance
            FROM child_chunks
            WHERE notebook_id = :notebook_id
              AND embedding_model_id = :embedding_model_id
              AND embedding IS NOT NULL
              {source_filter}
            ORDER BY embedding <=> :query_embedding
            LIMIT :candidate_limit
        """)

    @staticmethod
    def _bm25_statement(source_ids: list[uuid.UUID] | None):
        pushdown_terms = [
            "paradedb.term('notebook_id', CAST(:notebook_term AS text))",
            "paradedb.parse(CAST(:query_text AS text))",
        ]
        source_filter = ""
        if source_ids is not None:
            pushdown_terms.insert(
                1,
                "paradedb.term_set('source_id', CAST(:source_terms AS text[]))",
            )
            source_filter = "AND source_id = ANY(CAST(:source_ids AS uuid[]))"
        must_terms = ",\n                    ".join(pushdown_terms)
        return text(f"""
            SELECT {_SELECT_FIELDS}, paradedb.score(id) AS bm25_score
            FROM child_chunks
            WHERE id @@@ paradedb.boolean(must => ARRAY[
                    {must_terms}
                  ])
              AND notebook_id = :notebook_id
              {source_filter}
            ORDER BY bm25_score DESC
            LIMIT :candidate_limit
        """)

    @staticmethod
    def _add_ranked_rows(
        fused: dict[uuid.UUID, dict[str, Any]],
        rows: list[Any],
        rank_type: str,
        rrf_k: int,
    ) -> None:
        score_column = "vector_distance" if rank_type == "vector" else "bm25_score"
        rank_column = "vector_rank" if rank_type == "vector" else "bm25_rank"
        for rank, row in enumerate(rows, start=1):
            item = fused.get(row["id"])
            if item is None:
                item = {
                    field: row[field]
                    for field in (
                        "id", "parent_id", "source_id", "notebook_id", "text", "section_path",
                        "page_number", "bboxes", "char_start", "char_end", "timestamp_start",
                        "timestamp_end",
                    )
                }
                item.update(
                    rrf_score=0.0,
                    vector_distance=None,
                    bm25_score=None,
                    vector_rank=None,
                    bm25_rank=None,
                )
                fused[row["id"]] = item
            item[score_column] = float(row[score_column])
            item[rank_column] = rank
            item["rrf_score"] += 1.0 / (rrf_k + rank)