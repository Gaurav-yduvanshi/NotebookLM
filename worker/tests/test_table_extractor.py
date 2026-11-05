"""
worker/tests/test_table_extractor.py
====================================
Tests for pdfplumber cross-page Markdown table extractor, merging, and splitting.
"""
from __future__ import annotations

import io
import pymupdf
import pytest

from worker.ingestion.parsers.pdf import PyMuPDFParser
from worker.ingestion.parsers.tables import (
    RawTable,
    TableExtractor,
    format_gfm_table,
    sanitize_cell,
)


def test_sanitize_cell() -> None:
    """Test escaping pipes and replacing newlines with <br>."""
    assert sanitize_cell("Price | USD") == r"Price \| USD"
    assert sanitize_cell("Line 1\nLine 2") == "Line 1<br>Line 2"
    assert sanitize_cell("Line 1\r\nLine 2") == "Line 1<br>Line 2"
    assert sanitize_cell(None) == ""
    assert sanitize_cell(1234) == "1234"


def test_format_gfm_table() -> None:
    """Test converting headers and rows to valid GFM table string."""
    headers = ["Item", "Quantity", "Price"]
    rows = [
        ["Widget", "10", "$5.00"],
        ["Gadget", "2", "$25.00"],
    ]
    md = format_gfm_table(headers, rows)
    lines = md.strip().split("\n")
    assert len(lines) == 4
    assert lines[0] == "| Item | Quantity | Price |"
    assert lines[1] == "| --- | --- | --- |"
    assert lines[2] == "| Widget | 10 | $5.00 |"
    assert lines[3] == "| Gadget | 2 | $25.00 |"


def test_cross_page_table_merging() -> None:
    """Consecutive table blocks spanning a page break are merged if column counts match."""
    extractor = TableExtractor()

    # Table on page 1 (3 columns)
    t1 = RawTable(
        page=1,
        bbox=(0.1, 0.5, 0.9, 0.9),
        headers=["ID", "Name", "Score"],
        rows=[
            ["1", "Alice", "95"],
            ["2", "Bob", "88"],
        ],
    )

    # Table on page 2 (3 columns, continuation)
    t2 = RawTable(
        page=2,
        bbox=(0.1, 0.1, 0.9, 0.4),
        headers=["ID", "Name", "Score"],  # repeated header row on page 2
        rows=[
            ["3", "Charlie", "92"],
            ["4", "Diana", "97"],
        ],
    )

    blocks = extractor.merge_and_split_tables([t1, t2])
    assert len(blocks) == 1
    merged_block = blocks[0]
    assert merged_block.kind == "table"
    assert merged_block.page == 1

    # Verify all 4 rows exist in the merged Markdown table
    assert "| 1 | Alice | 95 |" in merged_block.text
    assert "| 2 | Bob | 88 |" in merged_block.text
    assert "| 3 | Charlie | 92 |" in merged_block.text
    assert "| 4 | Diana | 97 |" in merged_block.text


def test_table_splitting_over_600_tokens() -> None:
    """If a table exceeds 600 tokens, it splits every 25 rows and repeats the Markdown header row."""
    extractor = TableExtractor(max_tokens_before_split=100, rows_per_split=25)

    headers = ["Index", "Description", "Value"]
    # Create 60 rows of verbose text to comfortably exceed token threshold
    rows = [
        [
            str(i),
            f"Detailed descriptive evaluation metric for experimental test run #{i} in benchmark suite",
            f"{i * 1.25:.2f}",
        ]
        for i in range(1, 61)
    ]

    raw_table = RawTable(
        page=1,
        bbox=(0.1, 0.1, 0.9, 0.9),
        headers=headers,
        rows=rows,
    )

    blocks = extractor.merge_and_split_tables([raw_table])

    # 60 rows split every 25 rows produces 3 segments: 25 + 25 + 10
    assert len(blocks) == 3

    for seg in blocks:
        assert seg.kind == "table"
        lines = seg.text.strip().split("\n")
        # Every segment must have the header row and separator row
        assert lines[0] == "| Index | Description | Value |"
        assert lines[1] == "| --- | --- | --- |"

    # Segment 1 has rows 1..25
    assert "| 1 | Detailed descriptive" in blocks[0].text
    assert "| 25 | Detailed descriptive" in blocks[0].text
    assert "| 26 | Detailed descriptive" not in blocks[0].text

    # Segment 2 has rows 26..50
    assert "| 26 | Detailed descriptive" in blocks[1].text
    assert "| 50 | Detailed descriptive" in blocks[1].text

    # Segment 3 has rows 51..60
    assert "| 51 | Detailed descriptive" in blocks[2].text
    assert "| 60 | Detailed descriptive" in blocks[2].text


def test_table_text_deduplication_in_pymupdf() -> None:
    """Verify PyMuPDF does not extract duplicate text from within detected table boundaries."""
    doc = pymupdf.open()
    page = doc.new_page(width=600, height=800)

    # Heading above table
    page.insert_text((50, 40), "Performance Metrics", fontsize=16)

    # Table lines (pdfplumber requires visual lines or rects to extract table)
    page.draw_rect(pymupdf.Rect(50, 70, 450, 200))
    page.draw_line(pymupdf.Point(50, 110), pymupdf.Point(450, 110))
    page.draw_line(pymupdf.Point(250, 70), pymupdf.Point(250, 200))

    page.insert_text((60, 95), "Model", fontsize=11)
    page.insert_text((260, 95), "Accuracy", fontsize=11)
    page.insert_text((60, 140), "ResNet-50", fontsize=11)
    page.insert_text((260, 140), "76.1%", fontsize=11)

    # Paragraph below table
    page.insert_text((50, 250), "All models were trained on ImageNet-1K.", fontsize=11)

    pdf_bytes = doc.tobytes()
    doc.close()

    parser = PyMuPDFParser()
    blocks = parser.parse(pdf_bytes)

    # Verify we have heading, table, and paragraph
    kinds = [b.kind for b in blocks]
    assert "heading" in kinds
    assert "table" in kinds
    assert "paragraph" in kinds

    # Ensure "ResNet-50" only appears in the table block and NOT as a loose paragraph
    resnet_blocks = [b for b in blocks if "ResNet-50" in b.text]
    assert len(resnet_blocks) == 1
    assert resnet_blocks[0].kind == "table"

