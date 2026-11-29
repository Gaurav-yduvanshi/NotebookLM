"""
worker/tests/test_ingestion_chord.py
====================================
Tests for two-stage Celery chord document ingestion pipeline.
"""
from __future__ import annotations

import io
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pymupdf
import pytest

from app.models.orm import Source
from worker.ingestion.models import Block
from worker.tasks.ingestion_tasks import (
    chunk_and_dispatch_embeddings,
    embed_and_index_batch,
    extract_page_batch,
    finalize_source_ingestion,
    handle_ingestion_failure,
)


def create_sample_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=500, height=700)
    page.insert_text((50, 50), "1. Introduction to Systems", fontsize=16)
    page.insert_text((50, 100), "Distributed systems require fault-tolerant consensus.", fontsize=11)
    page.insert_text((50, 130), "Paxos and Raft are standard consensus protocols.", fontsize=11)
    b = doc.tobytes()
    doc.close()
    return b


def test_handle_ingestion_failure() -> None:
    """handle_ingestion_failure must mark source as failed in DB and publish event."""
    with patch("worker.tasks.ingestion_tasks.mark_source_failed") as mock_mark, \
         patch("worker.tasks.ingestion_tasks.publish_event") as mock_pub:
        request_mock = MagicMock(id="task-12345")
        exc = RuntimeError("Worker out of memory during PDF parse")

        handle_ingestion_failure(request_mock, exc, "traceback_str", "source-uuid-1")

        mock_mark.assert_called_once_with("source-uuid-1", error="Worker out of memory during PDF parse")
        mock_pub.assert_called_once_with(
            "source-uuid-1",
            "source.failed",
            error="Worker out of memory during PDF parse",
        )


def test_extract_page_batch_success() -> None:
    """extract_page_batch extracts blocks, writes scratch JSON, and publishes progress."""
    pdf_bytes = create_sample_pdf_bytes()
    mock_source = MagicMock()
    mock_source.storage_key = "some/key.pdf"

    mock_redis = MagicMock()

    with patch("worker.tasks.ingestion_tasks.run_async", return_value=mock_source), \
         patch("worker.tasks.ingestion_tasks.download_s3_bytes", return_value=pdf_bytes), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch("worker.tasks.ingestion_tasks.increment_source_units", return_value=(5, 20)), \
         patch("worker.tasks.ingestion_tasks.publish_event") as mock_pub:

        scratch_key = extract_page_batch("source-uuid-1", 0, [1])

        assert scratch_key == "scratch:source-uuid-1:batch:0"
        mock_redis.set.assert_called_once()
        args, kwargs = mock_redis.set.call_args
        assert args[0] == "scratch:source-uuid-1:batch:0"
        blocks_data = json.loads(args[1])
        assert len(blocks_data) >= 2

        mock_pub.assert_called_once_with(
            "source-uuid-1",
            "source.progress",
            status="parsing",
            processed_units=5,
            total_units=20,
            batch_idx=0,
        )


def test_extract_page_batch_routes_low_text_pdf_pages_to_ocr() -> None:
    doc = pymupdf.open()
    scanned_page = doc.new_page(width=500, height=700)
    scanned_page.insert_text((50, 50), "tiny")
    text_page = doc.new_page(width=500, height=700)
    text_page.insert_text(
        (50, 50),
        "This page has enough selectable PDF text to skip OCR and use native extraction.",
    )
    pdf_bytes = doc.tobytes()
    doc.close()

    mock_source = MagicMock()
    mock_source.type = "pdf"
    mock_source.storage_key = "uploads/scanned.pdf"
    mock_source.meta = {}
    mock_s3 = MagicMock()
    mock_redis = MagicMock()
    ocr_blocks = [
        Block(
            text="Recognized scanned page text.",
            kind="paragraph",
            page=1,
            bbox=(0.1, 0.1, 0.8, 0.2),
        )
    ]
    mock_redis.get.return_value = json.dumps([block.to_dict() for block in ocr_blocks])
    mock_ocr_result = MagicMock()
    mock_ocr_result.get.return_value = "scratch:source-ocr:ocr:0"

    with patch("worker.tasks.ingestion_tasks.run_async", return_value=mock_source), \
         patch("worker.tasks.ingestion_tasks.download_s3_bytes", return_value=pdf_bytes), \
         patch("worker.tasks.ingestion_tasks.get_s3_client", return_value=mock_s3), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch("worker.tasks.ingestion_tasks.increment_source_units", return_value=(2, 4)), \
         patch("worker.tasks.ingestion_tasks.publish_event"), \
         patch(
             "worker.tasks.ocr_tasks.ocr_page_batch.apply_async",
             return_value=mock_ocr_result,
         ) as dispatch_ocr:
        scratch_key = extract_page_batch("source-ocr", 0, [1, 2])

    assert scratch_key == "scratch:source-ocr:batch:0"
    mock_s3.put_object.assert_called_once()
    upload = mock_s3.put_object.call_args.kwargs
    assert upload["Bucket"] == "notebook-scratch"
    assert upload["Key"] == "ocr-pages/source-ocr/0/page-1.png"
    assert upload["ContentType"] == "image/png"
    dispatch_ocr.assert_called_once_with(
        args=(
            "source-ocr",
            0,
            [1],
            ["ocr-pages/source-ocr/0/page-1.png"],
        ),
        queue="ingest_ocr_gpu",
    )

    saved_blocks = json.loads(mock_redis.set.call_args.args[1])
    assert any(block["text"] == "Recognized scanned page text." for block in saved_blocks)
    assert any("selectable PDF text" in block["text"] for block in saved_blocks)


def test_extract_page_batch_propagates_heading_path_across_ocr_blocks() -> None:
    doc = pymupdf.open()
    doc.new_page(width=500, height=700)
    doc.new_page(width=500, height=700)
    pdf_bytes = doc.tobytes()
    doc.close()

    mock_source = MagicMock()
    mock_source.type = "pdf"
    mock_source.storage_key = "uploads/handwritten.pdf"
    mock_source.meta = {}
    mock_s3 = MagicMock()
    mock_redis = MagicMock()
    ocr_blocks = [
        Block(
            text="Clustering",
            kind="heading",
            heading_path=["Clustering"],
            page=1,
            bbox=(0.04, 0.04, 0.96, 0.15),
        ),
        Block(
            text="Grouping of data points.",
            kind="paragraph",
            heading_path=[],
            page=1,
            bbox=(0.04, 0.15, 0.96, 0.45),
        ),
        Block(
            text="Continued clustering notes on page 2.",
            kind="paragraph",
            heading_path=[],
            page=2,
            bbox=(0.04, 0.04, 0.96, 0.45),
        ),
    ]
    mock_redis.get.return_value = json.dumps([block.to_dict() for block in ocr_blocks])
    mock_ocr_result = MagicMock()
    mock_ocr_result.get.return_value = "scratch:source-hw:ocr:0"

    with patch("worker.tasks.ingestion_tasks.run_async", return_value=mock_source), \
         patch("worker.tasks.ingestion_tasks.download_s3_bytes", return_value=pdf_bytes), \
         patch("worker.tasks.ingestion_tasks.get_s3_client", return_value=mock_s3), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch("worker.tasks.ingestion_tasks.increment_source_units", return_value=(2, 4)), \
         patch("worker.tasks.ingestion_tasks.publish_event"), \
         patch(
             "worker.tasks.ocr_tasks.ocr_page_batch.apply_async",
             return_value=mock_ocr_result,
         ):
        extract_page_batch("source-hw", 0, [1, 2])

    saved_blocks = json.loads(mock_redis.set.call_args.args[1])
    assert len(saved_blocks) == 3
    assert saved_blocks[1]["heading_path"] == ["Clustering"]
    assert saved_blocks[2]["heading_path"] == ["Clustering"]
    assert saved_blocks[2]["char_span"][0] > saved_blocks[1]["char_span"][1]


def test_extract_page_batch_pptx_success() -> None:
    """extract_page_batch handles PPTX source files and dispatches PptxParser with slides."""
    import pptx
    prs = pptx.Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[0])
    slide.shapes.title.text = "Chord Slide Deck"
    bio = io.BytesIO()
    prs.save(bio)
    pptx_bytes = bio.getvalue()

    mock_source = MagicMock()
    mock_source.type = "pptx"
    mock_source.storage_key = "uploads/deck.pptx"

    mock_redis = MagicMock()

    with patch("worker.tasks.ingestion_tasks.run_async", return_value=mock_source), \
         patch("worker.tasks.ingestion_tasks.download_s3_bytes", return_value=pptx_bytes), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch("worker.tasks.ingestion_tasks.increment_source_units", return_value=(1, 2)), \
         patch("worker.tasks.ingestion_tasks.publish_event"):

        scratch_key = extract_page_batch("source-pptx-1", 0, [1])
        assert scratch_key == "scratch:source-pptx-1:batch:0"
        mock_redis.set.assert_called_once()
        args, _ = mock_redis.set.call_args
        blocks_data = json.loads(args[1])
        assert len(blocks_data) >= 1
        assert any("Chord Slide Deck" in b["text"] for b in blocks_data)


def test_extract_page_batch_url_success() -> None:
    """extract_page_batch handles URL source files and safe_fetch_url."""
    html_content = b"<!DOCTYPE html><html><body><h1>Web Pipeline</h1><p>Test content.</p></body></html>"
    mock_source = MagicMock()
    mock_source.type = "url"
    mock_source.storage_key = None
    mock_source.meta = {"url": "https://example.com/pipeline"}

    mock_redis = MagicMock()

    with patch("worker.tasks.ingestion_tasks.run_async", return_value=mock_source), \
         patch("worker.tasks.ingestion_tasks.safe_fetch_url", return_value=(html_content, {}, "https://example.com/pipeline")), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch("worker.tasks.ingestion_tasks.increment_source_units", return_value=(1, 2)), \
         patch("worker.tasks.ingestion_tasks.publish_event"):

        scratch_key = extract_page_batch("source-url-1", 0, [1])
        assert scratch_key == "scratch:source-url-1:batch:0"
        mock_redis.set.assert_called_once()
        args, _ = mock_redis.set.call_args
        blocks_data = json.loads(args[1])
        assert len(blocks_data) >= 1
        assert any("Test content." in b["text"] or "Web Pipeline" in b.get("heading_path", []) for b in blocks_data)


def test_extract_page_batch_youtube_success() -> None:
    """extract_page_batch handles YouTube sources and dispatches YouTubeTranscriptParser."""
    mock_source = MagicMock()
    mock_source.type = "youtube"
    mock_source.storage_key = None
    mock_source.title = "Sample YouTube Video"
    mock_source.meta = {"url": "https://www.youtube.com/watch?v=dQw4w9WgXcQ"}

    mock_redis = MagicMock()
    mock_blocks = [
        Block(
            text="YouTube speech caption line.",
            kind="transcript",
            heading_path=["Sample YouTube Video"],
            time_span=(0.0, 5.0),
        )
    ]

    with patch("worker.tasks.ingestion_tasks.run_async", return_value=mock_source), \
         patch("worker.ingestion.parsers.youtube.YouTubeTranscriptParser.parse", return_value=mock_blocks), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch("worker.tasks.ingestion_tasks.increment_source_units", return_value=(1, 2)), \
         patch("worker.tasks.ingestion_tasks.publish_event"):

        scratch_key = extract_page_batch("source-yt-1", 0, [1])
        assert scratch_key == "scratch:source-yt-1:batch:0"
        mock_redis.set.assert_called_once()
        args, _ = mock_redis.set.call_args
        blocks_data = json.loads(args[1])
        assert len(blocks_data) == 1
        assert blocks_data[0]["text"] == "YouTube speech caption line."
        assert blocks_data[0]["kind"] == "transcript"
        assert blocks_data[0]["time_span"] == [0.0, 5.0]


def test_extract_page_batch_audio_success() -> None:
    """extract_page_batch handles Audio sources and dispatches AudioParser."""
    mock_source = MagicMock()
    mock_source.type = "audio"
    mock_source.storage_key = "uploads/voice_note.mp3"
    mock_source.title = "Voice Note"
    mock_source.meta = {}

    mock_redis = MagicMock()
    mock_blocks = [
        Block(
            text="Transcribed speech audio content.",
            kind="transcript",
            heading_path=["Voice Note"],
            time_span=(1.2, 8.4),
        )
    ]

    with patch("worker.tasks.ingestion_tasks.run_async", return_value=mock_source), \
         patch("worker.tasks.ingestion_tasks.download_s3_bytes", return_value=b"fake-audio-bytes"), \
         patch("worker.ingestion.parsers.audio.AudioParser.parse", return_value=mock_blocks), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch("worker.tasks.ingestion_tasks.increment_source_units", return_value=(1, 2)), \
         patch("worker.tasks.ingestion_tasks.publish_event"):

        scratch_key = extract_page_batch("source-audio-1", 0, [1])
        assert scratch_key == "scratch:source-audio-1:batch:0"
        mock_redis.set.assert_called_once()
        args, _ = mock_redis.set.call_args
        blocks_data = json.loads(args[1])
        assert len(blocks_data) == 1
        assert blocks_data[0]["text"] == "Transcribed speech audio content."
        assert blocks_data[0]["kind"] == "transcript"
        assert blocks_data[0]["time_span"] == [1.2, 8.4]



def test_chunk_and_dispatch_embeddings_coordinator() -> None:
    """Coordinator loads scratch keys, chunks document, inserts parents, and dispatches Stage 2."""
    mock_source = MagicMock()
    mock_source.id = uuid.uuid4()
    mock_source.notebook_id = uuid.uuid4()
    mock_source.title = "Chord Doc"

    blocks = [
        Block(
            text="1. Architecture",
            kind="heading",
            heading_path=["1. Architecture"],
            page=1,
            bbox=(0.1, 0.05, 0.5, 0.08),
        ),
        Block(
            text="Distributed systems rely on replicated logs for total order broadcast.",
            kind="paragraph",
            heading_path=["1. Architecture"],
            page=1,
            bbox=(0.1, 0.1, 0.9, 0.3),
        ),
    ]
    raw_json = json.dumps([b.to_dict() for b in blocks])

    mock_redis = MagicMock()
    mock_redis.get.return_value = raw_json

    def fake_run_async(coro):
        try:
            coro.close()
        except Exception:
            pass
        return mock_source

    with patch("worker.tasks.ingestion_tasks.run_async", side_effect=fake_run_async), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch("worker.tasks.ingestion_tasks.chord") as mock_chord:
        mock_chord_inst = MagicMock()
        mock_chord.return_value = mock_chord_inst

        chunk_and_dispatch_embeddings([f"scratch:{mock_source.id}:batch:0"], str(mock_source.id))

        # Check chord was dispatched with header and finalizer
        mock_chord.assert_called_once()
        mock_chord_inst.apply_async.assert_called_once()


def test_empty_document_finalizes_with_no_batch_counts() -> None:
    source_id = str(uuid.uuid4())
    mock_source = MagicMock()
    mock_source.id = uuid.UUID(source_id)
    mock_source.notebook_id = uuid.uuid4()
    mock_source.title = "Empty document"
    mock_redis = MagicMock()
    mock_redis.get.return_value = "[]"

    def fake_run_async(coro):
        coro.close()
        return mock_source

    with patch("worker.tasks.ingestion_tasks.run_async", side_effect=fake_run_async), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch(
             "worker.tasks.ingestion_tasks.finalize_source_ingestion.apply_async"
         ) as finalize:
        chunk_and_dispatch_embeddings([f"scratch:{source_id}:batch:0"], source_id)

    finalize.assert_called_once_with(args=([], source_id))


def test_embed_and_index_batch_execution() -> None:
    """embed_and_index_batch embeds child batch and updates progress units."""
    mock_source = MagicMock()
    mock_source.id = uuid.uuid4()
    mock_source.notebook_id = uuid.uuid4()
    mock_source.title = "Embedding Doc"

    child_batch = [
        {
            "id": str(uuid.uuid4()),
            "parent_id": str(uuid.uuid4()),
            "ordinal": 0,
            "text": "First child chunk text.",
            "section_path": "Intro",
            "page_number": 1,
            "bboxes": [{"page": 1, "rect": [0.1, 0.1, 0.8, 0.2]}],
            "char_start": 0,
            "char_end": 23,
            "chunk_hash": "mock_chunk_hash_1",
            "embedding_input": "[Document: Test | Section: Intro] First child chunk text.",
        }
    ]

    def fake_run_async(coro):
        try:
            coro.close()
        except Exception:
            pass
        return mock_source

    with patch("worker.tasks.ingestion_tasks.run_async", side_effect=fake_run_async), \
         patch("worker.tasks.ingestion_tasks.increment_source_units", return_value=(1, 10)), \
         patch("worker.tasks.ingestion_tasks.publish_event") as mock_pub:

        indexed_count = embed_and_index_batch(str(mock_source.id), child_batch)
        assert indexed_count == 1

        mock_pub.assert_called_once_with(
            str(mock_source.id),
            "source.progress",
            status="embedding",
            processed_units=1,
            total_units=10,
        )


def test_finalize_source_ingestion_execution() -> None:
    """finalize_source_ingestion marks ready, cleans up scratch keys, and publishes event."""
    source_id = str(uuid.uuid4())
    mock_source = MagicMock()
    mock_source.id = uuid.UUID(source_id)
    mock_source.notebook_id = uuid.uuid4()
    mock_source.title = "Final Document"
    mock_source.total_units = 10

    mock_redis = MagicMock()
    mock_redis.keys.return_value = [f"scratch:{source_id}:batch:0"]

    def fake_run_async(coro):
        try:
            coro.close()
        except Exception:
            pass
        return mock_source

    with patch("worker.tasks.ingestion_tasks.run_async", side_effect=fake_run_async), \
         patch("worker.tasks.ingestion_tasks.get_redis_client", return_value=mock_redis), \
         patch("worker.tasks.ingestion_tasks.publish_event") as mock_pub:

        finalize_source_ingestion([5, 5], source_id)

        mock_redis.delete.assert_called_once_with(f"scratch:{source_id}:batch:0")
        assert mock_pub.call_count == 2
        mock_pub.assert_any_call(
            source_id,
            "source.progress",
            status="summarizing",
            processed_units=10,
            total_units=10,
        )
        mock_pub.assert_any_call(
            source_id,
            "source.ready",
            status="ready",
            total_chunks=10,
        )
