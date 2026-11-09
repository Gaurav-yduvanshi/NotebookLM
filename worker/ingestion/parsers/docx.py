"""
worker/ingestion/parsers/docx.py
================================
python-docx parser with structure-preserving traversal, GitHub-Flavored
Markdown table conversion, and monotonic character-span locators.

Features:
- Sequential document element traversal (iterating over `doc.element.body`
  children to preserve exact interleaved order of paragraphs and tables).
- Heading hierarchy detection (Heading 1-9, Title, Subtitle, and XML outlineLvl)
  with active `heading_path` tracking.
- List detection (Word list styles and `w:numPr` XML markers) tagging `kind="list"`.
- Table extraction with safe cell sanitization (newline-to-<br>, pipe escaping `\\|`)
  and GitHub-Flavored Markdown (GFM) generation.
- Dynamic table splitting repeating headers when tables exceed token limits.
- Lossless, monotonic character-span offsets (`char_span = (start, end)`) matching
  canonical document text separated by `\\n\\n`.
"""
from __future__ import annotations

import io
import re
from typing import Any

try:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    DOCX_AVAILABLE = True
except ImportError:
    docx = None  # type: ignore[assignment]
    Table = Any  # type: ignore[assignment,misc]
    Paragraph = Any  # type: ignore[assignment,misc]
    DOCX_AVAILABLE = False

import structlog

from worker.ingestion.models import Block, BlockKind
from worker.ingestion.parsers.base import BaseParser, register_parser
from worker.ingestion.parsers.tables import format_gfm_table, sanitize_cell
from worker.ingestion.tokens import count_tokens

log = structlog.get_logger(__name__)

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
DOC_MIME = "application/msword"


@register_parser(
    "docx",
    extensions=[".docx", ".doc"],
    mime_types=[DOCX_MIME, DOC_MIME],
)
class DocxParser(BaseParser):
    """
    Parser for Microsoft Word (.docx) documents.

    Converts Word paragraphs, headings, bullet/numbered lists, and tables into
    an ordered sequence of normalized Blocks annotated with character spans.
    """

    name = "docx"
    supported_types = ("docx",)
    supported_extensions = (".docx", ".doc")
    supported_mime_types = (DOCX_MIME, DOC_MIME)

    def __init__(
        self,
        max_tokens_before_split: int = 600,
        rows_per_split: int = 25,
    ) -> None:
        self.max_tokens_before_split = max_tokens_before_split
        self.rows_per_split = rows_per_split

    def parse(
        self,
        source: str | bytes | io.BytesIO,
        **kwargs: Any,
    ) -> list[Block]:
        """
        Parse a Word document (.docx) into an ordered sequence of normalized Blocks.

        Args:
            source: Local file path, raw bytes, or BytesIO stream.
            **kwargs: Extra parameters (unused for docx).

        Returns:
            list[Block]: Normalized blocks in document sequential order.
        """
        if not DOCX_AVAILABLE or docx is None:
            raise ImportError(
                "python-docx is not installed in this environment. "
                "Install python-docx>=1.1.0 to parse DOCX documents."
            )

        stream = self.coerce_to_stream(source)
        try:
            doc = docx.Document(stream)
        except Exception as exc:
            log.error("docx_open_failed", error=str(exc))
            raise ValueError(f"Failed to open DOCX document: {exc}") from exc

        blocks: list[Block] = []
        heading_stack: list[tuple[int, str]] = []  # [(level, heading_text), ...]
        char_offset = 0

        # Traverse body elements in visual document order
        for child in doc.element.body:
            tag = child.tag.split("}")[-1]

            if tag == "p":
                p = Paragraph(child, doc)
                text = p.text.strip()
                if not text:
                    # Skip empty vertical spacing paragraphs
                    continue

                heading_info = self._detect_heading(p, text)
                if heading_info is not None:
                    level, h_title = heading_info
                    self._update_heading_stack(heading_stack, level, h_title)
                    heading_path = [title for _, title in heading_stack]
                    block_kind: BlockKind = "heading"
                else:
                    heading_path = [title for _, title in heading_stack]
                    block_kind = "list" if self._is_list_item(p) else "paragraph"

                block_len = len(text)
                span = (char_offset, char_offset + block_len)
                char_offset += block_len + 2  # account for standard "\n\n" block separator

                blocks.append(
                    Block(
                        text=text,
                        kind=block_kind,
                        heading_path=heading_path,
                        char_span=span,
                    )
                )

            elif tag == "tbl":
                tbl = Table(child, doc)
                current_heading_path = [title for _, title in heading_stack]
                table_blocks, char_offset = self._extract_table_blocks(
                    tbl=tbl,
                    active_heading_path=current_heading_path,
                    start_char_offset=char_offset,
                )
                blocks.extend(table_blocks)

        log.debug("docx_parsed_successfully", total_blocks=len(blocks), total_chars=char_offset)
        return blocks

    def _detect_heading(self, p: Paragraph, text: str) -> tuple[int, str] | None:
        """
        Detect if a paragraph is a heading and return its (level, clean_title).
        Levels:
          0: Title
          1: Heading 1, Subtitle
          2+: Heading 2, 3, etc.
        """
        style_name = (p.style.name if p.style and p.style.name else "").strip().lower()

        if style_name == "title":
            return (0, text)
        if style_name == "subtitle":
            return (1, text)

        m = re.match(r"^heading\s*(\d+)$", style_name)
        if m:
            return (int(m.group(1)), text)

        # Check explicit Word XML outline level
        try:
            val = p._element.xpath("./w:pPr/w:outlineLvl/@w:val")
            if val:
                return (int(val[0]) + 1, text)
        except Exception:
            pass

        return None

    def _update_heading_stack(
        self,
        stack: list[tuple[int, str]],
        level: int,
        title: str,
    ) -> None:
        """
        Update the hierarchical heading stack for the current heading.
        Pops shallower or equal headings so that child headings nest properly.
        """
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))

    def _is_list_item(self, p: Paragraph) -> bool:
        """Determine whether paragraph is styled or marked as a list item."""
        style_name = (p.style.name if p.style and p.style.name else "").strip().lower()
        if "list" in style_name or "bullet" in style_name or "number" in style_name:
            return True

        # Check for Word XML numPr numbering element
        try:
            num_pr = p._element.xpath("./w:pPr/w:numPr")
            if bool(num_pr):
                return True
        except Exception:
            pass

        # Check leading bullet or numeric bullet syntax in plain text
        if re.match(r"^(\*|-|\u2022|\d+[\.\)])\s+", p.text.strip()):
            return True

        return False

    def _extract_table_blocks(
        self,
        tbl: Table,
        active_heading_path: list[str],
        start_char_offset: int,
    ) -> tuple[list[Block], int]:
        """
        Extract rows and cells from a docx Table, sanitize contents, format as
        GitHub-Flavored Markdown, optionally split large tables, and assign
        character-span offsets.
        """
        if not tbl.rows:
            return [], start_char_offset

        # Extract raw string grid
        raw_rows: list[list[str]] = []
        for row in tbl.rows:
            row_data: list[str] = []
            for cell in row.cells:
                # Join cell paragraphs with <br> to preserve multi-line cell entries
                cell_text = "<br>".join(
                    p.text.strip() for p in cell.paragraphs if p.text.strip()
                )
                row_data.append(cell_text)
            raw_rows.append(row_data)

        if not raw_rows:
            return [], start_char_offset

        # Check if table has only empty cells
        is_all_empty = all(all(not cell for cell in row) for row in raw_rows)
        if is_all_empty:
            return [], start_char_offset

        headers = raw_rows[0]
        data_rows = raw_rows[1:] if len(raw_rows) > 1 else []

        # If data_rows is empty, headers alone form a 1-row table
        blocks: list[Block] = []
        char_offset = start_char_offset

        full_table_md = format_gfm_table(headers, data_rows)
        token_count = count_tokens(full_table_md)

        # Direct emission if table fits within both token budget and row limits
        if token_count <= self.max_tokens_before_split and len(data_rows) <= self.rows_per_split:
            block_len = len(full_table_md)
            span = (char_offset, char_offset + block_len)
            char_offset += block_len + 2

            blocks.append(
                Block(
                    text=full_table_md,
                    kind="table",
                    heading_path=list(active_heading_path),
                    char_span=span,
                )
            )
            return blocks, char_offset

        # Split large table into sub-tables of rows_per_split with repeated headers
        for chunk_idx in range(0, len(data_rows), self.rows_per_split):
            segment_rows = data_rows[chunk_idx : chunk_idx + self.rows_per_split]
            segment_md = format_gfm_table(headers, segment_rows)
            block_len = len(segment_md)
            span = (char_offset, char_offset + block_len)
            char_offset += block_len + 2

            blocks.append(
                Block(
                    text=segment_md,
                    kind="table",
                    heading_path=list(active_heading_path),
                    char_span=span,
                )
            )

        return blocks, char_offset
