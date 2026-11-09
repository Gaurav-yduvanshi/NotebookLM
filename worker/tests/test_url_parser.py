"""
worker/tests/test_url_parser.py
===============================
Test suite for Trafilatura web parser: content extraction, heading hierarchy,
GFM tables, character-span locators, and SSRF integration.
"""
from __future__ import annotations

import io
from unittest.mock import patch

import pytest

from worker.ingestion import (
    Block,
    StructureAwareChunker,
    TrafilaturaWebParser,
    get_parser_for_filename,
    get_parser_for_source_type,
)
from worker.ingestion.ssrf_transport import SSRFProtectionError


SAMPLE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <title>NotebookLM RAG Pipeline Specification</title>
    <meta name="author" content="NotebookLM Core Team">
    <meta name="date" content="2026-11-10">
</head>
<body>
    <header>
        <nav><a href="/">Home</a> | <a href="/docs">Docs</a></nav>
    </header>
    <main>
        <article>
            <h1>NotebookLM RAG Pipeline Specification</h1>
            <p>This document specifies the hybrid retrieval and reranking pipeline architecture.</p>
            
            <h2>Retrieval Subsystem</h2>
            <p>Dense HNSW vector search combines with ParadeDB BM25 keyword matching using Reciprocal Rank Fusion.</p>
            <ul>
                <li>Vector index: 1024-dimensional bge-m3 embeddings</li>
                <li>BM25 index: ParadeDB pg_search with ICU tokenizer</li>
                <li>Fusion constant: k = 60</li>
            </ul>

            <h2>Latency Performance</h2>
            <table>
                <thead>
                    <tr><th>Stage</th><th>Target P95</th><th>Engine</th></tr>
                </thead>
                <tbody>
                    <tr><td>Vector Search</td><td>45ms</td><td>pgvector</td></tr>
                    <tr><td>BM25 Scan</td><td>35ms</td><td>ParadeDB</td></tr>
                    <tr><td>Reranking</td><td>180ms</td><td>bge-reranker</td></tr>
                </tbody>
            </table>
        </article>
    </main>
    <footer>
        <p>&copy; 2026 NotebookLM Clone. All rights reserved.</p>
    </footer>
</body>
</html>
"""


# ── Registry & Resolution Tests ───────────────────────────────────────────────

def test_url_parser_registered() -> None:
    parser_by_type = get_parser_for_source_type("url")
    assert isinstance(parser_by_type, TrafilaturaWebParser)

    parser_by_file = get_parser_for_filename("document.html")
    assert isinstance(parser_by_file, TrafilaturaWebParser)


# ── Content Extraction & Metadata Tests ───────────────────────────────────────

def test_url_parser_extracts_content_and_metadata() -> None:
    parser = TrafilaturaWebParser()
    blocks, meta = parser.parse_with_metadata(SAMPLE_HTML)

    assert len(blocks) > 0
    assert meta["title"] == "NotebookLM RAG Pipeline Specification"
    assert meta["author"] == "NotebookLM Core Team"
    assert meta["date"] == "2026-11-10"

    # Verify heading hierarchy
    h2_blocks = [b for b in blocks if b.kind == "heading" and "Retrieval Subsystem" in b.text]
    assert len(h2_blocks) == 1
    assert "Retrieval Subsystem" in h2_blocks[0].heading_path

    # Verify table extracted into GFM
    table_block = next((b for b in blocks if b.kind == "table"), None)
    assert table_block is not None
    assert "| Stage | Target P95 | Engine |" in table_block.text or "| Vector Search |" in table_block.text


# ── Monotonic Character Span Invariant Tests ──────────────────────────────────

def test_url_parser_character_span_slice_equality() -> None:
    parser = TrafilaturaWebParser()
    blocks = parser.parse(SAMPLE_HTML)

    canonical_text = "\n\n".join(b.text for b in blocks)
    for i, b in enumerate(blocks):
        assert b.char_span is not None, f"Block {i} missing char_span"
        start, end = b.char_span
        assert canonical_text[start:end] == b.text, f"Mismatch in block {i}: {b.text!r}"


# ── SSRF Protection Integration Tests ─────────────────────────────────────────

def test_url_parser_blocks_ssrf_destinations() -> None:
    parser = TrafilaturaWebParser()

    with pytest.raises(SSRFProtectionError):
        parser.parse("http://127.0.0.1:8000/internal-data")

    with pytest.raises(SSRFProtectionError):
        parser.parse("http://169.254.169.254/latest/meta-data/")

    with pytest.raises(SSRFProtectionError):
        parser.parse("http://metadata.google.internal/computeMetadata/v1/")


def test_url_parser_fetches_safe_remote_url() -> None:
    """Mocking safe_fetch_url to verify parsing works over simulated remote URL fetch."""
    fake_body = SAMPLE_HTML.encode("utf-8")
    with patch(
        "worker.ingestion.parsers.url.safe_fetch_url",
        return_value=(fake_body, {"content-type": "text/html"}, "https://example.com/spec"),
    ) as mock_fetch:
        parser = TrafilaturaWebParser()
        blocks = parser.parse("https://example.com/spec")
        assert len(blocks) > 0
        mock_fetch.assert_called_once_with("https://example.com/spec", max_bytes=15 * 1024 * 1024)


# ── StructureAwareChunker Integration Tests ───────────────────────────────────

def test_url_parser_chunker_propagation() -> None:
    parser = TrafilaturaWebParser()
    blocks = parser.parse(SAMPLE_HTML)

    chunker = StructureAwareChunker()
    parents, children = chunker.chunk(blocks, source_title="RAG Spec")

    assert len(parents) > 0
    assert len(children) > 0

    for c in children:
        assert c.char_start is not None
        assert c.char_end is not None
        assert c.char_end >= c.char_start
