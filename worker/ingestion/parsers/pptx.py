"""
worker/ingestion/parsers/pptx.py
================================
python-pptx presentation parser with slide locators, visual bounding boxes,
GFM table conversion, speaker notes extraction, and reading-order traversal.

Features:
- Slide locators: Primary locator is the 1-indexed slide number (`page=slide_idx`).
- Visual bounding boxes: Maps shape coordinates (`left`, `top`, `width`, `height`)
  normalized to `[0.0, 1.0]` relative to slide dimensions (`slide_width`, `slide_height`).
- Top-to-bottom reading order: Sorts shapes on each slide by vertical position (`top`, `left`).
- Heading hierarchy: Extracts slide titles and section names into `heading_path`
  (e.g. `["Slide 1: Q3 Performance", "Executive Summary"]`).
- Bullet list detection: Formats indented paragraphs (`level > 0`) as markdown lists (`kind="list"`).
- Slide table extraction: Converts embedded tables to GitHub-Flavored Markdown (GFM)
  with cell sanitization and header-repeating table splitting.
- Speaker notes extraction: Extracts `notes_slide.notes_text_frame` annotated with
  `heading_path=[slide_title, "Speaker Notes"]`.
- Dual locators: Computes both `(page, bbox)` visual coordinates and monotonic `char_span`
  offsets matching canonical presentation text.
- Slide range batching: Supports `slides=[...]` or `pages=[...]` to extract batches in Celery chords.
"""
from __future__ import annotations

import io
import re
from typing import Any, Sequence

try:
    import pptx
    from pptx.enum.shapes import MSO_SHAPE_TYPE
    from pptx.presentation import Presentation
    from pptx.shapes.autoshape import Shape
    from pptx.table import Table
    PPTX_AVAILABLE = True
except ImportError:
    pptx = None  # type: ignore[assignment]
    Presentation = Any  # type: ignore[assignment,misc]
    Shape = Any  # type: ignore[assignment,misc]
    Table = Any  # type: ignore[assignment,misc]
    MSO_SHAPE_TYPE = Any  # type: ignore[assignment,misc]
    PPTX_AVAILABLE = False

import structlog

from worker.ingestion.models import Block, BlockKind
from worker.ingestion.parsers.base import BaseParser, register_parser
from worker.ingestion.parsers.tables import format_gfm_table, sanitize_cell
from worker.ingestion.tokens import count_tokens

log = structlog.get_logger(__name__)

PPTX_MIME = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
PPT_MIME = "application/vnd.ms-powerpoint"

# Standard 16:9 widescreen dimensions in EMUs (default fallback if dimensions unreadable)
DEFAULT_SLIDE_WIDTH_EMU = 12192000
DEFAULT_SLIDE_HEIGHT_EMU = 6858000


@register_parser(
    "pptx",
    extensions=[".pptx", ".ppt"],
    mime_types=[PPTX_MIME, PPT_MIME],
)
class PptxParser(BaseParser):
    """
    Parser for Microsoft PowerPoint (.pptx) presentations.
    Extracts text, slide titles, tables, and notes into normalized Blocks.
    """

    name = "pptx"
    supported_types = ("pptx",)
    supported_extensions = (".pptx", ".ppt")
    supported_mime_types = (PPTX_MIME, PPT_MIME)

    def __init__(
        self,
        max_tokens_before_split: int = 600,
        rows_per_split: int = 25,
        extract_notes: bool = True,
    ) -> None:
        self.max_tokens_before_split = max_tokens_before_split
        self.rows_per_split = rows_per_split
        self.extract_notes = extract_notes

    def parse(
        self,
        source: str | bytes | io.BytesIO,
        **kwargs: Any,
    ) -> list[Block]:
        """
        Parse a PowerPoint presentation into an ordered sequence of normalized Blocks.

        Args:
            source: Local file path, raw bytes, or BytesIO stream.
            **kwargs:
                slides / pages: Optional 1-indexed list of slide numbers to extract.

        Returns:
            list[Block]: Normalized blocks with slide numbers, bboxes, and char spans.
        """
        if not PPTX_AVAILABLE or pptx is None:
            raise ImportError(
                "python-pptx is not installed in this environment. "
                "Install python-pptx>=0.6 to parse PPTX presentations."
            )

        stream = self.coerce_to_stream(source)
        try:
            prs = pptx.Presentation(stream)
        except Exception as exc:
            log.error("pptx_open_failed", error=str(exc))
            raise ValueError(f"Failed to open PowerPoint presentation: {exc}") from exc

        slide_width = prs.slide_width if hasattr(prs, "slide_width") and prs.slide_width else DEFAULT_SLIDE_WIDTH_EMU
        slide_height = prs.slide_height if hasattr(prs, "slide_height") and prs.slide_height else DEFAULT_SLIDE_HEIGHT_EMU

        # Resolve slide targets (1-indexed)
        target_slides: set[int] | None = None
        requested = kwargs.get("slides") or kwargs.get("pages")
        if requested is not None:
            if isinstance(requested, (list, tuple, set)):
                target_slides = {int(s) for s in requested}
            elif isinstance(requested, int):
                target_slides = {requested}

        total_slides = len(prs.slides)
        raw_blocks: list[Block] = []

        for slide_idx, slide in enumerate(prs.slides, start=1):
            if target_slides is not None and slide_idx not in target_slides:
                continue

            slide_blocks = self._parse_slide(
                slide=slide,
                slide_idx=slide_idx,
                slide_width=slide_width,
                slide_height=slide_height,
            )
            raw_blocks.extend(slide_blocks)

        # Compute monotonic character spans across canonical presentation text
        return self._annotate_character_spans(raw_blocks)

    def _parse_slide(
        self,
        slide: Any,
        slide_idx: int,
        slide_width: int,
        slide_height: int,
    ) -> list[Block]:
        """Extract all blocks from a single slide in visual top-to-bottom reading order."""
        blocks: list[Block] = []

        # 1. Identify slide title
        title_shape = getattr(slide.shapes, "title", None)
        title_text = ""
        if title_shape and title_shape.has_text_frame and title_shape.text_frame.text.strip():
            title_text = title_shape.text_frame.text.strip()

        slide_heading = f"Slide {slide_idx}: {title_text}" if title_text else f"Slide {slide_idx}"
        base_heading_path = [slide_heading]

        # If title shape exists and has text, emit it first
        if title_shape and title_text:
            bbox = self._compute_bbox(title_shape, slide_width, slide_height)
            blocks.append(
                Block(
                    text=title_text,
                    kind="heading",
                    heading_path=base_heading_path,
                    page=slide_idx,
                    bbox=bbox,
                )
            )

        # 2. Sort remaining shapes in visual reading order: top-to-bottom, left-to-right
        other_shapes = [s for s in slide.shapes if s != title_shape]
        sorted_shapes = sorted(
            other_shapes,
            key=lambda s: (
                getattr(s, "top", 0) or 0,
                getattr(s, "left", 0) or 0,
            ),
        )

        for shape in sorted_shapes:
            # Handle Table shape
            if shape.has_table:
                table_blocks = self._extract_table_blocks(
                    shape=shape,
                    slide_idx=slide_idx,
                    heading_path=base_heading_path,
                    slide_width=slide_width,
                    slide_height=slide_height,
                )
                blocks.extend(table_blocks)
                continue

            # Handle TextFrame shape
            if shape.has_text_frame:
                text_blocks = self._extract_text_blocks(
                    shape=shape,
                    slide_idx=slide_idx,
                    heading_path=base_heading_path,
                    slide_width=slide_width,
                    slide_height=slide_height,
                )
                blocks.extend(text_blocks)
                continue

        # 3. Extract Speaker Notes (if enabled and present)
        if self.extract_notes and hasattr(slide, "has_notes_slide") and slide.has_notes_slide:
            notes_slide = slide.notes_slide
            if hasattr(notes_slide, "notes_text_frame"):
                notes_text = notes_slide.notes_text_frame.text.strip()
                if notes_text:
                    blocks.append(
                        Block(
                            text=notes_text,
                            kind="paragraph",
                            heading_path=base_heading_path + ["Speaker Notes"],
                            page=slide_idx,
                            bbox=None,
                        )
                    )

        return blocks

    def _extract_text_blocks(
        self,
        shape: Any,
        slide_idx: int,
        heading_path: list[str],
        slide_width: int,
        slide_height: int,
    ) -> list[Block]:
        """Extract paragraphs from a shape's TextFrame, detecting lists and calculating bbox."""
        blocks: list[Block] = []
        tf = shape.text_frame
        bbox = self._compute_bbox(shape, slide_width, slide_height)

        for paragraph in tf.paragraphs:
            p_text = paragraph.text.strip()
            if not p_text:
                continue

            level = getattr(paragraph, "level", 0) or 0
            is_bullet = level > 0 or p_text.startswith(("- ", "* ", "• ", "– "))

            if is_bullet:
                # Normalize bullet prefix and maintain indentation
                clean_item = re.sub(r"^[-*•–]\s*", "", p_text).strip()
                indent = "  " * max(0, level - 1) if level > 0 else ""
                formatted_item = f"{indent}- {clean_item}"
                blocks.append(
                    Block(
                        text=formatted_item,
                        kind="list",
                        heading_path=heading_path,
                        page=slide_idx,
                        bbox=bbox,
                    )
                )
            else:
                blocks.append(
                    Block(
                        text=p_text,
                        kind="paragraph",
                        heading_path=heading_path,
                        page=slide_idx,
                        bbox=bbox,
                    )
                )

        return blocks

    def _extract_table_blocks(
        self,
        shape: Any,
        slide_idx: int,
        heading_path: list[str],
        slide_width: int,
        slide_height: int,
    ) -> list[Block]:
        """Extract a slide table and convert to GitHub-Flavored Markdown (GFM)."""
        table: Table = shape.table
        bbox = self._compute_bbox(shape, slide_width, slide_height)

        raw_rows: list[list[str]] = []
        for row in table.rows:
            row_cells: list[str] = []
            for cell in row.cells:
                text = cell.text.strip()
                clean = sanitize_cell(text)
                row_cells.append(clean)
            # Only add non-completely empty rows
            if any(c for c in row_cells):
                raw_rows.append(row_cells)

        if not raw_rows:
            return []

        # Ensure consistent column count
        max_cols = max(len(r) for r in raw_rows)
        for r in raw_rows:
            while len(r) < max_cols:
                r.append("")

        header_row = raw_rows[0]
        data_rows = raw_rows[1:]

        if not data_rows:
            # Single-row table
            gfm = format_gfm_table(header_row, [])
            return [
                Block(
                    text=gfm,
                    kind="table",
                    heading_path=heading_path,
                    page=slide_idx,
                    bbox=bbox,
                )
            ]

        # Check token size and split table if necessary
        full_gfm = format_gfm_table(header_row, data_rows)
        if count_tokens(full_gfm) <= self.max_tokens_before_split and len(data_rows) <= self.rows_per_split:
            return [
                Block(
                    text=full_gfm,
                    kind="table",
                    heading_path=heading_path,
                    page=slide_idx,
                    bbox=bbox,
                )
            ]

        # Split large table into segments, repeating the header row on each segment
        blocks: list[Block] = []
        current_rows: list[list[str]] = []

        for row in data_rows:
            candidate_rows = current_rows + [row]
            candidate_gfm = format_gfm_table(header_row, candidate_rows)

            if (
                current_rows
                and (
                    count_tokens(candidate_gfm) > self.max_tokens_before_split
                    or len(candidate_rows) > self.rows_per_split
                )
            ):
                segment_gfm = format_gfm_table(header_row, current_rows)
                blocks.append(
                    Block(
                        text=segment_gfm,
                        kind="table",
                        heading_path=heading_path,
                        page=slide_idx,
                        bbox=bbox,
                    )
                )
                current_rows = [row]
            else:
                current_rows = candidate_rows

        if current_rows:
            segment_gfm = format_gfm_table(header_row, current_rows)
            blocks.append(
                Block(
                    text=segment_gfm,
                    kind="table",
                    heading_path=heading_path,
                    page=slide_idx,
                    bbox=bbox,
                )
            )

        return blocks

    def _compute_bbox(
        self,
        shape: Any,
        slide_width: int,
        slide_height: int,
    ) -> tuple[float, float, float, float] | None:
        """
        Compute normalized visual bounding box (x0, y0, x1, y1) in [0.0, 1.0] space
        relative to the presentation's slide dimensions.
        """
        try:
            left = getattr(shape, "left", None)
            top = getattr(shape, "top", None)
            width = getattr(shape, "width", None)
            height = getattr(shape, "height", None)

            if left is None or top is None or width is None or height is None:
                return None

            if slide_width <= 0 or slide_height <= 0:
                return None

            x0 = max(0.0, min(1.0, float(left) / float(slide_width)))
            y0 = max(0.0, min(1.0, float(top) / float(slide_height)))
            x1 = max(0.0, min(1.0, float(left + width) / float(slide_width)))
            y1 = max(0.0, min(1.0, float(top + height) / float(slide_height)))

            return (round(x0, 4), round(y0, 4), round(x1, 4), round(y1, 4))
        except Exception:
            return None

    def _annotate_character_spans(self, blocks: list[Block]) -> list[Block]:
        """
        Compute exact monotonic character spans (start, end) across canonical text
        separated by double-newlines (\\n\\n).
        """
        cursor = 0
        for b in blocks:
            text_len = len(b.text)
            b.char_span = (cursor, cursor + text_len)
            cursor += text_len + 2  # account for \\n\\n delimiter
        return blocks
