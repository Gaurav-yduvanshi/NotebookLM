from __future__ import annotations

import io
import json
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from worker.ingestion.models import Block
from worker.tasks.ocr_tasks import ocr_page_batch


def _png_bytes() -> bytes:
    image = Image.new("RGB", (20, 10), "white")
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def test_ocr_task_runs_on_dedicated_queue() -> None:
    assert ocr_page_batch.queue == "ingest_ocr_gpu"


def test_ocr_task_stores_page_blocks_in_ocr_scratch_key() -> None:
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(_png_bytes())}
    mock_redis = MagicMock()
    expected_blocks = [
        Block(
            text="Scanned page text",
            kind="paragraph",
            page=2,
            bbox=(0.1, 0.2, 0.8, 0.3),
        )
    ]

    with patch("worker.tasks.ocr_tasks.boto3.client", return_value=mock_s3), \
         patch("worker.tasks.ocr_tasks._paddle_blocks", return_value=expected_blocks), \
         patch("worker.tasks.ocr_tasks.get_redis_client", return_value=mock_redis):
        scratch_key = ocr_page_batch.run(
            "source-1",
            3,
            [2],
            ["ocr-pages/source-1/3/2.png"],
        )

    assert scratch_key == "scratch:source-1:ocr:3"
    mock_s3.get_object.assert_called_once_with(
        Bucket="notebook-scratch",
        Key="ocr-pages/source-1/3/2.png",
    )
    mock_redis.set.assert_called_once_with(
        scratch_key,
        json.dumps([block.to_dict() for block in expected_blocks]),
        ex=86400,
    )


def test_ocr_task_falls_back_to_tesseract_when_paddle_fails() -> None:
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(_png_bytes())}
    mock_redis = MagicMock()
    fallback_blocks = [Block(text="recognized", kind="paragraph", page=1)]

    with patch("worker.tasks.ocr_tasks.boto3.client", return_value=mock_s3), \
         patch("worker.tasks.ocr_tasks._paddle_blocks", side_effect=RuntimeError("Paddle unavailable")), \
         patch("worker.tasks.ocr_tasks._tesseract_blocks", return_value=fallback_blocks) as tesseract, \
         patch("worker.tasks.ocr_tasks.get_redis_client", return_value=mock_redis):
        ocr_page_batch.run("source-1", 0, [1], ["page.png"])

    tesseract.assert_called_once()
    assert json.loads(mock_redis.set.call_args.args[1])[0]["text"] == "recognized"


def test_ocr_task_falls_back_when_paddle_returns_no_text() -> None:
    mock_s3 = MagicMock()
    mock_s3.get_object.return_value = {"Body": io.BytesIO(_png_bytes())}
    mock_redis = MagicMock()

    with patch("worker.tasks.ocr_tasks.boto3.client", return_value=mock_s3), \
         patch("worker.tasks.ocr_tasks._paddle_blocks", return_value=[]), \
         patch(
             "worker.tasks.ocr_tasks._tesseract_blocks",
             return_value=[Block(text="recognized", kind="paragraph", page=1)],
         ) as tesseract, \
         patch("worker.tasks.ocr_tasks.get_redis_client", return_value=mock_redis):
        ocr_page_batch.run("source-1", 0, [1], ["page.png"])

    tesseract.assert_called_once()
    assert json.loads(mock_redis.set.call_args.args[1])[0]["text"] == "recognized"


def test_ocr_task_rejects_mismatched_page_and_image_lists() -> None:
    with patch("worker.tasks.ocr_tasks.boto3.client") as s3_client, \
         pytest.raises(ValueError, match="same length"):
        ocr_page_batch.run("source-1", 0, [1, 2], ["page.png"])
    s3_client.assert_not_called()
