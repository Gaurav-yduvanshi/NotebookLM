"""Unit coverage for filtered vector/BM25 retrieval and RRF fusion."""
from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.rag.retrieval import EMBEDDING_DIMENSION, HybridRetriever, RetrievalDiagnostics


def _row(chunk_id: uuid.UUID, **overrides: Any) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": chunk_id,
        "parent_id": uuid.uuid4(),
        "source_id": uuid.uuid4(),
        "notebook_id": uuid.uuid4(),
        "section_path": "Methods",
        "text": f"chunk {chunk_id}",
        "page_number": 2,
        "bboxes": None,
        "char_start": None,
        "char_end": None,
        "timestamp_start": None,
        "timestamp_end": None,
    }
    row.update(overrides)
    return row


class _Mappings:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class _Result:
    def __init__(self, rows: list[dict[str, Any]] | None = None) -> None:
        self._rows = rows or []

    def mappings(self) -> _Mappings:
        return _Mappings(self._rows)


class _RecordingSession:
    def __init__(self, vector_rows: list[dict[str, Any]], bm25_rows: list[dict[str, Any]]) -> None:
        self.vector_rows = vector_rows
        self.bm25_rows = bm25_rows
        self.calls: list[tuple[str, dict[str, Any]]] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        bound = params or {}
        self.calls.append((sql, bound))
        if "set_config" in sql:
            return _Result()
        if "vector_distance" in sql:
            return _Result(self.vector_rows)
        if "bm25_score" in sql:
            return _Result(self.bm25_rows)
        raise AssertionError(f"Unexpected SQL: {sql}")


@pytest.mark.asyncio
async def test_search_applies_filters_and_fuses_rankings() -> None:
    notebook_id = uuid.uuid4()
    source_id = uuid.uuid4()
    shared_id, vector_only_id, bm25_only_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    shared = _row(shared_id, notebook_id=notebook_id, source_id=source_id, vector_distance=0.1)
    vector_only = _row(
        vector_only_id, notebook_id=notebook_id, source_id=source_id, vector_distance=0.2
    )
    bm25_shared = {**shared, "bm25_score": 8.0}
    bm25_only = _row(bm25_only_id, notebook_id=notebook_id, source_id=source_id, bm25_score=5.0)
    session = _RecordingSession([shared, vector_only], [bm25_shared, bm25_only])

    results, diagnostics = await HybridRetriever().search_with_diagnostics(
        session,  # type: ignore[arg-type]
        notebook_id=notebook_id,
        query_text="water quality",
        query_embedding=[0.0] * EMBEDDING_DIMENSION,
        embedding_model_id="test-embedding-model",
        source_ids=[source_id],
        candidate_limit=10,
        limit=3,
    )

    assert results[0].id == shared_id
    assert {item.id for item in results[1:]} == {vector_only_id, bm25_only_id}
    assert results[0].vector_rank == 1
    assert results[0].bm25_rank == 1
    assert results[0].rrf_score == pytest.approx(2 / 61)
    assert results[1].rrf_score == pytest.approx(1 / 62)
    assert results[2].rrf_score == pytest.approx(1 / 62)
    assert diagnostics == RetrievalDiagnostics(
        vector_results=2,
        bm25_results=2,
        merged_results=4,
        unique_chunks=3,
    )

    hnsw_config = [sql for sql, _ in session.calls if "set_config" in sql]
    assert len(hnsw_config) == 2
    assert "hnsw.iterative_scan" in hnsw_config[0]
    assert "relaxed_order" in hnsw_config[0]
    assert "hnsw.ef_search" in hnsw_config[1]

    vector_sql, vector_params = next(
        (sql, params) for sql, params in session.calls if "vector_distance" in sql
    )
    assert "embedding_model_id = :embedding_model_id" in vector_sql
    assert "source_id = ANY(CAST(:source_ids AS uuid[]))" in vector_sql
    assert "ORDER BY embedding <=> :query_embedding" in vector_sql
    assert vector_params["source_ids"] == [source_id]

    bm25_sql, bm25_params = next(
        (sql, params) for sql, params in session.calls if "bm25_score" in sql
    )
    assert "id @@@ paradedb.boolean(must => ARRAY[" in bm25_sql
    assert "paradedb.term('notebook_id', CAST(:notebook_term AS text))" in bm25_sql
    assert (
        "paradedb.term_set(CAST('source_id' AS text), CAST(:source_terms AS text[]))"
        in bm25_sql
    )
    assert (
        "paradedb.match(CAST('text' AS text), CAST(:query_text AS text))"
        in bm25_sql
    )
    assert "source_id = ANY(CAST(:source_ids AS uuid[]))" in bm25_sql
    assert bm25_params["notebook_term"] == str(notebook_id)
    assert bm25_params["source_terms"] == [str(source_id)]


@pytest.mark.asyncio
async def test_unrestricted_search_omits_source_filter() -> None:
    session = _RecordingSession([], [])

    assert await HybridRetriever().search(
        session,  # type: ignore[arg-type]
        notebook_id=uuid.uuid4(),
        query_text="a query",
        query_embedding=[0.0] * EMBEDDING_DIMENSION,
        embedding_model_id="model",
    ) == []

    vector_sql = next(sql for sql, _ in session.calls if "vector_distance" in sql)
    bm25_sql = next(sql for sql, _ in session.calls if "bm25_score" in sql)
    assert "source_id = ANY" not in vector_sql
    assert "term_set('source_id'" not in bm25_sql


@pytest.mark.asyncio
async def test_bm25_fallback_skips_vector_search() -> None:
    notebook_id = uuid.uuid4()
    bm25_chunk = _row(
        uuid.uuid4(),
        notebook_id=notebook_id,
        bm25_score=4.5,
    )
    session = _RecordingSession([], [bm25_chunk])

    results, diagnostics = await HybridRetriever().search_with_diagnostics(
        session,  # type: ignore[arg-type]
        notebook_id=notebook_id,
        query_text="breadth first search",
        query_embedding=None,
        embedding_model_id="BAAI/bge-m3",
    )

    assert len(results) == 1
    assert results[0].bm25_score == 4.5
    assert diagnostics.vector_results == 0
    assert diagnostics.bm25_results == 1
    assert diagnostics.unique_chunks == 1
    assert not any("vector_distance" in sql or "hnsw." in sql for sql, _ in session.calls)


@pytest.mark.asyncio
async def test_representative_search_is_source_filtered_and_spread() -> None:
    notebook_id = uuid.uuid4()
    source_id = uuid.uuid4()
    first = _row(
        uuid.uuid4(),
        notebook_id=notebook_id,
        source_id=source_id,
        vector_distance=None,
        bm25_score=None,
    )
    second = _row(
        uuid.uuid4(),
        notebook_id=notebook_id,
        source_id=source_id,
        vector_distance=None,
        bm25_score=None,
    )

    class _RepresentativeSession(_RecordingSession):
        async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
            sql = str(statement)
            self.calls.append((sql, params or {}))
            if "sample_bucket" in sql:
                return _Result([first, second])
            raise AssertionError(f"Unexpected SQL: {sql}")

    session = _RepresentativeSession([], [])
    chunks, diagnostics = await HybridRetriever().search_representative_with_diagnostics(
        session,  # type: ignore[arg-type]
        notebook_id=notebook_id,
        source_ids=[source_id],
        limit=2,
    )

    assert [chunk.id for chunk in chunks] == [first["id"], second["id"]]
    assert diagnostics.merged_results == diagnostics.unique_chunks == 2
    sql, params = session.calls[0]
    assert "ntile(:sample_count)" in sql
    assert "source_id = ANY(CAST(:source_ids AS uuid[]))" in sql
    assert params["notebook_id"] == notebook_id
    assert params["source_ids"] == [source_id]


@pytest.mark.asyncio
async def test_empty_source_selection_returns_without_database_calls() -> None:
    session = _RecordingSession([], [])

    results = await HybridRetriever().search(
        session,  # type: ignore[arg-type]
        notebook_id=uuid.uuid4(),
        query_text="a query",
        query_embedding=[0.0] * EMBEDDING_DIMENSION,
        embedding_model_id="model",
        source_ids=[],
    )

    assert results == []
    assert session.calls == []


@pytest.mark.asyncio
async def test_invalid_embedding_and_limits_are_rejected_before_query() -> None:
    session = _RecordingSession([], [])
    retriever = HybridRetriever()
    common = {
        "notebook_id": uuid.uuid4(),
        "query_text": "a query",
        "embedding_model_id": "model",
    }

    with pytest.raises(ValueError, match="1024 dimensions"):
        await retriever.search(
            session,  # type: ignore[arg-type]
            query_embedding=[0.0],
            **common,
        )
    with pytest.raises(ValueError, match="must be positive"):
        await retriever.search(
            session,  # type: ignore[arg-type]
            query_embedding=[0.0] * EMBEDDING_DIMENSION,
            candidate_limit=0,
            **common,
        )
    with pytest.raises(ValueError, match="query_text must not be empty"):
        await retriever.search(
            session,  # type: ignore[arg-type]
            notebook_id=uuid.uuid4(),
            query_text="   ",
            query_embedding=[0.0] * EMBEDDING_DIMENSION,
            embedding_model_id="model",
        )
    with pytest.raises(ValueError, match="finite"):
        await retriever.search(
            session,  # type: ignore[arg-type]
            notebook_id=uuid.uuid4(),
            query_text="query",
            query_embedding=[float("nan")] * EMBEDDING_DIMENSION,
            embedding_model_id="model",
        )
    assert session.calls == []



@pytest.mark.asyncio
async def test_duplicate_source_ids_are_deduplicated() -> None:
    session = _RecordingSession([], [])
    source_id = uuid.uuid4()
    await HybridRetriever().search(
        session,  # type: ignore[arg-type]
        notebook_id=uuid.uuid4(),
        query_text="query",
        query_embedding=[0.0] * EMBEDDING_DIMENSION,
        embedding_model_id="model",
        source_ids=[source_id, source_id],
    )
    vector_params = next(
        params for sql, params in session.calls if "vector_distance" in sql
    )
    assert vector_params["source_ids"] == [source_id]