"""
worker/tasks/ocr_tasks.py
==========================
OCR tasks running on the `ingest_ocr_gpu` queue (worker-ml image).
Handles scanned PDF pages with low text density (<50 chars).
"""
from __future__ import annotations

import logging
from typing import Any

from worker.celery_app import app

log = logging.getLogger(__name__)


@app.task(
    queue="ingest_ocr_gpu",
    bind=True,
    max_retries=3,
    name="worker.tasks.ocr_tasks.ocr_page_batch",
    autoretry_for=(Exception,),
    retry_backoff=True,
)
def ocr_page_batch(
    self: Any,
    source_id: str,
    batch_idx: int,
    pages: list[int],
    image_keys: list[str],
) -> str:
    """
    Run PaddleOCR (GPU) or Tesseract (CPU fallback) on rendered page images.

    Args:
        source_id: UUID of the source being ingested.
        batch_idx: Page batch index (for ordered scratch key assembly).
        pages: 1-indexed page numbers being processed.
        image_keys: S3 keys for pre-rendered page PNG images.

    Returns:
        scratch_key (str): S3/Redis key storing the extracted list[Block] JSON.

    Notes:
        - Word-level bounding boxes are extracted and rotation-normalized.
        - PADDLE_USE_GPU env var controls GPU vs CPU mode.
    """
    import os
    log.info("ocr_page_batch.start", source_id=source_id, batch_idx=batch_idx, pages=pages)

    use_gpu = os.getenv("PADDLE_USE_GPU", "0") == "1"

    # TODO Week 3: Initialize PaddleOCR with use_gpu flag
    # TODO Week 3: For each image_key: download from S3, run OCR, normalize bboxes
    # TODO Week 3: Serialize blocks and write to scratch key

    scratch_key = f"scratch:{source_id}:batch:{batch_idx}"
    log.info("ocr_page_batch.done", source_id=source_id, batch_idx=batch_idx, gpu=use_gpu)
    return scratch_key
