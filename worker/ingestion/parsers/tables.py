"""
worker/ingestion/parsers/tables.py
==================================
pdfplumber cross-page Markdown table extractor.

Features:
- Extracts tables using pdfplumber with visual coordinate normalization [0, 1].
- Sanitizes cell content (escapes pipes, removes disruptive newlines).
- Converts tabular data to GitHub-Flavored Markdown (GFM).
- Merges consecutive tables spanning page breaks when column counts match.
- Splits tables exceeding 600 tokens every 25 rows and repeats the Markdown header row.
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from typing import Any

import pdfplumber

from worker.ingestion.models import Block
from worker.ingestion.tokens import count_tokens


@dataclass
class RawTable:
    """Intermediate table representation before cross-page merging and chunking."""
    page: int
    bbox: tuple[float, float, float, float]  # Normalized visual [x0, y0, x1, y1]
    headers: list[str]
    rows: list[list[str]]
    heading_path: list[str] = field(default_factory=list)


def sanitize_cell(cell: Any) -> str:
    """Sanitize cell text for safe GitHub-Flavored Markdown rendering."""
    if cell is None:
        return ""
    text = str(cell).strip().replace("\x00", "")
    # Replace newlines with <br> to keep table rows on a single markdown line
    text = text.replace("\r\n", "<br>").replace("\n", "<br>").replace("\r", "<br>")
    # Escape pipe characters so they don't break table column structure
    text = text.replace("|", r"\|")
    return text


def format_gfm_table(headers: list[str], rows: list[list[str]]) -> str:
    """Format headers and rows as a valid GitHub-Flavored Markdown table."""
    col_count = max(len(headers), max((len(r) for r in rows), default=0))
    if col_count == 0:
        return ""

    # Pad or generate fallback headers if missing
    padded_headers = [sanitize_cell(h) for h in headers]
    while len(padded_headers) < col_count:
        padded_headers.append(f"Column {len(padded_headers) + 1}")

    separator = ["---"] * col_count

    lines = [
        "| " + " | ".join(padded_headers) + " |",
        "| " + " | ".join(separator) + " |",
    ]

    for row in rows:
        padded_row = [sanitize_cell(c) for c in row]
        while len(padded_row) < col_count:
            padded_row.append("")
        lines.append("| " + " | ".join(padded_row) + " |")

    return "\n".join(lines)


class TableExtractor:
    """Extracts, merges, and splits tables across PDF pages."""

    def __init__(
        self,
        max_tokens_before_split: int = 600,
        rows_per_split: int = 25,
    ) -> None:
        self.max_tokens_before_split = max_tokens_before_split
        self.rows_per_split = rows_per_split

    def extract_raw_tables(
        self,
        pdf_source: str | bytes | io.BytesIO,
        pages: list[int] | None = None,
    ) -> list[RawTable]:
        """Extract raw tables from a PDF using pdfplumber, optionally restricted to specified pages."""
        raw_tables: list[RawTable] = []

        if isinstance(pdf_source, bytes):
            pdf_file = io.BytesIO(pdf_source)
        else:
            pdf_file = pdf_source  # type: ignore[assignment]

        with pdfplumber.open(pdf_file) as pdf:
            total_pages = len(pdf.pages)
            target_pages = pages if pages is not None else list(range(1, total_pages + 1))
            for page_num in sorted(target_pages):
                if page_num < 1 or page_num > total_pages:
                    continue
                page = pdf.pages[page_num - 1]
                page_w = float(page.width)
                page_h = float(page.height)
                if page_w <= 0 or page_h <= 0:
                    continue

                found_tables = page.find_tables()
                for table in found_tables:
                    extracted = table.extract()
                    if not extracted or len(extracted) == 0:
                        continue

                    # Filter out empty or whitespace-only tables
                    cleaned_rows: list[list[str]] = [
                        [sanitize_cell(cell) for cell in row]
                        for row in extracted
                        if any(cell and str(cell).strip() for cell in row)
                    ]
                    if not cleaned_rows:
                        continue

                    headers = cleaned_rows[0]
                    data_rows = cleaned_rows[1:] if len(cleaned_rows) > 1 else []

                    # pdfplumber bbox: (x0, top, x1, bottom) in visual coordinates
                    t_bbox = table.bbox
                    norm_bbox = (
                        max(0.0, min(1.0, t_bbox[0] / page_w)),
                        max(0.0, min(1.0, t_bbox[1] / page_h)),
                        max(0.0, min(1.0, t_bbox[2] / page_w)),
                        max(0.0, min(1.0, t_bbox[3] / page_h)),
                    )

                    raw_tables.append(
                        RawTable(
                            page=page_num,
                            bbox=norm_bbox,
                            headers=headers,
                            rows=data_rows,
                        )
                    )

        return raw_tables

    def merge_and_split_tables(
        self,
        raw_tables: list[RawTable],
        heading_path: list[str] | None = None,
    ) -> list[Block]:
        """
        Merge consecutive tables spanning page breaks with matching column counts,
        and split tables exceeding 600 tokens every 25 rows with repeated headers.
        """
        if not raw_tables:
            return []

        active_heading_path = list(heading_path or [])

        # 1. Merge consecutive tables across page breaks if column count matches
        merged_tables: list[RawTable] = []
        for table in raw_tables:
            if not merged_tables:
                merged_tables.append(table)
                continue

            prev = merged_tables[-1]
            prev_col_count = len(prev.headers)
            curr_col_count = len(table.headers)

            # Check if this table continues the previous one:
            # 1. Consecutive pages (or same page)
            # 2. Matching column count
            is_consecutive = (table.page == prev.page + 1) or (table.page == prev.page)
            if is_consecutive and prev_col_count == curr_col_count:
                # If first row on current page duplicates previous header, skip it
                if table.headers == prev.headers:
                    prev.rows.extend(table.rows)
                else:
                    # Treat table.headers as the first row of continued data
                    prev.rows.append(table.headers)
                    prev.rows.extend(table.rows)
            else:
                merged_tables.append(table)

        # 2. Convert to Blocks with splitting if tokens > 600
        blocks: list[Block] = []
        for table in merged_tables:
            table_md = format_gfm_table(table.headers, table.rows)
            token_count = count_tokens(table_md)

            # If under token limit or fewer rows than split threshold, emit directly
            if token_count <= self.max_tokens_before_split or len(table.rows) <= self.rows_per_split:
                blocks.append(
                    Block(
                        text=table_md,
                        kind="table",
                        heading_path=active_heading_path,
                        page=table.page,
                        bbox=table.bbox,
                    )
                )
                continue

            # Split every 25 rows, repeating headers in each segment
            for chunk_idx in range(0, len(table.rows), self.rows_per_split):
                segment_rows = table.rows[chunk_idx : chunk_idx + self.rows_per_split]
                segment_md = format_gfm_table(table.headers, segment_rows)
                blocks.append(
                    Block(
                        text=segment_md,
                        kind="table",
                        heading_path=active_heading_path,
                        page=table.page,
                        bbox=table.bbox,
                    )
                )

        return blocks

