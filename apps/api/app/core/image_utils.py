"""
apps/api/app/core/image_utils.py
================================
Shared raster image validation, EXIF normalization, and VLM encoding helpers.

Used by FastAPI chat attachments and Celery image ingestion/OCR workers so image
validation, downscaling, and base64 data-URI encoding follow one canonical path.
"""
from __future__ import annotations

import base64
import io
from dataclasses import dataclass

from PIL import Image, ImageOps

ALLOWED_CHAT_IMAGE_MIMES: frozenset[str] = frozenset(
    {"image/png", "image/jpeg", "image/webp", "image/gif"}
)
ALLOWED_SOURCE_IMAGE_MIMES: frozenset[str] = ALLOWED_CHAT_IMAGE_MIMES | frozenset(
    {"image/bmp", "image/tiff"}
)
ALLOWED_CHAT_PIL_FORMATS: frozenset[str] = frozenset({"PNG", "JPEG", "WEBP", "GIF"})
ALLOWED_SOURCE_PIL_FORMATS: frozenset[str] = ALLOWED_CHAT_PIL_FORMATS | frozenset({"BMP", "TIFF"})

_FORMAT_TO_MIME: dict[str, str] = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
    "GIF": "image/gif",
    "BMP": "image/bmp",
    "TIFF": "image/tiff",
}


@dataclass(frozen=True, slots=True)
class DecodedImage:
    """Validated raster image normalized for orientation and color space."""

    image: Image.Image
    width: int
    height: int
    format_name: str
    mime_type: str


def decode_and_normalize_image(
    raw_bytes: bytes,
    *,
    allowed_formats: frozenset[str] = ALLOWED_SOURCE_PIL_FORMATS,
) -> DecodedImage:
    """Decode raw bytes via Pillow, validate raster format, and apply EXIF orientation."""
    if not raw_bytes:
        raise ValueError("Image payload is empty")

    with Image.open(io.BytesIO(raw_bytes)) as opened:
        fmt = (opened.format or "").upper()
        if fmt not in allowed_formats:
            raise ValueError(
                f"Unsupported image format '{fmt or 'unknown'}'. "
                f"Allowed formats: {', '.join(sorted(allowed_formats))}"
            )
        # Force pixel decode now to reject corrupt/truncated files before downstream processing.
        opened.load()
        transposed = ImageOps.exif_transpose(opened)
        target_mode = "RGBA" if "A" in transposed.getbands() else "RGB"
        normalized = transposed.convert(target_mode)
        width, height = normalized.size

    return DecodedImage(
        image=normalized,
        width=width,
        height=height,
        format_name=fmt,
        mime_type=_FORMAT_TO_MIME.get(fmt, "image/png"),
    )


def _flatten_to_rgb(image: Image.Image) -> Image.Image:
    """Composite alpha channels onto white before encoding formats without alpha (e.g. JPEG)."""
    if image.mode == "RGB":
        return image
    if "A" in image.getbands():
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.split()[-1])
        return background
    return image.convert("RGB")


def encode_pil_image_to_png_bytes(
    image: Image.Image,
    *,
    max_dim: int = 2048,
) -> tuple[bytes, int, int]:
    """Resize if oversized and serialize PIL image cleanly to lossless PNG bytes."""
    working = _flatten_to_rgb(image)
    if max(working.size) > max_dim:
        scale = max_dim / float(max(working.size))
        new_size = (max(1, int(working.width * scale)), max(1, int(working.height * scale)))
        working = working.resize(new_size, Image.Resampling.LANCZOS)

    buf = io.BytesIO()
    working.save(buf, format="PNG", optimize=True)
    return buf.getvalue(), working.width, working.height


def encode_pil_image_to_data_uri(
    image: Image.Image,
    *,
    max_dim: int = 2048,
    max_bytes: int = 3_500_000,
) -> tuple[str, int, int]:
    """Convert PIL image to a size-bounded base64 data URI suitable for multimodal VLMs."""
    working = _flatten_to_rgb(image)
    if max(working.size) > max_dim:
        scale = max_dim / float(max(working.size))
        new_size = (max(1, int(working.width * scale)), max(1, int(working.height * scale)))
        working = working.resize(new_size, Image.Resampling.LANCZOS)

    png_buf = io.BytesIO()
    working.save(png_buf, format="PNG", optimize=True)
    raw = png_buf.getvalue()
    mime = "image/png"
    if len(raw) > max_bytes:
        jpg_buf = io.BytesIO()
        working.save(jpg_buf, format="JPEG", quality=88, optimize=True)
        raw = jpg_buf.getvalue()
        mime = "image/jpeg"

    encoded = base64.b64encode(raw).decode("ascii")
    return f"data:{mime};base64,{encoded}", working.width, working.height


def encode_image_bytes_for_vlm(
    raw_bytes: bytes,
    *,
    allowed_formats: frozenset[str] = ALLOWED_CHAT_PIL_FORMATS,
    max_dim: int = 2048,
    max_bytes: int = 3_500_000,
) -> tuple[str, int, int]:
    """Validate raw image bytes, normalize orientation, and return VLM data URI + dimensions."""
    decoded = decode_and_normalize_image(raw_bytes, allowed_formats=allowed_formats)
    return encode_pil_image_to_data_uri(
        decoded.image,
        max_dim=max_dim,
        max_bytes=max_bytes,
    )


def extract_base64_from_data_uri(url: str) -> str | None:
    """Return raw base64 payload from a data:image/...;base64,... URI, if present."""
    if not url or not url.startswith("data:"):
        return None
    marker = ";base64,"
    idx = url.find(marker)
    if idx < 0:
        return None
    return url[idx + len(marker) :]
