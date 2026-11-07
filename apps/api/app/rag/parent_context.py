"""Parent chunk deduplication and sibling child preloading for grounded generation.

Maps top reranked child chunks back to their distinct parent sections [1]..[k],
preserving rank order while deduplicating siblings. Preloads all child chunks
belonging to those k parents into an in-memory `parent_to_children: dict[int, list[...]]`
lookup map for instant sentence-level sub-alignment by the citation verifier.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.rag.reranker import RerankedChunk


@dataclass(frozen=True, slots=True)
class SiblingChildChunk:
    """Preloaded sibling child chunk used for sentence sub-alignment."""

    id: uuid.UUID
    parent_id: uuid.UUID
    source_id: uuid.UUID
    notebook_id: uuid.UUID
    ordinal: int
    text: str
    section_path: str | None
    page_number: int | None
    bboxes: list[dict[str, Any]] | None
    char_start: int | None
    char_end: int | None
    timestamp_start: float | None
    timestamp_end: float | None


@dataclass(frozen=True, slots=True)
class ParentContext:
    """Distinct parent chunk context block labeled with citation index [1]..[k]."""

    citation_index: int  # 1-based index: [1], [2], ..., [k]
    parent_id: uuid.UUID
    source_id: uuid.UUID
    notebook_id: uuid.UUID
    source_title: str
    section_path: str | None
    text: str
    page_start: int | None
    page_end: int | None
    token_count: int
    best_rerank_score: float
    primary_child_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class PreloadedContext:
    """Deduplicated parent contexts and fast preloaded child chunk lookup maps."""

    parents: list[ParentContext]
    parent_to_children: dict[int, list[SiblingChildChunk]]
    child_to_parent_index: dict[uuid.UUID, int]
    parent_id_to_citation_index: dict[uuid.UUID, int]


async def preload_parent_context(
    session: AsyncSession,
    reranked_chunks: list[RerankedChunk],
) -> PreloadedContext:
    """Deduplicate top child chunks by parent and preload all sibling child chunks.

    Returns:
        PreloadedContext containing:
        - `parents`: ordered list of unique parent contexts labeled [1]..[k].
        - `parent_to_children`: map from citation index (1..k) to all sibling
          child chunks belonging to that parent, ordered by ordinal.
        - `child_to_parent_index`: lookup from child chunk UUID to citation index.
        - `parent_id_to_citation_index`: lookup from parent UUID to citation index.
    """
    if not reranked_chunks:
        return PreloadedContext(
            parents=[],
            parent_to_children={},
            child_to_parent_index={},
            parent_id_to_citation_index={},
        )

    # 1. Deduplicate by parent_id, preserving rank order of top child chunk
    seen_parents: set[uuid.UUID] = set()
    deduped_candidates: list[tuple[uuid.UUID, uuid.UUID, float]] = []

    for item in reranked_chunks:
        parent_id = item.chunk.parent_id
        if parent_id not in seen_parents:
            seen_parents.add(parent_id)
            deduped_candidates.append((parent_id, item.chunk.id, item.rerank_score))

    parent_ids = [pid for pid, _, _ in deduped_candidates]
    parent_rank_info = {
        pid: (idx + 1, child_id, score)
        for idx, (pid, child_id, score) in enumerate(deduped_candidates)
    }

    is_sqlite = False
    try:
        bind = session.get_bind()
        if bind and bind.dialect.name == "sqlite":
            is_sqlite = True
    except Exception:
        pass

    p_params = (
        [pid.hex for pid in parent_ids] + [str(pid) for pid in parent_ids]
        if is_sqlite
        else parent_ids
    )

    # 2. Fetch parent chunks with source title
    if is_sqlite:
        parent_stmt = text("""
            SELECT p.id,
                   p.source_id,
                   p.notebook_id,
                   p.ordinal,
                   p.text,
                   p.section_path,
                   p.page_start,
                   p.page_end,
                   p.token_count,
                   s.title AS source_title
            FROM parent_chunks p
            JOIN sources s ON s.id = p.source_id
            WHERE p.id IN :parent_ids
        """).bindparams(bindparam("parent_ids", expanding=True))
    else:
        parent_stmt = text("""
            SELECT p.id,
                   p.source_id,
                   p.notebook_id,
                   p.ordinal,
                   p.text,
                   p.section_path,
                   p.page_start,
                   p.page_end,
                   p.token_count,
                   s.title AS source_title
            FROM parent_chunks p
            JOIN sources s ON s.id = p.source_id
            WHERE p.id = ANY(CAST(:parent_ids AS uuid[]))
        """)
    parent_rows = (
        await session.execute(parent_stmt, {"parent_ids": p_params})
    ).mappings().all()

    parent_row_by_id = {uuid.UUID(str(row["id"])): row for row in parent_rows}

    # 3. Fetch all sibling child chunks for these parents, ordered by ordinal
    if is_sqlite:
        child_stmt = text("""
            SELECT id,
                   parent_id,
                   source_id,
                   notebook_id,
                   ordinal,
                   text,
                   section_path,
                   page_number,
                   bboxes,
                   char_start,
                   char_end,
                   timestamp_start,
                   timestamp_end
            FROM child_chunks
            WHERE parent_id IN :parent_ids
            ORDER BY parent_id, ordinal ASC
        """).bindparams(bindparam("parent_ids", expanding=True))
    else:
        child_stmt = text("""
            SELECT id,
                   parent_id,
                   source_id,
                   notebook_id,
                   ordinal,
                   text,
                   section_path,
                   page_number,
                   bboxes,
                   char_start,
                   char_end,
                   timestamp_start,
                   timestamp_end
            FROM child_chunks
            WHERE parent_id = ANY(CAST(:parent_ids AS uuid[]))
            ORDER BY parent_id, ordinal ASC
        """)
    child_rows = (
        await session.execute(child_stmt, {"parent_ids": p_params})
    ).mappings().all()

    # 4. Construct ParentContext list in deduplicated rank order
    parents: list[ParentContext] = []
    parent_id_to_citation_index: dict[uuid.UUID, int] = {}

    for pid in parent_ids:
        row = parent_row_by_id.get(pid)
        if not row:
            continue
        citation_index, primary_child_id, best_score = parent_rank_info[pid]
        parent_id_to_citation_index[pid] = citation_index
        parents.append(
            ParentContext(
                citation_index=citation_index,
                parent_id=row["id"],
                source_id=row["source_id"],
                notebook_id=row["notebook_id"],
                source_title=row["source_title"],
                section_path=row["section_path"],
                text=row["text"],
                page_start=row["page_start"],
                page_end=row["page_end"],
                token_count=row["token_count"],
                best_rerank_score=best_score,
                primary_child_id=primary_child_id,
            )
        )

    # 5. Group preloaded sibling child chunks by citation index
    parent_to_children: dict[int, list[SiblingChildChunk]] = {
        p.citation_index: [] for p in parents
    }
    child_to_parent_index: dict[uuid.UUID, int] = {}

    for ch in child_rows:
        pid = ch["parent_id"]
        c_index = parent_id_to_citation_index.get(pid)
        if c_index is None:
            continue
        sibling = SiblingChildChunk(
            id=ch["id"],
            parent_id=ch["parent_id"],
            source_id=ch["source_id"],
            notebook_id=ch["notebook_id"],
            ordinal=ch["ordinal"],
            text=ch["text"],
            section_path=ch["section_path"],
            page_number=ch["page_number"],
            bboxes=ch["bboxes"],
            char_start=ch["char_start"],
            char_end=ch["char_end"],
            timestamp_start=ch["timestamp_start"],
            timestamp_end=ch["timestamp_end"],
        )
        parent_to_children[c_index].append(sibling)
        child_to_parent_index[sibling.id] = c_index

    return PreloadedContext(
        parents=parents,
        parent_to_children=parent_to_children,
        child_to_parent_index=child_to_parent_index,
        parent_id_to_citation_index=parent_id_to_citation_index,
    )
