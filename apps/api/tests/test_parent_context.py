"""Unit coverage for parent chunk deduplication and sibling preloading."""
from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.rag.parent_context import preload_parent_context
from app.rag.reranker import RerankedChunk
from app.rag.retrieval import RetrievedChunk


def _make_reranked(parent_id: uuid.UUID, score: float) -> RerankedChunk:
    chunk = RetrievedChunk(
        id=uuid.uuid4(),
        parent_id=parent_id,
        source_id=uuid.uuid4(),
        notebook_id=uuid.uuid4(),
        text="Child text",
        section_path="Section A",
        page_number=1,
        bboxes=[{"x": 0.1, "y": 0.1}],
        char_start=0,
        char_end=50,
        timestamp_start=None,
        timestamp_end=None,
        rrf_score=0.03,
        vector_distance=0.2,
        bm25_score=10.0,
        vector_rank=1,
        bm25_rank=1,
    )
    return RerankedChunk(chunk=chunk, rerank_score=score, rerank_rank=1)


class _Mappings:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def all(self) -> list[dict[str, Any]]:
        return self._rows


class _Result:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def mappings(self) -> _Mappings:
        return _Mappings(self._rows)


class _MockParentSession:
    def __init__(
        self,
        parent_rows: list[dict[str, Any]],
        child_rows: list[dict[str, Any]],
    ) -> None:
        self.parent_rows = parent_rows
        self.child_rows = child_rows
        self.calls: list[str] = []

    async def execute(self, statement: Any, params: dict[str, Any] | None = None) -> _Result:
        sql = str(statement)
        self.calls.append(sql)
        if "FROM parent_chunks" in sql:
            return _Result(self.parent_rows)
        if "FROM child_chunks" in sql:
            return _Result(self.child_rows)
        raise AssertionError(f"Unexpected query: {sql}")


@pytest.mark.asyncio
async def test_parent_deduplication_and_preloading() -> None:
    parent1_id = uuid.uuid4()
    parent2_id = uuid.uuid4()
    source1_id = uuid.uuid4()
    notebook_id = uuid.uuid4()

    # Two child chunks from parent1 (ranks 1 and 3), one child chunk from parent2 (rank 2)
    c1 = _make_reranked(parent1_id, score=0.90)
    c2 = _make_reranked(parent2_id, score=0.80)
    c3 = _make_reranked(parent1_id, score=0.70)  # Sibling of c1, should be deduplicated

    parent_rows = [
        {
            "id": parent1_id,
            "source_id": source1_id,
            "notebook_id": notebook_id,
            "ordinal": 0,
            "text": "Parent 1 full text context block",
            "section_path": "Chapter 1 > Overview",
            "page_start": 1,
            "page_end": 2,
            "token_count": 650,
            "source_title": "Document 1",
        },
        {
            "id": parent2_id,
            "source_id": source1_id,
            "notebook_id": notebook_id,
            "ordinal": 1,
            "text": "Parent 2 full text context block",
            "section_path": "Chapter 2 > Methodology",
            "page_start": 3,
            "page_end": 4,
            "token_count": 720,
            "source_title": "Document 1",
        },
    ]

    child1_1_id = uuid.uuid4()
    child1_2_id = uuid.uuid4()
    child2_1_id = uuid.uuid4()

    child_rows = [
        {
            "id": child1_1_id,
            "parent_id": parent1_id,
            "source_id": source1_id,
            "notebook_id": notebook_id,
            "ordinal": 0,
            "text": "Parent 1 Child 0",
            "section_path": "Chapter 1",
            "page_number": 1,
            "bboxes": [{"x": 10, "y": 20}],
            "char_start": 0,
            "char_end": 100,
            "timestamp_start": None,
            "timestamp_end": None,
        },
        {
            "id": child1_2_id,
            "parent_id": parent1_id,
            "source_id": source1_id,
            "notebook_id": notebook_id,
            "ordinal": 1,
            "text": "Parent 1 Child 1",
            "section_path": "Chapter 1",
            "page_number": 1,
            "bboxes": [{"x": 10, "y": 80}],
            "char_start": 101,
            "char_end": 220,
            "timestamp_start": None,
            "timestamp_end": None,
        },
        {
            "id": child2_1_id,
            "parent_id": parent2_id,
            "source_id": source1_id,
            "notebook_id": notebook_id,
            "ordinal": 0,
            "text": "Parent 2 Child 0",
            "section_path": "Chapter 2",
            "page_number": 3,
            "bboxes": [{"x": 15, "y": 30}],
            "char_start": 0,
            "char_end": 150,
            "timestamp_start": None,
            "timestamp_end": None,
        },
    ]

    session = _MockParentSession(parent_rows, child_rows)
    result = await preload_parent_context(session, [c1, c2, c3])  # type: ignore[arg-type]

    # Only 2 distinct parents, labeled [1] and [2]
    assert len(result.parents) == 2
    assert result.parents[0].citation_index == 1
    assert result.parents[0].parent_id == parent1_id
    assert result.parents[0].best_rerank_score == 0.90
    assert result.parents[0].primary_child_id == c1.chunk.id

    assert result.parents[1].citation_index == 2
    assert result.parents[1].parent_id == parent2_id
    assert result.parents[1].best_rerank_score == 0.80
    assert result.parents[1].primary_child_id == c2.chunk.id

    # Sibling children correctly mapped to citation index 1 and 2
    assert len(result.parent_to_children[1]) == 2
    assert result.parent_to_children[1][0].id == child1_1_id
    assert result.parent_to_children[1][1].id == child1_2_id

    assert len(result.parent_to_children[2]) == 1
    assert result.parent_to_children[2][0].id == child2_1_id

    # Child to parent citation index lookup
    assert result.child_to_parent_index[child1_1_id] == 1
    assert result.child_to_parent_index[child1_2_id] == 1
    assert result.child_to_parent_index[child2_1_id] == 2


@pytest.mark.asyncio
async def test_empty_candidates_returns_empty_context() -> None:
    session = _MockParentSession([], [])
    result = await preload_parent_context(session, [])  # type: ignore[arg-type]
    assert result.parents == []
    assert result.parent_to_children == {}
    assert session.calls == []
