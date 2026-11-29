"""Filtered hybrid child-chunk retrieval using pgvector and ParadeDB BM25.

Vector search uses pgvector's iterative HNSW scan. Lexical search uses
ParadeDB's ``paradedb.boolean`` query so notebook/source constraints are pushed
into the BM25 index as well as enforced by ordinary SQL predicates. Candidate
lists are fused with Reciprocal Rank Fusion (RRF).
"""
from __future__ import annotations

import math
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import RowMapping, TextClause, bindparam, text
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


@dataclass(frozen=True, slots=True)
class RetrievalDiagnostics:
    """Counts from the candidate lists before and after rank fusion."""

    vector_results: int
    bm25_results: int
    merged_results: int
    unique_chunks: int


def _validate_search_options(
    query_embedding: list[float] | None,
    candidate_limit: int,
    limit: int,
    ef_search: int,
    rrf_k: int,
) -> None:
    if query_embedding is not None and len(query_embedding) != EMBEDDING_DIMENSION:
        raise ValueError(f"query_embedding must have {EMBEDDING_DIMENSION} dimensions")
    if query_embedding is not None and not all(math.isfinite(value) for value in query_embedding):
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
        query_embedding: list[float] | None,
        embedding_model_id: str,
        source_ids: list[uuid.UUID] | None = None,
        candidate_limit: int = 30,
        limit: int = 8,
        ef_search: int = 100,
        rrf_k: int = 60,
    ) -> list[RetrievedChunk]:
        chunks, _ = await self.search_with_diagnostics(
            session,
            notebook_id=notebook_id,
            query_text=query_text,
            query_embedding=query_embedding,
            embedding_model_id=embedding_model_id,
            source_ids=source_ids,
            candidate_limit=candidate_limit,
            limit=limit,
            ef_search=ef_search,
            rrf_k=rrf_k,
        )
        return chunks

    async def search_with_diagnostics(
        self,
        session: AsyncSession,
        *,
        notebook_id: uuid.UUID,
        query_text: str,
        query_embedding: list[float] | None,
        embedding_model_id: str,
        source_ids: list[uuid.UUID] | None = None,
        candidate_limit: int = 30,
        limit: int = 8,
        ef_search: int = 100,
        rrf_k: int = 60,
    ) -> tuple[list[RetrievedChunk], RetrievalDiagnostics]:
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
            return [], RetrievalDiagnostics(0, 0, 0, 0)

        vector_rows: Sequence[RowMapping] = ()
        if query_embedding is not None:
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
        chunks = [RetrievedChunk(**item) for item in ordered]
        diagnostics = RetrievalDiagnostics(
            vector_results=len(vector_rows),
            bm25_results=len(bm25_rows),
            merged_results=len(vector_rows) + len(bm25_rows),
            unique_chunks=len(fused),
        )
        return chunks, diagnostics

    async def search_representative(
        self,
        session: AsyncSession,
        *,
        notebook_id: uuid.UUID,
        source_ids: list[uuid.UUID] | None = None,
        limit: int = 8,
    ) -> list[RetrievedChunk]:
        chunks, _ = await self.search_representative_with_diagnostics(
            session,
            notebook_id=notebook_id,
            source_ids=source_ids,
            limit=limit,
        )
        return chunks

    async def search_representative_with_diagnostics(
        self,
        session: AsyncSession,
        *,
        notebook_id: uuid.UUID,
        source_ids: list[uuid.UUID] | None = None,
        limit: int = 8,
    ) -> tuple[list[RetrievedChunk], RetrievalDiagnostics]:
        """Select chunks distributed across the notebook's sources and pages."""
        if limit < 1:
            raise ValueError("limit must be positive")
        normalized_source_ids = (
            list(dict.fromkeys(source_ids)) if source_ids is not None else None
        )
        if normalized_source_ids == []:
            return [], RetrievalDiagnostics(0, 0, 0, 0)

        source_filter = (
            "AND source_id = ANY(CAST(:source_ids AS uuid[]))"
            if normalized_source_ids is not None
            else ""
        )
        statement = text(f"""
            WITH scoped_chunks AS (
                SELECT {_SELECT_FIELDS},
                       ordinal,
                       ntile(:sample_count) OVER (
                           PARTITION BY source_id ORDER BY ordinal
                       ) AS sample_bucket
                FROM child_chunks
                WHERE notebook_id = :notebook_id
                  {source_filter}
            ),
            bucketed_chunks AS (
                SELECT *,
                       row_number() OVER (
                           PARTITION BY source_id, sample_bucket ORDER BY ordinal
                       ) AS bucket_rank
                FROM scoped_chunks
            )
            SELECT {_SELECT_FIELDS}, sample_bucket
            FROM bucketed_chunks
            WHERE bucket_rank = 1
            ORDER BY sample_bucket, source_id
            LIMIT :limit
        """)
        rows = (
            await session.execute(
                statement,
                {
                    "notebook_id": notebook_id,
                    "source_ids": normalized_source_ids,
                    "sample_count": limit,
                    "limit": limit,
                },
            )
        ).mappings().all()
        chunks = [
            RetrievedChunk(
                **{
                    **{field: row[field] for field in (
                        "id", "parent_id", "source_id", "notebook_id", "text", "section_path",
                        "page_number", "bboxes", "char_start", "char_end", "timestamp_start",
                        "timestamp_end",
                    )},
                    "rrf_score": 1.0 / (60 + rank),
                    "vector_distance": None,
                    "bm25_score": None,
                    "vector_rank": None,
                    "bm25_rank": None,
                }
            )
            for rank, row in enumerate(rows, start=1)
        ]
        return chunks, RetrievalDiagnostics(
            vector_results=0,
            bm25_results=0,
            merged_results=len(rows),
            unique_chunks=len(rows),
        )

    @staticmethod
    def _vector_statement(source_ids: list[uuid.UUID] | None) -> TextClause:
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
    def _bm25_statement(source_ids: list[uuid.UUID] | None) -> TextClause:
        pushdown_terms = [
            "paradedb.term('notebook_id', CAST(:notebook_term AS text))",
            "paradedb.match(CAST('text' AS text), CAST(:query_text AS text))",
        ]
        source_filter = ""
        if source_ids is not None:
            pushdown_terms.insert(
                1,
                "paradedb.term_set(CAST('source_id' AS text), "
                "CAST(:source_terms AS text[]))",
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
        rows: Sequence[RowMapping],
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