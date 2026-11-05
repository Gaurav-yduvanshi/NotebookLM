"""
worker/tests/test_pdf_parser.py
===============================
Tests for rotation-safe PyMuPDF parser and visual coordinate normalization.
"""
from __future__ import annotations

import io
import pymupdf
import pytest

from worker.ingestion.models import Block
from worker.ingestion.parsers.pdf import PyMuPDFParser


def create_sample_pdf(rotation: int = 0) -> bytes:
    """Helper to create an in-memory PDF with known text coordinates and rotation."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)

    # Insert heading
    page.insert_text((60, 80), "1. Introduction to AI", fontsize=18)
    # Insert paragraph
    page.insert_text((60, 140), "Artificial intelligence enables automated reasoning.", fontsize=11)
    # Insert list item
    page.insert_text((60, 180), "• Machine learning models generalize patterns.", fontsize=11)

    if rotation != 0:
        page.set_rotation(rotation)

    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def test_pdf_parser_unrotated() -> None:
    """Test text, kind classification, heading path, and normalized bboxes on 0° PDF."""
    pdf_bytes = create_sample_pdf(rotation=0)
    parser = PyMuPDFParser()
    blocks = parser.parse(pdf_bytes)

    assert len(blocks) >= 2
    heading_block = next((b for b in blocks if b.kind == "heading"), None)
    assert heading_block is not None
    assert "1. Introduction to AI" in heading_block.text
    assert heading_block.heading_path == ["1. Introduction to AI"]

    # Verify normalized bounding box bounds in [0.0, 1.0]
    bbox = heading_block.bbox
    assert bbox is not None
    assert 0.0 <= bbox[0] < bbox[2] <= 1.0
    assert 0.0 <= bbox[1] < bbox[3] <= 1.0

    # Paragraph inherits heading path
    para_block = next((b for b in blocks if b.kind == "paragraph"), None)
    assert para_block is not None
    assert "Artificial intelligence" in para_block.text
    assert para_block.heading_path == ["1. Introduction to AI"]

    # Character span verification
    assert heading_block.char_span is not None
    assert heading_block.char_span[0] == 0
    assert heading_block.char_span[1] == len(heading_block.text)


@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_pdf_parser_rotations(rotation: int) -> None:
    """Verify that page.rotation_matrix transformation produces valid visual [0, 1] bboxes."""
    pdf_bytes = create_sample_pdf(rotation=rotation)
    parser = PyMuPDFParser()
    blocks = parser.parse(pdf_bytes)

    assert len(blocks) >= 2
    for b in blocks:
        assert b.bbox is not None
        x0, y0, x1, y1 = b.bbox
        assert 0.0 <= x0 <= 1.0
        assert 0.0 <= y0 <= 1.0
        assert 0.0 <= x1 <= 1.0
        assert 0.0 <= y1 <= 1.0
        assert x0 <= x1
        assert y0 <= y1


def test_heading_hierarchy_nesting() -> None:
    """Test that H1 -> H2 nesting correctly creates hierarchical heading_path."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)

    # Document body font size will be ~11pt
    page.insert_text((50, 60), "Chapter 1: Deep Learning", fontsize=20)
    page.insert_text((50, 120), "1.1 Transformers", fontsize=15)
    page.insert_text((50, 160), "Transformers rely entirely on self-attention.", fontsize=11)
    page.insert_text((50, 220), "1.2 Convolutional Networks", fontsize=15)
    page.insert_text((50, 260), "CNNs utilize spatial inductive biases.", fontsize=11)
    page.insert_text((50, 320), "Chapter 2: Optimization", fontsize=20)
    page.insert_text((50, 360), "Gradient descent updates parameters iteratively.", fontsize=11)

    pdf_bytes = doc.tobytes()
    doc.close()

    parser = PyMuPDFParser()
    blocks = parser.parse(pdf_bytes)

    # Check transformer paragraph heading path
    t_para = next((b for b in blocks if "self-attention" in b.text), None)
    assert t_para is not None
    assert t_para.heading_path == ["Chapter 1: Deep Learning", "1.1 Transformers"]

    # Check CNN paragraph heading path
    cnn_para = next((b for b in blocks if "spatial inductive" in b.text), None)
    assert cnn_para is not None
    assert cnn_para.heading_path == ["Chapter 1: Deep Learning", "1.2 Convolutional Networks"]

    # Check Chapter 2 paragraph heading path (popped Chapter 1)
    opt_para = next((b for b in blocks if "Gradient descent" in b.text), None)
    assert opt_para is not None
    assert opt_para.heading_path == ["Chapter 2: Optimization"]


def test_parse_specific_pages() -> None:
    """Test parsing a subset of pages."""
    doc = pymupdf.open()
    p1 = doc.new_page(width=500, height=700)
    p1.insert_text((50, 50), "Page One Text", fontsize=12)

    p2 = doc.new_page(width=500, height=700)
    p2.insert_text((50, 50), "Page Two Text", fontsize=12)

    p3 = doc.new_page(width=500, height=700)
    p3.insert_text((50, 50), "Page Three Text", fontsize=12)

    pdf_bytes = doc.tobytes()
    doc.close()

    parser = PyMuPDFParser()
    # Parse only page 2
    blocks = parser.parse(pdf_bytes, pages=[2])
    assert len(blocks) == 1
    assert blocks[0].page == 2
    assert "Page Two" in blocks[0].text

