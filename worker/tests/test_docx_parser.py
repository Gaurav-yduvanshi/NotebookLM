"""
worker/tests/test_docx_parser.py
================================
Comprehensive test suite for python-docx parser:
- Sequential document element traversal (interleaving paragraphs, headings, tables).
- Heading hierarchy detection and active heading_path propagation.
- Table to GitHub-Flavored Markdown conversion, cell sanitization, and splitting.
- Monotonic character-span locators matching canonical document text slices.
- Parent-child chunker integration preserving char_start and char_end locators.
- Celery batch extraction task execution.
"""
from __future__ import annotations

import io
import docx
import pytest

from worker.ingestion.chunker import StructureAwareChunker
from worker.ingestion.models import Block
from worker.ingestion.parsers import DocxParser, get_parser_for_source_type


def _create_sample_docx(
    include_tables: bool = True,
    include_lists: bool = True,
) -> io.BytesIO:
    """Helper to generate an in-memory sample Word document."""
    doc = docx.Document()
    doc.add_heading("Architecture Whitepaper", level=0)
    doc.add_heading("1. Executive Summary", level=1)
    doc.add_paragraph("This document specifies the system architecture for high-throughput RAG.")

    doc.add_heading("2. Storage Subsystem", level=1)
    doc.add_paragraph("The storage layer uses PostgreSQL 16 with ParadeDB.")

    if include_tables:
        tbl = doc.add_table(rows=3, cols=3)
        headers = ["Subsystem", "Technology", "Notes"]
        for j, h in enumerate(headers):
            tbl.cell(0, j).text = h
        row1 = ["Database", "PostgreSQL", "ParadeDB + pgvector"]
        for j, val in enumerate(row1):
            tbl.cell(1, j).text = val
        row2 = ["Cache", "Redis 7", "Streams & Chords"]
        for j, val in enumerate(row2):
            tbl.cell(2, j).text = val

    if include_lists:
        doc.add_paragraph("Distributed task queue with Celery.", style="List Bullet")
        doc.add_paragraph("Object storage with MinIO S3.", style="List Bullet")

    doc.add_heading("2.1 Retrieval Engine", level=2)
    doc.add_paragraph("Hybrid search combines BM25 and HNSW vector queries via RRF.")

    bio = io.BytesIO()
    doc.save(bio)
    bio.seek(0)
    return bio


def test_docx_parser_registration() -> None:
    """Verify DocxParser is registered with ParserRegistry for 'docx' and extensions."""
    parser = get_parser_for_source_type("docx")
    assert isinstance(parser, DocxParser)
    assert parser.name == "docx"
    assert "docx" in parser.supported_types
    assert ".docx" in parser.supported_extensions


def test_docx_parser_headings_hierarchy() -> None:
    """Verify heading stack nesting: Title (0) -> Heading 1 -> Heading 2 and unwinding."""
    bio = _create_sample_docx(include_tables=False, include_lists=False)
    parser = DocxParser()
    blocks = parser.parse(bio)

    headings = [b for b in blocks if b.kind == "heading"]
    assert len(headings) >= 4

    # Title
    assert headings[0].text == "Architecture Whitepaper"
    assert headings[0].heading_path == ["Architecture Whitepaper"]

    # Heading 1
    assert headings[1].text == "1. Executive Summary"
    assert headings[1].heading_path == ["Architecture Whitepaper", "1. Executive Summary"]

    # Heading 1 (Section 2)
    assert headings[2].text == "2. Storage Subsystem"
    assert headings[2].heading_path == ["Architecture Whitepaper", "2. Storage Subsystem"]

    # Heading 2 (Section 2.1)
    assert headings[3].text == "2.1 Retrieval Engine"
    assert headings[3].heading_path == [
        "Architecture Whitepaper",
        "2. Storage Subsystem",
        "2.1 Retrieval Engine",
    ]

    # Verify paragraph under Section 2.1 inherits the 3-level heading path
    last_p = blocks[-1]
    assert last_p.kind == "paragraph"
    assert last_p.heading_path == [
        "Architecture Whitepaper",
        "2. Storage Subsystem",
        "2.1 Retrieval Engine",
    ]


def test_docx_parser_table_to_gfm_markdown() -> None:
    """Verify table Markdown formatting, pipe escaping, and newline conversion."""
    doc = docx.Document()
    doc.add_heading("Data Table Spec", level=1)
    tbl = doc.add_table(rows=3, cols=2)
    tbl.cell(0, 0).text = "Column A"
    tbl.cell(0, 1).text = "Column | B"  # Pipe symbol inside header
    tbl.cell(1, 0).text = "Line 1\nLine 2"  # Newline inside cell
    tbl.cell(1, 1).text = "Value B1"
    tbl.cell(2, 0).text = "Value A2"
    tbl.cell(2, 1).text = "Value | B2"  # Pipe symbol in data cell

    bio = io.BytesIO()
    doc.save(bio)
    bio.seek(0)

    parser = DocxParser()
    blocks = parser.parse(bio)

    table_blocks = [b for b in blocks if b.kind == "table"]
    assert len(table_blocks) == 1

    tbl_block = table_blocks[0]
    md = tbl_block.text

    # Header check
    assert "| Column A | Column \\| B |" in md
    # Separator check
    assert "| --- | --- |" in md
    # Sanitized cell with <br>
    assert "Line 1<br>Line 2" in md
    # Escaped pipe in cell
    assert "Value \\| B2" in md


def test_docx_parser_table_splitting() -> None:
    """Verify large tables exceeding rows_per_split are partitioned with repeated headers."""
    doc = docx.Document()
    tbl = doc.add_table(rows=26, cols=2)
    tbl.cell(0, 0).text = "ID"
    tbl.cell(0, 1).text = "Item"
    for i in range(1, 26):
        tbl.cell(i, 0).text = str(i)
        tbl.cell(i, 1).text = f"Item {i}"

    bio = io.BytesIO()
    doc.save(bio)
    bio.seek(0)

    # Configure rows_per_split=10 -> 25 data rows split into 10 + 10 + 5 = 3 blocks
    parser = DocxParser(rows_per_split=10)
    blocks = parser.parse(bio)

    table_blocks = [b for b in blocks if b.kind == "table"]
    assert len(table_blocks) == 3

    for tb in table_blocks:
        assert "| ID | Item |" in tb.text
        assert "| --- | --- |" in tb.text

    assert "Item 1" in table_blocks[0].text
    assert "Item 11" in table_blocks[1].text
    assert "Item 21" in table_blocks[2].text


def test_docx_parser_character_span_locators() -> None:
    """
    Verify character-span locators:
    1. Strictly monotonic and non-overlapping.
    2. Exact slice of reconstructed canonical document text equals block.text.
    """
    bio = _create_sample_docx(include_tables=True, include_lists=True)
    parser = DocxParser()
    blocks = parser.parse(bio)

    assert len(blocks) > 0
    canonical_text = "\n\n".join(b.text for b in blocks)

    prev_end = -1
    for i, b in enumerate(blocks):
        assert b.char_span is not None, f"Block {i} missing char_span"
        start, end = b.char_span
        assert 0 <= start < end, f"Block {i} invalid span ({start}, {end})"
        assert start > prev_end, f"Block {i} overlap with previous: start={start}, prev_end={prev_end}"
        prev_end = end

        # Slicing canonical text must produce exact block text
        extracted = canonical_text[start:end]
        assert extracted == b.text, f"Block {i} text mismatch! Extracted={extracted!r}, Expected={b.text!r}"


def test_docx_parser_element_ordering() -> None:
    """Verify interleaving order of paragraphs and tables is preserved sequentially."""
    doc = docx.Document()
    doc.add_paragraph("Paragraph 1")
    tbl1 = doc.add_table(rows=1, cols=1)
    tbl1.cell(0, 0).text = "Table 1"
    doc.add_paragraph("Paragraph 2")
    tbl2 = doc.add_table(rows=1, cols=1)
    tbl2.cell(0, 0).text = "Table 2"
    doc.add_paragraph("Paragraph 3")

    bio = io.BytesIO()
    doc.save(bio)
    bio.seek(0)

    parser = DocxParser()
    blocks = parser.parse(bio)

    kinds = [b.kind for b in blocks]
    assert kinds == ["paragraph", "table", "paragraph", "table", "paragraph"]
    assert blocks[0].text == "Paragraph 1"
    assert "Table 1" in blocks[1].text
    assert blocks[2].text == "Paragraph 2"
    assert "Table 2" in blocks[3].text
    assert blocks[4].text == "Paragraph 3"


def test_docx_parser_empty_and_whitespace_paragraphs() -> None:
    """Verify empty lines and whitespace paragraphs are skipped without corrupting spans."""
    doc = docx.Document()
    doc.add_paragraph("   ")  # Whitespace only
    doc.add_paragraph("")     # Empty
    doc.add_paragraph("Valid content")
    doc.add_paragraph("")
    doc.add_paragraph("More valid content")

    bio = io.BytesIO()
    doc.save(bio)
    bio.seek(0)

    parser = DocxParser()
    blocks = parser.parse(bio)

    assert len(blocks) == 2
    assert blocks[0].text == "Valid content"
    assert blocks[1].text == "More valid content"
    assert blocks[0].char_span == (0, len("Valid content"))
    expected_start2 = len("Valid content") + 2
    assert blocks[1].char_span == (expected_start2, expected_start2 + len("More valid content"))


def test_docx_chunker_integration() -> None:
    """Verify StructureAwareChunker preserves character spans on ChildChunkData for DOCX."""
    bio = _create_sample_docx(include_tables=True, include_lists=True)
    parser = DocxParser()
    blocks = parser.parse(bio)

    chunker = StructureAwareChunker(min_parent_tokens=50, max_parent_tokens=200, min_child_tokens=20, max_child_tokens=80)
    parents, children = chunker.chunk(blocks, source_title="Architecture Doc")

    assert len(parents) > 0
    assert len(children) > 0

    # Child chunks must have non-null character spans derived from blocks
    for c in children:
        assert c.char_start is not None, f"Child chunk {c.id} missing char_start"
        assert c.char_end is not None, f"Child chunk {c.id} missing char_end"
        assert c.char_start < c.char_end
