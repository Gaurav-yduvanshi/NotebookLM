"""Tests for SentenceBuffer and CitationVerifier parent-to-child sub-alignment."""
from __future__ import annotations

import uuid
import pytest

from app.rag.citation_verifier import (
    CitationVerificationResult,
    CitationVerifier,
    SentenceBuffer,
)
from app.rag.embeddings import QueryEmbeddingProvider
from app.rag.parent_context import (
    ParentContext,
    PreloadedContext,
    SiblingChildChunk,
)


def test_sentence_buffer_streaming() -> None:
    buffer = SentenceBuffer()

    # Incomplete sentence
    s1 = buffer.append("According to ")
    assert s1 == []

    # Completing sentence 1 and starting sentence 2
    s2 = buffer.append("the geological survey, coastal salinization rose 18%. In addition, ")
    assert s2 == ["According to the geological survey, coastal salinization rose 18%."]

    # Completing sentence 2 with question mark and newline
    s3 = buffer.append("did temperature spike?\n\nNext topic ")
    assert s3 == ["In addition, did temperature spike?"]

    # Flush remaining
    s4 = buffer.flush()
    assert s4 == ["Next topic"]

    # Empty buffer flush
    assert buffer.flush() == []


def test_parse_markers() -> None:
    assert CitationVerifier.parse_markers("No citations here.") == []
    assert CitationVerifier.parse_markers("Single marker [1] is cited.") == [1]
    assert CitationVerifier.parse_markers("Multiple markers [2] and [1] with duplicate [1].") == [1, 2]
    assert CitationVerifier.parse_markers("Clustered citations [3][4] in sentence.") == [3, 4]
    assert CitationVerifier.parse_markers("Invalid [0] and [-1] markers.") == []


def test_citation_verifier_sub_alignment() -> None:
    embedder = QueryEmbeddingProvider()
    verifier = CitationVerifier(embedding_provider=embedder, confidence_threshold=0.65)

    source_id = uuid.uuid4()
    parent_id = uuid.uuid4()
    notebook_id = uuid.uuid4()

    child1 = SiblingChildChunk(
        id=uuid.uuid4(),
        parent_id=parent_id,
        source_id=source_id,
        notebook_id=notebook_id,
        ordinal=0,
        text="Introduction and background on regional atmospheric pressure systems.",
        section_path="Intro",
        page_number=1,
        bboxes=[{"x0": 0.1, "y0": 0.1, "x1": 0.9, "y1": 0.2}],
        char_start=0,
        char_end=70,
        timestamp_start=None,
        timestamp_end=None,
    )

    child2 = SiblingChildChunk(
        id=uuid.uuid4(),
        parent_id=parent_id,
        source_id=source_id,
        notebook_id=notebook_id,
        ordinal=1,
        text="Coastal aquifer salinization expanded by 18.5% over the 2014-2024 monitoring cycle.",
        section_path="Salinization",
        page_number=2,
        bboxes=[{"x0": 0.15, "y0": 0.35, "x1": 0.85, "y1": 0.42}],
        char_start=71,
        char_end=155,
        timestamp_start=None,
        timestamp_end=None,
    )

    parent_ctx = ParentContext(
        citation_index=1,
        parent_id=parent_id,
        source_id=source_id,
        notebook_id=notebook_id,
        source_title="Regional Hydrogeology Report",
        section_path="Salinization",
        text=f"{child1.text}\n{child2.text}",
        page_start=1,
        page_end=2,
        token_count=180,
        best_rerank_score=0.88,
        primary_child_id=child2.id,
    )

    preloaded = PreloadedContext(
        parents=[parent_ctx],
        parent_to_children={1: [child1, child2]},
        child_to_parent_index={child1.id: 1, child2.id: 1},
        parent_id_to_citation_index={parent_id: 1},
    )

    # 1. Test verified sentence: refers to child2's salinization claim
    sentence = "Coastal aquifer salinization expanded by 18.5% according to recent studies [1]."
    results = verifier.verify_sentence(sentence, preloaded)

    assert len(results) == 1
    res = results[0]
    assert res.verified is True
    assert res.marker == 1
    assert res.child_chunk_id == child2.id
    assert res.parent_chunk_id == parent_id
    assert res.source_id == source_id
    assert res.page == 2
    assert res.bboxes == [{"x0": 0.15, "y0": 0.35, "x1": 0.85, "y1": 0.42}]
    assert res.char_start == 71
    assert res.char_end == 155
    assert res.normalized_bboxes() == [[0.15, 0.35, 0.85, 0.42]]
    assert "salinization" in (res.quote or "").lower()

    # Test SSE payload structure
    sse_data = res.to_sse_payload()
    assert sse_data["verified"] is True
    assert sse_data["marker"] == 1
    assert sse_data["page"] == 2
    assert sse_data["child_chunk_id"] == str(child2.id)
    assert sse_data["char_start"] == 71
    assert sse_data["char_end"] == 155
    assert sse_data["locator"]["type"] == "pdf"

    # Test DB dict structure
    db_dict = res.to_db_dict()
    assert db_dict["verified"] is True
    assert db_dict["locator"]["page"] == 2
    assert db_dict["locator"]["type"] == "pdf"
    assert db_dict["locator"]["char_start"] == 71


def test_non_pdf_citation_locators_are_preserved() -> None:
    text_result = CitationVerificationResult(
        marker=1,
        verified=True,
        confidence=0.9,
        char_start=120,
        char_end=174,
    )
    audio_result = CitationVerificationResult(
        marker=2,
        verified=True,
        confidence=0.9,
        timestamp_start=82.5,
        timestamp_end=96.0,
    )

    text_payload = text_result.to_sse_payload()
    assert text_payload["char_start"] == 120
    assert text_payload["char_end"] == 174
    assert text_payload["locator"]["type"] == "text"
    assert text_result.to_db_dict()["locator"]["char_start"] == 120

    audio_payload = audio_result.to_sse_payload()
    assert audio_payload["timestamp_start"] == 82.5
    assert audio_payload["timestamp_end"] == 96.0
    assert audio_payload["locator"]["type"] == "audio"
    assert audio_result.to_db_dict()["locator"]["timestamp_start"] == 82.5


def test_citation_verifier_low_support_and_out_of_bounds() -> None:
    embedder = QueryEmbeddingProvider()
    verifier = CitationVerifier(embedding_provider=embedder, confidence_threshold=0.70)

    source_id = uuid.uuid4()
    parent_id = uuid.uuid4()
    notebook_id = uuid.uuid4()

    child = SiblingChildChunk(
        id=uuid.uuid4(),
        parent_id=parent_id,
        source_id=source_id,
        notebook_id=notebook_id,
        ordinal=0,
        text="The chemical composition of granite consists mainly of quartz and feldspar.",
        section_path="Geology",
        page_number=5,
        bboxes=[],
        char_start=0,
        char_end=76,
        timestamp_start=None,
        timestamp_end=None,
    )

    parent_ctx = ParentContext(
        citation_index=1,
        parent_id=parent_id,
        source_id=source_id,
        notebook_id=notebook_id,
        source_title="Petrology Essentials",
        section_path="Geology",
        text=child.text,
        page_start=5,
        page_end=5,
        token_count=50,
        best_rerank_score=0.75,
        primary_child_id=child.id,
    )

    preloaded = PreloadedContext(
        parents=[parent_ctx],
        parent_to_children={1: [child]},
        child_to_parent_index={child.id: 1},
        parent_id_to_citation_index={parent_id: 1},
    )

    # Completely unsupported claim citing [1]
    unsupported_sentence = "Quantum entanglement produces faster-than-light cryptographic signals [1]."
    results = verifier.verify_sentence(unsupported_sentence, preloaded)
    assert len(results) == 1
    assert results[0].verified is False
    assert results[0].marker == 1
    assert "Low support" in (results[0].reason or "")

    sse_payload = results[0].to_sse_payload()
    assert sse_payload["verified"] is False
    assert "reason" in sse_payload

    # Out of bounds citation [5] when only [1] exists
    oob_sentence = "Claim citing unknown source [5]."
    oob_results = verifier.verify_sentence(oob_sentence, preloaded)
    assert len(oob_results) == 1
    assert oob_results[0].verified is False
    assert oob_results[0].marker == 5
    assert "exceeds retrieved sources" in (oob_results[0].reason or "")


def test_normalized_bboxes_supports_chunker_rect_format_and_filters_page() -> None:
    res = CitationVerificationResult(
        marker=1,
        verified=True,
        confidence=0.92,
        page=2,
        bboxes=[
            {"page": 1, "rect": [0.1, 0.8, 0.9, 0.95]},
            {"page": 2, "rect": [0.04, 0.12, 0.96, 0.45]},
        ],
    )
    assert res.normalized_bboxes() == [[0.04, 0.12, 0.96, 0.45]]
    sse = res.to_sse_payload()
    assert sse["bboxes"] == [[0.04, 0.12, 0.96, 0.45]]
    assert sse["locator"]["bboxes"] == [[0.04, 0.12, 0.96, 0.45]]


def test_citation_locator_emits_image_type_when_source_is_image() -> None:
    res = CitationVerificationResult(
        marker=1,
        verified=True,
        confidence=0.95,
        page=1,
        bboxes=[{"page": 1, "rect": [0.05, 0.1, 0.9, 0.5]}],
        source_type="image",
    )
    assert res.locator_type() == "image"
    assert res.locator_payload()["type"] == "image"
    assert res.to_sse_payload()["locator"]["type"] == "image"

