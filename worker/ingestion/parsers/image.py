"""
worker/ingestion/parsers/image.py
=================================
Standalone raster image parser (PNG, JPEG, WebP, GIF, BMP, TIFF).

Validates raster image payloads via Pillow, normalizes EXIF orientation,
captures natural image dimensions for frontend inspection/highlighting, and
converts the image to bounded PNG bytes for the VLM / Paddle / Tesseract OCR task.
"""
from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Any, ClassVar

from app.core.image_utils import (
    ALLOWED_SOURCE_PIL_FORMATS,
    decode_and_normalize_image,
    encode_pil_image_to_png_bytes,
)

from worker.ingestion.models import Block
from worker.ingestion.parsers.base import BaseParser, default_registry


@dataclass(frozen=True, slots=True)
class ImageMetadata:
    """Normalized pixel geometry and format metadata extracted from an image source."""

    width: int
    height: int
    format_name: str
    mime_type: str


class ImageParser(BaseParser):
    """Parser for standalone uploaded image files."""

    name: ClassVar[str] = "image"
    supported_types: ClassVar[tuple[str, ...]] = ("image",)
    supported_extensions: ClassVar[tuple[str, ...]] = (
        ".png",
        ".jpg",
        ".jpeg",
        ".webp",
        ".gif",
        ".bmp",
        ".tiff",
    )
    supported_mime_types: ClassVar[tuple[str, ...]] = (
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "image/bmp",
        "image/tiff",
    )

    def prepare_for_ocr(
        self,
        source: str | bytes | io.BytesIO,
        *,
        max_dim: int = 2048,
    ) -> tuple[ImageMetadata, bytes]:
        """Decode, EXIF-orient, and serialize a standalone image to lossless PNG bytes."""
        raw_bytes = self.coerce_to_bytes(source)
        decoded = decode_and_normalize_image(
            raw_bytes,
            allowed_formats=ALLOWED_SOURCE_PIL_FORMATS,
        )
        png_bytes, width, height = encode_pil_image_to_png_bytes(
            decoded.image,
            max_dim=max_dim,
        )
        return (
            ImageMetadata(
                width=width,
                height=height,
                format_name=decoded.format_name,
                mime_type=decoded.mime_type,
            ),
            png_bytes,
        )

    def parse(
        self,
        source: str | bytes | io.BytesIO,
        **kwargs: Any,
    ) -> list[Block]:
        """Fallback parse producing a metadata block when invoked without Celery OCR."""
        meta, _ = self.prepare_for_ocr(source)
        title = str(kwargs.get("source_title") or "Image").strip()
        summary = (
            f"Image file ({meta.width}x{meta.height} {meta.format_name}): {title}."
        )
        return [
            Block(
                text=summary,
                kind="paragraph",
                heading_path=["Image Overview"],
                page=1,
                bbox=(0.04, 0.04, 0.96, 0.96),
                char_span=(0, len(summary)),
            )
        ]


default_registry.register(ImageParser)
