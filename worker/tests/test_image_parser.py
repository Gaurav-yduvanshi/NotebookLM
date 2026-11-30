"""Tests for standalone image ingestion parser, EXIF normalization, and Celery dispatch."""
from __future__ import annotations

import io
import json
import uuid
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from worker.ingestion import ImageParser, default_registry, get_parser_for_source_type
from worker.ingestion.models import Block
from worker.tasks.ingestion_tasks import extract_page_batch


def _make_png(width: int = 120, height: int = 80, mode: str = "RGB") -> bytes:
    img = Image.new(mode, (width, height), (30, 120, 210, 128) if mode == "RGBA" else (30, 120, 210))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_image_parser_registered_for_source_type_and_extensions() -> None:
    parser = get_parser_for_source_type("image")
    assert isinstance(parser, ImageParser)
    for ext in ("shot.png", "photo.jpg", "scan.jpeg", "chart.webp", "anim.gif"):
        assert isinstance(default_registry.get_parser_for_filename(ext), ImageParser)
    for mime in ("image/png", "image/jpeg", "image/webp", "image/gif"):
        assert isinstance(default_registry.get_parser_for_mime(mime), ImageParser)


def test_image_parser_normalizes_rgba_exif_and_downscales() -> None:
    parser = ImageParser()
    rgba_bytes = _make_png(width=400, height=200, mode="RGBA")
    meta, png_bytes = parser.prepare_for_ocr(rgba_bytes, max_dim=100)

    assert meta.width == 100
    assert meta.height == 50
    assert meta.format_name == "PNG"
    with Image.open(io.BytesIO(png_bytes)) as normalized:
        assert normalized.size == (100, 50)
        assert normalized.mode == "RGB"


def test_image_parser_applies_exif_orientation() -> None:
    img = Image.new("RGB", (80, 40), "white")
    exif = Image.Exif()
    exif[274] = 6  # Orientation: Rotate 90 CW (width/height swap to 40x80)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif)

    meta, _ = ImageParser().prepare_for_ocr(buf.getvalue())
    assert (meta.width, meta.height) == (40, 80)


def test_image_parser_rejects_svg_or_corrupt_bytes() -> None:
    parser = ImageParser()
    with pytest.raises(Exception):
        parser.prepare_for_ocr(b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>')
    with pytest.raises(ValueError, match="empty"):
        parser.prepare_for_ocr(b"")


def test_extract_page_batch_dispatches_image_source_to_ocr_task(tmp_path: object) -> None:
    src_id = str(uuid.uuid4())
    nb_id = str(uuid.uuid4())
    png_bytes = _make_png(width=320, height=240)

    mock_source = MagicMock()
    mock_source.id = uuid.UUID(src_id)
    mock_source.notebook_id = uuid.UUID(nb_id)
    mock_source.type = "image"
    mock_source.title = "architecture.png"
    mock_source.storage_key = f"uploads/{nb_id}/{src_id}/architecture.png"
    mock_source.processed_units = 0
    mock_source.total_units = 2
    mock_source.meta = {}

    ocr_blocks = [
        Block(
            text="Visual Summary",
            kind="heading",
            heading_path=["Visual Summary"],
            page=1,
            bbox=(0.04, 0.04, 0.96, 0.2),
        ),
        Block(
            text="API gateway sends queries to pgvector and Redis.",
            kind="paragraph",
            heading_path=["Visual Summary"],
            page=1,
            bbox=(0.04, 0.2, 0.96, 0.96),
        ),
    ]

    mock_s3 = MagicMock()
    mock_redis = MagicMock()
    mock_redis.get.return_value = json.dumps([b.to_dict() for b in ocr_blocks])

    mock_ocr_async_result = MagicMock()
    mock_ocr_async_result.get.return_value = f"scratch:{src_id}:ocr:0"

    with patch("worker.tasks.ingestion_tasks.run_async") as mock_run_async, \
         patch("worker.tasks.ingestion_tasks.download_s3_bytes", return_value=png_bytes), \
         patch("worker.tasks.ingestion_tasks.get_s3_client", return_value=mock_s3), \
         patch("worker.tasks.ingestion_tasks.publish_event"), \
         patch("worker.tasks.ingestion_tasks.increment_source_units", return_value=(1, 2)), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch("worker.tasks.ocr_tasks.ocr_page_batch.apply_async", return_value=mock_ocr_async_result) as mock_ocr_call:

        def fake_run_async(coro: object) -> object:
            # Close unawaited coroutine cleanly in unit test stub
            close = getattr(coro, "close", None)
            if callable(close):
                close()
            if mock_run_async.call_count == 1:
                return mock_source
            return None

        mock_run_async.side_effect = fake_run_async

        scratch_key = extract_page_batch.run(src_id, 0, [1])

    assert scratch_key == f"scratch:{src_id}:batch:0"
    mock_s3.put_object.assert_called_once()
    assert mock_s3.put_object.call_args.kwargs["ContentType"] == "image/png"
    mock_ocr_call.assert_called_once_with(
        args=(src_id, 0, [1], [f"ocr-pages/{src_id}/0/image-1.png"]),
        kwargs={"task_mode": "image"},
        queue="ingest_ocr_gpu",
    )
    saved_blocks = json.loads(mock_redis.set.call_args.args[1])
    assert [b["text"] for b in saved_blocks] == [
        "Visual Summary",
        "API gateway sends queries to pgvector and Redis.",
    ]
    assert saved_blocks[0]["char_span"] is not None
