"""
worker/tasks/ingestion_tasks.py
================================
Two-stage resumable fan-out orchestration for document ingestion.

Stage 1 Chord: Parallel page-batch block extraction (ingest_io queue)
  → chunk_and_dispatch_embeddings (coordinator)

Stage 2 Chord: Batched embedding + child chunk insertion (ingest_io queue)
  → finalize_source_ingestion

All chords attach .on_error(handle_ingestion_failure) to prevent zombie 'parsing' states.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
from typing import Any

from celery import chord, shared_task

from worker.celery_app import app
from worker.ingestion import Block, PyMuPDFParser, StructureAwareChunker

log = logging.getLogger(__name__)


# ── Helpers (stubbed; implemented fully Day 5) ────────────────────────────────

def mark_source_failed(source_id: str, error: str) -> None:
    """Update sources.status = 'failed' and sources.error in DB."""
    log.error("source_failed", source_id=source_id, error=error)


def publish_event(source_id: str, event: str, **kwargs: Any) -> None:
    """Publish a structured event to the Redis Stream `source:events:{source_id}`."""
    log.info("publish_event", source_id=source_id, event=event, **kwargs)


def set_source_units(source_id: str, total_units: int) -> None:
    """Set sources.total_units in DB."""
    log.info("set_source_units", source_id=source_id, total_units=total_units)


def increment_source_units(source_id: str, delta: int) -> None:
    """Increment sources.processed_units by delta in DB."""
    log.debug("increment_source_units", source_id=source_id, delta=delta)


def chunk_list(lst: list, size: int) -> list[list]:
    """Split list into sub-lists of at most `size` items."""
    return [lst[i : i + size] for i in range(0, len(lst), size)]


# ── Error callback ────────────────────────────────────────────────────────────

@app.task(queue="ingest_io", name="worker.tasks.ingestion_tasks.handle_ingestion_failure")
def handle_ingestion_failure(request: Any, exc: Exception, traceback: str, source_id: str) -> None:
    """
    Error callback attached to both chords via .on_error().
    Ensures any failed worker transitions source to 'failed' and notifies SSE clients.
    """
    error_msg = str(exc)
    log.error(
        "ingestion_chord_failed",
        source_id=source_id,
        error=error_msg,
        task_id=request.id if hasattr(request, "id") else None,
    )
    mark_source_failed(source_id, error=error_msg)
    publish_event(source_id, "source.failed", error=error_msg)


# ── Stage 0: Orchestrator ─────────────────────────────────────────────────────

@app.task(queue="ingest_io", name="worker.tasks.ingestion_tasks.orchestrate_source_ingestion")
def orchestrate_source_ingestion(source_id: str) -> None:
    """
    Entry point called by the API after upload confirmation.
    1. Verify S3 object via magic-byte inspection and compute SHA-256 content_hash.
    2. Determine total page count N.
    3. Dispatch Stage 1 Chord: parallel page-batch extraction.
    """
    log.info("orchestrate_source_ingestion.start", source_id=source_id)

    # TODO Day 5: Pull source record from DB to get storage_key + source_type
    # TODO Day 5: Fetch object from MinIO, verify magic bytes, compute content_hash
    # TODO Day 5: Detect total_pages (PyMuPDF for PDF, python-pptx for PPTX, etc.)

    # ── Placeholder values for skeleton wiring ────────────────────────────────
    total_pages = 1  # Replaced Day 5 with real page count
    batch_size = int(os.getenv("INGESTION_PAGE_BATCH_SIZE", "10"))

    page_batches = [
        (idx, list(range(i, min(i + batch_size, total_pages))))
        for idx, i in enumerate(range(0, total_pages, batch_size))
    ]

    # total_units = total_pages * 2 (50% extraction weight, 50% embedding weight)
    set_source_units(source_id, total_units=total_pages * 2)
    publish_event(source_id, "source.parsing", processed=0, total=total_pages * 2)

    # Stage 1 Chord: parallel batch extraction
    extraction_header = [
        extract_page_batch.s(source_id, batch_idx, pages).set(queue="ingest_io")
        for batch_idx, pages in page_batches
    ]
    callback = (
        chunk_and_dispatch_embeddings.s(source_id)
        .set(queue="ingest_io")
        .on_error(handle_ingestion_failure.s(source_id))
    )
    chord(extraction_header, callback).apply_async()
    log.info("orchestrate_source_ingestion.chord_dispatched", source_id=source_id, batches=len(page_batches))


# ── Stage 1 Task: Page batch extraction ──────────────────────────────────────

@app.task(
    queue="ingest_io",
    bind=True,
    max_retries=3,
    name="worker.tasks.ingestion_tasks.extract_page_batch",
    autoretry_for=(Exception,),
    retry_backoff=True,
)
def extract_page_batch(self: Any, source_id: str, batch_idx: int, pages: list[int]) -> str:
    """
    Extract text blocks and bounding boxes from a batch of pages.
    - Uses PyMuPDF for text + rotation-safe bbox extraction.
    - Scanned pages (text_density < 0.1) are dispatched to ingest_ocr_gpu.
    - Serializes list[Block] to JSON and writes to scratch key in Redis/S3.

    Returns:
        scratch_key (str): Redis/S3 key where serialized blocks are stored.
    """
    log.info("extract_page_batch.start", source_id=source_id, batch_idx=batch_idx, pages=pages)

    # TODO Day 5: Implement actual PyMuPDF extraction + OCR routing
    # Placeholder: write an empty block list to the scratch key
    scratch_key = f"scratch:{source_id}:batch:{batch_idx}"
    blocks_payload = json.dumps([])  # list[Block] serialized as dicts

    # TODO Day 5: Write to Redis or S3 scratch bucket
    # redis_client.set(scratch_key, blocks_payload, ex=86400)  # 24-hour TTL

    increment_source_units(source_id, delta=len(pages))
    publish_event(source_id, "source.progress", stage="parsing", batch_idx=batch_idx)

    log.info("extract_page_batch.done", source_id=source_id, batch_idx=batch_idx, scratch_key=scratch_key)
    return scratch_key


# ── Stage 1 Coordinator: Chunk + dispatch embeddings ─────────────────────────

@app.task(
    queue="ingest_io",
    name="worker.tasks.ingestion_tasks.chunk_and_dispatch_embeddings",
)
def chunk_and_dispatch_embeddings(scratch_keys: list[str], source_id: str) -> None:
    """
    Coordinator task — callback for Stage 1 chord.
    1. Load all batch blocks from scratch_keys in ascending batch_idx order.
    2. Run single-pass StructureAwareChunker → parent_chunks, child_chunks.
    3. Bulk insert parent_chunks in a single DB transaction.
    4. Dispatch Stage 2 chord: embed + index child chunks in batches of 64.
    """
    log.info("chunk_and_dispatch_embeddings.start", source_id=source_id, scratch_keys=len(scratch_keys))

    # TODO Day 5: Load blocks from scratch keys, run StructureAwareChunker
    # TODO Day 5: Bulk insert parent_chunks
    children: list[dict] = []  # Replaced Day 5 with real child chunks

    child_batches = chunk_list(children, size=64)
    if not child_batches:
        # No children — finalize immediately (e.g., empty/corrupt source)
        finalize_source_ingestion.apply_async(args=([[]], source_id))
        return

    embed_header = [
        embed_and_index_batch.s(source_id, batch).set(queue="ingest_io")
        for batch in child_batches
    ]
    finalizer = (
        finalize_source_ingestion.s(source_id)
        .set(queue="ingest_io")
        .on_error(handle_ingestion_failure.s(source_id))
    )
    chord(embed_header, finalizer).apply_async()
    log.info("chunk_and_dispatch_embeddings.chord_dispatched", source_id=source_id, batches=len(child_batches))


# ── Stage 2 Task: Embed + index child chunk batch ────────────────────────────

@app.task(
    queue="ingest_io",
    bind=True,
    max_retries=3,
    name="worker.tasks.ingestion_tasks.embed_and_index_batch",
    autoretry_for=(Exception,),
    retry_backoff=True,
)
def embed_and_index_batch(self: Any, source_id: str, child_batch: list[dict]) -> int:
    """
    Embed a batch of child chunks and insert into DB.
    - Checks embedding_cache by chunk_hash to avoid redundant embedding calls.
    - Computes contextual embedding input: "[Document: {title} | Section: {path}] {text}"
    - Bulk inserts child_chunks with clean `text` and separate `section_path`.

    Returns:
        int: Number of child chunks processed in this batch.
    """
    log.info("embed_and_index_batch.start", source_id=source_id, batch_size=len(child_batch))

    # TODO Day 5: Check embedding_cache, call sentence-transformers/OpenAI, bulk insert

    increment_source_units(source_id, delta=len(child_batch))
    publish_event(source_id, "source.progress", stage="embedding")

    log.info("embed_and_index_batch.done", source_id=source_id, indexed=len(child_batch))
    return len(child_batch)


# ── Stage 2 Finalizer ─────────────────────────────────────────────────────────

@app.task(
    queue="ingest_io",
    name="worker.tasks.ingestion_tasks.finalize_source_ingestion",
)
def finalize_source_ingestion(batch_counts: list[int], source_id: str) -> None:
    """
    Final callback for Stage 2 chord.
    1. Generate 400-token map_summary (key themes, entities, thesis) via LLM.
    2. Update sources.status = 'ready', store map_summary, clean up scratch keys.
    3. Increment notebooks.notebook_version (for client cache invalidation).
    4. Publish 'source.ready' to Redis Stream.
    """
    total_chunks = sum(batch_counts)
    log.info("finalize_source_ingestion.start", source_id=source_id, total_chunks=total_chunks)

    # TODO Day 5: LLM map_summary generation
    # TODO Day 5: Update source status in DB
    # TODO Day 5: Increment notebook_version
    # TODO Day 5: Delete scratch keys

    publish_event(source_id, "source.ready", total_chunks=total_chunks)
    log.info("finalize_source_ingestion.done", source_id=source_id)
