"""
worker/ingestion/chunker.py
===========================
Single-pass structure-aware parent-child chunker.

Invariants:
1. Hierarchy Preservation & Global Ordinals:
   - Consecutive blocks sharing the same `heading_path` are grouped into Parent Chunks
     (600 <= tokens <= 800) and assigned sequential global ordinals (0, 1, 2, ...).
   - Never orphans a section heading from its introductory paragraph.
2. Child Chunking & Sliding Overlap:
   - Subdivides each parent chunk into Child Chunks (150 <= tokens <= 200) with a 15%
     sliding sentence overlap and sequential global ordinals (0, 1, 2, ...).
3. Clean vs. Contextualized Representation:
   - `child_chunks.text`: clean unmodified text (for BM25, exact citation quotes).
   - `child_chunks.section_path`: " > ".join(heading_path).
   - `child_chunks.embedding_input`: f"[Document: {source_title} | Section: {section_path}] {text}"
   - `child_chunks.chunk_hash`: sha256(f"{model_id}:{embedding_input}")
4. Bounding Box Propagation:
   - Aggregates and normalizes bounding boxes from constitutive blocks:
     [{"page": page, "rect": [x0, y0, x1, y1]}]
"""
from __future__ import annotations

import hashlib
import re
import uuid
from dataclasses import dataclass, field
from typing import Any

from worker.ingestion.models import Block
from worker.ingestion.tokens import count_tokens


@dataclass
class ParentChunkData:
    """Relational model representation for a parent chunk (600–800 tokens)."""
    id: str
    ordinal: int
    text: str
    section_path: str
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    token_count: int
    blocks: list[Block] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "ordinal": self.ordinal,
            "text": self.text,
            "section_path": self.section_path,
            "heading_path": self.heading_path,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "token_count": self.token_count,
        }


@dataclass
class ChildChunkData:
    """Relational model representation for a child chunk (150–200 tokens)."""
    id: str
    parent_id: str
    ordinal: int
    text: str
    section_path: str
    page_number: int | None
    bboxes: list[dict[str, Any]]  # [{"page": int, "rect": [x0, y0, x1, y1]}]
    char_start: int | None
    char_end: int | None
    token_count: int
    chunk_hash: str
    embedding_input: str
    timestamp_start: float | None = None
    timestamp_end: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "parent_id": self.parent_id,
            "ordinal": self.ordinal,
            "text": self.text,
            "section_path": self.section_path,
            "page_number": self.page_number,
            "bboxes": self.bboxes,
            "char_start": self.char_start,
            "char_end": self.char_end,
            "timestamp_start": self.timestamp_start,
            "timestamp_end": self.timestamp_end,
            "token_count": self.token_count,
            "chunk_hash": self.chunk_hash,
            "embedding_input": self.embedding_input,
        }


def split_into_sentences(text: str) -> list[str]:
    """
    Split text into sentences while avoiding common abbreviation breaks.
    """
    if not text:
        return []

    # If it's a Markdown table or list-heavy text, preserve lines
    if "|" in text and "---" in text:
        lines = [line.strip() for line in text.split("\n") if line.strip()]
        return lines

    # Regular sentence split protecting common abbreviations
    # Replace known abbreviations temporarily
    protected = text
    abbrevs = [
        ("e.g.", "E_G_ABBREV"),
        ("i.e.", "I_E_ABBREV"),
        ("Fig.", "FIG_ABBREV"),
        ("al.", "AL_ABBREV"),
        ("Dr.", "DR_ABBREV"),
        ("vs.", "VS_ABBREV"),
        ("etc.", "ETC_ABBREV"),
    ]
    for orig, rep in abbrevs:
        protected = protected.replace(orig, rep)

    raw_sentences = re.split(r"(?<=[.!?])\s+", protected)
    sentences: list[str] = []

    for s in raw_sentences:
        restored = s.strip()
        for orig, rep in abbrevs:
            restored = restored.replace(rep, orig)
        if restored:
            sentences.append(restored)

    return sentences if sentences else [text]


class StructureAwareChunker:
    """Single-pass structure-aware parent-child chunker."""

    def __init__(
        self,
        min_parent_tokens: int = 600,
        max_parent_tokens: int = 800,
        min_child_tokens: int = 150,
        max_child_tokens: int = 200,
        overlap_ratio: float = 0.15,
        embedding_model_id: str = "BAAI/bge-m3",
    ) -> None:
        self.min_parent_tokens = min_parent_tokens
        self.max_parent_tokens = max_parent_tokens
        self.min_child_tokens = min_child_tokens
        self.max_child_tokens = max_child_tokens
        self.overlap_ratio = overlap_ratio
        self.embedding_model_id = embedding_model_id

    def chunk(
        self,
        blocks: list[Block],
        source_title: str = "Untitled Document",
    ) -> tuple[list[ParentChunkData], list[ChildChunkData]]:
        """
        Execute single-pass parent-child chunking over document blocks.

        Returns:
            (parent_chunks, child_chunks): Ready for database insertion.
        """
        if not blocks:
            return [], []

        # 1. Group blocks into parent chunks
        parent_chunks = self._build_parent_chunks(blocks)

        # 2. Subdivide parent chunks into child chunks
        child_chunks: list[ChildChunkData] = []
        global_child_ordinal = 0

        for parent in parent_chunks:
            children = self._build_child_chunks(
                parent=parent,
                source_title=source_title,
                start_child_ordinal=global_child_ordinal,
            )
            child_chunks.extend(children)
            global_child_ordinal += len(children)

        return parent_chunks, child_chunks

    def _build_parent_chunks(self, blocks: list[Block]) -> list[ParentChunkData]:
        """Group blocks sharing heading hierarchy into 600–800 token parent chunks."""
        parents: list[ParentChunkData] = []
        current_blocks: list[Block] = []
        current_tokens = 0
        current_heading_path: list[str] = []
        global_parent_ordinal = 0

        i = 0
        total_blocks = len(blocks)

        while i < total_blocks:
            block = blocks[i]
            block_tokens = count_tokens(block.text)

            # Check if block alone exceeds max parent budget (e.g. huge text block)
            if block_tokens > self.max_parent_tokens:
                # Flush current accumulated blocks if any
                if current_blocks:
                    parent = self._finalize_parent_chunk(
                        ordinal=global_parent_ordinal,
                        blocks=current_blocks,
                        heading_path=current_heading_path,
                    )
                    parents.append(parent)
                    global_parent_ordinal += 1
                    current_blocks = []
                    current_tokens = 0

                # Treat this large block as its own parent chunk
                parent = self._finalize_parent_chunk(
                    ordinal=global_parent_ordinal,
                    blocks=[block],
                    heading_path=block.heading_path,
                )
                parents.append(parent)
                global_parent_ordinal += 1
                i += 1
                continue

            # Heading path changed significantly or adding exceeds budget
            heading_changed = (
                current_blocks and block.heading_path != current_heading_path
            )
            budget_exceeded = (current_tokens + block_tokens > self.max_parent_tokens)

            # Anti-orphan check: If current_blocks ends with a heading, do NOT flush yet!
            ends_with_heading = current_blocks and current_blocks[-1].kind == "heading"

            if (heading_changed or budget_exceeded) and not ends_with_heading:
                # If we have reached minimum parent threshold or section changed, flush
                if current_tokens >= self.min_parent_tokens or heading_changed:
                    parent = self._finalize_parent_chunk(
                        ordinal=global_parent_ordinal,
                        blocks=current_blocks,
                        heading_path=current_heading_path,
                    )
                    parents.append(parent)
                    global_parent_ordinal += 1
                    current_blocks = []
                    current_tokens = 0

            # If current_blocks is empty and this block is a heading, check if it would be orphaned
            if not current_blocks:
                current_heading_path = list(block.heading_path)

            current_blocks.append(block)
            current_tokens += block_tokens
            i += 1

        # Flush any remaining blocks
        if current_blocks:
            parent = self._finalize_parent_chunk(
                ordinal=global_parent_ordinal,
                blocks=current_blocks,
                heading_path=current_heading_path,
            )
            parents.append(parent)

        return parents

    def _finalize_parent_chunk(
        self,
        ordinal: int,
        blocks: list[Block],
        heading_path: list[str],
    ) -> ParentChunkData:
        """Construct ParentChunkData from accumulated blocks."""
        combined_text = "\n\n".join(b.text.strip() for b in blocks if b.text.strip())
        section_path = " > ".join(heading_path) if heading_path else ""

        pages = [b.page for b in blocks if b.page is not None]
        page_start = min(pages) if pages else None
        page_end = max(pages) if pages else None
        token_count = count_tokens(combined_text)

        return ParentChunkData(
            id=str(uuid.uuid4()),
            ordinal=ordinal,
            text=combined_text,
            section_path=section_path,
            heading_path=heading_path,
            page_start=page_start,
            page_end=page_end,
            token_count=token_count,
            blocks=blocks,
        )

    def _build_child_chunks(
        self,
        parent: ParentChunkData,
        source_title: str,
        start_child_ordinal: int,
    ) -> list[ChildChunkData]:
        """
        Subdivide a parent chunk into child chunks (150–200 tokens) with 15% sliding overlap.
        """
        sentences = split_into_sentences(parent.text)
        if not sentences:
            return []

        # If parent total tokens is already within child range, emit single child
        if parent.token_count <= self.max_child_tokens:
            return [
                self._create_child_chunk(
                    parent=parent,
                    ordinal=start_child_ordinal,
                    child_text=parent.text,
                    source_title=source_title,
                )
            ]

        # Sentence windowing
        sentence_tokens = [count_tokens(s) for s in sentences]
        child_chunks: list[ChildChunkData] = []
        curr_ordinal = start_child_ordinal

        start_idx = 0
        total_sentences = len(sentences)

        while start_idx < total_sentences:
            accum_tokens = 0
            end_idx = start_idx

            while end_idx < total_sentences:
                st = sentence_tokens[end_idx]
                if accum_tokens + st > self.max_child_tokens and accum_tokens >= self.min_child_tokens:
                    break
                accum_tokens += st
                end_idx += 1

            # Ensure at least one sentence is included
            if end_idx == start_idx:
                end_idx = start_idx + 1

            # Join sentences for clean child text
            child_text = " ".join(sentences[start_idx:end_idx]).strip()

            child = self._create_child_chunk(
                parent=parent,
                ordinal=curr_ordinal,
                child_text=child_text,
                source_title=source_title,
            )
            child_chunks.append(child)
            curr_ordinal += 1

            if end_idx >= total_sentences:
                break

            # Calculate 15% sliding overlap in sentences (at least 1 sentence)
            window_size = end_idx - start_idx
            overlap_sentences = max(1, int(round(window_size * self.overlap_ratio)))
            next_start = end_idx - overlap_sentences
            if next_start <= start_idx:
                next_start = start_idx + 1
            start_idx = next_start

        return child_chunks

    def _create_child_chunk(
        self,
        parent: ParentChunkData,
        ordinal: int,
        child_text: str,
        source_title: str,
    ) -> ChildChunkData:
        """Create a single ChildChunkData with exact bounding box propagation and hash."""
        child_tokens = count_tokens(child_text)

        # Map constitutive block bounding boxes and locators
        bboxes: list[dict[str, Any]] = []
        matched_pages: list[int] = []
        char_starts: list[int] = []
        char_ends: list[int] = []
        time_starts: list[float] = []
        time_ends: list[float] = []

        for b in parent.blocks:
            # Check if block text has any overlap with child_text
            # or if child text contains a prefix of the block
            b_clean = b.text.strip()
            if not b_clean:
                continue

            # Check overlap between block and child text
            is_constitutive = (
                b_clean in child_text
                or child_text in b_clean
                or any(w in child_text for w in b_clean.split()[:4])
            )

            if is_constitutive:
                if b.page is not None and b.bbox is not None:
                    bbox_entry = {"page": b.page, "rect": list(b.bbox)}
                    if bbox_entry not in bboxes:
                        bboxes.append(bbox_entry)
                        matched_pages.append(b.page)

                if b.char_span:
                    char_starts.append(b.char_span[0])
                    char_ends.append(b.char_span[1])

                if b.time_span:
                    time_starts.append(b.time_span[0])
                    time_ends.append(b.time_span[1])

        # Primary page number
        page_number = matched_pages[0] if matched_pages else parent.page_start
        char_start = min(char_starts) if char_starts else None
        char_end = max(char_ends) if char_ends else None
        timestamp_start = round(min(time_starts), 2) if time_starts else None
        timestamp_end = round(max(time_ends), 2) if time_ends else None

        # Contextualized embedding input:
        # f"[Document: {source_title} | Section: {section_path}] {child.text}"
        section_str = parent.section_path if parent.section_path else "General"
        embedding_input = f"[Document: {source_title} | Section: {section_str}] {child_text}"
        chunk_hash = hashlib.sha256(
            f"{self.embedding_model_id}:{embedding_input}".encode()
        ).hexdigest()

        return ChildChunkData(
            id=str(uuid.uuid4()),
            parent_id=parent.id,
            ordinal=ordinal,
            text=child_text,
            section_path=parent.section_path,
            page_number=page_number,
            bboxes=bboxes,
            char_start=char_start,
            char_end=char_end,
            timestamp_start=timestamp_start,
            timestamp_end=timestamp_end,
            token_count=child_tokens,
            chunk_hash=chunk_hash,
            embedding_input=embedding_input,
        )

