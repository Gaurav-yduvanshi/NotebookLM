"""
worker/tasks/ocr_tasks.py
==========================
OCR tasks running on the `ingest_ocr_gpu` queue (worker-ml image).
"""
from __future__ import annotations

import io
import json
import logging
import os
from typing import Any

import boto3
from app.core.metrics import instrument_celery_task
from app.core.tracing import start_span
from botocore.config import Config
from PIL import Image

from worker.celery_app import app
from worker.ingestion.events import get_redis_client
from worker.ingestion.models import Block

log = logging.getLogger(__name__)
_paddle_ocr: tuple[bool, Any] | None = None


def _normalized_bbox(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    image_width: int,
    image_height: int,
) -> tuple[float, float, float, float]:
    return (
        max(0.0, min(1.0, x0 / image_width)),
        max(0.0, min(1.0, y0 / image_height)),
        max(0.0, min(1.0, x1 / image_width)),
        max(0.0, min(1.0, y1 / image_height)),
    )


def _get_paddle_ocr(use_gpu: bool) -> Any:
    global _paddle_ocr
    if _paddle_ocr is None or _paddle_ocr[0] != use_gpu:
        from paddleocr import PaddleOCR

        _paddle_ocr = (use_gpu, PaddleOCR(use_gpu=use_gpu, show_log=False))
    return _paddle_ocr[1]


def _paddle_blocks(image: Image.Image, page: int, use_gpu: bool) -> list[Block]:
    import numpy as np

    image_width, image_height = image.size
    result = _get_paddle_ocr(use_gpu).ocr(np.asarray(image), cls=True)
    if not result or not result[0]:
        return []

    blocks: list[Block] = []
    for line in result[0]:
        if not line or len(line) < 2:
            continue
        polygon, recognition = line
        text = str(recognition[0]).strip()
        if not text:
            continue
        xs = [float(point[0]) for point in polygon]
        ys = [float(point[1]) for point in polygon]
        blocks.append(
            Block(
                text=text,
                kind="paragraph",
                page=page,
                bbox=_normalized_bbox(
                    min(xs), min(ys), max(xs), max(ys), image_width, image_height
                ),
            )
        )
    return blocks


def _tesseract_blocks(image: Image.Image, page: int) -> list[Block]:
    import pytesseract
    from pytesseract import Output

    image_width, image_height = image.size
    data = pytesseract.image_to_data(
        image,
        lang=os.getenv("TESSERACT_LANG", "eng+hin"),
        output_type=Output.DICT,
    )
    blocks: list[Block] = []
    for index, raw_text in enumerate(data["text"]):
        text = raw_text.strip()
        if not text:
            continue
        try:
            confidence = float(data["conf"][index])
        except (TypeError, ValueError):
            continue
        if confidence < 0:
            continue

        x0 = int(data["left"][index])
        y0 = int(data["top"][index])
        x1 = x0 + int(data["width"][index])
        y1 = y0 + int(data["height"][index])
        blocks.append(
            Block(
                text=text,
                kind="paragraph",
                page=page,
                bbox=_normalized_bbox(x0, y0, x1, y1, image_width, image_height),
            )
        )
    return blocks


@app.task(
    queue="ingest_ocr_gpu",
    bind=True,
    max_retries=3,
    name="worker.tasks.ocr_tasks.ocr_page_batch",
    autoretry_for=(Exception,),
    retry_backoff=True,
)
@instrument_celery_task("ocr_page_batch", "ingest_ocr_gpu")
def ocr_page_batch(
    self: Any,
    source_id: str,
    batch_idx: int,
    pages: list[int],
    image_keys: list[str],
) -> str:
    """
    OCR rendered page images with PaddleOCR, falling back to Tesseract.

    The page blocks are stored in a separate scratch key so the I/O worker can
    merge them with text and table blocks extracted by PyMuPDF.
    """
    if len(pages) != len(image_keys):
        raise ValueError("pages and image_keys must have the same length")

    s3 = boto3.client(
        "s3",
        endpoint_url=os.getenv("S3_ENDPOINT_URL", "http://localhost:9000"),
        aws_access_key_id=os.getenv("S3_ACCESS_KEY_ID", "minioadmin"),
        aws_secret_access_key=os.getenv("S3_SECRET_ACCESS_KEY", "minioadmin123"),
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )
    bucket = os.getenv("S3_BUCKET_SCRATCH", "notebook-scratch")
    use_gpu = os.getenv("PADDLE_USE_GPU", "0") == "1"
    blocks: list[Block] = []

    with start_span(
        "ocr.page_batch",
        tracer_name="notebook_clone.ocr",
        attributes={
            "source.id": source_id,
            "ocr.batch_idx": batch_idx,
            "ocr.page_count": len(pages),
            "ocr.gpu": use_gpu,
        },
    ) as span:
        for page, image_key in zip(pages, image_keys, strict=True):
            image_bytes = s3.get_object(Bucket=bucket, Key=image_key)["Body"].read()
            with Image.open(io.BytesIO(image_bytes)) as source_image:
                image = source_image.convert("RGB")
            try:
                page_blocks = _paddle_blocks(image, page, use_gpu)
            except Exception:
                log.warning(
                    "PaddleOCR failed; using Tesseract",
                    extra={"source_id": source_id, "page": page},
                    exc_info=True,
                )
                page_blocks = _tesseract_blocks(image, page)
            else:
                if not page_blocks:
                    page_blocks = _tesseract_blocks(image, page)
            blocks.extend(page_blocks)
        if span is not None:
            span.set_attribute("ocr.blocks", len(blocks))

    blocks.sort(key=lambda block: (block.page or 0, (block.bbox or (0, 0, 0, 0))[1]))
    scratch_key = f"scratch:{source_id}:ocr:{batch_idx}"
    get_redis_client().set(
        scratch_key,
        json.dumps([block.to_dict() for block in blocks]),
        ex=86400,
    )
    log.info(
        "ocr_page_batch.done",
        extra={
            "source_id": source_id,
            "batch_idx": batch_idx,
            "pages": pages,
            "blocks": len(blocks),
            "gpu": use_gpu,
        },
    )
    return scratch_key
