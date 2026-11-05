"""
worker/ingestion/models.py
==========================
Normalized Block Model for document parsers.

All document parsers (PyMuPDF, pdfplumber, python-docx, trafilatura, etc.)
output ordered sequences of `Block` objects with lossless locator annotations
(normalized rotation-safe bboxes, heading paths, character spans, timestamps).
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

BlockKind = Literal["paragraph", "heading", "table", "list", "transcript"]


@dataclass
class Block:
    """
    Unified representation of an extracted document block.

    Attributes:
        text: Plain text content or GitHub-Flavored Markdown (for tables).
        kind: Semantic type of the block.
        heading_path: Hierarchical path of ancestor headings, e.g. ["Chapter 1", "Methods"].
        page: 1-indexed page number (if applicable).
        bbox: Normalized visual coordinates (x0, y0, x1, y1) in [0.0, 1.0] space,
              relative to visual top-left (0,0) after applying page rotation.
        char_span: (start, end) character offsets in canonical document text.
        time_span: (start_sec, end_sec) for audio/video media transcripts.
    """
    text: str
    kind: BlockKind
    heading_path: list[str] = field(default_factory=list)
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    char_span: tuple[int, int] | None = None
    time_span: tuple[float, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize block to a JSON-compatible dictionary."""
        d = asdict(self)
        if self.bbox is not None:
            d["bbox"] = list(self.bbox)
        if self.char_span is not None:
            d["char_span"] = list(self.char_span)
        if self.time_span is not None:
            d["time_span"] = list(self.time_span)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Block:
        """Deserialize block from a dictionary."""
        bbox = tuple(data["bbox"]) if data.get("bbox") is not None else None
        char_span = tuple(data["char_span"]) if data.get("char_span") is not None else None
        time_span = tuple(data["time_span"]) if data.get("time_span") is not None else None
        return cls(
            text=data["text"],
            kind=data["kind"],
            heading_path=list(data.get("heading_path", [])),
            page=data.get("page"),
            bbox=bbox,  # type: ignore[arg-type]
            char_span=char_span,  # type: ignore[arg-type]
            time_span=time_span,  # type: ignore[arg-type]
        )

