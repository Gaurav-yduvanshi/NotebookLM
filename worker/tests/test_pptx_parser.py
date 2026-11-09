"""
worker/tests/test_pptx_parser.py
================================
Test suite for python-pptx parser: slide locators, bounding boxes, GFM tables,
speaker notes, and structure-aware chunking integration.
"""
from __future__ import annotations

import io
from typing import Any

import pytest

try:
    import pptx
    from pptx.util import Inches, Pt
    PPTX_AVAILABLE = True
except ImportError:
    PPTX_AVAILABLE = False

from worker.ingestion import (
    Block,
    PptxParser,
    StructureAwareChunker,
    get_parser_for_filename,
    get_parser_for_source_type,
)


@pytest.fixture
def sample_presentation() -> io.BytesIO:
    """Construct a multi-slide synthetic PowerPoint presentation in memory."""
    prs = pptx.Presentation()
    prs.slide_width = Inches(10)
    prs.slide_height = Inches(7.5)

    # ── Slide 1: Title & Subtitle ─────────────────────────────────────────────
    slide1 = prs.slides.add_slide(prs.slide_layouts[0])
    slide1.shapes.title.text = "NotebookLM Architecture Overview"
    subtitle = slide1.placeholders[1]
    subtitle.text = "Hybrid RAG with ParadeDB BM25 and pgvector HNSW"

    # ── Slide 2: Bullet Hierarchy & Speaker Notes ─────────────────────────────
    slide2 = prs.slides.add_slide(prs.slide_layouts[1])
    slide2.shapes.title.text = "Core Storage Invariants"
    tf = slide2.shapes.placeholders[1].text_frame
    tf.text = "Parent chunks contain full 600-800 token context."

    p2 = tf.add_paragraph()
    p2.text = "Child chunks store 150-200 tokens for precise vector search."
    p2.level = 1

    p3 = tf.add_paragraph()
    p3.text = "Visual bounding boxes ground exact citation highlights."
    p3.level = 2

    # Speaker notes on Slide 2
    slide2.notes_slide.notes_text_frame.text = (
        "Highlight that child chunks maintain strict 15% sliding sentence overlap."
    )

    # ── Slide 3: Embedded Data Table ──────────────────────────────────────────
    slide3 = prs.slides.add_slide(prs.slide_layouts[5])
    slide3.shapes.title.text = "Retrieval Latency Benchmarks"
    rows, cols = 4, 3
    table_shape = slide3.shapes.add_table(rows, cols, Inches(1), Inches(2), Inches(8), Inches(3))
    tbl = table_shape.table
    tbl.cell(0, 0).text = "Subsystem"
    tbl.cell(0, 1).text = "Engine"
    tbl.cell(0, 2).text = "Latency"

    tbl.cell(1, 0).text = "Dense Scan"
    tbl.cell(1, 1).text = "pgvector HNSW"
    tbl.cell(1, 2).text = "45ms"

    tbl.cell(2, 0).text = "BM25 Search"
    tbl.cell(2, 1).text = "ParadeDB pg_search"
    tbl.cell(2, 2).text = "35ms"

    tbl.cell(3, 0).text = "Reranking"
    tbl.cell(3, 1).text = "BGE-Reranker-v2-m3"
    tbl.cell(3, 2).text = "180ms"

    bio = io.BytesIO()
    prs.save(bio)
    bio.seek(0)
    return bio


# ── Registry & Resolution Tests ───────────────────────────────────────────────

def test_pptx_parser_registered() -> None:
    parser_by_type = get_parser_for_source_type("pptx")
    assert isinstance(parser_by_type, PptxParser)

    parser_by_file = get_parser_for_filename("presentation.pptx")
    assert isinstance(parser_by_file, PptxParser)


# ── Slide Extraction & Locators Tests ─────────────────────────────────────────

def test_pptx_slide_locators_and_headings(sample_presentation: io.BytesIO) -> None:
    parser = PptxParser()
    blocks = parser.parse(sample_presentation)

    assert len(blocks) > 0

    # Verify slide 1 title heading
    s1_title = next(b for b in blocks if "NotebookLM Architecture Overview" in b.text)
    assert s1_title.kind == "heading"
    assert s1_title.page == 1
    assert s1_title.heading_path == ["Slide 1: NotebookLM Architecture Overview"]
    assert s1_title.bbox is not None
    assert 0.0 <= s1_title.bbox[0] <= 1.0
    assert 0.0 <= s1_title.bbox[1] <= 1.0

    # Verify slide 2 list items and speaker notes
    list_blocks = [b for b in blocks if b.page == 2 and b.kind == "list"]
    assert len(list_blocks) >= 2
    assert any("precise vector search" in b.text for b in list_blocks)

    notes_block = next(b for b in blocks if "sliding sentence overlap" in b.text)
    assert notes_block.kind == "paragraph"
    assert notes_block.page == 2
    assert "Speaker Notes" in notes_block.heading_path


# ── Table Extraction Tests ────────────────────────────────────────────────────

def test_pptx_table_gfm_conversion(sample_presentation: io.BytesIO) -> None:
    parser = PptxParser()
    blocks = parser.parse(sample_presentation)

    table_block = next(b for b in blocks if b.kind == "table")
    assert table_block.page == 3
    assert "| Subsystem | Engine | Latency |" in table_block.text
    assert "| --- | --- | --- |" in table_block.text
    assert "| Dense Scan | pgvector HNSW | 45ms |" in table_block.text
    assert table_block.bbox is not None


def test_pptx_large_table_splitting() -> None:
    """Tables exceeding token or row limits must split and repeat the header row."""
    prs = pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    slide.shapes.title.text = "Large Table"

    rows, cols = 35, 2
    tbl = slide.shapes.add_table(rows, cols, Inches(1), Inches(1), Inches(8), Inches(5)).table
    tbl.cell(0, 0).text = "Row"
    tbl.cell(0, 1).text = "Description"
    for r in range(1, 35):
        tbl.cell(r, 0).text = f"Item {r}"
        tbl.cell(r, 1).text = f"Performance metric calculation for item {r}"

    bio = io.BytesIO()
    prs.save(bio)
    bio.seek(0)

    parser = PptxParser(rows_per_split=15)
    blocks = parser.parse(bio)

    table_blocks = [b for b in blocks if b.kind == "table"]
    assert len(table_blocks) >= 2
    for tb in table_blocks:
        assert "| Row | Description |" in tb.text
        assert "| --- | --- |" in tb.text


# ── Character Span & Invariant Tests ──────────────────────────────────────────

def test_pptx_character_span_slice_equality(sample_presentation: io.BytesIO) -> None:
    parser = PptxParser()
    blocks = parser.parse(sample_presentation)

    canonical_text = "\n\n".join(b.text for b in blocks)
    for i, b in enumerate(blocks):
        assert b.char_span is not None
        start, end = b.char_span
        assert canonical_text[start:end] == b.text, f"Mismatch in block {i}: {b.text!r}"


# ── Slide Range Batching Tests ────────────────────────────────────────────────

def test_pptx_selective_slide_batching(sample_presentation: io.BytesIO) -> None:
    parser = PptxParser()

    # Parse only slide 2
    sample_presentation.seek(0)
    blocks_s2 = parser.parse(sample_presentation, slides=[2])
    assert all(b.page == 2 for b in blocks_s2)
    assert any("Core Storage Invariants" in b.text for b in blocks_s2)

    # Parse only slide 3
    sample_presentation.seek(0)
    blocks_s3 = parser.parse(sample_presentation, slides=[3])
    assert all(b.page == 3 for b in blocks_s3)
    assert any("Retrieval Latency" in b.text for b in blocks_s3)


# ── StructureAwareChunker Integration Tests ───────────────────────────────────

def test_pptx_chunker_propagation(sample_presentation: io.BytesIO) -> None:
    parser = PptxParser()
    blocks = parser.parse(sample_presentation)

    chunker = StructureAwareChunker()
    parents, children = chunker.chunk(blocks, source_title="Architecture Slide Deck")

    assert len(parents) > 0
    assert len(children) > 0

    # Verify slide page locators on parents
    assert parents[0].page_start is not None
    assert parents[0].page_end is not None

    # Verify slide page locators and bounding boxes on children
    for c in children:
        assert c.page_number is not None
        assert 1 <= c.page_number <= 3
        assert c.char_start is not None
        assert c.char_end is not None
