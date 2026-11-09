"""
worker/ingestion/parsers/pdf.py
===============================
Rotation-safe PyMuPDF parser and table-integrating document reader.

Features:
- Applies `page.rotation_matrix` to all raw PDF coordinates prior to unit normalization:
    `vis_rect = (fitz_rect * page.rotation_matrix).normalize()`
    `norm_rect = [vis_rect.x0 / page_w, vis_rect.y0 / page_h, vis_rect.x1 / page_w, vis_rect.y1 / page_h]`
- Normalizes coordinates to visual [0.0, 1.0] space, perfectly aligning with react-pdf.
- Detects hierarchical headings and tracks active `heading_path` context.
- Integrates `pdfplumber` for structured GitHub-Flavored Markdown tables.
- Suppresses duplicate text extraction for regions covered by detected tables.
- Assigns canonical character spans (`char_span`) across the document.
"""
from __future__ import annotations

import io
import re
from typing import Any

import pymupdf

from worker.ingestion.models import Block, BlockKind
from worker.ingestion.parsers.base import BaseParser, register_parser
from worker.ingestion.parsers.tables import RawTable, TableExtractor


def rect_intersection_area(
    r1: tuple[float, float, float, float],
    r2: tuple[float, float, float, float],
) -> float:
    """Calculate the intersection area between two rectangles [x0, y0, x1, y1]."""
    x_left = max(r1[0], r2[0])
    y_top = max(r1[1], r2[1])
    x_right = min(r1[2], r2[2])
    y_bottom = min(r1[3], r2[3])

    if x_right < x_left or y_bottom < y_top:
        return 0.0

    return (x_right - x_left) * (y_bottom - y_top)


def rect_area(r: tuple[float, float, float, float]) -> float:
    """Calculate the area of a rectangle [x0, y0, x1, y1]."""
    w = max(0.0, r[2] - r[0])
    h = max(0.0, r[3] - r[1])
    return w * h


@register_parser("pdf", extensions=[".pdf"], mime_types=["application/pdf"])
class PyMuPDFParser(BaseParser):
    """Rotation-safe PDF parser extracting normalized text blocks, headings, and tables."""

    name = "pymupdf"
    supported_types = ("pdf",)
    supported_extensions = (".pdf",)
    supported_mime_types = ("application/pdf",)

    def __init__(
        self,
        table_extractor: TableExtractor | None = None,
    ) -> None:
        self.table_extractor = table_extractor or TableExtractor()

    def parse(
        self,
        pdf_source: str | bytes | io.BytesIO,
        pages: list[int] | None = None,
    ) -> list[Block]:
        """
        Parse a PDF document into an ordered sequence of normalized Blocks.

        Args:
            pdf_source: File path, raw bytes, or BytesIO stream.
            pages: Optional 1-indexed page numbers to parse. If None, parses all pages.

        Returns:
            list[Block]: Clean, normalized blocks in reading order.
        """
        # Ensure pdf_bytes are available for both pymupdf and pdfplumber
        if isinstance(pdf_source, bytes):
            pdf_bytes = pdf_source
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        elif isinstance(pdf_source, io.BytesIO):
            pdf_bytes = pdf_source.getvalue()
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")
        else:
            with open(pdf_source, "rb") as f:
                pdf_bytes = f.read()
            doc = pymupdf.open(stream=pdf_bytes, filetype="pdf")

        # 1. Extract raw tables using pdfplumber (scoped only to target batch pages)
        raw_tables = self.table_extractor.extract_raw_tables(io.BytesIO(pdf_bytes), pages=pages)
        tables_by_page: dict[int, list[RawTable]] = {}
        for t in raw_tables:
            tables_by_page.setdefault(t.page, []).append(t)

        total_pages = len(doc)
        target_pages = pages if pages is not None else list(range(1, total_pages + 1))
        target_page_set = set(target_pages)

        # 2. Determine document-level body font size heuristic
        body_font_size = self._estimate_body_font_size(doc)

        document_blocks: list[Block] = []
        heading_stack: list[tuple[float, str]] = []  # [(font_size, title)]
        char_offset = 0

        for page_num in sorted(target_pages):
            if page_num < 1 or page_num > total_pages:
                continue

            page = doc[page_num - 1]
            page_w, page_h = float(page.rect.width), float(page.rect.height)
            if page_w <= 0 or page_h <= 0:
                continue

            # Tables on this page
            page_tables = tables_by_page.get(page_num, [])
            table_bboxes = [t.bbox for t in page_tables]

            # Collect text blocks from PyMuPDF
            page_text_blocks = self._extract_page_text_blocks(
                page=page,
                page_num=page_num,
                page_w=page_w,
                page_h=page_h,
                table_bboxes=table_bboxes,
                body_font_size=body_font_size,
            )

            # Build table blocks for this page
            page_table_blocks = self.table_extractor.merge_and_split_tables(
                page_tables,
                heading_path=[h[1] for h in heading_stack],
            )

            # Combine text and table blocks on this page, ordered by visual y0
            combined_page_items: list[tuple[float, Block]] = []
            for b in page_text_blocks:
                y0 = b.bbox[1] if b.bbox else 0.0
                combined_page_items.append((y0, b))

            for tb in page_table_blocks:
                y0 = tb.bbox[1] if tb.bbox else 0.0
                combined_page_items.append((y0, tb))

            combined_page_items.sort(key=lambda item: item[0])

            # Process heading hierarchy and assign char_spans
            for _, block in combined_page_items:
                if block.kind == "heading":
                    # Update heading stack based on font size and structure
                    heading_font_size = getattr(block, "_font_size", body_font_size * 1.3)
                    self._update_heading_stack(heading_stack, heading_font_size, block.text)
                    block.heading_path = [h[1] for h in heading_stack]
                elif block.kind == "table":
                    # Tables inherit current heading path
                    block.heading_path = [h[1] for h in heading_stack]
                else:
                    # Paragraphs/lists inherit current heading path
                    block.heading_path = [h[1] for h in heading_stack]

                # Assign character span
                block_len = len(block.text)
                block.char_span = (char_offset, char_offset + block_len)
                char_offset += block_len + 2  # account for inter-block spacing

                document_blocks.append(block)

        doc.close()
        return document_blocks

    def _estimate_body_font_size(self, doc: pymupdf.Document) -> float:
        """Estimate the predominant body font size across the document."""
        size_counts: dict[float, int] = {}
        sample_pages = min(len(doc), 5)
        for i in range(sample_pages):
            page = doc[i]
            page_dict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_SEARCH)
            for block in page_dict.get("blocks", []):
                if block.get("type") == 0:  # text
                    for line in block.get("lines", []):
                        for span in line.get("spans", []):
                            txt = span.get("text", "").strip()
                            if txt:
                                sz = round(float(span.get("size", 10.0)), 1)
                                size_counts[sz] = size_counts.get(sz, 0) + len(txt)

        if not size_counts:
            return 11.0

        return max(size_counts.items(), key=lambda kv: kv[1])[0]

    def _extract_page_text_blocks(
        self,
        page: pymupdf.Page,
        page_num: int,
        page_w: float,
        page_h: float,
        table_bboxes: list[tuple[float, float, float, float]],
        body_font_size: float,
    ) -> list[Block]:
        """Extract text blocks using rotation-safe coordinate transformation."""
        blocks: list[Block] = []
        page_dict = page.get_text("dict", flags=pymupdf.TEXTFLAGS_SEARCH)

        for b in page_dict.get("blocks", []):
            if b.get("type") != 0:  # 0 = text block
                continue

            raw_bbox = b.get("bbox")
            if not raw_bbox:
                continue

            # Rotation-Safe Coordinate Transformation:
            # vis_rect = (fitz_rect * page.rotation_matrix).normalize()
            fitz_rect = pymupdf.Rect(raw_bbox)
            vis_rect = (fitz_rect * page.rotation_matrix).normalize()

            norm_bbox = (
                max(0.0, min(1.0, vis_rect.x0 / page_w)),
                max(0.0, min(1.0, vis_rect.y0 / page_h)),
                max(0.0, min(1.0, vis_rect.x1 / page_w)),
                max(0.0, min(1.0, vis_rect.y1 / page_h)),
            )

            # Skip text block if it is inside any detected table
            if self._is_inside_tables(norm_bbox, table_bboxes):
                continue

            # Extract lines and spans
            lines = b.get("lines", [])
            if not lines:
                continue

            block_text_parts: list[str] = []
            max_span_size = 0.0
            is_bold = False

            for line in lines:
                line_spans = line.get("spans", [])
                line_text = "".join(span.get("text", "") for span in line_spans).strip()
                if line_text:
                    block_text_parts.append(line_text)
                for span in line_spans:
                    sz = float(span.get("size", 0.0))
                    if sz > max_span_size:
                        max_span_size = sz
                    flags = int(span.get("flags", 0))
                    font_name = str(span.get("font", "")).lower()
                    if (flags & 2 != 0) or ("bold" in font_name):
                        is_bold = True

            full_text = " ".join(block_text_parts).strip()
            if not full_text:
                continue

            # Classify kind: heading vs list vs paragraph
            kind: BlockKind = "paragraph"
            if self._is_heading(full_text, max_span_size, is_bold, body_font_size):
                kind = "heading"
            elif self._is_list_item(full_text):
                kind = "list"

            block = Block(
                text=full_text,
                kind=kind,
                page=page_num,
                bbox=norm_bbox,
            )
            # Stash max font size temporarily for heading stack hierarchy calculation
            setattr(block, "_font_size", max_span_size)
            blocks.append(block)

        return blocks

    def _is_inside_tables(
        self,
        norm_bbox: tuple[float, float, float, float],
        table_bboxes: list[tuple[float, float, float, float]],
    ) -> bool:
        """Check if a text block substantially overlaps with any table."""
        b_area = rect_area(norm_bbox)
        if b_area <= 0.0:
            return False

        for t_bbox in table_bboxes:
            overlap = rect_intersection_area(norm_bbox, t_bbox)
            if overlap / b_area >= 0.6:  # Over 60% inside table bbox
                return True
        return False

    def _is_heading(
        self,
        text: str,
        font_size: float,
        is_bold: bool,
        body_font_size: float,
    ) -> bool:
        """Determine whether a block of text represents a section heading."""
        if len(text) > 200:
            # Headings are rarely longer than 200 characters
            return False

        # Structural regex for headings (e.g., "1. Introduction", "Chapter 3", "Section A")
        heading_regex = r"^(chapter\s+\d+|section\s+[\w\d]+|\d+(\.\d+)*\s+[A-Z]|[A-Z\s]{4,30}$)"
        matches_pattern = bool(re.match(heading_regex, text.strip(), re.IGNORECASE))

        # Font size checks
        if font_size >= body_font_size * 1.25:
            return True
        if font_size >= body_font_size * 1.1 and is_bold:
            return True
        if matches_pattern and (is_bold or font_size >= body_font_size):
            return True

        return False

    def _is_list_item(self, text: str) -> bool:
        """Check if text starts with bullet or numbering list indicator."""
        list_regex = r"^([\u2022\u2023\u25E6\u2043\u2219\*\-\+]|\d+[\.\)])\s+"
        return bool(re.match(list_regex, text.strip()))

    def _update_heading_stack(
        self,
        stack: list[tuple[float, str]],
        font_size: float,
        title: str,
    ) -> None:
        """Maintain heading hierarchy based on font sizes."""
        clean_title = text_clean = " ".join(title.split())

        # Pop any heading with equal or smaller font size
        while stack and stack[-1][0] <= font_size:
            stack.pop()

        stack.append((font_size, clean_title))

