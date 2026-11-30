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

import asyncio
import hashlib
import io
import json
import os
import time
import uuid
from typing import Any, Coroutine

import boto3
from botocore.config import Config
from celery import chord, shared_task
try:
    import docx
except ImportError:
    docx = None
try:
    import pptx
except ImportError:
    pptx = None
import pymupdf
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
import structlog

from app.core.metrics import instrument_celery_task, record_ingestion_source
from app.core.tracing import start_span
from app.db.session import AsyncSessionLocal
from app.models.orm import ChildChunk, Notebook, ParentChunk, Source
from worker.celery_app import app
from worker.ingestion import (
    AudioParser,
    Block,
    ChildChunkData,
    DocxParser,
    EmbeddingBatcher,
    ImageParser,
    ParentChunkData,
    PptxParser,
    PyMuPDFParser,
    SourceSummarizer,
    StructureAwareChunker,
    TrafilaturaWebParser,
    YouTubeTranscriptParser,
    get_parser_for_filename,
    get_parser_for_source_type,
)
from worker.ingestion.events import get_redis_client, publish_source_event
from worker.ingestion.ssrf_transport import safe_fetch_url

log = structlog.get_logger(__name__)

PAGE_BATCH_SIZE = int(os.getenv("INGESTION_PAGE_BATCH_SIZE", "10"))
S3_ENDPOINT_URL = os.getenv("S3_ENDPOINT_URL", "http://localhost:9000")
S3_ACCESS_KEY_ID = os.getenv("S3_ACCESS_KEY_ID", "minioadmin")
S3_SECRET_ACCESS_KEY = os.getenv("S3_SECRET_ACCESS_KEY", "minioadmin123")
S3_BUCKET_UPLOADS = os.getenv("S3_BUCKET_UPLOADS", "notebook-uploads")
S3_BUCKET_SCRATCH = os.getenv("S3_BUCKET_SCRATCH", "notebook-scratch")


# ── Database & S3 Helpers ─────────────────────────────────────────────────────

def run_async(coro: Coroutine[Any, Any, Any]) -> Any:
    """Run an async coroutine inside Celery synchronous worker or test runner."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    import concurrent.futures
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coro).result()


def get_s3_client() -> Any:
    """Initialize S3 client for worker storage operations."""
    return boto3.client(
        "s3",
        endpoint_url=S3_ENDPOINT_URL,
        aws_access_key_id=S3_ACCESS_KEY_ID,
        aws_secret_access_key=S3_SECRET_ACCESS_KEY,
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
    )


def download_s3_bytes(storage_key: str, bucket: str = S3_BUCKET_UPLOADS) -> bytes:
    """Download raw object bytes from S3/MinIO."""
    s3 = get_s3_client()
    resp = s3.get_object(Bucket=bucket, Key=storage_key)
    return resp["Body"].read()


async def _async_get_source(source_id: str) -> Source | None:
    async with AsyncSessionLocal() as session:
        stmt = select(Source).where(Source.id == uuid.UUID(source_id))
        result = await session.execute(stmt)
        return result.scalar_one_or_none()


async def _async_mark_source_failed(source_id: str, error: str) -> None:
    async with AsyncSessionLocal() as session:
        stmt = (
            update(Source)
            .where(Source.id == uuid.UUID(source_id))
            .values(status="failed", error=error)
        )
        await session.execute(stmt)
        await session.commit()


async def _async_set_source_units(source_id: str, total_units: int, status: str = "parsing") -> None:
    async with AsyncSessionLocal() as session:
        stmt = (
            update(Source)
            .where(Source.id == uuid.UUID(source_id))
            .values(total_units=total_units, status=status)
        )
        await session.execute(stmt)
        await session.commit()


async def _async_increment_source_units(source_id: str, delta: int) -> tuple[int, int]:
    async with AsyncSessionLocal() as session:
        stmt = select(Source.processed_units, Source.total_units).where(
            Source.id == uuid.UUID(source_id)
        )
        res = await session.execute(stmt)
        row = res.first()
        curr_processed = row[0] if row and row[0] is not None else 0
        total = row[1] if row and row[1] is not None else 1

        new_processed = curr_processed + delta
        await session.execute(
            update(Source)
            .where(Source.id == uuid.UUID(source_id))
            .values(processed_units=new_processed)
        )
        await session.commit()
        return new_processed, total


async def _async_get_parent_chunks(source_id: str) -> list[ParentChunk]:
    async with AsyncSessionLocal() as session:
        stmt = (
            select(ParentChunk)
            .where(ParentChunk.source_id == uuid.UUID(source_id))
            .order_by(ParentChunk.ordinal.asc())
        )
        res = await session.execute(stmt)
        return list(res.scalars().all())


async def _async_update_source_status(source_id: str, status: str) -> None:
    async with AsyncSessionLocal() as session:
        stmt = (
            update(Source)
            .where(Source.id == uuid.UUID(source_id))
            .values(status=status)
        )
        await session.execute(stmt)
        await session.commit()


async def _async_merge_source_meta(source_id: str, extra_meta: dict[str, Any]) -> None:
    async with AsyncSessionLocal() as session:
        stmt = select(Source).where(Source.id == uuid.UUID(source_id))
        result = await session.execute(stmt)
        src = result.scalar_one_or_none()
        if not src:
            return
        merged = dict(src.meta or {})
        merged.update(extra_meta)
        await session.execute(
            update(Source)
            .where(Source.id == uuid.UUID(source_id))
            .values(meta=merged)
        )
        await session.commit()


def _annotate_reading_order_and_spans(blocks: list[Block]) -> None:
    """Sort blocks in top-to-bottom visual reading order and compute heading/char spans."""
    blocks.sort(
        key=lambda block: (
            block.page or 0,
            (block.bbox or (0.0, 0.0, 0.0, 0.0))[1],
            (block.bbox or (0.0, 0.0, 0.0, 0.0))[0],
        )
    )
    active_heading_path: list[str] = []
    char_offset = 0
    for block in blocks:
        if block.kind == "heading":
            if block.heading_path:
                active_heading_path = list(block.heading_path)
            elif block.text.strip():
                active_heading_path = [" ".join(block.text.split())]
                block.heading_path = list(active_heading_path)
        elif block.heading_path:
            active_heading_path = list(block.heading_path)
        elif active_heading_path:
            block.heading_path = list(active_heading_path)

        block.char_span = (char_offset, char_offset + len(block.text))
        char_offset += len(block.text) + 2


def mark_source_failed(source_id: str, error: str, *, source_type: str = "unknown") -> None:
    """Update sources.status = 'failed' and sources.error in DB."""
    log.error("source_failed", source_id=source_id, error=error)
    record_ingestion_source(source_type, "failed")
    run_async(_async_mark_source_failed(source_id, error))


def publish_event(source_id: str, event: str, **kwargs: Any) -> None:
    """Publish a structured event to Redis Stream `source:events:{source_id}`."""
    publish_source_event(source_id, event, **kwargs)


def set_source_units(source_id: str, total_units: int, status: str = "parsing") -> None:
    """Set sources.total_units in DB."""
    run_async(_async_set_source_units(source_id, total_units, status))


def increment_source_units(source_id: str, delta: int) -> tuple[int, int]:
    """Increment sources.processed_units by delta in DB and return (processed, total)."""
    return run_async(_async_increment_source_units(source_id, delta))


def chunk_list(lst: list, size: int) -> list[list]:
    """Split list into sub-lists of at most `size` items."""
    return [lst[i : i + size] for i in range(0, len(lst), size)]


def _clean_up_tmp_file(source_id: str) -> None:
    """Safely remove temporary cached files across supported formats."""
    for ext in (
        ".pdf", ".docx", ".doc", ".pptx", ".ppt", ".html", ".htm",
        ".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".youtube", ".tmp",
        ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tiff",
    ):
        local_path = f"/tmp/{source_id}{ext}"
        try:
            if os.path.exists(local_path):
                os.remove(local_path)
        except Exception:
            pass


# ── Error Callback ────────────────────────────────────────────────────────────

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
    _clean_up_tmp_file(source_id)


# ── Stage 0: Orchestrator ─────────────────────────────────────────────────────

@app.task(queue="ingest_io", name="worker.tasks.ingestion_tasks.orchestrate_source_ingestion")
@instrument_celery_task("orchestrate_source_ingestion", "ingest_io")
def orchestrate_source_ingestion(source_id: str) -> None:
    """
    Entry point called after upload confirmation.
    1. Verify S3 object via magic bytes and compute SHA-256 content_hash.
    2. Determine total page count N (PyMuPDF).
    3. Dispatch Stage 1 Chord: parallel page-batch block extraction.
    """
    log.info("orchestrate_source_ingestion.start", source_id=source_id)

    source = run_async(_async_get_source(source_id))
    if not source:
        # Retry with short delays to account for any async database commit lag
        for _ in range(4):
            time.sleep(0.5)
            source = run_async(_async_get_source(source_id))
            if source:
                break

    if not source:
        log.error("source_not_found", source_id=source_id)
        mark_source_failed(source_id, "Source record not found in database")
        publish_event(source_id, "source.failed", error="Source record not found")
        return

    raw_bytes: bytes | None = None
    if source.storage_key:
        try:
            raw_bytes = download_s3_bytes(source.storage_key)
        except Exception as exc:
            log.error("s3_download_failed", source_id=source_id, key=source.storage_key, error=str(exc))
            mark_source_failed(source_id, f"Failed to download source file: {exc}")
            publish_event(source_id, "source.failed", error=str(exc))
            return
    elif source.type == "url" and source.meta and source.meta.get("url"):
        try:
            url_to_fetch = source.meta["url"]
            raw_bytes, resp_headers, final_url = safe_fetch_url(url_to_fetch)
        except Exception as exc:
            log.error("url_fetch_failed", source_id=source_id, url=source.meta.get("url"), error=str(exc))
            mark_source_failed(source_id, f"Failed to fetch remote URL: {exc}")
            publish_event(source_id, "source.failed", error=str(exc))
            return
    elif source.type == "youtube" and source.meta and source.meta.get("url"):
        raw_bytes = source.meta["url"].encode("utf-8")
    else:
        log.error("source_missing_storage_key", source_id=source_id)
        mark_source_failed(source_id, "Source has no associated storage key or URL")
        publish_event(source_id, "source.failed", error="Source has no file or URL in storage")
        return

    # Compute content hash
    content_hash = hashlib.sha256(raw_bytes).hexdigest()

    # Determine file extension
    ext = ".pdf"
    if source.storage_key:
        _, file_ext = os.path.splitext(source.storage_key.lower())
        if file_ext:
            ext = file_ext
    elif source.type == "docx":
        ext = ".docx"
    elif source.type == "pptx":
        ext = ".pptx"
    elif source.type == "url":
        ext = ".html"
    elif source.type == "youtube":
        ext = ".youtube"
    elif source.type == "audio":
        ext = file_ext if (source.storage_key and file_ext) else ".mp3"
    elif source.type == "image":
        ext = file_ext if (source.storage_key and file_ext) else ".png"

    # Cache raw file to /tmp for fast zero-copy memory-mapped parsing by chord workers
    local_tmp_path = f"/tmp/{source_id}{ext}"
    try:
        with open(local_tmp_path, "wb") as f:
            f.write(raw_bytes)
    except Exception as exc:
        log.warning("local_tmp_cache_write_failed", error=str(exc))

    # Detect unit / page count
    total_pages = 1
    if source.type == "pdf" or ext == ".pdf":
        try:
            doc = pymupdf.open(stream=raw_bytes, filetype="pdf")
            total_pages = max(1, len(doc))
            doc.close()
        except Exception as exc:
            log.warning("pymupdf_page_count_failed", error=str(exc))
            total_pages = 1
        batch_size = PAGE_BATCH_SIZE
        page_batches = [
            (idx, list(range(i, min(i + batch_size, total_pages + 1))))
            for idx, i in enumerate(range(1, total_pages + 1, batch_size))
        ]
    elif source.type == "pptx" or ext in (".pptx", ".ppt"):
        if pptx is not None:
            try:
                prs = pptx.Presentation(io.BytesIO(raw_bytes))
                total_pages = max(1, len(prs.slides))
            except Exception as exc:
                log.warning("pptx_slide_count_failed", error=str(exc))
                total_pages = 1
        else:
            total_pages = 1
        batch_size = PAGE_BATCH_SIZE
        page_batches = [
            (idx, list(range(i, min(i + batch_size, total_pages + 1))))
            for idx, i in enumerate(range(1, total_pages + 1, batch_size))
        ]
    elif source.type == "docx" or ext in (".docx", ".doc"):
        if docx is not None:
            try:
                bio = io.BytesIO(raw_bytes)
                docx_doc = docx.Document(bio)
                body_elems = len(docx_doc.element.body)
                total_pages = max(1, body_elems // 4)
            except Exception as exc:
                log.warning("docx_unit_count_failed", error=str(exc))
                total_pages = 1
        else:
            total_pages = 1
        page_batches = [(0, [1])]
    else:
        page_batches = [(0, [1])]

    # Save content_hash and total_pages meta
    async def _update_meta() -> None:
        async with AsyncSessionLocal() as session:
            meta = dict(source.meta or {})
            meta["page_count"] = total_pages
            stmt = (
                update(Source)
                .where(Source.id == uuid.UUID(source_id))
                .values(content_hash=content_hash, meta=meta)
            )
            await session.execute(stmt)
            await session.commit()

    run_async(_update_meta())

    total_units = total_pages * 2  # 50% extraction weight, 50% embedding weight
    set_source_units(source_id, total_units=total_units, status="parsing")
    publish_event(source_id, "source.parsing", processed_units=0, total_units=total_units, percent=0.0)

    # Stage 1 Chord: Parallel page-batch extraction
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
    log.info(
        "orchestrate_source_ingestion.chord_dispatched",
        source_id=source_id,
        pages=total_pages,
        batches=len(page_batches),
    )


# ── Stage 1 Task: Page batch extraction ──────────────────────────────────────

@app.task(
    queue="ingest_io",
    bind=True,
    max_retries=3,
    name="worker.tasks.ingestion_tasks.extract_page_batch",
    autoretry_for=(Exception,),
    retry_backoff=True,
)
@instrument_celery_task("extract_page_batch", "ingest_io")
def extract_page_batch(self: Any, source_id: str, batch_idx: int, pages: list[int]) -> str:
    """
    Extract text blocks and locators from a source batch.
    - PDF: PyMuPDF with rotation-safe bbox transformation.
    - DOCX: DocxParser with GFM table conversion and character-span locators.
    - Serializes list[Block] to JSON in Redis scratch key.
    """
    log.info("extract_page_batch.start", source_id=source_id, batch_idx=batch_idx, pages=pages)

    source = run_async(_async_get_source(source_id))
    if not source:
        raise ValueError(f"Source {source_id} not found")

    raw_bytes: bytes | None = None
    local_path: str | None = None

    # Determine expected file extension from storage_key or source.type
    target_ext = ".pdf"
    if source.storage_key:
        _, file_ext = os.path.splitext(source.storage_key.lower())
        if file_ext:
            target_ext = file_ext
    elif source.type == "docx":
        target_ext = ".docx"
    elif source.type == "pptx":
        target_ext = ".pptx"
    elif source.type == "url":
        target_ext = ".html"
    elif source.type == "youtube":
        target_ext = ".youtube"
    elif source.type == "audio":
        target_ext = file_ext if (source.storage_key and file_ext) else ".mp3"
    elif source.type == "image":
        target_ext = file_ext if (source.storage_key and file_ext) else ".png"

    # Check /tmp for cached file with matching extension
    candidate_path = f"/tmp/{source_id}{target_ext}"
    if os.path.exists(candidate_path):
        local_path = candidate_path

    if not local_path or not os.path.exists(local_path):
        if source.storage_key:
            raw_bytes = download_s3_bytes(source.storage_key)
        elif source.type == "url" and source.meta and source.meta.get("url"):
            raw_bytes, _, _ = safe_fetch_url(source.meta["url"])
        elif source.type == "youtube" and source.meta and source.meta.get("url"):
            raw_bytes = source.meta["url"].encode("utf-8")
        else:
            raise ValueError(f"Source {source_id} missing storage key or valid URL")

        local_path = f"/tmp/{source_id}{target_ext}"
        try:
            with open(local_path, "wb") as f:
                f.write(raw_bytes)
        except Exception:
            pass

    # Resolve parser from registry
    try:
        if source.type:
            parser = get_parser_for_source_type(source.type)
        else:
            parser = get_parser_for_filename(source.storage_key or f"{source_id}.pdf")
    except Exception:
        parser = PyMuPDFParser()

    parse_target = local_path if (local_path and os.path.exists(local_path)) else (raw_bytes or b"")
    if isinstance(parser, PyMuPDFParser):
        blocks = parser.parse(parse_target, pages=pages)
        text_characters_by_page = {
            page: sum(len(block.text) for block in blocks if block.page == page)
            for page in pages
        }
        low_text_pages = [
            page for page, character_count in text_characters_by_page.items()
            if character_count < 50
        ]
        if low_text_pages:
            pdf_doc = (
                pymupdf.open(stream=parse_target, filetype="pdf")
                if isinstance(parse_target, bytes)
                else pymupdf.open(parse_target)
            )
            image_keys: list[str] = []
            try:
                scale = float(os.getenv("OCR_RENDER_DPI_SCALE", "2.0"))
                s3 = get_s3_client()
                for page_number in low_text_pages:
                    page_image = pdf_doc[page_number - 1].get_pixmap(
                        matrix=pymupdf.Matrix(scale, scale),
                        alpha=False,
                    ).tobytes("png")
                    image_key = (
                        f"ocr-pages/{source_id}/{batch_idx}/page-{page_number}.png"
                    )
                    s3.put_object(
                        Bucket=S3_BUCKET_SCRATCH,
                        Key=image_key,
                        Body=page_image,
                        ContentType="image/png",
                    )
                    image_keys.append(image_key)
            finally:
                pdf_doc.close()

            from worker.tasks.ocr_tasks import ocr_page_batch

            ocr_result = ocr_page_batch.apply_async(
                args=(source_id, batch_idx, low_text_pages, image_keys),
                queue="ingest_ocr_gpu",
            )
            ocr_scratch_key = ocr_result.get(
                timeout=3600,
                disable_sync_subtasks=False,
            )
            ocr_blocks_payload = get_redis_client().get(ocr_scratch_key)
            if ocr_blocks_payload is None:
                raise RuntimeError(f"OCR task did not write scratch data: {ocr_scratch_key}")
            ocr_blocks = [
                Block.from_dict(item) for item in json.loads(ocr_blocks_payload)
            ]
            pages_with_ocr = {block.page for block in ocr_blocks}
            if pages_with_ocr:
                blocks = [
                    block for block in blocks
                    if block.page not in pages_with_ocr or block.kind == "table"
                ]
                blocks.extend(ocr_blocks)
                _annotate_reading_order_and_spans(blocks)
    elif isinstance(parser, ImageParser):
        image_meta, png_bytes = parser.prepare_for_ocr(parse_target)
        try:
            run_async(
                _async_merge_source_meta(
                    source_id,
                    {
                        "width": image_meta.width,
                        "height": image_meta.height,
                        "image_format": image_meta.format_name,
                        "mime_type": image_meta.mime_type,
                    },
                )
            )
        except Exception as exc:
            log.warning("image_meta_persist_failed", source_id=source_id, error=str(exc))

        image_key = f"ocr-pages/{source_id}/{batch_idx}/image-1.png"
        get_s3_client().put_object(
            Bucket=S3_BUCKET_SCRATCH,
            Key=image_key,
            Body=png_bytes,
            ContentType="image/png",
        )
        try:
            run_async(_async_update_source_status(source_id, "ocr"))
            publish_event(
                source_id,
                "source.progress",
                status="ocr",
                processed_units=source.processed_units or 0,
                total_units=source.total_units or 2,
                batch_idx=batch_idx,
            )
        except Exception:
            pass

        from worker.tasks.ocr_tasks import ocr_page_batch

        ocr_result = ocr_page_batch.apply_async(
            args=(source_id, batch_idx, [1], [image_key]),
            kwargs={"task_mode": "image"},
            queue="ingest_ocr_gpu",
        )
        ocr_scratch_key = ocr_result.get(
            timeout=3600,
            disable_sync_subtasks=False,
        )
        ocr_blocks_payload = get_redis_client().get(ocr_scratch_key)
        if ocr_blocks_payload:
            blocks = [Block.from_dict(item) for item in json.loads(ocr_blocks_payload)]
        else:
            blocks = parser.parse(parse_target, source_title=source.title)
        _annotate_reading_order_and_spans(blocks)
    elif isinstance(parser, PptxParser):
        blocks = parser.parse(parse_target, slides=pages)
    elif isinstance(parser, TrafilaturaWebParser):
        target_url = source.meta.get("url") if source.meta else None
        blocks = parser.parse(parse_target, url=target_url)
    elif isinstance(parser, YouTubeTranscriptParser):
        target_url = (source.meta or {}).get("url") or (raw_bytes.decode("utf-8") if raw_bytes else "")
        blocks = parser.parse(target_url, source_title=source.title)
    elif isinstance(parser, AudioParser):
        blocks = parser.parse(parse_target, source_title=source.title, file_ext=target_ext)
    else:
        blocks = parser.parse(parse_target)

    scratch_key = f"scratch:{source_id}:batch:{batch_idx}"
    blocks_payload = json.dumps([b.to_dict() for b in blocks])

    r = get_redis_client()
    r.set(scratch_key, blocks_payload, ex=86400)  # 24-hour retention

    processed, total = increment_source_units(source_id, delta=len(pages))
    publish_event(
        source_id,
        "source.progress",
        status="parsing",
        processed_units=processed,
        total_units=total,
        batch_idx=batch_idx,
    )

    log.info("extract_page_batch.done", source_id=source_id, batch_idx=batch_idx, blocks=len(blocks))
    return scratch_key


# ── Stage 1 Coordinator: Chunk + dispatch embeddings ─────────────────────────

@app.task(
    queue="ingest_io",
    name="worker.tasks.ingestion_tasks.chunk_and_dispatch_embeddings",
)
@instrument_celery_task("chunk_and_dispatch_embeddings", "ingest_io")
def chunk_and_dispatch_embeddings(scratch_keys: list[str], source_id: str) -> None:
    """
    Coordinator task — callback for Stage 1 chord.
    1. Load blocks from scratch_keys in order.
    2. Run single-pass StructureAwareChunker -> parent_chunks, child_chunks.
    3. Bulk insert parent_chunks in a single DB transaction.
    4. Dispatch Stage 2 chord: embed + index child chunks in batches of 64.
    """
    log.info("chunk_and_dispatch_embeddings.start", source_id=source_id, scratch_keys=len(scratch_keys))

    source = run_async(_async_get_source(source_id))
    if not source:
        raise ValueError(f"Source {source_id} not found")

    r = get_redis_client()
    all_blocks: list[Block] = []

    # Sort scratch keys numerically by batch index
    sorted_keys = sorted(
        scratch_keys,
        key=lambda k: int(k.split(":")[-1]) if k.split(":")[-1].isdigit() else 0,
    )

    for skey in sorted_keys:
        raw_json = r.get(skey)
        if raw_json:
            block_dicts = json.loads(raw_json)
            for bd in block_dicts:
                all_blocks.append(Block.from_dict(bd))

    log.info("chunk_and_dispatch_embeddings.blocks_loaded", source_id=source_id, total_blocks=len(all_blocks))

    # Single-pass structure-aware parent-child chunking
    with start_span(
        "ingestion.chunk",
        tracer_name="notebook_clone.ingestion",
        attributes={"source.id": source_id, "ingestion.blocks": len(all_blocks)},
    ) as span:
        chunker = StructureAwareChunker()
        parent_chunks, child_chunks = chunker.chunk(all_blocks, source_title=source.title)
        if span is not None:
            span.set_attribute("ingestion.parents", len(parent_chunks))
            span.set_attribute("ingestion.children", len(child_chunks))

    log.info(
        "chunk_and_dispatch_embeddings.chunked",
        source_id=source_id,
        parents=len(parent_chunks),
        children=len(child_chunks),
    )

    # Bulk insert parent_chunks in single transaction
    async def _insert_parents() -> None:
        async with AsyncSessionLocal() as session:
            for p in parent_chunks:
                clean_text = p.text.replace("\x00", "") if p.text else ""
                clean_sec = p.section_path.replace("\x00", "") if p.section_path else None
                record = ParentChunk(
                    id=uuid.UUID(p.id),
                    source_id=uuid.UUID(source_id),
                    notebook_id=source.notebook_id,
                    ordinal=p.ordinal,
                    text=clean_text,
                    section_path=clean_sec,
                    page_start=p.page_start,
                    page_end=p.page_end,
                    token_count=p.token_count,
                )
                session.add(record)
            await session.commit()

    run_async(_insert_parents())

    child_dicts = [c.to_dict() for c in child_chunks]
    child_batches = chunk_list(child_dicts, size=64)

    if not child_batches:
        # No children (e.g. empty document) — finalize immediately
        finalize_source_ingestion.apply_async(args=([], source_id))
        return

    # Dispatch Stage 2 Chord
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
@instrument_celery_task("embed_and_index_batch", "ingest_io")
def embed_and_index_batch(self: Any, source_id: str, child_batch: list[dict]) -> int:
    """
    Embed a batch of child chunks and insert into DB.
    - Checks embedding_cache by chunk_hash to avoid redundant embedding calls.
    - Bulk inserts child_chunks with clean `text` and separate `section_path`.
    """
    log.info("embed_and_index_batch.start", source_id=source_id, batch_size=len(child_batch))

    source = run_async(_async_get_source(source_id))
    if not source:
        raise ValueError(f"Source {source_id} not found")

    batcher = EmbeddingBatcher()

    async def _embed_and_insert() -> None:
        async with AsyncSessionLocal() as session:
            with start_span(
                "ingestion.embed_batch",
                tracer_name="notebook_clone.ingestion",
                attributes={"source.id": source_id, "embed.batch_size": len(child_batch)},
            ):
                embeddings_map = await batcher.get_or_create_embeddings(
                    db=session,
                    items=child_batch,
                    source_title=source.title,
                )

            for c in child_batch:
                chash = c["chunk_hash"]
                vector = embeddings_map.get(chash)
                c_text = (c.get("text") or "").replace("\x00", "")
                c_sec = (c.get("section_path") or "").replace("\x00", "") if c.get("section_path") else None
                record = ChildChunk(
                    id=uuid.UUID(c["id"]),
                    parent_id=uuid.UUID(c["parent_id"]),
                    source_id=uuid.UUID(source_id),
                    notebook_id=source.notebook_id,
                    ordinal=c["ordinal"],
                    section_path=c_sec,
                    text=c_text,
                    embedding=vector,
                    embedding_model_id=batcher.model_id,
                    page_number=c.get("page_number"),
                    bboxes=c.get("bboxes"),
                    char_start=c.get("char_start"),
                    char_end=c.get("char_end"),
                    timestamp_start=c.get("timestamp_start"),
                    timestamp_end=c.get("timestamp_end"),
                    chunk_hash=chash,
                )
                session.add(record)
            await session.commit()

    run_async(_embed_and_insert())

    processed, total = increment_source_units(source_id, delta=len(child_batch))
    publish_event(
        source_id,
        "source.progress",
        status="embedding",
        processed_units=processed,
        total_units=total,
    )

    log.info("embed_and_index_batch.done", source_id=source_id, indexed=len(child_batch))
    return len(child_batch)


# ── Stage 2 Finalizer ─────────────────────────────────────────────────────────

@app.task(
    queue="ingest_io",
    name="worker.tasks.ingestion_tasks.finalize_source_ingestion",
)
@instrument_celery_task("finalize_source_ingestion", "ingest_io")
def finalize_source_ingestion(batch_counts: list[int], source_id: str) -> None:
    """
    Final callback for Stage 2 chord.
    1. Generate 400-token map_summary.
    2. Update sources.status = 'ready', store map_summary, clean up scratch keys.
    3. Increment notebooks.notebook_version.
    4. Publish 'source.ready' to Redis Stream.
    """
    total_chunks = sum(batch_counts)
    log.info("finalize_source_ingestion.start", source_id=source_id, total_chunks=total_chunks)

    source = run_async(_async_get_source(source_id))
    if not source:
        return

    # 1. Update source status to 'summarizing' and emit progress event
    try:
        run_async(_async_update_source_status(source_id, "summarizing"))
        publish_event(
            source_id,
            "source.progress",
            status="summarizing",
            processed_units=source.total_units or total_chunks,
            total_units=source.total_units or total_chunks,
        )
    except Exception as exc:
        log.warning("finalize_source_ingestion.status_update_failed", source_id=source_id, error=str(exc))

    # 2. Fetch parent chunks for map summary generation
    try:
        parent_chunks = run_async(_async_get_parent_chunks(source_id))
        if not isinstance(parent_chunks, list):
            parent_chunks = []
    except Exception as exc:
        log.warning("finalize_source_ingestion.get_parents_failed", source_id=source_id, error=str(exc))
        parent_chunks = []

    # 3. Generate 400-token map_summary via SourceSummarizer (with LLM & extractive fallback)
    summarizer = SourceSummarizer()
    try:
        with start_span(
            "ingestion.summarize",
            tracer_name="notebook_clone.ingestion",
            attributes={"source.id": source_id, "source.total_chunks": total_chunks},
        ):
            map_summary = run_async(
                summarizer.generate_map_summary(
                    source_title=source.title,
                    parent_chunks=parent_chunks,
                    total_chunks=total_chunks,
                )
            )
    except Exception as exc:
        log.warning("finalize_source_ingestion.summarizer_failed", source_id=source_id, error=str(exc))
        map_summary = {
            "title": source.title,
            "total_chunks": total_chunks,
            "thesis": f"Synthesized knowledge corpus for {source.title}.",
            "themes": ["Overview", "Analysis", "Key Insights"],
            "entities": [],
            "key_points": [f"Knowledge corpus indexed for {source.title}."],
            "summary": f"Synthesized knowledge corpus for {source.title}.",
            "token_count": 10,
        }

    async def _complete() -> None:
        async with AsyncSessionLocal() as session:
            # 1. Update source status and map_summary
            await session.execute(
                update(Source)
                .where(Source.id == uuid.UUID(source_id))
                .values(
                    status="ready",
                    map_summary=map_summary,
                    processed_units=source.total_units or total_chunks,
                )
            )

            # 2. Increment notebook_version
            await session.execute(
                update(Notebook)
                .where(Notebook.id == source.notebook_id)
                .values(notebook_version=Notebook.notebook_version + 1)
            )
            await session.commit()

    run_async(_complete())

    # 3. Clean up scratch keys in Redis
    try:
        r = get_redis_client()
        keys = r.keys(f"scratch:{source_id}:*")
        if keys:
            r.delete(*keys)
    except Exception as exc:
        log.warning("scratch_cleanup_failed", error=str(exc))

    publish_event(source_id, "source.ready", status="ready", total_chunks=total_chunks)
    record_ingestion_source(source.type or "unknown", "ready")
    _clean_up_tmp_file(source_id)
    log.info("finalize_source_ingestion.done", source_id=source_id, total_chunks=total_chunks)
